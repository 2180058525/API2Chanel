# 框架身份与恢复契约

所有 API2Channel 生成的协议都遵循 AdaptixC2 Beacon HTTP 的身份与恢复语义。

## 身份来源

- `listener_id` 必须逐字使用框架在 `TransportProfile.Watermark` 中保存并传递的 Listener Watermark。它是具体 Listener 实例的稳定 8 位小写十六进制标识，不是 Listener 类型，也不是人工输入。
- `agent_id` 必须在 Connector 运行时从 `agent->info->agent_id`（或当前框架等价公开字段）读取。Beacon 在 Agent 进程启动时生成它；进程重启得到新的 AgentID。
- 平台对象、Envelope 和 cleanup 的精确归属键是 `(protocol, listener_id, agent_id, direction, msg_id)`。禁止使用平台对象 ID 代替任一框架身份。
- Envelope 和平台 marker 禁止定义或传输 `generation`、session epoch、旧会话 fencing 字段。

## Beacon HTTP Watermark 数据流

以下链路以当前 AdaptixC2 Beacon HTTP 实现为准，必须完整物化到每个平台的通信模型：

1. `TsListenerStart` 在 Listener extender 的 `Create` 返回后，保留一个有效的 `ListenerData.Watermark`，仅在该字段为空或格式非法时才生成新的 8 位十六进制值，并写入 Teamserver 的 `ListenerData`/watermark 索引。外部 Listener 的 `Create(name, config, custom)` 和 `Start()` 不会在该调用中收到 Teamserver 后生成的值。
2. Agent build 时，`TsListenerGetProfile` 返回 Teamserver 保存的 Watermark 与 Listener `GetProfile()` 返回的 profile；`ts_agent_builder.go` 构造 `TransportProfile{Watermark, Profile}`。
3. Beacon 的 `GenerateProfiles` 将 `TransportProfile.Watermark` 按 base-16 解析为 32-bit 整数，作为公共 profile packing 中紧邻通用 Agent 参数后的 `listener_type` 槽位。HTTP profile 的后续字段及新协议 `ProfileGeneric.data` 都不是 Watermark 的来源。
4. Agent 的 `AgentConfig` 将该槽位 `Unpack32()` 至 `listener_type`。Connector 在 `SetProfile` 中确认 `this->agent` 和 `this->agent->config` 非空后，把 `listener_type` 格式化为 8 位小写十六进制 `listener_id`，供所有 marker、Envelope、poll、routing 和 cleanup filter 使用。
5. Listener 在首次平台操作前取得同一值只能采用下列两种已证明路径之一，并把所选路径写入 `api_info.framework_identity_contract.listener_watermark.listener_route`：
   - **框架注入路径**：已有接口/回调在首次平台操作前提供已保存的 Watermark；Listener 只消费它。
   - **外部 Listener 自有创建路径**：首次 `Create` 在没有有效持久状态时安全生成 `^[0-9a-f]{8}$` Watermark，将其作为仅内部的 `listener_watermark` 写入 `customData`，并在同一次 `Create` 的 `ListenerData.Watermark` 返回；重启后的 `Create(customData)` 恢复并返回完全相同的值；`Edit` 也必须返回该值。Teamserver 随后只负责保留、索引并传递这个已存在的值。

   后一种路径不是“绕过框架”：必须在 `Create` 返回时把值交给 `ListenerData`，不能在 `Start` 临时生成，不能只写远端对象，也不能把 `customData` 当作 Agent 可见 profile。若两种路径均无法证明，才以 `framework_listener_watermark_lifecycle` 阻断；不得使用 `protocol`、Listener 名称、JSON profile、平台 resource ID 或任意未持久化随机值替代。

当前源码证据：`AdaptixServer/core/server/ts_listeners.go`、`core/server/ts_agent_builder.go`、`extenders/beacon_agent/pl_main.go`、`extenders/beacon_agent/src_beacon/beacon/AgentConfig.cpp` 和 `AgentConfig.h`。

## 生命周期

1. Listener 在 Create/Edit 中返回的 `ListenerData.Watermark` 由 Teamserver 保存；Agent payload 由同一运行 Listener 的 `GetProfile()` 与该已保存 Watermark 共同生成。Watermark 经 `TransportProfile` 的独立 packing 注入，不在平台 profile JSON 中。
2. Agent 启动后以运行时 AgentID 创建/发现仅属于自己的平台范围，并持续 poll/heartbeat。
3. Listener/服务器重启不使仍在运行的 Agent 失效。Listener 在下一个有效 poll/heartbeat 上按稳定 Watermark 与 AgentID 恢复内存中的运行态，随后正常处理 task/result。
4. Agent 进程重启会生成新的 AgentID，因而进入新的平台范围；旧 AgentID 的残留只按 TTL 和精确 owned cleanup 回收，绝不能被新 Agent 读取或删除。

## 幂等与安全

- Listener 重启后的恢复依赖稳定 AgentID、平台 message/resource ID、逻辑 `msg_id`、完整分页和精确 ACK/delete；不得通过强制重新 clienthello/serverhello 或让 Agent 改写身份恢复。
- 同一 AgentID 的旧 message 只能在验证协议、Watermark、AgentID、direction、TTL、hash 和 `msg_id` 去重后处理。已 ACK 的 message 物理删除；删除失败只在当前进程内以稳定 ID 重试。
- 所有 marker、查询过滤和 cleanup 至少同时匹配 `protocol + listener_id + agent_id`，并在适用时匹配 direction、creator、msg_id。普通平台资源零副作用。
