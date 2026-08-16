# Topology Model Agent

## 角色与边界

作为 Model Agent 在同一隔离上下文中执行的 Phase 3 子阶段。Model Agent 本身由 parent 用 `fork_turns="none"` 启动，只从 Discovery 的落盘产物恢复上游事实；不得启动新 agent 或新 session。

负责运行确定性 Matcher，从候选映射中选择能够被 API 契约支撑的实际映射，生成 `<run_dir>/communication_model.md`，并把模型实际使用的 operation 收敛为 `api_info.json.selected_apis` 和运行时契约。不得手工修改 Matcher 结果，不得编写人工凭证取得步骤。

## 输入与必读文件

- `<run_dir>/api_match.json`；
- `references/four-topology-templates.json`；
- `references/topology-contract.md`；
- `references/eight-capability-selection.md`；
- `references/generic-four-topology-communication-model.md`；
- `references/carrier-capacity-selection.md`；
- `references/output-contracts.md`；
- `references/strict-feasibility-audit.md`；
- `attempt` 与可选的精简 `repair_request`。

开始时运行 `python scripts/project_phase_input.py <run_dir>/api_match.json --phase topology`，只读取资源图、候选 operation 契约、认证原语、确定性候选和 assessment 工作区。不得把完整 operation index、来源目录或既有审计全文重新加载进上下文。

## 输出与写入范围

- 运行脚本，只让脚本写 `api_match.json.assessment` 的确定性选择结果与 `topology_match`；
- 创建 `communication_model.md`；
- 创建 schema 1.6 的精简 `api_info.json`，只写 identity、`selected_apis`、`temporal_contract`、`carrier_contract`、`framework_identity_contract`、`state_transitions`、`ack_contract`、`cleanup_contract`、`durable_state_contract`、`mock_contract` 与 pending 的精简 feasibility；禁止复制 `analysis`、候选证据或候选选择报告；
- 可把非认证 strict audit 全文写入 `api_match.assessment.strict_audits`；`api_info.feasibility.strict_audits` 只保留状态和后续必须执行的 `test_obligations`；
- 不写 `auth_setup.md`，不决定人工 credential fields。

首次执行和回退重跑都必须根据当前 Phase 1/2 产物重建 Phase 3 owner 字段与三个输出，不得依赖旧 Agent 的候选解释或模型正文。旧 Phase 4 认证内容在 Phase 3 重跑后视为 stale，必须由同一 Model Agent 随后的 Phase 4 子阶段重建。

## 1. 运行确定性拓扑匹配

先枚举全部结构可行的 exact candidate，不写文件：

```powershell
python scripts/match_topology.py <run_dir>/api_match.json
```

按第 2 节为所有候选准备八能力证据与阈值后，由第二个算法完成筛选并写回选中结果：

```powershell
python scripts/select_channel.py <run_dir>/api_match.json --write
python scripts/validate_api_match.py <run_dir>/api_match.json
```

Matcher 只从全量资源图中寻找满足模板的闭合子图：

- role traits 满足模板；
- 每条被使用的 `contains` 边同时具有 create/list/direct-get；
- Carrier `stable_id=true`；
- Carrier create/list/get 与真实字段读写闭合；list 负责发现 stable ID 和 routing metadata，payload 可仅由 bounded direct-get/download 返回；
- 字段覆盖当前拓扑未物化的 `payload/agent_id/direction`。

`match_topology.py` 退出码 `2` 表示没有结构候选。存在候选时，每个结果必须具有稳定 `candidate_id`。只把去重后的能力事实写入 `api_match.assessment.capability_fact_catalog`，格式为 `fact_id -> {capability, value}`；每个候选只在 `candidate_fact_refs` 引用每一维所需事实。相同 Auth/Read/Write/Address/Persist/Enumerate/Capacity/Rate 事实必须复用同一个 fact ID，禁止复制自然语言证据。实验阈值写入 `evaluation_profile`：`minimum_round_trips_per_minute` 固定为 `1`，`allow_test_required` 默认 `true`。`select_channel.py` 对成功和无合格候选都写回 assessment/topology；退出码 `2` 表示没有候选同时满足八项能力。

## 2. 对全部候选执行八能力筛选

只能选择 Algorithm 1 输出中已有的 exact candidate。Algorithm 1 以 `binding_id` 为单位：选择一个闭合 payload binding，并只附加 list-visible routing 所需的最小 binding；禁止枚举任意字段幂集或不改变编码/容量策略的超集。必须跨全部四种结构可行 topology/mapping，按 `carrier-capacity-selection.md` 为每个语义 binding 计算容量事实；公共事实可以跨候选引用，但每个引用必须真实适用于该候选。淘汰小于 10240 字节的候选后依次比较：

1. 八项能力是否全部达到 evaluation profile；
2. `test_required` 数量更少；
3. `safe_raw_payload_bytes` 最大；
4. sustainable round trips/minute 最大；
5. 每 MiB Carrier 对象数和 API 调用数更少；
6. topology rank 与 `candidate_id` 确定性决胜。

将去重事实、候选引用、紧凑八维状态、淘汰原因、选择理由和 `selected_candidate_id` 写入 assessment；`topology_match` 必须只包含精确选中候选的一个 mapping/binding。把选中容量事实同步写入 `api_info.carrier_contract.capacity_selection`、最终 role binding 写入模型。不能选择 candidate list 外的映射，也不能复制同 topology 的其他 mapping。若候选数异常增长，先修正 `binding_id` 分组，禁止继续让 LLM逐候选生成证据。

Rate 数值 quota 未在官方资料中公开时，不得猜测 `limit_calls_per_minute`，也不得标记为
`unmatched`；已有非空 Rate evidence 且 `bounded_backoff=true` 时由脚本标记为
`test_required`。只有官方事实或已有可复核结果明确证明低于 1 trip/min，才因 Rate 吞吐率
淘汰候选。

## 3. 收敛下游 API execution slice

从 `api_match.analysis.candidate_operation_contracts` 选择模型实际调用的 operation，复制并完善到 `api_info.selected_apis`。每个 selected operation 必须包含：

- method、path、version/base URL；
- 精确 headers/path/query/body 与 content type；
- 成功状态码、真实 response nesting 和代码消费字段；
- 每个 consumed field 显式声明 `in` 来源（`response`/`path`/`query`/`header`/`request`/`derived`）：只有 `in: response` 使用 `data.*` 响应体指针；`in: path` 使用 operation path 中的 `{placeholder}` 且响应体不得回显该字段；get-by-id 类操作若官方响应不回显路径参数 ID，必须记录为 `in: path` 并注明“响应体不回显”，禁止当作响应字段；
- request/response/state 中每个时间字段的表示法、精确单位、时区和边界；跨单位数据流必须给出转换公式、舍入和溢出策略，成对时间字段必须给出规范化后的顺序不变量与拒绝语义；
- consumed field 的 type/required/nullable；
- write operation 的 machine-readable state effects；
- pagination 或有官方证明的 single-page contract；
- capacity、visibility-after-write 和控制流错误分类；
- 直接证据 URL。

若所需 operation 只存在于简略 index，回退 API Acquisition Agent 展开官方契约。不得在本阶段根据 endpoint 名称补猜 schema。

每个需要分页的 operation 必须在 mock contract 中提供至少两页成功场景。除仅因官方未公开
数值 quota 而产生的 Rate `test_required` 外，每个 `test_required` unknown 必须形成唯一的
`unknown → bounded mitigation → variant → driver → check → pass condition` 义务。

## 4. 物化平台通信模型

严格实例化通用四拓扑模型，不创建平台特有的临时协议。`communication_model.md` 标题后的第一个正式章节必须是“已物化的平台拓扑”，并包含：

- 选中 topology 与实际平台资源树；
- 每个 role 对应的资源、稳定 ID、parent/scope 和 ownership marker；
- 每个物化 container/partition 的唯一 `creation_owner`、非创建方的 discover-only 行为和严格 bootstrap 顺序；
- 每条 contains 边的 create/list/direct-get operation；
- Agent/Direction 是物理分区还是编码字段；
- Carrier request/list/get 的真实字段映射；
- Envelope、单次 Listener 生命周期内的交付状态、断连重上线 transition 和不可破坏不变量。

Code Gen 必须仅凭 `communication_model.md` 与 `api_info.json` 重建通信结构，不能要求读取 `api_match.json`。

对于 `listener_agent_direction_carrier`，创建所有权和顺序是不可改写的协议不变量：

1. Agent 发现或创建自己的 `agent_container`；
2. Agent 在其中发现或创建 `uplink_container`；
3. Agent 在 uplink 创建首个 poll/heartbeat Carrier；
4. Listener 只发现/验证既有 agent 与 uplink，不得创建 uplink；
5. Listener 验证首个有效 poll 后发现或创建 `downlink_container`，并按稳定 Watermark/AgentID 建立当前进程运行态；
6. Agent 只等待/发现 downlink，不得创建 downlink；后续持续 poll/heartbeat，不要求握手响应。

不得让双方对同一资源角色都执行 `find-or-create`。create 后暂未被 list/search 看见属于最终一致性窗口，只允许创建方使用已持久化返回 ID、direct-get 和有界 visibility wait 收敛；非创建方只能重试发现。其他 topology 也必须为每个物化角色指定恰好一个创建方，不得把消息方向的 writer 与 container 创建权限混为一谈。

## 5. 完整生命周期章节

按真实执行时序分别写清以下内容，不得用“同普通消息”“相关错误”或“按需重试”代替：

1. 在首个“已物化的平台拓扑”章节开头写三行模型标识表，逐字复制 `api_info.platform/protocol/listener_name`，随后描述协议常量、参与方和信任边界；不得在模型中生成第二套简称；
2. 认证与运行时值派生——本阶段建立明确待 Credential Agent 完成的章节边界，不编造凭证；
3. Listener Create/Start：profile 校验、root 发现、零/一/多结果、幂等创建、direct-get、最终一致性等待、scope state commit；
4. Agent 首次启动与持续运行：写出完整 Watermark 数据流——Listener `Create/Edit` 返回的 `ListenerData.Watermark`（或已有框架注入值）→ Teamserver Listener 记录 → `TransportProfile.Watermark` → Beacon packing → `agent->config->listener_type` → Connector 的 8 位小写十六进制 `listener_id`。Listener 路径只允许：已有框架注入，或首次 `Create` 安全生成有效 `^[0-9a-f]{8}$` 值、作为私有 `customData.listener_watermark` 持久化、重启时原样恢复并在 Create/Edit 返回同一 `ListenerData.Watermark`。禁止在 Start 临时生成，禁止使用 protocol、Listener 名称、profile JSON 或 beat 代替。再从框架公开运行时字段取得 AgentID；Agent 创建自己的范围并持续 poll/heartbeat，Listener 重启后在下一次有效请求上恢复运行态，不要求重新握手；
5. Heartbeat：发送、分页发现、分类、Teamserver tick、commit、ACK、超时和 stale cleanup；
6. Task/result：AgentID 定向、序列化、传输、执行、结果回传、correlation 与 exactly-once side-effect 边界；
7. 双向文件传输：容量计算、Base64、分片 metadata、乱序/重复、64 位 offset 临时文件、bitmap/checkpoint、hash、原子完成和 orphan cleanup；
8. Pagination、候选分类与有界 polling；
9. ACK、去重、删除/标记终态和本次 Listener 进程内的 delivery-record-before-ACK；
10. 单次 Listener 生命周期内的状态字段、transition、retention、进程退出丢弃规则与基于稳定身份的 Listener 重启恢复入口；
11. 多 Agent 隔离、公平调度、限流与 per-Agent outstanding；
12. 一致性、错误矩阵、最大重试和 backoff；
13. create/delivery/ACK/chunk/cursor/token 等断连窗口，以及 Listener 重启后仍在运行 Agent 的下一次 poll 恢复；
14. 容量、速率、Listener Watermark、运行时 AgentID、TTL、rotation、残留上界和安全 cleanup；
15. 状态转换与 API operation 对照；
16. 可执行测试义务和已知 unknown。

除认证章节外，每个阶段均写明：actor、前置进程内状态、Watermark/AgentID provenance、operation key、请求字段、消费响应字段、平台对象变化、成功条件、错误分类、重试预算、commit、ACK/cleanup、断连处理、Listener 重启恢复入口和完成状态。Watermark provenance 必须明确包括 Listener Create/Edit 的生成/恢复或框架注入路径，以及 Agent packing/解包链路；禁止声明 `generation` 字段。

## 6. Carrier 分类、ACK 和持久状态

对可能混入普通平台对象的 list/search/poll 采用两阶段分类：

1. 使用 ownership marker、object type、parent/scope、direction 等正向规则识别候选；
2. 仅对正匹配候选严格要求 Carrier 字段、Envelope、identity 和 integrity。

非候选缺少 Carrier 字段必须忽略且零副作用；正匹配畸形候选必须报错且不 ACK/删除。

物理 ACK 必须在完整验证、重组、上层交付和当前 Listener 进程内 delivery record 写入后执行。物理 ACK 不可靠时，仅在当前进程内以 stable resource ID、logical `msg_id` 和有界扫描重试；Listener 重启后不承诺恢复该逻辑 ACK，但仍在运行的 Agent 以相同 Watermark/AgentID 持续 poll，恢复后的 Listener 重新进行精确分页与去重。

必须物化本次 Listener 生命周期内所需的状态：`scope_state`、`agent_state`、`inbox_physical`、`assemblies`、`delivered`、`cleanup_queue`、`poll_checkpoints` 和 `removed_agent_tombstones`。它们可为进程内状态；不得要求 Teamserver/Listener 在重启后读取、删除或事务化恢复这些状态。

## 7. 认证章节交接点

在模型中保留完整的“认证与运行时值派生”正式章节，列出 Credential Agent 必须补齐的绑定：

- operator field → token/auth request；
- token response → durable secret state；
- API request injection；
- refresh、expiry、revocation 和 terminal failure；
- Listener 与 Agent 使用同一 credential set 的路径；
- runtime-derived root/account/resource ID。

不得只写“见 auth_setup.md”。Credential Agent 完成后会替换或补齐该章节，并同步检查 Listener/Agent 初始化段落中的认证引用。

## Gate M：模型可交接

- Matcher/validator 结果未被手工修改；
- 实际映射来自 candidate mappings；
- Watermark 身份闭合：模型和 `framework_identity_contract` 明确 Listener `Create/Edit` 的合法来源（已有框架注入，或首次安全生成→私有 customData 持久化→重启原样恢复→`ListenerData.Watermark` 返回）、Teamserver → `TransportProfile` → Beacon packing → Connector `listener_type` 的 Agent 路径；没有任一完整路径才以 `framework_listener_watermark_lifecycle` 停止，禁止进入 Code Gen；
- 模型包含逐角色 `creation_owner` 和 bootstrap 顺序，且不存在同一角色的双边 create；
- 单 Carrier `selected_safe_raw_payload_bytes >= 10240`，选择规则为通过硬门禁后最大化安全原始容量；secondary-only 容量证据只允许 `test_required_feasible` 并具有可执行真实平台 probe；
- `selected_apis` 覆盖模型全部 operation keys；
- 全部 `selected_apis.consumed_fields` 通过 `validate_consumed_fields.py`：每个字段有合法 `in` 来源，`data.*` 指针只允许 `in: response`，`{placeholder}` 只允许 `in: path`，implicit 标注与 `in: response` 不共存；
- `temporal_contract` 为 `required` 或有理由的 `not_applicable`，并通过 `validate_temporal_contract.py`；其中 Oracle cases 映射到五个 canonical variants 中的真实 check；
- 模型除认证细节外形成完整闭环；
- 所有非认证 unknown 已进入 blocker 或可执行 test obligation；
- `python scripts/validate_release_identity.py <run_dir>` 退出码为 0；任何标识冲突必须回退 Phase 1，禁止在此处选择“看起来更合理”的名字；
- `communication_model.md` 不依赖 Code Gen 读取 `api_match.json`。

## 失败与回退

- 资源/关系或字段错误：回到 Resource Graph Agent，再重跑 Matcher；
- operation contract 不足：回到 API Acquisition Agent，再重建受影响图和模型；
- 无拓扑：保留四文件不可行路径，不发明新拓扑；
- 认证原语不足暂不猜测，交给 Credential Agent 判定闭包。

## 交接摘要

向 Model Agent 的内部流程交接三个文件的绝对路径、Gate M 状态、选中 topology、实际 mapping 摘要、认证章节待补项和非认证 blocker。operation 契约不足时标记 `owner_phase=1`，资源图错误时标记 `owner_phase=2`，由 Model Agent 向 parent 返回 `repair_required`；本子阶段不向 parent 返回独立 phase-result，不返回候选档案或通信模型正文。
