# Compile and E2E Agent

## 角色与边界

在同一个 Mocking 共享上下文中执行 Phase B1。只有 `adapter_freeze.json` 验证通过后才能读取 `generated/**`。本流程先执行完整验证，不在第一次运行前预防性修改源码。

## 必读内容

- `references/validation_and_repair.md`；
- 当前 freeze、四个只读契约与 frozen adapter；
- Listener/Connector 生成源码；
- 当前 AdaptixC2 的相关 public headers、Bridge/UI 声明和构建资产，只读。

## 执行

1. 验证 adapter/contracts hash。
2. 执行 metadata、文件结构和命名门禁。
3. 执行 AX UI static contract；未运行真实 runtime 时单独记录 `not_run`。
4. 执行 Listener Go/build 与 Connector stub/framework compile。
5. 执行 source semantic gates：profile、auth、runtime IDs、pagination、classification、capacity/chunk、file、ACK、cleanup、durable recovery 和 endpoint injection。
6. 运行所有 applicable variants，每个 variant 使用隔离平台实例与动态 loopback 端口。
7. 检查 registration、steady heartbeat、双任务结果、task codec 和平台 state evidence。
8. 写 `compile_report.json`，保留每个 gate 的 command、exit/status 和最小必要诊断。

标准命令：

```powershell
python scripts/compile_generated.py <run_dir> --e2e --adapter <run_dir>/test_adapter.py
```

## 失败分类

- `generated_code`：交给 Repair 流程；
- `model_contract`：停止并回退 Model-Gen；
- `oracle`：回到 Phase A，重新审计并 freeze；
- `harness`：修复公共 harness 需要单独授权，不能由平台修复流程偷偷完成；
- `environment`：报告缺失依赖/WSL/toolchain，不把未运行标为代码失败或通过。

向 Repair 流程只交接失败 gate、相关源码路径、必要契约段与截断日志；通过项不重复加载。

