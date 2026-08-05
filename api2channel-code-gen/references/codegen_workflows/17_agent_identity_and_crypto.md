# 任务：Agent 身份和 Beat 加密契约

## 目标文件

- Listener 传输 (`pl_transport.go`)
- Agent connector 实现 (`ConnectorXxx.cpp`)
- 存储 agent 元数据的消息映射和 API 客户端代码

## 目标

统一第三方传输对象使用的 agent 身份与 Adaptix 真实 agent 身份，并保持框架的 beat 加密边界。

## 核心规则

只使用真实 `AgentID`。connector 通过 `Connector::SetAgent(g_Agent)` 得到 `Agent*`，再读取 `this->agent->info->agent_id` 并格式化为 8 位十六进制。listener 从 hello 元数据、对象名或路径读取同一个 `AgentID`，再解密 beat 并校验两者一致。

| ID | 来源 | 使用位置 |
| --- | --- | --- |
| `AgentID` | Agent core 的 `AgentInfo.agent_id`；connector 通过 `SetAgent(g_Agent)` 读取；listener 从解密后的 beat 字节中再次解析确认 | 第三方元数据/标题/路径过滤器；Teamserver 调用：`TsAgentCreate`、`TsAgentSetTick`、`TsAgentProcessData`、`TsAgentGetHostedAll`、墓碑 |

绝不从 encrypted `beat[4:8]` 解析真实 `AgentID`。connector 必须通过 `this->agent->info->agent_id` 获取。

这不是只靠人工理解的建议。生成交接前必须执行等价的文本级反向检查：Connector 源码中至少出现一次 `agent->info->agent_id`；任何对 `beat`/`beat_data` 固定下标 4、5、6、7 的读取，任何 `beat + 4`/`beat_data + 4`，以及为读取 32 位 ID 对这些地址的 cast 都是 Gate A fatal。循环复制 `beat[i]` 或 `memcpy(..., beat, beatSize)` 不属于违规。

## 为什么

`Agent::BuildBeat()` 打包 `agentType`、`agentId`、会话信息和主机信息，然后在 connector 的 `SetProfile` 接收到 beat 之前，使用 `config->encrypt_key` 对 beat 进行 RC4 加密。因此 `ConnectorXxx::SetProfile(..., beat, beatSize)` 接收到的是已经加密的 beat 缓冲区。

Connector 无法读取 `beat[4:8]` 来发现 `AgentID`；这些字节是密文。框架会在 `SetProfile` 前调用 `Connector::SetAgent(g_Agent)`，因此 connector 可以使用 `this->agent->info->agent_id` 获取真实 ID。Listener 仍必须解密 beat，获取并确认真实 `AgentID`。

## 必需的 Listener 状态

```go
type ConnectionState struct {
    AgentID   string // 从解密后的 beat 解析并与元数据校验一致的真实 Adaptix agent ID
    AgentType string
    // 游标/读取索引/对象 ID/等
}
```

推荐映射：

```go
connections map[string]*ConnectionState // 以 AgentID 为键
```

第三方对象处理路径用 `AgentID` 找到连接，并使用同一个 `AgentID` 调用 Teamserver。

## 必需的握手流程

1. Agent connector 读取真实 `AgentID`：`this->agent->info->agent_id`，格式化为 8 位十六进制。
2. Agent connector 写入 hello 对象：
   - 元数据/标题/路径包含真实 `AgentID`
   - direction = `hello`
   - created_by = `agent`
   - payload/body = `beat` 与 `SetProfile` 接收到的完全一致（可能需要传输编码，如 base64），**不再加密**
3. Listener 列出 hello 对象并从第三方元数据/标题/路径读取 `AgentID`。
4. Listener 读取 hello 负载，如需要则传输解码，然后使用 listener `encrypt_key` 进行 RC4 解密。
5. Listener 解析解密后的 beat：
   - 字节 0..3：`agentType`
   - 字节 4..7：真实 `AgentID`
   - 字节 8..end：额外 beat 数据
6. Listener 校验 hello 元数据中的 `AgentID` 与解密 beat 得到的 `AgentID` 一致；不一致时拒绝并确认/清理该 hello 对象。
7. Listener 创建 `ConnectionState{AgentID, AgentType}`。
8. Listener 如需要则调用 `TsAgentCreate(agentType, AgentID, extraBeat, ...)`。
9. 如果状态机需要显式握手完成消息，listener 写入 `server_hello`，地址指向 `AgentID`。
10. 如果状态机使用 `server_hello`，agent 等待地址指向其 `AgentID` 的 `server_hello`。如果平台设计为单向注册后直接轮询 task，也必须继续用 `AgentID` 轮询 task。

## 必需的 Task/Result 路由

第三方对象始终使用真实 `AgentID`：

- Listener task 对象：`direction=task`，target=`AgentID`，created_by=`listener`
- Agent result 对象：`direction=result`，source=`AgentID`，created_by=`agent`
- Agent heartbeat 对象：`direction=heartbeat`，source=`AgentID`，created_by=`agent`

Teamserver API 调用始终使用真实 `AgentID`：

- `TsAgentSetTick(AgentID, listenerName)`
- `TsAgentProcessData(AgentID, resultBytes)`
- `TsAgentGetHostedAll(AgentID, maxSize)`
- `cleanupAgent(AgentID)` 和已删除 agent 墓碑

## Beat 加密边界

不要在 connector 中加密 beat。在正常的 Adaptix 流程中：

```text
Agent::BuildBeat()
  打包 agentType + agentId + sleep/session/host 信息
  EncryptRC4(..., config->encrypt_key, 16)
  返回加密的 beat

ConnectorXxx::SetProfile(..., beat, beatSize)
  接收加密的 beat
  存储它

ConnectorXxx::DoHandshake()
  将存储的 beat 作为 hello 负载写入
```

Listener 是解密 hello beat 的一方：

```text
payload -> 传输解码 -> 使用 listener encrypt_key 进行 RC4 解密 -> 解析 agentType/AgentID
```

## Task/Result 加密边界

Task/result 消息与 beat 注册不同：

- Listener 从 `TsAgentGetHostedAll` 接收 task 字节；它必须传输编码并写入，不解密或重新加密。
- Agent 从第三方通道解码 task 字节，并在 `Exchange` 内部使用 `sessionKey` 解密。
- Agent 在写入 result 字节之前，在 `Exchange` 内部使用 `sessionKey` 加密命令输出。
- Listener 解码 result 字节，不做更改传递给 `TsAgentProcessData`。
- Agent heartbeat/no-op 是空 payload 或平台元数据 tick；不使用 `sessionKey` 加密。Listener 收到后只调用 `TsAgentSetTick(AgentID, listenerName)`。

## 常见错误

- 在 connector 中读取 `beat[4:8]` 并将其视为明文 `AgentID`。
- 在 connector 中再次加密 `beat`，产生双重加密的 hello 数据。
- 创建地址指向一个错误 `AgentID` 的 `server_hello` 或 `task` 对象。
- 在未校验 hello 元数据 `AgentID` 与解密 beat `AgentID` 一致时就调用 Teamserver API。
