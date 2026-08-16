# Connector Generation Agent

## 角色与边界

在同一个 Code-Gen 共享上下文中执行 Phase 3。负责生成 `<run_dir>/generated/agent/ConnectorXxx.h` 与 `.cpp`，不修改 Listener，不运行检查、编译、Mock 或失败驱动修复。

## 必读输入与参考

- 重新读取 `communication_model.md` 与 `api_info.json`；
- 读取已生成 Listener 中共享协议常量、Envelope、字段映射和测试 endpoint 定义；
- `references/agent-common-interfaces.md`；
- `references/codegen_workflows/10_agent_connector_header.md` 至 `18_test_endpoint_switch.md`；
- `references/reference-implementation.md` 和必要参考实现。

## 生成顺序

1. 生成 header：public default constructor、框架接口、状态、transport helper 和 factory 声明。
2. 生成 `ProfileGeneric` 解析：canonical keys、允许的 aliases、类型/范围校验和零/一 credential set。
3. 生成认证、bootstrap、runtime-derived ID 和平台 HTTP API 层；严格使用 selected payload binding，raw/media 正文采用有界二进制流并与 metadata JSON 分流。
4. 按 `temporal_contract` 生成平台时间解析、原生单位 checkpoint、请求边界转换及成对字段顺序验证；不得用十位/十三位启发式猜单位。
5. 生成 exchange loop：发送 Agent protocol frame、分页发现、两阶段分类、重组、接收与 ACK。
6. 生成统一 chunking/reassembly、容量序列化校验、文件流和恢复状态。
7. 生成资源 cleanup、退出、Watermark/AgentID 精确绑定、cursor/token 的同进程处理、持续 poll/heartbeat、Listener 重启后的自动恢复，以及动态 Mock endpoint switch；禁止 generation fencing 与重新握手循环。

## 框架与协议约束

- 公共构造/factory 签名匹配当前 Adaptix 接口；
- 不复制框架已有 JSON helper，不创建冲突符号；
- `Sleep` 参数按框架秒语义；logger 遵循格式串和变参签名；
- AgentID、Beat 和 session crypto 的所有权按模型与框架边界，不在 HTTP 层重新解释；
- 不把 heartbeat 解析为平台业务任务；
- 不把 alias 持久化为 canonical key；
- Listener 与 Connector 的 Envelope version、字段路径、direction、chunk ID、hash、ACK 和 endpoint switch 完全一致；
- 所有 secret 只来自 Profile/运行时 token state，不写入默认值或日志。
- 毫秒、秒、RFC3339 和 date 值不得隐式互换；每个转换必须逐字实现契约 formula/rounding/overflow，并在 HTTP 前拒绝反向或非法时间范围。
- `listener_agent_direction_carrier` 中 Connector 只创建/复用 agent container 与 uplink；持续 poll 后只发现、验证和轮询 Listener 创建的 downlink。Connector 源码中不得存在 downlink create call site。
- `CHUNK_RAW_SIZE >= 10240` 且与 Listener、`selected_safe_raw_payload_bytes` 和选中 binding 一致；禁止为省实现而使用候选列表中的小 metadata field。

### AgentID 不可变生成模板

- `SetProfile` 前框架已经执行 `SetAgent(g_Agent)`。Connector 必须先检查 `this->agent` 与 `this->agent->info`，再从 `this->agent->info->agent_id` 取得唯一真实 AgentID，并格式化为 8 位小写十六进制。
- 对新协议，服务端将 `TransportProfile.Watermark` 作为公共打包序列中的 listener type；`AgentConfig` 解包后保存为 `this->agent->config->listener_type`，而 `void* profile` 仍仅是 `ProfileGeneric{size,data}`。`SetProfile` 必须检查 `this->agent->config`，将 `listener_type` 格式化为 8 位小写十六进制并保存为 `listener_id`。不得从 JSON、operator 配置或 encrypted beat 读取该值。
- `beat` 是已加密的框架身份数据。只允许按 `beatSize` 原样复制到 connector 自有内存并发送；禁止固定下标读取 `beat[4]` 至 `beat[7]`、`beat_data[4]` 至 `beat_data[7]`、`beat + 4`、强制类型转换或其他从密文字节派生 AgentID 的写法。
- 平台对象名/metadata/Envelope、heartbeat、result、task poll 和 checkpoint key 必须全部使用同一个 framework AgentID；平台 resource ID 必须保存在不同变量中。
- 生成结束时执行一次文本级自审：必须找到 framework AgentID 表达式，且上述密文偏移模式一个也找不到。失败就留在本 Phase 修正，不能交给 Handoff。

## Gate A

确认 `.h`、`.cpp` 同时存在，类名、protocol、Listener metadata 和 factory 一致，模型中的 Connector 生命周期均能定位到源码。确认 `SetProfile` 从 `this->agent->config->listener_type` 物化 `listener_id`，而不是将 Watermark 误当作 ProfileGeneric JSON 字段。对四层拓扑额外确认 downlink 只有 discover/list/get 路径、没有 create 路径。这里只做源级核对，不编译。

向 Handoff 流程交接两个绝对路径及仍需 Mocking 通过执行确认的义务。
