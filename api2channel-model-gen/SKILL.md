---
name: api2channel-model-gen
description: 从平台名称、官方 API 文档 URL 或文档文本生成 API2Channel 第一阶段四个交付物。由轻量协调器串行启动 Discovery 与 Model 两个全新隔离 Agent：前者连续完成 API 获取和资源图，后者连续完成拓扑匹配、八能力筛选、通信建模、凭证闭包与最终审计。输出 api_info.json、api_match.json、communication_model.md 和 auth_setup.md，用于为 API2Channel-Code-Gen 与 API2Channel-Mocking 准备经验证的模型契约；不生成代码、不编译、不部署。
---

# API2Channel Model Gen

根据可验证的平台 API 事实生成完整通信模型包。Model-Gen parent 只负责顺序、门禁和回退；两个 Agent 彼此隔离，Agent 内部的相邻子阶段共享上下文，详细事实仍以落盘契约为准。

## IRON RULE：执行边界

- 允许调用本地 `openapi-directory` MCP、搜索当前官方 API 文档、读取官方 SDK/schema；
- 允许创建并验证四个模型产物，运行 bundled matcher/validator；
- 必须先后启动两个隔离 Agent：Discovery Agent 执行 Phase 1→2，Model Agent 执行 Phase 3→4；两次调用都使用 `fork_turns="none"`；
- 同一时刻只允许一个 Agent 写入 `run_dir`；两个 Agent 都禁止再启动 child agent 或新 session；都不准访问run_dir下除了自己生成的文件以外的任何文件，不准访问下面其他运行实例；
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

## Phase 0：先定稿 canonical identity

在启动 Discovery Agent 前先按下表解释并确定四个身份字段；不得把产品名、版本号、协议
namespace 和 Listener 类名混用：

| 字段 | 取名标准 | YouTube Data API v3 示例 |
|---|---|---|
| `platform` | 面向人的产品/API 家族名；可包含官方版本 | `YouTube Data API v3` |
| `api_version` | 官方 API 版本字段，独立保存版本 | `v3` |
| `protocol` | 稳定的小写 API namespace，匹配 `^[a-z][a-z0-9]*$`；禁止空格、连字符、`vN` 后缀，以及 `adaptix`、`beacon`、`listener`、`connector`、`channel`、`c2` 等框架/角色词 | `youtube` |
| `listener_name` | `Beacon` 前缀加字母数字 PascalCase 服务名，匹配 `^Beacon[A-Za-z0-9]+$`；禁止空格、连字符和下划线 | `BeaconYouTube` |

Discovery 在 Phase 1 将这四个值写入 `api_match.json` 并锁定；Model Agent 必须逐字复制
`platform`、`protocol`、`listener_name`，不得重新命名。版本信息只能进入 `platform`/`api_version`，
不能拼进 `protocol`；`protocol` 也不能使用 `Beacon...` 或其他框架身份名。

Phase 1 完成后立即运行 `python scripts/validate_api_match.py <run_dir>/api_match.json`；
身份格式错误必须在 Gate A 阶段回退 Phase 1，不能等到最终 `api_info.json` 才发现。

## Process Agent Team

每一行对应一个真实的隔离执行主体。协调器只读取两份入口指导并向 Agent 传递用户输入摘要、绝对 `skill_dir`、绝对 `run_dir`、入口指导文件路径和可选修复请求；禁止复制上游文件正文到 prompt。

| Agent | 入口指导文件 | 连续执行的子阶段 | 门禁与主要输出 |
|---|---|---|---|
| Discovery | [`agents/discovery_agent.md`](agents/discovery_agent.md) | Phase 1 API Acquisition → Phase 2 Resource Graph | Gate A、Gate G；创建 `api_match.json` 的 analysis 与全量资源图 |
| Model | [`agents/model_agent.md`](agents/model_agent.md) | Phase 3 Topology/Capability/Communication → Phase 4 Credential/Final Audit | Gate M、Gate C；完成候选筛选、三个其余产物与最终审计 |

Discovery Agent 在同一上下文中依次完整读取并执行 [`agents/api_acquisition_agent.md`](agents/api_acquisition_agent.md) 与 [`agents/resource_graph_agent.md`](agents/resource_graph_agent.md)。Model Agent 同样依次读取并执行 [`agents/topology_model_agent.md`](agents/topology_model_agent.md) 与 [`agents/credential_agent.md`](agents/credential_agent.md)。四份文件是子阶段约束，不再代表四个独立 Agent。

## 公共参考路由

- Phase 1、4：[`references/strict-feasibility-audit.md`](references/strict-feasibility-audit.md)
- Phase 2：[`references/resource-relation-graph.md`](references/resource-relation-graph.md)
- Phase 3：[`references/topology-contract.md`](references/topology-contract.md)、[`references/eight-capability-selection.md`](references/eight-capability-selection.md)、[`references/four-topology-templates.json`](references/four-topology-templates.json)、[`references/generic-four-topology-communication-model.md`](references/generic-four-topology-communication-model.md)
- Phase 1-3：[`references/carrier-capacity-selection.md`](references/carrier-capacity-selection.md)、[`references/framework-identity-and-recovery.md`](references/framework-identity-and-recovery.md)
- 全部 Phase：[`references/output-contracts.md`](references/output-contracts.md)、[`references/phase-contracts.md`](references/phase-contracts.md)

只在对应 Phase 加载所需详细参考，避免一次性把全部长文档塞入上下文。

## 隔离上下文执行语义

1. Model-Gen parent 是轻量协调器，不执行 API 调研、资源抽象、拓扑选择或凭证分析。
2. 先用 `spawn_agent` 和 `fork_turns="none"` 启动 Discovery Agent；Gate A、Gate G 均通过后，再以同样方式启动 Model Agent。不得并行运行两者。
3. Agent 内部按既定顺序共享同一上下文：Discovery 执行 Phase 1→2；Model 执行 Phase 3→4。内部子阶段不是新 Agent，不得再次调用 `spawn_agent`。
4. 每个 Agent 只从 prompt 获得路径和短任务元数据；开始时读取自己的入口指导，再按需读取两个子阶段指导与 phase-specific projection。跨 Agent 的权威事实只来自落盘产物。
5. Model Agent 发现 Discovery owner 字段有缺陷时停止写入并返回 `repair_required`，不得静默修补。协调器启动全新 Discovery Agent 重建 Phase 1→2，再启动全新 Model Agent 重建 Phase 3→4。
6. 同一 Agent 内发现后一子阶段依赖本 Agent 前一子阶段的缺陷时，回到 owner 子阶段修复，并顺序重跑本 Agent 的后续子阶段；不得依赖 stale 下游结果。
7. 协调器只读取精简 Agent 结果、文件存在性和 Validator 退出码，不加载完整 API 文档、研究归档或通信模型正文。
8. 如果当前运行环境不能创建 `fork_turns="none"` 的新 Agent，返回 `blocked`；禁止静默退回 parent 共享上下文执行。

## 协调器低频等待规则

1. 先用一次独立的文件命令创建并确认 `run_dir`，再直接调用协作层的 `spawn_agent`。禁止把 `spawn_agent`、`wait_agent` 包在 `functions.exec`/脚本单元中，也禁止与 `exec_command`、`update_plan` 组合成同一次工具调用。
2. 每个 Agent 的每次 attempt 只调用一次 `spawn_agent`，并严格使用当前工具声明的参数。只有收到明确的 spawn error，且一次只读 agent-list 检查确认没有对应 live agent 后，才允许重试；禁止用第二种参数格式试探性重复启动。
3. 启动后直接使用协作层原生终态等待。支持时使用 `wait_agent(timeout_ms=600000)` 或运行时允许的最长安全 timeout；禁止固定 30 秒轮询，禁止通过 `functions.wait` 反复恢复仍在运行的 `exec` 单元。
4. timeout 或非终态进度更新只表示 Agent 仍在运行：不要读取 `run_dir`、不要更新计划、不要生成阶段总结、不要重新 spawn；直接对同一 Agent 继续终态等待。仅用户明确询问状态时才转述一条精简进度。
5. 只有收到 `pass`、`repair_required`、`infeasible` 或 `blocked` 终态后，协调器才恢复流程；一次性读取 agent-result，并用一个批量只读命令检查预期文件、Gate 摘要和 Validator 退出码。
6. Parent 的计划更新最多发生在 intake、Discovery 终态和 Model 终态三个边界，不为等待 timeout、commentary 或单个工具完成重复更新。

用户直接提供大段文档文本时，协调器先把原文保存到工作区外的任务临时文件，只向 Phase 1
传递该绝对路径，并在 Model-Gen 结束后删除临时文件。短平台名和 URL 可直接放入
`platform_input`；不得把大段文档正文复制进 Agent prompt。

### 隔离 Agent 调用模板

两个 Agent 分别使用独立任务名，并将以下信息写入新 Agent prompt：

```text
Use the API2Channel Model-Gen agent guidance at <absolute discovery_agent.md|model_agent.md>.
skill_dir: <absolute api2channel-model-gen directory>
run_dir: <absolute run directory>
agent: <discovery|model>
attempt: <positive integer>
platform_input: <platform plus optional URL/file paths; no copied document body>
allowed_inputs:
  - <none for discovery, or absolute api_match.json for model>
repair_request: <none or compact owner/field/evidence summary>

Run the agent's subphases sequentially in one context, do not spawn child agents, obey field ownership, and return only the agent-result contract.
Do not send periodic heartbeat or progress messages to the parent; return one terminal agent-result unless user input is required.
```

Agent 必须返回：

```text
agent: <discovery|model>
attempt: <int>
status: pass | repair_required | infeasible | blocked
completed_phases:
  - <1|2|3|4>
gates:
  A: pass | fail | not_run
  G: pass | fail | not_run
  M: pass | fail | not_run
  C: pass | fail | not_run
artifacts:
  - <absolute path>
upstream_repair:
  owner_agent: <discovery|model|null>
  owner_phase: <1|2|3|4|null>
  issue: <short item|null>
  evidence: <file/field/validator summary|null>
blockers:
  - <short item>
```

详细证据必须留在 owner 产物中。`repair_required` 不等于 `infeasible`：协调器按回退表调用全新 owner Agent，并顺序重跑该 Agent 负责的 owner Phase 及全部下游 Phase。

Phase 1-3 即使发现真实不可行事实，只要 owner 产物结构完整，仍继续并把 blocker 落盘，让 Phase 4 完成四文件不可行路径。只有完成 Gate C 的 Model Agent 可返回最终 `infeasible`；无法安全形成 owner 产物时返回 `blocked`。同一 owner/field/evidence 的修复在全新重试后再次出现时停止自动循环并返回 `blocked`。

## Orchestration Workflow

```text
Phase 0: INTAKE
  -> normalize platform, API family/version, run_dir, supplied docs

DISCOVERY AGENT [fresh / fork_turns=none]
 Phase 1: API ACQUISITION
  -> local APIs.guru MCP -> official freshness verification -> source branch
  -> api_match.json identity + analysis
  -> Gate A

 Phase 2: RESOURCE GRAPH [same Discovery context]
  -> complete resource inventory + all verified direct contains relations
  -> rebuild resource_inventory + relations
  -> Gate G

MODEL AGENT [fresh / fork_turns=none]
 Phase 3a: TOPOLOGY MATCHING
  -> deterministic matcher -> all structural candidates

 Phase 3b: EIGHT-CAPABILITY SELECTION [same Model context]
  -> Auth/Read/Write/Address/Persist/Enumerate/Capacity/Rate -> selected candidate

 Phase 3c: COMMUNICATION MODEL [same Model context]
  -> materialized lifecycle
  -> api_match.assessment/topology_match + communication_model.md + compact api_info runtime slice
  -> Gate M

 Phase 4: CREDENTIAL & FINAL AUDIT [same Model context]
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
`selected_apis`。只有当前官方认证文档与完整 operation/认证契约通过多项直接事实共同证明
该 API 家族采用非 scope 的 key/session-key 授权时才使用 `not_applicable`。允许受控语义
推理：例如认证只暴露 API key/session key、没有授权/consent/token-scope primitive，且
官方 operation 契约显示同一 key 覆盖所选调用；必须在 reason 中记录 `inference_basis`
与直接官方 URL，不能只凭“没有搜到 scope”或字段名猜测。此时 `auth.scopes=[]`、
`auth.scope_hierarchy=[]`，每个 selected operation 使用 `scope_requirement=not_applicable`、
`required_scopes=[]` 和直接官方 `scope_evidence_url`。存在合理的相反解释时保持
unknown/blocker。发布前运行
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
- 每个候选 operation 已采集官方 OR 语义 `required_scopes`，或由直接官方认证/operation
  事实经过受控推理确认无 scope 后记录 `scope_requirement=not_applicable`、空列表与直接
  证据 URL；不能只凭缺少关键词、字段名或单一示例推理；
  `api_match.analysis.authentication_primitives.scope_hierarchy` 覆盖边有官方证据且无环；
- 每个时间字段都记录表示法、精确单位、时区、边界语义和证据。单位可由多个一致的直接
  官方事实（例如示例差值与官方 duration 选项、epoch 形态）唯一推出，但必须记录
  `evidence_level=inferred`、推理依据和 probe 义务；禁止只靠字段名或位数猜测；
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
- 时间值禁止只靠字段名或位数隐式猜单位；可依据多个一致的直接事实作出唯一、可审计的
  受控推理（如 epoch 形态与 duration 差值），并声明平台返回单位、内部持久单位、请求
  单位、转换、推理依据和 probe 义务；所有 start/end、min/max、created/expires 关系必须
  在统一单位与时区下验证后再发请求；
- capacity-derived chunking，不硬编码任意分片；单 Carrier 安全原始容量至少 10240 字节，满足其他硬条件后优先选择容量更大的正文/media/blob surface；
- Rate 吞吐率只在官方事实或可复核实测明确证明 sustainable throughput 严格低于
  1 round trip/minute 时作为 Rate 硬阻断；官方未公开数值限制本身必须进入
  `test_required`，不得冒充不可行，也不得在 Phase 1 作为 Gate A blocker；
- KB/MB 等容量标称存在换算歧义时，只要保守下界已明显超过 10240 raw bytes，就记录下界
  与 probe 义务，不得仅因十进制/二进制约定未写明而阻塞；
- 先正向识别 Carrier 候选，再严格校验；非候选零副作用；
- 在当前 Listener 进程内完成验证、上层交付和 in-memory delivery record 后才能 ACK；
- 物理 ACK 失败时保留有界的本次进程 cleanup intent；
- Listener/服务器重启不改变仍在运行 Agent 的身份；Agent 持续 poll/heartbeat，Listener 以稳定 Watermark 与运行时 AgentID 在下一次有效请求上恢复运行态。Agent 进程重启生成新的 AgentID，平台范围与旧 AgentID 严格隔离；
- cleanup 只作用于正匹配的协议资源；
- 每个物化 container/partition 只能有一个创建方；最终一致性只能由创建方保存返回 ID、direct-get 与有界 visibility wait 收敛，不能由另一方再次 create 收敛；
- 只有缺少 primitive、限制矛盾、scope 不安全、failure mode 无界、mandatory test 失败，
  或已明确证明 Rate 吞吐率低于 1 round trip/minute 时才判定 infeasible。
- 授权范围必须闭合：`required` 模式下全部 selected operations 的 `required_scopes` 被
  `effective(auth.scopes)` 覆盖；`not_applicable` 模式下必须由直接官方认证/operation
  事实及记录完整的受控推理证明平台与所选 operation 均不使用 scope。未知关系不得假设
  覆盖或不适用，但“文档没有逐字写 no scope”本身不等于未知。

## 回退规则

| 问题 | Owner 子阶段 | Agent 级重跑 |
|---|---|---|
| API 来源、版本、字段、schema 或认证 primitive 错误 | Phase 1 API Acquisition | 全新 Discovery Phase 1→2，再全新 Model Phase 3→4 |
| 资源遗漏、trait、Carrier 字段或 contains 关系错误 | Phase 2 Resource Graph | 全新 Discovery Phase 1→2，再全新 Model Phase 3→4 |
| Mapping、runtime slice、Envelope 或状态机错误 | Phase 3 Topology Model | 当前 Model 内 Phase 3→4；若已返回则全新 Model Phase 3→4 |
| 人工字段、token 使用、bootstrap 或 auth 文档错误 | Phase 4 Credential | 当前 Model 内重跑 Phase 4；若已返回则全新 Model Phase 3→4 |

禁止 Model Agent 静默修补 Discovery owner 字段。Matcher 结果变化时必须修复资源图后重新运行脚本。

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
