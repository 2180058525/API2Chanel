package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"regexp"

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
	logInfo("[InitPlugin] FSCal listener plugin initialized (moduleDir=%s, listenerDir=%s)", moduleDir, listenerDir)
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

		err = json.Unmarshal([]byte(config), &conf)
		if err != nil {
			logError("[Create] Failed to parse config JSON: %v", err)
			return nil, listenerData, customdData, err
		}

		// Set defaults
		if conf.PollInterval <= 0 {
			conf.PollInterval = defaultPollInterval
		} else if conf.PollInterval < minProcessPollInterval {
			conf.PollInterval = minProcessPollInterval
		}
		if conf.MaxEventLength <= 0 {
			conf.MaxEventLength = defaultMaxEventLength
		}
		if conf.RecvTimeout <= 0 {
			conf.RecvTimeout = defaultRecvTimeout
		}
		conf.Protocol = "feishu_cal"

		logInfo("[Create] Listener config: AppId=%s..., PollInterval=%ds, MaxEventLen=%d, RecvTimeout=%ds",
			conf.AppId[:minInt(8, len(conf.AppId))], conf.PollInterval, conf.MaxEventLength, conf.RecvTimeout)

	} else {
		logInfo("[Create] Restoring listener '%s' from persisted customData...", name)
		err = json.Unmarshal(customData, &conf)
		if err != nil {
			logError("[Create] Failed to parse customData: %v", err)
			return nil, listenerData, customdData, err
		}
		logInfo("[Create] Listener restored: Protocol=%s, AppId=%s...", conf.Protocol, conf.AppId[:minInt(8, len(conf.AppId))])
	}

	transport := &TransportFSCal{
		Name:          name,
		Config:        conf,
		Active:        false,
		connections:   make(map[string]*ConnectionState),
		knownAgentIDs: make(map[string]bool),
		removedAgents: make(map[string]bool),
		recvChunks:    make(map[string]*chunkAssembly),
		stopChan:      make(chan struct{}),
	}

	listenerData = adaptix.ListenerData{
		BindHost:  "N/A",
		BindPort:  "N/A",
		AgentAddr: "Feishu Calendar API",
		Status:    "Stopped",
		Protocol:  "feishu_cal",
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

	if conf.PollInterval > 0 {
		pollInterval := conf.PollInterval
		if pollInterval < minProcessPollInterval {
			pollInterval = minProcessPollInterval
		}
		l.transport.Config.PollInterval = pollInterval
	}
	if conf.MaxEventLength > 0 {
		l.transport.Config.MaxEventLength = conf.MaxEventLength
	}
	if conf.RecvTimeout > 0 {
		l.transport.Config.RecvTimeout = conf.RecvTimeout
	}

	listenerData = adaptix.ListenerData{
		BindHost:  "N/A",
		BindPort:  "N/A",
		AgentAddr: "Feishu Calendar API",
		Status:    "Listen",
		Protocol:  "feishu_cal",
	}
	if !l.transport.Active {
		listenerData.Status = "Closed"
	}

	var buffer bytes.Buffer
	err = json.NewEncoder(&buffer).Encode(l.transport.Config)
	if err != nil {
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

	logDebug("[InternalHandler] Called with %d bytes (no FSCal data-plane handler)", len(data))
	return agentId, nil
}

func validConfig(config string) error {
	var conf TransportConfig
	err := json.Unmarshal([]byte(config), &conf)
	if err != nil {
		logError("[validConfig] Failed to parse config JSON: %v", err)
		return err
	}

	logDebug("[validConfig] Validating config: AppId.len=%d, AppSecret.len=%d, PollInterval=%d, RecvTimeout=%d",
		len(conf.AppId), len(conf.AppSecret), conf.PollInterval, conf.RecvTimeout)

	if conf.AppId == "" {
		logError("[validConfig] app_id is empty")
		return errors.New("app_id is required")
	}

	if conf.AppSecret == "" {
		logError("[validConfig] app_secret is empty")
		return errors.New("app_secret is required")
	}

	if conf.PollInterval < minProcessPollInterval || conf.PollInterval > 60 {
		return fmt.Errorf("poll_interval_sec must be between %d and 60", minProcessPollInterval)
	}

	if conf.RecvTimeout < 30 {
		return errors.New("recv_timeout_sec must be at least 30")
	}

	if conf.EncryptKey != "" {
		match, _ := regexp.MatchString("^[0-9a-f]{32}$", conf.EncryptKey)
		if !match {
			return fmt.Errorf("encrypt_key must be 32 hex characters")
		}
	}

	logDebug("[validConfig] Config validation passed")
	return nil
}