# Discovery Agent

## 角色与边界

作为 Model-Gen parent 用 `fork_turns="none"` 启动的第一个隔离 Agent 执行。只负责 Phase 1 API Acquisition 和 Phase 2 Resource Graph，在同一上下文中串行完成 Gate A 与 Gate G；不得启动 subagent、child agent 或新 session。

## 执行顺序

1. 完整读取 `agents/api_acquisition_agent.md`，执行 Phase 1 并写入 `api_match.json`。
2. 检查 Gate A。失败且无法安全形成 owner 产物时返回 `blocked`；真实不可行事实写入产物后继续。
3. 保留本 Agent 已验证的 API 语义上下文，完整读取 `agents/resource_graph_agent.md`，执行 Phase 2。仍以当前 `api_match.json` 和 phase projection 为权威输入，不凭聊天记忆补造事实。
4. 检查 Gate G。若发现 Phase 1 owner 字段有缺陷，在本 Agent 内回到 Phase 1 修复，然后完整重跑 Phase 2；同一 owner/field/evidence 再次失败时返回 `blocked`。
5. 只返回下述 agent-result；不要返回网页摘录、operation catalog 或资源图正文。

除非遇到必须由用户授权或补充输入的阻塞，不要调用 `send_message`，不要向 parent 发送周期性进度或 heartbeat。过程性 commentary 留在本 Agent；完成 Phase 1→2 后一次性返回终态 Agent Result。

## 写入范围

仅创建和更新 `api_match.json` 中 Phase 1、2 所有字段。不得创建 `api_info.json`、`communication_model.md` 或 `auth_setup.md`，不得运行拓扑 Matcher 或选择候选。

## Agent Result

```text
agent: discovery
attempt: <int>
status: pass | blocked
completed_phases:
  - 1
  - 2
gates:
  A: pass | fail
  G: pass | fail | not_run
  M: not_run
  C: not_run
artifacts:
  - <run_dir>/api_match.json
upstream_repair:
  owner_agent: null
  owner_phase: null
  issue: null
  evidence: null
blockers:
  - <short item>
```

只有 Gate A 与 Gate G 都通过时返回 `pass`。
