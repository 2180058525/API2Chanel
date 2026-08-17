# 一阶段输出契约

## 1. 四个发布产物

一阶段只发布：

```text
api_match.json          研究、资源图、全候选八能力评估与选择归档
api_info.json           选中信道的代码生成与隔离验证契约
communication_model.md  已物化的平台通信模型
auth_setup.md           operator 人工取得与配置凭证的说明
```

`api_match.json` 不进入 Code Gen/Mocking；`auth_setup.md` 不作为运行时代码契约。

## 1.1 Canonical identity naming

Phase 1 必须先定稿并验证以下字段，后续阶段只允许逐字复制：

| 字段 | 规则 | 示例 |
|---|---|---|
| `platform` | 产品/API 家族名，可包含官方版本 | `YouTube Data API v3` |
| `api_version` | 独立保存官方 API 版本 | `v3` |
| `protocol` | `^[a-z][a-z0-9]*$`；稳定 API namespace；不得带 `vN` 后缀或框架/角色词 | `youtube` |
| `listener_name` | `^Beacon[A-Za-z0-9]+$`；`Beacon` + PascalCase 服务名 | `BeaconYouTube` |

`protocol` 不是产品展示名、版本串或框架类名；`listener_name` 不是平台对象名。版本只能
进入 `platform`/`api_version`。Discovery 写入 `api_match.json` 后，Model Agent、`api_info.json`
和 `communication_model.md` 必须逐字复用这些值。

## 2. `api_match.json` schema 3.1

顶层字段必须精确为：

```json
{
  "schema_version": "3.1",
  "platform": "...",
  "protocol": "...",
  "listener_name": "...",
  "api_version": "...",
  "base_urls": [],
  "analysis": {},
  "resource_inventory": [],
  "relations": [],
  "assessment": {
    "evaluation_profile": {},
    "capability_fact_catalog": {},
    "candidate_fact_refs": {},
    "candidate_selection": {},
    "selected_candidate_id": null,
    "selected_topology": null,
    "strict_audits": {},
    "discrepancies": []
  },
  "topology_match": {}
}
```

`analysis` 保存 API 发现、来源、全量 resource/operation catalog、认证与时间原语、bootstrap
reachability。`assessment` 保存去重能力事实、候选事实引用、紧凑筛选报告、精确选择和完整
审计。`topology_match` 仅包含精确选中候选的一个 mapping/binding；无合格候选时必须是
确定性的 `topology=null` 结果。

`candidate_id` 必须由 topology、role mapping 和 carrier binding 的 canonical JSON
确定地产生。事实可以被多个候选安全复用，但每个候选必须用 `candidate_fact_refs` 明确引用；
同一能力不得引用多个互相覆盖的事实。

## 3. `api_info.json` schema 1.6

保持现有二、三阶段的顶层读取接口，只删除研究与候选归档：

```json
{
  "schema_version": "1.6",
  "platform": "...",
  "protocol": "...",
  "listener_name": "...",
  "api_version": "...",
  "base_urls": [],
  "feasibility": {
    "status": "pass|infeasible|blocked|pending",
    "feasible": false,
    "tier": null,
    "blockers": [],
    "strict_audits": {
      "audit_name": {"status": "matched|test_required|unmatched", "test_obligations": []}
    }
  },
  "auth": {},
  "credential_model": {},
  "selected_apis": {},
  "temporal_contract": {},
  "carrier_contract": {},
  "state_transitions": {},
  "ack_contract": {},
  "cleanup_contract": {},
  "durable_state_contract": {},
  "framework_identity_contract": {},
  "mock_contract": {}
}
```

禁止在 `api_info` 顶层出现 `analysis` 或 `assessment`；禁止在 `feasibility` 出现
`evaluation_profile`、`capability_fact_catalog`、`candidate_fact_refs`、`candidate_selection`、
`selected_candidate_id`、`selected_topology` 或 `discrepancies`。完整 audit 证据只在
`api_match.assessment.strict_audits`，这里只保留 Mocking 必须执行的状态和测试义务。

## 4. 运行时契约最小闭包

`selected_apis` 只包含模型实际调用的 operations。每项必须给出 method/path/base URL、认证、
request、success/error、pagination、state effects、直接证据 URL，以及代码真实消费的
`consumed_fields`。每个 consumed field 必须声明 `in`；`data.*` 只允许 response，路径参数
必须声明为 path。

`temporal_contract` 必须给出单位、时区、转换、舍入、溢出、跨字段顺序和 Oracle cases；无
时间字段时显式 `not_applicable`。`carrier_contract.capacity_selection` 保留 Mocking 门禁所需
的 payload-binding 容量候选、唯一 selected binding、编码开销和安全原始容量，且选中候选
至少 10240 bytes；这里不是拓扑候选或八能力归档。`state_transitions`、`ack_contract`、
`cleanup_contract`、`durable_state_contract` 和 `framework_identity_contract` 必须与模型中的
生命周期逐项对应。

`auth.credential_use_contract` 必须足以让 Code Gen 在不读取 `auth_setup.md` 时实现 token
交换/注入/刷新/终止失败；`credential_model` 区分 operator fields、acquisition groups、
runtime-derived fields 和 bootstrap dataflow。

`mock_contract` 必须把全部 `test_required` unknown 映射成有界、可执行、可判定的 variant；
不得把候选研究性明细复制进去。

## 5. 跨产物一致性

以下值逐字一致：

| 值 | `api_match` | `api_info` | `communication_model.md` |
|---|---|---|---|
| 平台 | `platform` | `platform` | 首节标识表 |
| 协议 | `protocol` | `protocol` | 首节标识表 |
| Listener | `listener_name` | `listener_name` | 首节标识表 |

模型引用的 operation key 必须存在于 `api_info.selected_apis`；最终 topology/candidate 必须对应
`api_match.assessment` 和 `topology_match`；模型不得要求下游读取 `api_match`。任何身份、字段、
scope、时间单位或 operation key 冲突都禁止发布。
