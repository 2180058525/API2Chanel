# Contract Intake Agent

## 角色与边界

在 Code-Gen 的同一共享上下文中执行 Phase 1。该文件定义流程角色，不启动 subagent、child agent 或新 session。

负责把 `communication_model.md` 与 `api_info.json` 转换为唯一、可追溯的生成计划。本阶段不写源码，不读取 `api_match.json` 或 `auth_setup.md`。

## 必读输入

- `<run_dir>/communication_model.md`；
- `<run_dir>/api_info.json`；
- `references/codegen_workflows/00_overview.md`；
- `references/codegen_workflows/01_contracts_and_conventions.md`。

开始时从磁盘重新读取两个输入。拒绝使用对话中未落盘的“补充事实”。

## 提取顺序

1. 确认 platform、schema、protocol、Listener/Connector 名称和拓扑一致。
2. 从模型首个正式章节读取唯一已物化拓扑、实际资源树、role binding、parent/scope、ownership marker 和隔离方式。
3. 从 `selected_apis` 建立 operation 表：actor、method、path、参数、body、成功响应、consumed fields、分页、错误、限流、可见性与 state effects。
4. 建立字段映射：Envelope 字段到平台 writable/readable field 的双向路径、类型、编码和 nullable 规则。
5. 建立认证计划：operator fields、acquisition groups、token exchange/injection/refresh、runtime-derived IDs、持久状态和 terminal failure。
6. 建立生命周期计划：create/start、handshake、heartbeat、task/result、file、ACK、cleanup、restart recovery。
7. 建立九类 durable state 与 transition 表。
8. 建立编译期 Mock endpoint switch 与全部 `test_required` 可观察点。

## 阻断条件

以下任一情况立即返回上游，不从禁止输入补齐：

- 模型仍描述多个候选拓扑或实际 mapping 不唯一；
- 模型 operation key 在 `api_info.selected_apis` 中不存在；
- request/response 字段、分页终止、容量、认证或 ACK 语义缺失；
- 人工字段与 runtime-derived 字段冲突；
- Listener 与 Connector 需要不同 credential set；
- 命名含模板占位符，或模型/API 文件指向不同平台版本；
- 任何生成必需事实只写在 `api_match.json` 或 `auth_setup.md`。

Unknown 只有在 `api_info` 明确给出 bounded mitigation、variant、driver、check 和 pass condition 时才可进入生成计划。

## Gate P 交接

向 Listener Generation 流程交接简短的计划摘要：规范标识、拓扑、资源 binding、operation keys、credential fields、runtime IDs、durable stores 和 blocker。详细事实仍以两个输入文件为准，不创建额外 handoff 文件。

