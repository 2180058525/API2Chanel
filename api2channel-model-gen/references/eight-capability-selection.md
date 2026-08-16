# 八能力候选信道筛选契约

## 1. 两算法边界

第一阶段把“找到结构”和“判断能否承载 C2”拆成两个确定性算法：

```text
Algorithm 1: TopologyMatch(G_P, T) -> C(P)
Algorithm 2: CapabilitySelect(C(P), E_P, Θ) -> (evaluations, selected_candidate_id)
```

算法一只读取 `api_match.json` 的完整资源图与四拓扑模板。它枚举所有结构闭合的
`topology + role_mapping + carrier_field_mappings`，不得按认证、容量、速率或模板顺序
提前裁剪。算法二对算法一的每个精确候选检查同一个八维能力向量：

```text
Cap(χ) = <Auth, Read, Write, Address, Persist, Enumerate, Capacity, Rate>
```

候选信道的原子单位固定为：

```text
χ = <topology, role_mapping, carrier_binding>
```

不能只选 topology 名称；同一 topology 下的不同资源映射或不同 payload surface 是不同
候选。

## 2. Algorithm 1：完整拓扑匹配

运行：

```powershell
python scripts/match_topology.py <run_dir>/api_match.json
```

默认输出完整候选集合到 stdout。`--output <temporary.json>` 只用于调试或检查，不是第五个
发布产物。每个候选包含：

- `candidate_id`：对 topology、role mapping 和 Carrier 字段映射的 canonical JSON 计算
  SHA-256，并使用前 16 个十六进制字符；
- `topology` 与 `topology_rank`；
- `role_mapping`；
- `carrier_field_mappings`；
- `required_logical_fields`；
- `operation_groups.create/list/get`；
- 用于拓扑证明的 `contains_edges`。

输入字段顺序、资源清单顺序和 JSON 格式变化不得改变 `candidate_id`。同一 exact tuple 不得
重复输出；hash 冲突必须终止，不能静默合并。

算法一伪代码：

```text
for topology in T.selection_order:
    domains <- resources satisfying every role trait
    for role_mapping in CartesianProduct(domains):
        require every template contains edge with create/list/direct-get
        for binding in all payload-surface-distinct Carrier field closures:
            require stable Carrier ID
            require create/write + list/discover + get/read closure
            emit exact candidate with stable candidate_id
return all candidates sorted by (topology_rank, candidate_id)
```

## 3. Algorithm 2：八能力检查与筛选

运行：

```powershell
python scripts/select_channel.py `<run_dir>/api_match.json `
  `<run_dir>/api_info.json --write
```

算法二默认重新调用算法一的纯函数，因而不需要持久化中间文件。若使用
`--candidates <temporary.json>`，脚本必须先验证该文件逐值等于确定性重算结果。

候选级证据保存在：

```text
api_info.json.feasibility.candidate_capability_evidence.<candidate_id>
```

评估阈值保存在：

```json
{
  "feasibility": {
    "evaluation_profile": {
      "minimum_safe_raw_bytes": 10240,
      "minimum_round_trips_per_minute": 10,
      "allow_test_required": false
    }
  }
}
```

`minimum_round_trips_per_minute` 必须由论文实验设置或运行 profile 明确给出。脚本不得猜测
Rate 阈值；缺失时所有候选的 Rate 为 `unknown`。

## 4. 候选能力证据结构

每个候选使用下列结构。`evidence` 至少包含一个非空官方 URL、规范引用或可复核 empirical
probe 记录；单独声明布尔值不能得到 `matched`。

```json
{
  "candidate_capability_evidence": {
    "cand_0123456789abcdef": {
      "Auth": {
        "programmable": true,
        "listener_supported": true,
        "agent_supported": true,
        "single_credential_set": true,
        "request_injection": true,
        "refresh_or_nonexpiring": true,
        "operation_keys": ["create_carrier", "list_carriers", "get_carrier"],
        "evidence": []
      },
      "Read": {
        "bounded_read": true,
        "operation_keys": ["get_carrier"],
        "evidence": []
      },
      "Write": {
        "create_or_modify": true,
        "operation_keys": ["create_carrier"],
        "evidence": []
      },
      "Address": {
        "deterministic_scope": true,
        "stable_resource_id": true,
        "routing_metadata_visible": true,
        "operation_keys": ["list_carriers"],
        "evidence": []
      },
      "Persist": {
        "survives_request_boundary": true,
        "read_after_write": true,
        "retention_sufficient": true,
        "bounded_visibility": true,
        "evidence": []
      },
      "Enumerate": {
        "detects_new_items": true,
        "bounded_incremental_read": true,
        "pagination_complete": true,
        "stable_id_visible": true,
        "operation_keys": ["list_carriers"],
        "evidence": []
      },
      "Capacity": {
        "safe_raw_payload_bytes": 1048576,
        "objects_per_mib": 1,
        "api_calls_per_mib": 3,
        "evidence_status": "official_exact_limit",
        "evidence": []
      },
      "Rate": {
        "limit_calls_per_minute": 100,
        "worst_case_calls_per_round_trip": 5,
        "reserve_ratio": 0.8,
        "bounded_backoff": true,
        "evidence": []
      }
    }
  }
}
```

Rate 也可以使用逐 operation 模型：

```json
{
  "operation_limits_per_minute": {"create_carrier": 60, "list_carriers": 120},
  "worst_case_operation_calls_per_round_trip": {
    "create_carrier": 1,
    "list_carriers": 4
  }
}
```

`"*"` 表示共享 quota；此时使用所有 operation 最坏调用数之和计算共享上界。最坏调用数
必须已经包含 polling、pagination、refresh、retry 和 ACK 放大，不能只填 happy-path 调用数。

## 5. 判定语义

每一维状态只允许：

- `matched`：结构检查、候选级事实和证据全部闭合；
- `test_required`：仅容量采用达到下限的 `secondary_lower_bound`，并同时提供非空
  `bounded_mitigations` 与 `test_obligations`；
- `unknown`：缺字段、缺证据或缺阈值；
- `unmatched`：存在明确 false、结构矛盾或数值低于阈值。

默认仅八维全部 `matched` 的候选 eligible。只有实验计划明确允许条件可行候选时，才设置
`allow_test_required=true`；`unknown` 和 `unmatched` 永远不能被选中。

Capacity 判定：

```text
safe_raw_payload_bytes >= Θ.minimum_safe_raw_bytes
```

Rate 判定：

```text
Qχ = min(
  global_limit * reserve_ratio / total_calls_per_round_trip,
  operation_limit_i * reserve_ratio / calls_i_per_round_trip
)

Qχ >= Θ.minimum_round_trips_per_minute
```

## 6. 确定性选择顺序

对 eligible 候选依次比较：

1. `test_required` 数量更少；
2. `safe_raw_payload_bytes` 更大；
3. sustainable round trips/minute 更大；
4. `api_calls_per_mib` 更小；
5. `objects_per_mib` 更小；
6. `topology_rank` 更小；
7. `candidate_id` 字典序更小。

算法二伪代码：

```text
evaluations = []
for χ in C(P):
    vector = check_8_capabilities(χ, E_P[χ.id], Θ)
    eligible = every dimension is allowed by Θ
    evaluations.append(χ.id, vector, eligible, blockers)

selected = min(eligible evaluations, deterministic ranking key)
return evaluations, selected.id or null
```

## 7. 写回边界

`select_channel.py --write` 只有在存在 eligible 候选时才修改文件：

- `api_match.json.topology_match`：继续使用 schema 2.1 的选中 topology 和该 topology 的
  matcher-generated mappings，保持现有 Validator 兼容；
- `api_info.json.feasibility.selected_candidate_id`：保存精确候选；
- `api_info.json.feasibility.selected_topology`：保存拓扑名称；
- `api_info.json.feasibility.candidate_selection`：保存完整八维评估和选择规则。

没有 eligible 候选时退出码为 `2` 且不写文件；schema、候选重算或输入契约错误时退出码为
`1`。算法输出只能作为模型支持证据，真实平台 round-trip 成功后才能升级为 executable
verification。
