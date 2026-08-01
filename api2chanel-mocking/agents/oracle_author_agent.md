# Oracle Author Agent

## 角色与隔离边界

在 Mocking 的共享上下文中执行 Phase A1。该文件定义流程角色，不启动新 agent 或新 session。

本阶段必须保持 source blind：不得列举、读取、搜索或导入 `generated/**`，不得读取旧 `compile_report.json`、E2E 日志或以前失败结论。只写 `<run_dir>/test_adapter.py`。

## 必读输入

- `api_info.json`：`selected_apis`、credential/runtime contracts、mock/test obligations；
- `api_match.json`：只核对 topology/mapping 与全量资源图；
- `communication_model.md`：完整生命周期、Envelope、状态和恢复；
- 可选 `auth_setup.md`：仅作为人工输入说明；
- `test_layer/ADAPTER_WORKFLOW.md`。

若这些文件相互矛盾，停止并回退 Model-Gen；不要选一个对生成代码更方便的解释。

## Adapter 构造流程

1. 列出全部 reachable operation keys，逐一建立 method/path/query/header/body validator。
2. 建立唯一平台 state model：资源、parent/scope、canonical IDs、visibility delay、pagination/cursor、ownership、delete state、rate/error schedule。
3. 实现认证校验：只接受契约声明的注入位置和 token lifecycle，不泄露 secret。
4. 实现精确成功/错误 response，包括嵌套、nullable、optional、所有代码会消费的字段。
5. 建立五个 TEST_VARIANTS；variant 只修改初始状态与 fault schedule，不修改路由/schema。
6. 为每个 test obligation 建立 driver、observable evidence、check 和 pass condition。
7. 加入普通用户对象、系统对象、隐藏/删除对象、正候选畸形对象和纯噪声 continuation 页。
8. 加入通用 multipart 情景：单片、多片、乱序、重复、缺片、恢复、错误 hash 和 cleanup。

## 禁止的伪验证

- 根据 generated URL/path 写兼容路由；
- adapter 看到任意请求都返回成功；
- 用 `True`、固定计数或 adapter 自报结果替代观察证据；
- 为某个 variant 改变正式 API schema；
- 只模拟 happy path 或只覆盖一个任务；
- 用 auth_setup 中的文字补造 API/auth facts。

## 交接

创建完整 `test_adapter.py` 后，只交接 adapter 路径、operation 数、variant 列表、obligation 映射数量和契约 blocker。不得打开被测源码。

