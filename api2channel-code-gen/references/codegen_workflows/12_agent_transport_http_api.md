# 任务：Agent 第三方 API 传输

## 目标文件

`ConnectorXxx.cpp`

## 目标

实现 agent 端通过选定的第三方服务进行通信所需的 API 操作。

开始前读取 `15_agent_connector_implementation_blueprint.md`。本文件中的“操作”不是
可选建议：凡 `api_info.json.selected_apis` 或通信状态机引用的能力，都必须有实际
wrapper、call site、状态更新、错误分类和恢复入口；不能只在头文件声明，也不能用空
helper 交给第三阶段补齐。

## 必需操作

具体的操作名称是通用的，但 connector 通常需要：

- 验证/访问检查
- 创建/写入消息
- 列表/搜索消息
- 读取/详情消息（当列表只给出摘要时）
- 更新/追加消息（当通道使用长生命周期对象时）
- 删除/确认消息

此外，每个 Connector 必须具备以下控制流职责：

- `EnsureAuthenticated`：token/API-key/signature 获取、缓存、刷新和一次安全重放；
- `ResolveRuntimeState`：自动解析 Agent 侧所有 runtime-derived values；
- `ResolveOrCreateAgentOwnedResources` + `VerifyAgentOwnedResources`：只对契约指定为 Agent 创建的资源执行确定性发现、幂等创建、direct-get 和 eventual-visibility wait；Listener-owned 资源只能发现/验证；
- `EstablishPollingState`：验证 `SetProfile` 已由 `this->agent->config->listener_type` 物化 Listener Watermark，读取运行时 AgentID，创建/验证 Agent-owned 资源；随后通过持续 poll、heartbeat、task/result 维持通信。不得增加 hello、generation 或 session fencing。
- `SendHeartbeat`、`SendResult`、`PollTasks`：形成 steady-state 闭环；
- `ProcessListPage`/等效页处理：先保存 continuation，再两阶段分类；
- `DeleteCarrier`/等效 ACK：typed observation + 当前会话 cleanup intent；
- 契约要求时的 checkpoint、chunk temp-file、resumable upload 与 exact cleanup。

所有 create/list/get/download wrapper 必须忠实实现 `capacity_selection.selected_payload_binding`。列表只提供 stable ID 时，`ProcessListPage` 分类后调用 bounded direct-get/download；选中正文/raw media 时使用长度化二进制流和 hash，不得退回小 metadata field，也不得把正文塞入 JSON parser。

若 root/default/self 等资源在请求里允许 alias，`ResolveRuntimeState` 必须先解析并
验证其 canonical opaque ID，或保存足以证明 alias-scoped provenance 的 typed state。
`ResolveOrCreateAgentOwnedResources`、`VerifyAgentOwnedResources` 和 checkpoint 不得把请求
alias 与 create/list/get 响应的 canonical parent/resource ID 做字面比较。Google
Drive 的 `"root"` 与返回的真实 root ID 是典型案例。

## HTTP/API 规则

- Connector 的底层 HTTP endpoint 选择必须支持测试编译宏
  `LLMCC_E2E_MOCK_PORT`。未定义时逐字使用契约中的正式 URL；定义时静态拒绝
  `0` 或大于 `65535` 的值，并将正式 URL 的 scheme/authority 替换成
  `http://127.0.0.1:<port>`，保留 path/query。底层 URL parser 必须同时支持
  `http://host:port` 与正式 `https://host`，并把解析出的端口传给
  `InternetConnectA`。认证、API、upload/download 的全部请求都走同一 helper。
- 不得从 Profile、UI、credential、checkpoint 或普通运行时配置读取 base URL/host；
  测试开关只能是编译宏，且不得硬编码固定测试端口。测试 HTTP 模式只验证 API/状态机
  功能，不要求 TLS、证书或 SNI 测试。
- 先读取 `../agent-common-interfaces.md`，直接复用公共 JSON、Base64/Base64URL、
  percent encoding 和字符串接口；禁止平台前缀的重复实现。
- Profile 用 `TransportJsonParsePackedString`；每个 JSON HTTP response、嵌套 JSON
  string Envelope 和 JSON checkpoint 分别只调用一次 `TransportJsonParse`，随后只用
  typed accessors。raw file/download 与契约明确的 binary checkpoint 按长度化二进制
  contract 处理。不得调用旧 `TransportJsonExtract*` 或扫描 `"items"`/对象边界字符串。
- 使用第一个模块的 API 契约；不要发明端点。
- 使用正确的 `Content-Type`：
  - 许多 OAuth token 刷新端点使用 form URL encoded
  - API 对象写入使用 JSON
- 根据认证位置添加 Authorization/query/body 凭据。
- 检查每个 HTTP 状态码。
- 除非契约标记某状态为幂等成功，否则将非 2xx 视为失败。
- 使用可靠的读取循环读取响应体；不要仅依赖 `InternetQueryDataAvailable` 作为唯一条件。
- 如果使用 list/search/poll，先按 API 契约校验页大小等数值参数处于官方最小值与最大值之间，再实现分页/游标；不得因只期待一条 task 就请求非法的 `page_size=1`。
- 当消息可能超过一页时遍历至官方终止条件，跨页以稳定 ID 去重并 ack 已处理项；单轮预算耗尽时保留 cursor/checkpoint 供当前 Agent 进程的下轮继续。Listener/服务器重启或短暂断连时保留稳定 Watermark + AgentID 的资源 scope，并在下一轮 poll 重新发现必需状态；只有契约中的 `single_page_proof` 成立时才可省略。
- 对 429/5xx 和文档中的配额状态使用退避策略。
- 底层 HTTP 函数必须循环读取到 EOF；对 `used + incoming + 1` 做溢出和
  `MAX_HTTP_RESPONSE_SIZE` 检查，grow 使用 allocate-copy-free。读取失败、截断或超过
  上限必须返回明确错误，不能当作空页。
- 默认生成的 transport/API helper 必须包含开启状态的排障日志，至少覆盖：
  - SetProfile/profile parsing 成功或失败；
  - token refresh/auth 成功或失败（只记录过期时间/状态码/错误码，不记录 token/secret）；
  - create/list/read/delete/update API 调用的状态码、返回长度和对象 ID；
  - 分页、page token、sync token、anchor/start/end 时间窗口是否启用；
  - 时间窗口使用的原生单位、转换后的请求值以及关系验证结果；日志不得包含 secret，但应足以区分毫秒/秒/RFC3339 路径；
  - 任务扫描数量、过滤原因、接收 task、删除/ack、发送 result；
  - chunk send/receive/reassembly 状态。

## 通道规则

- 在可能时创建包含真实 `AgentID` 和方向的确定性对象名称/元数据。
- connector 在 `SetProfile` 前已经通过 `SetAgent(g_Agent)` 获得 `Agent*`，必须用 `this->agent->info->agent_id` 格式化出的真实 `AgentID` 发送 hello、heartbeat、result 并轮询 task。
- 当 API 支持时，至少对一个方向使用直接已知对象 ID 查找。
- 不要仅依赖默认的 list/search 排序。
- 通过对象/消息 ID 或读取索引去重消息。
- 如果向一个字段追加多条消息，一致地实现分隔符计数和转义。
- 传输 API helper 只做 HTTP、认证、base64/JSON、分片、过滤、ack/delete；不要在 `SendResult`、`PollTasks`、`SendHeartbeat`、`CreatePage` 等 helper 内部做 RC4。RC4 只属于 `Exchange` 的 task/result 边界，beat RC4 只属于 agent core/listener 边界。
- `PollTasks` 必须把页级解析、候选识别和候选严格校验分开。先复制 next token/
  `has_more`，再遍历 items；非候选即使缺少 Envelope/chunk 字段也直接忽略且无副作用，
  正匹配畸形候选返回错误/隔离且不 ACK。
- 对于大负载，按照 `16_chunking_and_reassembly.md` 实现发送方分片和接收方重组：将数据拆分为带有 `msg_id`/`seq`/`total` 的分片 API 对象；将分片状态存储在 connector 成员变量中；当所有分片到达时重组；重组后删除分片对象；在重置/错误/关闭时释放分片状态。
- 当 selected binding 将 payload 嵌入 JSON string 时，应用层 raw chunk 必须使完整
  Base64+JSON Envelope 严格小于当前 `TransportJsonParse` 输入上限；selected raw/media
  body 则按二进制 stream/HTTP 上限验证，正文不进入 JSON parser。不得把 resumable
  transport chunk 当作应用层分片上限。
- `listener_agent_direction_carrier` 的 File/Object 模型必须按固定顺序执行：创建/复用 Agent folder → 创建/复用 uplink → 发布有效 poll/heartbeat → 反复发现 Listener 在该有效 poll 后创建的 downlink → Active。Connector 绝不能创建 downlink；list 暂未发现 downlink 时只能在预算内继续等待，不得以 create-if-missing 补建。Active 后只 list 自己的 downlink，不得 list 根目录所有 files 再过滤。
- 若selected APIs支持resumable，Agent object upload必须保存session URI与offset，按官方alignment发送range chunks并处理progress/status probe/finalize；不得以逻辑消息已分片为由退回simple upload。
- File/Object入站chunk下载后立即独立Base64 decode并按64位偏移写temp file；只有完整验证且framework需要连续buffer时才一次读取。HTTP helper不得返回全套encoded chunk strings给上层拼接。

## 常见错误

- 硬编码旧时间戳或固定 TTL，导致对象在默认 API 视图中被隐藏。
- 从字段名或数值位数猜时间单位；把平台 response timestamp 不经契约转换直接用于另一 endpoint；发送 `end <= start`（契约要求严格大于时）或 `end < start` 的请求。
- 忽略美化打印的 JSON 或嵌套的响应体。
- 只读取列表结果的第一页。
- 假设 delete 总是返回 JSON 体。
- 盲目重试写入，创建重复的命令/结果消息。
- 让 API helper 和 `Exchange` 同时加密/解密，造成双重 RC4。
- 声明了 `OpenChunkTempFile`、`WriteChunkToTempFile`、resumable/session 或 checkpoint
  helper，但实现只有固定返回值或未使用参数。
- 请求用 `"root"`/`"default"` 等 alias，响应却返回 canonical ID，而代码仍做字面
  parent 比较或把 alias 写入 durable resource state。
- Agent 与 Listener 都对 uplink/downlink 执行 find-or-create，在最终一致性窗口中生成同名但不同 ID 的重复方向容器。
