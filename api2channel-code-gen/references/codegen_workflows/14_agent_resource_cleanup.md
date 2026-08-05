# 任务：Agent Connector 清理

## 目标文件

`ConnectorXxx.cpp`

## 目标

关闭本地状态并尽力清理 agent connector 创建的外部服务资源。

共同析构与幂等释放骨架见
`15_agent_connector_implementation_blueprint.md`。清理实现必须与头文件成员逐项
对应，不得只释放 profile 字段而遗漏 token、resolved IDs、cursor、pending ACK、
dedupe、HTTP handle 或 chunk temp-file。

## 必需方法

- `Disconnect()`
- `CloseConnector()`
- 析构函数

## 必需行为

- 标记为已断开连接。
- 停止/清除待处理的接收数据；若 ACK 时点是 framework consume，先按 durable intent
  有界提交 pending ACK，再释放。
- 释放 profile 字符串、访问 token、agent ID 字符串、对象 ID 和缓冲区。
- 关闭 HTTP 句柄或其他 API 句柄。
- 尽力删除/关闭 agent 拥有的外部资源。
- 容忍清理失败，不阻塞进程退出。
- 关闭并删除所有未完成chunk assembly的temp file；先关闭handle再删除path，bitmap/size/hash/object-ID数组随后释放。
- File/Object模型的transient disconnect/`CloseConnector`默认保留远端Agent/uplink/downlink hierarchy，仅清理本地temp assembly；Teamserver `agent_remove`由Listener删除该Agent folder及后代，不触碰Listener root或其他Agent folders。
- `CloseConnector` 必须可重复调用：每个 handle 关闭后设为 `NULL`/
  `INVALID_HANDLE_VALUE`，每个指针释放后设为 `NULL`，计数器和状态归零。析构函数只调用
  `CloseConnector`，不得再重复释放。
- `Disconnect` 与 `CloseConnector` 不得混为远端删除入口。瞬时网络失败、Agent sleep
  或进程退出不能删除可恢复的远端 hierarchy；只有契约明确的 exact-owned ephemeral
  object 可以 best-effort 清理。

## 外部状态规则

- Listener 可能已经删除/标记了该通道的墓碑。
- 第三方 API 清理可能因认证过期、网络中断或权限问题而失败。
- 清理失败仅在调试模式下记录并进行脱敏处理。
- 清理后，重新连接应要么创建全新通道，要么明确失败。

## 常见错误

- 泄漏访问 token 或缓冲区。
- 重复释放接收缓冲区。
- 在尝试删除外部对象时永久阻塞。
- 将清理期间的 404 视为致命错误。
- 析构函数和 `CloseConnector` 各自释放同一成员，造成 double free。
