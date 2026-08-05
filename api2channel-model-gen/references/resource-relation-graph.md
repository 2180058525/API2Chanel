# 资源与包含关系图契约

## 1. 目标：全量建图，子图匹配

`api_match.json` 必须先保存当前平台 API 版本的完整资源抽象，再由确定性算法从中寻找可建立通信拓扑的闭合子图。固定顺序：

1. 从官方 API surface 识别全部一等资源类型；
2. 记录每个资源的全部相关 operation；
3. 独立判断每个资源是否具有 `scope`、`container`、`carrier` 属性；
4. 记录全部已验证的直接 `contains` 关系及其实际能力；
5. 最后运行确定性四拓扑匹配器。

“一等资源类型”指具有独立身份、可被 endpoint 创建、列举、检索、更新或删除的平台对象。普通 request/response 包装、标量字段、内联配置对象不单独建资源节点。不能参与当前四种拓扑的资源仍必须保留，使用 `role_traits: []`。

建图前必须固定 API 家族和版本，并遍历官方对象目录、endpoint 索引或 OpenAPI schema。若平台把 Public API、Admin API 等拆成独立产品面，按用户输入确定边界；用户未限定时覆盖用于通信分析的主 Public API，并在 `api_info.json.analysis` 记录边界。不能把“未被当前拓扑使用”当作排除理由。

严禁先选择拓扑再补资源，或因节点/关系无法参与选中拓扑而将其删除。API 研究细节和运行时协议仍保存在 `api_info.json`，不进入 `api_match.json`。

## 2. 全量资源节点

每个已识别的一等资源恰好有一个节点。例如，一个当前不能承担任何拓扑角色的资源：

```json
{
  "resource": "user",
  "role_traits": [],
  "operations": ["list_users", "retrieve_user"]
}
```

一个资源可以同时具有多个属性：

```json
{
  "resource": "page",
  "role_traits": ["scope", "container", "carrier"],
  "operations": [
    "create_page",
    "retrieve_page",
    "list_block_children"
  ]
}
```

角色属性只允许：

- `scope`：可作为 Listener 的稳定、有界根资源；
- `container`：能够物理分隔 Agent 或 Direction 的资源；
- `carrier`：具有可承载通信内容的真实字段或正文/media/blob surface；完整 create/list/get 闭包不是记录该属性的前提，而是 Matcher 的接受条件。

完整 OpenAPI schema、认证、来源、权限、分页、容量、ACK、清理和审计保存在 `api_info.json`。

## 3. Carrier 属性与实际字段

Carrier 属性直接标记在资源节点中，并如实记录已证实的能力：

```json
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
}
```

资源有承载字段但只发现部分操作时，仍保留 `carrier` 属性，并把尚未证实的 operation 组写为空数组；不得为了让 Validator 通过而移除整个资源或伪造 operation。Matcher 只有在以下条件全部满足时才接受该资源作为拓扑 Carrier：

- `stable_id=true`；
- create/list/get 三组 operation 非空且均属于 `operations`；
- create operation 能写入所选 `carrier_fields`；
- get/download operation 能读取所选 payload；list operation 只需返回 stable ID 和候选 routing metadata；
- 字段组合承载 `payload` 和当前拓扑要求编码的逻辑字段。

`carrier_fields.path` 是真实平台字段或明确的 raw body 绑定（如 `$request.media_body`、`$response.media_body`）；`logical_fields` 表示该 surface 承载的协议内容。若 request 与 response 使用不同物理路径，分别记录多个字段。write-only 字段使用 `read_operations: []`，read-only 字段使用 `write_operations: []`，不得合并成虚构路径。小 metadata 与大正文同时可用时必须全部记录；Matcher 保留所有 payload-surface-distinct 组合，即使正文组合是 metadata 组合的字段超集，容量选择由下游按 `carrier-capacity-selection.md` 完成。

## 4. 唯一关系：`contains`

`relations` 保存全部已验证的直接包含关系，而不只是选中拓扑使用的边：

```json
{
  "from": "chat",
  "to": "message",
  "type": "contains",
  "operation_keys": ["send_message", "list_messages", "get_message"],
  "capabilities": ["create_child", "list_children", "direct_get"]
}
```

`capabilities` 是以下能力的任意无重复子集，可以为空：

- `create_child`：能在父资源下创建子资源；
- `list_children`：能从父资源列举子资源；
- `direct_get`：能按稳定 ID 读取子资源，并验证其属于该父资源。

一条只证实 create 和 list 的直接包含关系仍必须记录：

```json
{
  "from": "workspace",
  "to": "comment",
  "type": "contains",
  "operation_keys": ["create_comment", "list_comments"],
  "capabilities": ["create_child", "list_children"]
}
```

Validator 只验证图的真实性和结构；Matcher 仅把同时具有 `create_child`、`list_children`、`direct_get` 的边用于拓扑证明。不完整边保留在图中，但不能被算法当作完整拓扑边。

禁止输出 `belongs_to`、`carries`、`acknowledges`、`durable_dedupe`、`cleanup_scope` 或其他关系。Carrier 是节点属性；ACK、持久化去重和 cleanup 属于 `api_info.json` 的运行时契约。

## 5. Self-containment 与多角色资源

当资源类型能够包含自身时，保存一条真实自包含边：

```text
page contains page
block contains block
```

同一资源类型可以在候选映射中承担不同拓扑层级，不复制虚构节点。以 Notion 为例，Page 可以同时是 scope、container 和 carrier，并且可以直接包含 Page 与 Block；这些节点、属性和边必须先完整记录，Matcher 再判断哪些组合能形成四种拓扑。

## 6. 进入 Matcher 前的完整性检查

- 顶层只有 `schema_version`、`platform`、`resource_inventory`、`relations`；
- 当前平台 API 版本的全部一等资源类型均已进入 `resource_inventory`；
- 每个资源只出现一次；允许 `role_traits=[]`，也允许一个资源具有多个 traits；
- 每个 `carrier` 节点如实记录已知 create/list/get 和实际字段，允许能力不完整；
- 全部已验证的直接父子包含关系均已进入 `relations`；若平台没有任何此类关系，使用空数组；
- `relations` 全部为 `contains`，其 capability 可以是不完整子集；
- 每条关系的 endpoint 均存在，operation keys 属于两个 endpoint operation 的并集；
- 不存在因预期或选中拓扑而进行的节点、关系裁剪；
- 不存在 `topology_match`，除非使用 `--force` 重新匹配。

若全量图中不存在完整 Carrier 或完整 contains 子图，仍然发布该图；Matcher 应输出 `topology: null` 和 blocker，而不是让建图阶段丢弃证据。
