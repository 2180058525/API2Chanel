package main

import (
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"

	adaptix "github.com/Adaptix-Framework/axc2"
)

type Teamserver interface {
	TsAgentIsExists(agentId string) bool
	TsAgentCreate(agentCrc string, agentId string, beat []byte, listenerName string, externalIP string, async bool) (adaptix.AgentData, error)
	TsAgentProcessData(agentId string, bodyData []byte) error
	TsAgentSetTick(agentId string, listenerName string) error
	TsAgentGetHostedAll(agentId string, maxDataSize int) ([]byte, error)
	TsExtenderDataSave(extenderName string, key string, value []byte) error
	TsExtenderDataKeys(extenderName string) ([]string, error)
}

type PluginListener struct{}

var ModuleDir, ListenerDataDir string
var Ts Teamserver

func InitPlugin(ts any, moduleDir string, listenerDir string) adaptix.PluginListener {
	ModuleDir, ListenerDataDir = moduleDir, listenerDir
	Ts = ts.(Teamserver)
	logInfo("InitPlugin moduleDir=%s listenerDir=%s", moduleDir, listenerDir)
	return &PluginListener{}
}

func normalizeConfig(c *TransportConfig) {
	c.Protocol = protocolName
	if c.PollInterval == 0 {
		c.PollInterval = defaultPollInterval
	}
	if c.RecvTimeout == 0 {
		c.RecvTimeout = defaultRecvTimeout
	}
}

func ensureRuntimeEncryptKey(c *TransportConfig) error {
	if c.EncryptKey != "" {
		if len(c.EncryptKey) != 32 {
			return errors.New("stored runtime encryption key is invalid")
		}
		if _, err := hex.DecodeString(c.EncryptKey); err != nil {
			return errors.New("stored runtime encryption key is invalid")
		}
		return nil
	}
	key := make([]byte, 16)
	if _, err := rand.Read(key); err != nil {
		return fmt.Errorf("generate runtime encryption key: %w", err)
	}
	c.EncryptKey = hex.EncodeToString(key)
	return nil
}

func validConfig(raw string) error {
	var c TransportConfig
	if err := json.Unmarshal([]byte(raw), &c); err != nil {
		return fmt.Errorf("listener config: %w", err)
	}
	if c.AppID == "" || c.AppSecret == "" {
		return errors.New("app_id and app_secret are required as one credential set")
	}
	if c.EncryptKey != "" {
		return errors.New("encrypt_key is runtime-managed and must not be operator supplied")
	}
	if c.PollInterval != 0 && (c.PollInterval < 3 || c.PollInterval > 60) {
		return errors.New("poll_interval_sec must be 3..60")
	}
	if c.RecvTimeout != 0 && (c.RecvTimeout < 600 || c.RecvTimeout > 3600) {
		return errors.New("recv_timeout_sec must be 600..3600")
	}
	return nil
}

func (p *PluginListener) Create(name, config string, customData []byte) (adaptix.ExtenderListener, adaptix.ListenerData, []byte, error) {
	var c TransportConfig
	if customData == nil {
		if err := validConfig(config); err != nil {
			return nil, adaptix.ListenerData{}, nil, err
		}
		if err := json.Unmarshal([]byte(config), &c); err != nil {
			return nil, adaptix.ListenerData{}, nil, err
		}
	} else {
		if err := json.Unmarshal(customData, &c); err != nil {
			return nil, adaptix.ListenerData{}, nil, err
		}
	}
	normalizeConfig(&c)
	if err := ensureRuntimeEncryptKey(&c); err != nil {
		return nil, adaptix.ListenerData{}, nil, err
	}
	if err := validNormalizedConfig(c); err != nil {
		return nil, adaptix.ListenerData{}, nil, err
	}
	t := newTransport(name, c)
	state, err := json.Marshal(c)
	if err != nil {
		return nil, adaptix.ListenerData{}, nil, err
	}
	logInfo("Create listener=%s protocol=%s", name, protocolName)
	return &Listener{transport: t}, listenerDataFromTransport(t, "Stopped"), state, nil
}

type Listener struct{ transport *TransportFeishuGroupChat }

func (l *Listener) Start() error { return l.transport.Start(Ts) }
func (l *Listener) Stop() error  { return l.transport.Stop() }
func (l *Listener) GetProfile() ([]byte, error) {
	return json.Marshal(l.transport.Config)
}

func (l *Listener) Edit(config string) (adaptix.ListenerData, []byte, error) {
	if err := validConfig(config); err != nil {
		return adaptix.ListenerData{}, nil, err
	}
	var next TransportConfig
	if err := json.Unmarshal([]byte(config), &next); err != nil {
		return adaptix.ListenerData{}, nil, err
	}
	normalizeConfig(&next)
	l.transport.mu.Lock()
	defer l.transport.mu.Unlock()
	next.EncryptKey = l.transport.Config.EncryptKey
	if l.transport.Active && (next.AppID != l.transport.Config.AppID ||
		next.AppSecret != l.transport.Config.AppSecret) {
		return adaptix.ListenerData{}, nil, errors.New("credential changes require restart")
	}
	if l.transport.Active {
		l.transport.Config.PollInterval = next.PollInterval
		l.transport.Config.RecvTimeout = next.RecvTimeout
	} else {
		l.transport.Config = next
	}
	state, err := json.Marshal(l.transport.Config)
	status := "Stopped"
	if l.transport.Active {
		status = "Listen"
	}
	return listenerDataFromTransport(l.transport, status), state, err
}

func (l *Listener) InternalHandler(data []byte) (string, error) {
	var req struct {
		Action  string `json:"action"`
		AgentID string `json:"agent_id"`
	}
	if err := json.Unmarshal(data, &req); err != nil {
		return "", err
	}
	if req.Action != "agent_remove" {
		return "", nil
	}
	if !agentIDPattern.MatchString(req.AgentID) {
		return "", errors.New("invalid agent_id")
	}
	if err := l.transport.markRemovedAgent(Ts, req.AgentID); err != nil {
		return req.AgentID, err
	}
	return req.AgentID, l.transport.cleanupAgent(req.AgentID)
}
