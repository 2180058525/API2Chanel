# Compile and E2E Agent

## 角色与边界

在同一个 Mocking 共享上下文中执行 Phase B1。只有 `adapter_freeze.json` 验证通过后才能读取 `generated/**`。本流程先执行完整验证，不在第一次运行前预防性修改源码。

## 必读内容

- `references/validation_and_repair.md`；
- 当前 freeze、`api_info.json`、`communication_model.md` 与 frozen adapter；
- Listener/Connector 生成源码；
- 当前 AdaptixC2 的相关 public headers、Bridge/UI 声明和构建资产，只读。

## 执行

1. 验证 adapter/contracts hash。
2. 执行 metadata、文件结构和命名门禁。
3. 执行 AX UI static contract；未运行真实 runtime 时单独记录 `not_run`。
4. 执行 Listener Go/build 与 Connector stub/framework compile。
5. 执行 source semantic gates：canonical protocol/name identity、Connector AgentID 必须来自 `agent->info->agent_id` 且不得解析 encrypted beat[4..7]、ListenerID 必须来自 `TransportProfile.Watermark`、profile、auth、runtime IDs、pagination、classification、capacity/chunk、file、ACK、cleanup、Listener 重启后的持续 polling 恢复、无 generation 字段和 endpoint injection；容量 gate 必须证明 `CHUNK_RAW_SIZE >= 10240`、使用 selected binding 且没有回退到未选中小字段；四层拓扑还必须证明 Listener 无 uplink create、Connector 无 downlink create。
6. 单独报告 platform temporal contract：freeze 已验证完整字段/转换/关系，E2E 指定 variant 必须观察合法转换、合法边界与反向范围拒绝；不得用仅检查 `Connector::Sleep` 的秒语义代替平台 API 时间语义。
6. 五个 applicable variants 默认最多五路并发启动；每路使用独立端口、平台状态、Listener 和 Agent。公共 `agent_beacon.so` 与 port-independent 预编译对象只准备一次，每个 worker 只重编译自己的 generated Connector x64 对象以注入唯一 loopback Mock 端口，再由真实 `BuildPayload()` 编译运行 Listener profile 的 `config.o` 并链接；禁止五个 worker 各自执行完整 Agent object rebuild。`happy_path` worker同时执行 capacity preflight：经真实生成代码双向传输至少 10240 raw bytes 的单 Carrier fixture，验证 selected field/body surface、读取路径、长度和 SHA-256。只有 `MAX_LOGICAL_SIZE > CHUNK_RAW_SIZE` 且 driver 可构造更大逻辑 payload 时，再要求 multipart preflight 产生两个方向的多片 Envelope。驱动缺失立即分类 `harness`。
7. 对每个 applicable variant 启动隔离平台实例和唯一 Listener 实例；确认 `Listener.Start()` 成功后，读取该运行实例的 `GetProfile()`，由真实 `agent.so` 生成 `agent.exe`，再运行该 payload。禁止先用临时 Listener/profile 构建 Agent 后启动第二个 Listener。某一 variant 通过后，诊断循环不再运行它；仅在五项累计通过后的最终全量回归中再次运行。
8. 验证 Agent 构建 profile 与运行 Listener 的 Watermark/runtime-derived identity 完全同源，再检查 registration、steady heartbeat、Listener 重启恢复、双任务结果、task codec 和平台 state evidence；四层拓扑的 state evidence 必须包含唯一 agent/uplink、valid poll 后唯一 downlink 和无越权 create。
9. 写 `compile_report.json`，保留每个 gate 的 command、exit/status 和最小必要诊断。
10. 无论 pass、fail 或 blocked，都删除该 run 的 staging、构建 payload、Mock state、日志副本、缓存和临时证据；在报告中写 `test_artifact_cleanup`。保留 adapter、freeze、report 与 generated source。

标准命令：

```powershell
python scripts/compile_generated.py <run_dir> --e2e --adapter <run_dir>/test_adapter.py
```

## 失败分类

- `generated_code`：交给 Repair 流程；
- `model_contract`：停止并回退 Model-Gen；
- `oracle`：交给 B2 Oracle Evidence Repair；只有独立证据满足自动解冻条件时才修复并重冻结，修复证据必须最终出现在 `compile_report.json` 的 `level=oracle_repair_history` 报告项；
- `harness`：修复公共 harness 需要单独授权，不能由平台修复流程偷偷完成；
- `environment`：报告缺失依赖/WSL/toolchain，不把未运行标为代码失败或通过。

向 Repair 流程只交接失败 gate、相关源码路径、必要契约段与截断日志；通过项不重复加载。
