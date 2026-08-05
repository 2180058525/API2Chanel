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
	"io"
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
	protocolName          = "feishugroupchat"
	listenerName          = "BeaconFeishuGroupChat"
	defaultPollInterval   = 5
	defaultRecvTimeout    = 600
	chunkRawSize          = 105207
	maxChunkTotal         = 2048
	maxLogicalSize        = 215463936
	maxAssembliesPerAgent = 8
	maxActiveAgents       = 256
	maxOutstanding        = 256
	resumeOutstanding     = 192
	maxResidualIDs        = 4096
)

var enableFeishuGroupChatLog = true

func logInfo(f string, a ...any) {
	if enableFeishuGroupChatLog {
		log.Printf("[FeishuGroupChat][INFO] "+f, a...)
	}
}
func logDebug(f string, a ...any) {
	if enableFeishuGroupChatLog {
		log.Printf("[FeishuGroupChat][DEBUG] "+f, a...)
	}
}
func logWarn(f string, a ...any) {
	if enableFeishuGroupChatLog {
		log.Printf("[FeishuGroupChat][WARN] "+f, a...)
	}
}
func logError(f string, a ...any) {
	if enableFeishuGroupChatLog {
		log.Printf("[FeishuGroupChat][ERROR] "+f, a...)
	}
}

var agentIDPattern = regexp.MustCompile(`^[0-9a-f]{8}$`)
var chatNamePattern = regexp.MustCompile(`^fsgc1-a-([0-9a-f]{8})-g-([0-9]+)$`)

type TransportConfig struct {
	Protocol     string `json:"protocol"`
	AppID        string `json:"app_id"`
	AppSecret    string `json:"app_secret"`
	PollInterval int    `json:"poll_interval_sec"`
	RecvTimeout  int    `json:"recv_timeout_sec"`
	EncryptKey   string `json:"encrypt_key"`
}

func validNormalizedConfig(c TransportConfig) error {
	if c.Protocol != protocolName || c.AppID == "" || c.AppSecret == "" {
		return errors.New("invalid canonical protocol or credential set")
	}
	if c.PollInterval < 3 || c.PollInterval > 60 || c.RecvTimeout < 600 || c.RecvTimeout > 3600 {
		return errors.New("listener tuning values out of range")
	}
	if len(c.EncryptKey) != 32 {
		return errors.New("runtime encryption key unavailable")
	}
	if _, err := hex.DecodeString(c.EncryptKey); err != nil {
		return errors.New("runtime encryption key invalid")
	}
	return nil
}

type ResolvedTransportState struct {
	ListenerID string `json:"listener_id"`
	TenantKey  string `json:"tenant_key"`
	Generation int    `json:"generation"`
}

type Envelope struct {
	Version       int     `json:"v"`
	Protocol      string  `json:"protocol"`
	ListenerID    string  `json:"listener_id"`
	Generation    int     `json:"generation"`
	AgentID       string  `json:"agent_id"`
	Direction     string  `json:"direction"`
	CreatedBy     string  `json:"created_by"`
	Kind          string  `json:"kind"`
	MsgID         string  `json:"msg_id"`
	CorrelationID *string `json:"correlation_id"`
	CreatedAt     string  `json:"created_at"`
	ExpiresAt     string  `json:"expires_at"`
	ChunkIndex    int     `json:"chunk_index"`
	ChunkTotal    int     `json:"chunk_total"`
	PayloadSize   int64   `json:"payload_size"`
	ChunkSize     int     `json:"chunk_size"`
	Encoding      string  `json:"encoding"`
	PayloadSHA256 string  `json:"payload_sha256"`
	ChunkSHA256   string  `json:"chunk_sha256"`
	Data          string  `json:"data"`
}

type scopeRecord struct {
	ListenerID, TenantKey, Topology, MarkerHash, CredentialIdentity, State string
	Generation                                                             int
	UpdatedAt                                                              time.Time
}
type agentRecord struct {
	AgentID, ChatID, HelloMsgID, Status string
	Generation                          int
	LastSeenAt, RemovedAt               time.Time
	Outstanding                         int
}
type outboxRecord struct {
	LogicalKey, EnvelopeHash, PayloadHash, SerializedEnvelope, CreateState, PhysicalID, LastError string
	ChunkIndex, AttemptCount                                                                      int
	NextRetryAt                                                                                   time.Time
}
type inboxRecord struct {
	LogicalKey, EnvelopeHash, ChatID, State string
	FirstSeenAt                             time.Time
}
type assemblyRecord struct {
	LogicalKey, PayloadSHA256, TempPath, State string
	ChunkTotal                                 int
	PayloadSize                                int64
	Seen                                       []bool
	ChunkHashes                                []string
	PartSizes                                  []int
	ObjectIDs                                  []string
	ExpiresAt                                  time.Time
}
type deliveredRecord struct {
	PayloadSHA256, UpperLayerReceipt string
	DeliveredAt, RetentionUntil      time.Time
}
type cleanupRecord struct {
	MessageID, LogicalKey, Operation, LastError, TerminalState string
	RetryCount                                                 int
	NextRetryAt                                                time.Time
}
type pollRecord struct {
	ChatID, Cursor, HighWaterTime, HighWaterID string
	RecentIDs                                  map[string]int64
	LastFullReconciliation                     time.Time
}
type tombstoneRecord struct {
	AgentID, CleanupState     string
	Generation                int
	RemovedAt, RetentionUntil time.Time
}

type durableState struct {
	ScopeState             map[string]scopeRecord     `json:"scope_state"`
	AgentState             map[string]agentRecord     `json:"agent_state"`
	OutboxIntents          map[string]outboxRecord    `json:"outbox_intents"`
	InboxPhysical          map[string]inboxRecord     `json:"inbox_physical"`
	Assemblies             map[string]assemblyRecord  `json:"assemblies"`
	Delivered              map[string]deliveredRecord `json:"delivered"`
	CleanupQueue           map[string]cleanupRecord   `json:"cleanup_queue"`
	PollCheckpoints        map[string]pollRecord      `json:"poll_checkpoints"`
	RemovedAgentTombstones map[string]tombstoneRecord `json:"removed_agent_tombstones"`
}

func newDurableState() durableState {
	return durableState{
		ScopeState: map[string]scopeRecord{}, AgentState: map[string]agentRecord{},
		OutboxIntents: map[string]outboxRecord{}, InboxPhysical: map[string]inboxRecord{},
		Assemblies: map[string]assemblyRecord{}, Delivered: map[string]deliveredRecord{},
		CleanupQueue: map[string]cleanupRecord{}, PollCheckpoints: map[string]pollRecord{},
		RemovedAgentTombstones: map[string]tombstoneRecord{},
	}
}

type ConnectionState struct {
	AgentID, AgentType, ChatID, HelloMsgID string
	Generation                             int
	Active, Ready                          bool
	LastTickAt                             time.Time
}

type TransportFeishuGroupChat struct {
	Name          string
	Config        TransportConfig
	Resolved      ResolvedTransportState
	Client        *APIClient
	Active        bool
	connections   map[string]*ConnectionState
	removedAgents map[string]bool
	store         durableState
	startedAt     time.Time
	ctx           context.Context
	cancel        context.CancelFunc
	stopChan      chan struct{}
	wg            sync.WaitGroup
	mu            sync.RWMutex
	statePath     string
}

func newTransport(name string, c TransportConfig) *TransportFeishuGroupChat {
	return &TransportFeishuGroupChat{
		Name: name, Config: c, connections: map[string]*ConnectionState{},
		removedAgents: map[string]bool{}, store: newDurableState(), stopChan: make(chan struct{}),
	}
}

func listenerDataFromTransport(t *TransportFeishuGroupChat, status string) adaptix.ListenerData {
	return adaptix.ListenerData{BindHost: "N/A", BindPort: "N/A", AgentAddr: "Feishu Open API", Status: status, Protocol: protocolName}
}

func deriveListenerID(appID string) string {
	sum := sha256.Sum256([]byte(protocolName + "\x00" + appID))
	return hex.EncodeToString(sum[:16])
}
func chatName(agentID string, generation int) string {
	return fmt.Sprintf("fsgc1-a-%s-g-%d", agentID, generation)
}
func chatDescription(listenerID, agentID string, generation int) string {
	return fmt.Sprintf("fsgc1|listener=%s|agent=%s|generation=%d", listenerID, agentID, generation)
}

func (t *TransportFeishuGroupChat) Start(ts Teamserver) error {
	t.mu.Lock()
	if t.Active {
		t.mu.Unlock()
		return errors.New("listener already active")
	}
	t.ctx, t.cancel = context.WithCancel(context.Background())
	t.stopChan = make(chan struct{})
	t.Client = NewAPIClient(t.Config.AppID, t.Config.AppSecret)
	t.Resolved.ListenerID = deriveListenerID(t.Config.AppID)
	t.Resolved.Generation = 1
	t.startedAt = time.Now().UTC()
	t.statePath = filepath.Join(ListenerDataDir, "feishugroupchat_"+safeName(t.Name)+"_state.json")
	t.mu.Unlock()

	if err := t.Client.ExchangeToken(t.ctx, false); err != nil {
		return err
	}
	t.loadDurable()
	t.loadRemovedAgents(ts)
	t.resumeCleanup()
	t.cleanupChunkAssemblies()
	if err := t.discoveryCycle(ts); err != nil && IsForbidden(err) {
		return err
	}
	t.mu.Lock()
	t.Active = true
	t.mu.Unlock()
	t.wg.Add(1)
	go t.listenLoop(ts)
	logInfo("listener started id=%s generation=%d", t.Resolved.ListenerID, t.Resolved.Generation)
	return nil
}

func (t *TransportFeishuGroupChat) Stop() error {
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
	return t.persistDurable()
}

func (t *TransportFeishuGroupChat) listenLoop(ts Teamserver) {
	defer t.wg.Done()
	poll := time.NewTicker(time.Duration(t.Config.PollInterval) * time.Second)
	maintenance := time.NewTicker(time.Minute)
	defer poll.Stop()
	defer maintenance.Stop()
	for {
		select {
		case <-t.ctx.Done():
			return
		case <-poll.C:
			if err := t.discoveryCycle(ts); err != nil {
				logWarn("discovery: %v", err)
			}
			t.processConnections(ts)
			t.resumeCleanup()
			_ = t.persistDurable()
		case <-maintenance.C:
			t.cleanupChunkAssemblies()
			t.cleanupStale(ts)
		}
	}
}

func safeName(s string) string {
	return regexp.MustCompile(`[^A-Za-z0-9_.-]`).ReplaceAllString(s, "_")
}

func (t *TransportFeishuGroupChat) discoveryCycle(ts Teamserver) error {
	cp := t.store.PollCheckpoints["chat_scan"]
	cursor := cp.Cursor
	seenTokens := map[string]bool{}
	deadline := time.Now().Add(8 * time.Second)
	for pages := 0; pages < 5 && time.Now().Before(deadline); pages++ {
		page, err := t.Client.ListChatsPage(t.ctx, cursor)
		if err != nil {
			if IsCursorError(err) {
				cursor, cp.Cursor = "", ""
				continue
			}
			return err
		}
		for _, listed := range page.Items {
			m := chatNamePattern.FindStringSubmatch(listed.Name)
			if len(m) != 3 {
				continue
			}
			generation, err := strconv.Atoi(m[2])
			if err != nil {
				continue
			}
			full, err := t.Client.GetChat(t.ctx, listed.ChatID)
			if err != nil || !t.validProtocolChat(full, m[1], generation) {
				continue
			}
			if t.Resolved.TenantKey == "" && full.TenantKey != "" {
				t.Resolved.TenantKey = full.TenantKey
				scope := t.store.ScopeState[t.Resolved.ListenerID]
				scope.ListenerID = t.Resolved.ListenerID
				scope.TenantKey = full.TenantKey
				scope.Topology = "listener_agent_carrier"
				scope.Generation = t.Resolved.Generation
				scope.MarkerHash = shortHash(chatDescription(t.Resolved.ListenerID, m[1], generation))
				scope.CredentialIdentity = shortHash(t.Config.AppID)
				scope.State = "active"
				scope.UpdatedAt = time.Now().UTC()
				t.store.ScopeState[t.Resolved.ListenerID] = scope
				_ = t.persistDurable()
			}
			if err := t.scanChat(ts, full, m[1], generation); err != nil {
				logWarn("chat scan chat=%s agent=%s: %v", full.ChatID, m[1], err)
			}
		}
		if !page.HasMore {
			cp.Cursor = ""
			cp.LastFullReconciliation = time.Now().UTC()
			t.store.PollCheckpoints["chat_scan"] = cp
			return nil
		}
		if page.NextToken == "" || page.NextToken == cursor || seenTokens[page.NextToken] {
			cp.Cursor = ""
			t.store.PollCheckpoints["chat_scan"] = cp
			return errors.New("chat cursor fault; checkpoint reset")
		}
		seenTokens[page.NextToken] = true
		cursor, cp.Cursor = page.NextToken, page.NextToken
		t.store.PollCheckpoints["chat_scan"] = cp
		_ = t.persistDurable()
	}
	return nil
}

func (t *TransportFeishuGroupChat) validProtocolChat(ch Chat, agentID string, generation int) bool {
	if ch.ChatID == "" || ch.Name != chatName(agentID, generation) ||
		ch.Description != chatDescription(t.Resolved.ListenerID, agentID, generation) ||
		ch.ChatMode != "group" || ch.ChatType != "private" || ch.GroupMessageType != "chat" {
		return false
	}
	if ch.ChatStatus != "" && ch.ChatStatus != "normal" {
		return false
	}
	return t.Resolved.TenantKey == "" || ch.TenantKey == "" || ch.TenantKey == t.Resolved.TenantKey
}

func (t *TransportFeishuGroupChat) scanChat(ts Teamserver, ch Chat, agentID string, generation int) error {
	if t.removedAgents[agentID] {
		return t.cleanupVerifiedChat(ch, agentID, generation)
	}
	domain := "messages:" + ch.ChatID
	cp := t.store.PollCheckpoints[domain]
	if cp.RecentIDs == nil {
		cp.RecentIDs = map[string]int64{}
	}
	cursor, start := cp.Cursor, ""
	if cursor == "" && cp.HighWaterTime != "" {
		if milliseconds, err := strconv.ParseInt(cp.HighWaterTime, 10, 64); err == nil && milliseconds > 120000 {
			seconds := milliseconds / 1000
			if seconds > 120 {
				start = strconv.FormatInt(seconds-120, 10)
			}
		}
	}
	seenTokens := map[string]bool{}
	deadline := time.Now().Add(8 * time.Second)
	for pages := 0; pages < 8 && time.Now().Before(deadline); pages++ {
		page, err := t.Client.ListMessagesPage(t.ctx, ch.ChatID, cursor, start)
		if err != nil {
			if IsCursorError(err) {
				cursor, cp.Cursor = "", ""
				continue
			}
			return err
		}
		for _, listed := range page.Items {
			if listed.MessageID == "" || listed.ChatID != ch.ChatID || listed.MsgType != "text" || listed.Deleted {
				continue
			}
			if observed, ok := t.store.InboxPhysical[ch.ChatID+":"+listed.MessageID]; ok &&
				strings.HasPrefix(observed.State, "delivery_committed") {
				_ = t.runCleanup(listed.MessageID)
				continue
			}
			if _, delivered := t.store.Delivered["physical:"+ch.ChatID+":"+listed.MessageID]; delivered {
				continue
			}
			full, observation, err := t.Client.GetMessage(t.ctx, listed.MessageID)
			if err != nil || observation != MessagePresent {
				continue
			}
			var env Envelope
			envelopeText, err := decodeEnvelopeContent(full.Body.Content, &env)
			if err != nil {
				t.quarantine(ch.ChatID, full.MessageID, "malformed text wrapper or Envelope")
				continue
			}
			if !t.inboundCandidate(env, agentID, generation) {
				continue
			}
			if err := validateEnvelope(env, envelopeText); err != nil {
				t.quarantine(ch.ChatID, full.MessageID, err.Error())
				continue
			}
			if err := t.recordObservation(ch.ChatID, full.MessageID, env, envelopeText); err != nil {
				return err
			}
			switch env.Kind {
			case "hello":
				if err := t.acceptHello(ts, ch, full, env); err != nil {
					logWarn("hello rejected message=%s: %v", full.MessageID, err)
				}
			case "heartbeat", "result", "file_chunk":
				conn := t.connections[agentID]
				if conn != nil && conn.Active && conn.ChatID == ch.ChatID {
					if err := t.handleUplink(ts, conn, full, env); err != nil {
						logWarn("uplink message=%s: %v", full.MessageID, err)
					}
				}
			}
			advanceHighWater(&cp, full)
			cp.RecentIDs[full.MessageID] = time.Now().Unix()
			trimRecent(cp.RecentIDs, maxResidualIDs)
			t.store.PollCheckpoints[domain] = cp
			_ = t.persistDurable()
		}
		if !page.HasMore {
			cp.Cursor = ""
			cp.LastFullReconciliation = time.Now().UTC()
			t.store.PollCheckpoints[domain] = cp
			return nil
		}
		if page.NextToken == "" || page.NextToken == cursor || seenTokens[page.NextToken] {
			cp.Cursor = ""
			t.store.PollCheckpoints[domain] = cp
			return errors.New("message cursor fault; checkpoint reset")
		}
		seenTokens[page.NextToken] = true
		cursor, cp.Cursor = page.NextToken, page.NextToken
		t.store.PollCheckpoints[domain] = cp
		_ = t.persistDurable()
	}
	return nil
}

func (t *TransportFeishuGroupChat) inboundCandidate(e Envelope, agentID string, generation int) bool {
	return e.Version == 1 && e.Protocol == protocolName && e.ListenerID == t.Resolved.ListenerID &&
		e.Generation == generation && e.AgentID == agentID && e.Direction == "agent_to_listener" &&
		e.CreatedBy == "agent"
}

func validateEnvelope(e Envelope, serialized string) error {
	if e.Version != 1 || e.Protocol != protocolName || !agentIDPattern.MatchString(e.AgentID) ||
		e.ListenerID == "" || e.Generation < 1 || e.MsgID == "" || e.Encoding != "base64" {
		return errors.New("invalid envelope identity")
	}
	if e.Direction != "agent_to_listener" && e.Direction != "listener_to_agent" {
		return errors.New("invalid direction")
	}
	if (e.Direction == "agent_to_listener") != (e.CreatedBy == "agent") {
		return errors.New("direction/creator mismatch")
	}
	if e.ChunkTotal < 1 || e.ChunkTotal > maxChunkTotal || e.ChunkIndex < 0 || e.ChunkIndex >= e.ChunkTotal ||
		e.PayloadSize < 0 || e.PayloadSize > maxLogicalSize || e.ChunkSize < 0 || e.ChunkSize > chunkRawSize {
		return errors.New("invalid chunk bounds")
	}
	if len(serialized) >= maxTextMessageBytes {
		return errors.New("Envelope exceeds parser/request bound")
	}
	created, err1 := time.Parse(time.RFC3339, e.CreatedAt)
	expires, err2 := time.Parse(time.RFC3339, e.ExpiresAt)
	if err1 != nil || err2 != nil || !expires.After(created) || time.Now().After(expires) {
		return errors.New("invalid or expired envelope time")
	}
	part, err := base64.StdEncoding.Strict().DecodeString(e.Data)
	if err != nil || len(part) != e.ChunkSize || hexSHA(part) != e.ChunkSHA256 {
		return errors.New("chunk encoding/size/hash mismatch")
	}
	return nil
}

func (t *TransportFeishuGroupChat) recordObservation(chatID, messageID string, e Envelope, serialized string) error {
	key := chatID + ":" + messageID
	t.store.InboxPhysical[key] = inboxRecord{
		LogicalKey: logicalKey(e), EnvelopeHash: hexSHA([]byte(serialized)),
		ChatID: chatID, State: "validated", FirstSeenAt: time.Now().UTC(),
	}
	return t.persistDurable()
}

func (t *TransportFeishuGroupChat) quarantine(chatID, messageID, reason string) {
	t.store.InboxPhysical[chatID+":"+messageID] = inboxRecord{
		ChatID: chatID, State: "quarantined:" + reason, FirstSeenAt: time.Now().UTC(),
	}
	_ = t.persistDurable()
}

func (t *TransportFeishuGroupChat) acceptHello(ts Teamserver, ch Chat, msg Message, env Envelope) error {
	if env.Kind != "hello" || env.ChunkIndex != 0 || env.ChunkTotal != 1 || env.ChunkSize == 0 {
		return errors.New("invalid clienthello")
	}
	beat, err := base64.StdEncoding.Strict().DecodeString(env.Data)
	if err != nil {
		return err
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
		return errors.New("chat/envelope/decrypted AgentID mismatch")
	}
	if t.removedAgents[agentID] {
		return errors.New("removed agent tombstone")
	}
	if !ts.TsAgentIsExists(agentID) {
		if _, err := ts.TsAgentCreate(agentType, agentID, plain[8:], t.Name, "feishugroupchat", true); err != nil {
			return err
		}
	}
	now := time.Now().UTC()
	t.store.AgentState[agentID] = agentRecord{AgentID: agentID, ChatID: ch.ChatID, HelloMsgID: msg.MessageID, Status: "registered", Generation: env.Generation, LastSeenAt: now}
	t.store.Delivered[logicalMessageKey(env)] = deliveredRecord{PayloadSHA256: env.PayloadSHA256, UpperLayerReceipt: "TsAgentCreate", DeliveredAt: now, RetentionUntil: now.Add(24 * time.Hour)}
	if err := t.persistDurable(); err != nil {
		return err
	}
	correlation := env.MsgID
	serverHello := newEnvelope(t.Resolved, agentID, "listener_to_agent", "listener", "server_hello", newLogicalID(agentID, "serverhello"), &correlation, nil, 0, 1, nil)
	if _, err := t.sendEnvelope(ch.ChatID, serverHello); err != nil {
		return err
	}
	conn := &ConnectionState{AgentID: agentID, AgentType: agentType, ChatID: ch.ChatID, HelloMsgID: msg.MessageID, Generation: env.Generation, Active: true, Ready: true, LastTickAt: now}
	t.connections[agentID] = conn
	ar := t.store.AgentState[agentID]
	ar.Status = "active"
	t.store.AgentState[agentID] = ar
	if err := t.queueACK(ch.ChatID, msg.MessageID, env); err != nil {
		return err
	}
	logInfo("agent registered agent=%s chat=%s generation=%d", agentID, ch.ChatID, env.Generation)
	return nil
}

func (t *TransportFeishuGroupChat) handleUplink(ts Teamserver, c *ConnectionState, msg Message, env Envelope) error {
	if env.AgentID != c.AgentID || env.Generation != c.Generation {
		return errors.New("connection fencing mismatch")
	}
	if _, ok := t.store.Delivered[logicalMessageKey(env)]; ok {
		return t.queueACK(c.ChatID, msg.MessageID, env)
	}
	if env.Kind == "heartbeat" {
		if env.ChunkSize != 0 || env.PayloadSize != 0 || env.Data != "" {
			return errors.New("heartbeat must be empty")
		}
		if err := ts.TsAgentSetTick(c.AgentID, t.Name); err != nil {
			return err
		}
		now := time.Now().UTC()
		c.LastTickAt = now
		ar := t.store.AgentState[c.AgentID]
		ar.LastSeenAt = now
		t.store.AgentState[c.AgentID] = ar
		t.store.Delivered[logicalMessageKey(env)] = deliveredRecord{PayloadSHA256: env.PayloadSHA256, UpperLayerReceipt: "TsAgentSetTick", DeliveredAt: now, RetentionUntil: now.Add(24 * time.Hour)}
		return t.queueACK(c.ChatID, msg.MessageID, env)
	}
	if env.Kind == "result" {
		if env.CorrelationID == nil || !t.hasTaskOutbox(c.AgentID, *env.CorrelationID) {
			return errors.New("result has unknown task correlation")
		}
	}
	complete, data, ids, err := t.acceptChunk(c.AgentID, env, msg.MessageID)
	if err != nil || !complete {
		return err
	}
	if err := ts.TsAgentProcessData(c.AgentID, data); err != nil {
		return err
	}
	now := time.Now().UTC()
	t.store.Delivered[logicalMessageKey(env)] = deliveredRecord{PayloadSHA256: env.PayloadSHA256, UpperLayerReceipt: "TsAgentProcessData", DeliveredAt: now, RetentionUntil: now.Add(24 * time.Hour)}
	ar := t.store.AgentState[c.AgentID]
	if ar.Outstanding > 0 {
		ar.Outstanding--
	}
	ar.LastSeenAt = now
	t.store.AgentState[c.AgentID] = ar
	if err := t.persistDurable(); err != nil {
		return err
	}
	for _, id := range ids {
		if err := t.queueACK(c.ChatID, id, env); err != nil {
			logWarn("queue ACK message=%s: %v", id, err)
		}
	}
	return ts.TsAgentSetTick(c.AgentID, t.Name)
}

func newEnvelope(resolved ResolvedTransportState, agentID, direction, creator, kind, msgID string, correlation *string, payload []byte, index, total int, full []byte) Envelope {
	now := time.Now().UTC()
	if full == nil {
		full = payload
	}
	return Envelope{
		Version: 1, Protocol: protocolName, ListenerID: resolved.ListenerID, Generation: resolved.Generation,
		AgentID: agentID, Direction: direction, CreatedBy: creator, Kind: kind, MsgID: msgID,
		CorrelationID: correlation, CreatedAt: now.Format(time.RFC3339), ExpiresAt: now.Add(24 * time.Hour).Format(time.RFC3339),
		ChunkIndex: index, ChunkTotal: total, PayloadSize: int64(len(full)), ChunkSize: len(payload),
		Encoding: "base64", PayloadSHA256: hexSHA(full), ChunkSHA256: hexSHA(payload),
		Data: base64.StdEncoding.EncodeToString(payload),
	}
}

func splitPayload(resolved ResolvedTransportState, agentID, direction, creator, kind, msgID string, correlation *string, payload []byte) ([]Envelope, error) {
	if len(payload) > maxLogicalSize {
		return nil, errors.New("logical payload exceeds 105207*2048 bytes")
	}
	total := (len(payload) + chunkRawSize - 1) / chunkRawSize
	if total == 0 {
		total = 1
	}
	out := make([]Envelope, 0, total)
	for i := 0; i < total; i++ {
		lo, hi := i*chunkRawSize, (i+1)*chunkRawSize
		if lo > len(payload) {
			lo = len(payload)
		}
		if hi > len(payload) {
			hi = len(payload)
		}
		out = append(out, newEnvelope(resolved, agentID, direction, creator, kind, msgID, correlation, payload[lo:hi], i, total, payload))
	}
	return out, nil
}

func (t *TransportFeishuGroupChat) sendEnvelope(chatID string, env Envelope) (Message, error) {
	raw, err := json.Marshal(env)
	if err != nil {
		return Message{}, err
	}
	key := logicalKey(env)
	recordKey := fmt.Sprintf("%s:%d", logicalMessageKey(env), env.ChunkIndex)
	t.store.OutboxIntents[recordKey] = outboxRecord{
		LogicalKey: key, EnvelopeHash: hexSHA(raw), PayloadHash: env.PayloadSHA256,
		SerializedEnvelope: string(raw), CreateState: "intent_committed", ChunkIndex: env.ChunkIndex,
	}
	if err := t.persistDurable(); err != nil {
		return Message{}, err
	}
	msg, err := t.Client.SendMessage(t.ctx, chatID, uuidFor(key, env.ChunkIndex), env)
	if err != nil {
		r := t.store.OutboxIntents[recordKey]
		r.AttemptCount++
		r.LastError = err.Error()
		t.store.OutboxIntents[recordKey] = r
		_ = t.persistDurable()
		return Message{}, err
	}
	r := t.store.OutboxIntents[recordKey]
	r.PhysicalID, r.CreateState = msg.MessageID, "created"
	t.store.OutboxIntents[recordKey] = r
	if err := t.persistDurable(); err != nil {
		return Message{}, err
	}
	verified, obs, err := t.Client.GetMessage(t.ctx, msg.MessageID)
	if err != nil || obs != MessagePresent || verified.ChatID != chatID {
		return Message{}, errors.New("created message direct-get verification failed")
	}
	var roundtrip Envelope
	if _, err := decodeEnvelopeContent(verified.Body.Content, &roundtrip); err != nil || logicalKey(roundtrip) != key {
		return Message{}, errors.New("created message two-stage round-trip failed")
	}
	return msg, nil
}

func (t *TransportFeishuGroupChat) sendTask(c *ConnectionState, data []byte) error {
	ar := t.store.AgentState[c.AgentID]
	if ar.Outstanding >= maxOutstanding {
		return nil
	}
	msgID := newLogicalID(c.AgentID, "task")
	envs, err := splitPayload(t.Resolved, c.AgentID, "listener_to_agent", "listener", "task", msgID, nil, data)
	if err != nil {
		return err
	}
	for i, env := range envs {
		if _, err := t.sendEnvelope(c.ChatID, env); err != nil {
			return err
		}
		if i+1 < len(envs) {
			select {
			case <-t.ctx.Done():
				return t.ctx.Err()
			case <-time.After(250 * time.Millisecond):
			}
		}
	}
	ar.Outstanding++
	t.store.AgentState[c.AgentID] = ar
	return t.persistDurable()
}

func (t *TransportFeishuGroupChat) acceptChunk(agentID string, env Envelope, objectID string) (bool, []byte, []string, error) {
	part, err := base64.StdEncoding.Strict().DecodeString(env.Data)
	if err != nil || len(part) != env.ChunkSize || hexSHA(part) != env.ChunkSHA256 {
		return false, nil, nil, errors.New("chunk decode/hash mismatch")
	}
	key := agentID + ":" + env.MsgID
	a, ok := t.store.Assemblies[key]
	if !ok {
		count := 0
		for k := range t.store.Assemblies {
			if strings.HasPrefix(k, agentID+":") {
				count++
			}
		}
		if count >= maxAssembliesPerAgent {
			return false, nil, nil, errors.New("assembly limit reached")
		}
		temp, err := os.CreateTemp(filepath.Dir(t.statePath), "fsgc-assembly-*")
		if err != nil {
			return false, nil, nil, err
		}
		path := temp.Name()
		temp.Close()
		a = assemblyRecord{LogicalKey: key, PayloadSHA256: env.PayloadSHA256, TempPath: path, State: "receiving",
			ChunkTotal: env.ChunkTotal, PayloadSize: env.PayloadSize, Seen: make([]bool, env.ChunkTotal),
			ChunkHashes: make([]string, env.ChunkTotal), PartSizes: make([]int, env.ChunkTotal),
			ObjectIDs: make([]string, env.ChunkTotal), ExpiresAt: time.Now().Add(24 * time.Hour)}
	}
	if a.ChunkTotal != env.ChunkTotal || a.PayloadSize != env.PayloadSize || a.PayloadSHA256 != env.PayloadSHA256 {
		a.State = "quarantined_conflict"
		t.store.Assemblies[key] = a
		_ = t.persistDurable()
		return false, nil, nil, errors.New("conflicting assembly metadata")
	}
	if a.Seen[env.ChunkIndex] {
		if a.ChunkHashes[env.ChunkIndex] != env.ChunkSHA256 || a.PartSizes[env.ChunkIndex] != len(part) {
			a.State = "quarantined_conflict"
			t.store.Assemblies[key] = a
			_ = t.persistDurable()
			return false, nil, nil, errors.New("conflicting duplicate chunk")
		}
		return false, nil, nil, nil
	}
	f, err := os.OpenFile(a.TempPath, os.O_WRONLY, 0600)
	if err != nil {
		return false, nil, nil, err
	}
	offset := int64(env.ChunkIndex) * int64(chunkRawSize)
	_, err = f.WriteAt(part, offset)
	closeErr := f.Close()
	if err != nil {
		return false, nil, nil, err
	}
	if closeErr != nil {
		return false, nil, nil, closeErr
	}
	a.Seen[env.ChunkIndex], a.ChunkHashes[env.ChunkIndex] = true, env.ChunkSHA256
	a.PartSizes[env.ChunkIndex], a.ObjectIDs[env.ChunkIndex] = len(part), objectID
	t.store.Assemblies[key] = a
	if err := t.persistDurable(); err != nil {
		return false, nil, nil, err
	}
	for _, seen := range a.Seen {
		if !seen {
			return false, nil, nil, nil
		}
	}
	return t.finalizeChunkAssembly(key)
}

func (t *TransportFeishuGroupChat) finalizeChunkAssembly(key string) (bool, []byte, []string, error) {
	a, ok := t.store.Assemblies[key]
	if !ok {
		return false, nil, nil, errors.New("assembly missing")
	}
	var total int64
	for i, seen := range a.Seen {
		if !seen {
			return false, nil, nil, nil
		}
		if i+1 < a.ChunkTotal && a.PartSizes[i] != chunkRawSize {
			return false, nil, nil, errors.New("non-final chunk stride mismatch")
		}
		if a.PartSizes[i] < 0 || a.PartSizes[i] > chunkRawSize {
			return false, nil, nil, errors.New("chunk size out of range")
		}
		total += int64(a.PartSizes[i])
	}
	if total != a.PayloadSize {
		return false, nil, nil, errors.New("assembled size mismatch")
	}
	f, err := os.Open(a.TempPath)
	if err != nil {
		return false, nil, nil, err
	}
	h := sha256.New()
	if _, err := io.Copy(h, f); err != nil {
		f.Close()
		return false, nil, nil, err
	}
	f.Close()
	if hex.EncodeToString(h.Sum(nil)) != a.PayloadSHA256 {
		return false, nil, nil, errors.New("assembled hash mismatch")
	}
	data, err := os.ReadFile(a.TempPath)
	if err != nil {
		return false, nil, nil, err
	}
	if int64(len(data)) != a.PayloadSize {
		return false, nil, nil, errors.New("assembled file length mismatch")
	}
	ids := append([]string(nil), a.ObjectIDs...)
	a.State = "assembled"
	t.store.Assemblies[key] = a
	if err := t.persistDurable(); err != nil {
		return false, nil, nil, err
	}
	_ = os.Remove(a.TempPath)
	delete(t.store.Assemblies, key)
	return true, data, ids, t.persistDurable()
}

func (t *TransportFeishuGroupChat) cleanupChunkAssemblies() {
	now := time.Now()
	for key, a := range t.store.Assemblies {
		if now.After(a.ExpiresAt) {
			a.State = "orphan_cleanup"
			t.store.Assemblies[key] = a
			_ = t.persistDurable()
			_ = os.Remove(a.TempPath)
			delete(t.store.Assemblies, key)
		}
	}
	_ = t.persistDurable()
}

func (t *TransportFeishuGroupChat) queueACK(chatID, messageID string, env Envelope) error {
	if _, ok := t.store.Delivered[logicalMessageKey(env)]; !ok {
		return errors.New("delivery commit missing before ACK")
	}
	t.store.CleanupQueue[messageID] = cleanupRecord{MessageID: messageID, LogicalKey: logicalMessageKey(env), Operation: "delete_message", NextRetryAt: time.Now()}
	physicalKey := chatID + ":" + messageID
	observed := t.store.InboxPhysical[physicalKey]
	observed.LogicalKey = logicalMessageKey(env)
	observed.ChatID = chatID
	observed.State = "delivery_committed_cleanup_queued"
	t.store.InboxPhysical[physicalKey] = observed
	if err := t.persistDurable(); err != nil {
		return err
	}
	return t.runCleanup(messageID)
}

func (t *TransportFeishuGroupChat) runCleanup(messageID string) error {
	r, ok := t.store.CleanupQueue[messageID]
	if !ok || r.TerminalState != "" || time.Now().Before(r.NextRetryAt) {
		return nil
	}
	err := t.Client.DeleteMessage(t.ctx, messageID)
	if err == nil {
		_, observation, getErr := t.Client.GetMessage(t.ctx, messageID)
		if getErr == nil && (observation == MessageAbsent || observation == MessageDeleted) {
			r.TerminalState = "physical_ack"
			t.store.CleanupQueue[messageID] = r
			t.store.Delivered["physical:"+messageID] = deliveredRecord{UpperLayerReceipt: "physical_ack", DeliveredAt: time.Now(), RetentionUntil: time.Now().Add(24 * time.Hour)}
			return t.persistDurable()
		}
	}
	r.RetryCount++
	if err != nil {
		r.LastError = err.Error()
	}
	backoff := []time.Duration{time.Second, 2 * time.Second, 4 * time.Second, 8 * time.Second, 16 * time.Second, 30 * time.Second, time.Minute, 2 * time.Minute, 5 * time.Minute}
	if r.RetryCount >= 12 {
		r.TerminalState = "logical_ack"
	} else {
		idx := r.RetryCount - 1
		if idx >= len(backoff) {
			idx = len(backoff) - 1
		}
		r.NextRetryAt = time.Now().Add(backoff[idx])
	}
	t.store.CleanupQueue[messageID] = r
	return t.persistDurable()
}

func (t *TransportFeishuGroupChat) hasTaskOutbox(agentID, msgID string) bool {
	needle := fmt.Sprintf("%s:%s:%d:%s:listener_to_agent:%s:", protocolName, t.Resolved.ListenerID, t.Resolved.Generation, agentID, msgID)
	for _, record := range t.store.OutboxIntents {
		if strings.HasPrefix(record.LogicalKey, needle) {
			return true
		}
	}
	return false
}

func (t *TransportFeishuGroupChat) resumeCleanup() {
	ids := make([]string, 0, len(t.store.CleanupQueue))
	for id := range t.store.CleanupQueue {
		ids = append(ids, id)
	}
	sort.Strings(ids)
	for _, id := range ids {
		_ = t.runCleanup(id)
	}
}

func (t *TransportFeishuGroupChat) processConnections(ts Teamserver) {
	ids := make([]string, 0, len(t.connections))
	for id, c := range t.connections {
		if c.Active {
			ids = append(ids, id)
		}
	}
	sort.Strings(ids)
	for _, id := range ids {
		c := t.connections[id]
		if !ts.TsAgentIsExists(id) || time.Since(c.LastTickAt) > time.Duration(t.Config.RecvTimeout)*time.Second {
			continue
		}
		ar := t.store.AgentState[id]
		if ar.Outstanding >= maxOutstanding {
			ar.Status = "backpressure"
			t.store.AgentState[id] = ar
			continue
		}
		if ar.Status == "backpressure" {
			if ar.Outstanding > resumeOutstanding {
				continue
			}
			ar.Status = "active"
			t.store.AgentState[id] = ar
		}
		data, err := ts.TsAgentGetHostedAll(id, maxLogicalSize)
		if err != nil {
			logWarn("hosted task lookup agent=%s: %v", id, err)
			continue
		}
		if len(data) > 0 {
			if err := t.sendTask(c, data); err != nil {
				logWarn("task send agent=%s: %v", id, err)
			}
		}
	}
}

func (t *TransportFeishuGroupChat) cleanupStale(ts Teamserver) {
	cut := time.Now().Add(-30 * time.Minute)
	for id, c := range t.connections {
		if c.LastTickAt.Before(cut) {
			c.Active = false
			ar := t.store.AgentState[id]
			ar.Status = "stale_drain"
			t.store.AgentState[id] = ar
			logWarn("agent entered stale drain agent=%s; chat retained for bounded recovery", id)
		}
	}
	_ = t.persistDurable()
}

func (t *TransportFeishuGroupChat) markRemovedAgent(ts Teamserver, id string) error {
	now := time.Now().UTC()
	t.removedAgents[id] = true
	t.store.RemovedAgentTombstones[id] = tombstoneRecord{AgentID: id, Generation: t.Resolved.Generation, RemovedAt: now, RetentionUntil: now.Add(30 * 24 * time.Hour), CleanupState: "committed"}
	if c := t.connections[id]; c != nil {
		c.Active = false
	}
	if err := t.persistDurable(); err != nil {
		return err
	}
	return ts.TsExtenderDataSave(t.Name, "removed_agent_"+id, []byte{1})
}

func (t *TransportFeishuGroupChat) loadRemovedAgents(ts Teamserver) {
	keys, err := ts.TsExtenderDataKeys(t.Name)
	if err != nil {
		return
	}
	for _, key := range keys {
		if strings.HasPrefix(key, "removed_agent_") {
			id := strings.TrimPrefix(key, "removed_agent_")
			if agentIDPattern.MatchString(id) {
				t.removedAgents[id] = true
			}
		}
	}
	for id := range t.store.RemovedAgentTombstones {
		t.removedAgents[id] = true
	}
}

func (t *TransportFeishuGroupChat) cleanupAgent(agentID string) error {
	ar, ok := t.store.AgentState[agentID]
	if !ok || ar.ChatID == "" {
		delete(t.connections, agentID)
		return t.persistDurable()
	}
	ch, err := t.Client.GetChat(t.ctx, ar.ChatID)
	if err != nil {
		return err
	}
	if !t.validProtocolChat(ch, agentID, ar.Generation) {
		return errors.New("cleanup ownership proof failed")
	}
	if err := t.cleanupVerifiedChat(ch, agentID, ar.Generation); err != nil {
		return err
	}
	delete(t.connections, agentID)
	ar.Status = "removed"
	ar.RemovedAt = time.Now().UTC()
	t.store.AgentState[agentID] = ar
	return t.persistDurable()
}

func (t *TransportFeishuGroupChat) cleanupVerifiedChat(ch Chat, agentID string, generation int) error {
	if !t.validProtocolChat(ch, agentID, generation) {
		return errors.New("cleanup exact marker mismatch")
	}
	cursor, seen := "", map[string]bool{}
	for {
		page, err := t.Client.ListMessagesPage(t.ctx, ch.ChatID, cursor, "")
		if err != nil {
			return err
		}
		for _, m := range page.Items {
			var env Envelope
			text, err := decodeEnvelopeContent(m.Body.Content, &env)
			if err != nil || !t.inboundCandidate(env, agentID, generation) || validateEnvelope(env, text) != nil {
				continue
			}
			if _, ok := t.store.Delivered[logicalMessageKey(env)]; ok {
				_ = t.queueACK(ch.ChatID, m.MessageID, env)
			}
		}
		if !page.HasMore {
			break
		}
		if page.NextToken == "" || seen[page.NextToken] {
			return errors.New("cleanup pagination cursor fault")
		}
		seen[page.NextToken], cursor = true, page.NextToken
	}
	return t.Client.DeleteChat(t.ctx, ch.ChatID)
}

func (t *TransportFeishuGroupChat) persistDurable() error {
	if t.statePath == "" {
		return nil
	}
	t.mu.RLock()
	raw, err := json.Marshal(t.store)
	t.mu.RUnlock()
	if err != nil {
		return err
	}
	if err := os.MkdirAll(filepath.Dir(t.statePath), 0700); err != nil {
		return err
	}
	tmp := t.statePath + ".tmp"
	if err := os.WriteFile(tmp, raw, 0600); err != nil {
		return err
	}
	return os.Rename(tmp, t.statePath)
}

func (t *TransportFeishuGroupChat) loadDurable() {
	raw, err := os.ReadFile(t.statePath)
	if err != nil {
		return
	}
	var state durableState
	if json.Unmarshal(raw, &state) != nil {
		return
	}
	t.store = state
	if t.store.ScopeState == nil {
		t.store = newDurableState()
		return
	}
	for id, rec := range t.store.AgentState {
		if rec.Status == "active" && rec.ChatID != "" {
			t.connections[id] = &ConnectionState{AgentID: id, ChatID: rec.ChatID, HelloMsgID: rec.HelloMsgID, Generation: rec.Generation, Active: true, Ready: true, LastTickAt: rec.LastSeenAt}
		}
	}
	if rec, ok := t.store.ScopeState[t.Resolved.ListenerID]; ok {
		t.Resolved.TenantKey = rec.TenantKey
		if rec.Generation > 0 {
			t.Resolved.Generation = rec.Generation
		}
	} else {
		now := time.Now().UTC()
		t.store.ScopeState[t.Resolved.ListenerID] = scopeRecord{ListenerID: t.Resolved.ListenerID, Topology: "listener_agent_carrier", Generation: 1, CredentialIdentity: shortHash(t.Config.AppID), State: "active", UpdatedAt: now}
	}
}

func logicalKey(e Envelope) string {
	return fmt.Sprintf("%s:%s:%d:%s:%s:%s:%d", e.Protocol, e.ListenerID, e.Generation, e.AgentID, e.Direction, e.MsgID, e.ChunkIndex)
}
func logicalMessageKey(e Envelope) string {
	return fmt.Sprintf("%s:%s:%d:%s:%s:%s", e.Protocol, e.ListenerID, e.Generation, e.AgentID, e.Direction, e.MsgID)
}
func newLogicalID(agent, kind string) string {
	sum := sha256.Sum256([]byte(fmt.Sprintf("%s:%s:%d", agent, kind, time.Now().UnixNano())))
	return hex.EncodeToString(sum[:16])
}
func uuidFor(logical string, index int) string {
	sum := sha256.Sum256([]byte(fmt.Sprintf("%s:%d", logical, index)))
	return "fsgc-" + hex.EncodeToString(sum[:16])
}
func hexSHA(b []byte) string    { sum := sha256.Sum256(b); return hex.EncodeToString(sum[:]) }
func shortHash(s string) string { sum := sha256.Sum256([]byte(s)); return hex.EncodeToString(sum[:6]) }

func advanceHighWater(cp *pollRecord, m Message) {
	if m.CreateTime > cp.HighWaterTime || (m.CreateTime == cp.HighWaterTime && m.MessageID > cp.HighWaterID) {
		cp.HighWaterTime, cp.HighWaterID = m.CreateTime, m.MessageID
	}
}
func trimRecent(m map[string]int64, limit int) {
	if len(m) <= limit {
		return
	}
	type kv struct {
		key string
		at  int64
	}
	items := make([]kv, 0, len(m))
	for k, v := range m {
		items = append(items, kv{k, v})
	}
	sort.Slice(items, func(i, j int) bool { return items[i].at < items[j].at })
	for i := 0; i < len(items)-limit; i++ {
		delete(m, items[i].key)
	}
}
