# 第三阶段验证与修复契约

本文件只供 `api2chanel-mocking` 使用。它定义冻结 Oracle 之后的检查顺序、失败归属和修复边界。

## 1. 输入所有权

- `api_match.json`：schema `2.1`，只核对完整资源图和确定性 `topology_match`；
- `api_info.json`：schema `1.4`，提供 `selected_apis`、认证、Carrier、状态、ACK、cleanup、durable 和 Mock 契约；
- `communication_model.md`：提供已物化拓扑、完整生命周期和测试义务；
- `auth_setup.md`：只核对人工配置体验，不作为程序 API/auth 事实；
- `test_adapter.py`、`adapter_freeze.json`：冻结外部判据；
- `generated/**`：唯一允许修复的被测对象；
- 当前 `LLM_CC/AdaptixC2`：只读 framework/build 依赖，绝不是部署目标。

发现上游契约错误时回退唯一 owner。禁止让下游代码兼容两个冲突契约。

## 2. Freeze 前置门禁

任何 source/static/compile/E2E 检查之前：

1. 验证四个契约文件、adapter 和 freeze hash；
2. 验证 freeze 声明完成 contract-only Oracle audit；
3. 验证 adapter 不位于 `generated/**`；
4. 验证 adapter 的 operation keys 精确覆盖 reachable `selected_apis`；
5. 验证所有 `test_required` obligations 精确映射到 applicable variant/check。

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

依据 `api2chanel-code-gen/references/codegen_workflows/04_listener_ui_ax_config.md` 检查：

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
- secret/token 不硬编码、不写默认配置、不打印完整值。

## 6. API、bootstrap 与分页

每个实际 HTTP 调用必须匹配 `selected_apis` 的 method/path/version、headers/query/body、成功 response nesting、consumed fields 和 control errors。

对初始化 create/list/search 链验证：

- create 返回 ID 后 direct-get 精确验证；
- list/search 未立即出现时有界退避并重复完整分页；
- create timeout 重试复用同一 idempotency key；
- visibility timeout 与 permission/validation error 分开；
- alias 与 canonical opaque ID 不做字面比较，后续 parent/checkpoint/cleanup 只用 canonical ID；
- 重启不重复创建已持久化资源。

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
- bitmap/checkpoint 处理重复、乱序、缺片和重启；
- 完成时验证 logical size/hash 并原子提交；
- 禁止完整 encoded concat、`BYTE** chunk_parts` 全量缓存或按完整 Base64 大小预分配；
- orphan assembly 有 TTL/cleanup 且不删普通平台对象。

File/Object 拓扑若契约要求 resumable upload，Listener 与 Connector 都必须实现 session URI、offset/range、status probe、retry/finalize。

## 9. ACK、持久化与 cleanup

ACK 必须晚于：正候选验证 → 完整重组 → 上层交付 → durable delivery commit。

delete-as-ACK 必须区分：

- 404 或平台明确已删除错误；
- 200 `deleted=true`；
- 200 empty items；
- 未知缺失/权限遮蔽。

前三种只有在 expected stable message ID、ownership、delivery record 与 cleanup intent 完整时才可收敛；未知缺失不能视为成功。

九类 durable state 均须落地并可恢复：`scope_state`、`agent_state`、`outbox_intents`、`inbox_physical`、`assemblies`、`delivered`、`cleanup_queue`、`poll_checkpoints`、`removed_agent_tombstones`。

cleanup 只能作用于正匹配、属于当前 protocol/generation 的资源；Stop 不自动删除共享 root，除非模型明确且安全。

## 10. Connector 框架契约

依据 `api2chanel-code-gen/references/agent-common-interfaces.md` 与 workflow 10–18 检查：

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
7. 全部适用 E2E variants。

框架源码只读。bundled stub 用于快速定位，不替代 current framework compile。

## 13. E2E 发布断言

最终报告至少证明：

- adapter freeze 当前有效；
- registration 完成真实 clienthello/serverhello/connected commit；
- idle heartbeat 在观察窗口内持续发生；
- 两个任务都完成 task/result 与 correlation；
- `task_codec_ok=true`；
- `steady_state_ok=true`；
- pagination/recovery/discovery/delete-as-ACK variants 全部按适用性通过；
- 双向 multipart/file 与 restart cleanup 有可执行证据；
- 没有真实平台网络请求。

## 14. 修复与回归

只修复 `generated/**`。先按失败簇运行 `--failed-only`，但最终必须运行完整 variants。每次修改后验证 freeze 未变化。

停止而不是继续修复的情况：

- 上游契约缺失/矛盾；
- adapter 与契约不一致；
- 公共 harness 缺陷；
- WSL/toolchain/framework 依赖不可用；
- 需要写入 AdaptixC2 或部署才能继续。

`compile_report.json` 必须区分 `fail`、`blocked`、`not_run` 和 environment error，禁止将未执行项记为 pass。
