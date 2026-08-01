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

## 3. 结构门禁

Matcher 在 `api_match.json` 的全量资源图中寻找满足模板的闭合子图。资源图中允许存在不能承担拓扑角色的节点、不完整 Carrier 和能力不完整的 `contains` 边；算法不得删除或改写这些输入，只忽略不满足门禁的候选。

每条被选作拓扑证明的边只通过 `contains` 证明，并且必须同时具有：

```text
create_child + list_children + direct_get
```

Carrier mapping 必须指向满足以下条件的资源：

- `role_traits` 包含 `carrier`；
- `stable_id=true`；
- `carrier_operations.create/list/get` 全部存在；
- 实际 `carrier_fields` 闭合 create/write 与 list/get/read；
- 字段组合覆盖该拓扑的全部逻辑内容。

ACK、durable dedupe 与 cleanup 不参与结构匹配。

`role_traits=[]` 的资源不会进入角色候选集；具有多个 traits 的同一真实资源可在不同候选映射中承担不同角色。自包含边允许同一资源类型出现在相邻的多个拓扑层级。

## 4. 选择规则

Matcher 按模板顺序从最强物理隔离到最弱物理隔离检查。找到第一个存在合法映射的拓扑后：

1. 立即停止；
2. 不记录未匹配拓扑；
3. 输出选中 `topology`；
4. 输出该拓扑的全部 `candidate_mappings`；
5. 在每个候选中输出真实 `carrier_field_mappings`。

选择结果只描述算法找到的可行子图，不代表 `resource_inventory` 或 `relations` 只应包含该子图。Matcher 与 Validator 均不得进行 topology-driven pruning。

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
已经可行；这些结论保存在 `api_info.json.feasibility`。
