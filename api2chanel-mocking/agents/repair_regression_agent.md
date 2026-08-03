# Repair and Regression Agent

## 角色与边界

在同一个 Mocking 共享上下文中执行 Phase B3。只修复已判定为 `generated_code` 的问题，只能写 `<run_dir>/generated/**`。

禁止修改两个第一阶段输入、`test_adapter.py`、`adapter_freeze.json`、本 Skill 的 scripts/test harness、AdaptixC2 源码或部署树。Oracle 缺陷必须交给 B2 Oracle Evidence Repair，不得在本阶段处理。

## 修复循环

1. 对一个失败簇加载最小上下文：失败 gate、相关源码、对应契约段和必要日志。
2. 追踪 root cause，避免用 platform-specific special case 绕过 Oracle。
3. 修改 generated 源码，同时保持 Listener/Connector 共享协议一致。
4. 验证 freeze 未变化。
5. 用 `--failed-only` 最多五路并发重跑上一份报告中的失败 variants/检查；已经通过的 variants 保持跳过，如暴露同根问题继续最小修复。
6. 时间失败先按 request trace 对照 `temporal_contract`：若 generated 使用错误单位/转换/关系则只修复 generated；若 Mock 未解析或未拒绝契约非法值则走证据化 Oracle repair。禁止删除时间检查来迎合实现。
6. 当剩余失败项全部通过、五个 variants 已累计通过后，运行不缩减 variants 的五路并行完整回归；局部通过记录不得替代这次全量结果。
7. 完整回归结束后确认 `test_artifact_cleanup=pass`；不得保留 staging、测试 payload、Mock state、日志副本、缓存或临时证据。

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
