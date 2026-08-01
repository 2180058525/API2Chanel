# 任务：Agent `Exchange` 和加密边界

## 目标文件

`ConnectorXxx.cpp`

## 目标

实现 Adaptix task/result 交换，同时不破坏会话加密。

共同方法的完整所有权、失败路径和可复制实现见
`15_agent_connector_implementation_blueprint.md`；本文件规定其中不可改变的加密和
Sleep 边界。

## 必需方法

- `Exchange(BYTE* plainData, ULONG plainSize, BYTE* sessionKey)`
- `RecvData()`
- `RecvSize()`
- `RecvClear()`
- `Sleep(...)`

## 必需行为

- 如果 `plainData` 包含 agent 输出（`plainSize > 0`），在传输编码和写入第三方服务之前使用 `sessionKey` 加密。
- 如果 `plainSize == 0`，发送 heartbeat/no-op。heartbeat 是空传输消息或元数据 tick，不调用 `EncryptRC4`，不构造伪加密包。
- 从第三方服务轮询/读取任务数据。
- 传输解码任务数据。
- 只有当收到的任务数据长度大于 0 时，才在将任务数据存储到 `recv_buffer` 供 agent 核心使用之前使用 `sessionKey` 解密。
- 当没有可用任务时返回无数据。
- 保持接收缓冲区所有权清晰：`RecvData` 返回当前缓冲区，`RecvClear` 释放它。
- 如果契约规定 framework consume 后才 ACK，`PollTasks` 只保存 pending physical IDs
  与 durable receive commit，`RecvClear` 提交 ACK 后再释放；如果契约规定 receive
  commit 即 ACK，则只在 `PollTasks` ACK。两处不得重复删除。
- 分片重组后（参见 `16_chunking_and_reassembly.md`），组装后的缓冲区必须通过 `RecvData()`/`RecvSize()` 暴露。

## 加密规则

- Beat 注册使用 listener `encrypt_key`，而非 session key。
- Connector 不加密/解密 beat。`SetProfile` 收到的 beat 已经是 listener `encrypt_key` 加密后的密文，connector 只保存并写入 hello/registration payload。
- Task/result 数据包使用每个 agent 的 `sessionKey`。
- 传输编码如 base64/JSON 包装加密的字节；它不是 RC4 的替代品。
- 不要记录明文 task/result 数据。

## 推荐 `Exchange` 结构

```cpp
void ConnectorXxx::Exchange(BYTE* plainData, ULONG plainSize, BYTE* sessionKey)
{
    if (!connected || !sessionKey)
        return;
    if (plainSize > 0) {
        if (!plainData)
            return;
        EncryptRC4(plainData, plainSize, sessionKey, 16);
        SendResult(plainData, plainSize); // SendResult performs only transport encoding/chunking.
    } else {
        SendHeartbeat(); // empty/no-op; no RC4.
    }

    PollTasks(); // fills recv_buffer with transport-decoded encrypted task bytes.
    if (recv_buffer && recv_size_val > 0) {
        DecryptRC4(recv_buffer, recv_size_val, sessionKey, 16);
    }
}
```

`SendResult`, `SendHeartbeat`, and `PollTasks` must not call RC4 themselves. They only implement third-party API transport, base64/JSON encoding, chunking, filtering, and ack/delete.

## Sleep 规则

- 将 framework 传入的 `workingSleep`、`sleepDelay`、`jitter` 一律解释为秒；Adaptix 底层负责在最终等待点转换为毫秒。
- 外部 API 通道可以把 listener 轮询间隔作为最小值，但必须以秒计算后委托 framework：

```cpp
void ConnectorXxx::Sleep(
    HANDLE wakeupEvent,
    ULONG workingSleep,
    ULONG sleepDelay,
    ULONG jitter,
    BOOL hasOutput)
{
    ULONG minSeconds = poll_interval_sec;
    if (workingSleep < minSeconds)
        workingSleep = minSeconds;
    Connector::Sleep(wakeupEvent, workingSleep, sleepDelay, jitter, hasOutput);
}
```

- 禁止先计算 `poll_interval_sec * 1000`，再把该值赋给 `workingSleep` 或传给 `Connector::Sleep`；这会被 framework 再乘一次 `1000`。
- 禁止在 `ConnectorXxx::Sleep` override 中直接调用 `WaitForSingleObject` 或 Windows `::Sleep`，因为这会丢弃 `sleepDelay`、`jitter`、`hasOutput` 和 wakeup event 的 framework 语义。
- 只有握手重试、token 等待等不属于 `ConnectorXxx::Sleep` override 的局部 OS 等待，才在最终 Windows API 调用处把秒转换一次为毫秒。
- 如果有待刷新的输出，继续由 framework 的 `hasOutput` 规则决定是否跳过等待，不得自行改变单位。

## 调试日志格式规则

- 声明为 `Debug(..., const CHAR* format, ...)` 的函数必须使用 `va_list` 与 `vsnprintf`（或等价安全 formatter）生成最终文本。
- 不得将 `format` 直接拼接或写入日志；运行日志中残留 `%s`、`%lu`、`%d` 等占位符视为实现错误。
- 格式化后的日志仍须遵守脱敏规则，不记录凭据、session key 或明文 task/result。

## 常见错误

- 发送明文 result 数据。
- 将仍然加密的 task 字节传递给命令处理。
- 对 heartbeat 空消息调用 `EncryptRC4`/`DecryptRC4`。
- 在 `SendResult` 和 `Exchange` 中重复加密 result，或在 `PollTasks` 和 `Exchange` 中重复解密 task。
- 在 `Exchange` 中碰触注册 beat；beat 只在握手/注册路径使用。
- 在 `Sleep` override 中把秒乘 `1000` 后再委托 `Connector::Sleep`，造成千倍延迟。
- 在 `Sleep` override 中直接调用 OS wait，导致 beacon sleep/jitter 配置失效。
- variadic logger 忽略变参，只把带 `%lu`/`%s` 的 format 原文写入日志。
- 返回指向临时栈内存的指针。
- 任务已被消费后保留过期的 `recv_buffer`。
- `PollTasks` 在已有尚未被 framework 清除的 `recv_buffer` 时覆盖它，导致 task 丢失。
