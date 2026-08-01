package main

import (
	"context"
	"crypto/rc4"
	"crypto/sha256"
	"encoding/base64"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"log"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"sync"
	"time"

	adaptix "github.com/Adaptix-Framework/axc2"
)

const (
	protocolName          = "feishu_chat"
	defaultPollInterval   = 5
	defaultRecvTimeout    = 600
	chunkRawSize          = 24576 // Base64 is at most 32768 bytes; response metadata remains below the observed 64 KiB parser boundary.
	maxChunkTotal         = 2048
	maxAssembliesPerAgent = 8
	maxRecentIDs          = 4096
	maxActiveAgents       = 8
)

var enableFeishuChatLog = true

func logInfo(f string, a ...any) {
	if enableFeishuChatLog {
		log.Printf("[FeishuChat][INFO] "+f, a...)
	}
}
func logDebug(f string, a ...any) {
	if enableFeishuChatLog {
		log.Printf("[FeishuChat][DEBUG] "+f, a...)
	}
}
func logWarn(f string, a ...any) {
	if enableFeishuChatLog {
		log.Printf("[FeishuChat][WARN] "+f, a...)
	}
}
func logError(f string, a ...any) {
	if enableFeishuChatLog {
		log.Printf("[FeishuChat][ERROR] "+f, a...)
	}
}

var agentIDPattern = regexp.MustCompile(`^[0-9a-f]{8}$`)
var markerPattern = regexp.MustCompile(`^feishu-chat-v1\|a=([0-9a-f]{8})\|g=([0-9]{6})$`)

type TransportConfig struct {
	Protocol     string `json:"protocol"`
	AppID        string `json:"app_id"`
	AppSecret    string `json:"app_secret"`
	PollInterval int    `json:"poll_interval_sec"`
	RecvTimeout  int    `json:"recv_timeout_sec"`
	EncryptKey   string `json:"encrypt_key"`
}

type ResolvedTransportState struct{ TenantKey string }

type CursorState struct {
	Continuation, HighWaterTime, HighWaterID string
	SeenTokens                               map[string]bool
}
type boundedSet struct {
	IDs map[string]int64 `json:"ids"`
}

func newBoundedSet() *boundedSet        { return &boundedSet{IDs: map[string]int64{}} }
func (s *boundedSet) Has(k string) bool { _, ok := s.IDs[k]; return ok }
func (s *boundedSet) Add(k string) {
	if k == "" {
		return
	}
	s.IDs[k] = time.Now().Unix()
	if len(s.IDs) > maxRecentIDs {
		type kv struct {
			k string
			v int64
		}
		a := make([]kv, 0, len(s.IDs))
		for k, v := range s.IDs {
			a = append(a, kv{k, v})
		}
		sort.Slice(a, func(i, j int) bool { return a[i].v < a[j].v })
		for i := 0; i < len(a)-maxRecentIDs; i++ {
			delete(s.IDs, a[i].k)
		}
	}
}

type chunkAssembly struct {
	Total       int       `json:"total"`
	Parts       [][]byte  `json:"parts"`
	Seen        []bool    `json:"seen"`
	Count       int       `json:"count"`
	ObjectIDs   []string  `json:"object_ids"`
	CreatedAt   time.Time `json:"created_at"`
	SHA256      string    `json:"sha256"`
	EncodedSize int       `json:"encoded_size"`
}

type ConnectionState struct {
	AgentID           string      `json:"agent_id"`
	AgentType         string      `json:"agent_type"`
	ChatID            string      `json:"chat_id"`
	Generation        int         `json:"generation"`
	HelloID           string      `json:"hello_id"`
	ThreadID          string      `json:"thread_id"`
	ChatCursor        CursorState `json:"chat_cursor"`
	ThreadCursor      CursorState `json:"thread_cursor"`
	ProcessedPhysical *boundedSet `json:"processed_physical"`
	ProcessedLogical  *boundedSet `json:"processed_logical"`
	CreatedAt         time.Time   `json:"created_at"`
	LastTickAt        time.Time   `json:"last_tick_at"`
	Active            bool        `json:"active"`
	Ready             bool        `json:"ready"`
	Outstanding       int         `json:"outstanding"`
}

type durableState struct {
	ChatCursor  CursorState                 `json:"chat_cursor"`
	Connections map[string]*ConnectionState `json:"connections"`
	Removed     map[string]bool             `json:"removed"`
}

type TransportFeishuChat struct {
	Name          string
	Config        TransportConfig
	Resolved      ResolvedTransportState
	Client        *APIClient
	Active        bool
	connections   map[string]*ConnectionState
	removedAgents map[string]bool
	recvChunks    map[string]*chunkAssembly
	chatCursor    CursorState
	startedAt     time.Time
	ctx           context.Context
	cancel        context.CancelFunc
	stopChan      chan struct{}
	wg            sync.WaitGroup
	mu            sync.RWMutex
	statePath     string
}

func newTransport(name string, c TransportConfig) *TransportFeishuChat {
	return &TransportFeishuChat{Name: name, Config: c, connections: map[string]*ConnectionState{}, removedAgents: map[string]bool{}, recvChunks: map[string]*chunkAssembly{}, chatCursor: CursorState{SeenTokens: map[string]bool{}}, stopChan: make(chan struct{})}
}

func listenerDataFromTransport(t *TransportFeishuChat, status string) adaptix.ListenerData {
	return adaptix.ListenerData{BindHost: "N/A", BindPort: "N/A", AgentAddr: "Feishu Open API", Status: status, Protocol: protocolName}
}

func (t *TransportFeishuChat) Start(ts Teamserver) error {
	t.mu.Lock()
	if t.Active {
		t.mu.Unlock()
		return errors.New("listener already active")
	}
	t.ctx, t.cancel = context.WithCancel(context.Background())
	t.stopChan = make(chan struct{})
	t.Client = NewAPIClient(t.Config.AppID, t.Config.AppSecret)
	t.startedAt = time.Now()
	t.statePath = filepath.Join(ListenerDataDir, "feishu_chat_"+safeName(t.Name)+"_state.json")
	t.mu.Unlock()
	if err := t.Client.ExchangeToken(t.ctx, false); err != nil {
		return err
	}
	t.loadDurable()
	t.loadRemovedAgents(ts)
	// Startup discovery verifies auth, derives tenant_key where possible, and restores carrier IDs.
	if err := t.discoveryCycle(ts); err != nil && IsForbidden(err) {
		return err
	}
	t.mu.Lock()
	t.Active = true
	t.mu.Unlock()
	t.wg.Add(1)
	go t.listenLoop(ts)
	logInfo("listener %s started", t.Name)
	return nil
}

func (t *TransportFeishuChat) Stop() error {
	t.mu.Lock()
	if !t.Active {
		t.mu.Unlock()
		return nil
	}
	t.Active = false
	if t.cancel != nil {
		t.cancel()
	}
	select {
	case <-t.stopChan:
	default:
		close(t.stopChan)
	}
	t.mu.Unlock()
	done := make(chan struct{})
	go func() { t.wg.Wait(); close(done) }()
	select {
	case <-done:
	case <-time.After(10 * time.Second):
		return errors.New("listener stop timeout")
	}
	t.persistDurable()
	return nil
}

func (t *TransportFeishuChat) listenLoop(ts Teamserver) {
	defer t.wg.Done()
	poll := time.NewTicker(time.Duration(t.Config.PollInterval) * time.Second)
	defer poll.Stop()
	cleanup := time.NewTicker(5 * time.Minute)
	defer cleanup.Stop()
	for {
		select {
		case <-t.ctx.Done():
			return
		case <-poll.C:
			if err := t.discoveryCycle(ts); err != nil {
				logWarn("discovery cycle: %v", err)
			}
			t.processConnections(ts)
			t.persistDurable()
		case <-cleanup.C:
			t.cleanupExpiredAssemblies()
			t.cleanupStale(ts)
		}
	}
}

func safeName(s string) string          { return regexp.MustCompile(`[^A-Za-z0-9_.-]`).ReplaceAllString(s, "_") }
func marker(agent string, g int) string { return fmt.Sprintf("feishu-chat-v1|a=%s|g=%06d", agent, g) }

func (t *TransportFeishuChat) discoveryCycle(ts Teamserver) error {
	t.mu.Lock()
	cursor := t.chatCursor.Continuation
	if t.chatCursor.SeenTokens == nil {
		t.chatCursor.SeenTokens = map[string]bool{}
	}
	t.mu.Unlock()
	deadline := time.Now().Add(8 * time.Second)
	for pages := 0; pages < 5 && time.Now().Before(deadline); pages++ {
		page, err := t.Client.ListChatsPage(t.ctx, cursor)
		if err != nil {
			if IsCursorError(err) {
				cursor = ""
				t.mu.Lock()
				t.chatCursor = CursorState{SeenTokens: map[string]bool{}}
				t.mu.Unlock()
				continue
			}
			return err
		}
		logDebug("chat discovery page=%d items=%d has_more=%v", pages+1, len(page.Items), page.HasMore)
		seenIDs := map[string]bool{}
		for _, ch := range page.Items {
			if seenIDs[ch.ChatID] {
				continue
			}
			seenIDs[ch.ChatID] = true
			m := markerPattern.FindStringSubmatch(ch.Name)
			if len(m) != 3 {
				continue
			}
			g, _ := strconv.Atoi(m[2])
			full, err := t.Client.GetChat(t.ctx, ch.ChatID)
			if err != nil {
				continue
			}
			if !validProtocolChat(full, ch.Name, t.Resolved.TenantKey) {
				continue
			}
			if t.Resolved.TenantKey == "" {
				t.Resolved.TenantKey = full.TenantKey
			}
			if err := t.scanCandidateChat(ts, full, m[1], g); err != nil {
				logWarn("candidate chat=%s: %v", full.ChatID, err)
			}
		}
		if !page.HasMore {
			cursor = ""
			t.mu.Lock()
			t.chatCursor = CursorState{SeenTokens: map[string]bool{}}
			t.mu.Unlock()
			break
		}
		if page.NextToken == "" || page.NextToken == cursor {
			cursor = ""
			break
		}
		t.mu.Lock()
		if t.chatCursor.SeenTokens[page.NextToken] {
			t.chatCursor = CursorState{SeenTokens: map[string]bool{}}
			cursor = ""
			t.mu.Unlock()
			break
		}
		t.chatCursor.SeenTokens[page.NextToken] = true
		t.chatCursor.Continuation = page.NextToken
		t.mu.Unlock()
		cursor = page.NextToken
	}
	return nil
}

func validProtocolChat(ch Chat, want, tenant string) bool {
	return ch.Name == want && ch.Description == want && ch.ChatMode == "group" && ch.ChatType == "private" && ch.GroupMessageType == "chat" && ch.ChatStatus == "normal" && ch.TenantKey != "" && (tenant == "" || tenant == ch.TenantKey)
}

func (t *TransportFeishuChat) scanCandidateChat(ts Teamserver, ch Chat, markerAgent string, generation int) error {
	t.mu.RLock()
	conn := t.connections[markerAgent]
	removed := t.removedAgents[markerAgent]
	t.mu.RUnlock()
	if removed {
		return t.cleanupVerifiedChat(ch, markerAgent)
	}
	cursor, start := "", ""
	if conn != nil && conn.ChatID == ch.ChatID {
		cursor = conn.ChatCursor.Continuation
		if cursor == "" && conn.ChatCursor.HighWaterTime != "" {
			if ms, err := strconv.ParseInt(conn.ChatCursor.HighWaterTime, 10, 64); err == nil {
				start = strconv.FormatInt(ms/1000-120, 10)
			}
		}
	}
	seenTokens := map[string]bool{}
	deadline := time.Now().Add(8 * time.Second)
	for pages := 0; pages < 4 && time.Now().Before(deadline); pages++ {
		page, err := t.Client.ListMessagesPage(t.ctx, "chat", ch.ChatID, "ByCreateTimeAsc", cursor, start)
		if err != nil {
			if IsCursorError(err) {
				cursor = ""
				start = ""
				continue
			}
			return err
		}
		for _, msg := range page.Items {
			if msg.Deleted || msg.MessageID == "" {
				continue
			}
			var env Envelope
			if err := decodeEnvelopeContent(msg.Body.Content, &env); err != nil {
				continue
			}
			if env.Protocol != protocolName || env.Version != 1 || env.AgentID != markerAgent || env.Direction != "agent_to_listener" || env.CreatedBy != "agent" {
				continue
			}
			switch env.Kind {
			case "hello":
				if err := t.acceptHello(ts, ch, generation, msg, env); err != nil {
					logWarn("hello rejected message=%s: %v", msg.MessageID, err)
				}
			case "heartbeat", "result", "file_chunk":
				if conn != nil && conn.Active && conn.ChatID == ch.ChatID {
					_ = t.handleUplink(ts, conn, msg, env)
				}
			}
			if conn != nil {
				advanceHighWater(&conn.ChatCursor, msg)
			}
		}
		if !page.HasMore {
			if conn != nil {
				conn.ChatCursor.Continuation = ""
			}
			break
		}
		if page.NextToken == "" || seenTokens[page.NextToken] {
			if conn != nil {
				conn.ChatCursor.Continuation = ""
			}
			break
		}
		seenTokens[page.NextToken] = true
		cursor = page.NextToken
		if conn != nil {
			conn.ChatCursor.Continuation = cursor
		}
	}
	return nil
}

type Envelope struct {
	Version     int     `json:"v"`
	Protocol    string  `json:"protocol"`
	AgentID     string  `json:"agent_id"`
	Direction   string  `json:"direction"`
	CreatedBy   string  `json:"created_by"`
	Kind        string  `json:"kind"`
	MsgID       string  `json:"msg_id"`
	AckFor      *string `json:"ack_for"`
	ChunkIndex  int     `json:"chunk_index"`
	ChunkTotal  int     `json:"chunk_total"`
	EncodedSize int     `json:"encoded_size"`
	SHA256      string  `json:"sha256"`
	TransferID  *string `json:"transfer_id"`
	FileName    *string `json:"file_name"`
	FileSize    *int64  `json:"file_size"`
	ContentType *string `json:"content_type"`
	Data        string  `json:"data"`
}

func (t *TransportFeishuChat) acceptHello(ts Teamserver, ch Chat, g int, msg Message, env Envelope) error {
	if env.ChunkIndex != 0 || env.ChunkTotal != 1 || env.Data == "" {
		return errors.New("invalid hello envelope")
	}
	beat, err := base64.StdEncoding.DecodeString(env.Data)
	if err != nil {
		return err
	}
	if env.EncodedSize != len(beat) || env.SHA256 == "" || env.SHA256 != hexSHA(beat) {
		return errors.New("hello size/hash mismatch")
	}
	key, err := hex.DecodeString(t.Config.EncryptKey)
	if err != nil {
		return err
	}
	cipher, err := rc4.NewCipher(key)
	if err != nil {
		return err
	}
	plain := make([]byte, len(beat))
	cipher.XORKeyStream(plain, beat)
	if len(plain) < 8 {
		return errors.New("decrypted beat too short")
	}
	agentType := fmt.Sprintf("%08x", binary.BigEndian.Uint32(plain[:4]))
	agentID := fmt.Sprintf("%08x", binary.BigEndian.Uint32(plain[4:8]))
	if agentID != env.AgentID {
		return errors.New("marker/envelope/decrypted agent_id mismatch")
	}
	t.mu.Lock()
	if t.removedAgents[agentID] {
		t.mu.Unlock()
		return errors.New("removed agent tombstone")
	}
	old := t.connections[agentID]
	if old != nil && (old.Generation > g || (old.Generation == g && old.HelloID != "" && compareMessage(old.HelloID, msg.MessageID) >= 0)) {
		t.mu.Unlock()
		return nil
	}
	if old == nil && len(t.connections) >= maxActiveAgents {
		t.mu.Unlock()
		return errors.New("active agent limit reached")
	}
	t.mu.Unlock()
	if !ts.TsAgentIsExists(agentID) {
		if _, err := ts.TsAgentCreate(agentType, agentID, plain[8:], t.Name, "feishu_chat", true); err != nil {
			return err
		}
	}
	ack := env.MsgID
	sh := Envelope{Version: 1, Protocol: protocolName, AgentID: agentID, Direction: "listener_to_agent", CreatedBy: "listener", Kind: "server_hello", MsgID: newLogicalID(agentID, "hello"), AckFor: &ack, ChunkIndex: 0, ChunkTotal: 1, EncodedSize: 0, SHA256: hexSHA(nil), Data: ""}
	reply, err := t.Client.ReplyToHello(t.ctx, msg.MessageID, uuidFor(sh.MsgID, 0), sh)
	if err != nil {
		return err
	}
	if reply.RootID != msg.MessageID || reply.ParentID != msg.MessageID || reply.ThreadID == "" {
		return errors.New("server_hello root/thread mismatch")
	}
	known, err := t.Client.GetMessage(t.ctx, msg.MessageID)
	if err != nil {
		return err
	}
	if known.ThreadID != "" && known.ThreadID != reply.ThreadID {
		return errors.New("hello thread conflict")
	}
	conn := &ConnectionState{AgentID: agentID, AgentType: agentType, ChatID: ch.ChatID, Generation: g, HelloID: msg.MessageID, ThreadID: reply.ThreadID, ProcessedPhysical: newBoundedSet(), ProcessedLogical: newBoundedSet(), CreatedAt: time.Now(), LastTickAt: time.Now(), Active: true, ChatCursor: CursorState{SeenTokens: map[string]bool{}}, ThreadCursor: CursorState{SeenTokens: map[string]bool{}}}
	t.mu.Lock()
	t.connections[agentID] = conn
	t.mu.Unlock()
	t.persistDurable()
	logInfo("agent registered agent=%s chat=%s generation=%d thread=%s", agentID, ch.ChatID, g, reply.ThreadID)
	return nil
}

func compareMessage(a, b string) int {
	if a < b {
		return -1
	}
	if a > b {
		return 1
	}
	return 0
}
func advanceHighWater(c *CursorState, m Message) {
	if m.CreateTime > c.HighWaterTime || (m.CreateTime == c.HighWaterTime && m.MessageID > c.HighWaterID) {
		c.HighWaterTime = m.CreateTime
		c.HighWaterID = m.MessageID
	}
}
func logicalKey(e Envelope) string {
	return fmt.Sprintf("%s:%s:%s:%d", e.AgentID, e.Direction, e.MsgID, e.ChunkIndex)
}

func validateEnvelope(e Envelope) error {
	if e.Version != 1 || e.Protocol != protocolName || !agentIDPattern.MatchString(e.AgentID) || e.MsgID == "" {
		return errors.New("invalid envelope identity")
	}
	if e.ChunkTotal < 1 || e.ChunkTotal > maxChunkTotal || e.ChunkIndex < 0 || e.ChunkIndex >= e.ChunkTotal || len(e.Data) > 32768 {
		return errors.New("invalid chunk bounds")
	}
	return nil
}

func (t *TransportFeishuChat) handleUplink(ts Teamserver, c *ConnectionState, m Message, e Envelope) error {
	if err := validateEnvelope(e); err != nil {
		return err
	}
	if c.ProcessedPhysical == nil {
		c.ProcessedPhysical = newBoundedSet()
	}
	if c.ProcessedLogical == nil {
		c.ProcessedLogical = newBoundedSet()
	}
	if c.ProcessedPhysical.Has(m.MessageID) || c.ProcessedLogical.Has(logicalKey(e)) {
		return t.Client.DeleteMessage(t.ctx, m.MessageID, true)
	}
	if e.Kind == "heartbeat" {
		if e.Data != "" {
			return errors.New("heartbeat data must be empty")
		}
		if err := ts.TsAgentSetTick(c.AgentID, t.Name); err != nil {
			return err
		}
		c.Ready = true
		c.LastTickAt = time.Now()
		c.ProcessedPhysical.Add(m.MessageID)
		c.ProcessedLogical.Add(logicalKey(e))
		t.persistDurable()
		return t.Client.DeleteMessage(t.ctx, m.MessageID, true)
	}
	part, err := base64.StdEncoding.DecodeString(e.Data)
	if err != nil {
		return err
	}
	data, ids, complete, err := t.addChunk(c, e, m.MessageID, part)
	if err != nil {
		return err
	}
	if !complete {
		return nil
	}
	if err := ts.TsAgentProcessData(c.AgentID, data); err != nil {
		return err
	}
	if e.Kind == "result" && c.Outstanding > 0 {
		c.Outstanding--
	}
	c.Ready = true
	c.LastTickAt = time.Now()
	for _, id := range ids {
		c.ProcessedPhysical.Add(id)
	}
	c.ProcessedLogical.Add(fmt.Sprintf("%s:%s:%s", e.AgentID, e.Direction, e.MsgID))
	t.persistDurable()
	for _, id := range ids {
		if err := t.Client.DeleteMessage(t.ctx, id, true); err != nil {
			logWarn("result ack message=%s: %v", id, err)
		}
	}
	return ts.TsAgentSetTick(c.AgentID, t.Name)
}

func (t *TransportFeishuChat) addChunk(c *ConnectionState, e Envelope, objID string, part []byte) ([]byte, []string, bool, error) {
	if e.EncodedSize < 0 || e.EncodedSize > maxChunkTotal*chunkRawSize*2 {
		return nil, nil, false, errors.New("encoded size out of bound")
	}
	key := c.AgentID + ":" + e.Direction + ":" + e.MsgID
	t.mu.Lock()
	defer t.mu.Unlock()
	a := t.recvChunks[key]
	if a == nil {
		count := 0
		for k := range t.recvChunks {
			if strings.HasPrefix(k, c.AgentID+":") {
				count++
			}
		}
		if count >= maxAssembliesPerAgent {
			return nil, nil, false, errors.New("assembly limit")
		}
		a = &chunkAssembly{Total: e.ChunkTotal, Parts: make([][]byte, e.ChunkTotal), Seen: make([]bool, e.ChunkTotal), ObjectIDs: make([]string, e.ChunkTotal), CreatedAt: time.Now(), SHA256: e.SHA256, EncodedSize: e.EncodedSize}
		t.recvChunks[key] = a
	}
	if a.Total != e.ChunkTotal || a.SHA256 != e.SHA256 || a.EncodedSize != e.EncodedSize {
		delete(t.recvChunks, key)
		return nil, nil, false, errors.New("conflicting chunk set")
	}
	if a.Seen[e.ChunkIndex] {
		if string(a.Parts[e.ChunkIndex]) != string(part) {
			delete(t.recvChunks, key)
			return nil, nil, false, errors.New("conflicting duplicate chunk")
		}
		return nil, nil, false, nil
	}
	a.Seen[e.ChunkIndex] = true
	a.Parts[e.ChunkIndex] = append([]byte(nil), part...)
	a.ObjectIDs[e.ChunkIndex] = objID
	a.Count++
	if a.Count != a.Total {
		return nil, nil, false, nil
	}
	var all []byte
	for _, p := range a.Parts {
		all = append(all, p...)
	}
	if len(all) != a.EncodedSize || hexSHA(all) != a.SHA256 {
		delete(t.recvChunks, key)
		return nil, nil, false, errors.New("assembled size/hash mismatch")
	}
	ids := append([]string(nil), a.ObjectIDs...)
	delete(t.recvChunks, key)
	return all, ids, true, nil
}

func (t *TransportFeishuChat) processConnections(ts Teamserver) {
	t.mu.RLock()
	list := make([]*ConnectionState, 0, len(t.connections))
	for _, c := range t.connections {
		if c.Active {
			list = append(list, c)
		}
	}
	t.mu.RUnlock()
	for _, c := range list {
		if !ts.TsAgentIsExists(c.AgentID) {
			t.mu.Lock()
			if current := t.connections[c.AgentID]; current == c {
				delete(t.connections, c.AgentID)
				for key := range t.recvChunks {
					if strings.HasPrefix(key, c.AgentID+":") {
						delete(t.recvChunks, key)
					}
				}
			}
			t.mu.Unlock()
			logInfo("detached stale connection for missing agent=%s", c.AgentID)
			t.persistDurable()
			continue
		}
		if time.Since(c.LastTickAt) > time.Duration(t.Config.RecvTimeout)*time.Second {
			continue
		}
		if !c.Ready {
			continue
		}
		data, err := ts.TsAgentGetHostedAll(c.AgentID, 45*1024*1024)
		if err != nil {
			// The Teamserver interface does not expose a typed agent-not-found error.
			// A transient hosting error must not tombstone a live agent; the explicit
			// agent_remove path and the 30-minute stale transition own tombstoning.
			logWarn("hosted task lookup agent=%s: %v", c.AgentID, err)
			continue
		}
		if len(data) > 0 && c.Outstanding < 32 {
			if err := t.sendTask(c, data); err != nil {
				logWarn("task send agent=%s: %v", c.AgentID, err)
			}
		}
	}
}

func (t *TransportFeishuChat) sendTask(c *ConnectionState, data []byte) error {
	total := (len(data) + chunkRawSize - 1) / chunkRawSize
	if total < 1 {
		total = 1
	}
	if total > maxChunkTotal {
		return errors.New("task exceeds 45 MiB channel maximum")
	}
	msgID := newLogicalID(c.AgentID, "task")
	sum := hexSHA(data)
	for i := 0; i < total; i++ {
		lo := i * chunkRawSize
		hi := lo + chunkRawSize
		if hi > len(data) {
			hi = len(data)
		}
		e := Envelope{Version: 1, Protocol: protocolName, AgentID: c.AgentID, Direction: "listener_to_agent", CreatedBy: "listener", Kind: "task", MsgID: msgID, ChunkIndex: i, ChunkTotal: total, EncodedSize: len(data), SHA256: sum, Data: base64.StdEncoding.EncodeToString(data[lo:hi])}
		reply, err := t.Client.ReplyToHello(t.ctx, c.HelloID, uuidFor(msgID, i), e)
		if err != nil {
			return err
		}
		if reply.RootID != c.HelloID || reply.ParentID != c.HelloID || reply.ThreadID != c.ThreadID {
			return errors.New("task reply root/thread mismatch")
		}
		if i+1 < total {
			select {
			case <-t.ctx.Done():
				return t.ctx.Err()
			case <-time.After(250 * time.Millisecond):
			}
		}
	}
	c.Outstanding++
	return nil
}

func newLogicalID(agent, kind string) string {
	sum := sha256.Sum256([]byte(fmt.Sprintf("%s:%s:%d", agent, kind, time.Now().UnixNano())))
	return hex.EncodeToString(sum[:12])
}
func uuidFor(msg string, seq int) string {
	sum := sha256.Sum256([]byte(fmt.Sprintf("%s:%d", msg, seq)))
	return "fc-" + hex.EncodeToString(sum[:16])
}
func hexSHA(b []byte) string { s := sha256.Sum256(b); return hex.EncodeToString(s[:]) }

func (t *TransportFeishuChat) cleanupExpiredAssemblies() {
	cut := time.Now().Add(-time.Hour)
	t.mu.Lock()
	defer t.mu.Unlock()
	for k, a := range t.recvChunks {
		if a.CreatedAt.Before(cut) {
			delete(t.recvChunks, k)
		}
	}
}
func (t *TransportFeishuChat) cleanupStale(ts Teamserver) {
	cut := time.Now().Add(-30 * time.Minute)
	t.mu.RLock()
	var ids []string
	for id, c := range t.connections {
		if c.LastTickAt.Before(cut) {
			ids = append(ids, id)
		}
	}
	t.mu.RUnlock()
	for _, id := range ids {
		_ = t.markRemovedAgent(ts, id)
		_ = t.cleanupAgent(id)
	}
}

func (t *TransportFeishuChat) markRemovedAgent(ts Teamserver, id string) error {
	t.mu.Lock()
	t.removedAgents[id] = true
	if c := t.connections[id]; c != nil {
		c.Active = false
	}
	t.mu.Unlock()
	if err := ts.TsExtenderDataSave(t.Name, "removed_agent_"+id, []byte{1}); err != nil {
		return err
	}
	t.persistDurable()
	return nil
}
func (t *TransportFeishuChat) loadRemovedAgents(ts Teamserver) {
	keys, err := ts.TsExtenderDataKeys(t.Name)
	if err != nil {
		return
	}
	t.mu.Lock()
	defer t.mu.Unlock()
	for _, k := range keys {
		if strings.HasPrefix(k, "removed_agent_") {
			id := strings.TrimPrefix(k, "removed_agent_")
			if agentIDPattern.MatchString(id) {
				t.removedAgents[id] = true
			}
		}
	}
}

func (t *TransportFeishuChat) cleanupAgent(agentID string) error {
	t.mu.RLock()
	c := t.connections[agentID]
	t.mu.RUnlock()
	if c != nil {
		ch, err := t.Client.GetChat(t.ctx, c.ChatID)
		if err == nil && validProtocolChat(ch, marker(agentID, c.Generation), t.Resolved.TenantKey) {
			if err := t.cleanupVerifiedChat(ch, agentID); err != nil {
				return err
			}
		}
	}
	t.mu.Lock()
	delete(t.connections, agentID)
	for k := range t.recvChunks {
		if strings.HasPrefix(k, agentID+":") {
			delete(t.recvChunks, k)
		}
	}
	t.mu.Unlock()
	t.persistDurable()
	return nil
}
func (t *TransportFeishuChat) cleanupVerifiedChat(ch Chat, agentID string) error {
	m := markerPattern.FindStringSubmatch(ch.Name)
	if len(m) != 3 || m[1] != agentID || !validProtocolChat(ch, ch.Name, t.Resolved.TenantKey) {
		return errors.New("cleanup ownership proof failed")
	}
	return t.Client.DeleteChat(t.ctx, ch.ChatID, true)
}

func (t *TransportFeishuChat) persistDurable() {
	if t.statePath == "" {
		return
	}
	t.mu.RLock()
	d := durableState{ChatCursor: t.chatCursor, Connections: t.connections, Removed: t.removedAgents}
	b, err := json.Marshal(d)
	t.mu.RUnlock()
	if err != nil {
		return
	}
	_ = os.MkdirAll(filepath.Dir(t.statePath), 0700)
	tmp := t.statePath + ".tmp"
	if os.WriteFile(tmp, b, 0600) == nil {
		_ = os.Rename(tmp, t.statePath)
	}
}
func (t *TransportFeishuChat) loadDurable() {
	if t.statePath == "" {
		return
	}
	b, err := os.ReadFile(t.statePath)
	if err != nil {
		return
	}
	var d durableState
	if json.Unmarshal(b, &d) != nil {
		return
	}
	t.mu.Lock()
	if d.Connections != nil {
		t.connections = d.Connections
	}
	if d.Removed != nil {
		t.removedAgents = d.Removed
	}
	t.chatCursor = d.ChatCursor
	if t.chatCursor.SeenTokens == nil {
		t.chatCursor.SeenTokens = map[string]bool{}
	}
	for _, c := range t.connections {
		if c.ProcessedPhysical == nil {
			c.ProcessedPhysical = newBoundedSet()
		}
		if c.ProcessedLogical == nil {
			c.ProcessedLogical = newBoundedSet()
		}
		if c.ChatCursor.SeenTokens == nil {
			c.ChatCursor.SeenTokens = map[string]bool{}
		}
		if c.ThreadCursor.SeenTokens == nil {
			c.ThreadCursor.SeenTokens = map[string]bool{}
		}
	}
	t.mu.Unlock()
}
