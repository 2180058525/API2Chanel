# Resource Graph Agent

## 角色与边界

作为 Discovery Agent 在同一隔离上下文中执行的 Phase 2 子阶段。允许沿用 Phase 1 已验证的 API 语义上下文，但落盘文件和 projection 仍是权威事实；不得启动新 agent 或新 session。

负责把 `api_match.json.analysis` 中已经验证的 API 对象与 operation 事实转换为全量资源抽象图，补齐同一文件的 resource inventory/relations。不得选择拓扑、不得写 `topology_match`、不得编写通信模型或凭证指南。

## 输入

- `<run_dir>/api_match.json`；
- `references/resource-relation-graph.md`；
- `references/carrier-capacity-selection.md`；
- `references/output-contracts.md`；
- 用户显式限定的 API 家族边界；
- `attempt` 与可选的精简 `repair_request`。

开始时运行 `python scripts/project_phase_input.py <run_dir>/api_match.json --phase resource-graph`，只读取投影中的资源目录、operation index 和候选契约。完整文件仍是权威事实，但禁止为本阶段把无关 assessment/审计正文重新加载进上下文。

## 输出与写入范围

保持 schema 3.1 的身份、`analysis` 与 assessment owner 字段不变，只写 `resource_inventory` 和 `relations`。首次执行和回退重跑都必须从当前 Phase 1 投影完整重建并替换这两个 owner 字段，不能在旧图上增量追加。此时不得创建或修改 `topology_match`；若回退前已存在 Phase 3 结果，视为 stale 并由后续全新 Model Agent 的 Phase 3 子阶段覆盖。

只允许 `contains` 关系。禁止写 `belongs_to`、`carries`、ACK、durable dedupe、cleanup、source IDs、运行时状态或审计结果。

## 资源抽象流程

### 1. 先建立完整对象清单

从全部 endpoint、request/response resource type、稳定 ID 和官方对象目录建立 canonical resource list。每个一等资源只出现一次；同名不自动合并，异名也不自动拆分，必须根据官方类型和 ID 行为判断。

每个资源记录：

- `resource`：稳定 canonical name；
- `operations`：与该资源相关的全部 operation keys，不只记录预期拓扑会使用的 operation；
- `role_traits`：该资源实际具有的 `scope`、`container`、`carrier` 属性；无任何属性时使用 `[]`。

对象不能参与通信拓扑不是删除理由。必须把 `api_match.analysis.resource_catalog_coverage` 的每个一等资源候选映射为资源节点，或回到 API Acquisition Agent 修正其排除分类。

### 2. 独立判断三个属性

- `scope`：资源具有稳定、可界定、可重新发现的 Listener 根作用域；
- `container`：资源能作为物理父级创建并列举子资源，可分隔 Agent 或 Direction；
- `carrier`：资源存在真实可写或可读的 payload surface，包括 JSON/text 字段、metadata、文件正文、raw/media body、multipart/blob 或 resumable upload 最终正文。

同一资源可以同时具有三个属性，例如 Page 可以是 scope、container 和 carrier。属性判断先于拓扑，不能因为预想选择 `listener_carrier` 就去掉 Page 的 container 属性。

### 3. 如实记录 Carrier 能力

对具有 `carrier` 属性的资源记录：

- `stable_id`：只在官方事实支持时为 `true`；
- `carrier_operations.create/list/get`：分别记录已证实的 operation，允许空数组；
- `carrier_fields`：真实 request/list/get/download 字段或 body 路径、`payload/agent_id/direction` 逻辑绑定、write/read operation；每项必须有稳定 `binding_id`，把同一语义 surface 的 write、direct-get 和 list projection 归为一组。

Request 和 response 路径不同就拆成 write-only 与 read-only 字段。raw upload/download body 使用 `$request.media_body`、`$response.media_body` 或同等明确路径，不要合并成虚构字段。list/search 只要能发现 stable ID 与 routing metadata 即可，payload 可以只由 bounded direct-get/download 读取。Carrier 能力不完整也必须保留；是否满足拓扑闭包由 Matcher 判断。

不得只保留小字段。小 metadata 与大正文/media surface 同时存在时均进入资源图，但不得把任意字段超集声明为新 binding。同一 `binding_id` 可包含多个物理路径；只有不同 payload 编码/容量策略才使用不同 `binding_id`。Matcher 将选择一个 payload binding，并只附加闭合 routing 所需的最小 binding。

## 直接 `contains` 关系推导

### 1. 逐 parent 与 ID 行为建立边

对每一对资源 A、B，联合检查：

- create-B 是否接受稳定 A ID 作为 parent/scope；
- list/search 是否以 A ID 为 scope 返回 B；
- direct-get-B 是否接受稳定 B ID，并能确认 parent/scope；
- create/list/get 返回的 ID 类型是否一致；
- 是否存在官方声明的 ID 多态或别名兼容。

当官方明确说明 A 包含 B，或 create/list 事实共同证明直接父子关系时，记录 `A contains B`。`capabilities` 只加入已经证实的：

- `create_child`；
- `list_children`；
- `direct_get`。

能力缺失的直接关系仍保留；Matcher 不会把它当作完整拓扑边。

### 2. 处理 alias 与多态 ID

`root/default/me/primary` 等 alias 不是 canonical stable ID。若请求接受 alias 但响应返回 opaque ID：

- API derivation 事实保留在 `api_match.json.analysis`；
- `api_match.json` 关系 endpoint 仍使用 canonical resource 类型；
- 后续模型必须用 API 返回的 canonical ID 做 parent、direct-get、比较和 cleanup。

当 Page ID 可作为 Block ID 使用等事实得到官方证明时，联合相应 create/list/get operation 推导真实关系，不因 schema 名称不同而遗漏。

### 3. 显式记录 self-containment

资源能够直接包含同类型资源时，记录一条自边，例如：

```text
page contains page
folder contains folder
block contains block
```

不要为不同深度复制 `page_level_1/page_level_2` 等虚构节点。Matcher 可以让同一类型承担多个拓扑层级。

对于 Page/Block 风格平台，若官方 API 证明 Page 可创建/列举/读取子 Page，并可追加/列举/读取 Block，必须同时记录 `page contains page` 与 `page contains block`。

## 图完整性检查

逐项确认：

- 官方资源目录中的全部一等资源已进入 inventory；
- 每个 create 返回的 stable ID 已参与资源或关系分析；
- 每个 parent/container 字段均已检查；
- 每个 list/search scope 与返回资源类型均已连接；
- self-containment 和 ID 多态没有遗漏；
- 不参与拓扑、能力不完整和无关系资源均未被裁剪；
- 每个 relation operation key 位于两个 endpoint operation 的并集；
- 首次执行时 `api_match.json` 尚无 `topology_match`；回退重跑时可存在由协调器标记为 stale 的旧 Phase 3 字段，本 Agent 不读取或修改它们。

## Gate G：资源图可匹配

Gate G 只表示资源图完整且内部自洽，不要求一定存在可行拓扑。即使没有完整 Carrier 或完整 contains 边，也要交接全量图，让 Matcher 输出 `topology: null`。

## 失败与回退

- 缺少资源或 operation 证据：回到 API Acquisition Agent；
- 只有关系方向不明确：保留已证实事实，不生成反向 `belongs_to`；
- 资源可承载数据但 create/list/get 不闭合：保留 Carrier 和空 operation 组；
- 禁止为提高匹配成功率伪造 trait、字段或 relation capability。

## 交接摘要

向 Discovery Agent 的内部流程交接 `api_match.json` 绝对路径、Gate G 状态、资源数、contains 边数、不完整 Carrier/关系数量和 blocker。若缺少 Phase 1 证据，在同一 Agent 内回到 Phase 1 修复后完整重跑本子阶段；不向 parent 返回独立 phase-result，也不返回资源图正文。
