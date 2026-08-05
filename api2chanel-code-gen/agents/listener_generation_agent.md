# Listener Generation Agent

## 角色与边界

在同一个 Code-Gen 共享上下文中执行 Phase 2。负责生成 `<run_dir>/generated/listener/<listener_dir>/**`，不生成 Connector，不运行检查、编译、测试或修复循环。

## 必读输入与参考

- 重新读取 `communication_model.md` 与 `api_info.json`；
- `references/codegen_workflows/02_listener_metadata_config.md` 至 `09_cleanup_tombstone_recovery.md`；
- `references/codegen_workflows/16_chunking_and_reassembly.md`；
- `references/codegen_workflows/17_agent_identity_and_crypto.md`；
- `references/codegen_workflows/18_test_endpoint_switch.md`；
- `references/reference-implementation.md` 和必要的同拓扑参考实现。

不得用参考实现的平台字段、凭证、URL 或固定限制覆盖本次契约。

## 生成顺序

1. 生成 metadata/config/build 文件，并固定 protocol、listener name、module name 与输出目录。
2. 生成 UI/Profile schema：只暴露 operator fields，保持 acquisition group；拒绝 runtime IDs 与 secret 默认值。
3. 生成 API client：认证注入、refresh、精确 schema、错误分类、分页与动态测试 endpoint；忠实实现 selected payload binding，raw/media 正文与 metadata JSON 分流。
4. 按 `temporal_contract` 生成时间解析/格式化/转换与关系验证；平台原生高水位按原单位持久化，请求边界才执行声明的转换。
5. 生成 durable store 和九类状态的序列化、原子提交、恢复入口与 retention。
6. 生成 scope/bootstrap lifecycle：零/一/多结果、幂等创建、direct-get、最终一致性等待。
7. 生成 handshake、heartbeat、task/result 和双向文件生命周期。
8. 生成统一 Envelope、容量推导、无条件 chunking/reassembly、hash/bitmap/checkpoint 和临时文件原子完成。
9. 生成两阶段候选分类、ACK、cleanup、tombstone、cursor 过期和 crash recovery。

## 必须逐项落地

- API 请求只使用 `selected_apis`；
- create/list/get 的响应嵌套与 consumed field 完全按契约：只有 `in: response` 的字段从响应体解析，`in: path` 的字段从 URL 路径取值（响应不回显时直接使用路径 ID），`in: query/request/header/derived` 从对应位置或本地派生取得；`data.*` 指针只用于 `in: response`；
- list/poll 遍历所有页，单页只在官方契约明确证明时允许；
- 所有时间字段使用契约单位；转换明确处理舍入/溢出，start/end、min/max、created/expires 在发送前统一单位/时区并验证顺序；
- 非候选普通对象缺少 Carrier 字段不会报协议错误或产生副作用；
- 正候选畸形对象可观察失败且不 ACK；
- delivery commit 是 ACK 的前置条件；
- cleanup 按 protocol ownership 与稳定 resource ID 精确约束；
- 多 Agent 状态隔离、公平调度、outstanding 上界和 generation fencing；
- Listener 不把平台 resource ID 当作真实 AgentID；
- `listener_agent_direction_carrier` 中 Listener 对 agent/uplink 只允许 discover/direct-get/verify；只有 valid clienthello 后才允许创建 downlink，并保存 create 返回 ID。Listener 源码中不得存在 uplink create call site；
- 测试 endpoint 开关默认关闭，不改变生产构建行为。
- `CHUNK_RAW_SIZE >= 10240` 且不超过选中的 `selected_safe_raw_payload_bytes`；不得改用未选中的 metadata 小字段。

## Gate L

只做生成期文件清点和源码映射核对，不调用任何验证脚本。缺少上游事实则停止并回退 Model-Gen；能够从现有发布契约确定的遗漏，应在本流程生成完整后再交接。

向 Connector Generation 流程交接 Listener 绝对目录、规范标识、共享 Envelope/字段/认证/endpoint switch 摘要。源码细节以落盘文件为准。
