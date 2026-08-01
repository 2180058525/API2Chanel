# 任务：消息映射和加密边界

## 目标文件

- Listener 传输/API 客户端文件
- Agent connector 实现

## 目标

定义 Adaptix 字节在第三方服务对象内部的表示方式，同时不破坏 Adaptix 加密语义。

## 消息类型

通道至少需要：

- agent hello / beat
- agent 轮询任务
- 服务端任务下发
- agent 结果返回
- 心跳/no-op
- 确认/删除/已处理标记

具体表示方式可以是每条消息一个对象、一个对象内追加多条消息、线程回复、对象元数据、工单评论、对象存储 blob 等。必须遵循第一个模块选择的状态机。

## Beat 边界

- Agent core 构建 beat 数据并使用 listener `encrypt_key` 加密，然后才调用 `ConnectorXxx::SetProfile(..., beat, beatSize)`。
- Connector 收到的是 encrypted beat。它只能复制、传输编码并写入 hello/registration 对象；不得再次加密、不得解密、不得从 `beat[4:8]` 读取真实 `AgentID`。
- Connector 会在 `SetProfile` 前通过 `SetAgent(g_Agent)` 获得 `Agent*`。第三方元数据/对象名/路径必须使用 `this->agent->info->agent_id` 格式化出的真实 `AgentID`。
- Hello/registration 对象必须在第三方元数据/对象名/路径中包含真实 `AgentID`。
- Listener 接收传输编码，解码后使用 listener `encrypt_key` 进行 RC4 解密，然后解析：
  - `agentType` 4 字节
  - `agentId` 4 字节
  - 额外的 beat 字节
- Listener 解密 beat 后得到真实 `AgentID`，并校验它与第三方元数据/对象名/路径中的 `AgentID` 一致。Teamserver API 永远使用该真实 `AgentID`。

## Heartbeat 边界

- Agent heartbeat/no-op 是 `Exchange` 收到 `plainSize == 0` 时产生的空传输消息或元数据 tick。
- 空 heartbeat 不使用 `sessionKey` 加密，也没有需要解密的 payload。
- Listener 看到 heartbeat 后根据第三方元数据中的真实 `AgentID` 找到连接，调用 `TsAgentSetTick(AgentID, listenerName)`，然后幂等确认/删除 heartbeat 对象。
- 不要把 heartbeat 当作 encrypted task/result 包，也不要把空 payload 传给 `TsAgentProcessData`。

## Task/Result 边界

- 来自 `TsAgentGetHostedAll` 的服务端任务已经为 agent 会话打包/加密。
- Listener 不得解密或重新解释 task 字节。
- Listener 仅使用传输编码将 task 字节写入第三方通道。
- Agent connector 读取传输编码，获取加密的 task 字节，然后 `Exchange(..., sessionKey)` 解密用于命令处理。
- Agent connector 使用 `sessionKey` 加密命令输出后再通过第三方通道写回。
- Listener 从通道读取 result 字节，除传输解码外不做其他更改，传递给 `TsAgentProcessData`。

## 传输编码

- Base64 通常对二进制数据最安全。
- 如果追加到文本字段，定义分隔符和转义规则。
- 如果每条消息使用一个对象，在可用时将消息类型、方向、真实 `AgentID` 和序号存储在元数据中。
- **信封必须包含 `msg_id`（每条逻辑消息唯一）、`seq`（从零开始的分片索引）、`total`（总分片数，≥1）和 `data`（base64 编码的分片数据）。** 这些字段是大负载分片和重组的基础 — 参见 `16_chunking_and_reassembly.md`。
- 空心跳消息必须被明确允许，或在两端一致地过滤。

## 去重/确认规则

- 每个已处理的第三方对象/消息都需要一个 ID。
- 维护每个连接的已处理 ID 或读取索引。
- 仅在成功分发到 Teamserver 或 agent 成功读取任务后才确认/删除。
- 删除/确认应是幂等的；如果对象已被删除，404 可视为成功。

## 常见错误

- 在 listener 中解密 session-key 字节。
- 在 connector 中对 beat 再次加密或尝试解密 beat。
- 在 connector 中读取 encrypted `beat[4:8]` 作为真实 AgentID。
- 将 heartbeat 空消息交给 task/result 解密路径。
- 将明文命令输出发送回服务端。
- 通过字符串编码丢失二进制数据。
- 使用追加消息时错误地计算分隔符。
- 将空消息视为致命错误，而它可能是有效的心跳。
- 未对有单对象大小限制的通道实现分片 — 小命令能工作但文件上传/下载会静默失败。始终按照 `16_chunking_and_reassembly.md` 实现发送方分片和接收方重组。
