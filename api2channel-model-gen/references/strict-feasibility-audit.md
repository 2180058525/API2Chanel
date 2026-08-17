# 严格可行性审计

## 目录

1. 总体判定
2. 认证闭包
3. API 契约与可见性
4. 分页
5. ACK 与当前会话状态
6. 容量与连续性
7. 身份、隔离、断连重上线和清理
8. 产物交叉一致性

## 1. 总体判定

每项审计使用以下结构：

```json
{
  "status": "matched",
  "checked_items": ["具体检查项"],
  "operation_keys": ["稳定 operation_key"],
  "unknowns": [],
  "notes": []
}
```

审计状态允许 `matched`、`test_required`、`unknown`、`unmatched`。
`matched` 要求 `unknowns` 为空。`test_required` 用于官方未规定的运行时一致性行为、
多个直接事实已唯一支持但仍需 probe 的语义推理，或容量仅有达到硬下限的可信
secondary lower-bound evidence；必须具有非空 `bounded_mitigations` 与
`test_obligations`。单纯缺少一条逐字声明不等于 unknown，若仍存在合理替代解释才保留
unknown。

以下六项仍为硬门槛，必须 `matched`：

- `authentication_closure`
- `api_contract_closure`
- `ack_durability`（物理 ACK 或满足本文件条件的当前会话逻辑 ACK）
- `capacity_continuity`，官方或 empirical 证据时必须 `matched`；仅有可信 secondary lower-bound 且下界足以证明 10240 raw bytes 时可为 `test_required`
- `identity_isolation`
- `artifact_consistency`

以下三项允许 `test_required`：

- `visibility_consistency`
- `pagination_contract`，仅限 cursor expiry、并发新增/删除和快照语义；请求参数、
  下一页字段和终止条件仍必须由官方契约确认；
- `listener_restart_recovery`。

此外 `capacity_continuity` 仅在 `carrier-capacity-selection.md` 规定的 secondary-only 特例下允许 `test_required`；没有任何证据证明至少 10240 raw bytes 时必须 `unmatched`。

## 2. 认证闭包

固定精确 credential/client 类型，追踪 authorization/consent、code exchange、
token、refresh、introspection 和 API call。逐字段区分：

- 官方必需字段；
- 条件必需字段及省略条件；
- 同一次创建、下载或 reveal 共同取得的字段；
- 可由根凭证和官方 API 稳定派生的 token、账户与资源 ID。

证明 Listener 和 Agent/Connector 使用零个或同一个 credential set，均能构造官方
endpoint 接受的完整认证请求。证明 token provenance、签发 client、refresh client
和目标 API scope 相容。任何 client 类型、条件字段、token 来源或 refresh 链路未知，
`authentication_closure` 必须为 `unknown` 或 `unmatched`。

**scope 模式是 `authentication_closure` 的强制检查项**：`auth.scope_mode=required`
（默认）时，每个 operation 的官方 OR 语义 `required_scopes` 必须与
`effective(auth.scopes)` 有交集；向下闭包只使用有官方证据、无环的层级边。
`auth.scope_mode=not_applicable` 在当前官方认证文档与 operation 契约通过多项直接事实
共同证明该 API 家族采用非 scope 的 key/session-key 授权时成立；允许受控推理，但必须
在平台级 reason 中记录 `inference_basis`，并要求平台级 reason/evidence、operation 级
声明/evidence 闭合且所有 scope 数组为空。仅未找到文档、单独的权限说明或单独的 API
key/PAT 名称不证明不适用；存在合理替代解释时保持 unknown。
任一模式校验失败则 `authentication_closure=unmatched`；Validator 非零禁止发布。

`api_info.json.credential_model` 必须记录：

- `credential_set_count`，仅允许 `0` 或 `1`；
- `credential_type`；
- `operator_supplied_fields`；
- `operator_input_count`；
- `operator_acquisition_action_count`；
- `operator_acquisition_groups`，列出一次动作共同取得的字段；
- `runtime_derived_fields`，每项包含 discovery operation、确定性选择规则，以及
  零结果、单结果、多结果、权限不足、缓存、刷新和重启处理；
- Listener 与 Agent 的 token/API 请求字段；
- refresh、撤销和认证失败响应。

不能为了减少输入框删除同一 credential bundle 中目标 flow 必需或条件必需的字段。

## 3. API 契约与可见性

对每个状态转换实际使用的 operation，使用官方文档、官方 OpenAPI、官方 SDK 类型或
官方示例确认：

- method、path、base URL 和 API version；
- header、path/query 参数、content type 和 body schema；
- 必需、条件必需、可写和只读字段；
- 所有成功状态码、真实 response nesting 和后续代码消费字段；
- 影响控制流的平台错误、429/5xx retry 语义；
- 权限、scope、资源归属和 plain HTTP 可实现性。

其中权限/scope 项必须与 `auth.scope_mode` 一致：`required` 使用官方授权矩阵并验证
闭包覆盖；`not_applicable` 使用直接官方无-scope 事实及记录完整的受控推理。缺证据、
存在合理替代解释或模式冲突时 `api_contract_closure` 不得为 `matched`。

分别建模 `write_accepted` 和 `discovery_visible`。对
`create → list/search/discovery → get/verify` 链记录：

- 按返回 ID 直接读取是否立即可用；
- list/search/index 是否最终一致；
- 创建者是否自动可读；
- 排序位置；
- 可见性观察面、退避、总等待预算和超时恢复；
- create timeout 后以 logical `msg_id` 收敛重复创建。

官方未保证强一致时不得默认立即可见，也不得仅因此判定不可行。若存在 direct-get、
有界退避、严格 outstanding 上限、当前会话 dedupe 和 visibility-timeout 测试，则
标记为 `test_required`。

## 4. 分页

对每个 list/search/poll/batch operation 独立确认：

- page/limit/count/offset 的类型、必填性、默认值、官方最小值、最大值和边界包含性；
- 合法请求值；不能因为只想读一条就猜测 `page_size=1`；
- 下一页请求字段、响应 cursor/token/`has_more`/total 字段和终止条件；
- 排序、快照、cursor 过期、新增、删除和重复项语义；
- stable-ID 去重、当前进程 checkpoint、单轮页数/时间预算和下轮续读。

除非存在覆盖所有可达状态的单页证明，否则必须实现完整翻页。缺少必需参数合法范围
或越页终止语义是硬阻断；仅缺少 cursor 并发/失效语义时，可在 scope 严格有界并
采用从头扫描、stable-ID 去重和故障测试的条件下标记 `test_required`。

## 5. ACK 与 Listener 生命周期状态

物理 ACK 必须发生在 envelope/chunk 校验、重组、上层交付和当前 Listener 进程内 delivery record 写入
之后。优先确认 delete/update/mark 后可达的观察终态：

- GET 为 404 或平台 deleted error；
- GET 为 200 且返回 tombstone/deleted 字段；
- list 为 200 且目标不再出现。

只声明官网证实的终态集合，未知终态保持 unknown。记录 ACK 重试幂等性、删除权限、
重复 ACK、失败进入本次进程内 `cleanup_queue`、稳定 `msg_id` 去重和本次 Listener 生命周期内的 delivered 判定。
完整 chunk set 未交付前不得整组删除。

物理 ACK 不可用、存在时限或重试耗尽时，允许本次进程内逻辑 ACK，但必须同时满足：

- `inbox_physical` 与 `delivered` 在当前进程内记录 stable resource ID 和逻辑 `msg_id`；
- Listener 重启后不承诺恢复内存 delivery/ACK，但仍在运行的 Agent 以相同 Watermark/AgentID 持续 poll；
- polling 通过时间窗口、Watermark、AgentID 或 rotation 保持有界；
- 残留数量/字节有明确上限、告警和轮换策略；
- 仍优先尝试安全物理清除，且绝不扩大删除范围。

## 6. 容量与连续性

完整执行 `carrier-capacity-selection.md`。从所有 metadata 字段、正文/media/blob surface、请求体、数组、批大小、资源、速率和上传层限制中选择真实瓶颈。列表只需发现 stable ID 与 routing metadata，payload 可由 bounded direct-get/download 读取。必须先淘汰 `safe_raw_payload_bytes < 10240` 的候选，再在其余硬条件满足的候选中最大化安全原始容量；不得因为小字段 list-visible 或更易实现而选择它。
安全 raw chunk 必须显式计算：

```text
effective_limit
- fixed serializer/envelope overhead
- variable metadata overhead
- safety margin
→ available Base64 bytes
→ 最大 raw bytes，满足 4 * ceil(raw_bytes / 3) <= available Base64 bytes
```

不得硬编码任意小分片。若使用 resumable/session upload，另行确认 initiation、session
URI、transport chunk alignment/min/max、offset/range、progress/status probe、
finalize、retry、expiry；不得与应用层 envelope chunk 混为一层。

官方未声明精确上限时，官方或非官方可复核的成功大小按 lower bound 记录。例如证据证明支持 100 MiB 单文件，就至少形成 100 MiB 候选下界，不能因“最大值未知”退回 90 字节 metadata。secondary-only 证据不得冒充精确上限或 `proven_feasible`，必须生成有界真实平台 create/upload→direct-get/download→SHA-256→cleanup 义务。

记录 rate limit、`Retry-After`、high/low watermark、TTL、rotation/compaction、
按 AgentID 隔离的残留 cleanup，证明长期运行不会无界积累。

## 7. 身份、隔离、断连重上线和清理

直接使用真实 Adaptix `agent_id` 作为逻辑 session identity；平台 resource ID、
carrier ID 仅是物理标识；Listener Watermark 与真实 AgentID 是协议身份。证明：

- Listener scope、Agent、direction 和 carrier 可稳定重新发现与验证；
- Agent 只能消费和 ACK 自己的下行消息；
- 共享容器过滤仍然有界且不会删除其他 Agent 或普通用户资源；
- marker、parent containment、Watermark、AgentID 和 envelope identity 相互校验；
- Listener 重启只丢弃进程内状态；Agent 依据 profile 与真实 AgentID 持续 poll，Listener 在下一次有效请求上恢复 Active；
- cursor 失效可回退扫描并通过稳定 ID 去重；
- removed agent 有 tombstone；
- cleanup 仅作用于带协议 marker、正确 parent、Watermark 和 AgentID 的资源；
- cleanup 失败时转为本次进程内逻辑 ACK，并证明残留与后续扫描成本有界；Agent 重启后的旧 AgentID 资源不由新 Agent 接管。

内存-only processed set、随机 connection ID、任意选择普通用户资源或无界全局扫描均
阻止匹配。

## 8. 产物交叉一致性

检查四个产物：

- `api_match.json.analysis.discovery` 中 APIs.guru 查询、官网时效性结论、`directory_status` 与唯一 `contract_source`；
- `api_match.json` 的全量平台资源抽象、全部已验证直接 `contains` 关系、全候选八能力评估、唯一 `topology_match`、候选角色映射和实际 Carrier 字段映射；
- `api_match.json.analysis` 固定的 API 家族/版本、官方对象或 endpoint 索引覆盖，以及所有排除项的非资源理由；
- `api_info.json` 的 transition、feasibility audit operation keys 与 API 证据；
- `api_info.json.selected_apis` 的实际 method/request/response/pagination/capacity；
- `communication_model.md` 中每个 transition 的 operation key；
- `auth_setup.md` 的人工字段和运行时派生字段；
- `api_info.auth.credential_use_contract` 与 `communication_model.md` 认证章节中的 token exchange、request injection、refresh、expiry/revocation、Listener/Agent use 是否一致。

`matched_current` 才允许 `contract_source=apis_guru`。`matched_stale`、`provider_not_found` 或 `mcp_unavailable` 必须使用官网契约；Guru 过时但下游仍引用旧 path/schema 时，`artifact_consistency` 必须为 `unmatched`。

`api_match.json` 中所有 operation key 必须有官方 API 证据；被选中映射和通信状态机实际使用的 operation key 还必须存在于 `api_info.json.selected_apis`。未参与选中拓扑的资源 operation 不得为了缩小 execution slice 而从资源图删除，也不要求复制进 `selected_apis`。`auth.required_fields`、credential model、
Listener UI 和 auth setup 不能把 runtime-derived 字段重新列为人工必填。
Envelope、Listener 生命周期状态、ACK 顺序、分页、容量、断连重上线和 cleanup 不得在 Markdown 中
退化。发现冲突时停止进入 codegen，并将 `artifact_consistency` 标记为
`unmatched`。

Schema 3.1 的 `api_match.json` 必须包含当前平台 API 版本的研究证据、全部一等资源抽象、全部已验证的直接 `contains` 关系、共享能力事实/候选引用、完整 strict audits 和 `topology_match`；运行时状态机仍只放在 `api_info.json`。审计必须检查 `binding_id` 是否表示真实语义 surface、候选是否为最小 payload/routing 闭包，以及是否出现任意字段幂集。资源目录覆盖不完整或能力事实被无依据复用时，`artifact_consistency` 必须为 `unmatched`。由 `validate_api_match.py` 重算两个算法，证明候选集合、事实引用、筛选结果及精确选中 mapping 未被后续阶段改写。
