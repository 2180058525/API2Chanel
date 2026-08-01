package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"regexp"
	"time"

	adaptix "github.com/Adaptix-Framework/axc2"
)

type Teamserver interface {
	TsAgentIsExists(agentId string) bool
	TsAgentCreate(agentCrc string, agentId string, beat []byte, listenerName string, ExternalIP string, Async bool) (adaptix.AgentData, error)
	TsAgentProcessData(agentId string, bodyData []byte) error
	TsAgentSetTick(agentId string, listenerName string) error
	TsAgentGetHostedAll(agentId string, maxDataSize int) ([]byte, error)
	TsExtenderDataSave(extenderName string, key string, value []byte) error
	TsExtenderDataKeys(extenderName string) ([]string, error)
}

type PluginListener struct{}

var (
	ModuleDir       string
	ListenerDataDir string
	Ts              Teamserver
)

func InitPlugin(ts any, moduleDir string, listenerDir string) adaptix.PluginListener {
	ModuleDir = moduleDir
	ListenerDataDir = listenerDir
	Ts = ts.(Teamserver)
	logInfo("[InitPlugin] GDrive listener plugin initialized (moduleDir=%s, listenerDir=%s)", moduleDir, listenerDir)
	return &PluginListener{}
}

func (p *PluginListener) Create(name string, config string, customData []byte) (adaptix.ExtenderListener, adaptix.ListenerData, []byte, error) {
	var (
		listener     *Listener
		listenerData adaptix.ListenerData
		conf         TransportConfig
		customdData  []byte
		err          error
	)

	if customData == nil {
		logInfo("[Create] Creating NEW listener '%s'...", name)
		logDebug("[Create] Raw config JSON: %s", config)

		if err = validConfig(config); err != nil {
			logError("[Create] Config validation FAILED: %v", err)
			return nil, listenerData, customdData, err
		}
		logDebug("[Create] Config validation passed")

		err = json.Unmarshal([]byte(config), &conf)
		if err != nil {
			logError("[Create] Failed to parse config JSON: %v", err)
			return nil, listenerData, customdData, err
		}

		// Set defaults
		if conf.PollInterval <= 0 {
			conf.PollInterval = defaultPollInterval
			logDebug("[Create] PollInterval defaulted to %ds", defaultPollInterval)
		} else if conf.PollInterval < minProcessPollInterval {
			logWarn("[Create] PollInterval=%ds is below minimum, clamping to %ds", conf.PollInterval, minProcessPollInterval)
			conf.PollInterval = minProcessPollInterval
		}
		if conf.ChunkSizeKiB <= 0 {
			conf.ChunkSizeKiB = defaultChunkSizeKiB
			logDebug("[Create] ChunkSizeKiB defaulted to %d", defaultChunkSizeKiB)
		} else if conf.ChunkSizeKiB > maxChunkSizeKiB {
			logWarn("[Create] ChunkSizeKiB=%d exceeds max, clamping to %d", conf.ChunkSizeKiB, maxChunkSizeKiB)
			conf.ChunkSizeKiB = maxChunkSizeKiB
		}
		if conf.RecvTimeout <= 0 {
			conf.RecvTimeout = defaultRecvTimeout
			logDebug("[Create] RecvTimeout defaulted to %ds", defaultRecvTimeout)
		}
		conf.Protocol = "gdrive"

		if conf.FolderID == "" {
			logInfo("[Create] No folder_id configured, auto-creating folder '%s'...", name)
			ctx, cancel := context.WithTimeout(context.Background(), 60*time.Second)
			client, clientErr := NewGDriveClient(ctx, conf.RefreshToken, conf.ClientID, conf.ClientSecret)
			if clientErr != nil {
				cancel()
				logError("[Create] Failed to initialize GDrive client for folder auto-create: %v", clientErr)
				return nil, listenerData, customdData, fmt.Errorf("failed to initialize GDrive client: %w", clientErr)
			}
			folderID, createErr := client.CreateFolder(name)
			cancel()
			if createErr != nil {
				logError("[Create] Failed to auto-create folder '%s': %v", name, createErr)
				return nil, listenerData, customdData, fmt.Errorf("failed to auto-create folder: %w", createErr)
			}
			conf.FolderID = folderID
			logInfo("[Create] Folder auto-created for listener '%s': %s", name, folderID)
		}

		logInfo("[Create] Listener config: FolderID=%s, PollInterval=%ds, ChunkSize=%dKiB, RecvTimeout=%ds, EncryptKey.len=%d",
			conf.FolderID, conf.PollInterval, conf.ChunkSizeKiB, conf.RecvTimeout, len(conf.EncryptKey))

	} else {
		logInfo("[Create] Restoring listener '%s' from persisted customData...", name)
		err = json.Unmarshal(customData, &conf)
		if err != nil {
			logError("[Create] Failed to parse customData: %v", err)
			return nil, listenerData, customdData, err
		}
		logInfo("[Create] Listener restored: Protocol=%s, FolderID=%s", conf.Protocol, conf.FolderID)
	}

	transport := &TransportGDrive{
		Name:          name,
		Config:        conf,
		Active:        false,
		connections:   make(map[string]*ConnectionState),
		processedIDs:  make(map[string]bool),
		removedAgents: make(map[string]bool),
		chunkAssembly: make(map[string]*chunkAssembly),
		stopChan:      make(chan struct{}),
	}

	listenerData = adaptix.ListenerData{
		BindHost:  "N/A",
		BindPort:  "N/A",
		AgentAddr: "Google Drive API",
		Status:    "Stopped",
		Protocol:  "gdrive",
	}

	var buffer bytes.Buffer
	err = json.NewEncoder(&buffer).Encode(transport.Config)
	if err != nil {
		logError("[Create] Failed to serialize customData: %v", err)
		return nil, listenerData, customdData, err
	}
	customdData = buffer.Bytes()

	listener = &Listener{transport: transport}
	logInfo("[Create] Listener '%s' created successfully", name)

	return listener, listenerData, customdData, nil
}

func (l *Listener) Start() error {
	logInfo("[Start] Starting listener '%s'...", l.transport.Name)
	return l.transport.Start(Ts)
}

func (l *Listener) Edit(config string) (adaptix.ListenerData, []byte, error) {
	var (
		listenerData adaptix.ListenerData
		conf         TransportConfig
		customdData  []byte
		err          error
	)

	err = json.Unmarshal([]byte(config), &conf)
	if err != nil {
		logError("[Edit] Failed to parse config JSON: %v", err)
		return listenerData, customdData, err
	}

	logInfo("[Edit] Editing listener '%s'...", l.transport.Name)

	// Update editable fields
	if conf.FolderID != "" {
		logDebug("[Edit] FolderID: '%s' -> '%s'", l.transport.Config.FolderID, conf.FolderID)
		l.transport.Config.FolderID = conf.FolderID
	}
	if conf.PollInterval > 0 {
		pollInterval := conf.PollInterval
		if pollInterval < minProcessPollInterval {
			logWarn("[Edit] PollInterval=%ds is below minimum, clamping to %ds", pollInterval, minProcessPollInterval)
			pollInterval = minProcessPollInterval
		}
		logDebug("[Edit] PollInterval: %d -> %d", l.transport.Config.PollInterval, pollInterval)
		l.transport.Config.PollInterval = pollInterval
	}
	if conf.ChunkSizeKiB > 0 {
		chunkSize := conf.ChunkSizeKiB
		if chunkSize > maxChunkSizeKiB {
			logWarn("[Edit] ChunkSizeKiB=%d exceeds max, clamping to %d", chunkSize, maxChunkSizeKiB)
			chunkSize = maxChunkSizeKiB
		}
		logDebug("[Edit] ChunkSizeKiB: %d -> %d", l.transport.Config.ChunkSizeKiB, chunkSize)
		l.transport.Config.ChunkSizeKiB = chunkSize
	}
	if conf.RecvTimeout > 0 {
		logDebug("[Edit] RecvTimeout: %d -> %d", l.transport.Config.RecvTimeout, conf.RecvTimeout)
		l.transport.Config.RecvTimeout = conf.RecvTimeout
	}

	listenerData = adaptix.ListenerData{
		BindHost:  "N/A",
		BindPort:  "N/A",
		AgentAddr: "Google Drive API",
		Status:    "Listen",
		Protocol:  "gdrive",
	}
	if !l.transport.Active {
		listenerData.Status = "Closed"
	}

	var buffer bytes.Buffer
	err = json.NewEncoder(&buffer).Encode(l.transport.Config)
	if err != nil {
		logError("[Edit] Failed to serialize customData: %v", err)
		return listenerData, customdData, err
	}
	customdData = buffer.Bytes()

	logInfo("[Edit] Listener '%s' updated successfully (status=%s)", l.transport.Name, listenerData.Status)

	return listenerData, customdData, nil
}

func (l *Listener) Stop() error {
	logInfo("[Stop] Stopping listener '%s'...", l.transport.Name)
	return l.transport.Stop()
}

func (l *Listener) GetProfile() ([]byte, error) {
	var buffer bytes.Buffer

	err := json.NewEncoder(&buffer).Encode(l.transport.Config)
	if err != nil {
		logError("[GetProfile] Failed to serialize config: %v", err)
		return nil, err
	}

	logDebug("[GetProfile] Profile serialized for listener '%s'", l.transport.Name)

	return buffer.Bytes(), nil
}

func (l *Listener) InternalHandler(data []byte) (string, error) {
	var agentId = ""

	var request struct {
		Action  string `json:"action"`
		AgentID string `json:"agent_id"`
	}
	if err := json.Unmarshal(data, &request); err == nil && request.Action == "agent_remove" {
		logInfo("[InternalHandler] cleanup request for agent=%s", request.AgentID)
		return request.AgentID, l.transport.cleanupAgent(request.AgentID)
	}

	// GDrive is an Outbound-type listener; data-plane InternalHandler is not used.
	// Agent registration happens in handleNewConnection().
	logDebug("[InternalHandler] Called with %d bytes (no GDrive data-plane handler)", len(data))

	return agentId, nil
}

func validConfig(config string) error {
	var conf TransportConfig
	err := json.Unmarshal([]byte(config), &conf)
	if err != nil {
		logError("[validConfig] Failed to parse config JSON: %v", err)
		return err
	}

	logDebug("[validConfig] Validating config: RefreshToken.len=%d, ClientID.len=%d, ClientSecret.len=%d, FolderID=%s, PollInterval=%d, RecvTimeout=%d",
		len(conf.RefreshToken), len(conf.ClientID), len(conf.ClientSecret), conf.FolderID, conf.PollInterval, conf.RecvTimeout)

	if conf.RefreshToken == "" {
		logError("[validConfig] refresh_token is empty")
		return errors.New("refresh_token is required")
	}

	if conf.ClientID == "" {
		logError("[validConfig] client_id is empty")
		return errors.New("client_id is required")
	}

	if conf.ClientSecret == "" {
		logError("[validConfig] client_secret is empty")
		return errors.New("client_secret is required")
	}

	// folder_id is auto-created at Start() with the listener name, no validation needed

	if conf.PollInterval != 0 && (conf.PollInterval < minProcessPollInterval || conf.PollInterval > 60) {
		logError("[validConfig] poll_interval_sec=%d out of range (%d-60)", conf.PollInterval, minProcessPollInterval)
		return fmt.Errorf("poll_interval_sec must be between %d and 60", minProcessPollInterval)
	}

	if conf.RecvTimeout != 0 && conf.RecvTimeout < 30 {
		logError("[validConfig] recv_timeout_sec=%d less than minimum (30)", conf.RecvTimeout)
		return errors.New("recv_timeout_sec must be at least 30")
	}

	if conf.EncryptKey == "" {
		logError("[validConfig] encrypt_key is empty")
		return errors.New("encrypt_key is required")
	}
	match, _ := regexp.MatchString("^[0-9a-f]{32}$", conf.EncryptKey)
	if !match {
		logError("[validConfig] encrypt_key does not match 32-char hex pattern")
		return fmt.Errorf("encrypt_key must be 32 hex characters")
	}

	logDebug("[validConfig] Config validation passed")
	return nil
}
