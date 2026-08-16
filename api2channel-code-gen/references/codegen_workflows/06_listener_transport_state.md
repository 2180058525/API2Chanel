# 任务：Listener 传输状态 `pl_transport.go`

## 目标文件

`beacon_listener_<protocol>/pl_transport.go`

## 目标

为出站第三方通信通道定义配置、运行时连接状态、listener 生命周期、轮询循环、Teamserver 桥接、墓碑和清理。

## 必需类型

```go
type chunkAssembly struct {
    Total      int
    Parts      [][]byte
    Seen       []bool
    Count      int
    ObjectIDs  []string   // 重组后用于确认/删除的 ID
    CreatedAt  time.Time
}

type TransportConfig struct {
    Protocol string `json:"protocol"`
    // 放入 api_info.json credential_model.operator_supplied_fields（包括同一 acquisition group 共同取得的全部必需字段）、不可派生 selector 和通用调优字段
    // 不放 runtime_derived_fields；可派生 token/identity/resource ID 属于运行时状态
    // 根据需要：poll_interval / recv_timeout / 最大消息大小 / encrypt_key
}

type ResolvedTransportState struct {
    // access token、account/tenant/workspace ID、calendar/folder/container ID 等运行时派生值
    // 每项来源于 credential_model.runtime_derived_fields 及其 discovery operation keys
}

type ConnectionState struct {
    AgentID string      // 真实 Adaptix agent ID，从 hello 元数据读取并由解密后的 beat 校验
    AgentType string
    // 此连接使用的第三方对象 ID
    // File/Object model: AgentFolderID / UplinkFolderID / DownlinkFolderID
    // 读取游标/索引/去重状态
    CreatedAt time.Time
    LastTickAt time.Time
    cancel context.CancelFunc
}

type TransportXxx struct {
    Name string
    ListenerWatermark string // 由 Create-owned customData 恢复，或由已证明框架接口注入；格式 ^[0-9a-f]{8}$
    Config TransportConfig
    Resolved ResolvedTransportState
    Client *APIClient
    Active bool
    connections map[string]*ConnectionState
    removedAgents map[string]bool
    recvChunks map[string]*chunkAssembly  // 入站分片重组
    startedAt time.Time
    ctx context.Context
    cancel context.CancelFunc
    stopChan chan struct{}
    wg sync.WaitGroup
    mu sync.RWMutex
}
```

`ListenerWatermark` 是 Listener 实例身份，不是 operator 配置、Agent 会话状态或平台资源 ID。
当 `framework_identity_contract.listener_watermark.listener_route=listener_create_owned` 时，`pl_main.go` 在
Create 前后负责它的首次安全生成和 `customData` 恢复；transport 只消费已验证值，供
Envelope、marker、远端范围和 cleanup filter 使用。`Start` 及轮询循环不得创建、替换或
持久化这个值。框架负责把 `ListenerData.Watermark` 保存并传给 Agent；Connector 从
`agent->config->listener_type` 取得相同值，不读取 Listener customData。

## 必需函数

- `validConfig(config string) error`
- `func (t *TransportXxx) Start(ts Teamserver) error`
- `func (t *TransportXxx) Stop() error`
- `func listenerDataFromTransport(t *TransportXxx, status string) adaptix.ListenerData`
- `loadRemovedAgents(ts Teamserver)`
- `markRemovedAgent(ts Teamserver, agentID string)`
- `cleanupAgent(agentID string) error`
- `listenLoop(ts Teamserver)` 或等效函数

`listenerDataFromTransport` 必须把 `t.ListenerWatermark` 原样赋给
`adaptix.ListenerData.Watermark`；Create 与 Edit 都应复用这个 helper，防止 Edit 意外清空
Watermark。

## Start 行为

- 验证/规范化轮询间隔、超时和大小限制。
- 验证全部人工输入字段和不可派生 selector；同一 acquisition group 的必需成员缺失也必须拒绝，不得因缺少运行时派生字段而拒绝配置。
- 从根凭证初始化 API 客户端并换取/刷新 token。
- 按 `runtime_derived_fields` 顺序调用 self/default/primary/list/search/create operations，确定性解析或幂等创建所需 identity/container/resource IDs，并写入 `Resolved`。
- 对零结果、多结果、权限不足和限流执行契约中的明确行为；Listener/服务器重启后不得复用旧 Agent 会话或任意选择普通用户资源。
- 使用解析后的资源 ID 通过元数据/self/get 操作验证访问权限。
- 设置 `startedAt`。
- 初始化当前进程的已删除 Agent 墓碑。
- 启动轮询/监听循环。

## 日志默认值

- 生成的 listener 必须默认开启 INFO/DEBUG/WARN/ERROR 日志输出。
- 如果使用 `const enableXxxLog = ...`、`var enableXxxLog = ...` 或等效布尔开关，默认值必须为 `true`。
- 日志必须覆盖：InitPlugin/Create/Start/Stop、配置校验结果、API token 刷新或认证状态（不得泄露完整 token/secret）、轮询返回数量、分页/游标/sync token 是否存在、注册/heartbeat/task/result 事件解析、task 下发、result 处理、删除/ack、stale cleanup。
- 不要记录完整凭据、session key、明文 task/result body 或完整加密 payload；只记录长度、ID、方向、agent_id、chunk 序号和状态码等排障元数据。

## Stop 行为

- 设置为非活跃。
- 安全关闭 `stopChan`。
- 取消 context。
- 取消所有连接 goroutine。
- 如需要，使用有界超时等待 goroutine 结束。
- 根据通道设计清理或关闭第三方资源。

## Teamserver 桥接规则

- Hello/注册数据的 payload 是 `ConnectorXxx::SetProfile` 收到的 encrypted beat，经传输编码写入第三方平台。listener 必须：
  - 从第三方对象元数据/对象名/路径读取真实 `AgentID`；
  - 对 payload 做传输解码（如 base64）；
  - 使用 listener `encrypt_key` 做 RC4 解密；
  - 解析 `agentType(4 bytes) + AgentID(4 bytes) + extraBeat`；
  - 校验元数据中的 `AgentID` 与解密 beat 得到的 `AgentID` 一致，不一致则拒绝并确认/清理该 hello 对象。
- 如果真实 `AgentID` 不存在且不在墓碑中，调用 `TsAgentCreate(agentType, AgentID, extraBeat, ...)`。
- 在每次有效的轮询/心跳时，调用 `TsAgentSetTick(AgentID, listenerName)`。heartbeat payload 可以为空；不要尝试使用 session key 解密空 heartbeat。
- 对于 result 数据：只做传输解码/分片重组，不做 session-key 解密，直接将加密字节传递给 `TsAgentProcessData(AgentID, resultBytes)`。
- 对于 task 下发：调用 `TsAgentGetHostedAll(AgentID, maxSize)`；它已经返回打包/加密的 agent task 字节。listener 只做传输编码/分片写入，不解密、不重新加密。

## 外部服务状态规则

- 跟踪已处理的消息/对象 ID，避免重复任务执行。
- 为每个连接维护游标/读取索引。
- 处理分页和最终一致性。
- 对 delete-as-ACK/read-after-delete 在当前进程保存 `expected_message_id`、protocol ownership marker、delivery record 与 cleanup intent。只有这些前置证据完整时，目标读取返回 404/平台已删除错误、200 tombstone (`deleted=true`) 或 200 empty collection (`data.items=[]`) 才把握手/任务状态收敛为 ACK 完成；不得用未知对象的缺失、普通列表空页或未记录 delivery 的删除观测推进 `Ready`、checkpoint 或任务完成状态。
- Listener `Start` 中的 capability/access probe 若创建临时或协议资源，必须把创建完成与 discovery 可见分成两个状态：
  1. 使用稳定 idempotency key/uuid 创建一次并在当前进程保存返回 ID；
  2. 先 direct get/read，验证 exact marker、owner/tenant、资源类型和权限；
  3. 按契约退避重复完整 list/search（每次都遵循分页、排序和 checkpoint），等待列表/索引可见；
  4. 只有明确的权限/校验错误才立即失败；未可见属于可重试状态，直到总 visibility budget 耗尽；
  5. 重试期间不得再次创建；超时后仅在当前 Start 生命周期内保留返回 ID/幂等意图，cleanup 只能删除 exact-owned probe。
- 官方未明确承诺 read-after-create 强一致时，不得生成 create 后立即单次 list/search、未命中即失败的启动逻辑。排序为 ascending 时还必须证明扫描能到达新对象所在尾页，不能用固定页数伪装“全量”。
- 避免仅依赖默认列表顺序。
- 使用启动时间、精确 marker 和当前进程墓碑拒绝孤立的旧通道；不从旧通道恢复连接。
- 对于 task/result 下发，按照 `16_chunking_and_reassembly.md` 对大负载进行分片：发送方拆分为带有相同 `msg_id` 和顺序 `seq`/`total` 的分片 API 对象；接收方通过 `recvChunks` map 进行重组；分片之间延迟以尊重通道速率限制；清理过期的部分组装。
- 对于File/Object模型，保存root与每Agent三类folder IDs。根扫描只用于发现candidate Agent folder；valid poll 后才建connection/downlink。每个connection loop只poll自己的uplink，不得扫描共享root files或其他Agent folders。
- 对于 `listener_agent_direction_carrier`，Listener 对 agent folder 与 uplink folder 是 discover-only：允许完整分页 find、direct-get 与 marker/parent 验证，禁止 create。只有在当前进程内 valid poll 已校验并 registration record 已写入后，Listener 才能 find/create downlink、保存返回 ID、direct-get 验证。即使 list 暂时看不到 Agent 刚创建的 uplink，也只能有界重试发现，绝不能补建第二个 uplink。
- `Stop()`不得自行递归删除File/Object Listener root；根删除只有在一阶段契约和用户显式要求时启用。

## 常见错误

- 因为旧的外部对象仍然存在而重新注册已删除的 agent。
- 将每个未知的旧对象都视为新 agent。
- 忘记 `TsAgentSetTick`，导致 agent 看起来已死亡。
- 在 listener 中解密 session-key 的 task/result 数据。
- 在未校验 hello 元数据 `AgentID` 与解密 beat `AgentID` 一致时就创建 agent。
- 只处理列表/搜索结果的第一页。
- 把可由 credential 获取的资源 ID 作为 `TransportConfig` 必填字段，或在 `Start` 前假设它已经由 operator 提供。
