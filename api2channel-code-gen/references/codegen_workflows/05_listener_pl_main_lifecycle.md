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

不得为了恢复墓碑、游标或 ACK 状态而依赖两个 `TsExtenderData*` 方法；当前信道采用 Listener 重启后由稳定 Watermark/AgentID 的下一次 poll 自动恢复的语义。它们只可用于当前框架已支持的非会话配置，且不能成为 transport 正确性的前提。

## Create 行为

- 如果 `customData` 没有有效的持久状态，验证配置，反序列化到 `TransportConfig`，应用默认值并设置 `Protocol`。
- 如果 `customData` 有效，从其中恢复 `TransportConfig` 和内部 Listener 状态。
- 严格执行 `api_info.framework_identity_contract.listener_watermark.listener_route`：
  - `framework_injected`：在已证明的框架回调/接口处消费值，且必须早于首次平台操作；
  - `listener_create_owned`：若 customData 中不存在有效 `listener_watermark`，安全生成一个 `^[0-9a-f]{8}$` 值；若存在则逐字恢复。把它只写入 customData 的内部状态，绝不放入 `TransportConfig` UI 字段或 profile JSON。
- 初始化 `TransportXxx` 的 maps/channels/mutex 所拥有的状态。
- 返回 `ListenerData`：
  - `Status: "Stopped"`
  - `Protocol: <protocol>`
  - 外部服务地址/描述在 `AgentAddr` 中
  - `Watermark: <当前稳定 Watermark>`；Create-owned 路径必须在首次 Create、恢复 Create 和后续 Edit 都返回完全相同的值。
- 将最终 `TransportConfig` 与内部 `listener_watermark` 一起序列化到 `customData`。这不是会话持久化：不得在其中保存 cursor、ACK、connection、AgentID 或远端资源运行态。

## Start/Stop/Edit/GetProfile 行为

- `Start` 委托给 `l.transport.Start(Ts)`。
- `Stop` 委托给 `l.transport.Stop()`。
- `Edit` 仅更新安全的可编辑字段；在活跃状态下更改 auth/通道引导字段应被拒绝或要求重启。无论配置是否变更，都必须从已有 Listener 状态返回同一 `ListenerData.Watermark` 和含该值的 customData；不得清空 Watermark 让 Teamserver 改写。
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
- 在 `Start` 临时生成 Watermark，或只在 Create 返回 Watermark 而 Edit 清空它；前者不能传给已生成 Agent，后者会让 Teamserver 丢失稳定身份。
- 将 `listener_watermark` 暴露为 UI/operator 配置或 `GetProfile()` JSON。框架通过 `TransportProfile` 的独立 packing 传给 Agent。
- 记录完整的凭据值。
- 在 `Start` 之前从 `Create` 返回活跃状态。
- **为新协议向 agent 的 `GenerateProfiles` switch 添加新的 `case`**：`default` 分支已经通过将 JSON profile 作为 `ProfileGeneric` 传递来处理新协议。不需要编辑框架胶水代码。
