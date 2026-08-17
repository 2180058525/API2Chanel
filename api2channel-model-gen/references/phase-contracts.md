# 一阶段流程交接契约

## 核心原则

四个逻辑流程由两个全新隔离 Agent 串行执行：Discovery Agent 在同一上下文中执行 Phase 1→2，Model Agent 在另一个上下文中执行 Phase 3→4。两个 Agent 都由协调器用 `fork_turns="none"` 创建，不复用旧 Agent，也不把网页摘录、推理或工具输出复制到另一 Agent。`api_match.json` 是研究、全候选与评估归档；`api_info.json` 是选中信道的运行时和测试契约。

协调器只传递绝对路径、短输入元数据和可选 repair request；Agent 读取自己的入口指导、两个子阶段指导和声明的输入产物。同一时刻只允许一个 Agent 写 `run_dir`。Agent 返回只包含 agent、attempt、status、completed phases、四个 gate 状态、artifact paths、upstream repair 和 blockers，不创建第五个发布产物。

协调器必须直接调用协作层的 spawn/wait 工具，不得把它们嵌套在 `functions.exec` 中。每个 attempt 只 spawn 一次；随后使用 `wait_agent(timeout_ms=600000)` 或运行时允许的最长安全 timeout 等待终态，禁止30秒固定轮询。timeout 或中间进度不触发文件扫描、计划更新、总结或重启；只有终态结果才允许推进 Gate 或执行回退。

## Phase 1：API Acquisition

创建 schema 3.1 的 `api_match.json`：

- 写 identity、API version/base URLs；
- 在 `analysis` 写 discovery、sources、resource/operation catalog、认证和时间字段原语；
- 预建空的 `resource_inventory`、`relations`、`assessment`；
- 不创建 `api_info.json`，不分配拓扑角色。

## Phase 2：Resource Graph

读取 `api_match.analysis`，只追加全量 `resource_inventory` 与所有已证实的直接 `contains`
关系。不得裁剪无角色资源，不得写候选选择或 `topology_match`。

## Phase 3：Topology Model

从同一文件运行两个确定性算法：Algorithm 1 枚举全部结构候选，Algorithm 2 对每个候选
检查 Auth、Read、Write、Address、Persist、Enumerate、Capacity、Rate。脚本写入：

- `api_match.assessment.evaluation_profile`；
- 去重的 `capability_fact_catalog`、`candidate_fact_refs` 与 `candidate_selection`；
- `selected_candidate_id/selected_topology`；
- `api_match.topology_match`。

然后创建 schema 1.6 的精简 `api_info.json` 和 `communication_model.md`。`api_info` 只包含
选中信道的 identity、selected APIs、运行时状态机、载荷/时间/ACK/清理/身份恢复契约、
Mock contract 和 pending feasibility；不得复制 analysis 或候选评估。

## Phase 4：Credential

写 `auth_setup.md`、`api_info.auth/credential_model` 和模型认证章节；把 bootstrap reachability
写入 `api_match.analysis`，把完整 strict audits 写入 `api_match.assessment.strict_audits`。
`api_info.feasibility` 只投影最终 status、feasible、tier、blockers，以及每项 audit 的
`status/test_obligations`。

## 字段所有权

| 字段 | Owner | 后续写入规则 |
|---|---|---|
| `api_match.analysis` | Phase 1 | Phase 4 只补 bootstrap/auth 验证 |
| `resource_inventory/relations` | Phase 2 | 发现错误必须回退 Phase 2 |
| `assessment` 与 `topology_match` | Phase 3 scripts | Phase 4 只补 strict audits |
| `api_info` runtime/test contracts | Phase 3 | Phase 4 只补 auth 与最终 feasibility |
| `communication_model.md` | Phase 3 | Phase 4 只补认证相关内容 |
| `auth_setup.md` | Phase 4 | Phase 4 |

任一上游字段变化后，必须重跑其后全部受影响流程与 Validator。四个最终产物必须同时存在，
但 Code Gen 与 Mocking 只消费 `communication_model.md` 和 `api_info.json`。

Model Agent 发现 Discovery owner 字段缺陷时返回 `repair_required`，指出 owner Phase、具体文件/字段和最小证据；不得修改 owner 字段。协调器启动全新 Discovery Agent 重跑 Phase 1→2，再启动全新 Model Agent 重跑 Phase 3→4。同一 Agent 内的后一子阶段发现前一子阶段缺陷时，在当前 Agent 内回退 owner 子阶段并顺序重跑后续子阶段。受影响的旧下游产物在完整重跑前一律视为 stale。同一 owner/field/evidence 修复一次后仍重复出现时停止自动回退并返回 blocked，避免无界重试。

Phase 1-3 的不可行事实写入 owner 产物和 blockers，但只要阶段结构门禁通过就继续，由 Phase 4 形成最终 infeasible 结论和完整四文件。无法安全形成 owner 产物才返回 blocked。
