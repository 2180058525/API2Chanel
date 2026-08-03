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
Agent:    create clienthello in uplink
Listener: discover agent_container and uplink_container (never create uplink)
Listener: validate clienthello
Listener: find/create downlink_container
Listener: create serverhello in downlink
Agent:    discover/poll downlink_container (never create downlink)
Agent:    validate serverhello -> Active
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
- 字段组合覆盖该拓扑的全部逻辑内容。

ACK、durable dedupe 与 cleanup 不参与结构匹配。

`role_traits=[]` 的资源不会进入角色候选集；具有多个 traits 的同一真实资源可在不同候选映射中承担不同角色。自包含边允许同一资源类型出现在相邻的多个拓扑层级。

## 5. 选择规则

Matcher 按模板顺序从最强物理隔离到最弱物理隔离检查，但 `--list-candidates` 必须枚举全部结构可行 topology，不能在第一个成功项停止。Topology Model Agent 跨全部候选执行硬门禁和容量最大化后，再通过 `--topology` 让 Matcher 物化唯一发布结果：

1. 验证所请求 topology 确实位于结构候选中；
2. 不把其他拓扑写入发布文件；
3. 输出选中 `topology`；
4. 输出该拓扑的全部 `candidate_mappings`；
5. 同一角色映射的每个 payload-surface-distinct Carrier 字段组合分别形成候选；即使正文/media 组合是 metadata-only 组合的字段超集也必须保留，只有未增加任何 payload-capable surface 的冗余超集才可裁掉；
6. 在每个候选中输出真实 `carrier_field_mappings`。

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
已经可行；这些结论保存在 `api_info.json.feasibility`。
