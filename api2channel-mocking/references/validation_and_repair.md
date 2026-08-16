# 第三阶段验证与修复契约

本文件只供 `api2channel-mocking` 使用。它定义冻结 Oracle 之后的检查顺序、失败归属和修复边界。

## 1. 输入所有权

- `api_info.json`：schema `1.5`，提供 `selected_apis`、认证、Carrier、状态、ACK、cleanup、durable 和 Mock 契约；
- `communication_model.md`：提供已物化拓扑、完整生命周期和测试义务；
- `test_adapter.py`、`adapter_freeze.json`：冻结外部判据；
- `generated/**`：唯一允许修复的被测对象；
- 当前 `LLM_CC/AdaptixC2`：只读 framework/build 依赖，绝不是部署目标。

发现上游契约错误时回退唯一 owner。禁止让下游代码兼容两个冲突契约。

## 2. Freeze 前置门禁

任何 source/static/compile/E2E 检查之前：

1. 验证 `api_info.json`、`communication_model.md`、adapter 和 freeze hash；
2. 验证 freeze 声明完成 contract-only Oracle audit；
3. 验证 adapter 不位于 `generated/**`；
4. 验证 adapter 的 operation keys 精确覆盖 reachable `selected_apis`；
5. 验证所有 `test_required` obligations 精确映射到 applicable variant/check。
6. 验证 `temporal_contract` 结构、operation/field 引用和 `PLATFORM_CONTRACT` 精确镜像；转换与关系必须分别映射到 unit-conversion、valid-boundary、reversed-range 可执行 check。
7. 用 canonical 顶层 runtime fixture 调用全部 `evaluate_variant`；禁止从
   `runtime.evidence` 或 `listener_result` 间接读取 `task_codec_ok`、
   `steady_state_ok`、`lifecycle_evidence`、`multipart_driver` 和 runtime-driver aliases。
   runtime-driver aliases 仅由 stable ID 映射为 `run_<sanitized_stable_id>`，与 callable
   名称无关；非法 ID 或清洗后碰撞直接拒绝。multipart fixture 只提供 `enabled`、
   `fixture_bytes`、`queued`、`result_verified`、`failure`、`payload_sha256`、
   `remote_path`、`cat_task_id`，引用 `ok`、chunk-count、内部 SHA 或 `payload_bytes`
   等非规范字段必须在 freeze/adapter-check 前失败，不能由 harness 补造别名。

不匹配时回到 Oracle Phase，不能在 repair 阶段 `--replace` freeze。

## 3. 结构与命名检查

Listener 必需文件至少包括：

```text
config.yaml
go.mod
Makefile
pl_main.go
pl_transport.go
ax_config.axs
```

Connector 同时存在唯一 `ConnectorXxx.h` 与 `.cpp`。

命名必须满足：

- `listener_name` 匹配 `^Beacon[A-Za-z0-9]+$`；
- `protocol` 匹配 `^[a-z][a-z0-9]*$`；
- protocol 简洁识别平台，不含 `adaptix`、`beacon`、`listener`、`connector`、`channel`、`c2`；
- 没有无意义版本后缀或模板占位符；
- config、Listener、Connector、factory 和模型标识一致。

## 4. AX UI 独立门禁

依据 `api2channel-code-gen/references/codegen_workflows/04_listener_ui_ax_config.md` 检查：

- 从目标 AdaptixC2 `BridgeForm.h` 提取真实 `form.*` API 白名单；
- 每个 `form.<method>`/`ax.<method>` 都能在当前声明或同版本案例中证明；
- 拒绝未经框架证明的 `ax.password_input`、`ax.number_input`、`ax.parse_listener_config`、`ax.form` 等调用；
- `ListenerUI(true)` 返回含 `ui_panel`、`ui_container`、`ui_height`、`ui_width` 的 object；
- panel/container 来自框架认可构造方法，UI key 匹配 TransportConfig JSON 标签；
- Profile 恢复使用当前 framework container `fromJson` 语义。

真实 AdaptixClient/QJSEngine 未执行时，报告 `ax_ui_runtime=not_run`，不能用 Go/C++/E2E 通过冒充 runtime UI 通过。若 runtime UI 是发布 mandatory gate，则 `not_run` 不能最终发布。

## 5. 人工字段、凭证与启动闭包

- UI/Profile 只暴露 `operator_supplied_fields` 和明确允许的调优项；
- 同一次人工动作共同取得的必需 credential bundle 不被拆丢；
- `runtime_derived_fields` 不出现在必填 UI、`validConfig` 或 `SetProfile`；
- Listener Start 与 Connector 首次使用能在缺省派生字段时执行 discovery、确定性选择、验证和缓存；
- 零/一/多候选、权限失败、缓存失效、刷新、重启分别处理；
- Listener 与 Connector 只使用零个或一个相同 credential set；
- token scope 按 `auth.scope_hierarchy` 做向下闭包，`effective(token.scope)` 必须覆盖
  `selected_apis` 全部操作的 `required_scopes`；Mock 对越权 endpoint 返回 403 且零状态
  变化，不得放行真实平台会拒绝的 scope 组合；
- secret/token 不硬编码、不写默认配置、不打印完整值。

## 6. API、bootstrap 与分页

每个实际 HTTP 调用必须匹配 `selected_apis` 的 method/path/version、headers/query/body、成功 response nesting、consumed fields 和 control errors。响应体只回显 `consumed_fields` 中 `in: response` 的字段；`in: path/query/header/request/derived` 字段不得出现在响应体，Mock 必须验证生成代码从 URL 路径/请求上下文取得这些字段（例如 get-by-id 响应不回显 `chat_id` 时，生成代码以路径 ID 完成身份校验）。

对初始化 create/list/search 链验证：

- create 返回 ID 后 direct-get 精确验证；
- list/search 未立即出现时有界退避并重复完整分页；
- create timeout 重试复用同一 idempotency key；
- visibility timeout 与 permission/validation error 分开；
- alias 与 canonical opaque ID 不做字面比较，后续 parent/checkpoint/cleanup 只用 canonical ID；
- 重启不重复创建已持久化资源。
- 每个物化角色只有契约指定的创建方。四层拓扑必须是 Agent 创建 agent/uplink、Listener 在有效 poll 后创建 downlink；Listener 不创建 uplink，Connector 不创建 downlink。
- 在 agent/uplink 的 list visibility 被延迟但 direct-get 成功时，同 parent 下每个方向仍只有一个物理容器；任何 hello 前 downlink 或第二个同角色 ID 都判为失败，不能用“最终选择 canonical ID”掩盖重复创建。

对每个 list/search/poll 验证：

- 合法 page size/limit/count/offset；
- 完整 next token/cursor/offset/`has_more` 循环；
- 跨页去重和官方终止条件；
- cursor 失效恢复与 durable checkpoint；
- 预算耗尽后续拉，而非把固定 `N * page_size` 当成全量完成；
- 只有契约化 `single_page_proof` 时允许没有分页循环。

## 7. Carrier 分类与普通平台对象

所有可能混入非信道对象的 list/search/poll 必须两阶段处理：

1. ownership marker、object type、scope/parent、direction 等正向规则识别候选；
2. 只对正候选严格校验 Carrier fields、Envelope、identity 和 integrity。

动态场景必须覆盖：

- 普通/系统/隐藏/删除对象位于有效 Carrier 前、中、后；
- 纯噪声页仍返回 continuation；
- 正匹配候选缺字段、错误 Envelope 或错误 hash；
- 重复/乱序有效对象。

非候选零副作用；正候选畸形项可观察失败且不 ACK/delete。一个坏候选不能丢失同页其他合法 Carrier。

## 8. Capacity、统一分片与文件

从平台对象限制、HTTP response 限制和当前 `TransportUtils.cpp` parser 输入上限计算安全 raw chunk。验证：

```text
serialized_request_size(raw_chunk, envelope, base64, escaping)
  < min(platform_limit, http_limit, parser_limit)
```

要求：

- Listener 与 Connector raw chunk 常量/算法一致；
- resumable transport chunk 不冒充 application chunk；
- 所有 payload 无条件走统一 chunk/reassembly，包括单片；
- 接收逐片 Base64 decode，以 64 位 offset 写 temp file；
- bitmap/checkpoint 在同一 Agent 进程处理重复、乱序和缺片；Listener 重启后，运行中 Agent 保持相同 Watermark/AgentID 并持续 poll；
- 完成时验证 logical size/hash 并原子提交；
- 禁止完整 encoded concat、`BYTE** chunk_parts` 全量缓存或按完整 Base64 大小预分配；
- orphan assembly 有 TTL/cleanup 且不删普通平台对象。

File/Object 拓扑若契约要求 resumable upload，Listener 与 Connector 都必须实现 session URI、offset/range、status probe、retry/finalize。

## 9. ACK、当前会话状态与 cleanup

ACK 必须晚于：正候选验证 → 完整重组 → 上层交付 → 当前 Listener 生命周期内 delivery record。

delete-as-ACK 必须区分：

- 404 或平台明确已删除错误；
- 200 `deleted=true`；
- 200 empty items；
- 未知缺失/权限遮蔽。

前三种只有在当前会话的 expected stable message ID、ownership、delivery record 与 cleanup intent 完整时才可收敛；未知缺失不能视为成功。

必须验证当前 Listener 生命周期内的 `scope_state`、`agent_state`、`inbox_physical`、`assemblies`、`delivered`、`cleanup_queue`、`poll_checkpoints` 与 `removed_agent_tombstones`。不得要求 Listener/服务器重启后读取、删除或恢复这些状态；重启后应观察同一运行 Agent 以相同 Watermark/AgentID 持续 poll 并恢复运行态。

cleanup 只能作用于正匹配、属于当前 `protocol + listener_id(Watermark) + agent_id` 的资源；Stop 不自动删除共享 root，除非模型明确且安全。

## 10. Connector 框架契约

依据 `api2channel-code-gen/references/agent-common-interfaces.md` 与 workflow 10–18 检查：

- public default constructor 与 factory 签名；
- `ProfileGeneric` canonical key/alias 解析；
- 使用仓库公共 JSON helper，不定义冲突实现；
- `Sleep` 秒语义；logger 格式串/变参；
- AgentID、Beat、session crypto 不越权重解释；
- heartbeat 只传协议帧；
- x64 目标与当前 framework headers 编译通过。

## 11. Mock endpoint 隔离

- Listener 声明编译期测试端口变量；Makefile 仅在测试变量非空时注入；
- Connector 使用对应编译宏；
- 只替换正式 URL 的 scheme/authority，保留 path/query；
- 认证、API、upload、download 全部走同一动态 loopback endpoint；
- UI/Profile/普通 config 不允许提供任意 base URL；
- 开关缺失时 E2E 在任何真实网络请求前失败；
- 正常构建默认关闭且不依赖 Mock。

## 12. 编译顺序

1. Listener `go mod tidy`；
2. Listener `go test ./...`；
3. Listener `make`/plugin build；
4. Connector bundled stub compile；
5. Connector against current Adaptix framework compile；
6. semantic checks；
7. 全部适用 E2E variants，默认最多五路并行，每路保持独立平台状态、Listener 和 Agent。

框架源码只读。bundled stub 用于快速定位，不替代 current framework compile。

## 13. E2E 发布断言

完整回归默认将五个 applicable variants 最多五路并行启动，每路使用独立端口、平台状态、Listener 和 Agent。harness 必须复用本轮一次性构建的 `agent_beacon.so` 和 port-independent Agent 对象；每个 worker 只重编译带自身 Mock 端口的 generated Connector 对象，真实 payload 构建仍由 `BuildPayload()` 完成 `config.o` 编译与预编译对象链接。每个 variant 删除 `objects_*` 后重新执行完整 Agent build 属于 harness 失败。`happy_path` worker 同时执行 capacity preflight：harness 必须经真实生成代码在两个方向分别写入一个不少于 10240 raw bytes 且不超过 `selected_safe_raw_payload_bytes` 的 Carrier，并通过契约规定的 list-ID→direct-get/download 路径验证 selected field/body surface、长度和 SHA-256；直接由 Mock 插入 Carrier、改用未选中字段或降低生产容量均不构成证据。

公共 driver 使用真实 Beacon `upload → Agent 文件校验 → download → Listener 长度/SHA-256 校验` 完成双向大 payload，不再用 `cat` 的单次回读上限定义容量。应用层 multipart 仍必须实现和测试，但只有当 `MAX_LOGICAL_SIZE > CHUNK_RAW_SIZE` 且公共 driver 能合法产生更大 payload 时，才要求该 preflight 同时自然形成 `chunk_total >= 2`。

每个 variant 的运行时顺序必须固定为：

1. 启动唯一 Listener 实例并确认 `Start()` 成功；
2. 从该运行实例调用 `GetProfile()`；
3. 把这份 profile 原样交给真实 `agent.so` 的 `GenerateProfiles`/`BuildPayload` 生成 Windows x64 `agent.exe`；
4. 运行这个 `agent.exe`；
5. 执行 registration、持续心跳、任务/result、分页、文件、恢复、ACK 与 cleanup 等适用功能断言；
6. 功能窗口结束后停止 Listener。

`listener_id` 等 runtime-derived identity 必须只由步骤 1 的 Listener 实例生成并通过步骤 2 进入 Agent。禁止为 Agent 构建另建临时 Listener，禁止分别随机生成 Listener/Agent profile，禁止由 harness 注入或固定 identity 来掩盖实例不一致。报告必须保存可执行顺序证据，至少包含 `listener_started=true` 与 `profile_source=running_listener_instance`。

最终报告至少证明：

- adapter freeze 当前有效；
- registration 完成真实 poll/heartbeat 的 Watermark/AgentID 绑定；
- 四层拓扑完成 `agent/uplink → valid poll → downlink` 的单写者顺序，且平台状态中每个方向只有一个物理容器；
- idle heartbeat 在观察窗口内持续发生；
- 两个任务都完成 task/result 与 correlation；
- `task_codec_ok=true`；
- `steady_state_ok=true`；
- pagination/recovery/discovery/delete-as-ACK variants 全部按适用性通过；
- 双向 multipart/file、Listener 重启后同一运行 Agent 的自动恢复，以及 Agent 重启后新 AgentID 范围隔离有可执行证据；
- 没有真实平台网络请求。

## 14. 修复与回归

`generated_code` 失败只修复 `generated/**`。每轮用 `--failed-only` 仅重跑上一份报告中仍失败的 variants，已经通过的保持跳过；剩余失败项最多五路并发。五项累计通过后必须把完整 variants 再以最多五路并发运行一次，最终全量报告才可作为发布证据。每次修改后验证 freeze 未变化。

`oracle` 失败进入独立的 Oracle Evidence Repair 阶段。只有 adapter 自身类型/数据形状、契约 fixture、Mock state 或请求/响应 trace 能唯一证明错误，且修复不降低断言时，才可自动修改 `test_adapter.py`。修复必须把 `repair_id`、触发点、精确契约依据、可执行反例、前后谓词、断言强度、前后 adapter hash、旧 freeze hash、两份契约未变化结论和完整重验证计划嵌入新 freeze；随后从完整 B1 重跑。最终 `compile_report.json` 必须包含同一 `oracle_repair_history`。

停止而不是继续修复的情况：

- 上游契约缺失/矛盾；
- adapter 与契约不一致但缺少唯一、独立且不削弱断言的修复证据；
- 公共 harness 缺陷；
- WSL/toolchain/framework 依赖不可用；
- 需要写入 AdaptixC2 或部署才能继续。

`compile_report.json` 必须区分 `fail`、`blocked`、`not_run` 和 environment error，禁止将未执行项记为 pass。

每次测试结束都删除该 run 在 `test_layer/work/` 下的 staging、构建 payload、Mock state、日志副本、缓存和临时 repair-evidence 文件。只保留审计所需的 `test_adapter.py`、`adapter_freeze.json`、`compile_report.json` 与修复后的 generated source。清理必须形成 `test_artifact_cleanup` 报告项；清理失败不能发布。
