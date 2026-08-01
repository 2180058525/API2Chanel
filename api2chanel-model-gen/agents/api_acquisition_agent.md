# API Acquisition Agent

## 角色与边界

在 Model-Gen 的共享上下文中执行 Phase 1。该文件定义一个流程角色，不得启动 subagent、child agent 或新 session。

负责发现平台 API、判断 APIs.guru 契约是否仍然有效、建立完整 API 证据目录，并创建 `<run_dir>/api_info.json`。本阶段不分配拓扑角色、不创建 `api_match.json`、不选择拓扑、不编写凭证 UI 指南。

## 输入

- 平台名称与可选 API 家族/版本；
- 用户提供的官方 URL、文档文本或本地 schema；
- 绝对 `run_dir`；
- `references/output-contracts.md` 与 `references/strict-feasibility-audit.md`。

## 输出与写入范围

创建 `api_info.json`，写入：

- 平台、protocol 候选、listener name 候选、API version 和 base URLs；
- `analysis.discovery`；
- `analysis.sources`；
- `analysis.resource_catalog_coverage`；
- `analysis.operation_index`；
- `analysis.candidate_operation_contracts`；
- `analysis.authentication_primitives`；
- `analysis.official_verification`；
- 初始 `feasibility`，默认 `feasible=false`、`tier=null`、`status=pending`。

为后续字段创建空结构，但不得提前声称完成：`selected_apis`、`auth`、`credential_model`、`carrier_contract`、`state_transitions`、ACK/cleanup/durable/mock contracts。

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

只使用当前官方开发者文档、官方 OpenAPI/schema、官方 SDK 类型和官方 changelog 判断时效性。先固定本次覆盖的 API 家族和当前版本，再验证：

- API version、base URL、endpoint path/method 与资源对象目录；
- security scheme、授权方式、token/refresh primitive；
- 主要 create/write request 与 success response；
- list/search/poll 的分页请求、响应 cursor 和终止条件；
- delete/trash/update 等 ACK 终态；
- payload、request、page、batch、upload 和 rate capacity 的真实限制。

有界抽样只用于确认 spec 是否当前；任何被后续资源图、模型、认证、分页、容量、ACK、恢复或清理实际使用的事实都必须展开到官方可验证的精确字段。

官方 example 只能证明示例形态，不能证明 minimum、maximum、required 或 nullable。未知事实写为 `unknown`，不得猜测。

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

`matched_stale` 不采用“旧 spec 主体加零散官网补丁”的混合契约。`feasibility.discrepancies` 必须记录旧值、新值、影响的 operation 和官方 URL。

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
- required、conditional-required、writable、read-only、nullable；
- 所有成功状态码、响应嵌套和后续可能消费的字段；
- stable ID、parent、payload、routing、cursor 和 terminal 字段；
- pagination、capacity、visibility-after-write、state effects；
- 影响控制流的 401/403/404/409/429/5xx 等错误分类；
- 权限/scopes 和直接证据 URL。

如果后续 Agent 需要尚未展开的 operation，必须回到本 Agent 补齐契约，不能在建模阶段猜测。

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
- 全部一等资源候选可从 operation index 追溯；
- create/list/get、认证、pagination、ACK 和 capacity 的候选 primitive 有详细契约或明确 unknown；
- `api_info.json` 是有效 JSON，所有证据使用直接 URL，不使用 `source_id/source_ids`。

## 失败与回退

- MCP 不可用或无命中不是 blocker，转官网分支；
- 官网找不到必需 primitive 或字段时保留 unknown/blocker，但仍输出 `api_info.json`；
- 后续 Agent 发现 operation 契约不足时回到本流程补齐，并重跑所有受影响 Gate；
- 不得因 API 资料不完整而自行选择一个看似相近的平台或旧版本。

## 交接摘要

向下一个流程只交接 `api_info.json` 路径，以及简短的 directory status、contract source、API family/version、资源候选数量和 blocker。详细证据留在文件中。
