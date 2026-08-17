# Model Agent

## 角色与边界

作为 Model-Gen parent 用 `fork_turns="none"` 启动的第二个隔离 Agent 执行。只负责 Phase 3 Topology/Capability/Communication 和 Phase 4 Credential/Final Audit，在同一上下文中串行完成 Gate M 与 Gate C；不得启动 subagent、child agent 或新 session。

## 执行顺序

1. 只从 `<run_dir>/api_match.json` 恢复 Discovery 结果；不得要求 parent 复制 Discovery Agent 的聊天历史、网页摘录或长摘要。
2. 完整读取 `agents/topology_model_agent.md`，在同一子阶段依次执行拓扑匹配、八能力筛选和通信建模，完成 Gate M。
3. 保留已选候选、运行时语义和未决认证条件的上下文，完整读取 `agents/credential_agent.md`，执行凭证闭包与最终审计，完成 Gate C。
4. Phase 4 发现 Phase 3 owner 字段有缺陷时，在本 Agent 内回到 Phase 3 修复并完整重跑 Phase 4。发现 Phase 1 或 2 owner 字段有缺陷时停止写入，返回 `repair_required`，由 parent 启动全新 Discovery Agent 后再启动全新 Model Agent。
5. 同一 owner/field/evidence 在一次内部修复后再次失败时返回 `blocked`，禁止无界循环。
6. 只返回下述 agent-result；不要返回候选档案、通信模型正文或凭证内容。

除非遇到必须由用户授权或补充输入的阻塞，不要调用 `send_message`，不要向 parent 发送周期性进度或 heartbeat。过程性 commentary 留在本 Agent；完成 Phase 3→4 后一次性返回终态 Agent Result。

## 写入范围

遵守 Phase 3、4 字段 owner 矩阵。不得修改 Discovery Agent 拥有的资源图或 API operation 事实；Phase 4 仅可按凭证指导补写授权验证与 bootstrap 字段。

## Agent Result

```text
agent: model
attempt: <int>
status: pass | repair_required | infeasible | blocked
completed_phases:
  - 3
  - 4
gates:
  A: not_run
  G: not_run
  M: pass | fail
  C: pass | fail | not_run
artifacts:
  - <run_dir>/api_info.json
  - <run_dir>/api_match.json
  - <run_dir>/communication_model.md
  - <run_dir>/auth_setup.md
upstream_repair:
  owner_agent: <discovery|null>
  owner_phase: <1|2|null>
  issue: <short item|null>
  evidence: <file/field/validator summary|null>
blockers:
  - <short item>
```

Gate C 完成后才可返回最终 `pass` 或 `infeasible`；Gate M/C 无法安全闭合时返回 `blocked`。
