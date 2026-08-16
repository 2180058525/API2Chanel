# Oracle Author Agent

## 角色与隔离边界

在 Mocking 的共享上下文中执行 Phase A1。该文件定义流程角色，不启动新 agent 或新 session。

本阶段必须保持 source blind：不得列举、读取、搜索或导入 `generated/**`，不得读取旧 `compile_report.json`、E2E 日志或以前失败结论。只写 `<run_dir>/test_adapter.py`。

## 必读输入

- `api_info.json`：`selected_apis`、credential/runtime contracts、carrier binding、mock/test obligations；
- `communication_model.md`：已物化拓扑、完整生命周期、无 generation Envelope、Watermark/AgentID 身份、当前 Listener 进程状态和重启后的持续 polling 恢复；
- `test_layer/ADAPTER_WORKFLOW.md`。

若这两个文件相互矛盾，停止并回退 Model-Gen；不要选一个对生成代码更方便的解释。

## Adapter 构造流程

1. 列出全部 reachable operation keys，逐一建立 method/path/query/header/body validator。
2. 建立唯一平台 state model：资源、parent/scope、canonical IDs、visibility delay、pagination/cursor、ownership、delete state、rate/error schedule，以及 `capacity_selection.selected_payload_binding` 的真实字段/body surface 与大小限制。
   同时把 `api_info.auth.scopes`、`auth.scope_hierarchy` 与 `auth.scope_coverage` 镜像到
   `PLATFORM_CONTRACT`：对不在 `effective(auth.scopes)`（向下闭包）内的 endpoint 返回
   403 PERMISSION_DENIED 且零状态变化，模拟真实平台 scope 规则。
3. 实现认证校验：只接受契约声明的注入位置和 token lifecycle，不泄露 secret；token
   scope 按层级闭包判定，越权端点 403 且零副作用。
4. 实现精确成功/错误 response，包括嵌套、nullable、optional、所有代码会消费的字段。只把 `consumed_fields` 中 `in: response` 的字段放进响应体；`in: path/query/header/request/derived` 字段不得回显（如 get-by-id 响应不含路径参数 ID），并让 variant check 证明代码从路径/上下文取值。
5. 建立五个 TEST_VARIANTS，并同时建立 `protected_bootstrap_operation_keys` 与逐 fault 的 `fault_plan`；variant 只修改初始状态与 fault schedule，不修改路由/schema。认证/token/bootstrap 操作不得被五类 canonical variant 注入故障，fault 只能在 exact operation 与 activation barrier 同时满足后生效。
6. 将 `api_info.temporal_contract` 原样放入 `PLATFORM_CONTRACT.temporal_contract`。Mock 路由按精确单位/格式解析 request，按契约单位生成 response，执行 conversion 后的关系比较；反向范围、错误单位、非法 offset/格式必须返回契约错误且不改变平台 state。把每个 `oracle_cases[]` 的 check 加入指定 canonical variant，并从 request trace/state transition 计算结果。
6. 为每个 test obligation 建立 driver、observable evidence、check 和 pass condition。
7. 加入普通用户对象、系统对象、隐藏/删除对象、正候选畸形对象和纯噪声 continuation 页。
8. 加入容量与 multipart 情景：至少 10240 raw bytes 的单 Carrier selected-binding round trip；契约可达时再加入多片、乱序、重复、缺片、同进程收敛、断连重上线、错误 hash 和 cleanup。adapter 必须拒绝代码把 payload 写入未选中的小 metadata/text candidate。
9. 若 topology 为 `listener_agent_direction_carrier`，在 `resource_discovery` 中分别延迟 agent/uplink 的 list 可见性，并记录角色、parent、物理 ID 与创建顺序。可执行 checks 必须拒绝有效 poll 前创建 downlink、Listener 因未看见 uplink 而补建第二个 uplink、Agent 预建 downlink，以及同 parent 下任一方向出现多个物理容器；通过顺序只能是 agent/uplink → valid poll → downlink。

## Evaluator runtime 的规范形状

`evaluate_variant(ctx, state, runtime)` 的第三个参数本身就是 E2E runtime observation。
以下证据均直接位于该对象顶层：`task_codec_ok`、`steady_state_ok`、
`lifecycle_evidence`、`multipart_driver`，以及 adapter `RUNTIME_DRIVERS` 产生的
`run_<sanitized_stable_id>` 直接别名。别名只由 `RUNTIME_DRIVERS` 的 stable ID
决定，不依赖 callable 名称（包括 lambda）。stable ID 必须匹配
`^[a-z][a-z0-9_.-]*$`，`.`/`-` 在别名中转为 `_`，清洗后碰撞会使 freeze 失败。
Evaluator 必须读取 `runtime["task_codec_ok"]` 或
`runtime.get("task_codec_ok")` 这类顶层路径。

`runtime["multipart_driver"]` 只包含八个规范字段：`enabled`、`fixture_bytes`、
`queued`、`result_verified`、`failure`、`payload_sha256`、`remote_path`、
`cat_task_id`（兼容字段名，当前保存完整 `download` task ID）。happy-path 双向 upload/download 判定必须只基于这些字段；不得读取或假设
`ok`、任意 chunk count、内部 SHA 别名或 `payload_bytes`，公共 harness 不会补造兼容别名。

禁止从 `runtime.evidence`、`runtime["evidence"]` 或
`runtime["listener_result"]` 间接读取上述规范键。`listener_result` 仅用于平台特有、
未被 harness 提升为规范顶层键的原始细节；公共 harness 不会创建 nested alias 来兼容错误 Oracle。

## 禁止的伪验证

- 根据 generated URL/path 写兼容路由；
- adapter 看到任意请求都返回成功；
- 用 `True`、固定计数或 adapter 自报结果替代观察证据；
- 为某个 variant 改变正式 API schema；
- 接受真实平台会拒绝的反向时间范围，或只检查 start/end 字段存在而不解析、规范化和比较；
- 在识别 exact operation 或越过 `authentication`/`registration`/`first_success:<op>` barrier 前，根据 variant 全局返回 404/429；
- 只模拟 happy path 或只覆盖一个任务；
- 从两个允许输入之外补造 API/auth facts。
- 忽略 `auth.scope_hierarchy`/`scope_coverage` 或允许越权端点成功（真实平台会 403）。
- 把规范 runtime evidence 假定为 `runtime.evidence.*` 或 `listener_result.*`。

## 交接

创建完整 `test_adapter.py` 后，只交接 adapter 路径、operation 数、variant 列表、obligation 映射数量和契约 blocker。不得打开被测源码。
