# 四种通信拓扑契约

## 1. 规范角色

| 角色 | 含义 |
|---|---|
| `listener_root` | 当前 Listener 的有界平台 scope |
| `agent_container` | 单个真实 Agent 的物理分区 |
| `uplink_container` | Agent→Listener 的物理分区 |
| `downlink_container` | Listener→Agent 的物理分区 |
| `carrier` | 承载完整 Envelope 或 chunk 的平台资源 |

Carrier 角色统一命名为 `carrier`，不再用 `message` 作为抽象角色名。真实资源仍可叫
`message`、`file`、`record` 等。

## 2. 四种拓扑

### `listener_agent_direction_carrier`

```text
listener_root
└── agent_container
    ├── uplink_container
    │   └── carrier
    └── downlink_container
        └── carrier
```

只要求 Carrier 字段承载 `payload`。

### `listener_agent_carrier`

```text
listener_root
└── agent_container
    └── carrier(direction)
```

Carrier 字段必须承载 `payload` 和 `direction`。

### `listener_direction_carrier`

```text
listener_root
├── uplink_container
│   └── carrier(agent_id)
└── downlink_container
    └── carrier(agent_id)
```

Carrier 字段必须承载 `payload` 和 `agent_id`。

### `listener_carrier`

```text
listener_root
└── carrier(agent_id, direction)
```

Carrier 字段必须承载 `payload`、`agent_id` 和 `direction`。

## 3. 资源创建所有权与顺序

每个物化 container/partition 角色必须在 `communication_model.md` 中绑定恰好一个 `creation_owner`。非创建方只能 list/search/direct-get、验证和等待，禁止对同一角色执行 create-if-missing。平台最终一致性不能作为双边创建的理由。

`listener_agent_direction_carrier` 的固定 bootstrap 顺序为：

```text
Agent:    find/create agent_container
Agent:    find/create uplink_container
Agent:    create poll/heartbeat in uplink
Listener: discover agent_container and uplink_container (never create uplink)
Listener: validate poll/heartbeat plus Watermark and AgentID
Listener: find/create downlink_container
Listener: create downlink in response to the valid poll
Agent:    discover/poll downlink_container (never create downlink)
Agent:    discover/poll downlink -> Active
```

因此 `uplink_container.creation_owner=agent`，`downlink_container.creation_owner=listener`。创建方必须保存 create 返回 ID，并以 direct-get 验证；list/search 延迟可见时只进行有界 visibility wait，不得触发对端补建。其他 topology 的共享或编码角色不沿用上述物理层级，但所有实际物化资源仍必须声明唯一创建方。

## 4. 结构门禁

Matcher 在 `api_match.json` 的全量资源图中寻找满足模板的闭合子图。资源图中允许存在不能承担拓扑角色的节点、不完整 Carrier 和能力不完整的 `contains` 边；算法不得删除或改写这些输入，只忽略不满足门禁的候选。

每条被选作拓扑证明的边只通过 `contains` 证明，并且必须同时具有：

```text
create_child + list_children + direct_get
```

Carrier mapping 必须指向满足以下条件的资源：

- `role_traits` 包含 `carrier`；
- `stable_id=true`；
- `carrier_operations.create/list/get` 全部存在；
- 实际 `carrier_fields` 闭合 create/write 与 get/download/read；list 负责发现 stable ID 与 routing metadata，不要求 payload list-visible；
- 一个 payload `binding_id` 的 write/get surface 闭合 payload；必要时只附加使 routing metadata list-visible 的最小 binding。

ACK、durable dedupe 与 cleanup 不参与结构匹配。

`role_traits=[]` 的资源不会进入角色候选集；具有多个 traits 的同一真实资源可在不同候选映射中承担不同角色。自包含边允许同一资源类型出现在相邻的多个拓扑层级。

## 5. 选择规则

Matcher 按模板顺序从最强物理隔离到最弱物理隔离检查，但 Algorithm 1 必须枚举全部结构可行 topology，不能在第一个成功项停止。每个 `topology + role_mapping + carrier_binding` 都是独立候选并具有稳定 `candidate_id`。Topology Model Agent 只建立共享能力事实并让候选引用，Algorithm 2 跨全部候选执行硬门禁、阈值检查和确定性选择后，再物化唯一发布结果：

1. Algorithm 1 输出全部 exact candidates，不按 topology 提前停止；
2. Algorithm 2 验证 `candidate_id` 与确定性重算一致；
3. 对每个候选分别检查 Auth、Read、Write、Address、Persist、Enumerate、Capacity、Rate；
4. 只从八能力达到 evaluation profile 的候选中选择；
5. 同一角色映射的每个语义 payload binding 分别形成候选；字段超集只有在明确构成新的聚合编码/容量策略时才是新 binding，任意幂集组合禁止进入候选集；
6. `api_match.json` 使用 schema 3.1，以共享事实目录和候选引用保存评估，并由 `assessment.selected_candidate_id` 精确记录最终 mapping/binding；`topology_match.candidate_mappings` 必须恰好包含选中候选的一个 mapping。

选择结果只描述算法找到的结构可行子图，不代表容量已合格，也不代表 `resource_inventory` 或 `relations` 只应包含该子图。Topology Model Agent 必须按 `carrier-capacity-selection.md` 淘汰 `safe_raw_payload_bytes < 10240` 的候选，并在其他硬门禁通过后选择安全容量最大的 binding。Matcher 与 Validator 均不得进行 topology-driven pruning。

成功结果示例：

```json
{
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
```

匹配成功只证明资源结构可以承载拓扑，不代表认证、分页、容量、ACK、恢复或 cleanup
已经可行；候选级结论保存在 `api_match.json.assessment`，`api_info.json.feasibility` 只保留下游所需的最终状态、tier、blockers 与测试义务。
