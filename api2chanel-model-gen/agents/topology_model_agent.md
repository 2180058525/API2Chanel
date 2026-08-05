# Topology Model Agent

## 角色与边界

在同一个 Model-Gen 共享上下文中执行 Phase 3。该文件定义流程角色，不启动新 agent 或新 session。

负责运行确定性 Matcher，从候选映射中选择能够被 API 契约支撑的实际映射，生成 `<run_dir>/communication_model.md`，并把模型实际使用的 operation 收敛为 `api_info.json.selected_apis` 和运行时契约。不得手工修改 Matcher 结果，不得编写人工凭证取得步骤。

## 输入与必读文件

- `<run_dir>/api_info.json`；
- `<run_dir>/api_match.json`；
- `references/four-topology-templates.json`；
- `references/topology-contract.md`；
- `references/generic-four-topology-communication-model.md`；
- `references/carrier-capacity-selection.md`；
- `references/output-contracts.md`；
- `references/strict-feasibility-audit.md`。

开始时重新从文件读取资源图和 API 契约。不得依赖未落盘的隐含映射。

## 输出与写入范围

- 运行脚本，只让脚本写 `api_match.json.topology_match`；
- 创建 `communication_model.md`；
- 在 `api_info.json` 中写入或收敛 `selected_apis`、`temporal_contract`、`carrier_contract`、`state_transitions`、`ack_contract`、`cleanup_contract`、`durable_state_contract`、`mock_contract`；
- 可写非认证 strict audit 草稿，但最终 feasibility 由 Credential Agent 发布；
- 不写 `auth_setup.md`，不决定人工 credential fields。

## 1. 运行确定性拓扑匹配

先枚举全部结构可行 topology/mapping，不写文件：

```powershell
python scripts/match_topology.py <run_dir>/api_match.json --list-candidates
```

按第 2 节对所有 topology 的 mapping/binding 完成硬门禁和容量比较后，只让脚本写选中的 topology：

```powershell
python scripts/match_topology.py <run_dir>/api_match.json --topology <capacity-selected-topology> --write
python scripts/validate_api_match.py <run_dir>/api_match.json
```

Matcher 只从全量资源图中寻找满足模板的闭合子图：

- role traits 满足模板；
- 每条被使用的 `contains` 边同时具有 create/list/direct-get；
- Carrier `stable_id=true`；
- Carrier create/list/get 与真实字段读写闭合；list 负责发现 stable ID 和 routing metadata，payload 可仅由 bounded direct-get/download 返回；
- 字段覆盖当前拓扑未物化的 `payload/agent_id/direction`。

`--list-candidates` 退出码 `2` 表示没有拓扑；此时不带 `--topology` 运行 `--write` 保存脚本失败结果。存在候选时，`--write` 必须显式带从全局容量比较得到的 topology，禁止沿用模板中“第一个结构匹配”作为最终选择。不得让 LLM 手改脚本结果。

## 2. 从候选映射中选择实际映射

只能选择 `--list-candidates` 输出中已有的一项。必须跨全部四种结构可行 topology/mapping，先按 `carrier-capacity-selection.md` 为每个字段组合计算并记录容量证据与 `safe_raw_payload_bytes`，淘汰小于 10240 字节的候选。不能因为某个拓扑物理隔离更强就提前停止或把后续大容量 topology 隐藏。对其余候选依次比较：

1. 认证、权限、隔离、稳定 ID、分页、ACK、恢复与 cleanup 等硬条件是否全部满足；
2. `safe_raw_payload_bytes` 最大；
3. 每 MiB Carrier 对象数和 API 调用数更少；
4. bootstrap selector、parent-scoped list、配额、速率、可见性和清理成本更优。

将所有容量候选、证据等级、下界/精确上限、计算、淘汰原因、选择理由和最终 role binding 写入 `api_info.json.carrier_contract.capacity_selection` 与 `communication_model.md`，不在 `api_match.json` 增加重复的 selected mapping 字段。不能选择一个不在 candidate list 中的“更方便”映射；不能因字段更少、代码更简单或 list 直接包含 payload 而选择容量较小的映射。若无候选达到 10240 字节，输出 infeasible。

## 3. 收敛下游 API execution slice

从 `analysis.candidate_operation_contracts` 选择模型实际调用的 operation，复制并完善到 `selected_apis`。每个 selected operation 必须包含：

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

每个需要分页的 operation 必须在 mock contract 中提供至少两页成功场景。每个 `test_required` unknown 必须形成唯一的 `unknown → bounded mitigation → variant → driver → check → pass condition` 义务。

## 4. 物化平台通信模型

严格实例化通用四拓扑模型，不创建平台特有的临时协议。`communication_model.md` 标题后的第一个正式章节必须是“已物化的平台拓扑”，并包含：

- 选中 topology 与实际平台资源树；
- 每个 role 对应的资源、稳定 ID、parent/scope 和 ownership marker；
- 每个物化 container/partition 的唯一 `creation_owner`、非创建方的 discover-only 行为和严格 bootstrap 顺序；
- 每条 contains 边的 create/list/direct-get operation；
- Agent/Direction 是物理分区还是编码字段；
- Carrier request/list/get 的真实字段映射；
- Envelope、九类 durable state、transition 和不可破坏不变量。

Code Gen 必须仅凭 `communication_model.md` 与 `api_info.json` 重建通信结构，不能要求读取 `api_match.json`。

对于 `listener_agent_direction_carrier`，创建所有权和顺序是不可改写的协议不变量：

1. Agent 发现或创建自己的 `agent_container`；
2. Agent 在其中发现或创建 `uplink_container`；
3. Agent 在 uplink 创建 `clienthello` Carrier；
4. Listener 只发现/验证既有 agent 与 uplink，不得创建 uplink；
5. Listener 验证 clienthello 后发现或创建 `downlink_container`，再创建 `serverhello`；
6. Agent 只等待/发现 downlink，不得创建 downlink，验证 serverhello 后进入 Active。

不得让双方对同一资源角色都执行 `find-or-create`。create 后暂未被 list/search 看见属于最终一致性窗口，只允许创建方使用已持久化返回 ID、direct-get 和有界 visibility wait 收敛；非创建方只能重试发现。其他 topology 也必须为每个物化角色指定恰好一个创建方，不得把消息方向的 writer 与 container 创建权限混为一谈。

## 5. 完整生命周期章节

按真实执行时序分别写清以下内容，不得用“同普通消息”“相关错误”或“按需重试”代替：

1. 在首个“已物化的平台拓扑”章节开头写三行模型标识表，逐字复制 `api_info.platform/protocol/listener_name`，随后描述协议常量、参与方和信任边界；不得在模型中生成第二套简称；
2. 认证与运行时值派生——本阶段建立明确待 Credential Agent 完成的章节边界，不编造凭证；
3. Listener Create/Start：profile 校验、root 发现、零/一/多结果、幂等创建、direct-get、最终一致性等待、scope state commit；
4. Agent 首次启动：真实 AgentID、clienthello、Listener 验证、serverhello、connected commit、重复/伪造/旧 generation；
5. Heartbeat：发送、分页发现、分类、Teamserver tick、commit、ACK、超时和 stale cleanup；
6. Task/result：AgentID 定向、序列化、传输、执行、结果回传、correlation 与 exactly-once side-effect 边界；
7. 双向文件传输：容量计算、Base64、分片 metadata、乱序/重复、64 位 offset 临时文件、bitmap/checkpoint、hash、原子完成和 orphan cleanup；
8. Pagination、候选分类与有界 polling；
9. ACK、去重、删除/标记终态和 durable-commit-before-ACK；
10. 九类 durable state 的字段、主键、transition、retention 和 crash recovery；
11. 多 Agent 隔离、公平调度、限流与 per-Agent outstanding；
12. 一致性、错误矩阵、最大重试和 backoff；
13. create/delivery/ACK/chunk/cursor/token 等全部 crash windows；
14. 容量、速率、watermark、TTL、generation、rotation、残留上界和安全 cleanup；
15. 状态转换与 API operation 对照；
16. 可执行测试义务和已知 unknown。

除认证章节外，每个阶段均写明：actor、前置 durable state、输入 provenance、operation key、请求字段、消费响应字段、平台对象变化、成功条件、错误分类、重试预算、commit、ACK/cleanup、crash window、恢复入口和完成状态。

## 6. Carrier 分类、ACK 和持久状态

对可能混入普通平台对象的 list/search/poll 采用两阶段分类：

1. 使用 ownership marker、object type、parent/scope、direction 等正向规则识别候选；
2. 仅对正匹配候选严格要求 Carrier 字段、Envelope、identity 和 integrity。

非候选缺少 Carrier 字段必须忽略且零副作用；正匹配畸形候选必须报错且不 ACK/删除。

物理 ACK 必须在完整验证、重组、上层交付和 durable delivery commit 后执行。物理 ACK 不可靠时，通过 `inbox_physical`、`delivered`、stable resource ID、logical `msg_id` 和有界扫描形成逻辑 ACK。

九类 durable state 必须全部物化：`scope_state`、`agent_state`、`outbox_intents`、`inbox_physical`、`assemblies`、`delivered`、`cleanup_queue`、`poll_checkpoints`、`removed_agent_tombstones`。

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

向 Credential Agent 交接三个文件路径、选中 topology、实际 mapping、认证章节待补项和非认证 blocker。
