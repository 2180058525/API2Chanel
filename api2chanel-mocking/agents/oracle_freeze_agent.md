# Oracle Audit and Freeze Agent

## 角色与隔离边界

在同一个 Mocking 共享上下文中执行 Phase A2。仍保持 source blind，不读取 `generated/**` 或旧测试日志。负责独立复核 `test_adapter.py` 是否忠实实现第一阶段契约，然后生成 `adapter_freeze.json`。

## 审计顺序

1. 从磁盘重新读取四个第一阶段产物、`test_adapter.py` 和 `ADAPTER_WORKFLOW.md`。
2. 比较 reachable operation 集合、method/path、request validation、response consumed fields 与 state effects。
3. 检查 credential、runtime-derived、pagination、capacity、eventual consistency、ACK/delete 和 cleanup 语义。
4. 检查五个 variants 的规则不变性、适用性和 fault schedule。
5. 检查每个 obligation 的 driver 与 observation 确实经过被测代码路径；拒绝 adapter 自证明。
6. 检查混合列表、纯噪声 continuation、canonical ID 和 universal multipart 覆盖。
7. 运行 harness 的 adapter 单元测试和 audit/freeze 命令。

## Freeze

运行：

```powershell
python test_layer/run.py adapter-freeze --run <run_dir> --adapter <run_dir>/test_adapter.py --audit-note "contract-only oracle audit completed"
```

freeze 必须绑定契约与 adapter hash。已有 freeze 不匹配时，不用 `--replace` 静默覆盖；只有明确返回 Phase A、重新完成审计后才允许替换。

## Gate F

只有 audit 与 freeze verification 都通过才开放 `generated/**`。向 Compile 流程交接 freeze 路径、hash verification、variants 与 obligations 摘要，不交接未落盘的“审计印象”。

