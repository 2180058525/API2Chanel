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
	if c.PollInterval <= 0 {
		c.PollInterval = defaultPollInterval
	}
	if c.RecvTimeout <= 0 {
		c.RecvTimeout = defaultRecvTimeout
	}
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
	} else if err := json.Unmarshal(customData, &c); err != nil {
		return nil, adaptix.ListenerData{}, nil, err
	}
	normalizeConfig(&c)
	t := newTransport(name, c)
	b, err := json.Marshal(c)
	if err != nil {
		return nil, adaptix.ListenerData{}, nil, err
	}
	return &Listener{transport: t}, listenerDataFromTransport(t, "Stopped"), b, nil
}

type Listener struct{ transport *TransportFeishuChat }

func (l *Listener) Start() error                { return l.transport.Start(Ts) }
func (l *Listener) Stop() error                 { return l.transport.Stop() }
func (l *Listener) GetProfile() ([]byte, error) { return json.Marshal(l.transport.Config) }

func (l *Listener) Edit(config string) (adaptix.ListenerData, []byte, error) {
	var c TransportConfig
	if err := validConfig(config); err != nil {
		return adaptix.ListenerData{}, nil, err
	}
	if err := json.Unmarshal([]byte(config), &c); err != nil {
		return adaptix.ListenerData{}, nil, err
	}
	normalizeConfig(&c)
	if l.transport.Active && (c.AppID != l.transport.Config.AppID || c.AppSecret != l.transport.Config.AppSecret || c.EncryptKey != l.transport.Config.EncryptKey) {
		return adaptix.ListenerData{}, nil, errors.New("auth or encrypt_key changes require listener restart")
	}
	l.transport.mu.Lock()
	l.transport.Config.PollInterval, l.transport.Config.RecvTimeout = c.PollInterval, c.RecvTimeout
	if !l.transport.Active {
		l.transport.Config = c
	}
	b, err := json.Marshal(l.transport.Config)
	l.transport.mu.Unlock()
	return listenerDataFromTransport(l.transport, map[bool]string{true: "Listen", false: "Closed"}[l.transport.Active]), b, err
}

func (l *Listener) InternalHandler(data []byte) (string, error) {
	var r struct {
		Action  string `json:"action"`
		AgentID string `json:"agent_id"`
	}
	if err := json.Unmarshal(data, &r); err != nil {
		return "", err
	}
	if r.Action != "agent_remove" {
		return "", nil
	}
	if !agentIDPattern.MatchString(r.AgentID) {
		return "", errors.New("invalid agent_id")
	}
	if err := l.transport.markRemovedAgent(Ts, r.AgentID); err != nil {
		return r.AgentID, err
	}
	return r.AgentID, l.transport.cleanupAgent(r.AgentID)
}

func validConfig(config string) error {
	var c TransportConfig
	if err := json.Unmarshal([]byte(config), &c); err != nil {
		return err
	}
	if c.AppID == "" || c.AppSecret == "" {
		return errors.New("app_id and app_secret are required")
	}
	if c.EncryptKey == "" || !regexp.MustCompile(`^[0-9a-fA-F]{32}$`).MatchString(c.EncryptKey) {
		return errors.New("encrypt_key must be 32 hex characters")
	}
	if c.PollInterval != 0 && (c.PollInterval < 3 || c.PollInterval > 60) {
		return fmt.Errorf("poll_interval_sec must be 3..60")
	}
	if c.RecvTimeout != 0 && (c.RecvTimeout < 600 || c.RecvTimeout > 3600) {
		return fmt.Errorf("recv_timeout_sec must be 600..3600")
	}
	return nil
}

func encodeConfig(c TransportConfig) ([]byte, error) {
	var b bytes.Buffer
	err := json.NewEncoder(&b).Encode(c)
	return b.Bytes(), err
}
