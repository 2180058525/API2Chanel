# 任务：清理、墓碑和稳定轮询恢复

## 目标文件

- `pl_main.go`
- `pl_transport.go`
- API 客户端清理辅助函数
- Agent connector 清理逻辑

## 目标

在当前 Listener 生命周期内清理已删除或孤立的 Agent 资源。Listener/服务器重启会丢失进程内游标，但不会改变其 `TransportProfile.Watermark`；仍在运行的 Agent 继续以相同 Watermark 和运行时 AgentID 轮询即可恢复。Agent 进程重启时框架产生新的 AgentID，因而使用新的隔离范围。

## 必需状态

- `removedAgents map[string]bool`
- listener 启动的 `startedAt` 时间戳
- 每个连接的创建/更新时间戳（当可用时）
- 属于每个连接的外部对象 ID

## 生命周期场景

| 场景 | 条件 | 操作 |
| --- | --- | --- |
| Listener/服务器重启 | 进程内连接与游标已丢失 | 清空本地 transient state；从同一 Watermark + AgentID 的下一次有效 poll 重新发现/验证外部对象 |
| 已删除的 agent | agent ID 在墓碑映射中 | 删除/清理外部对象，不注册 |
| 过时孤儿 | 旧的外部对象存在但 Teamserver 不知道该 agent | 不把它当作上线；仅按 TTL/exact marker 有界清理，绝不借此恢复旧连接 |
| 活跃变为缺失 | `TsAgentSetTick` / `TsAgentProcessData` / `TsAgentGetHostedAll` 返回 agent-not-found | 标记墓碑，关闭连接，清理 |
| 有效 poll | 收到带有当前 Watermark、有效运行时 AgentID 且没有墓碑的 uplink/heartbeat/task poll | 解析 beat 并注册或恢复该 Agent 的 transient state |

File/Object模型中，Agent folder本身不是上线事件；必须在其 uplink 中取得 valid poll/heartbeat，并完成 folder name、Envelope Watermark/AgentID、decrypted beat AgentID 三方校验。删除 Agent 时墓碑先提交，再删除该 Agent folder 及其后代。Listener `Stop()` 默认保留 Listener root，不得在通用停止路径递归删除根目录。

## InternalHandler 清理

出站 listener 应处理：

```json
{"action":"agent_remove","agent_id":"..."}
```

必需行为：

- 首先标记墓碑。
- 清理该 agent 的所有已知外部对象。
- 如果存在活跃连接 goroutine，关闭它。
- 即使没有活跃连接也返回成功。

## Agent Connector 清理

- `CloseConnector()` 应尽力删除或关闭 agent 创建的外部对象。
- 清理失败不应阻塞进程退出。
- Connector 必须容忍 listener 端清理导致后续轮询/写入失败。

## 常见错误

- 要求 `TsExtenderDataSave/Keys` 提供重启后的墓碑、连接或游标恢复；当前公开接口不具备完整读写事务能力。
- 只清理一页外部对象。
- 要求同一 Watermark + AgentID 的下一次有效 poll 额外发布 hello；该 poll 只用于重新建立 Listener 的 transient state，不引入会话代次。
- 向使用 `InternalHandler` 进行数据平面中转流量的 listener 类型广播清理 JSON。
