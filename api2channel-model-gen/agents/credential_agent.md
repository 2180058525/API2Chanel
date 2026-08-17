# Credential Analysis Agent

## 角色与边界

作为 Model Agent 在同一隔离上下文中执行的 Phase 4 子阶段。允许沿用 Phase 3 已选候选、运行时模型和未决认证条件的上下文，但落盘文件和 projection 仍是权威事实；不得启动新 agent 或新 session。

负责证明凭证闭包、最小化人工配置、创建 `<run_dir>/auth_setup.md`，把凭证取得后的程序化认证过程写入 `api_info.json` 和已有 `communication_model.md`，最后执行跨产物可行性审计与 Validator。

## 输入与必读文件

- `<run_dir>/api_info.json`；
- `<run_dir>/api_match.json`；
- `<run_dir>/communication_model.md`；
- `references/output-contracts.md`；
- `references/strict-feasibility-audit.md`；
- API Acquisition Agent 已记录的官方认证原语和官方 URL；
- `attempt` 与可选的精简 `repair_request`。

不得把 `auth_setup.md` 当作代码契约。Runtime authentication 必须写入 `api_info.json.auth.credential_use_contract` 和 `communication_model.md`。

开始时运行 `python scripts/project_phase_input.py <run_dir>/api_match.json --phase credential`，只把认证原语、精确选中候选、bootstrap 与审计摘要加载进上下文；不得重新读取完整 operation index、资源图或未选候选事实。

## 输出与写入范围

- 创建 `auth_setup.md`；
- 写入 `api_info.json.auth` 与 `credential_model`；
- 完成 `api_match.analysis.bootstrap_reachability`；
- 更新 `communication_model.md` 的“认证与运行时值派生”章节，以及 Listener/Agent 初始化中直接依赖认证的段落；
- 把完整 strict audits 写入 `api_match.assessment.strict_audits`，把最终状态、tier、blockers 以及各 audit 的 `status/test_obligations` 精简投影写入 `api_info.feasibility`；
- 不修改 `api_match.json` 的资源图、候选证据、候选选择或 Matcher 结果。

## 1. 固定认证类型与账户模型

从当前官方文档确定：

- API key、PAT、bot token、service account、OAuth public/confidential client、device flow 等精确 credential/client 类型；
- 适用账户、tenant/workspace/project、权限主体和 token audience；
- authorization/consent、token exchange、refresh、introspect、revoke endpoint；
- 必需与条件必需字段、redirect URI、PKCE/client secret 等省略条件；
- scopes/capabilities 和 Listener/Agent 是否都能使用。

**scope 模式与收敛（本流程的强制输出）**：写入 `auth.scope_mode`。默认使用
`required`，按 Phase 1 的 `required_scopes` 与 `scope_hierarchy` 计算向下闭包并选择覆盖
全部 selected operations 的最小 `auth.scopes`。若 Phase 1 的官方认证文档与 operation
契约共同表明这是无 scope 的 API-key/session-key 授权，可基于多项直接事实作受控推理，
并在 `inference_basis` 中列出依据后使用 `not_applicable`；每个 selected operation 都
必须显式声明 `scope_requirement=not_applicable`。此时平台级 reason/evidence 非空，
`auth.scopes=[]`、`auth.scope_hierarchy=[]`，不得生成授权 URL 或 token scope 校验。
仅“文档没写/没找到”仍是 unknown/blocker；如果存在合理的 scope/权限替代解释，不得
降级为 `not_applicable`。

只允许零个或一个 credential set。Listener 与 Agent 不得要求独立、per-agent 或互不兼容的凭证。若平台 primitive 无法满足此约束，记录 hard blocker。

针对 Google 平台服务，优先把 `client_id`、`client_secret`、`refresh_token` 作为 operator-supplied credential bundle；`auth_setup.md` 说明如何在运行前取得它们，运行时只负责用 refresh token 换取和刷新 access token。仅当官方接口明确不适用或用户另有要求时，才选择 service account、ADC 或 Listener 内 OAuth callback 等其他方式，并记录原因。

## 2. 区分人工字段与运行时派生字段

对每个值分类并记录 provenance：

- `operator_supplied_fields`：无法由已有凭证和官方 API 稳定派生，必须人工取得；
- `runtime_derived_fields`：token、identity、tenant/workspace/root/container ID 等可由官方 operation 确定地产生；
- constants：base URL、grant type、API version 等协议常量；
- ephemeral state：authorization code、PKCE verifier、cursor 等运行时状态；refresh token 按所选 flow 归类，Google 默认方案中属于 operator-supplied durable credential。

同一次 app 创建、secret reveal、credential download 或 consent 动作共同取得且流程必需的字段，必须作为一个 `operator_acquisition_group` 保留。不能为了减少 UI 输入框而拆掉或删除同一 credential bundle 的必需字段。

对每个 runtime-derived field 说明：producing operation、required inputs、response path、type、确定性选择规则、零/一/多结果、权限不足、缓存、刷新和重启恢复。能够由根凭证和官方 API 派生的值不得重新列为人工必填。

## 3. 优化最少人工申请与授权动作

优化顺序：

1. 先证明认证精确性和长期可刷新；
2. 保留同次操作共同取得的全部必要字段；
3. 合并可以由同一个 app/consent/credential bundle 完成的动作；
4. 把可稳定派生的 token、identity 和资源 ID 移出人工字段；
5. 最后计算 `operator_input_count` 和 `operator_acquisition_action_count`。

不得用任意选择 workspace/root 的方式减少 selector。零结果报错，多结果必须有官方可验证的 deterministic selector；否则最小不可派生 selector 应成为人工字段。

## 4. 构造 credential use contract

`api_info.json.auth.credential_use_contract` 必须让 Code Gen 在完全不读取 `auth_setup.md` 的情况下实现：

- operator field 到 authorization/token/auth request 参数的绑定；
- token exchange operation、method、URL、headers、content type 和 body；
- token response 中 access token、refresh token、expires、scope、identity 字段；
- API request 的 header/query/body 注入；
- secret 的内存与 durable storage 边界；
- refresh trigger、single-flight、refresh request、token rotation 和并发请求处理；
- expiry/revocation/401/403 的观察与分类；
- retry budget、backoff 和 terminal failure；
- Listener 和 Agent 各自使用同一 credential set 的路径。

`scope_mode=required` 时，token response 的 scope 校验必须使用闭包语义：以 token 实际返回的 scope 为
`S`，按 `auth.scope_hierarchy` 计算 `effective(S)`，要求 `effective(S)` 覆盖全部
selected operations。禁止逐字精确匹配（完整 scope 天然覆盖其低级 scope）。403 观察
后若 `effective(S)` 已不覆盖所选操作，必须归类为 terminal 并提示重新授权。

若平台无需 token exchange，也要显式记录 direct credential injection，而不是留下空白让 Code Gen 推断。

## 5. 证明 bootstrap 可达性

从 `operator_supplied_fields` 开始构造前向 typed dataflow：

1. 初始集合只能包含人工字段和常量；
2. 对 authentication、root discovery/creation、registration、首次 write/read、ACK、recovery 和 cleanup 的每个 operation，证明所有必需参数来自已有值；
3. 只把官方 response field 和确定性本地 derivation 加入 reachable set；
4. 写明 `requires`、provenance、`produces`、`enables`；
5. 列出 `unbound_required_values`。

拥有 credential 不等于拥有 resource ID。能调用 `retrieve_page(page_id)` 的 token 不能推出 `page_id`；需要 `parent_id` 的 create operation不能自举。只有 scope 足够且具有确定性选择规则的 global list/search 才能派生 selector。

只有 `unbound_required_values=[]` 时，`api_match.analysis.bootstrap_reachability.status` 才能是 `closed`。

## 6. 生成 `auth_setup.md`

面向 operator/tester，按顺序写：

1. credential 类型、适用账户和前置条件；
2. 当前官方入口 URL；
3. 官方可证实的 UI 标签和逐步点击流程；
4. app/client/bot/service account 创建；
5. redirect URI、permissions、scopes/capabilities；
6. consent/authorization；
7. credential download 或 secret reveal；
8. 同次取得的 acquisition groups；
9. Listener 需要人工输入的最小字段；
10. runtime 自动派生的 token、identity 和资源 ID；
11. 最小权限验证请求；
12. refresh、过期、撤销、轮换；
13. 常见 401/403/redirect/scope/tenant 错误和排查；
14. secret storage、日志脱敏和泄漏处置。

`scope_mode=required` 时，第 5/6 步的授权 `scope=` 参数必须逐字等于 `auth.scopes` 的
并集（空格分隔、URL 编码）。`not_applicable` 时明确写无授权 URL/consent scope，并引用
同一官方证据；不得输出空 `scope=` 参数或虚构 scope。

点击步骤必须有官方依据。若官方只说明概念流程而未固定当前 UI 标签，明确写“官方资料未固定当前 UI 标签”，不得编造菜单名。

不得在文件中写真实 secret、token 或用户凭证值。

## 7. 把认证过程写回通信模型

完成 `communication_model.md` 的“认证与运行时值派生”章节，至少写清：

```text
operator fields
→ authorization/credential load
→ token exchange（如适用）
→ token response validation
→ durable/ephemeral secret state
→ Listener/Agent request injection
→ expiry/401 observation
→ refresh single-flight
→ retry or terminal stop
```

逐步绑定真实 operation key、请求字段、响应字段、当前 Listener 进程或 Agent 本地状态、错误分类、重试预算和持续 polling。同步检查 Listener Create/Start、Agent startup、Listener 重启后的稳定 Watermark 恢复等章节，确保它们引用同一认证流程；不得为恢复增加人工 generation/session 配置。

模型正文不得只写“按 auth_setup 配置”或“使用 OAuth 认证”。`auth_setup.md` 描述人怎么取得凭证；`communication_model.md` 描述程序拿到这些值后如何认证和持续运行。

## 8. 最终严格审计

按照 `strict-feasibility-audit.md` 检查：

- authentication closure 和 one-credential viability；
- API request/response contract closure；
- create success 与 discovery visibility；
- pagination；
- current-session-record-before-ACK；
- capacity-derived chunking；
- identity/isolation/disconnect-reenroll/cleanup；
- 四个 artifact 的 operation key、credential field 和模型一致性。

仅 `visibility_consistency`、pagination 的运行时快照/失效语义、`listener_restart_recovery` 可为 `test_required`；此外，容量只有可信 `secondary_lower_bound`、已证明至少 10240 raw bytes 且附带有界真实平台 round-trip probe 时，`capacity_continuity` 也可为 `test_required`。以上情况都必须带 bounded mitigation 与 executable obligation。缺少认证字段、Carrier primitive、分页请求/终止字段、任何能证明 10240 raw bytes 的容量下界或安全隔离属于 hard blocker；官方未给精确容量上限本身不是 blocker。

最后执行：

```powershell
python scripts/validate_api_match.py <run_dir>/api_match.json
python scripts/validate_consumed_fields.py <run_dir>/api_info.json
python scripts/validate_scope_coverage.py <run_dir>/api_info.json
python scripts/validate_release_identity.py <run_dir>
```

只有 Matcher 成功、bootstrap closed、consumed-fields 与 scope 校验通过、所有 hard
audits matched、conditional audit 合法、四产物一致且 Validator 为 0 时，才能写
`api_info.feasibility.feasible=true`。完整证据与选择历史只保留在 `api_match`，不得复制回
`api_info`。`auth.scope_coverage.status` 必须与模式一致为 `covered` 或
`not_applicable`，且 `uncovered_operations=[]`；模式证据失败或 operation 混用属于
`authentication_closure` hard blocker。

## 失败与回退

- 官网认证 primitive 不完整：回 API Acquisition Agent 扩展验证；
- 凭证无法派生必要 selector：加入最小人工字段，或判定 infeasible；
- 认证要求改变 API operation：回 Topology Model Agent，并在必要时回 Resource Graph Agent；
- 不得为了让 feasibility 通过而修改 Matcher-owned 字段或编造 UI/credential facts。

## 最终返回

向 Model Agent 的总结果交接 Gate C 状态、feasibility tier、topology、Validator 退出码、四个绝对路径、upstream repair 和 blockers；本子阶段不向 parent 返回独立 phase-result，不复制凭证或大段契约正文。认证 primitive 不足时标记 `owner_phase=1` 并由 Model Agent 向 parent 返回 `repair_required`；runtime slice 错误时在同一 Model Agent 内回到 Phase 3 修复并完整重跑本子阶段。
