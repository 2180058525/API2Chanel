# 任务：契约与命名约定

## 目标

为生成的第三方通信通道定义不可变的跨文件契约。

## 输入

- `communication_model.md` 开头的“已物化的平台拓扑”章节，以及后续 channel
  architecture、state machines、initial conditions 与 cleanup invariants
- `api_info.json.listener_name`、`protocol`、`credential_model`、`auth` 和完整
  credential-use contract
- `api_info.json.selected_apis`、`carrier_contract`、`limits` 与 `mock_contract`
- `api_info.json.temporal_contract`：时间字段表示法、单位、时区、转换、关系和 Oracle cases
- Listener 工作流和 agent 工作流约定

`ModuleIR`、`AuthSpec`、`ApiContractSpec` 和 `CommunicationStateMachine` 只能从上述
两个下游契约即时派生。

## 🔴 输入模型完整性检查

Codegen 只能消费第一阶段已发布的两个闭合下游契约。开始生成前必须检查：

- `communication_model.md` 的第一个正式章节是“已物化的平台拓扑”，明确包含唯一选中
  topology、带平台资源类型/标识字段/parent scope 的角色绑定、topology edges、编码字段
  说明、Envelope bindings、当前 Listener 生命周期内的状态、断连重上线 transition/API 对照和 invariants。
- 该章节开头的 `platform/protocol/listener_name` 三行标识表必须与 `api_info.json` 逐字相等；
  Codegen 不得再次缩写、去分隔符、改变大小写或接受 alias。
- 后续 channel architecture 与 state machines 必须严格保持该已物化拓扑，不得根据
  `selected_apis` 自行重组通信协议。
- 文档中每个 `api_info.json.selected_apis.<operation_key>` 引用必须存在；每个 selected API 必须有实现消费者。
- `temporal_contract.status` 必须为 `required` 或有理由的 `not_applicable`；required 时每个字段、转换和关系都必须能定位到 Listener/Connector 的唯一实现。单位不明或转换缺失时阻断，禁止猜测。
- 每个 `selected_apis.<operation>.consumed_fields` 条目必须带合法 `in` 来源（`response`/`path`/`query`/`header`/`request`/`derived`）：只有 `in: response` 的字段从响应体解析；`in: path` 的字段从 URL 路径模板占位符取得且响应体不得回显；`in: query/request/header` 从对应位置取得；`in: derived` 由本地派生。`data.*` 指针只允许出现在 `in: response`，`{placeholder}` 只允许出现在 `in: path`；任何缺失或矛盾（例如 get-by-id 响应不回显 ID 却声明 `in: response`）直接阻断并回退 Model-Gen，禁止从响应体猜测字段。
- `communication_model.md` 必须使用简体中文；文件名、JSON/API/代码标识符和官方专有名词可以保留原文。
- `api_info.json.credential_model` 与 `auth` 必须完整说明获得凭证后的使用：输入字段、
  token exchange/认证 operation、request injection、refresh、expiry/revocation
  observation、listener/agent 使用方式和失败恢复。每个派生字段必须引用有效
  discovery operation key，且不得被列入人工必填配置。
- 上线、heartbeat、任务、结果、文件上传下载、ack、TTL、rotation/compaction、stale cleanup 与 Listener 重启后的持续 polling 恢复必须形成闭环；Listener/服务器重启不得改变运行中 Agent 的 Watermark/AgentID 身份。
- 平台资源类别不再决定 reference model；Calendar、Chat、File、Document 等资源均按
  “已物化的平台拓扑”中已经带入平台对象的角色绑定实现。
- 每个 topology binding 必须有对应 create/discover/verify/cleanup operation；未物化的
  `agent_id` 或 `direction` 必须按 `encoded_fields` 写入和读取。
- 每个物化 container/partition 必须给出唯一 `creation_owner`、非创建方 discover-only
  行为和 bootstrap 顺序。四层拓扑必须是 Agent 创建 agent/uplink/poll、Listener
  验证后创建 downlink；缺失或双边 find-or-create 均视为上游契约不闭合。
- File/Object 仅是物理资源变体：支持 resumable 时实现 upload session；Agent 接收大文件
  时采用 per-chunk decode 与 temp-file offset write，但不得改变统一 Envelope 或状态机。

如果上述检查失败，不要生成 listener 或 Connector；要求第一阶段重新发布
`communication_model.md` 或 `api_info.json`。不得读取 `api_match.json` 或
`auth_setup.md` 补齐缺口。

## 必须做出的决策

- 逐字复制 `api_info.listener_name`，不得重新命名。
- 从该 canonical `listener_name` 去掉 `Beacon` 前缀，唯一派生 connector 后缀 `Xxx`。
- 逐字复制 `api_info.protocol`。其合法性（`^[a-z][a-z0-9]*$`、稳定简称、禁止角色词和
  无依据版本后缀）已由 Model-Gen identity validator 负责；若不合法或与模型不一致，
  必须 blocked 并回退 Model-Gen，Codegen 不得自行把 `feishu_group_chat` 改成
  `feishugroupchat`。
- 确定这是已知协议还是全新协议。
- 确定 listener profile JSON 的精确字段：只包含按最少独立获取动作设计的人工输入字段、具有默认值的通用调优字段，以及框架必需字段；同一 acquisition group 共同取得且 API 必需的 ID/secret 必须完整保留，运行时派生 token/identity/resource ID 不得成为用户必填字段。
- 确定第三方元数据中的 agent 身份字段：
  - 统一使用真实 `AgentID`：connector 通过 `Connector::SetAgent(g_Agent)` 获得 `Agent*`，从 `this->agent->info->agent_id` 读取并格式化为 8 位十六进制；第三方平台元数据和 listener Teamserver 调用使用同一个真实 ID。
- 确定统一测试 endpoint 契约：
  - 正式 endpoint 逐字来自 `api_info.json.selected_apis`；
  - Listener 使用包级 `llmccE2EMockPort` 和 Makefile linker `-X` 注入；
  - Connector 使用 `LLMCC_E2E_MOCK_PORT` 编译宏；
  - 注入时只把 scheme/authority 换成 `http://127.0.0.1:<port>`，保留正式 path/query；
  - 该端口不属于 profile、UI、credential 或普通运行时 config。

## 必须输出

- 为所有后续任务提供简短的契约摘要：
  - listener 目录名
  - `config.yaml` 中的 `listener_name`
  - `config.yaml` 中的 `protocol`
  - connector 头文件/源文件名
  - **profile 模式**：已知专用 profile **或** 新协议的 `ProfileGeneric`
  - 必需的 auth/config 字段
  - 运行时派生字段、发现 operation keys、选择/创建规则和 Agent 侧解析方式
  - **身份/加密模式**：connector 通过 `SetAgent` 获取真实 `AgentID` 并写入第三方元数据/对象名/路径；listener 仍从解密后的 beat 解析真实 `AgentID` 作为 Teamserver 源 of truth，并校验两者一致。

## 🔴 Profile 模式决策（关键）

对于**全新协议**：
- **profile 模式始终为 `ProfileGeneric`**。
- Go 服务端的 `GenerateProfiles` 没有新协议的 case → 落入 `default` → 将原始 JSON 字节打包为 `ProfileGeneric{size, data}`。
- Agent 的 `AgentConfig.h` 没有 `#if defined(BEACON_XXX)` 分支 → 落入 `#else` → 使用 `ProfileGeneric`。
- `ConnectorXxx::SetProfile` **必须**转换为 `ProfileGeneric*` 并从 `data` 解析 JSON。
- `TransportProfile.Watermark` 不属于该 JSON；框架将其解包至 `this->agent->config->listener_type`。Connector 必须在 `SetProfile` 中将其格式化为 8 位小写十六进制 `listener_id`。
- **绝不**添加专用的 `ProfileXxx` 结构体并期望框架来填充它。
- **绝不**编辑 `AgentConfig.h` 来添加分支 — 这是胶水代码，框架约定有意避免。

对于**已知协议**（已有 `AgentConfig.h` 分支，如 `BEACON_HTTP`）：
- 使用现有的专用 profile 结构体。
- 服务端通过 `PackArray` 按特定顺序打包字段。
- Agent 按匹配顺序解包。

## 检查项

- `listener_name=BeaconXxx` 和 `ConnectorXxx` 后缀完全匹配。
- `protocol` 通过 `^[a-z][a-z0-9]*$`，且是平台简称而不是框架描述；
  例如 Google Drive 必须优先为 `gdrive`，不得为
  `adaptix.google_drive.v1`、`google_drive` 或 `beacon-gdrive`。
- `protocol` 在 `config.yaml`、listener profile JSON 和 agent connector 假设中完全一致。
- 没有任何任务要求编辑框架胶水代码（`AgentConfig.h`、`ApiLoader.h/.cpp`、`ConnectorFactory.h`）。
- Listener/Connector 均存在统一 Mock 端口开关，正式构建不注入时仍使用官方 endpoint，
  且不存在 Profile/UI/runtime base URL 配置。
- 对于新协议：确认 profile 模式为 `ProfileGeneric`（不是专用结构体）。
- 对于新协议：确认 connector 不从 `beat[4:8]` 派生 `AgentID`；这些字节是密文。connector 必须使用 `this->agent->info->agent_id`。
- 对于新协议：确认 connector 从 `this->agent->config->listener_type`（而非 ProfileGeneric JSON、operator 配置或 beat）取得并格式化 Listener Watermark。
- 对四层拓扑：确认 Listener 无 uplink create call site，Connector 无 downlink create call site。

## 常见错误

- 🔴 **致命**：为新协议定义专用的 `ProfileXxx` 结构体，并在 `SetProfile` 中将 `void* profile` 强制转换到它 — 瞬间崩溃，无日志。
- 🔴 **致命**：为新协议向 `AgentConfig.h` 添加 `#elif defined(BEACON_XXX)` — 这是不必要的胶水代码，违反了零胶水约定。
- 🔴 **致命**：把 `SetProfile` 收到的 encrypted beat 当明文，读取 `beat[4:8]` 作为真实 `AgentID`。
- 🔴 **致命**：把 `in: path` 的路径参数 ID（如 get-by-id 的 `chat_id`/`message_id`）当作响应体字段从 `data.*` 解析；get/detail 响应不回显路径 ID 时必须直接用已知路径值补齐对象身份。
- 🔴 **致命**：对 hello/registration beat 再次 RC4 加密，导致 listener 解密后无法解析。
- 🔴 **致命**：Listener 与 Connector 都能创建同一方向 container，导致最终一致性窗口生成两个同名不同 ID 的 uplink/downlink。
- 在一个文件中使用平台品牌名，在另一个文件中使用标准化协议名。
- 生成 `ConnectorXxx.c` 而不是 `ConnectorXxx.cpp`。
- 生成 `ConnectorManagerRegister` 或 builder config 补丁。
- 在 UI 中添加了配置字段但没有在 `TransportConfig` 中添加，或反之。
- 因为 API path 需要资源 ID，就把可通过 credential 自动发现的 `calendar_id`、`folder_id` 或 tenant ID 添加为 UI/Profile 必填字段。
- 为了让 UI 少一个字段，删除同一次 credential 创建/下载共同给出的 secret，导致真实 token/API 请求失败或迫使 operator 重建另一类 credential。
