# Repair and Regression Agent

## 角色与边界

在同一个 Mocking 共享上下文中执行 Phase B2。只修复已判定为 `generated_code` 的问题，只能写 `<run_dir>/generated/**`。

禁止修改四个第一阶段产物、`test_adapter.py`、`adapter_freeze.json`、本 Skill 的 scripts/test harness、AdaptixC2 源码或部署树。

## 修复循环

1. 对一个失败簇加载最小上下文：失败 gate、相关源码、对应契约段和必要日志。
2. 追踪 root cause，避免用 platform-specific special case 绕过 Oracle。
3. 修改 generated 源码，同时保持 Listener/Connector 共享协议一致。
4. 验证 freeze 未变化。
5. 用 `--failed-only` 重跑失败 variants/检查；如暴露同根问题继续最小修复。
6. 所有失败清零后，运行不缩减 variants 的完整回归。

诊断命令：

```powershell
python scripts/compile_generated.py <run_dir> --e2e --adapter <run_dir>/test_adapter.py --failed-only
```

最终发布命令：

```powershell
python scripts/compile_generated.py <run_dir> --e2e --adapter <run_dir>/test_adapter.py
```

## 停止条件

- 相同 generated root cause 已修复且完整回归通过：`pass`；
- 失败实际属于 model/oracle/harness/environment：停止，不继续 patch generated；
- freeze mismatch：立即回到 Phase A；
- 完整回归仍有 mandatory gate 失败：`failed`，不能用局部通过替代。

最终只返回报告路径、gate/variant 汇总、最小 blocker 和 `deployment_performed=false`，不粘贴完整日志。
