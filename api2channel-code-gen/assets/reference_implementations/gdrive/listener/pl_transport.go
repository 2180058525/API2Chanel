package main

import (
	"context"
	"crypto/rand"
	"crypto/rc4"
	"encoding/base64"
	"encoding/binary"
	"encoding/hex"
	"errors"
	"fmt"
	"strings"
	"sync"
	"time"
)

// ==================== Logging Helpers ====================

const enableGDriveLog = true

func logInfo(format string, args ...interface{}) {
	if !enableGDriveLog {
		return
	}
	timestamp := time.Now().Format("2006-01-02 15:04:05.000")
	msg := fmt.Sprintf(format, args...)
	fmt.Printf("[%s] [GDrive] [INFO] %s\n", timestamp, msg)
}

func logDebug(format string, args ...interface{}) {
	if !enableGDriveLog {
		return
	}
	timestamp := time.Now().Format("2006-01-02 15:04:05.000")
	msg := fmt.Sprintf(format, args...)
	fmt.Printf("[%s] [GDrive] [DEBUG] %s\n", timestamp, msg)
}

func logError(format string, args ...interface{}) {
	if !enableGDriveLog {
		return
	}
	timestamp := time.Now().Format("2006-01-02 15:04:05.000")
	msg := fmt.Sprintf(format, args...)
	fmt.Printf("[%s] [GDrive] [ERROR] %s\n", timestamp, msg)
}

func logWarn(format string, args ...interface{}) {
	if !enableGDriveLog {
		return
	}
	timestamp := time.Now().Format("2006-01-02 15:04:05.000")
	msg := fmt.Sprintf(format, args...)
	fmt.Printf("[%s] [GDrive] [WARN] %s\n", timestamp, msg)
}

// TransportConfig holds the configuration for GDrive transport
type TransportConfig struct {
	Protocol string `json:"protocol"`

	// Google Drive API credentials
	RefreshToken string `json:"refresh_token"`
	ClientID     string `json:"client_id"`
	ClientSecret string `json:"client_secret"`
	FolderID     string `json:"folder_id"`

	// Polling configuration
	PollInterval int    `json:"poll_interval_sec"` // Poll interval in seconds, default 3
	ChunkSizeKiB int    `json:"chunk_size_kib"`    // Chunk size in KiB, default 10240
	RecvTimeout  int    `json:"recv_timeout_sec"`  // Receive timeout in seconds, default 180
	EncryptKey   string `json:"encrypt_key"`       // Encryption key (32 hex chars)
}

// ConnectionState tracks the state of a single agent connection
type ConnectionState struct {
	AgentID          string // Real Adaptix agent ID parsed from decrypted beat
	AgentType        string
	AgentFolderID    string
	UplinkFolderID   string
	DownlinkFolderID string

	CreatedAt  time.Time
	LastTickAt time.Time

	// Cancel function for this connection's goroutine
	cancel context.CancelFunc
}

type pendingHello struct {
	HelloFile      *DriveFileData
	AgentFolderID  string
	UplinkFolderID string
}

// chunkAssembly accumulates partial chunks for a message being reassembled
type chunkAssembly struct {
	Total     int
	Chunks    map[int][]byte
	CreatedAt time.Time
}

// TransportGDrive implements the GDrive transport
type TransportGDrive struct {
	Name   string
	Config TransportConfig
	Client *GDriveClient
	Active bool

	// Connection management
	connections   map[string]*ConnectionState // real agentID -> state
	processedIDs  map[string]bool             // Track processed file IDs (dedup)
	removedAgents map[string]bool             // Persisted tombstones for deleted agents
	chunkAssembly map[string]*chunkAssembly   // msg_id -> partial chunks from agent
	startedAt     time.Time                   // Listener start time
	mu            sync.RWMutex

	// Lifecycle
	ctx      context.Context
	cancel   context.CancelFunc
	stopChan chan struct{}
	wg       sync.WaitGroup
}

// Listener wraps the transport
type Listener struct {
	transport *TransportGDrive
}

const (
	defaultPollInterval    = 3
	defaultChunkSizeKiB    = 10 * 1024
	maxChunkSizeKiB        = 10 * 1024
	defaultRecvTimeout     = 180
	minProcessPollInterval = 3
	maxQuotaBackoff        = 60
	removedAgentPrefix     = "removed_agent_"
	chunkAssemblyTimeout   = 300 // seconds before orphan chunks expire
)

// App property keys used for file routing metadata
const (
	propDirection = "direction"
	propAgentID   = "agent_id"
	propMsgID     = "msg_id"
	propTaskID    = "task_id"
	propChunkIdx  = "chunk_index"
	propChunkTot  = "chunk_total"
	propCreatedBy = "created_by"
	propProto     = "adaptix_proto"

	dirHello       = "hello"
	dirServerHello = "server_hello"
	dirTask        = "task"
	dirResult      = "result"
	dirHeartbeat   = "heartbeat"

	createdByListener = "listener"
	createdByAgent    = "agent"
)

// generateMsgID generates a random message ID
func generateMsgID() string {
	b := make([]byte, 16)
	rand.Read(b)
	return hex.EncodeToString(b)
}

func removedAgentDataScope(listenerName string) string {
	return "beacon_listener_gdrive:" + listenerName
}

func processPollIntervalSeconds(configured int) int {
	if configured < minProcessPollInterval {
		return minProcessPollInterval
	}
	return configured
}

func isQuotaError(err error) bool {
	if err == nil {
		return false
	}
	msg := strings.ToLower(err.Error())
	return strings.Contains(msg, "quota") ||
		strings.Contains(msg, "rate limit") ||
		strings.Contains(msg, "rate_limit") ||
		strings.Contains(msg, "user-rate-limit") ||
		strings.Contains(msg, "too many requests") ||
		strings.Contains(msg, "error 403") ||
		strings.Contains(msg, "error 429")
}

func quotaBackoffSeconds(count int, base int) int {
	if base < minProcessPollInterval {
		base = minProcessPollInterval
	}
	if count < 1 {
		count = 1
	}
	backoff := base
	for i := 1; i < count; i++ {
		backoff *= 2
		if backoff >= maxQuotaBackoff {
			return maxQuotaBackoff
		}
	}
	return backoff
}

func min2(a, b int) int {
	if a < b {
		return a
	}
	return b
}

// Start starts the GDrive listener
func (t *TransportGDrive) Start(ts Teamserver) error {
	logInfo("========== Starting listener '%s' ==========", t.Name)
	logInfo("Listener config: FolderID=%s, PollInterval=%ds, ChunkSize=%dKiB, RecvTimeout=%ds",
		t.Config.FolderID, t.Config.PollInterval, t.Config.ChunkSizeKiB, t.Config.RecvTimeout)

	var err error

	// Initialize GDrive client
	logDebug("Initializing GDrive client (ClientID=%s...)", t.Config.ClientID[:min2(10, len(t.Config.ClientID))])
	t.ctx, t.cancel = context.WithCancel(context.Background())
	t.Client, err = NewGDriveClient(t.ctx, t.Config.RefreshToken, t.Config.ClientID, t.Config.ClientSecret)
	if err != nil {
		logError("Failed to initialize GDrive client: %v", err)
		return fmt.Errorf("failed to initialize GDrive client: %w", err)
	}
	logInfo("GDrive client initialized successfully")

	// Auto-create folder if not provided
	if t.Config.FolderID == "" {
		logInfo("No folder_id configured, auto-creating folder '%s'...", t.Name)
		folderID, createErr := t.Client.CreateFolder(t.Name)
		if createErr != nil {
			logError("Failed to auto-create folder '%s': %v", t.Name, createErr)
			return fmt.Errorf("failed to auto-create folder: %w", createErr)
		}
		t.Config.FolderID = folderID
		logInfo("Folder auto-created: id=%s", folderID)
	}

	// Verify API access
	logDebug("Verifying folder access: %s", t.Config.FolderID)
	err = t.Client.VerifyAccess(t.Config.FolderID)
	if err != nil {
		logError("Failed to verify folder access: %v", err)
		return fmt.Errorf("failed to verify folder access: %w", err)
	}
	logInfo("Folder '%s' access verified successfully", t.Config.FolderID)

	t.startedAt = time.Now()
	t.Active = true
	t.loadRemovedAgents(ts)
	logInfo("Listener '%s' is now ACTIVE (startedAt=%s), starting listen loop", t.Name, t.startedAt.Format(time.RFC3339))

	// Start main listen loop
	t.wg.Add(1)
	go t.listenLoop(ts)

	logInfo("Listener '%s' start complete", t.Name)
	return nil
}

// listenLoop is the main polling loop for detecting new clients
func (t *TransportGDrive) listenLoop(ts Teamserver) {
	defer t.wg.Done()
	defer logInfo("Listen loop exited")

	pollSeconds := processPollIntervalSeconds(t.Config.PollInterval)
	logInfo("Listen loop started (poll interval: %ds)", pollSeconds)
	ticker := time.NewTicker(time.Duration(pollSeconds) * time.Second)
	defer ticker.Stop()

	loopCount := 0
	quotaBackoffCount := 0

	for {
		select {
		case <-t.ctx.Done():
			logInfo("Listen loop: context cancelled, exiting")
			return
		case <-t.stopChan:
			logInfo("Listen loop: stop signal received, exiting")
			return
		case <-ticker.C:
			loopCount++
			logDebug("Poll cycle #%d: checking for new clients...", loopCount)

			helloFiles, err := t.checkNewClients()
			if err != nil {
				if isQuotaError(err) {
					quotaBackoffCount++
					backoff := quotaBackoffSeconds(quotaBackoffCount, pollSeconds)
					logWarn("Poll cycle #%d: Google API quota/rate limit hit (backoff=%ds): %v", loopCount, backoff, err)
					select {
					case <-t.ctx.Done():
						return
					case <-t.stopChan:
						return
					case <-time.After(time.Duration(backoff) * time.Second):
					}
					continue
				}
				quotaBackoffCount = 0
				logError("Poll cycle #%d: error checking new clients: %v", loopCount, err)
				continue
			}
			quotaBackoffCount = 0

			for _, pending := range helloFiles {
				logInfo("Poll cycle #%d: new hello detected! FileID=%s, Name=%s",
					loopCount, pending.HelloFile.ID, pending.HelloFile.Name)

				t.wg.Add(1)
				go func(candidate *pendingHello) {
					defer t.wg.Done()
					if err := t.handleNewConnection(ts, candidate); err != nil {
						logError("Failed to handle new connection from file %s: %v",
							candidate.HelloFile.ID, err)
						t.mu.Lock()
						delete(t.processedIDs, candidate.HelloFile.ID)
						t.mu.Unlock()
					}
				}(pending)
			}

			// Periodically clean up expired chunk assemblies
			if loopCount%10 == 0 {
				t.cleanupExpiredChunks()
			}
		}
	}
}

// checkNewClients discovers agent-id folders below the listener root, then
// treats a valid client_hello in that agent's uplink folder as the online event.
func (t *TransportGDrive) checkNewClients() ([]*pendingHello, error) {
	var helloFiles []*pendingHello
	folderPageToken := ""

	for {
		agentFolders, nextFolderToken, err := t.Client.ListFolders(t.Config.FolderID, folderPageToken)
		if err != nil {
			return nil, err
		}

		for _, agentFolder := range agentFolders {
			agentID := agentFolder.Name
			if agentID == "" || t.isRemovedAgent(agentID) {
				continue
			}

			t.mu.RLock()
			_, connected := t.connections[agentID]
			t.mu.RUnlock()
			if connected {
				continue
			}

			uplinkFolderID, err := t.Client.FindFolder(agentFolder.Id, "uplink")
			if err != nil {
				return nil, err
			}
			if uplinkFolderID == "" {
				continue
			}

			messagePageToken := ""
			for {
				files, nextMessageToken, err := t.Client.ListMessages(uplinkFolderID, messagePageToken)
				if err != nil {
					return nil, err
				}
				for _, file := range files {
					fd := ToDriveFileData(file)
					if fd == nil || fd.Properties == nil ||
						fd.Properties[propDirection] != dirHello ||
						fd.Properties[propCreatedBy] != createdByAgent ||
						fd.Properties[propAgentID] != agentID {
						continue
					}

					t.mu.Lock()
					processed := t.processedIDs[fd.ID]
					if !processed {
						t.processedIDs[fd.ID] = true
					}
					t.mu.Unlock()
					if processed {
						continue
					}

					helloFiles = append(helloFiles, &pendingHello{
						HelloFile:      fd,
						AgentFolderID:  agentFolder.Id,
						UplinkFolderID: uplinkFolderID,
					})
					break
				}
				if nextMessageToken == "" {
					break
				}
				messagePageToken = nextMessageToken
			}
		}

		if nextFolderToken == "" {
			break
		}
		folderPageToken = nextFolderToken
	}

	return helloFiles, nil
}

// handleNewConnection handles the handshake for a new agent connection
func (t *TransportGDrive) handleNewConnection(ts Teamserver, pending *pendingHello) error {
	helloFile := pending.HelloFile
	metadataAgentID := helloFile.Properties[propAgentID]
	logInfo("========== Handling new agent: agent=%s, file=%s ==========", metadataAgentID, helloFile.ID)

	// Download hello file body (Agent::BuildBeat already RC4-encrypted it with listener encrypt_key)
	beatData, err := t.Client.ReadMessage(helloFile.ID)
	if err != nil || len(beatData) < 8 {
		logError("handleNewConnection: agent=%s - invalid beat data (err=%v, len=%d)", metadataAgentID, err, len(beatData))
		t.Client.AcknowledgeMessage(helloFile.ID)
		return fmt.Errorf("invalid beat data in hello file")
	}

	// RC4 decrypt beat data using listener's encrypt_key.
	encKey, err := hex.DecodeString(t.Config.EncryptKey)
	if err != nil {
		logError("handleNewConnection: agent=%s - invalid encrypt_key: %v", metadataAgentID, err)
		t.Client.AcknowledgeMessage(helloFile.ID)
		return fmt.Errorf("invalid encrypt key: %w", err)
	}
	rc4crypt, err := rc4.NewCipher(encKey)
	if err != nil {
		logError("handleNewConnection: agent=%s - failed to create RC4 cipher: %v", metadataAgentID, err)
		t.Client.AcknowledgeMessage(helloFile.ID)
		return fmt.Errorf("failed to create RC4 cipher: %w", err)
	}
	decryptedBeat := make([]byte, len(beatData))
	rc4crypt.XORKeyStream(decryptedBeat, beatData)

	agentType := binary.BigEndian.Uint32(decryptedBeat[0:4])
	parsedAgentID := binary.BigEndian.Uint32(decryptedBeat[4:8])
	agentTypeStr := fmt.Sprintf("%08x", agentType)
	agentID := fmt.Sprintf("%08x", parsedAgentID)
	logInfo("handleNewConnection: parsed agent: metadata=%s, type=%s, id=%s, extra=%d bytes",
		metadataAgentID, agentTypeStr, agentID, len(decryptedBeat)-8)

	if metadataAgentID != agentID {
		logError("handleNewConnection: agent_id mismatch: metadata=%s decrypted=%s", metadataAgentID, agentID)
		t.Client.AcknowledgeMessage(helloFile.ID)
		return fmt.Errorf("agent_id mismatch: metadata=%s decrypted=%s", metadataAgentID, agentID)
	}

	if t.isRemovedAgent(agentID) {
		logWarn("handleNewConnection: agent=%s was removed previously; cleaning up", agentID)
		t.Client.AcknowledgeMessage(helloFile.ID)
		return nil
	}

	downlinkFolderID, err := t.Client.EnsureFolder(pending.AgentFolderID, "downlink")
	if err != nil {
		return fmt.Errorf("failed to create downlink folder: %w", err)
	}

	// Create server_hello in the listener-to-agent direction folder.
	logDebug("handleNewConnection: agent=%s - creating downlink/server_hello file...", agentID)
	serverHelloProps := map[string]string{
		propDirection: dirServerHello,
		propAgentID:   agentID,
		propCreatedBy: createdByListener,
	}
	_, err = t.Client.CreateNamedMessage(
		downlinkFolderID,
		"serverhello.bin",
		[]byte{},
		serverHelloProps,
	)
	if err != nil {
		logError("handleNewConnection: agent=%s - failed to create server_hello: %v", agentID, err)
		return fmt.Errorf("failed to create server_hello: %w", err)
	}
	logDebug("handleNewConnection: agent=%s - server_hello created", agentID)

	// The hello remains available for retry until the downlink and server hello
	// have both been created successfully.
	logDebug("handleNewConnection: agent=%s - deleting client_hello file %s", agentID, helloFile.ID)
	if err := t.Client.AcknowledgeMessage(helloFile.ID); err != nil {
		logWarn("handleNewConnection: agent=%s - failed to delete client_hello: %v", agentID, err)
	}

	// Create connection state
	logDebug("handleNewConnection: agent=%s - creating connection state...", agentID)
	connCtx, connCancel := context.WithCancel(t.ctx)
	conn := &ConnectionState{
		AgentID:          agentID,
		AgentType:        agentTypeStr,
		AgentFolderID:    pending.AgentFolderID,
		UplinkFolderID:   pending.UplinkFolderID,
		DownlinkFolderID: downlinkFolderID,
		CreatedAt:        time.Now(),
		LastTickAt:       time.Now(),
		cancel:           connCancel,
	}
	t.mu.Lock()
	// Cancel existing connection for this agent if any
	if oldConn, exists := t.connections[agentID]; exists {
		logInfo("handleNewConnection: agent=%s - cancelling old connection", agentID)
		if oldConn.cancel != nil {
			oldConn.cancel()
		}
	}
	t.connections[agentID] = conn
	connCount := len(t.connections)
	t.mu.Unlock()
	logDebug("handleNewConnection: agent=%s - connection state stored (total: %d)", agentID, connCount)

	// Register agent with teamserver
	if !ts.TsAgentIsExists(agentID) {
		logInfo("handleNewConnection: agent=%s - registering NEW agent (type=%s) with teamserver...",
			agentID, agentTypeStr)
		_, err = ts.TsAgentCreate(agentTypeStr, agentID, decryptedBeat[8:], t.Name, "gdrive", true)
		if err != nil {
			logError("handleNewConnection: agent=%s - failed to create agent: %v", agentID, err)
			t.closeConnection(agentID)
			return fmt.Errorf("failed to create agent: %w", err)
		}
		logInfo("handleNewConnection: agent=%s registered successfully", agentID)
	} else {
		logInfo("handleNewConnection: agent=%s already exists, reusing", agentID)
	}

	logInfo("handleNewConnection: agent=%s - connection established! Starting process loop", agentID)

	// Start connection processing loop
	t.wg.Add(1)
	go t.processConnection(ts, conn, connCtx)

	return nil
}

// processConnection handles ongoing communication for a single agent
func (t *TransportGDrive) processConnection(ts Teamserver, conn *ConnectionState, ctx context.Context) {
	defer t.wg.Done()
	defer logInfo("processConnection: agent=%s - process loop exited", conn.AgentID)

	pollSeconds := processPollIntervalSeconds(t.Config.PollInterval)
	logInfo("processConnection: agent=%s - process loop started (tick=%ds, timeout=%ds)",
		conn.AgentID, pollSeconds, t.Config.RecvTimeout)

	ticker := time.NewTicker(time.Duration(pollSeconds) * time.Second)
	defer ticker.Stop()

	timeoutCount := 0
	quotaBackoffCount := 0
	maxTimeouts := t.Config.RecvTimeout
	cycleCount := 0

	for {
		select {
		case <-ctx.Done():
			logInfo("processConnection: agent=%s - context cancelled, exiting", conn.AgentID)
			return
		case <-ticker.C:
			cycleCount++

			// Try to receive data from agent
			recvData, received, err := t.iRecv(conn)

			// A successful Drive list with no matching file is not a heartbeat.
			// Poll first so a heartbeat that arrived at the timeout boundary can
			// still refresh LastTickAt instead of being closed prematurely.
			if !received {
				lastTickAge := time.Since(conn.LastTickAt)
				if lastTickAge < 0 {
					lastTickAge = 0
				}
				if lastTickAge >= time.Duration(t.Config.RecvTimeout)*time.Second {
					logWarn("processConnection: agent=%s - CONNECTION TIMED OUT; last heartbeat %.1fs ago (limit=%ds)",
						conn.AgentID, lastTickAge.Seconds(), t.Config.RecvTimeout)
					t.closeConnection(conn.AgentID)
					return
				}
			}

			if err != nil {
				if errors.Is(err, context.Canceled) {
					logDebug("processConnection: agent=%s - context cancelled during recv, exiting", conn.AgentID)
					return
				}
				if isQuotaError(err) {
					quotaBackoffCount++
					backoff := quotaBackoffSeconds(quotaBackoffCount, pollSeconds)
					logWarn("processConnection: agent=%s - quota/rate limit (cycle #%d, backoff=%ds): %v",
						conn.AgentID, cycleCount, backoff, err)
					select {
					case <-ctx.Done():
						return
					case <-time.After(time.Duration(backoff) * time.Second):
					}
					continue
				}
				quotaBackoffCount = 0
				logError("processConnection: agent=%s - recv error (cycle #%d, timeout #%d/%d): %v",
					conn.AgentID, cycleCount, timeoutCount+1, maxTimeouts, err)
				timeoutCount++
				if timeoutCount >= maxTimeouts {
					logWarn("processConnection: agent=%s - CONNECTION TIMED OUT after %d cycles (%d seconds)",
						conn.AgentID, timeoutCount, maxTimeouts)
					t.closeConnection(conn.AgentID)
					return
				}
				continue
			}
			quotaBackoffCount = 0

			if received {
				if timeoutCount > 0 {
					logDebug("processConnection: agent=%s - resetting timeout counter (was %d)", conn.AgentID, timeoutCount)
				}
				timeoutCount = 0
				conn.LastTickAt = time.Now()
				if err := ts.TsAgentSetTick(conn.AgentID, t.Name); err != nil {
					logWarn("processConnection: agent=%s - agent tick failed, closing orphan: %v", conn.AgentID, err)
					t.markRemovedAgent(ts, conn.AgentID)
					t.closeConnection(conn.AgentID)
					return
				}

				if len(recvData) > 0 {
					logDebug("processConnection: agent=%s - received %d bytes, processing...", conn.AgentID, len(recvData))

					if err := ts.TsAgentProcessData(conn.AgentID, recvData); err != nil {
						logWarn("processConnection: agent=%s - data processing failed, closing orphan: %v", conn.AgentID, err)
						t.markRemovedAgent(ts, conn.AgentID)
						t.closeConnection(conn.AgentID)
						return
					}
					logDebug("processConnection: agent=%s - data processed, tick updated", conn.AgentID)
				} else {
					logDebug("processConnection: agent=%s - heartbeat received, tick updated", conn.AgentID)
				}
			}

			// Get data to send to agent
			sendData, err := ts.TsAgentGetHostedAll(conn.AgentID, 100*1024*1024) // 100 MB
			if err != nil {
				logWarn("processConnection: agent=%s - failed to get hosted tasks, closing orphan: %v", conn.AgentID, err)
				t.markRemovedAgent(ts, conn.AgentID)
				t.closeConnection(conn.AgentID)
				return
			}

			if len(sendData) > 0 {
				logDebug("processConnection: agent=%s - sending %d bytes", conn.AgentID, len(sendData))
				err = t.iSend(conn, sendData)
				if err != nil {
					logError("processConnection: agent=%s - send error: %v", conn.AgentID, err)
				} else {
					logDebug("processConnection: agent=%s - %d bytes sent", conn.AgentID, len(sendData))
				}
			}

			if cycleCount%30 == 0 {
				logDebug("processConnection: agent=%s - alive, cycles=%d, timeouts=%d/%d, lastTick=%s",
					conn.AgentID, cycleCount, timeoutCount, maxTimeouts,
					conn.LastTickAt.Format("15:04:05"))
			}
		}
	}
}

// makeTaskProps builds the base appProperties for a task file
func makeTaskProps(agentID string) map[string]string {
	return map[string]string{
		propDirection: dirTask,
		propAgentID:   agentID,
		propCreatedBy: createdByListener,
	}
}

// iSend sends data to the agent by creating task files
func (t *TransportGDrive) iSend(conn *ConnectionState, data []byte) error {
	logDebug("iSend: agent=%s - sending %d bytes", conn.AgentID, len(data))

	encoded := base64.StdEncoding.EncodeToString(data)
	chunkSizeBytes := t.Config.ChunkSizeKiB * 1024
	msgID := generateMsgID()

	// If data fits in one chunk, send as a single file
	if len(encoded) <= chunkSizeBytes {
		props := makeTaskProps(conn.AgentID)
		props[propMsgID] = msgID

		_, err := t.Client.CreateMessage(conn.DownlinkFolderID, []byte(encoded), props)
		if err != nil {
			logError("iSend: agent=%s - failed to create task file: %v", conn.AgentID, err)
			return fmt.Errorf("failed to create task file: %w", err)
		}
		logDebug("iSend: agent=%s - task file created, msgID=%s, size=%d", conn.AgentID, msgID, len(encoded))
		return nil
	}

	// Chunked send
	logInfo("iSend: agent=%s - oversized message (%d bytes), chunking...", conn.AgentID, len(encoded))
	return t.iSendChunked(conn, encoded, msgID)
}

// iSendChunked splits an encoded message across multiple task files
func (t *TransportGDrive) iSendChunked(conn *ConnectionState, encoded string, msgID string) error {
	chunkSizeBytes := t.Config.ChunkSizeKiB * 1024

	totalChunks := (len(encoded) + chunkSizeBytes - 1) / chunkSizeBytes
	logInfo("iSendChunked: agent=%s - splitting %d chars into %d chunks of %d bytes",
		conn.AgentID, len(encoded), totalChunks, chunkSizeBytes)

	for i := 0; i < totalChunks; i++ {
		start := i * chunkSizeBytes
		end := start + chunkSizeBytes
		if end > len(encoded) {
			end = len(encoded)
		}
		chunk := encoded[start:end]

		props := makeTaskProps(conn.AgentID)
		props[propMsgID] = msgID
		props[propChunkIdx] = fmt.Sprintf("%d", i)
		props[propChunkTot] = fmt.Sprintf("%d", totalChunks)

		_, err := t.Client.CreateMessage(conn.DownlinkFolderID, []byte(chunk), props)
		if err != nil {
			logError("iSendChunked: agent=%s - failed to create chunk %d/%d: %v",
				conn.AgentID, i+1, totalChunks, err)
			return fmt.Errorf("chunked send failed at chunk %d: %w", i, err)
		}
		logDebug("iSendChunked: agent=%s - chunk %d/%d created (%d bytes)",
			conn.AgentID, i+1, totalChunks, len(chunk))
	}

	logInfo("iSendChunked: agent=%s - all %d chunks sent", conn.AgentID, totalChunks)
	return nil
}

// iRecv receives data from the agent. The bool reports whether a message
// was consumed, including an empty heartbeat payload.
func (t *TransportGDrive) iRecv(conn *ConnectionState) ([]byte, bool, error) {
	// List files for this agent: results and heartbeats
	files, _, err := t.Client.ListMessages(conn.UplinkFolderID, "")
	if err != nil {
		return nil, false, fmt.Errorf("failed to list messages: %w", err)
	}

	for _, file := range files {
		fd := ToDriveFileData(file)
		if fd == nil || fd.Properties == nil {
			continue
		}

		// Only process files routed to this agent
		if fd.Properties[propAgentID] != conn.AgentID {
			continue
		}

		// Only process files created by agents
		if fd.Properties[propCreatedBy] != createdByAgent {
			continue
		}

		direction := fd.Properties[propDirection]

		// Skip if already processed
		if t.processedIDs[fd.ID] {
			continue
		}

		switch direction {
		case dirHeartbeat:
			// Process heartbeat: ack and update tick
			logDebug("iRecv: agent=%s - heartbeat file %s", conn.AgentID, fd.ID)
			t.processedIDs[fd.ID] = true
			t.Client.AcknowledgeMessage(fd.ID)
			return nil, true, nil

		case dirResult:
			// Check if this is a chunk
			chunkIdxStr := fd.Properties[propChunkIdx]
			chunkTotStr := fd.Properties[propChunkTot]

			if chunkIdxStr != "" && chunkTotStr != "" {
				// Handle chunked result
				return t.iRecvChunked(conn, fd)
			}

			// Single-file result
			logDebug("iRecv: agent=%s - result file %s", conn.AgentID, fd.ID)
			t.processedIDs[fd.ID] = true

			data, err := t.Client.ReadMessage(fd.ID)
			if err != nil {
				logError("iRecv: agent=%s - failed to read result: %v", conn.AgentID, err)
				return nil, false, err
			}

			// Ack: delete the result file
			t.Client.AcknowledgeMessage(fd.ID)

			// Decode from base64
			decoded, err := base64.StdEncoding.DecodeString(string(data))
			if err != nil {
				logError("iRecv: agent=%s - failed to decode result: %v", conn.AgentID, err)
				return nil, false, fmt.Errorf("failed to decode result: %w", err)
			}

			logDebug("iRecv: agent=%s - received %d bytes from result", conn.AgentID, len(decoded))
			return decoded, true, nil

		case dirHello:
			// Stale hello file — clean it up
			logDebug("iRecv: agent=%s - stale hello file %s, cleaning up", conn.AgentID, fd.ID)
			t.processedIDs[fd.ID] = true
			t.Client.AcknowledgeMessage(fd.ID)
			continue
		}
	}

	return nil, false, nil
}

// iRecvChunked handles reassembly of chunked result files
func (t *TransportGDrive) iRecvChunked(conn *ConnectionState, fd *DriveFileData) ([]byte, bool, error) {
	msgID := fd.Properties[propMsgID]
	chunkIdxStr := fd.Properties[propChunkIdx]
	chunkTotStr := fd.Properties[propChunkTot]

	var chunkIdx, chunkTotal int
	fmt.Sscanf(chunkIdxStr, "%d", &chunkIdx)
	fmt.Sscanf(chunkTotStr, "%d", &chunkTotal)

	logInfo("iRecvChunked: agent=%s - chunk %d/%d for msgID=%s", conn.AgentID, chunkIdx+1, chunkTotal, msgID)

	// Download chunk data
	data, err := t.Client.ReadMessage(fd.ID)
	if err != nil {
		logError("iRecvChunked: agent=%s - failed to read chunk: %v", conn.AgentID, err)
		return nil, false, err
	}

	// Ack this chunk
	t.processedIDs[fd.ID] = true
	t.Client.AcknowledgeMessage(fd.ID)

	// Store chunk
	t.mu.Lock()
	assembly, exists := t.chunkAssembly[msgID]
	if !exists {
		assembly = &chunkAssembly{
			Total:     chunkTotal,
			Chunks:    make(map[int][]byte),
			CreatedAt: time.Now(),
		}
		t.chunkAssembly[msgID] = assembly
	}
	assembly.Chunks[chunkIdx] = data
	t.mu.Unlock()

	// Check if all chunks received
	if len(assembly.Chunks) < assembly.Total {
		logDebug("iRecvChunked: agent=%s - have %d/%d chunks for msgID=%s",
			conn.AgentID, len(assembly.Chunks), assembly.Total, msgID)
		return nil, false, nil
	}

	// Assemble
	logInfo("iRecvChunked: agent=%s - all %d chunks for msgID=%s assembled",
		conn.AgentID, assembly.Total, msgID)

	var assembled []byte
	for i := 0; i < assembly.Total; i++ {
		chunk, ok := assembly.Chunks[i]
		if !ok {
			logError("iRecvChunked: agent=%s - missing chunk %d for msgID=%s",
				conn.AgentID, i, msgID)
			t.mu.Lock()
			delete(t.chunkAssembly, msgID)
			t.mu.Unlock()
			return nil, false, fmt.Errorf("missing chunk %d for msgID %s", i, msgID)
		}
		assembled = append(assembled, chunk...)
	}

	// Clean up assembly
	t.mu.Lock()
	delete(t.chunkAssembly, msgID)
	t.mu.Unlock()

	// Decode from base64
	decoded, err := base64.StdEncoding.DecodeString(string(assembled))
	if err != nil {
		logError("iRecvChunked: agent=%s - failed to decode assembled result: %v", conn.AgentID, err)
		return nil, false, fmt.Errorf("failed to decode assembled result: %w", err)
	}

	logInfo("iRecvChunked: agent=%s - assembled %d bytes from %d chunks",
		conn.AgentID, len(decoded), assembly.Total)
	return decoded, true, nil
}

// cleanupExpiredChunks removes chunk assemblies that have timed out
func (t *TransportGDrive) cleanupExpiredChunks() {
	t.mu.Lock()
	defer t.mu.Unlock()

	now := time.Now()
	for msgID, assembly := range t.chunkAssembly {
		if now.Sub(assembly.CreatedAt).Seconds() > chunkAssemblyTimeout {
			logWarn("cleanupExpiredChunks: removing expired assembly msgID=%s (age=%s)",
				msgID, now.Sub(assembly.CreatedAt).Round(time.Second))
			delete(t.chunkAssembly, msgID)
		}
	}
}

// closeConnection cleans up a connection and its associated files
func (t *TransportGDrive) closeConnection(agentID string) {
	logInfo("closeConnection: agent=%s - cleaning up...", agentID)

	t.mu.Lock()
	conn, exists := t.connections[agentID]
	if !exists {
		t.mu.Unlock()
		logWarn("closeConnection: agent=%s - no active connection found", agentID)
		return
	}

	// Cancel connection context
	if conn.cancel != nil {
		conn.cancel()
	}

	delete(t.connections, agentID)
	remaining := len(t.connections)
	t.mu.Unlock()

	// Keep the agent/uplink/downlink hierarchy across transient disconnects.
	// Permanent Teamserver removal is handled by cleanupAgent.
	logInfo("closeConnection: agent=%s - connection closed (remaining: %d, lifetime: %s)",
		agentID, remaining, time.Since(conn.CreatedAt).Round(time.Second))
}

func (t *TransportGDrive) cleanupAgent(agentID string) error {
	if agentID == "" {
		return fmt.Errorf("agent_id is required")
	}

	var agentFolderID string
	t.mu.RLock()
	if conn, exists := t.connections[agentID]; exists {
		agentFolderID = conn.AgentFolderID
	}
	t.mu.RUnlock()

	t.markRemovedAgent(Ts, agentID)
	t.closeConnection(agentID)

	if agentFolderID == "" {
		var err error
		agentFolderID, err = t.Client.FindFolder(t.Config.FolderID, agentID)
		if err != nil {
			return fmt.Errorf("failed to find agent folder %s: %w", agentID, err)
		}
	}
	if agentFolderID == "" {
		logInfo("cleanupAgent: agent=%s - folder already absent", agentID)
		return nil
	}
	if err := t.Client.AcknowledgeMessage(agentFolderID); err != nil {
		return fmt.Errorf("failed to delete agent folder %s: %w", agentID, err)
	}
	logInfo("cleanupAgent: agent=%s - deleted folder %s and its children", agentID, agentFolderID)
	return nil
}

func (t *TransportGDrive) loadRemovedAgents(ts Teamserver) {
	scope := removedAgentDataScope(t.Name)
	keys, err := ts.TsExtenderDataKeys(scope)
	if err != nil {
		logWarn("loadRemovedAgents: failed to load keys for %s: %v", scope, err)
		return
	}

	loaded := 0
	t.mu.Lock()
	if t.removedAgents == nil {
		t.removedAgents = make(map[string]bool)
	}
	for _, key := range keys {
		if !strings.HasPrefix(key, removedAgentPrefix) {
			continue
		}
		agentID := strings.TrimPrefix(key, removedAgentPrefix)
		if agentID == "" {
			continue
		}
		t.removedAgents[agentID] = true
		loaded++
	}
	t.mu.Unlock()

	logInfo("loadRemovedAgents: loaded %d removed-agent tombstones", loaded)
}

func (t *TransportGDrive) markRemovedAgent(ts Teamserver, agentID string) {
	if agentID == "" {
		return
	}

	t.mu.Lock()
	if t.removedAgents == nil {
		t.removedAgents = make(map[string]bool)
	}
	alreadyMarked := t.removedAgents[agentID]
	t.removedAgents[agentID] = true
	t.mu.Unlock()

	if alreadyMarked {
		return
	}

	key := removedAgentPrefix + agentID
	if err := ts.TsExtenderDataSave(removedAgentDataScope(t.Name), key, []byte("1")); err != nil {
		logWarn("markRemovedAgent: failed to persist removed agent %s: %v", agentID, err)
		return
	}
	logInfo("markRemovedAgent: persisted removed agent tombstone for %s", agentID)
}

func (t *TransportGDrive) isRemovedAgent(agentID string) bool {
	t.mu.RLock()
	removed := t.removedAgents[agentID]
	t.mu.RUnlock()
	return removed
}

// Stop stops the GDrive listener
func (t *TransportGDrive) Stop() error {
	if !t.Active {
		logWarn("Stop: listener '%s' is already inactive", t.Name)
		return nil
	}

	logInfo("========== Stopping listener '%s' ==========", t.Name)

	t.Active = false

	// Signal stop (non-blocking)
	logDebug("Stop: signalling stop channel...")
	select {
	case <-t.stopChan:
		logDebug("Stop: stopChan already closed")
	default:
		close(t.stopChan)
	}

	// Cancel context
	if t.cancel != nil {
		t.cancel()
		logDebug("Stop: context cancelled")
	}

	// Close all connections
	t.mu.Lock()
	agentIDs := make([]string, 0, len(t.connections))
	for agentID := range t.connections {
		agentIDs = append(agentIDs, agentID)
	}
	t.mu.Unlock()

	logInfo("Stop: closing %d active connections...", len(agentIDs))
	for _, agentID := range agentIDs {
		t.closeConnection(agentID)
	}

	// Wait for goroutines
	logDebug("Stop: waiting for all goroutines to exit...")
	t.wg.Wait()
	logDebug("Stop: all goroutines exited")

	logInfo("Stop: listener '%s' stopped successfully", t.Name)
	return nil
}
