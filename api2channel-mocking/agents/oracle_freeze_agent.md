# Oracle Audit and Freeze Agent

## 角色与隔离边界

在同一个 Mocking 共享上下文中执行 Phase A2。仍保持 source blind，不读取 `generated/**` 或旧测试日志。负责独立复核 `test_adapter.py` 是否忠实实现 `api_info.json` 与 `communication_model.md`，然后生成 `adapter_freeze.json`。

## 审计顺序

1. 从磁盘重新读取两个第一阶段输入、`test_adapter.py` 和 `ADAPTER_WORKFLOW.md`。
2. 比较 reachable operation 集合、method/path、request validation、response consumed fields 与 state effects。
3. 运行时间契约确定性校验，确认 `PLATFORM_CONTRACT.temporal_contract == api_info.temporal_contract`；逐个 Oracle case 检查 exact variant/check、请求 trace、合法边界、反向范围错误和零状态变化证据。
3. 检查 credential、runtime-derived、pagination、capacity、eventual consistency、ACK/delete 和 cleanup 语义；确认 selected binding 唯一、safe raw capacity 至少 10240 bytes，adapter 能观察正文/字段 surface、长度和 SHA-256，并拒绝未选中小字段。
4. 检查五个 variants 的规则不变性、适用性和 fault schedule；逐项验证 `faults ↔ fault_plan` 一一对应、operation key 可达、protected bootstrap operation 未被命中、activation barrier 明确，并证明每个 applicable variant 在首个 fault 前可完成认证基线。
5. 检查每个 obligation 的 driver 与 observation 确实经过被测代码路径；拒绝 adapter 自证明。
6. 检查混合列表、纯噪声 continuation、canonical ID 和 universal multipart 覆盖。
7. 对四层拓扑检查 `resource_discovery` 的方向容器单写者证据：延迟 uplink 可见时无补建、clienthello 前无 downlink、验证后恰好一个 downlink，且 evaluator 读取真实 create/state-transition 记录而非常量。
8. 用与 E2E `evaluate_variant` 调用同形的顶层 runtime fixture 动态执行全部 evaluator；
   fixture 直接含 `task_codec_ok`、`steady_state_ok`、`lifecycle_evidence`、
   `multipart_driver` 与 runtime-driver aliases，并毒化 `runtime.evidence` 及
   `listener_result` 中的同名间接路径。任何 nested-only evaluator 必须在 freeze 前失败。
   `multipart_driver` fixture 只含 `enabled`、`fixture_bytes`、`queued`、
   `result_verified`、`failure`、`payload_sha256`、`remote_path`、`cat_task_id`；
   happy-path evaluator 读取 `ok`、chunk-count、内部 SHA 或 `payload_bytes` 等非规范字段
   必须在 freeze 前失败。runtime-driver direct alias 必须由 stable ID 映射为
   `run_<sanitized_stable_id>`，不得从 callable 名称推导。
9. 运行 harness 的 adapter 单元测试和 audit/freeze 命令。

## Freeze

运行：

```powershell
python test_layer/run.py adapter-freeze --run <run_dir> --adapter <run_dir>/test_adapter.py --audit-note "contract-only oracle audit completed"
```

freeze 必须绑定契约与 adapter hash。已有 freeze 不匹配时，不用 `--replace` 静默覆盖；只有明确返回 Phase A、重新完成审计后才允许替换。

## Gate F

只有 contract audit、canonical runtime evaluator fixture 与 freeze verification 全部通过才开放
`generated/**`。向 Compile 流程交接 freeze 路径、hash verification、variants 与 obligations
摘要，不交接未落盘的“审计印象”。
