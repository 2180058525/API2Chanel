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
3. 生成认证、bootstrap、runtime-derived ID 和平台 HTTP API 层。
4. 生成 exchange loop：发送 Agent protocol frame、分页发现、两阶段分类、重组、接收与 ACK。
5. 生成统一 chunking/reassembly、容量序列化校验、文件流和恢复状态。
6. 生成资源 cleanup、退出、generation fencing、cursor/token 恢复和动态 Mock endpoint switch。

## 框架与协议约束

- 公共构造/factory 签名匹配当前 Adaptix 接口；
- 不复制框架已有 JSON helper，不创建冲突符号；
- `Sleep` 参数按框架秒语义；logger 遵循格式串和变参签名；
- AgentID、Beat 和 session crypto 的所有权按模型与框架边界，不在 HTTP 层重新解释；
- 不把 heartbeat 解析为平台业务任务；
- 不把 alias 持久化为 canonical key；
- Listener 与 Connector 的 Envelope version、字段路径、direction、chunk ID、hash、ACK 和 endpoint switch 完全一致；
- 所有 secret 只来自 Profile/运行时 token state，不写入默认值或日志。

## Gate A

确认 `.h`、`.cpp` 同时存在，类名、protocol、Listener metadata 和 factory 一致，模型中的 Connector 生命周期均能定位到源码。这里只做源级核对，不编译。

向 Handoff 流程交接两个绝对路径及仍需 Mocking 通过执行确认的义务。

