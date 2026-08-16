# API2Channel 阶段交接契约

## 目录

1. 交接原则
2. 路径布局
3. 第一阶段产物
4. 第二阶段产物
5. 第三阶段产物
6. 读写权限矩阵
7. 门禁与回退

## 1. 交接原则

- 使用文件路径在隔离 agent 之间交接，不在 parent prompt 中复制文件正文。
- 每个文件只有一个阶段 owner。下游只读上游产物。
- 文件存在只代表“已写入”，不代表“已发布”或“已通过”。
- 以 stage 返回状态、结构校验和对应门禁共同判断是否可继续。
- 所有路径均位于单一 `<run_dir>`；不得写入 AdaptixC2 源码树。
- Pipeline 不解释专业内容，只核对路径、状态和门禁字段。

## 2. 路径布局

```text
<run_dir>/
├── api_match.json
├── api_info.json
├── communication_model.md
├── auth_setup.md
├── generated/
│   ├── listener/<listener_dir>/...
│   └── agent/
│       ├── ConnectorXxx.h
│       └── ConnectorXxx.cpp
├── test_adapter.py
├── adapter_freeze.json
└── compile_report.json
```

除非具体阶段 Skill 的固定工具需要 staging 文件，否则不得在根目录增加新的跨阶段交接文件。

## 3. 第一阶段产物

第一阶段 owner 为 `api2channel-model-gen`。

### `api_match.json`

定位：API 研究、全量资源图、全候选八能力评估与确定性拓扑选择归档；不是 Code Gen 或 Mocking 输入。

必须包含：

- schema 3.1、canonical identity、API version/base URLs 与 `analysis` 调研证据；
- 当前平台 API 版本的全部一等资源抽象，不得按选中拓扑裁剪；
- 每个资源的全部角色属性；无拓扑角色时使用空数组，同一资源允许多角色；
- Carrier 已证实的 create/list/get 与真实 `carrier_fields`，允许部分能力供算法判定；
- 只含 `contains`、但覆盖全部已验证直接包含关系的关系图，允许记录部分 capability；
- `assessment`：全部候选的八能力证据、紧凑评估、精确 `selected_candidate_id`、完整 strict audits 与 discrepancies；
- 唯一 `topology_match`：由第二个确定性算法从全部候选筛选后写入的选中拓扑、角色映射、实际 Carrier 字段映射和 blockers。

Matcher 从全量图中推导可建立拓扑的闭合子图，不得删除未使用或不完整的节点与边。消费者：Model Gen matcher/validator；Pipeline 只读取 topology 与 blockers。禁止交给 Code Gen 或 Mocking；第三阶段直接信任 Gate M 已发布身份，并只读取 `api_info.json` 与 `communication_model.md`。

### `api_info.json`

定位：面向生成代码与 mock 的机器可读运行时 API 契约。

必须包含：

- schema 1.6、平台、canonical `protocol`、`listener_name`、API version/base URLs；
- `protocol` 是跨阶段唯一命名源，必须满足 Model-Gen output contract；下游禁止再次缩写或规范化。模型首节的 `platform/protocol/listener_name` 标识表必须逐字复制这些值；
- 单一 credential model、operator fields、runtime-derived fields；
- token exchange、request injection、refresh、expiry/revocation 和 Listener/Agent 使用契约；
- 只含通信状态机实际使用 operation 的 consumer-driven execution slice；
- 每个 operation 的 request、success response、consumed fields、state effects、pagination、capacity 和控制流错误分类；`consumed_fields` 的每个字段必须显式声明 `in` 来源（`response`/`path`/`query`/`header`/`request`/`derived`），只有 `in: response` 允许 `data.*` 响应体指针，`in: path` 必须使用 operation path 中的 `{placeholder}` 且响应体不回显；
- scope 契约：`required` 模式保存每个 operation 的非空官方 OR 语义
  `required_scopes`；`not_applicable` 模式保存平台/operation 级直接官方证据、显式
  `scope_requirement=not_applicable` 与空 `required_scopes`；
- Carrier 字段绑定、候选/非候选两阶段分类；
- `carrier_contract.capacity_selection`：全部 topology/binding 容量候选、证据/下界、`minimum_safe_raw_bytes=10240`、唯一 selected binding、通过安全硬门禁后最大的 `selected_safe_raw_payload_bytes`；
- `framework_identity_contract`：Listener Watermark 的格式、合法来源与生命周期（已有框架注入，或首次 Create 安全生成→私有 customData 保存/恢复→Create/Edit 返回 `ListenerData.Watermark`）、Teamserver 到 `TransportProfile` 的传递和 Agent `listener_type` 消费边界；
- 当前 Listener 生命周期内的状态 contract，以及“Listener/服务器重启不改变运行中 Agent 的 Watermark/AgentID 身份，下一次 poll/heartbeat 自动恢复运行态；Agent 进程重启产生新 AgentID”的契约；禁止 generation/session 代次字段；
- API-shaped mock state、副作用、分页场景和所有 `test_required` test obligations。
- `temporal_contract`：每个时间字段的表示法/精确单位/时区/来源、跨单位转换、舍入/溢出、start/end 或 min/max 关系，以及 unit-conversion/valid-boundary/reversed-range Oracle cases；无时间字段时显式 not_applicable。
- `auth.scope_mode` 与模式对应字段：`required` 使用非空 `auth.scopes`、有证据且无环的
  hierarchy、`status=covered`；`not_applicable` 使用空 scopes/hierarchy、非空原因与
  直接官方证据、`status=not_applicable`；两者均要求 `uncovered_operations=[]` 且
  `validate_scope_coverage.py` 退出码为 `0`。
- 最终 feasibility 状态、tier、blockers，以及 Mocking 必须执行的 strict-audit status/test obligations；完整研究、候选和审计证据不复制到本文件。

Model Gen 内部由两个串行隔离 Agent 按字段 owner 更新同一组产物：Discovery 连续完成 API Acquisition 与 Resource Graph；Model 连续完成 Topology/Capability/Communication 与 Credential/Final Audit。Topology 子阶段在选中候选后创建该文件并写 selected runtime slice，Credential 子阶段写 auth 和最终精简 feasibility；API Acquisition 的研究与 bootstrap proof 留在 `api_match.json`。两个 Agent 只通过文件路径和精简 agent-result 交接，不新增跨阶段发布文件；回退按两-Agent owner 规则顺序重跑。

消费者：Code Gen、Mocking。

### `communication_model.md`

定位：面向工程人员和 Code Gen 的简体中文完整行为规范。

标题后的第一节必须是“已物化的平台拓扑”，并使用正文、表格和资源树描述实际平台对象；禁止用 JSON/YAML 拓扑块。后续按实际时序完整覆盖认证、Listener 创建、Agent 上线、heartbeat、task/result、双向文件传输、容量与分片、分页、候选分类、ACK、当前 Listener 生命周期状态、多 Agent、公平调度、错误预算、断连重上线、清理、转换/API 对照和测试义务。

消费者：Code Gen、Mocking。不得要求 Code Gen 读取 `api_match.json` 补充拓扑信息。

### `auth_setup.md`

定位：面向 operator/tester 的简体中文人工配置指南；不是运行时代码契约。

必须包含官方入口、当前可证实的 UI 步骤、权限/scopes、凭证申请与授权、需要人工输入的最小字段、自动派生字段、验证、刷新/撤销、安全存储和排错。若官方材料未固定 UI 标签，必须显式说明，禁止编造。

消费者：仅人工 operator。禁止交给 Code Gen 或 Mocking。

## 4. 第二阶段产物

第二阶段 owner 为 `api2channel-code-gen`。

```text
generated/listener/<listener_dir>/
generated/agent/ConnectorXxx.h
generated/agent/ConnectorXxx.cpp
```

Listener 目录包含 Code Gen Skill 规定的完整构建、元数据、UI 配置和实现文件。Connector 文件必须形成完整实现，不允许 TODO、空 helper 或固定返回值占位。

消费者：Mocking。第一阶段和 Pipeline 不修改这些文件。

## 5. 第三阶段产物

第三阶段 owner 为 `api2channel-mocking`。

### `test_adapter.py` 与 `adapter_freeze.json`

`test_adapter.py` 是第三阶段只依据 `api_info.json` 与 `communication_model.md` 构造的平台 Oracle；在创建和审计它之前不得读取 `generated/**`。`adapter_freeze.json` 只绑定这两个输入和 adapter 的 hash。

freeze 后默认只读。若独立证据唯一证明 adapter 自身缺陷且修复不削弱断言，第三阶段的 Oracle Evidence Repair owner 可修改 adapter、完整重审计并 evidence-backed replace freeze。证据、前后 adapter hash、旧 freeze hash、两个契约未变化结论及完整重验证计划必须嵌入 freeze，并由最终报告复制；其他阶段不得重冻结。

### `compile_report.json`

定位：最终机器可读验证报告。

必须至少包含：

- adapter freeze 身份与审计结果；
- Listener/Connector 编译结果；
- connector semantic contract；
- 每个功能与故障注入 variant 的结果和关键计数；
- 完整 e2e 结果；
- 仅针对生成代码的修复摘要；
- `oracle_repair_history`：每次解冻的独立证据、前后 hash、断言强度和完整重验证结论；
- `test_artifact_cleanup`：删除 staging、payload、Mock state、日志副本、缓存和临时证据的结果；
- 最终 `pass`/`fail` 与 blockers。

Mocking 可以修改第二阶段生成代码；仅 Oracle Evidence Repair 可按上述证据契约修改 adapter 和重冻结。不得修改两个第三阶段输入或 AdaptixC2 源码树。

## 6. 读写权限矩阵

| 文件 | Model Gen | Code Gen | Mocking | Pipeline |
|---|---|---|---|---|
| `api_match.json` | 读写 | 禁止读取 | 禁止读取 | 只读 topology/blockers |
| `api_info.json` | 读写 | 只读 | 只读 | 只读路径/门禁 |
| `communication_model.md` | 读写 | 只读 | 只读 | 只读路径/门禁 |
| `auth_setup.md` | 读写 | 禁止读取 | 禁止读取 | 只读路径 |
| `generated/**` | 禁止写入 | 初次生成 | 可修复 | 只读路径 |
| `test_adapter.py`、`adapter_freeze.json` | 禁止写入 | 禁止读取 | Phase A 创建；仅 Oracle Evidence Repair 可证据化改写/重冻结 | 只读路径/门禁 |
| `compile_report.json` | 禁止写入 | 禁止写入 | 读写 | 只读门禁字段 |

## 7. 门禁与回退

| 门禁 | 通过条件 | 失败 owner |
|---|---|---|
| Gate M | 四文件存在，`api_match.topology_match.topology` 非空、拓扑 validator=0、release identity validator=0、temporal contract validator=0、consumed-fields validator=0、scope coverage validator=0（`required` 模式闭包覆盖，或 `not_applicable` 模式官方证据闭合）、`api_info.feasibility.feasible=true` 且 tier 合法；selected Carrier safe raw ≥10240 且为全局硬门禁后最大容量 | Model Gen |
| Gate C | Listener 目录与两个 Connector 文件存在，Code Gen 返回 pass | Code Gen |
| Gate T | freeze、编译、AgentID/semantic、platform temporal Oracle、≥10240-byte capacity preflight、variants、完整 e2e、Oracle repair evidence history 与测试临时产物清理全部通过 | Mocking；若证实契约缺陷则回退对应上游 owner |

下游报告上游缺陷时，记录具体文件、字段或章节及失败证据，然后停止。不得由下游直接改写上游契约。
