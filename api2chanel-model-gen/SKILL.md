---
name: api2chanel-model-gen
description: 从平台名称、官方 API 文档 URL 或文档文本生成 API2Chanel 第一阶段四个交付物。使用同一共享上下文中的四个流程 Agent 指导，依次执行 APIs.guru 优先且官网复核的 API 获取、全量资源与 contains 关系抽象、确定性拓扑匹配与通信模型物化、凭证/人工配置与运行时认证闭包，输出 api_info.json、api_match.json、communication_model.md 和 auth_setup.md。用于为 API2Chanel-Code-Gen 与 API2Chanel-Mocking 准备经验证的模型契约；不生成代码、不编译、不部署，也不启动内部子 agent。
---

# API2Chanel Model Gen

根据可验证的平台 API 事实生成完整通信模型包。借鉴多 Agent 流水线的职责拆分方式，为每个流程提供独立指导文件；所有流程仍由同一个 Model-Gen 执行主体在一个连续上下文中串行完成。

## IRON RULE：执行边界

- 允许调用本地 `openapi-directory` MCP、搜索当前官方 API 文档、读取官方 SDK/schema；
- 允许创建并验证四个模型产物，运行 bundled matcher/validator；
- 禁止启动 subagent、child agent、新 session 或用隔离上下文执行内部流程；
- 禁止生成 Listener/Connector 源码；
- 禁止运行 Go/C++ 编译、mock e2e、部署或写入 AdaptixC2 源码树；
- 即使不可行也必须生成四个文件，并保留真实 blockers。

## 输入与输出

输入：平台名称、可选 API 家族/版本、可选官方 API URL/text/file、绝对 `run_dir`。

只发布：

```text
<run_dir>/api_info.json
<run_dir>/api_match.json
<run_dir>/communication_model.md
<run_dir>/auth_setup.md
```

Markdown 使用简体中文；官方字段名、endpoint、operation key 和产品名保持原样。不得创建额外 phase handoff 文件。

## Process Agent Team

这里的 Agent 是共享上下文中的流程说明，不是新的执行主体。

| Phase | Agent 指导文件 | 核心职责 | 主要输出 |
|---|---|---|---|
| 1 | [`agents/api_acquisition_agent.md`](agents/api_acquisition_agent.md) | APIs.guru 发现、官网时效性复核、完整 API 证据与 operation 契约 | 创建 `api_info.json` |
| 2 | [`agents/resource_graph_agent.md`](agents/resource_graph_agent.md) | 全量资源、角色属性和全部直接 `contains` 关系抽象 | 创建 `api_match.json` 基础图 |
| 3 | [`agents/topology_model_agent.md`](agents/topology_model_agent.md) | 确定性拓扑匹配、实际 mapping 选择、通信模型与 runtime slice | 写 matcher 结果，创建 `communication_model.md`，更新 `api_info` runtime |
| 4 | [`agents/credential_agent.md`](agents/credential_agent.md) | 凭证闭包、人工配置、运行时认证回写和最终严格审计 | 创建 `auth_setup.md`，更新模型认证章节与 `api_info` auth/feasibility |

进入每个 Phase 前完整读取对应 Agent 文件。Agent 文件中的输入、写入边界、Gate、回退和禁止事项具有约束力。

## 公共参考路由

- Phase 1、4：[`references/strict-feasibility-audit.md`](references/strict-feasibility-audit.md)
- Phase 2：[`references/resource-relation-graph.md`](references/resource-relation-graph.md)
- Phase 3：[`references/topology-contract.md`](references/topology-contract.md)、[`references/four-topology-templates.json`](references/four-topology-templates.json)、[`references/generic-four-topology-communication-model.md`](references/generic-four-topology-communication-model.md)
- 全部 Phase：[`references/output-contracts.md`](references/output-contracts.md)、[`references/phase-contracts.md`](references/phase-contracts.md)

只在对应 Phase 加载所需详细参考，避免一次性把全部长文档塞入上下文。

## 共享上下文执行语义

1. 只使用一个 Model-Gen context，按 Phase 1→4 顺序加载四份 Agent 指导。
2. 每个 Agent 开始时重新读取声明的上游文件；落盘文件是交接事实的权威来源。
3. “相对独立”表示流程不依赖未落盘的隐含结论，不表示上下文隔离。
4. 后续 Agent 只能写入字段矩阵允许的范围；需要修正上游事实时显式回退并重跑受影响 Phase。
5. 不使用角色扮演绕开边界，不声称已派生或调用独立 Agent。

## Orchestration Workflow

```text
Phase 0: INTAKE
  -> normalize platform, API family/version, run_dir, supplied docs

Phase 1: API ACQUISITION
  -> [api_acquisition_agent]
  -> local APIs.guru MCP -> official freshness verification -> source branch
  -> api_info.json
  -> Gate A

Phase 2: RESOURCE GRAPH
  -> [resource_graph_agent]
  -> complete resource inventory + all verified direct contains relations
  -> api_match.json without topology_match
  -> Gate G

Phase 3: TOPOLOGY & MODEL
  -> [topology_model_agent]
  -> deterministic matcher -> candidate mapping -> materialized lifecycle
  -> api_match.topology_match + communication_model.md + api_info runtime slice
  -> Gate M

Phase 4: CREDENTIAL & FINAL AUDIT
  -> [credential_agent]
  -> credential acquisition/configuration + runtime authentication lifecycle
  -> auth_setup.md + api_info auth/feasibility + communication_model auth section
  -> Gate C

PUBLISHED or INFEASIBLE
```

## Phase-by-phase Invocation Contract

### Phase 1：API Acquisition

完整读取 `agents/api_acquisition_agent.md`。必须先尝试本地 `openapi-directory` MCP，再用当前官网判断 Guru spec 是否过时：

- Guru 命中且当前：用 Guru 的结构化契约；
- Guru 命中但过时：使用官网契约并记录差异；
- Guru 未命中或 MCP 不可用：直接使用官网契约并记录 fallback。

输出 `api_info.json`，覆盖完整 endpoint/resource index、候选 operation 详细契约、认证原语和证据 URL。此时不得分配拓扑角色。

### Phase 2：Resource Graph

完整读取 `agents/resource_graph_agent.md`。只根据 `api_info.json` 建全量图：无角色资源保留为 `role_traits=[]`，同一资源可具有多角色，Carrier 和 contains 能力允许不完整。不得按预期拓扑裁剪资源或关系，不得写 `topology_match`。

### Phase 3：Topology & Communication Model

完整读取 `agents/topology_model_agent.md`。运行：

```powershell
python scripts/match_topology.py <run_dir>/api_match.json --write
python scripts/validate_api_match.py <run_dir>/api_match.json
```

不得手改脚本结果。只能从 `candidate_mappings` 选择实际 mapping，物化通用 Envelope、九类 durable state、完整生命周期、分页、容量、ACK、恢复和清理，并把使用的 API 收敛到 `api_info.json.selected_apis`。

### Phase 4：Credential & Authentication

完整读取 `agents/credential_agent.md`。区分人工字段和 runtime-derived fields，证明零个或一个 credential set 同时支持 Listener 与 Agent，输出 `auth_setup.md`。

凭证取得后的 token exchange、request injection、refresh、expiry/revocation、retry 和 Listener/Agent 使用过程必须同时写入：

- `api_info.json.auth.credential_use_contract`；
- `communication_model.md` 的“认证与运行时值派生”章节。

不得让 Code Gen 从 `auth_setup.md` 推导运行时认证。

## 字段写入边界

| 文件/字段 | Phase 1 | Phase 2 | Phase 3 | Phase 4 |
|---|---|---|---|---|
| `api_info.analysis` API 证据与 operation catalog | 创建/写入 | 只读 | 发现缺口时回退 | 仅补认证验证与 bootstrap |
| `api_match` resource inventory/relations | 禁止 | 创建/写入 | 只读；错误时回退 | 只读 |
| `api_match.topology_match` | 禁止 | 禁止 | 仅 Matcher 写入 | 只读 |
| `api_info.selected_apis` 与 runtime contracts | 预建空结构 | 只读 | 写入 | 只读或一致性修正后回退 Phase 3 |
| `communication_model.md` | 禁止 | 禁止 | 创建并写非认证模型 | 只写认证章节及其直接引用 |
| `api_info.auth`、`credential_model` | 只记录原语，不做方案 | 禁止 | 禁止 | 写入 |
| `auth_setup.md` | 禁止 | 禁止 | 禁止 | 创建/写入 |
| `api_info.feasibility` | 初始化 pending | 禁止 | 可写非认证 audit 草稿 | 最终写入 |

## Gates

### Gate A：API 证据完整

- MCP 查询或明确 fallback 已记录；
- `directory_status` 与唯一 `contract_source` 合法；
- 官网完成当前版本和关键语义复核；
- API 家族、版本、完整 endpoint index、资源候选和 operation 详细契约可追溯；
- 不使用 `source_id/source_ids`，只保存直接 URL。

### Gate G：全量资源图完整

- 全部一等资源进入 inventory；
- 全部已验证直接 `contains` 关系保留；
- 多角色、自包含、ID 多态与能力不完整事实没有被裁剪；
- `api_match.json` 尚无 LLM 生成的 matcher 字段。

### Gate M：拓扑与非认证模型闭合

- Matcher/validator 结果有效，或真实输出 `topology=null`；
- 实际 mapping 来自候选列表；
- runtime operation slice、Carrier classifier、pagination、capacity、durable state、ACK、recovery 和 cleanup 已物化；
- 模型不要求 Code Gen 读取 `api_match.json`。

### Gate C：凭证与最终发布

- operator fields、acquisition groups、runtime-derived fields 和 bootstrap dataflow 闭合；
- `auth_setup.md` 只描述人工取得/配置；
- `api_info` 和 `communication_model` 包含完整程序化认证；
- hard audits 全部 matched，conditional unknown 有 bounded test obligation；
- 最终 Validator 退出码为 0，四产物交叉一致。

新 `api_match.json` 使用 schema `2.1`；`api_info.json` 使用 schema `1.4`。

## 核心可行性不变量

- 只允许零个或一个 credential set；
- 真实 AgentID 与平台 resource ID 分离；
- 完整 pagination，不猜 page size；
- capacity-derived chunking，不硬编码任意分片；
- 先正向识别 Carrier 候选，再严格校验；非候选零副作用；
- durable delivery commit 后才能 ACK；
- 物理 ACK 失败时持久化逻辑 ACK，并证明残留与扫描有界；
- 重启后从九类 durable state 恢复；
- cleanup 只作用于正匹配的协议资源；
- 只有缺少 primitive、限制矛盾、scope 不安全、failure mode 无界或 mandatory test 失败时才判定 infeasible。

## 回退规则

| 问题 | 回退到 | 必须重跑 |
|---|---|---|
| API 来源、版本、字段、schema 或认证 primitive 错误 | API Acquisition | Phase 1-4 |
| 资源遗漏、trait、Carrier 字段或 contains 关系错误 | Resource Graph | Phase 2-4 |
| Mapping、runtime slice、Envelope 或状态机错误 | Topology Model | Phase 3-4 |
| 人工字段、token 使用、bootstrap 或 auth 文档错误 | Credential | Phase 4 |

禁止在后续 Phase 静默修补上游 owner 的字段。Matcher 结果变化时必须修复资源图后重新运行脚本。

## 发布返回

只返回：

```text
status: pass | infeasible | blocked
feasibility_tier: proven_feasible | test_required_feasible | null
selected_topology: <name|null>
validator_exit_code: <int>
artifacts:
  - <run_dir>/api_info.json
  - <run_dir>/api_match.json
  - <run_dir>/communication_model.md
  - <run_dir>/auth_setup.md
blockers:
  - <short item>
```
