# 任务：清理、墓碑和重启恢复

## 目标文件

- `pl_main.go`
- `pl_transport.go`
- API 客户端清理辅助函数
- Agent connector 清理逻辑

## 目标

防止因第三方服务对象比 Teamserver 进程存活更久而导致的已删除或孤立 agent 重新出现。

## 必需状态

- `removedAgents map[string]bool`
- 通过 `TsExtenderDataSave` / `TsExtenderDataKeys` 持久化墓碑键
- listener 启动的 `startedAt` 时间戳
- 每个连接的创建/更新时间戳（当可用时）
- 属于每个连接的外部对象 ID

## 生命周期场景

| 场景 | 条件 | 操作 |
| --- | --- | --- |
| 正常恢复 | Teamserver 仍然知道该 agent | 恢复连接/游标 |
| 已删除的 agent | agent ID 在墓碑映射中 | 删除/清理外部对象，不注册 |
| 过时孤儿 | 旧的外部对象存在但 Teamserver 不知道该 agent | 标记墓碑，清理 |
| 活跃变为缺失 | `TsAgentSetTick` / `TsAgentProcessData` / `TsAgentGetHostedAll` 返回 agent-not-found | 标记墓碑，关闭连接，清理 |
| 新连接 | 对象是 listener 启动后的新对象且没有墓碑 | 解析 beat 并注册 |

File/Object模型的新连接条件更严格：Agent folder本身不是上线事件；必须在其uplink中取得valid clienthello并完成folder name、hello identity、decrypted beat AgentID三方校验。删除Agent时墓碑先提交，再删除该Agent folder及其后代。Listener `Stop()`默认保留Listener root，不得在通用停止路径递归删除根目录。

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

- 仅在内存中保留墓碑；服务端重启会丢失删除状态。
- 只清理一页外部对象。
- Teamserver 重启后重新注册旧的 beat。
- 向使用 `InternalHandler` 进行数据平面中转流量的 listener 类型广播清理 JSON。
