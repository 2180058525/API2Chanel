# 通用第三方通道代码生成工作流

本目录将大型的 agent/listener 工作流拆分为更小的可复用任务，用于在任意第三方服务上生成通信通道。

任务设计上刻意保持通用性。不要对 Google Calendar、Feishu、GitHub、Slack、对象存储、工单系统、粘贴服务或任何其他平台做特殊处理。使用第一阶段产生的 API/状态机产物来决定具体的资源和操作。

## 输出模型

生成的模块必须是可直接复制安装的：

- Listener 输出：一个完整的 Go listener 目录，通常为 `beacon_listener_<protocol>/`。
- Agent 输出：仅 `ConnectorXxx.h` 和 `ConnectorXxx.cpp` 两个文件。
- 不为 `profile.yaml`、`go.work`、`ConnectorManager`、agent builder 配置、命令注册或 Makefile 注册表生成框架胶水补丁。

## 强制约定

- `config.yaml` 中 `listener_name` 应为 `BeaconXxx`。
- `BeaconXxx` 映射到 agent connector 类/文件 `ConnectorXxx`。
- `config.yaml` 中 `protocol` 必须与 listener profile JSON 中的 `protocol` 一致。
- 已知协议可以使用现有的专用 profile 打包方式。
- 全新协议将 listener profile JSON 作为 `ProfileGeneric{size,data}` 接收，`ConnectorXxx` 必须自行解析。
- ⚠️ **绝不**将 `void* profile` 强制转换为新协议的专用平台结构体 — `AgentConfig.h` 中没有对应的 `#ifdef` 分支，因此实际对象是 `ProfileGeneric`。转换为错误的结构体会读取垃圾指针，导致 agent 瞬间崩溃且没有任何日志输出。这是新 connector 无声崩溃的首要原因。

## 生成顺序

1. 阅读 API 操作目录、选定的通道 API、通信状态机、认证规范和 API 契约。
2. 生成 listener 元数据/构建/UI 文件。
3. 生成 listener 生命周期和传输状态文件。
4. 生成第三方 API 客户端和消息映射。
5. 先读取 `15_agent_connector_implementation_blueprint.md` 建立固定函数、适用通用
   helper 与平台物化 helper 的完整清单，再生成 agent connector 头文件和实现。
6. 确认规定的 listener 与 Connector 输出文件均已写入生成目录，然后结束第二阶段。

第二阶段不运行结构检查、编译、mock e2e，也不执行失败修复。以上工作全部由
`api2channel-mocking` 第三阶段完成。

## 横切规则

- 绝不硬编码凭据。所有凭据来自 listener config/profile JSON。
- 不要记录完整的 token、refresh token、session key 或明文 task/result 内容。
- 保持 Adaptix 加密边界：
  - `SetProfile(..., beat, beatSize)` 收到的 beat 已经由 agent core 使用 listener `encrypt_key` 做 RC4 加密；connector 只能复制并做传输编码，不能再次加密、不能解密、不能从 `beat[4:8]` 读真实 `AgentID`。
  - 框架会在 `SetProfile` 前调用 `Connector::SetAgent(g_Agent)`。新 connector 必须通过 `this->agent->info->agent_id` 读取真实 agent id，并格式化为 8 位十六进制；不要从 encrypted beat 解析。
  - 新协议的 Listener Watermark 也不在 `ProfileGeneric.data`：服务端把它打包为公共 listener type，Agent 解包至 `this->agent->config->listener_type`。`SetProfile` 必须把该值格式化为 8 位小写十六进制的 `listener_id`；不要从 JSON、operator 配置或 beat 读取。
  - listener 是唯一解密 hello/registration beat 的一方：传输解码后使用 listener `encrypt_key` RC4 解密，再解析 `agentType + AgentID + extraBeat`。
  - listener 传输经过 session-key 加密的 task/result 字节，不解密或重新加密它们。
  - agent connector 只在 `Exchange` 中对非空 result/task 使用 `sessionKey` RC4：发送 result 前加密，接收 task 后解密。
  - 空 heartbeat/no-op 不使用 `sessionKey` 加密；它是空传输消息或元数据 tick，不是加密数据包。
- 外部第三方元数据、对象名或路径统一使用真实 `AgentID`（来自 `this->agent->info->agent_id`）。Teamserver API 始终使用 listener 解密 beat 后得到并校验一致的真实 `AgentID`。参见 `17_agent_identity_and_crypto.md`。
- 处理分页、可重试的 API 错误、认证刷新、速率限制、重复消息和幂等的确认/删除。
- **通过分片处理大负载**：每个通道都有单对象大小限制。当 task/result 或文件数据超过通道单对象容量时，发送方必须按 `communication_model.md` 分片，接收方必须重新组装。分片大小必须根据 `api_info.json` 中的官方 API 限制推导。参见 `16_chunking_and_reassembly.md`。
- **文件对象按已物化 topology 建目录**：只有 `selected_topology` 为
  `listener_agent_direction_carrier`，且目标 File/Object API 确实物化了 per-Agent/
  per-direction container 时，才生成 Listener-name root → AgentID → `uplink`/
  `downlink`，以 valid poll 确认运行态，并让双方只 poll 自己的方向目录。其他
  topology 严格按 `role_bindings` 与 `encoded_fields` 实现，禁止强行套用 GDrive
  层级。具体状态、API与Agent实现分别遵循 `06_listener_transport_state.md`、
  `07_listener_api_client.md`、`10_agent_connector_header.md` 和
  `12_agent_transport_http_api.md`。
- **物化资源采用单创建者**：每个 container/partition 必须逐角色服从模型中的
  `creation_owner`。四层拓扑固定由 Agent 创建 agent/uplink 并持续 poll，Listener
  验证后创建 downlink；Listener 禁止创建 uplink，Connector 禁止创建
  downlink。最终一致性只允许发现重试，不允许对端补建同名资源。
- **支持时优先resumable upload**：应用层逻辑分片不替代HTTP upload session；实现session URI、offset/range、progress/status probe、retry、expiry与finalize。具体实现遵循`07_listener_api_client.md`和`12_agent_transport_http_api.md`。
- **Agent大分片落盘重组**：每个raw chunk独立Base64，Agent收到后立即decode并按64位偏移写temp file；不得把全部encoded/decoded parts常驻内存。参见`16_chunking_and_reassembly.md`。
- 对于外部服务通道，设计清理和墓碑行为，确保已删除的 agent 不会静默重新注册。
- Connector 初次生成不得保留空 helper、占位 `return TRUE/FALSE` 或只用 `(void)` 消除
  参数的假实现；不适用的私有函数不声明，适用的函数按
  `15_agent_connector_implementation_blueprint.md` 一次写完整。
