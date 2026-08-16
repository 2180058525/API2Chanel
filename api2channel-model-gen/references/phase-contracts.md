# 一阶段流程交接契约

## 核心原则

四个流程在同一上下文中串行执行，但只通过落盘产物交接。`api_match.json` 是研究、全候选
与评估归档；`api_info.json` 是选中信道的运行时和测试契约。后续流程不得把上游缺口静默
补成事实。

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
