# 任务：Listener 入口和生命周期 `pl_main.go`

## 目标文件

`beacon_listener_<protocol>/pl_main.go`

## 目标

实现 Adaptix listener 插件入口点和生命周期包装器。此文件应编排 `TransportXxx`，而不是包含传输特定的轮询或 API 逻辑。

## 必需接口

```go
func InitPlugin(ts any, moduleDir string, listenerDir string) adaptix.PluginListener
func (p *PluginListener) Create(name string, config string, customData []byte) (adaptix.ExtenderListener, adaptix.ListenerData, []byte, error)
func (l *Listener) Start() error
func (l *Listener) Edit(config string) (adaptix.ListenerData, []byte, error)
func (l *Listener) Stop() error
func (l *Listener) GetProfile() ([]byte, error)
func (l *Listener) InternalHandler(data []byte) (string, error)
```

## Teamserver 接口

对于出站第三方通道，至少声明：

```go
type Teamserver interface {
    TsAgentIsExists(agentId string) bool
    TsAgentCreate(agentCrc string, agentId string, beat []byte, listenerName string, externalIP string, async bool) (adaptix.AgentData, error)
    TsAgentProcessData(agentId string, bodyData []byte) error
    TsAgentSetTick(agentId string, listenerName string) error
    TsAgentGetHostedAll(agentId string, maxDataSize int) ([]byte, error)
    TsExtenderDataSave(extenderName string, key string, value []byte) error
    TsExtenderDataKeys(extenderName string) ([]string, error)
}
```

当 listener 创建持久化第三方对象且必须记住已删除 agent 的墓碑时，需要两个 `TsExtenderData*` 方法。

## Create 行为

- 如果 `customData == nil`，验证配置，反序列化到 `TransportConfig`，应用默认值并设置 `Protocol`。
- 如果 `customData != nil`，从 custom data 恢复 `TransportConfig`。
- 初始化 `TransportXxx` 的 maps/channels/mutex 所拥有的状态。
- 返回 `ListenerData`：
  - `Status: "Stopped"`
  - `Protocol: <protocol>`
  - 外部服务地址/描述在 `AgentAddr` 中
- 将最终的 `TransportConfig` 序列化到 `customData`。

## Start/Stop/Edit/GetProfile 行为

- `Start` 委托给 `l.transport.Start(Ts)`。
- `Stop` 委托给 `l.transport.Stop()`。
- `Edit` 仅更新安全的可编辑字段；在活跃状态下更改 auth/通道引导字段应被拒绝或要求重启。
- `GetProfile` 返回序列化的 listener profile JSON；这是新协议的 `ProfileGeneric{size,data}` 给 `ConnectorXxx` 的内容。

## InternalHandler 行为

- 服务端/入站 listener 可以留空。
- 中转 listener 在此处处理内部 beat 数据。
- 出站第三方 listener 应支持清理请求：

```json
{"action":"agent_remove","agent_id":"..."}
```

处理程序应标记 agent 墓碑并清理该 agent 的外部对象。

## 常见错误

- 在 `pl_main.go` 中定义 `TransportConfig`；它应该属于 `pl_transport.go`。
- 忘记设置 `conf.Protocol`。
- 在应用默认值之前持久化原始用户配置。
- 记录完整的凭据值。
- 在 `Start` 之前从 `Create` 返回活跃状态。
- **为新协议向 agent 的 `GenerateProfiles` switch 添加新的 `case`**：`default` 分支已经通过将 JSON profile 作为 `ProfileGeneric` 传递来处理新协议。不需要编辑框架胶水代码。
