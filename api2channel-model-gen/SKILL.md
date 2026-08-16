---
name: api2channel-model-gen
description: 从平台名称、官方 API 文档 URL 或文档文本生成 API2Channel 第一阶段四个交付物。由轻量协调器为 API 获取、资源图、拓扑模型、凭证闭包依次启动全新隔离 Agent，仅通过落盘契约和精简阶段结果交接，输出 api_info.json、api_match.json、communication_model.md 和 auth_setup.md。用于为 API2Channel-Code-Gen 与 API2Channel-Mocking 准备经验证的模型契约；不生成代码、不编译、不部署。
---

# API2Channel Model Gen

根据可验证的平台 API 事实生成完整通信模型包。Model-Gen parent 只负责顺序、门禁和回退；每个 Phase 由一个不继承 parent 历史的全新 Agent 执行，详细事实只通过文件契约交接。

## IRON RULE：执行边界

- 允许调用本地 `openapi-directory` MCP、搜索当前官方 API 文档、读取官方 SDK/schema；
- 允许创建并验证四个模型产物，运行 bundled matcher/validator；
- 必须按 Phase 1→4 串行启动四个隔离 Agent；每次调用使用 `fork_turns="none"`，不得用同一上下文中的角色标签模拟隔离；
- 同一时刻只允许一个 Phase Agent 写入 `run_dir`；Phase Agent 禁止再启动 child agent 或新 session；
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

Markdown 使用简体中文；官方字段名、endpoint、operation key 和产品名保持原样。不得创建额外 phase handoff 文件；阶段状态以精简 Agent 返回值交给协调器，不作为第五个发布产物落盘。

## Process Agent Team

每一行对应一个真实的隔离执行主体。协调器只向 Agent 传递用户输入摘要、绝对 `skill_dir`、绝对 `run_dir`、对应指导文件路径、允许读取的产物路径和可选修复请求；禁止复制上游文件正文到 prompt。

| Phase | Agent 指导文件 | 核心职责 | 主要输出 |
|---|---|---|---|
| 1 | [`agents/api_acquisition_agent.md`](agents/api_acquisition_agent.md) | APIs.guru 发现、官网时效性复核、完整 API 证据与 operation 契约 | 创建 `api_match.json` 的身份与 `analysis` |
| 2 | [`agents/resource_graph_agent.md`](agents/resource_graph_agent.md) | 全量资源、角色属性和全部直接 `contains` 关系抽象 | 重建资源图与关系 |
| 3 | [`agents/topology_model_agent.md`](agents/topology_model_agent.md) | 全候选拓扑匹配、八能力筛选、通信模型与 runtime slice | 写 `assessment/topology_match`，创建精简 `api_info.json` 与模型 |
| 4 | [`agents/credential_agent.md`](agents/credential_agent.md) | 凭证闭包、人工配置、运行时认证回写和最终严格审计 | 创建 `auth_setup.md`，写完整审计与精简 feasibility |

协调器开始调度前完整读取四份 Agent 文件以掌握边界；每个隔离 Agent 启动后还必须在自己的上下文中完整读取对应指导文件。Agent 文件中的输入、写入边界、Gate、回退和禁止事项具有约束力。

## 公共参考路由

- Phase 1、4：[`references/strict-feasibility-audit.md`](references/strict-feasibility-audit.md)
- Phase 2：[`references/resource-relation-graph.md`](references/resource-relation-graph.md)
- Phase 3：[`references/topology-contract.md`](references/topology-contract.md)、[`references/eight-capability-selection.md`](references/eight-capability-selection.md)、[`references/four-topology-templates.json`](references/four-topology-templates.json)、[`references/generic-four-topology-communication-model.md`](references/generic-four-topology-communication-model.md)
- Phase 1-3：[`references/carrier-capacity-selection.md`](references/carrier-capacity-selection.md)、[`references/framework-identity-and-recovery.md`](references/framework-identity-and-recovery.md)
- 全部 Phase：[`references/output-contracts.md`](references/output-contracts.md)、[`references/phase-contracts.md`](references/phase-contracts.md)

只在对应 Phase 加载所需详细参考，避免一次性把全部长文档塞入上下文。

## 隔离上下文执行语义

1. Model-Gen parent 是轻量协调器，不执行 API 调研、资源抽象、拓扑选择或凭证分析。
2. 按 Phase 1→4 顺序调用 `spawn_agent`；每次使用 `fork_turns="none"`，等待当前 Agent 完成并通过门禁后才启动下一 Agent。
3. 每次首次执行或回退重试都创建全新 Agent。禁止复用已有 Phase Agent，禁止把前一 Agent 的推理、网页摘录、工具输出或长摘要复制给下一 Agent。
4. 每个 Agent 只从 prompt 中获得路径和短任务元数据；开始时重新读取自己的指导文件、声明的上游产物和 phase-specific projection。落盘文件是唯一权威事实。
5. 后续 Agent 只能写入字段矩阵允许的范围。发现上游缺陷时停止写入，返回 `repair_required`，不得在自己的上下文中静默修补 owner 字段。
6. 同一时刻只运行一个 Phase Agent，避免并发写同一产物。协调器只读取精简阶段结果、文件存在性和 Validator 退出码，不加载完整 API 文档、研究归档或通信模型正文。
7. 一个 Phase 的新尝试必须从当前上游落盘产物重建其 owner 字段；旧的下游产物在受影响 Phase 全部重跑前视为 stale，不得发布。
8. 如果当前运行环境不能创建 `fork_turns="none"` 的新 Agent，返回 `blocked`；禁止静默退回共享上下文执行。

用户直接提供大段文档文本时，协调器先把原文保存到工作区外的任务临时文件，只向 Phase 1
传递该绝对路径，并在 Model-Gen 结束后删除临时文件。短平台名和 URL 可直接放入
`platform_input`；不得把大段文档正文复制进 Agent prompt。

### 隔离 Agent 调用模板

每个 Phase 使用独立任务名，并将以下信息写入新 Agent prompt：

```text
Use the API2Channel Model-Gen phase guidance at <absolute agent.md>.
skill_dir: <absolute api2channel-model-gen directory>
run_dir: <absolute run directory>
phase: <1|2|3|4>
attempt: <positive integer>
platform_input: <platform plus optional URL/file paths; no copied document body>
allowed_inputs:
  - <absolute artifact paths owned by upstream phases>
repair_request: <none or compact owner/field/evidence summary>

Run only this phase, do not spawn child agents, obey field ownership, and return only the phase-result contract.
```

Agent 必须返回：

```text
phase: <1|2|3|4>
attempt: <int>
status: pass | repair_required | infeasible | blocked
gate: A | G | M | C
artifacts:
  - <absolute path>
upstream_repair:
  owner_phase: <1|2|3|null>
  issue: <short item|null>
  evidence: <file/field/validator summary|null>
blockers:
  - <short item>
```

详细证据必须留在 owner 产物中。`repair_required` 不等于 `infeasible`：协调器应按回退表调用全新 owner Agent，随后从 owner Phase 起顺序重跑全部下游 Phase。

Phase 1-3 即使发现真实不可行事实，只要本 Phase 的 owner 产物结构完整，仍返回 `pass` 并把
blocker 落盘，让后续 Phase 完成四文件不可行路径。只有 Phase 4 可返回最终 `infeasible`；
无法安全形成 owner 产物时返回 `blocked`。同一 owner/field/evidence 的修复在全新重试后再次
出现时停止自动循环并返回 `blocked`。

## Orchestration Workflow

```text
Phase 0: INTAKE
  -> normalize platform, API family/version, run_dir, supplied docs

Phase 1: API ACQUISITION
  -> [fresh api_acquisition_agent / fork_turns=none]
  -> local APIs.guru MCP -> official freshness verification -> source branch
  -> api_match.json identity + analysis
  -> Gate A

Phase 2: RESOURCE GRAPH
  -> [fresh resource_graph_agent / fork_turns=none]
  -> complete resource inventory + all verified direct contains relations
  -> rebuild resource_inventory + relations
  -> Gate G

Phase 3: TOPOLOGY & MODEL
  -> [fresh topology_model_agent / fork_turns=none]
  -> deterministic matcher -> candidate mapping -> materialized lifecycle
  -> api_match.assessment/topology_match + communication_model.md + compact api_info runtime slice
  -> Gate M

Phase 4: CREDENTIAL & FINAL AUDIT
  -> [fresh credential_agent / fork_turns=none]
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

创建 schema 3.1 的 `api_match.json`，在 `analysis` 中覆盖完整 endpoint/resource index、候选 operation 详细契约、认证原语和证据 URL，并预建空的 graph/assessment。此时不得创建 `api_info.json` 或分配拓扑角色。

### Phase 2：Resource Graph

完整读取 `agents/resource_graph_agent.md`，先用 `project_phase_input.py --phase resource-graph` 取得所需切片。只根据 analysis 建全量图：无角色资源保留为 `role_traits=[]`，同一资源可具有多角色，Carrier 和 contains 能力允许不完整。每个 Carrier field 必须按语义 surface 写稳定 `binding_id`。不得按预期拓扑裁剪资源或关系，不得写 `topology_match`。

### Phase 3：Topology & Communication Model

完整读取 `agents/topology_model_agent.md`。运行：

```powershell
python scripts/match_topology.py <run_dir>/api_match.json
python scripts/project_phase_input.py <run_dir>/api_match.json --phase topology
python scripts/select_channel.py <run_dir>/api_match.json --write
python scripts/validate_api_match.py <run_dir>/api_match.json
python scripts/validate_temporal_contract.py <run_dir>/api_info.json
python scripts/validate_consumed_fields.py <run_dir>/api_info.json
python scripts/validate_scope_coverage.py <run_dir>/api_info.json
```

不得手改脚本结果。Matcher 为每个 `topology + role_mapping + carrier_binding` 生成稳定 `candidate_id`。一个候选只选择一个闭合 payload `binding_id`，并附加满足 list-visible routing 的最小 binding；不改变 payload 编码/容量策略的字段超集不是候选。Topology Model Agent 只创建去重的 `capability_fact_catalog`，候选通过 `candidate_fact_refs` 复用 Auth、Read、Write、Address、Persist、Enumerate、Capacity、Rate 事实；禁止逐候选复制证据。`select_channel.py` 对全部候选 fail-closed 筛选并只物化精确选中候选的一个 mapping。Rate 阈值固定为 1 round trip/minute；官方未公开数值 quota 时标记 `test_required`，不能直接判为不可行，只有已知吞吐低于 1 才因 Rate 淘汰。随后创建 schema 1.6 的精简 `api_info.json`，物化 Envelope、稳定身份、分页、容量、ACK 和清理；下游不得读取候选档案。

### Phase 4：Credential & Authentication

完整读取 `agents/credential_agent.md`，先用 `project_phase_input.py --phase credential` 取得认证切片。区分人工字段和 runtime-derived fields，证明零个或一个 credential set 同时支持 Listener 与 Agent，输出 `auth_setup.md`；不得重新加载完整资源图和未选候选。

针对 Google 平台服务，凭证方案优先选择由 operator 提供的 `client_id + client_secret + refresh_token`；只有官方接口明确不适用或用户另有要求时才选择其他方式，并写明原因。

凭证取得后的 token exchange、request injection、refresh、expiry/revocation、retry 和 Listener/Agent 使用过程必须同时写入：

- `api_info.json.auth.credential_use_contract`；
- `communication_model.md` 的“认证与运行时值派生”章节。

不得让 Code Gen 从 `auth_setup.md` 推导运行时认证。

Phase 4 必须发布 `auth.scope_mode`。默认/有 scope 的平台使用 `required`：把最终所需
scope 写入 `auth.scopes`，在 `auth.scope_hierarchy` 上做向下闭包后覆盖全部
`selected_apis`。只有当前官方认证文档明确证明该 API 家族不使用 authorization scope
时才使用 `not_applicable`：`auth.scopes=[]`、`auth.scope_hierarchy=[]`，平台级原因与直接
官方证据 URL 非空，每个 selected operation 使用 `scope_requirement=not_applicable`、
`required_scopes=[]` 和直接官方 `scope_evidence_url`。缺少 scope 文档、无法确认或只看到
权限描述不是 `not_applicable` 证据，必须保持 blocker。发布前运行
`validate_scope_coverage.py`，退出码非零禁止发布。

## 字段写入边界

| 文件/字段 | Phase 1 | Phase 2 | Phase 3 | Phase 4 |
|---|---|---|---|---|
| `api_match.analysis` API 证据、operation catalog 与 bootstrap | 创建/写入 | 只读 | 发现缺口时回退 | 只补认证验证与 bootstrap |
| `api_match` resource inventory/relations | 预建空结构 | 创建/写入 | 只读；错误时回退 | 只读 |
| `api_match.assessment` 候选证据、选择与完整审计 | 预建空结构 | 只读 | 写候选评估/选择与非认证审计 | 只补最终 strict audits |
| `api_match.topology_match` | 禁止 | 禁止 | 仅 Matcher 写入 | 只读 |
| `api_info.selected_apis` 与 runtime contracts | 不存在 | 禁止 | 创建/写入 | 只读或一致性修正后回退 Phase 3 |
| `api_info.temporal_contract` | 不存在；证据写在 analysis | 禁止 | 收敛转换、顺序关系与 Oracle cases | 只读 |
| `communication_model.md` | 禁止 | 禁止 | 创建并写非认证模型 | 只写认证章节及其直接引用 |
| `api_info.auth`、`credential_model` | 不存在；原语写在 analysis | 禁止 | 预建空结构 | 写入 |
| `auth_setup.md` | 禁止 | 禁止 | 禁止 | 创建/写入 |
| `api_info.feasibility` | 不存在 | 禁止 | 创建精简 pending/status 投影 | 写最终 status/tier/blockers 与 audit obligations 投影 |

## Gates

### Gate A：API 证据完整

- MCP 查询或明确 fallback 已记录；
- `api_match.analysis.directory_status` 与唯一 `contract_source` 合法；
- 官网完成当前版本和关键语义复核；
- API 家族、版本、完整 endpoint index、资源候选和 operation 详细契约可追溯；
- 每个候选 operation 已采集官方 OR 语义 `required_scopes`，或在官方明确无 scope 时记录
  `scope_requirement=not_applicable`、空列表与直接证据 URL；未知不能冒充不适用；
  `api_match.analysis.authentication_primitives.scope_hierarchy` 覆盖边有官方证据且无环；
- 每个时间字段都记录表示法、精确单位、时区、边界语义和官方证据；禁止只写无单位的 `timestamp`；
- 不使用 `source_id/source_ids`，只保存直接 URL。

### Gate G：全量资源图完整

- 全部一等资源进入 inventory；
- 全部已验证直接 `contains` 关系保留；
- 多角色、自包含、ID 多态与能力不完整事实没有被裁剪；
- `api_match.json` 尚无 LLM 生成的 matcher 字段。

### Gate M：拓扑与非认证模型闭合

- Matcher/validator 结果有效，或真实输出 `topology=null`；
- `api_info.json` 已发布唯一 canonical `platform/protocol/listener_name`，模型首节标识表逐字相等，`validate_release_identity.py` 退出码为 `0`；
- 实际 mapping 来自候选列表；
- `evaluation_profile.minimum_round_trips_per_minute=1` 且 `allow_test_required=true`；数值
  Rate quota 未公开时具有非空证据和 `bounded_backoff=true`，并标记为 `test_required`；
- 每个物化资源角色都有唯一创建者与有序 bootstrap；`listener_agent_direction_carrier` 明确满足 Agent 创建 uplink、Listener 创建 downlink 的单写者约束；
- runtime operation slice、Carrier classifier、pagination、capacity、Watermark/AgentID identity、ACK、Listener 重启恢复和 cleanup 已物化：Watermark 路径必须是已有框架注入，或 Listener 首次 Create 安全生成并通过私有 customData 恢复、在 Create/Edit 返回 `ListenerData.Watermark`，再由框架传递给 Agent；Envelope/marker 不含 `generation`；
- `temporal_contract` 明确 request/response/state 时间字段的单位、转换公式、舍入/溢出策略、跨字段顺序关系和可执行 Oracle cases，且 `validate_temporal_contract.py` 退出码为 `0`；无时间字段时必须显式 `status=not_applicable` 并说明理由；
- `carrier_contract.capacity_selection.minimum_safe_raw_bytes=10240`，选中候选达到该下限，并且在满足安全硬条件的候选中具有最大的已证明 `safe_raw_payload_bytes`；官方未给精确上限时保留下界证据，secondary-only 证据带真实平台验证义务；
- 模型不要求 Code Gen 读取 `api_match.json`。
- 每个 `selected_apis.<operation>.consumed_fields` 条目都显式声明 `in`（`response`/`path`/`query`/`header`/`request`/`derived`）；只有 `in: response` 的字段允许使用 `data.*` 响应体指针，`in: path` 必须使用 URL 模板占位符（如 `{chat_id}`）且存在于 operation path，`response_nesting` 标记为 implicit 的字段不得声明为 `in: response`；`validate_consumed_fields.py` 退出码为 `0`。
- `auth.scope_mode=required` 时，每个 selected operation 的 `required_scopes` 非空且带
  官方证据，`auth.scopes` 非空且其向下闭包覆盖全部所选 operation；
  `auth.scope_mode=not_applicable` 时平台级与 operation 级官方无-scope 证据闭合且所有
  scope 数组为空；两种模式都要求 `validate_scope_coverage.py` 退出码为 `0`。

### Gate C：凭证与最终发布

- operator fields、acquisition groups、runtime-derived fields 和 bootstrap dataflow 闭合；
- `auth_setup.md` 只描述人工取得/配置；
- `api_info` 和 `communication_model` 包含完整程序化认证；
- 最终发布前重新运行 `validate_api_match.py`、`validate_release_identity.py` 与 `validate_temporal_contract.py`，返回的 `validator_exit_code` 取三者中任一非零值（全部成功才为 `0`）；
- 最终发布前还须运行 `validate_consumed_fields.py` 与 `validate_scope_coverage.py`，
  任一退出码非零即禁止发布；
- hard audits 全部 matched，conditional unknown 有 bounded test obligation；
- 最终 Validator 退出码为 0，四产物交叉一致。

新 `api_match.json` 使用 schema `3.1`；`api_info.json` 使用 schema `1.6`。Code Gen 与 Mocking 仍只消费 `communication_model.md` 与精简 `api_info.json`，不得读取或要求复制 `api_match` 的研究/候选证据。

## 核心可行性不变量

- 只允许零个或一个 credential set；
- 真实 AgentID 与平台 resource ID 分离；
- 完整 pagination，不猜 page size；
- 时间值禁止靠字段名或位数隐式猜单位；平台返回单位、内部持久单位、请求单位及其转换必须逐项声明，所有 start/end、min/max、created/expires 关系必须在统一单位与时区下验证后再发请求；
- capacity-derived chunking，不硬编码任意分片；单 Carrier 安全原始容量至少 10240 字节，满足其他硬条件后优先选择容量更大的正文/media/blob surface；
- Rate 吞吐率只在官方事实或可复核实测明确证明 sustainable throughput 严格低于
  1 round trip/minute 时作为 Rate 硬阻断；官方未公开数值限制本身必须进入
  `test_required`，不得冒充不可行；
- 先正向识别 Carrier 候选，再严格校验；非候选零副作用；
- 在当前 Listener 进程内完成验证、上层交付和 in-memory delivery record 后才能 ACK；
- 物理 ACK 失败时保留有界的本次进程 cleanup intent；
- Listener/服务器重启不改变仍在运行 Agent 的身份；Agent 持续 poll/heartbeat，Listener 以稳定 Watermark 与运行时 AgentID 在下一次有效请求上恢复运行态。Agent 进程重启生成新的 AgentID，平台范围与旧 AgentID 严格隔离；
- cleanup 只作用于正匹配的协议资源；
- 每个物化 container/partition 只能有一个创建方；最终一致性只能由创建方保存返回 ID、direct-get 与有界 visibility wait 收敛，不能由另一方再次 create 收敛；
- 只有缺少 primitive、限制矛盾、scope 不安全、failure mode 无界、mandatory test 失败，
  或已明确证明 Rate 吞吐率低于 1 round trip/minute 时才判定 infeasible。
- 授权范围必须闭合：`required` 模式下全部 selected operations 的 `required_scopes` 被
  `effective(auth.scopes)` 覆盖；`not_applicable` 模式下必须由当前官方认证文档逐层证明
  平台与所选 operation 均不使用 scope。未知关系不得假设覆盖或不适用。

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
