package main

import (
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"time"

	"github.com/Adaptix-Framework/axc2"
)

type Teamserver interface {
	TsAgentIsExists(agentId string) bool
	TsAgentCreate(agentCrc string, agentId string, beat []byte, listenerName string, externalIP string, async bool) (adaptix.AgentData, error)
	TsAgentProcessData(agentId string, bodyData []byte) error
	TsAgentSetTick(agentId string, listenerName string) error
	TsAgentGetHostedAll(agentId string, maxDataSize int) ([]byte, error)
	TsExtenderDataSave(extenderName string, key string, value []byte) error
	TsExtenderDataLoad(extenderName string, key string) ([]byte, error)
	TsExtenderDataDelete(extenderName string, key string) error
	TsExtenderDataKeys(extenderName string) ([]string, error)
}

type PluginListener struct{}
type Listener struct{ transport *TransportNotion }

var (
	ModuleDir       string
	ListenerDataDir string
	Ts              Teamserver
)

func InitPlugin(ts any, moduleDir string, listenerDir string) adaptix.PluginListener {
	ModuleDir, ListenerDataDir = moduleDir, listenerDir
	Ts = ts.(Teamserver)
	logInfo("InitPlugin module=%s state=%s", moduleDir, listenerDir)
	return &PluginListener{}
}

func (p *PluginListener) Create(name string, config string, customData []byte) (adaptix.ExtenderListener, adaptix.ListenerData, []byte, error) {
	var conf TransportConfig
	if customData == nil {
		if err := validConfig(config); err != nil {
			return nil, adaptix.ListenerData{}, nil, err
		}
		if err := json.Unmarshal([]byte(config), &conf); err != nil {
			return nil, adaptix.ListenerData{}, nil, err
		}
	} else if err := json.Unmarshal(customData, &conf); err != nil {
		return nil, adaptix.ListenerData{}, nil, err
	}
	conf.Protocol = notionProtocol
	conf.ListenerName = name
	conf.applyDefaults()
	if conf.EncryptKey == "" {
		key := make([]byte, 16)
		if _, err := rand.Read(key); err != nil {
			return nil, adaptix.ListenerData{}, nil, fmt.Errorf("generate encrypt key: %w", err)
		}
		conf.EncryptKey = hex.EncodeToString(key)
	}
	if err := conf.validateResolvedIndependent(); err != nil {
		return nil, adaptix.ListenerData{}, nil, err
	}

	t := newTransportNotion(name, conf)
	custom, err := json.Marshal(conf)
	if err != nil {
		return nil, adaptix.ListenerData{}, nil, err
	}
	logInfo("Create listener=%s config=valid credential_len=%d", name, len(conf.AccessToken))
	return &Listener{transport: t}, listenerDataFromTransport(t, "Stopped"), custom, nil
}

func (l *Listener) Start() error { return l.transport.Start(Ts) }

func (l *Listener) Edit(config string) (adaptix.ListenerData, []byte, error) {
	var patch TransportConfig
	if err := json.Unmarshal([]byte(config), &patch); err != nil {
		return adaptix.ListenerData{}, nil, err
	}
	if patch.AccessToken == "" {
		return adaptix.ListenerData{}, nil, errors.New("access_token is required")
	}
	l.transport.mu.Lock()
	if l.transport.Active && patch.AccessToken != l.transport.Config.AccessToken {
		l.transport.mu.Unlock()
		return adaptix.ListenerData{}, nil, errors.New("stop listener before replacing access_token")
	}
	patch.Protocol = notionProtocol
	patch.ListenerName = l.transport.Name
	patch.EncryptKey = l.transport.Config.EncryptKey
	patch.applyDefaults()
	l.transport.Config = patch
	l.transport.mu.Unlock()
	b, err := json.Marshal(patch)
	return listenerDataFromTransport(l.transport, l.transport.status()), b, err
}

func (l *Listener) Stop() error { return l.transport.Stop() }

func (l *Listener) GetProfile() ([]byte, error) {
	l.transport.mu.RLock()
	defer l.transport.mu.RUnlock()
	return json.Marshal(l.transport.Config)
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
		return "", fmt.Errorf("unsupported action %q", req.Action)
	}
	if !validAgentID(req.AgentID) {
		return "", errors.New("invalid agent_id")
	}
	if err := l.transport.removeAgent(Ts, req.AgentID); err != nil {
		return req.AgentID, err
	}
	return req.AgentID, nil
}

func listenerDataFromTransport(t *TransportNotion, status string) adaptix.ListenerData {
	return adaptix.ListenerData{Protocol: notionProtocol, Type: "external", AgentAddr: "https://api.notion.com", Status: status, CreateTime: time.Now().Unix()}
}
