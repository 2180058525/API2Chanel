# Reference Implementation 索引

`assets/reference_implementations/` 只提供可选的代码形状参考。新版分析阶段由确定性
matcher 从资源图选择四种 topology 之一，所有可行结果共享
所有下游通信模型都采用 generic four-topology contract。因此禁止按平台名、endpoint
名或相同物理资源类型选择示例。

## 两类参考

### 拓扑结构参考

仅以 `communication_model.md` 标题后的第一个正式章节“已物化的平台拓扑”中明确写出的
选中拓扑为选择键。示例可以帮助实现逻辑层级、方向隔离、
Agent 隔离、状态容器和轮询边界，但目标平台的角色物化必须来自目标
角色绑定、拓扑边、编码字段说明和不变量。

| `selected_topology` | 已登记示例 | 可参考的拓扑结构 |
| --- | --- | --- |
| `listener_agent_direction_carrier` | `gdrive/`、`notion/` | Listener root → Agent container → uplink/downlink container → Carrier |
| `listener_agent_carrier` | `feishu_group_chat/` | Listener root → per-Agent container → Carrier；direction 由目标 `encoded_fields` 编码 |
| `listener_direction_carrier` | 无 | 不读取其他拓扑的状态机示例，直接按 generic topology contract 生成 |
| `listener_carrier` | `feishu_calendar/` | Listener root → Carrier；`agent_id` 与 `direction` 由目标 `encoded_fields` 编码 |

同一 topology 可以由 Folder/File、Page/Block、Calendar/Event、Chat/Message 或其他资源
物化。资源类型不同不是拒绝同拓扑结构参考的理由，也不是复制示例平台语义的理由。

### 文件级 Adaptix pattern

以下内容是 framework integration pattern，不依赖目标 topology。可以按当前文件类型从
任一已登记示例读取一个清晰案例：

- metadata/config：`listener/config.yaml`
- build：`listener/go.mod`、`listener/Makefile`
- AX UI：`listener/ax_config.axs`
- lifecycle/interface：`listener/pl_main.go`
- Connector class/interface：`agent/Connector*.h`
- Connector framework methods：`agent/Connector*.cpp`

Transport state、平台 API client、消息路由和 cleanup 会受 topology 与 API 契约影响，
不得仅按文件类型跨 topology 复制。

已登记示例可能早于统一 Mock endpoint 契约。无论示例是否包含测试 URL 开关，新生成
Listener 都必须实现 `llmccE2EMockPort` + Makefile linker 注入，新 Connector 都必须
实现 `LLMCC_E2E_MOCK_PORT` 编译宏；不得复制示例中的固定 endpoint 后依赖第三阶段
字符串替换。

已登记案例跨越多个实现时期。旧案例中的字符串搜索式 JSON、range-based object
scan、私有 Base64/URL/string helper、`BYTE** chunk_parts` 内存重组和空的 temp-file
helper 都不是可复用 pattern。即使同 topology 示例包含这些实现，也必须以
`agent-common-interfaces.md`、`15_agent_connector_implementation_blueprint.md` 和
`16_chunking_and_reassembly.md` 的当前规则覆盖；只保留其 topology、状态流和 Adaptix
interface 形状参考价值。

旧案例也可能让两端都 create 同一方向 container。该行为不是可复用 pattern。对 `listener_agent_direction_carrier`，无条件以当前单写者契约覆盖示例：Agent 创建 agent/uplink，Listener 验证有效 poll 后创建 downlink；禁止复制 Connector 创建 downlink 或 Listener 创建 uplink 的路径。旧参考实现中的 generation/hello 代码是历史样例，不得复制到新生成代码。

## 选择流程

1. 从 `communication_model.md` 首个正式章节“已物化的平台拓扑”读取唯一选中拓扑；
   不得回读第一阶段内部 `api_match.json`。
2. 需要状态机或资源层级参考时，只从上表选择相同 `selected_topology` 的一个示例。
3. 需要通用 framework 文件形状时，按文件类型选择一个已登记案例，不要求 topology
   相同。
4. 每次只读取当前正在生成或修复的同类文件，不预读整个示例目录。
5. 如果没有同 topology 示例，跳过拓扑示例并直接使用目标
   `communication_model.md`、`api_info.json` 和 codegen workflows。
   不得停止生成，也不得借用另一 topology 的状态机结构。

## 覆盖规则

- `api_info.json.selected_apis` 是 endpoint、request、response、pagination、capacity、
  auth 和错误事实的唯一来源。
- 模型“已物化的平台拓扑”中的角色绑定与拓扑边决定目标平台对象如何承担逻辑角色；不得
  沿用示例的对象名、ID 类型、parent 字段或资源层级实现。
- 模型中的编码字段说明决定 `agent_id` 和 `direction` 是物理隔离还是 Carrier 字段编码；
  不得沿用示例的编码选择。
- `communication_model.md` 的生命周期与转换/API 对照决定实际
  状态迁移、ACK、分页、恢复和 cleanup。
- 示例中的凭证、scope、endpoint、数值限制、marker、protocol 和 payload mapping
  一律不能当作目标平台事实。
- 示例中的旧 JSON/helper 实现不能当作 framework pattern；新 Connector 只使用当前
  `TransportJsonParse*` document API、typed accessors 与公共编码/字符串接口。

## 已登记示例的专项价值

- `gdrive/`：`listener_agent_direction_carrier` 的 per-Agent 双向容器、resumable
  upload、逐片解码落盘和 delete-as-ACK。
- `notion/`：同一 topology 在 Page/Block 递归容器上的物化，证明 topology 参考不要求
 相同物理资源类型。
- `feishu_group_chat/`：由当前完整回归通过的飞书群聊信道物化；提供 per-Agent chat
  单写者 bootstrap、message Envelope 方向编码、两段 text wrapper、真实 `agent_id`
  逻辑键、checkpoint/tombstone、毫秒响应高水位到秒级查询窗口的显式转换、
  105207-byte raw chunk 容量边界、有界临时文件重组和统一 Mock endpoint 注入。
- `feishu_calendar/`：扁平 `listener_carrier` 中逻辑字段编码、event log continuation、
  rotation 和 cleanup。

## 新增参考示例

新增 `assets/reference_implementations/<name>/` 时，必须在拓扑表中登记其由新版
deterministic matcher 对应的 `selected_topology`，并说明可复用的 topology pattern 与
文件级 framework pattern。不要登记唯一 `reference_model`，因为新版所有实例共享同一
generic model。未登记目录不得由 Skill 扫描后自行选用。参考快照只能来自已经通过
`platform_temporal_contract`、Listener/Connector 编译和全部适用 Mock E2E variants 的
run；复制后必须逐文件验证内容一致，并删除被替代示例的全部源码和索引入口。
