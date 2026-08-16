# 四拓扑通用资源通信模型

物化为某个平台的 `communication_model.md` 时，标题后的第一个正式章节必须是
“已物化的平台拓扑”，并在该章节开头放置 `platform`、`protocol`、`listener_name`
三行标识表，逐字复制 `api_info.json`。本通用文档的目录和章节号只提供语义覆盖参考，
不得覆盖这一发布格式。

## 目录

1. 模型定位
2. 统一角色与四种物化方式
3. 必需平台能力
4. 统一消息 Envelope
5. 平台字段绑定
6. 持久化数据结构
7. 初始化与 Agent 注册
8. 双向消息状态机
9. 四拓扑的发现、路由与隔离
10. 容量与分片
11. Pagination 与 checkpoint
12. ACK、去重与交付保证
13. 失败恢复
14. Heartbeat、并发与流控
15. Watermark、AgentID、TTL 与清理
16. Credential 与自动 provisioning
17. API 映射契约
18. Mock contract
19. 实例化检查表

## 1. 模型定位

模型名称：

```text
Generic Four-Topology Resource Communication Model
```

该模型不绑定 File、Block、Message、Event、Record、Issue、Page 或其他平台名称。

所有拓扑共享以下语义：

- 一个未分片逻辑消息对应一个独立 Carrier resource；
- 一个分片对应一个独立 Carrier resource；
- Carrier 创建后按 immutable message 处理，不追加第二条消息；
- 平台 resource ID 是物理消息 ID；
- `msg_id` 是逻辑消息/chunk-set ID；
- 真实 Adaptix `agent_id` 是唯一逻辑 Agent 身份；
- `listener_id` 是由 `ListenerData.Watermark` 保存并经框架 `TransportProfile.Watermark` 传递的稳定 Listener Watermark；
- Receiver 在当前 Listener 生命周期内写入 delivery record 后 ACK；
- ACK 优先映射为 receiver delete/trash；平台只能 update/mark 时必须证明其终态可过滤且幂等；物理 ACK 不可用或失败时仅使用进程内逻辑 ACK；
- Listener 的 outbox、inbox、assembly、delivery、cleanup 和 checkpoint 状态只要求在当前进程内保持；Listener 重启后可丢弃这些状态，但不得改变仍在运行 Agent 的 Watermark/AgentID 身份；
- 提供持续 polling 的 at-least-once discovery 与幂等交付。Listener/服务器重启后，Agent 使用同一 Watermark 和当前运行时 AgentID 继续 poll，Listener 在下一次有效请求上恢复运行态。

四种拓扑只改变 Agent 和 Direction 分区的物化位置，不改变 Envelope、消息生命周期和基于稳定身份的恢复语义。

### 1.1 AdaptixC2 Beacon HTTP 的 Watermark 传输与使用

`listener_id` 不是可由协议实现猜测、配置或替代的普通字符串。物化模型必须使用下列已验证的
AdaptixC2 Beacon HTTP 传输链路，并分别写出 Listener 与 Connector 的实际取值位置：

```text
Listener 在 ListenerData.Watermark 提供稳定 Watermark（或框架已有注入值）
→ Teamserver 保留/索引该值；仅在缺失或非法时生成
→ TsListenerGetProfile() 返回 (watermark, profile)
→ BuildProfile.ListenerProfiles[].TransportProfile{Watermark, Profile}
→ Beacon GenerateProfiles 将 Watermark 按 16 进制解析为 32-bit 值并写入 profile packing
→ AgentConfig 先 Unpack32() 到 listener_type，再解包协议 profile
→ Connector::SetProfile 将 agent->config->listener_type 格式化为 8 位小写十六进制 listener_id
```

官方 HTTP 实现中的事实边界如下：

- `TsListenerStart` 在 Listener 插件 `Create` 返回 `ListenerData` 后才验证或补生成 Watermark，并将它保存在 Teamserver 的 Listener 记录中；因此外部 Go Listener 的 `Create(name, config, custom)` 与无参数 `Start()` **不会自动收到**Teamserver 在空值时补生成的值。
- Agent 构建时，`TsListenerGetProfile` 从该 Teamserver 记录读取 Watermark；`TransportProfile.Watermark` 不属于 Listener JSON profile。
- Beacon HTTP 的 `GenerateProfiles` 将该 8 位十六进制值解析为整数并作为公共 profile packing 的 `listener_type` 槽位写入。`AgentConfig` 在 `BEACON_HTTP` 分支，以及新协议的 `ProfileGeneric` 回退分支中，都先解包这个 `ULONG listener_type`；`ProfileGeneric.data` 只包含平台配置 JSON，不含 Watermark。
- Connector 必须在 `SetProfile` 前确认 `agent` 与 `agent->config` 可用，唯一从 `agent->config->listener_type` 派生 `listener_id`，并格式化为 `%08x` 小写十六进制。不得从 beat 密文字节、`ProfileGeneric.data`、平台对象 ID、`protocol`、Listener 名称或 operator 字段派生。

每个已物化模型必须声明 Listener 侧取得相同 Watermark 的合法生命周期，以及该值在首次平台操作前可用的时序。只允许二选一：

1. 已证明的框架注入/查询接口提供已保存值；或
2. 外部 Listener 在首次 `Create` 安全生成有效的 8 位小写十六进制值，作为私有 `customData.listener_watermark` 持久化，并在 `Create` 与 `Edit` 的 `ListenerData.Watermark` 返回；恢复 `customData` 时必须原样恢复并返回，绝不重新生成。

第二条使 Teamserver 直接保存并向 Agent 传递同一值；它不要求修改框架，也不把 Watermark 放入 operator 配置或 `GetProfile()` JSON。只有两条都无法实现时才报告 `framework_listener_watermark_lifecycle` blocker；不得把 `protocol`、配置字段、平台 ID、未持久化随机值或 `beat` 冒充 `listener_id`，也不得仅因 Agent 已能取得 Watermark 而进入 Code Gen。

当前源码证据：`AdaptixServer/core/server/ts_listeners.go`（Watermark 分配与保存）、`core/server/ts_agent_builder.go`（构造 `TransportProfile`）、`extenders/beacon_agent/pl_main.go`（HTTP profile packing）以及 `extenders/beacon_agent/src_beacon/beacon/AgentConfig.cpp`（`listener_type` 解包）。

## 2. 统一角色与四种物化方式

统一角色：

```text
listener_root
agent_partition
direction_partition
carrier
```

`listener_root` 与 `carrier` 必须存在稳定平台映射。`agent_partition` 和 `direction_partition` 可以物化为独立资源，也可以编码在 Carrier 的 list-visible metadata 或完整 Envelope 中。

### 2.1 Listener → Agent → Direction → Carrier

```text
listener_root
└── agent_container(agent_id)
    ├── uplink_container
    │   └── carrier
    └── downlink_container
        └── carrier
```

要求：

- Agent 与方向均通过 parent/containment 物化；
- Receiver 只 poll 自己的方向容器；
- Envelope 仍重复包含 `agent_id` 和 `direction`，并与物理路径交叉校验；
- 清理可以按 Agent/Direction 子树限定；
- 该拓扑在完整匹配时通常优先。
- 资源创建采用单写者：Agent 发现/创建 `agent_container` 与 `uplink_container`，Listener 在验证 uplink 中的有效 poll 后发现/创建 `downlink_container`；Listener 不创建 uplink，Agent 不创建 downlink。
- create 返回后未被 list/search 看见只表示 discovery 延迟；创建方保存返回 ID、direct-get 并有界等待可见，非创建方只能重试发现，双方不得对同一 container 都执行 find-or-create。

### 2.2 Listener → Agent → Carrier

```text
listener_root
└── agent_container(agent_id)
    └── carrier(direction)
```

要求：

- Agent 通过 container 物化；
- `direction` 编码在 list-visible field 或 Envelope；
- 单 Agent scope 内必须能服务端过滤方向，或证明最坏扫描始终有界；
- Receiver 不得消费或 ACK 自己发出的反方向 Carrier。

### 2.3 Listener → Direction → Carrier

```text
listener_root
├── uplink_container
│   └── carrier(agent_id)
└── downlink_container
    └── carrier(agent_id)
```

要求：

- 方向通过 container 物化；
- `agent_id` 编码在 list-visible field 或 Envelope；
- Agent 只能消费 exact-match 自己的 Carrier；
- 共享方向 scope 必须有服务端 Agent filter，或有可证明的 outstanding 上限、分页和本地 exact filter。

### 2.4 Listener → Carrier

```text
listener_root
└── carrier(agent_id, direction)
```

要求：

- `agent_id` 与 `direction` 均编码；
- 共享 scope 必须精确区分 protocol、listener Watermark、agent、direction、creator；
- 如果只能无界扫描整个租户普通资源，则不匹配；
- 该拓扑的 durable dedupe、watermark、限流和 bounded residual cleanup 要求最高。

## 3. 必需平台能力

### 3.1 Listener scope

- stable scope ID，或可从 credential/selector 确定性发现；
- scope 与协议普通资源可通过 exact marker 区分；
- create/list/get/verify/cleanup 关系明确；
- scope 变更、删除、移权或重建后能够 rediscover；
- Listener 与所有 Agents 使用零个或一个 credential set。

### 3.2 Carrier

- 创建成功返回 stable resource ID；
- create 原子写入一个完整 Envelope/chunk，或存在可证明的 draft→committed 可见性边界；
- list 直接返回完整 Envelope、返回可验证路由投影，或返回 stable ID 后有界 get；
- Receiver 能进入 ACK 终态；
- ACK 后正常 poll 不再返回 active Carrier，或可用稳定状态过滤；
- 有官方字段、资源、request、batch 和 pagination 限制；
- 存在稳定 parent/scope/metadata 关系，避免扫描无界普通资源。

### 3.3 不匹配情形

- Carrier 仅由 row index、character offset、cell position 或整份 snapshot 中的可变位置标识；
- 无 stable ID；
- Receiver 无法物理 ACK，且没有 durable dedupe + 有界 retention 的等价闭环；
- 分页不完整；
- 容量未知到无法确定安全 chunk；
- Agent/Direction 无法物化或编码；
- 清理可能作用于普通用户数据；
- 需要 Listener 与 Agent 使用不同 credential sets。

## 4. 统一消息 Envelope

### 4.1 逻辑 Schema

```json
{
  "v": 1,
  "protocol": "<protocol-namespace>",
  "listener_id": "<listener-logical-id>",
  "agent_id": "0123abcd",
  "direction": "agent_to_listener",
  "created_by": "agent",
  "kind": "hello",
  "msg_id": "<logical-message-id>",
  "correlation_id": null,
  "created_at": "<RFC3339 UTC>",
  "expires_at": "<RFC3339 UTC>",
  "chunk_index": 0,
  "chunk_total": 1,
  "payload_size": 0,
  "chunk_size": 0,
  "encoding": "base64",
  "payload_sha256": "<sha256 complete raw payload>",
  "chunk_sha256": "<sha256 this raw chunk>",
  "data": ""
}
```

### 4.2 字段规则

| 字段 | 规则 |
|---|---|
| `v` | 必须为已支持协议版本；未知 major 拒绝 |
| `protocol` | exact namespace，用于隔离普通资源 |
| `listener_id` | 框架 `TransportProfile.Watermark` 注入的具体 Listener 实例身份；不得使用平台 resource ID 替代 |
| `agent_id` | 8 位小写十六进制真实 AgentID，由agent运行时动态随机生成 |
| `direction` | `agent_to_listener` 或 `listener_to_agent` |
| `created_by` | 必须与 direction 的单一 writer 一致 |
| `kind` | `hello/server_hello/heartbeat/task/result/file/control` |
| `msg_id` | create 前持久生成；同一 chunk set 共享 |
| `correlation_id` | server_hello→hello、result→task 等关联 |
| `created_at` | 诊断与 TTL；不得代替平台 checkpoint |
| `expires_at` | 允许 GC 的最早时间，不表示成功 ACK |
| `chunk_index` | 从 0 开始 |
| `chunk_total` | 大于 0 且不超过配置上限 |
| `payload_size` | 完整 raw payload 字节数 |
| `chunk_size` | 当前 raw chunk 字节数 |
| `encoding` | 固定 `base64` |
| `payload_sha256` | 完整 raw payload hash |
| `chunk_sha256` | 当前 raw chunk hash |
| `data` | 当前 chunk 的严格标准 Base64 |

平台 resource ID 不写入预创建 Envelope；create 成功后写入本地 physical record。

### 4.3 强制验证

- 按字段名解析，不依赖 JSON 或平台字段顺序；
- 拒绝缺字段、重复字段、错误类型、未知版本和越界数值；
- exact-match protocol/listener Watermark/agent/direction/creator/kind；
- 将物化路径中的 Agent/Direction 与 Envelope 交叉验证；
- Base64 严格解码，校验 `chunk_size` 与 `chunk_sha256`；
- 同一逻辑消息的 total、payload size/hash、kind、correlation、creator 必须一致；
- 收齐后按 index 重组，校验完整长度与 hash，只交付一次。

## 5. 平台字段绑定

允许：

1. `structured_fields`：路由字段写平台 properties，payload 写正文；
2. `single_body`：完整 compact JSON 写单一 body/text；
3. `hybrid`：list-visible routing projection 写 metadata，完整 Envelope 写 body。

在 `api_info.json.carrier_contract` 中逐字段记录：

```json
{
  "logical_field": "agent_id",
  "request_path": "properties.agent_id",
  "list_response_path": "items[].properties.agent_id",
  "get_response_path": "properties.agent_id",
  "type": "string",
  "required": true,
  "writable": true,
  "list_visible": true,
  "filterable": true,
  "limit": 64
}
```

List 阶段至少获得 stable resource ID，并满足：

- 已含完整 Envelope；或
- 已含 exact routing projection，仅对入站候选 get；或
- scope 协议专用且 outstanding 有严格上限，对全部 IDs get 的最坏成本满足 rate budget。

平台同时提供 metadata 与正文/media/blob 等多个 payload surface 时，必须按 `carrier-capacity-selection.md` 比较全部候选；不要求 Code-Gen 同时实现多种方式，但选中的单 Carrier 安全原始容量必须至少为 10240 字节，满足安全硬条件后优先容量最大的 binding。payload 不需要 list-visible，bounded direct-get/download 是合法读取闭包。

## 6. 当前 Listener 生命周期状态

Listener 可使用有界进程内 map/state 作为本次运行的唯一事实源；不得要求 SQLite、事务数据库、WAL store 或 Teamserver 扩展存储来恢复重启前的 Agent 会话。Agent 若需要本地临时文件或 checkpoint，必须在断连重上线时明确丢弃或自行处理，且不能成为 Listener 重启恢复的前提。

### 6.1 `scope_state`

```text
listener_id (TransportProfile.Watermark) PK
platform_scope_id
selected_topology
protocol_marker_hash
credential_identity
state
created_at
updated_at
```

### 6.2 `agent_state`

```text
(listener_id, agent_id) PK
platform_agent_container_id nullable
uplink_container_id nullable
downlink_container_id nullable
status
last_seen_at
removed_at nullable
```

未物化的 container ID 必须为 `null`，不得伪造。

### 6.3 `outbox_intents`

```text
(logical_key, chunk_index) PK
envelope_hash
payload_hash
serialized_envelope
create_state
physical_ids[]
attempt_count
next_retry_at
last_error
```

### 6.4 `inbox_physical`

```text
(platform_scope_id, platform_resource_id) PK
logical_key
observed_envelope_hash
parent_or_partition
first_seen_at
state
```

### 6.5 `assemblies`

```text
logical_key PK
chunk_total
payload_size
payload_sha256
received_bitmap
chunk_hashes
temp_path
expires_at
state
```

大 payload 的 chunk 到达后立即 Base64 decode，并按 `chunk_index * stride` 的 64 位偏移写临时文件。不得拼接全部 Base64 文本。

### 6.6 `delivered`

```text
logical_key PK
payload_sha256
delivered_at
retention_until
upper_layer_receipt
```

### 6.7 `cleanup_queue`

```text
platform_resource_id PK
logical_key
ack_operation_key
retry_count
next_retry_at
last_error
terminal_state
```

### 6.8 `poll_checkpoints`

```text
poll_domain PK
platform_scope_or_partition_id
cursor
high_water_time
high_water_resource_id
overlap_window
recent_ids
last_full_reconciliation
```

### 6.9 `removed_agent_tombstones`

```text
(listener_id, agent_id) PK
removed_at
retention_until
cleanup_state
```

## 7. 初始化与 Agent 注册

初始化：

```text
读取最小 credential/selector
→ 获取/刷新 token
→ introspect identity/tenant
→ 发现或幂等创建 listener_root
→ 验证 marker、权限和四种拓扑所需分区
→ round-trip 验证 Carrier 字段与容量
→ 进入循环
```

Hello：

1. Connector 从真实 Agent context 取得 `agent_id`；
2. 在当前 Connector 生命周期内记录 hello intent；
3. 按模型的逐角色 `creation_owner` 创建或发现 Agent/Direction partition；
4. 对 `listener_agent_direction_carrier`，Agent 依次发现/创建 agent container 与 uplink，禁止创建 downlink；
5. Agent 在 uplink 创建 `kind=hello` Carrier，payload 为既定 encrypted beat；
6. Listener 只发现既有 agent/uplink 并读取正确入站 partition，禁止补建 uplink；
7. Listener 解码并验证 decrypted AgentID 与 Envelope/物理 partition 一致；
8. 在当前 Listener 生命周期内提交 registration；
9. Listener 发现/创建 downlink，并以 `protocol + listener_id + agent_id` 建立当前进程运行态；
10. Agent 只等待/发现 downlink 并持续 poll；若等待、poll 或平台请求持续失败至断连阈值，按退避继续使用同一 Watermark 与当前 AgentID 重试，不生成新的协议会话字段。

双方不得因为“看见资源”就认为对方已处理。

## 8. 双向消息状态机

通用 Receiver 顺序：

```text
discover
→ route exact-match
→ read
→ validate envelope
→ record physical observation in process
→ record/decode chunk in process
→ assemble and hash
→ upper-layer delivery
→ record delivered for this Listener lifetime
→ enqueue physical IDs for cleanup
→ ACK
→ commit cleanup completion
```

Agent→Listener：

- `hello`
- `heartbeat`
- `result`
- `file`
- `control`

Listener→Agent：

- `server_hello`
- `task`
- `file`
- `control`

Sender 不创建第二种 ACK 消息。平台资源消失只用于诊断；Receiver 的 durable delivered record 是防重复交付的事实源。

## 9. 四拓扑的发现、路由与隔离

### 9.1 四层

Poll domain：

```text
(listener_root, agent_container, direction_container)
```

只列方向容器 direct children。Envelope 与物理 parent 不一致时隔离。物理路径是首要过滤，Envelope 是完整性校验。

### 9.2 Agent 三层

Poll domain：

```text
(listener_root, agent_container)
```

必须 exact-filter `direction` 和 `created_by`。若平台无服务端过滤，记录每 Agent outstanding 上限、最坏 pages/gets 和 rate budget。

### 9.3 Direction 三层

Poll domain：

```text
(listener_root, direction_container)
```

必须 exact-filter `agent_id`。Agent 不得 ACK 其他 Agent 的资源。若平台 list 会返回所有 Agents，必须提供协议 scope 总 outstanding 上限和公平调度。

### 9.4 两层共享

Poll domain：

```text
listener_root
```

必须 exact-filter protocol、listener_id(Watermark)、agent_id、direction、created_by。没有服务端过滤时，只有在协议专用 scope、严格 high watermark、完整分页和 rate budget 均证明可行时匹配。

## 10. 容量与分片

不得使用跨平台固定 chunk size。`MIN_SAFE_RAW_CARRIER_BYTES=10240` 是发布硬门禁，不是默认分片值；在达到该下限的候选中应选择已证明安全容量最大的 surface。记录：

- payload field 的 bytes/characters/code-points 上限；
- metadata 与总 resource 上限；
- create/batch request bytes、items、嵌套深度；
- JSON、Base64、multipart、转义和平台变换开销；
- 静默截断、归一化或富文本拆分行为。

Base64：

```text
B64(n) = 4 * ceil(n / 3)
```

仅当 payload 嵌入 Base64/JSON 字段时使用下列简单限制；raw/media body 采用自身 bytes/stream 限制，不得错误套用 JSON parser 或 Base64 膨胀：

```text
L = 瓶颈总限制
H = 最坏 Envelope + 平台 wrapper，data="" 时开销
M = 明确安全余量
A = L - H - M
N_safe = 3 * floor((4 * floor(A / 4)) / 4)
```

多重限制必须实现真实 serializer 的 `fits(n)`，用二分搜索求最大 raw chunk：

```text
fits(n):
  data = base64(dummy_bytes(n))
  request = serialize_real_create_request(worst_case_envelope, data)
  return all_field_limits_ok
     and request_bytes_ok
     and item_count_ok
     and nesting_ok
```

非末尾 chunk 选择 3 的倍数。必须记录 `N_exact`、`N_safe`、余量、瓶颈和有效利用率。完整 chunk set 只有在重组、hash、上层交付和本次 Listener 生命周期内 delivery record 写入后整组 ACK。

## 11. Pagination 与 checkpoint

优先顺序：

1. sync/delta token；
2. cursor pagination；
3. `(created_time, stable_resource_id)` watermark + overlap。

禁止把会因 delete 漂移的 raw offset 作为唯一 checkpoint。

每个物理 poll domain 在当前 Listener 生命周期内维护 checkpoint。要求：

- 使用官方合法 page size；
- 遍历所有后续页；
- 达到轮次预算时保存 continuation，下轮继续；
- checkpoint 不越过未记录候选；
- overlap、重复、乱序、eventual visibility 由进程内 dedupe 处理；
- cursor expiry 回退到有界 overlap/full reconciliation；
- 多 Agent 公平调度，不能让一个大 backlog 饿死其他 Agent。

## 12. ACK、去重与交付保证

正常 ACK 顺序：

```text
delivery record
→ cleanup_queue record
→ delete/trash/update-mark
→ verify terminal response
→ cleanup completion record
```

若平台使用 update/mark 而非 delete：

- active poll 必须稳定过滤 terminal state；
- mark 操作必须幂等；
- retention/GC 必须有界；
- Receiver 必须有写权限；
- 终态不能影响其他消息或普通资源。

去重键：

- physical：`(scope_id, platform_resource_id)`；
- logical：`(protocol, listener_id, agent_id, direction, msg_id)`；
- chunk：logical + `chunk_index`。

交付保证：

```text
current-session at-least-once discovery + idempotent delivery
```

除非平台、当前进程状态和上层处理可进入同一事务，否则不得写 exactly-once；更不得宣称 Listener 重启后的交付保证。

## 13. 断连与 Listener 重启恢复

Create timeout：

1. create 前记录本次会话 outbox；
2. 保持原 `msg_id/chunk_index`；
3. 使用 overlap list/search 重发现；
4. 内容一致则绑定 physical ID；
5. 无法确认时重试同一 intent；
6. 相同 logical/chunk 但 hash 冲突时隔离；
7. 完整交付后清理所有一致副本；若 Listener/服务器已重启或连续请求失败到断连阈值，保留 Watermark 和当前 AgentID，按退避继续 poll。

断连窗口：

- Listener/服务器重启：仅 Listener 进程内记录失效；Agent 不改变身份或创建新的协议会话。下一次有效 poll 以同一 Watermark/AgentID 恢复运行态；
- delivery record 后、ACK 前的进程内失败：仅在同一 Listener 仍存活时重试 cleanup；进程重启后重新分页并以稳定 ID/`msg_id` 去重；
- ACK 后、completion 前：同一进程按官方 not-found/terminal state 幂等结束；
- assembly 中途或 cursor 丢失：同一 Agent 进程可使用本地临时状态恢复；若不能恢复则继续在同一 Watermark/AgentID 范围内重新发现，不得要求 Listener 恢复内存状态。

## 14. Heartbeat、并发与流控

Heartbeat 是独立空 payload Carrier。Listener 在当前进程记录 tick 后 ACK。连续缺失 heartbeat 或可重试错误耗尽时，Agent 按退避继续以同一 Watermark/AgentID poll。

每个 `(listener_id, agent_id, direction)` 只有一个逻辑 writer 和 receiver。生成代码仅支持 single active Listener；Listener/服务器重启不改变该范围。

必须定义：

- 每方向、每 Agent、全 scope outstanding 上限；
- high/low watermark；
- max chunk count 与 max logical payload；
- poll/create/ACK rate budget；
- max pages/gets/deletes/duration per round；
- heartbeat interval；
- 429/Retry-After、5xx、permission 和 eventual consistency 处理。

达到 high watermark 时暂停/降速发送，优先消费和 cleanup；降到 low watermark 后恢复。

## 15. Watermark、AgentID、TTL 与清理

`listener_id` 使用框架 Watermark，`agent_id` 使用 Agent 进程启动时的运行时身份：

1. Agent 以 `listener_id + agent_id` 幂等创建或发现自己的平台范围；
2. Listener 重启后通过下一次 poll 重新发现该范围；
3. Agent 进程重启生成新的 AgentID，并使用新的范围；
4. 旧 AgentID 的残留在 TTL 到期后按精确 marker 清理。

所有物理 cleanup 必须 exact-match：

```text
protocol + listener_id + agent_id + direction + marker/parent
```

删除 Agent 时先写 removed-agent tombstone，再停止 runtime，完整分页尝试清理该 Agent。
无法删除的 Carrier 转为本次进程内逻辑 ACK，并由 TTL、Watermark、AgentID、rotation、
残留数量/字节上限和告警保持有界。禁止按模糊标题、substring 或 display name 删除；
清除失败优于误删无关数据。

## 16. Credential 与自动 provisioning

Listener 和 Connectors 使用零个或一个 credential/config set。

必须执行认证闭环：

- 精确 credential/client 类型；
- token acquisition/refresh；
- required/conditional fields；
- Listener 与 Connector 请求；
- permission scopes；
- identity/tenant introspection；
- selector 最小化；
- runtime-derived scope/container IDs；
- token expiry、rotation 和 revocation。

可由 API 稳定发现/创建的资源 ID 不得要求 operator 输入。只有无法安全消歧时允许一个最小 selector。

## 17. API 映射契约

`api_match.json.topology_match` 只记录选中拓扑、候选角色映射和实际 Carrier 字段映射。
完整通信实例不得写入 `api_match.json`；应物化到 `communication_model.md`，机器可读运行时
部分写入 `api_info.json`：

```json
{
  "reference_model": "generic_four_topology_resource_communication",
  "topology": "listener_agent_direction_carrier",
  "topology_bindings": {},
  "carrier_field_mappings": [],
  "envelope_binding": {},
  "durable_state": {},
  "transition_bindings": {},
  "invariants": {}
}
```

`api_info.json` 必须包含：

- `carrier_contract.logical_fields`；
-真实 request/list/get response paths；
- stable ID、parent/scope 和 terminal-state paths；
- create/list/get/ACK operations；
- pagination contract；
- capacity constraints 与 chunk calculation；
- mock state 与副作用。

`communication_model.md` 必须实例化本文所有适用章节，不得只输出资源树。

## 18. Mock contract

Mock 必须使用真实 API-shaped state：

```python
state = {
    "scopes": {},
    "partitions": {},
    "carriers": {},
    "cursors": {},
    "rate_limit": {},
}
```

必须验证：

- 四种层级中所选拓扑的 create/discover/verify；
- Hello/server-hello；
- heartbeat；
- task/result；
- 单 Carrier 与多 chunk；
- exact capacity boundary 与多 1 byte；
-分页、overlap、duplicate、乱序和 cursor expiry；
- create timeout before/after commit；
- 当前会话 delivery record 后 ACK 失败，以及 Listener 重启后的稳定身份恢复；
- ACK 成功后 completion 前的同进程失败；
- mixed Listener Watermark/Agent/direction 与普通资源；
- 优先物理 cleanup；失败时当前会话 dedupe 与 bounded residual cleanup；
- Agent 断连后有界退避持续 poll；不得测试或要求 durable store 重启恢复。

Mock 不得用隐藏 queue 绕过真实 create/list/get/ACK 路径。

## 19. 实例化检查表

- [ ] 选择并完整绑定四种拓扑之一。
- [ ] 未物化的 Agent/Direction 有 exact encoded fields。
- [ ] 物化的 Agent/Direction 与 Envelope 交叉校验。
- [ ] 每个物化 container/partition 只有一个 `creation_owner`；四层拓扑中 Agent 创建 uplink、Listener 创建 downlink，双方无同角色 create-if-missing。
- [ ] Carrier stable ID、scope relation、create/list/get/ACK 均有官方证据。
- [ ] 已枚举 metadata、正文/media/blob 等 payload surface；`capacity_selection` 证明选中 `N_safe >= 10240`，满足硬条件后容量最大；secondary-only 证据带真实平台验证义务。
- [ ] 一 Carrier 只承载一个 Envelope/chunk。
- [ ] 使用真实 `agent_id`，无随机 connection ID。
- [ ] Envelope 全字段有平台 request/list/get path。
- [ ] chunk size 来自官方限制、真实 serializer、Base64 公式和边界测试。
- [ ] 所有 poll domain 完整分页并维护当前进程 checkpoint。
- [ ] outbox/inbox/assembly/delivered/cleanup/checkpoint 的存活范围明确为当前进程或 Agent 本地状态；Listener 重启不要求恢复。
- [ ] 当前 Listener 生命周期内 delivery record 后才 ACK，chunk set 整组 ACK。
- [ ] create timeout、duplicate、conflict 与断连窗口有界；Listener 重启后 Agent 持续 poll 恢复。
- [ ] high/low watermark、TTL、按 AgentID 隔离、优先物理 cleanup 和有界残留完整。
- [ ] credential 闭环成立，runtime-derived IDs 未变成人工输入。
- [ ] mock 走真实 API-shaped 路径并覆盖 Agent 断连后的持续 polling 以及 Listener 重启后的自动恢复。
