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

1. 以 `api_info.platform/protocol/listener_name` 建立规范标识账本，并逐字核对模型首节三行标识表。禁止 `feishu_group_chat → feishugroupchat`、`google-drive → gdrive` 之类下游重命名；若发布值本身不合法，回退 Model-Gen，不能在 Code-Gen 修正。
2. 从模型首个正式章节读取唯一已物化拓扑、实际资源树、role binding、parent/scope、ownership marker 和隔离方式。同时建立逐角色 creation-owner 表和 bootstrap 有向顺序；同一角色出现两个创建方、缺少创建方，或只有模糊的“双边 find-or-create”时立即回退 Model-Gen。
3. 从 `selected_apis` 建立 operation 表：actor、method、path、参数、body、成功响应、consumed fields、分页、错误、限流、可见性与 state effects。对每个 consumed field 同时建立来源表：`in: response` 从响应体解析，`in: path` 从 URL 路径模板占位符取值（响应体不得回显），`in: query/request/header` 从对应请求/响应位置取得，`in: derived` 由本地派生；`data.*` 指针只允许 `in: response`，`{placeholder}` 只允许 `in: path`。
4. 从 `temporal_contract` 建立时间字段表：平台原生表示/单位、持久单位、请求单位、确定性转换、舍入/溢出、默认边界和统一单位/时区后的关系；将每个 Oracle case 绑定到 variant/check。
5. 建立字段映射：Envelope 字段到平台 writable/readable field 或 raw/media body 的双向路径、类型、编码和 nullable 规则；逐字提取 `capacity_selection.selected_payload_binding`，不得从候选中另选更易实现的小字段。
6. 建立认证计划：operator fields、acquisition groups、token exchange/injection/refresh、runtime-derived IDs、持久状态和 terminal failure。
7. 建立生命周期计划：create/start、`framework_identity_contract` Watermark 路径、Agent 运行时身份、poll/heartbeat、task/result、file、ACK、cleanup、Listener 重启后的自动恢复。确认 Watermark 为已有框架注入，或 Listener Create-owned 的安全生成→私有 customData 保存/恢复→Create/Edit `ListenerData.Watermark` 返回；Agent 只从 `listener_type` 消费。Listener 重启不改变运行中 Agent 身份，Agent 进程重启产生新的 AgentID。
8. 建立当前 Listener 生命周期内的状态与 transition 表；不得把 Listener 重启恢复列为生成前提。
9. 建立编译期 Mock endpoint switch 与全部 `test_required` 可观察点。

## 阻断条件

以下任一情况立即返回上游，不从禁止输入补齐：

- 模型仍描述多个候选拓扑或实际 mapping 不唯一；
- 物化资源缺少唯一创建方，或 `listener_agent_direction_carrier` 没有明确规定 Agent 创建 agent/uplink、Listener 创建 downlink；
- 模型 operation key 在 `api_info.selected_apis` 中不存在；
- request/response 字段、分页终止、容量、认证或 ACK 语义缺失；
- 任何 consumed field 缺少合法 `in` 来源，或 `data.*` 指针与 `in: path/query/header/request/derived` 矛盾，或 `in: path` 的占位符不在 operation path 中；
- `temporal_contract` 缺失、时间字段只写 `timestamp` 而没有精确单位、跨单位数据流没有转换，或成对时间字段没有顺序关系与反向区间 Oracle case；
- `capacity_selection.minimum_safe_raw_bytes != 10240`、`selected_safe_raw_payload_bytes < 10240`、没有比较全部候选，或 selected binding 与模型字段/API operation 不一致；
- 人工字段与 runtime-derived 字段冲突；
- Listener 与 Connector 需要不同 credential set；
- `framework_identity_contract` 缺失、Watermark format/路径不闭合，或 Create-owned 路径没有 customData 恢复及 Create/Edit 返回事实；
- 命名含模板占位符，或模型/API 文件指向不同平台版本；
- 任何生成必需事实只写在 `api_match.json` 或 `auth_setup.md`。

Unknown 只有在 `api_info` 明确给出 bounded mitigation、variant、driver、check 和 pass condition 时才可进入生成计划。

## Gate P 交接

向 Listener Generation 流程交接简短的计划摘要：逐字引用的规范 `platform/protocol/listener_name`、由 `listener_name` 唯一派生的 Connector 类/文件名、拓扑、资源 binding、operation keys、credential fields、Watermark/AgentID provenance、当前 Listener 生命周期状态与重启恢复规则和 blocker。详细事实仍以两个输入文件为准，不创建额外 handoff 文件。
