# API Acquisition Agent

## 角色与边界

作为 Discovery Agent 在同一隔离上下文中执行的 Phase 1 子阶段。Discovery Agent 本身由 parent 用 `fork_turns="none"` 启动；本指导不得启动新的 subagent、child agent 或 session。

负责发现平台 API、判断 APIs.guru 契约是否仍然有效、建立完整 API 证据目录，并创建 `<run_dir>/api_match.json` 的身份、API 调研与空评估骨架。本阶段不分配拓扑角色、不创建 `api_info.json`、不选择拓扑、不编写凭证 UI 指南。

## 输入

- 平台名称与可选 API 家族/版本；
- 用户提供的官方 URL、文档文本或本地 schema；
- 绝对 `run_dir`；
- `attempt` 与可选的精简 `repair_request`；
- `references/output-contracts.md`、`references/strict-feasibility-audit.md` 与 `references/carrier-capacity-selection.md`。

## 输出与写入范围

创建 schema 3.1 的 `api_match.json`，写入：

- 平台、唯一 canonical `protocol`、唯一 `listener_name`、API version 和 base URLs。命名必须在本阶段定稿：`platform` 是产品/API 家族名，`api_version` 单独保存官方版本，`protocol` 是匹配 `^[a-z][a-z0-9]*$` 的稳定小写 API namespace（不得带 `vN` 后缀或框架/角色词），`listener_name` 是匹配 `^Beacon[A-Za-z0-9]+$` 的 `Beacon` 加 PascalCase 服务名；例如 YouTube Data API v3 使用 `platform=YouTube Data API v3`、`api_version=v3`、`protocol=youtube`、`listener_name=BeaconYouTube`。不把多个候选留给下游重新命名；
- `analysis.discovery`；
- `analysis.sources`；
- `analysis.resource_catalog_coverage`；
- `analysis.operation_index`；
- `analysis.candidate_operation_contracts`；
- `analysis.authentication_primitives`；
- `analysis.official_verification`；
- 空 `resource_inventory`、`relations`；
- 初始 `assessment`：evaluation profile、空 `capability_fact_catalog`、空 `candidate_fact_refs`/选择、空 strict audits/discrepancies。

不得为后续运行时字段创建空结构。`selected_apis`、认证、Carrier、状态、ACK、cleanup、durable 与 Mock 契约只在选中候选后由 Phase 3 创建到 `api_info.json`。

## 强制发现顺序

### 1. 先查询本地 APIs.guru MCP

优先尝试 `openapi-directory` MCP。按渐进披露顺序调用可用工具：

1. `search_apis`：用平台名、产品名、provider 域名和常用别名查询；
2. `get_api_summary`：确认命中的 API ID、版本、更新时间、spec URL 和 server；
3. `get_endpoints`：逐页枚举全部 endpoint；不能只取第一页或只取看似可作为 Carrier 的 tag；
4. 对候选通信 primitive 调用 `get_endpoint_details`、`get_endpoint_schema` 和必要的 `get_endpoint_examples`；
5. 只有摘要信息不足时才调用 `get_api` 或 `get_openapi_spec` 获取完整 spec。

Tags 只是候选分组，不是资源对象。资源候选必须根据 path、request/response schema、稳定 ID、parent 字段、CRUD/list 行为和返回对象类型推导。

记录实际查询词、API ID、provider、service、directory version、catalog/spec 时间和分页枚举结果。工具不存在、调用失败或无匹配时不得伪称已命中。

### 2. 再到当前官网验证是否过时

只使用当前官方开发者文档、官方 OpenAPI/schema、官方 SDK 类型和官方 changelog 判断 endpoint、schema、认证与权限的时效性。容量信息适用 `carrier-capacity-selection.md` 的证据例外：官方没有精确上限时必须继续寻找官方下界、可复现实测和可信非官方下界，不能把“未声明最大值”当成零容量。先固定本次覆盖的 API 家族和当前版本，再验证：

- API version、base URL、endpoint path/method 与资源对象目录；
- security scheme、授权方式、token/refresh primitive；
- 主要 create/write request 与 success response；
- list/search/poll 的分页请求、响应 cursor 和终止条件；
- delete/trash/update 等 ACK 终态；
- payload、request、page、batch、upload 和 rate capacity 的精确上限或可证明下界；同时检查 JSON/text field、metadata、文件正文、raw/media body、multipart/blob 与 resumable upload 等全部 payload surface。

有界抽样只用于确认 spec 是否当前；任何被后续资源图、模型、认证、分页、容量、ACK、恢复或清理实际使用的事实都必须展开到官方可验证的精确字段。

官方 example 不能单独证明 minimum、maximum、required 或 nullable。未知事实写为 `unknown`；
但多个相互一致的直接官方事实可以支持唯一、可审计的受控语义推理，必须记录推理依据、
证据 URL 和必要的 probe 义务，不能把这种推理等同于无依据猜测。

容量是唯一允许使用 secondary evidence 补充的事实类别。非官方资料必须标记 `secondary_lower_bound`、保留 URL/访问日期/适用版本并形成真实平台验证义务；它不能覆盖官方 operation 或 schema。一个被证明支持 100 MiB 单文件的接口，其候选容量下界至少为 100 MiB，即使资料没有声称这是最大值。

### 3. 严格选择事实来源分支

`analysis.discovery.directory_status` 只能是：

- `matched_current`：Guru 命中，官网复核未发现所需事实过时；
- `matched_stale`：Guru 命中，但版本、endpoint、schema 或任一所需事实已过时；
- `provider_not_found`：MCP 可用，但没有目标 provider/API；
- `mcp_unavailable`：MCP 工具不可调用或服务失败。

按以下规则选择：

| directory status | `contract_source` | 契约来源 |
|---|---|---|
| `matched_current` | `apis_guru` | 使用 Guru 的结构化 operation/schema；官网只承担时效性与关键语义复核 |
| `matched_stale` | `official` | 不再用旧 Guru 契约驱动下游；从当前官网/官方 schema 重建所需事实，并记录差异 |
| `provider_not_found` | `official` | 直接使用官网/官方 schema |
| `mcp_unavailable` | `official` | 直接使用官网/官方 schema，并记录工具错误或不可用原因 |

`matched_stale` 不采用“旧 spec 主体加零散官网补丁”的混合契约。`assessment.discrepancies` 必须记录旧值、新值、影响的 operation 和官方 URL。

## API 信息抽取要求

### 完整 operation index

`analysis.operation_index` 覆盖固定 API 家族/版本的全部 endpoint，至少记录：

- 稳定 `operation_key`、method、path、tag；
- request/response 中出现的一等资源类型；
- parent/scope 参数和稳定 ID path；
- create/list/get/update/delete/search 等行为；
- 是否可能承载 payload；
- 直接官方 URL，或在 `matched_current` 时记录 Guru spec URL及对应官网复核 URL。

该索引用于证明资源枚举完整性，不复制完整 OpenAPI schema。

### 候选 operation 详细契约

对可能用于 create、list/poll、direct-get、ACK、bootstrap、search、upload 或认证的 operation，在 `analysis.candidate_operation_contracts` 记录：

- method、path、base URL、API version；
- headers、path/query 参数、content type 和 body schema；
- 所有日期/时间/持续时间字段的表示法、精确单位、时区、包含/排除边界、默认值以及
  start/end 或 min/max 的平台拒绝条件；`timestamp` 不是合法的完整类型说明，必须写成
  例如 Unix epoch milliseconds、Unix epoch seconds 或 RFC3339 with offset。若单位不能从
  单一声明获得，可由多个一致的官方示例、duration 选项或字段关系唯一推出，但必须标记
  `evidence_level=inferred` 并形成 probe 义务；
- required、conditional-required、writable、read-only、nullable；
- 所有成功状态码、响应嵌套和后续可能消费的字段；
- 对 stable ID、parent/scope 等关键字段明确记录“响应体是否回显”与“来自路径/查询/请求/派生”的事实；响应不回显的字段不得写入候选的响应字段清单，必须标注为路径参数或派生来源；
- stable ID、parent、payload、routing、cursor 和 terminal 字段；
- pagination、capacity、visibility-after-write、state effects；capacity 必须区分 exact limit 与 lower bound，记录证据等级和可执行 probe 义务；
- 影响控制流的 401/403/404/409/429/5xx 等错误分类；
- `required_scopes`：该 endpoint 官方 OR 语义授权 scope 列表（“at least one of the
  following scopes”），每项为 scope 字符串加直接证据 URL。禁止把权限描述当 scope。
  若官方认证文档与 operation 契约共同表明这是无 scope 的 API-key/session-key 授权，
  可通过受控推理记录 `scope_requirement=not_applicable`、`required_scopes=[]` 与直接
  `scope_evidence_url`，并写入 `inference_basis`；仅仅“没有找到 scope”仍必须记录
  unknown/blocker，不得当作不适用。

#### Scope 层级采集

对所有出现于 `required_scopes` 的 scope，从官方 scope 描述与各方法页的授权矩阵确认
覆盖关系，写入 `analysis.authentication_primitives.scope_hierarchy`：

```json
{
  "superset": "https://www.googleapis.com/auth/calendar",
  "subset": "https://www.googleapis.com/auth/calendar.events",
  "evidence_url": "<官方方法页/scope 矩阵 URL>",
  "basis": "events.* 各方法均把 calendar 列为可用授权 scope"
}
```

边方向固定为“高级 scope → 低级 scope”（superset ⊒ subset）。只登记官方文档能证明的
边，未登记关系一律视为不覆盖；层级必须无环。该层级是 Phase 4 选择 `auth.scopes`
与 `validate_scope_coverage.py` 做向下闭包判定的唯一依据。

如果后续 Agent 需要尚未展开的 operation，必须回到本 Agent 补齐契约，不能在建模阶段猜测。

`validate_scope_coverage.py` 默认强制每个 selected operation 的 `required_scopes` 非空并
做闭包覆盖；当且仅当最终 `auth.scope_mode=not_applicable` 时，改为强制每个 operation
显式声明不适用、空 scope 和直接官方证据。漏采、未知或模式混用会导致 Gate C 失败。

### 资源目录覆盖

遍历官方对象目录、endpoint index 或 OpenAPI schemas，区分：

- 一等资源候选：具有独立身份，可被 endpoint 创建、列举、检索、更新或删除；
- 非资源：request/response wrapper、标量字段、内联配置、纯枚举或错误结构；
- API 家族外对象：属于明确排除的 Admin/legacy/preview 等独立产品面。

将 API 家族、版本、索引来源和排除理由写入 `analysis.resource_catalog_coverage`。不能以“不参与预期拓扑”为排除理由。

### 认证原语而非凭证方案

本阶段只记录官网暴露的认证原语：security scheme、credential/client 类型候选、authorization/token/refresh/revoke/introspect endpoint、scopes、token request/response 字段和 API request 注入位置。人工到底需要提供哪些字段、如何在 UI 中取得以及怎样最小化申请动作，由 Credential Agent 决定。

## Gate A：API 信息可交接

只有同时满足以下条件才交给 Resource Graph Agent：

- APIs.guru 查询真实执行，或已记录明确不可用/未命中；
- 官网已完成时效性判断并选定唯一 `contract_source`；
- API 家族、版本和全部 endpoint 枚举范围明确；
- 每个可能被模型使用的 operation 已采集官方 OR 语义 `required_scopes`，或由直接官方
  认证/operation 事实经过受控推理确认 `scope_requirement=not_applicable`；层级边有证据
  且无环，真正存在合理替代解释的未知才保留 blocker；
- 全部一等资源候选可从 operation index 追溯；
- create/list/get、认证、pagination、ACK 和 capacity 的候选 primitive 有详细契约或明确 unknown；所有 payload surface 均已枚举，至少有一个候选的可证明安全原始容量达到 10240 字节，或明确记录当前不可行 blocker；
- `api_match.json` 是有效的 schema 3.1 JSON，所有证据使用直接 URL，不使用 `source_id/source_ids`。
- `python scripts/validate_api_match.py <run_dir>/api_match.json` 已在 Phase 1 运行；身份格式错误必须在 Gate A 阶段修复。
- 候选 operation 中出现的时间字段均有官方单位与格式证据，或有多个一致直接事实支持的
  受控推理；无法唯一确认时保留 blocker，禁止把不同单位字段视为可直接复制。

## 失败与回退

- MCP 不可用或无命中不是 blocker，转官网分支；
- 官网找不到必需 primitive 或字段时保留 unknown/blocker，但仍输出 `api_match.json`；
- 后续 Agent 发现 operation 契约不足时回到本流程补齐，并重跑所有受影响 Gate；
- 不得因 API 资料不完整而自行选择一个看似相近的平台或旧版本。

## 交接摘要

向 Discovery Agent 的内部流程交接 `api_match.json` 绝对路径、Gate A 状态、简短的 directory status、contract source、API family/version、资源候选数量和 blocker。详细证据留在文件中，不向 parent 返回独立 phase-result，也不返回网页摘录或长契约正文。
