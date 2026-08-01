# API2Chanel 阶段交接契约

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

第一阶段 owner 为 `api2chanel-model-gen`。

### `api_match.json`

定位：资源图与确定性拓扑选择专用文件；不是 Code Gen 或 Mocking 输入。

必须包含：

- schema 2.1 与平台名称；
- 当前平台 API 版本的全部一等资源抽象，不得按选中拓扑裁剪；
- 每个资源的全部角色属性；无拓扑角色时使用空数组，同一资源允许多角色；
- Carrier 已证实的 create/list/get 与真实 `carrier_fields`，允许部分能力供算法判定；
- 只含 `contains`、但覆盖全部已验证直接包含关系的关系图，允许记录部分 capability；
- 唯一 `topology_match`：选中拓扑、候选角色映射、实际 Carrier 字段映射和 blockers。

Matcher 从全量图中推导可建立拓扑的闭合子图，不得删除未使用或不完整的节点与边。消费者：Model Gen matcher/validator；Pipeline 只读取 topology 与 blockers；Mocking 只读并交叉核对模型使用的 topology/mapping 确实来自完整资源图。禁止交给 Code Gen，禁止让 Mocking 从中推导运行时 API、状态机或认证。

### `api_info.json`

定位：面向生成代码与 mock 的机器可读运行时 API 契约。

必须包含：

- schema、平台、canonical `protocol`、`listener_name`、API version/base URLs；
- APIs.guru MCP 查询结果、官网时效性复核、唯一 contract source、完整 operation/resource index 和候选 operation 详细契约；
- 单一 credential model、operator fields、runtime-derived fields；
- token exchange、request injection、refresh、expiry/revocation 和 Listener/Agent 使用契约；
- 只含通信状态机实际使用 operation 的 consumer-driven execution slice；
- 每个 operation 的 request、success response、consumed fields、state effects、pagination、capacity 和控制流错误分类；
- Carrier 字段绑定、候选/非候选两阶段分类；
- 九类 durable state contract；
- API-shaped mock state、副作用、分页场景和所有 `test_required` test obligations。
- API 发现、官方来源、bootstrap proof 与最终 feasibility/strict audits。

Model Gen 内部由 API Acquisition 创建该文件，Topology Model 写 selected runtime slice，Credential Analysis 写 auth、bootstrap 和最终 feasibility；这些是同一共享上下文中的受控更新，不是跨阶段新增交接文件。

消费者：Code Gen、Mocking。

### `communication_model.md`

定位：面向工程人员和 Code Gen 的简体中文完整行为规范。

标题后的第一节必须是“已物化的平台拓扑”，并使用正文、表格和资源树描述实际平台对象；禁止用 JSON/YAML 拓扑块。后续按实际时序完整覆盖认证、Listener 创建、Agent 上线、heartbeat、task/result、双向文件传输、容量与分片、分页、候选分类、ACK、九类持久状态、多 Agent、公平调度、错误预算、恢复、清理、转换/API 对照和测试义务。

消费者：Code Gen、Mocking。不得要求 Code Gen 读取 `api_match.json` 补充拓扑信息。

### `auth_setup.md`

定位：面向 operator/tester 的简体中文人工配置指南；不是运行时代码契约。

必须包含官方入口、当前可证实的 UI 步骤、权限/scopes、凭证申请与授权、需要人工输入的最小字段、自动派生字段、验证、刷新/撤销、安全存储和排错。若官方材料未固定 UI 标签，必须显式说明，禁止编造。

消费者：人工 operator、Mocking 可选。禁止交给 Code Gen。

## 4. 第二阶段产物

第二阶段 owner 为 `api2chanel-code-gen`。

```text
generated/listener/<listener_dir>/
generated/agent/ConnectorXxx.h
generated/agent/ConnectorXxx.cpp
```

Listener 目录包含 Code Gen Skill 规定的完整构建、元数据、UI 配置和实现文件。Connector 文件必须形成完整实现，不允许 TODO、空 helper 或固定返回值占位。

消费者：Mocking。第一阶段和 Pipeline 不修改这些文件。

## 5. 第三阶段产物

第三阶段 owner 为 `api2chanel-mocking`。

### `test_adapter.py` 与 `adapter_freeze.json`

`test_adapter.py` 是第三阶段只依据第一阶段契约构造的平台 Oracle；在创建和审计它之前不得读取 `generated/**`。`adapter_freeze.json` 绑定四个第一阶段产物和 adapter 的 hash。freeze 后两者均只读，generated-code repair 不得改写或重新冻结。

### `compile_report.json`

定位：最终机器可读验证报告。

必须至少包含：

- adapter freeze 身份与审计结果；
- Listener/Connector 编译结果；
- connector semantic contract；
- 每个功能与故障注入 variant 的结果和关键计数；
- 完整 e2e 结果；
- 仅针对生成代码的修复摘要；
- 最终 `pass`/`fail` 与 blockers。

Mocking 可以修改第二阶段生成代码，但不得修改第一阶段四个产物、冻结 adapter 或 AdaptixC2 源码树。

## 6. 读写权限矩阵

| 文件 | Model Gen | Code Gen | Mocking | Pipeline |
|---|---|---|---|---|
| `api_match.json` | 读写 | 禁止读取 | 只读 topology/mapping 交叉核对 | 只读 topology/blockers |
| `api_info.json` | 读写 | 只读 | 只读 | 只读路径/门禁 |
| `communication_model.md` | 读写 | 只读 | 只读 | 只读路径/门禁 |
| `auth_setup.md` | 读写 | 禁止读取 | 可选只读 | 只读路径 |
| `generated/**` | 禁止写入 | 初次生成 | 可修复 | 只读路径 |
| `test_adapter.py`、`adapter_freeze.json` | 禁止写入 | 禁止读取 | Phase A 创建，freeze 后只读 | 只读路径/门禁 |
| `compile_report.json` | 禁止写入 | 禁止写入 | 读写 | 只读门禁字段 |

## 7. 门禁与回退

| 门禁 | 通过条件 | 失败 owner |
|---|---|---|
| Gate M | 四文件存在，`api_match.topology_match.topology` 非空、拓扑 validator=0、`api_info.feasibility.feasible=true` 且 tier 合法 | Model Gen |
| Gate C | Listener 目录与两个 Connector 文件存在，Code Gen 返回 pass | Code Gen |
| Gate T | freeze、编译、semantic、variants、完整 e2e 全部通过 | Mocking；若证实契约缺陷则回退对应上游 owner |

下游报告上游缺陷时，记录具体文件、字段或章节及失败证据，然后停止。不得由下游直接改写上游契约。
