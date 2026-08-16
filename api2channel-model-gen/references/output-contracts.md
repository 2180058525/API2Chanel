# 第一阶段输出契约

## 目录

1. 通用规则
2. `api_match.json`
3. `api_info.json`
4. `communication_model.md`
5. `auth_setup.md`

## 1. 通用规则

- 第一阶段只发布四个文件，不创建额外交接文件。
- `api_match.json` 只负责资源图与拓扑选择，不保存 API 研究、运行时协议或可行性审计。
- `api_info.json` 保存机器可读 API、认证、状态、ACK、恢复、清理、证据与可行性契约。
- `communication_model.md` 保存面向工程实现的完整行为模型。
- `auth_setup.md` 只保存人工配置步骤。

### 1.1 规范标识（跨阶段唯一来源）

- `api_info.json.platform`、`protocol`、`listener_name` 是唯一规范标识；Phase 1 首次发布后，后续 Phase 只能逐字复制，禁止重新缩写、加分隔符、改变大小写或另起别名。确需修改时必须回退 Phase 1，并使全部下游产物失效。
- `protocol` 必须匹配 `^[a-z][a-z0-9]*$`，使用简洁稳定的平台名或通行简称；禁止包含 `adaptix`、`beacon`、`listener`、`connector`、`channel`、`c2`，无已证明的并行不兼容协议时禁止 `v1`、`v2` 等版本后缀。
- `listener_name` 必须匹配 `^Beacon[A-Za-z0-9]+$`。目录、metadata、profile、Connector factory 和 adapter 的 `PROTOCOL` 都只能从上述规范值派生，不得各自规范化。
- `communication_model.md` 标题后的第一节仍为“已物化的平台拓扑”，但该节开头必须先给出下列三行模型标识表；值与 `api_info.json` 逐字相等：

```markdown
| 字段 | 值 | 说明 |
|---|---|---|
| platform | `<api_info.platform>` | 规范值 |
| protocol | `<api_info.protocol>` | 规范值 |
| listener_name | `<api_info.listener_name>` | 规范值 |
```

- 发布前必须同时运行 `validate_api_match.py`、`validate_release_identity.py`、`validate_temporal_contract.py` 与 `validate_consumed_fields.py`；任一退出码非零都不得发布。
- 资源关系只允许 `contains`；`belongs_to`、Carrier、ACK、去重和 cleanup 都不是关系。
- 不使用 `source_id` 或 `source_ids`。资料直接保存在 `api_info.json.analysis.sources`。
- `api_info.json` 是受控的 living artifact：API Acquisition Agent 创建 evidence/catalog，Topology Model Agent 写 selected runtime slice，Credential Agent 写 auth、bootstrap 和最终 feasibility。
- `communication_model.md` 由 Topology Model Agent 创建，Credential Agent 只完成认证章节及其直接引用。

## 2. `api_match.json`

### 2.1 定位

该文件是平台资源抽象图和确定性拓扑匹配器的专用输入/输出文件，只保留：

1. 平台名称；
2. 当前平台 API 版本中全部一等资源的抽象与角色属性；
3. 全部已验证的直接 `contains` 关系及其已知能力；
4. 唯一的匹配结果 `topology_match`。

资源和关系的收录由平台 API 事实决定，不由选中拓扑决定。算法从完整图中推导可行拓扑子图；未被选中的节点和边继续保留。

不得写入 discovery、sources、认证、bootstrap、communication instance、state
transitions、capabilities、strict audits、feasibility、discrepancies 或其他运行时信息。

### 2.2 完整结构

```json
{
  "schema_version": "2.1",
  "platform": "feishu",
  "resource_inventory": [
    {
      "resource": "chat",
      "role_traits": ["scope"],
      "operations": ["send_message", "list_messages", "get_message"]
    },
    {
      "resource": "message",
      "role_traits": ["carrier"],
      "stable_id": true,
      "operations": ["send_message", "list_messages", "get_message"],
      "carrier_operations": {
        "create": ["send_message"],
        "list": ["list_messages"],
        "get": ["get_message"]
      },
      "carrier_fields": [
        {
          "path": "body.content.text",
          "logical_fields": ["payload", "agent_id", "direction"],
          "write_operations": ["send_message"],
          "read_operations": ["list_messages", "get_message"]
        }
      ]
    },
    {
      "resource": "user",
      "role_traits": [],
      "operations": ["list_users", "get_user"]
    }
  ],
  "relations": [
    {
      "from": "chat",
      "to": "message",
      "type": "contains",
      "operation_keys": ["send_message", "list_messages", "get_message"],
      "capabilities": ["create_child", "list_children", "direct_get"]
    }
  ],
  "topology_match": {
    "topology": "listener_carrier",
    "candidate_mappings": [
      {
        "listener_root": "chat",
        "carrier": "message",
        "carrier_field_mappings": [
          {
            "platform_field": "body.content.text",
            "logical_fields": ["agent_id", "direction", "payload"],
            "write_operations": ["send_message"],
            "read_operations": ["get_message", "list_messages"]
          }
        ]
      }
    ],
    "blockers": [],
    "generated_by": "deterministic_topology_matcher"
  }
}
```

### 2.3 资源节点

所有资源只允许以下字段：

| 字段 | 含义 |
|---|---|
| `resource` | 平台资源的规范名称 |
| `role_traits` | `scope`、`container`、`carrier` 中实际具备的全部属性；允许空数组和多角色 |
| `operations` | 当前资源在建图中已识别的 operation keys，而不只是选中拓扑使用的 operation |
| `stable_id` | Carrier 是否具有可稳定读取的 ID；只对 Carrier 必需，可以为 `false` |
| `carrier_operations` | Carrier 已证实的 create/list/get operation 分组；只对 Carrier 存在，各组允许为空 |
| `carrier_fields` | 实际承载内容的平台字段或 raw/media body；只对 Carrier 存在 |

`carrier_fields` 中每项直接保存实际映射：

- `path`：平台 request/response 中的真实字段路径；正文使用 `$request.media_body`、`$response.media_body` 或等价明确路径；
- `logical_fields`：该物理字段承载的 `payload`、`agent_id`、`direction`；
- `write_operations`：能够写该字段的 operation；
- `read_operations`：能够返回该字段或正文的 list/get/download operation。

同一逻辑内容的 request path 与 response path 不同时，分别记录 write-only 与 read-only
字段；未使用的一侧写空数组。Matcher 对字段组合做聚合闭包，不要求单个物理路径同时
可读可写，但每个字段至少被一个读或写 operation 使用。

不要把完整 OpenAPI schema、权限、容量、分页、删除、来源或认证事实复制到资源节点；这些内容属于 `api_info.json`。

当前不能参与四种拓扑的一等资源仍必须保留，并使用 `role_traits: []`。资源只要存在真实承载字段即可标记 `carrier`；create/list/get 闭包不完整时如实使用空数组，交给 Matcher 判定失败，不得删除该资源或伪造能力。

### 2.4 关系

`relations` 保存全部已经验证的直接包含关系，而不只是选中拓扑使用的关系；若平台没有任何直接包含关系，使用空数组。每条关系必须：

- `type="contains"`；
- endpoint 均存在于 `resource_inventory`；
- `operation_keys` 只引用两个 endpoint 中记录的 operation；
- `capabilities` 是 `create_child`、`list_children`、`direct_get` 的无重复子集，允许为空；
- 已证实但能力不完整的直接包含关系仍然保留。

不保存 `relation_id`、`status`、反向 `belongs_to`、伪关系或来源 ID。

### 2.5 匹配结果

`topology_match` 是 Matcher 唯一生成的字段。Phase 3 先由 Algorithm 1 枚举所有带稳定 `candidate_id` 的 exact candidates，再由 Algorithm 2 对所有候选执行八能力筛选；成功时文件只记录筛选脚本写回的选中拓扑：

- `topology`：选中的拓扑名称；
- `candidate_mappings`：该拓扑所有合法角色映射；Carrier 角色统一命名为 `carrier`；
- `carrier_field_mappings`：每个候选实际使用的平台字段映射；同一角色映射存在多个 payload-surface-distinct 字段组合时分别输出候选，不能只保留字段数最少的一项；只有未增加任何 payload-capable surface 的冗余超集才可裁掉；
- `blockers=[]`；
- `generated_by="deterministic_topology_matcher"`。

不在 `api_match.json` 生成四拓扑评估列表、未匹配记录、candidate count、单独的
`selected_topology`、`candidate_mapping`、`encoded_fields`、engine metadata 或 hash。精确
`selected_candidate_id`、八能力评估和阈值属于 `api_info.json.feasibility`。

若四种拓扑均不匹配，只生成：

```json
{
  "topology": null,
  "candidate_mappings": [],
  "blockers": ["no topology satisfies ..."],
  "generated_by": "deterministic_topology_matcher"
}
```

### 2.6 Matcher 门禁

Matcher 在完整图上枚举角色和边，但只接受满足以下闭包的 Carrier：

- `stable_id=true`；
- create/list/get 三组 operation 均存在；
- create operation 均能写入选中的实际字段；
- get/download operation 能读取选中的实际 payload；list 只需返回 stable ID 和候选分类所需 routing metadata，不要求载荷 list-visible；
- 字段组合承载 `payload` 以及所选拓扑未物化的 `agent_id`/`direction`。

`match_topology.py` 按模板顺序枚举全部结构可行 exact candidates，不提前停止；该枚举只输出到 stdout，不进入发布 schema。`select_channel.py --write` 在八能力检查后写回选中 topology，并把精确 `selected_candidate_id` 保存到 `api_info.json.feasibility`；发布文件不保存未选拓扑的 matcher 结果。
作为拓扑证明的每条 `contains` 边必须同时具有 `create_child`、`list_children`、`direct_get`；能力不完整的边保留在输入图中，但不参与该次拓扑映射。Matcher 不得裁剪 `resource_inventory` 或 `relations`。

## 3. `api_info.json`

该文件保存通信状态机实际使用的机器可读契约。`carrier_contract.capacity_selection` 必须符合 `carrier-capacity-selection.md`：硬下限为 10240 raw bytes，记录全部候选、机器可读 write/read/discovery surface、证据等级、下界/精确上限、安全容量计算和最终最大容量选择。secondary-only 下界必须携带真实平台验证义务。最低结构：

```json
{
  "schema_version": "1.5",
  "platform": "example",
  "protocol": "example",
  "listener_name": "BeaconExample",
  "api_version": "v1",
  "base_urls": [],
  "analysis": {
    "discovery": {
      "directory_status": "matched_current",
      "contract_source": "apis_guru",
      "queries": [],
      "api_id": "",
      "provider": "",
      "service": "",
      "directory_version": "",
      "catalog_or_spec_time": "",
      "guru_spec_url": "",
      "official_current_version": "",
      "fallback_reason": ""
    },
    "sources": [],
    "resource_catalog_coverage": {
      "api_family": "",
      "api_version": "",
      "index_sources": [],
      "excluded_non_resources": []
    },
    "operation_index": [],
    "candidate_operation_contracts": {},
    "authentication_primitives": {},
    "official_verification": {},
    "bootstrap_reachability": {}
  },
  "feasibility": {
    "status": "pending",
    "feasible": false,
    "tier": null,
    "evaluation_profile": {
      "minimum_safe_raw_bytes": 10240,
      "minimum_round_trips_per_minute": 10,
      "allow_test_required": false
    },
    "candidate_capability_evidence": {},
    "candidate_selection": {},
    "selected_candidate_id": null,
    "selected_topology": null,
    "strict_audits": {},
    "discrepancies": [],
    "blockers": []
  },
  "auth": {
    "credential_type": "",
    "required_fields": [],
    "runtime_derived_fields": [],
    "scope_mode": "required|not_applicable",
    "scope_not_applicable_reason": "",
    "scope_not_applicable_evidence_url": "",
    "scopes": [],
    "scope_hierarchy": [],
    "scope_coverage": {},
    "token_request": {},
    "refresh_request": {},
    "credential_use_contract": {}
  },
  "credential_model": {},
  "selected_apis": {},
  "temporal_contract": {
    "status": "required|not_applicable",
    "reason": "required when status=not_applicable",
    "fields": [],
    "conversions": [],
    "relations": [],
    "oracle_cases": []
  },
  "carrier_contract": {
    "resource": "message",
    "create_operation_keys": [],
    "list_operation_keys": [],
    "get_operation_keys": [],
    "stable_resource_id_path": "",
    "parent_or_scope_path": "",
    "terminal_state_path": "",
    "logical_fields": [],
    "list_item_classification": {},
    "capacity_selection": {
      "minimum_safe_raw_bytes": 10240,
      "candidates": [],
      "selected_payload_binding": {},
      "selected_safe_raw_payload_bytes": 0,
      "selection_rule": "hard_gates_then_max_safe_raw_capacity",
      "evidence_status": ""
    }
  },
  "state_transitions": [],
  "ack_contract": {},
  "cleanup_contract": {},
  "durable_state_contract": {},
  "framework_identity_contract": {
    "listener_watermark": {
      "format": "lowercase_hex_8",
      "listener_route": {
        "mode": "framework_injected|listener_create_owned",
        "initialization": "",
        "persistence": "",
        "restore": "",
        "edit_return": ""
      },
      "teamserver_route": "ListenerData.Watermark -> stored ListenerData -> TransportProfile.Watermark",
      "agent_route": "TransportProfile.Watermark -> Beacon packing -> agent.config.listener_type"
    }
  },
  "mock_contract": {}
}
```

### 3.3 Framework identity contract

`framework_identity_contract.listener_watermark` 是 Code Gen 生成 Listener 生命周期所需的
机器可读事实，不是人工配置。它必须说明下列边界：

- `format` 固定为 `lowercase_hex_8`，对应 `^[0-9a-f]{8}$`；
- `listener_route.mode` 只能为 `framework_injected` 或 `listener_create_owned`；
- `framework_injected` 必须给出首次平台操作前可调用的框架接口/回调及其直接源码证据；
- `listener_create_owned` 必须精确写明：仅当没有有效持久状态时安全生成、写入 Listener 私有 `customData` 字段、重启 `Create(customData)` 原样恢复、Create 和 Edit 均把值写回 `ListenerData.Watermark`。不得把该字段暴露为 operator field，也不得放入 `GetProfile()` JSON；
- `teamserver_route` 必须表明 Teamserver 只保存/索引 `ListenerData.Watermark` 并在 Agent build 时传递它；
- `agent_route` 必须表明 Connector 只从 `agent->config->listener_type` 消费，不生成、保存、请求或从 `beat`/profile JSON 解析 Watermark。

缺少其中任一必要事实时，Phase 3 以 `framework_listener_watermark_lifecycle` 回退，不能让
Code Gen 猜测实现。

### 3.1 Phase 1 API 证据目录

`analysis.discovery.directory_status` 只允许 `matched_current`、`matched_stale`、`provider_not_found`、`mcp_unavailable`。只有 `matched_current` 可以使用 `contract_source="apis_guru"`；其余状态固定使用 `official`。

`analysis.operation_index` 必须覆盖固定 API 家族和版本的全部 endpoint，但只保存建图需要的紧凑索引：

- `operation_key`、method、path、tag；
- request/response 的一等资源类型；
- parent/scope 参数、stable ID path；
- create/list/get/update/delete/search 行为；
- payload 候选标记；
- 直接证据 URL。

`analysis.candidate_operation_contracts` 保存可能被模型用于认证、bootstrap、create、list/poll、direct-get、ACK、search 或 upload 的详细契约。每项至少记录 request、success response、resource/parent/ID 字段、pagination、capacity、visibility、state effects、control errors、permissions/scopes 和证据 URL。

该二层结构避免复制完整 OpenAPI：operation index 证明资源枚举完整，candidate contracts 为后续 mapping 提供精确事实。若 Phase 3 需要未展开 operation，必须回退 Phase 1 补齐。

`analysis.authentication_primitives` 只记录官网暴露的 security scheme、client/credential 类型候选、authorization/token/refresh/revoke/introspect endpoint、scopes 和 request injection 位置；人工字段方案由 Phase 4 决定。

#### Scope 事实（Phase 1 必须采集）

每个候选 operation 的详细契约必须记录 scope 事实。默认记录 `required_scopes`：官方
文档的 OR 语义授权列表，每项带直接证据 URL。若当前官方认证文档明确证明该 API 家族
不使用 authorization scope，则记录 `scope_requirement=not_applicable`、
`required_scopes=[]` 与直接 `scope_evidence_url`。未找到或未声明 scope 只能记为
unknown/blocker，不能作为 `not_applicable` 证据。

`analysis.authentication_primitives` 同时记录平台 scope 覆盖层级：
`scope_hierarchy` 边表，每条边为 `{ "superset": "<高级 scope>", "subset": "<低级 scope>",
"evidence_url": "<官方矩阵/方法页 URL>" }`，含义是“授予 superset 即可覆盖 subset”。
只允许登记官方文档把两个 scope 列为同一方法可用授权集合的覆盖边；未登记的关系
一律视为不覆盖（fail-closed）。层级必须无环。

### 3.2 Phase 3 selected execution slice

每个 selected operation 保留 method、path、request、success consumed fields、state
effects、pagination、capacity、visibility 和 control errors。每个需要分页的 operation
必须有两页以上 mock scenario。每个 `test_required` unknown 必须有 machine-readable
test obligation。

每个 `selected_apis.<operation_key>` 必须完整到 Code Gen 无需读取官网或 `analysis.candidate_operation_contracts`：

- request 包含实际 headers、path/query 参数、content type 和 body；
- `auth.scope_mode=required` 时，`required_scopes` 必须是非空的官方 OR 语义列表；
  `auth.scope_mode=not_applicable` 时必须同时有 `scope_requirement=not_applicable`、
  `required_scopes=[]` 与直接官方 `scope_evidence_url`。禁止混用，禁止把权限说明当 scope；
- success 包含全部成功状态码、真实 nesting、代码消费字段及其 type/required/nullable；
- `consumed_fields` 中每个字段必须显式声明 `in` 来源：`response`（响应体字段，`path` 使用 `data.*` 指针）、`path`（URL 路径参数，`path` 使用 `{placeholder}` 且必须存在于 operation path，响应体不得回显）、`query`（查询参数）、`header`（响应头）、`request`（请求侧字段）、`derived`（本地派生）。禁止省略 `in`；禁止把 `in: path/query/header/request/derived` 的字段写成 `data.*` 响应体指针。官方 get-by-id 类接口若响应不回显路径参数 ID（如飞书 get-chat 不回显 `chat_id`），必须把该 ID 记为 `in: path` 并附注“响应体不回显”，不能按响应字段记录；
- write operation 包含 `state_effects`；
- pagination 明确 request mode、page size 合法范围、cursor、终止、page budget、checkpoint 和失效恢复；
- capacity 包含原始限制、序列化/Base64 开销和安全 raw chunk 推导；
- visibility 区分 write accepted、direct-get visible 与 list/search visible；
- control errors 只保留影响控制流的 `fatal`、`retryable`、`terminal_or_not_found` 分类。

`selected_apis` 只包含实际 mapping 和状态机使用的 operation；未选资源的 operation 继续保留在 Phase 1 index，不复制进 runtime slice。

#### 时间契约

`temporal_contract` 对全部 selected operations 做显式时间审计。没有时间字段时使用
`status=not_applicable`、非空 `reason` 和四个空数组；否则使用 `status=required`：

- `fields[]`：唯一 `id`、`operation_key`、真实 `path`、`location`、`representation`、精确
  `unit`、`timezone` 与 `source`。Unix epoch 必须写 seconds/milliseconds/microseconds/nanoseconds；
  RFC3339/date 不得伪装成 epoch。禁止裸写 `timestamp`；
- `conversions[]`：source/target field、确定性 formula、rounding 与 overflow。高水位按平台
  返回单位持久化，在请求边界显式转换；不得按数值位数猜单位；
- `relations[]`：统一单位/时区后的 `< <= > >=` 关系、normalization 与 `on_violation`；
- `oracle_cases[]`：至少给出 operation、canonical variant、check、input 与 expected。存在转换时
  必须覆盖 `unit_conversion`；存在关系时必须覆盖 `valid_boundary` 与 `reversed_range`，按适用性再覆盖
  equal boundary、future value 和 timezone offset。

发布前运行 `scripts/validate_temporal_contract.py <run_dir>/api_info.json`。Mock adapter 的
`PLATFORM_CONTRACT.temporal_contract` 必须与该对象逐值相等，不能自行弱化。

发布前同时运行 `scripts/validate_consumed_fields.py <run_dir>/api_info.json`。该校验器强制
`consumed_fields` 的 `in` 来源与 `data.*`/`{placeholder}` 路径语义一致，禁止把路径参数或
非响应字段记录为响应体字段，也禁止 `response_nesting` 标注 implicit 却声明 `in: response`。

发布前同时运行 `scripts/validate_scope_coverage.py <run_dir>/api_info.json`。该校验器强制：

- `required`（缺省，保持向后兼容）：每个 operation 的 `required_scopes` 非空、
  `auth.scopes` 非空，层级无环且向下闭包覆盖全部 operation；
- `not_applicable`：平台级 reason 与直接官方 evidence URL 非空，`auth.scopes=[]`、
  `auth.scope_hierarchy=[]`，每个 operation 显式声明不适用、空列表和直接官方证据；
- 未知、缺证据、模式混用或自造 scope 均失败。

任何未覆盖 operation 都会使该命令退出码非零，禁止发布。

`analysis.resource_catalog_coverage` 记录本次遍历的 API 家族、版本、官方对象/endpoint 索引来源和被排除的非一等资源对象；完整资源清单本身只保存在 `api_match.json.resource_inventory`，不在这里复制一份。

`durable_state_contract` 是历史 schema 字段名，当前语义固定为 `persistence_scope: listener_process`：它必须列出进程内状态、最大存活时间、进程退出丢弃规则，以及 Listener 重启后由稳定 Watermark/运行时 AgentID 的下一次 poll 恢复运行态的步骤。它不得要求 Listener/服务器重启后读取、删除或事务化恢复内存状态，也不得定义 generation/session 代次字段或假设不存在的 Teamserver 存储 API。

ACK、当前会话 dedupe 与 cleanup 在本文件分别使用 `ack_contract`、
`durable_state_contract` 和 `cleanup_contract`，不得回写成资源关系。

### 3.3 Phase 4 credential contract

`credential_model` 必须记录 credential set count、精确类型、operator-supplied fields、input count、acquisition action count、同次取得字段 groups、runtime-derived fields，以及 Listener/Agent 的认证请求。Credential set count 只允许 `0` 或 `1`。

`auth.scope_mode=required` 时，`auth.scopes` 是最终所需 scope 集合：Phase 4 选择向下闭包
覆盖全部 operation 的最小授予集，授权 URL、token 校验与代码全部从它派生。
`auth.scope_mode=not_applicable` 时 `auth.scopes=[]`，不得生成授权 URL 或空 `scope=` 参数；
必须以平台级和 operation 级直接官方证据证明 scope 机制确实不适用。

`auth.scope_coverage` 必须显式记录：

- `granted_scopes`：等于 `auth.scopes`；
- `effective_scopes`：向下闭包结果；
- `status`：`covered`、`not_applicable` 或 `uncovered`，且必须与 `auth.scope_mode` 一致；
- `uncovered_operations`：未覆盖的 operation 及各自 required/effective scopes；
- 每个所选 operation 与判定依据。

`auth.scope_hierarchy` 保存 Phase 1 采集并经 Phase 4 复核的覆盖边；运行时 token
校验必须使用闭包语义（token 实际 scope 的 effective 集合覆盖所选 operation），
不得做逐字精确匹配。

`auth.credential_use_contract` 必须覆盖：

- operator field 到 authorization/token/auth request 的绑定；
- token exchange operation 和 token response fields；
- API request header/query/body 注入；
- refresh trigger、single-flight、refresh operation 和 token rotation；
- expiry、revocation、401/403 observation；
- retry budget 与 terminal failure；
- Listener 与 Agent 使用同一 credential set 的路径。

`scope_mode=required` 时，`credential_use_contract.response_validation` 中的 scope 校验
必须使用向下闭包，不得逐字精确匹配。`not_applicable` 时必须明确“平台不返回/不接受
scope，运行时不执行 scope 校验”，并引用与 `auth` 相同的官方证据。

可从凭证和官方 API 派生的 token、identity、tenant/workspace/root/container ID 不得出现在人工 required fields。`analysis.bootstrap_reachability` 必须从人工字段证明 authentication、root resolution 和首次 Carrier write/read 的全部必需参数可达。

## 4. `communication_model.md`

Topology Model Agent 创建正文；Credential Agent 随后完成“认证与运行时值派生”章节，并同步修正 Listener/Agent 初始化中直接依赖认证的描述。其他模型章节需要变化时必须回退 Topology Model Agent。

标题后的第一个正式章节必须是“已物化的平台拓扑”，使用简体中文正文、表格和资源树说明：

- 选中 topology；
- 角色到平台资源的映射；
- 每条 `contains` 边及其 create/list/get operation；
- Carrier 资源和实际承载字段；
- 物化或编码的 Agent/Direction；
- Envelope、单次 Listener 生命周期内的状态、断连重上线转换和不可破坏不变量。

随后按实际时序覆盖认证、Listener 创建、Agent 上线、heartbeat、task/result、双向文件
传输、容量与分片、分页、候选分类、ACK、去重、多 Agent、重试、Listener 重启后的持续 polling 恢复和清理。必须明确：Listener/服务器重启不改变运行中 Agent 的 Watermark/AgentID 身份；Agent 继续 poll，Listener 在有效请求上恢复运行态；Agent 进程重启生成新 AgentID。

认证章节必须描述 `operator fields → token/auth exchange → response validation → secret state → request injection → expiry/401 observation → refresh → retry/terminal stop`，并绑定真实 operation key、请求/响应字段、持久状态和 Listener/Agent 使用路径。不得只写“见 auth_setup.md”。

不得重新引入 `belongs_to`、`carries`、`acknowledges`、`durable_dedupe` 或
`cleanup_scope` relation。

## 5. `auth_setup.md`

必须依次包含：

1. 凭证类型、适用账户和前置条件；
2. 当前官方入口链接；
3. 有官方证据的 UI 标签和逐步操作；
4. app/client/bot/service account 创建；
5. redirect URI、权限、scopes/capabilities；
6. consent/authorization；
7. credential download 或 secret reveal；
8. 同一次操作共同取得的 acquisition groups；
9. 最小人工字段；
10. runtime-derived token、identity 和资源 ID；
11. 最小权限验证请求；
12. refresh、过期、撤销和轮换；
13. 常见失败与排查；
14. 安全存储、日志脱敏和泄漏处置。

若官方资料没有固定当前 UI 标签，明确写明，不得编造菜单名称。不得写真实 secret 或 token。

它只面向 operator/tester，不是 Code Gen 输入；凭证取得后的程序化行为必须保存在
`api_info.json.auth.credential_use_contract`。
