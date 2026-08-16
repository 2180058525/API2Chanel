# 任务：第三方 API 客户端

## 目标文件

通常为 `beacon_listener_<protocol>/pl_client.go` 或其他 `pl_<service>client.go`。

## 目标

实现 listener 传输使用的服务 API 包装器。实现必须由 `api_info.json.selected_apis`、`carrier_contract` 和 `limits` 派生的逻辑 `ApiContractSpec` 驱动，而非基于平台特定的假设。不得要求或生成独立 ApiContractSpec 文件。

## 必需职责

- 为选定的通道操作构建 HTTP 请求：
  - 创建/写入消息
  - 列表/搜索消息
  - 读取/详情消息（如需要）
  - 更新/追加消息（如需要）
  - 删除/确认消息
  - 验证访问权限
- 根据 `api_info.json.credential_model`、`auth.credential_use_contract` 和 selected API
  contracts 实现凭证取得后的认证、token 注入、刷新与失败恢复；不得读取
  `auth_setup.md`。
- token scope 校验使用闭包语义：以 token 实际返回的 scope 为 `S`，按
  `auth.scope_hierarchy` 计算 `effective(S)`（高级 scope 覆盖已登记的低级 subset），
  要求 `effective(S)` 覆盖全部 selected operations 的 `required_scopes`；禁止逐字
  精确匹配。首次 refresh 后、每次 refresh 后与 403 观察后都做覆盖预检，未覆盖时
  快速失败并提示重新授权，不得进入重试循环。
- 为 `credential_model.runtime_derived_fields` 实现 credential introspection、self/default/primary、list/search、create 与 verify 包装器，并返回解析出的 token、identity 和资源 ID。
- 使用统一 `pagination` 契约构造请求并尊重包含/排除边界；`request_mode=explicit` 时原样使用 `chosen_page_size`，`request_mode=omit` 时省略该参数。`page_size`/`limit`/批大小不得低于官方最小值或高于最大值，即使调用方只需要一个结果。
- 为所有可能超过单页的 list/search/poll 实现完整分页和游标循环，直到 next token 为空、`has_more=false`、offset 到达总数或契约定义的等效终止条件。
- 跨页按稳定对象 ID/消息 ID 去重，并处理空页后仍存在 next token、重复/循环 cursor、cursor 过期、页间新增删除和单轮预算耗尽。按契约 `page_budget` 保存 continuation token、high-water time/ID 与 dedupe state；cursor 过期时执行契约化的有界回扫，offset 漂移时使用稳定排序与重叠窗口去重，不得静默截断。
- 分页事实只读取 `pagination`；按结构化 `checkpoint_model` 在页面处理及 ack 成功后更新当前进程状态，并实现 `process_restart_behavior`：Listener 重启后清空进程内 checkpoint，但保持 Watermark/AgentID 匹配并在下一次 Agent poll 后重新扫描。只在同一进程内通过 bounded rescan + stable-ID dedupe 收敛。
- 仅当契约含 `pagination_required=false` 和可验证的 `single_page_proof` 时允许单页实现。
- 为文档中标记为可重试的状态码实现重试/退避。
- 为 create 后的 discovery visibility 实现独立 helper：direct get/read 验证成功后，按 `visibility_after_create` 契约执行有抖动的有界退避和完整分页 list/search。区分“对象不存在”“对象存在但索引未可见”“权限不足”“marker/ownership 冲突”；不得把索引暂未可见当成 create 失败，也不得在 visibility retry 中再次 POST create。
- 向传输代码返回有用的对象 ID 和时间戳。
- 严格按 consumed field 的 `in` 来源实现读取：`in: response` 才从响应体解析；`in: path` 的字段从 URL 路径模板取值并直接用作对象身份，绝不等待响应回显；get/detail 类接口响应不回显路径参数 ID 时（如 get-chat 不回显 `chat_id`），API client 必须用请求路径中的已知 ID 补齐返回的对象身份，使上层 direct-get 校验可完成，不得把空 ID 当作验证失败。
- 时间值连同契约规定的原生表示/单位返回；checkpoint 保留原生单位，调用其他 API 时只通过 `temporal_contract.conversions` 显式转换。发送前验证全部 `relations`，反向/非法范围本地失败且不发 HTTP。
- File/Object模型必须实现root resolve/verify、parent-scoped child-folder list/find/create、direction-folder message list/create/read/delete、Agent-folder递归cleanup或后代完整分页删除；不得只实现shared-root file list。
- 必须使用 `capacity_selection.selected_payload_binding` 指定的真实承载 surface。list/search 可以只取得 stable ID 与 routing metadata，随后按 bounded direct-get/download 读取正文；不得因为列表 JSON 已包含一个小 property 就改用该字段承载 payload。
- 选中 raw/media body 时，metadata JSON parser 与正文 stream 分离，按长度循环读写并验证 SHA-256；正文不经过 JSON/Base64-in-field 路径，除非发布契约明确如此规定。
- 若upload contract支持resumable，优先实现session initiation、session URI解析、合法chunk size/alignment、offset/range progress、status probe、retry/expiry和finalize。使用SDK resumable helper时仍要显式设置契约允许的chunk size并验证progress/final success；应用层message chunking不构成使用simple upload的理由。

## 请求别名与 canonical ID

某些 API 在请求中接受特殊别名，但响应会返回 opaque canonical ID。例如 Google
Drive 接受 `"root"` 作为 parent/file 请求值，而 `File.parents[]` 返回账户根目录的
真实 ID。对这类 operation：

1. 把 alias 只视为请求边界的 selector，不得当作稳定 resource ID 持久化或与响应
   字段做字面比较。
2. 通过 self/root resolve、alias direct-get、或由 alias-scoped list/create 响应取得
   canonical ID；验证来源、类型、owner/account 后缓存该 ID。
3. 后续 create、list、direct-get、parent 校验、checkpoint 和 cleanup 全部使用
   canonical ID。若 API 必须继续发送 alias，请在请求编码边界显式转换，但本地状态
   仍保存 canonical ID。
4. create response、list response 与随后 direct-get 的 parent/scope 字段必须按
   canonical ID 比较。禁止 `response.parents[0] == "root"` 一类检查。
5. 如果平台无法返回 canonical ID，只允许用 alias-scoped 请求本身提供的 provenance
   证明 scope，并在契约中写明；不得退化为“任意非空 parent 都算匹配”。

## 认证规则

- API key、bearer token、OAuth refresh token、app 凭据和其他密钥来自 `TransportConfig`。
- 只有 `operator_supplied_fields` 中的根凭证来自 `TransportConfig`。能够由根凭证换取的 bearer/access token 必须在运行时获取、缓存和刷新，不得要求用户同时输入。
- 按 selected API request contract 使用 acquisition group 的全部必需 credential 字段；例如同一次 app/client 创建下载得到的 `client_id` 与 `client_secret` 都必须编码进 token request。不得把“官方字段可选”直接等同于“所选 credential 实例可省略”；严格 mock/真实探测要求时保留它。
- Token 刷新端点通常需要 `application/x-www-form-urlencoded`。
- JSON API 调用通常需要 `application/json`。
- 当认证流程支持刷新时，在 401/403 后刷新认证后重试一次。
- 绝不记录完整的 token/密钥。只记录长度、前缀、状态码或脱敏的 ID。

## HTTP 规则

- 在 API client 包内声明 `var llmccE2EMockPort string`，缺省为空，并集中实现 endpoint
  选择 helper。空值时返回正式 URL；非空时严格解析十进制端口 `1..65535`，把正式 URL
  的 scheme/authority 替换为 `http://127.0.0.1:<port>`，保留 path、raw query 与
  fragment 以外的请求语义。所有认证、API、upload/download endpoint 都必须经过该
  helper，不能只覆盖主 API。
- `llmccE2EMockPort` 只能由测试构建的 linker `-X` 注入；不得从 Listener config、
  Profile、UI 或一般环境变量读取 host/base URL。非法测试端口必须在发出请求前明确
  失败，不能回退真实平台。
- 始终检查状态码。
- 除非 API 契约将某个状态标记为幂等成功（例如 delete ack 返回 404），否则将任何非 2xx 视为错误。
- 对删除后的单对象读取不要强制 `len(items)==1`。按契约将 HTTP 404/平台已删除错误映射为 `absent`，将 HTTP 200 且目标项 `deleted=true` 映射为 `deleted_tombstone`，将 HTTP 200 且 `data.items=[]` 映射为 `absent`，正常对象映射为 `present`；多于一个不符合契约的目标或畸形响应仍返回错误。API client 只报告 typed observation，不自行决定 ACK 成功，调用方必须结合 durable expected ID、ownership 与 ACK/cleanup intent 判定。
- 读取错误响应体并将其包含在返回的错误中，但要脱敏密钥信息。
- 支持空的成功响应体，如 204。
- 处理 `nextPageToken`、cursor、offset、since、sync token 或等效的分页方式。
- 对于 list/search，当 API 允许时支持按元数据、真实 `AgentID`、时间戳或资源 ID 过滤。

## 列表条目的两阶段分类

对可能同时返回信道 Carrier 与平台无关对象的 list/search/poll，不得先把每个条目
反序列化成完整 Carrier 后统一做 required-field 校验。必须按
`carrier_contract.list_item_classification` 实现：

1. **平台候选识别**：只解析翻页、条目边界、稳定对象 ID，以及 ownership marker、
   object type、direction、parent/scope 等候选 discriminator。契约允许时，从请求
   path/container scope 派生父级字段，不要求每个条目重复返回。
2. **Carrier 严格校验**：仅对正匹配本信道的候选解析并严格验证
   `carrier_required_fields`、Envelope、身份、路由、完整性、crypto/hash 和 TTL。

契约证明为非候选的系统消息、用户内容、审计/控制记录、墓碑、隐藏/删除对象、
无关文件、事件、页面或其他平台对象类型必须忽略，且不得 ACK、delete、update、
推进 checkpoint 中的 Carrier 状态或写入 Carrier dedupe 集。非候选缺少 carrier-only
字段不是响应错误，不得使整页失败。正匹配候选缺少必需字段或 Envelope 畸形时必须
返回严格错误或隔离，并保持未 ACK、未删除；不得把它伪装成普通噪声。不能安全分类
的条目按 `unclassified_item_policy` 处理，禁止猜测。

即使当前页只含非候选，也必须依据平台 continuation 字段继续翻页；不得把
“本页无 Carrier”误当成“列表结束”。

## 数据模型规则

- 对稳定字段使用结构化的 Go 类型。
- 对可能变化的服务特定元数据使用 `map[string]any` 或原始 JSON。
- 保留用于确认/删除/更新的外部对象 ID。
- 如果生命周期逻辑需要，保留创建/更新时间戳。
- 对自动发现的资源返回稳定 ID 和可验证的协议专用标记；多候选时按契约精确匹配或返回歧义错误，不得取列表第一项。

## 常见错误

- 为每个平台硬编码一个 OAuth 提供商的 token 端点。
- 假设 JSON 字段顺序固定。
- 假设所有 API 都返回 `items`。
- 当响应经过美化打印或有空白字符时失败。
- 忽略分页，只读取第一页。
- 为了只验证一个对象而发送低于 API 最小值的 `page_size=1`/`limit=1`。
- 在首个非空页、首个匹配项或单轮预算结束后丢弃尚未遍历的页面。
- 对列表内所有平台条目直接执行 Carrier required-field 校验，导致系统消息或其他
  无关对象缺少 carrier-only 字段时整页失败。
- 因某页只有非候选对象而提前停止 pagination，漏掉后续页的有效 Carrier。
- 对非候选对象执行 ACK/delete/update，或把正匹配但畸形的 Carrier 静默当作噪声。
- create 成功后立即 list/search 一次，因暂未命中就让 Listener `Start` 失败。
- 用固定页数扫描创建时间升序列表，却声称一定能找到位于尾部的新对象。
- 把 response 毫秒时间戳直接传给秒级 query、按十位/十三位猜单位、忽略 RFC3339 offset，或未验证 end/start 与 max/min 顺序。
- 为了省去 discovery 实现而把可派生 token、tenant ID 或 container ID 改成必填配置。
- 把请求别名当作响应 canonical ID 比较，导致 create 成功、direct-get 成功但资源
  验证失败，或重启后无法发现已有资源并重复创建。
- 把 `in: path` 的路径参数 ID 当作响应体字段解析，导致 get-by-id 返回空身份、direct-get 校验永远失败（如飞书 get-chat 不回显 `chat_id` 的回归）。
