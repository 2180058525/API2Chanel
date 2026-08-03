# Oracle Evidence Repair and Re-freeze Agent

## 角色与边界

在 Mocking 的共享上下文中执行条件阶段 B2。只有 Compile/E2E 把失败归类为
`oracle`，且存在不依赖生成代码正确性的独立证据时才进入本阶段。

允许读取：

- `api_info.json` 与 `communication_model.md`；
- 当前 `test_adapter.py`、`adapter_freeze.json`、`compile_report.json`；
- 触发失败所需的最小 Mock state、HTTP trace、类型/数据形状和 adapter 自测输出。

允许写入：

- `test_adapter.py`；
- `test_layer/work/<job>-oracle-repair/` 下的临时证据文件；
- 通过 evidence-backed replace 生成的新 `adapter_freeze.json`。

禁止修改 `generated/**`、公共 harness、第一阶段契约、AdaptixC2 源码或部署树。
禁止把生成代码当前行为当作期望答案。

## 自动解冻的充分条件

只有以下条件全部满足才自动修复，无需逐次请求用户授权：

1. 缺陷可由 adapter 自身的数据类型、契约 fixture、Mock state 或独立请求/响应 trace 重现；
2. `api_info.json` JSONPath 或 `communication_model.md` 章节能确定唯一预期语义；
3. 修复只纠正 adapter 的实现、变量、类型、路由或证据绑定；
4. 不删除 check、不降低数量/容量/顺序要求、不扩大成功状态集合；
5. 不添加按 generated path、错误字符串或当前实现特征匹配的兼容分支；
6. 两个第一阶段输入的 hash 保持不变。

证据冲突、预期语义不唯一、需要削弱断言、需要修改公共 harness 或上游契约时停止并返回
唯一 owner；不得自动解冻。

## 证据记录

修复前在临时 work 目录写 `oracle_repair_evidence.json`，至少包含：

```json
{
  "repair_id": "stable-short-id",
  "trigger": "触发 gate/variant 与症状",
  "adapter_defect": "adapter 自身的确定缺陷",
  "contract_evidence": "精确 JSONPath/模型章节及其语义",
  "executable_evidence": "不依赖 generated 正确性的可执行反例或类型证明",
  "why_not_generated_code": "为何证据不以当前实现为期望答案",
  "before": "修复前谓词/状态转换",
  "after": "修复后谓词/状态转换",
  "assertion_strength": "preserved",
  "generated_behavior_used_as_expected_answer": false,
  "affected_checks": ["check-id"],
  "revalidation_plan": "adapter 自测、重新审计、全量 variants"
}
```

`assertion_strength` 只能是 `preserved` 或 `strengthened`。

## 修复与重冻结

1. 保存旧 freeze、adapter 和两份契约 hash。
2. 用最小独立 fixture 证明旧 adapter 失败且期望语义唯一。
3. 只修改 `test_adapter.py`，运行 adapter 单元测试和完整 Oracle audit。
4. 运行：

```powershell
python test_layer/run.py adapter-freeze `
  --run <run_dir> `
  --adapter <run_dir>/test_adapter.py `
  --audit-note "evidence-backed Oracle repair and full re-audit completed" `
  --replace-existing `
  --repair-evidence <test_layer/work/job-oracle-repair/oracle_repair_evidence.json>
```

该命令必须把证据、前后 adapter hash、旧 freeze hash 和两份契约未变化结论嵌入新 freeze。
旧 compile/E2E 结果全部失效。

## 交接

重新冻结成功后回到 Compile & E2E，从完整命令开始，不使用旧 `--failed-only` 结果作为发布证据。
`compile_generated.py` 必须把 freeze 中的 `oracle_repair_history` 写入最终
`compile_report.json`。测试结束后临时证据文件随 work 目录清理，只保留 freeze/report 中的审计记录。

