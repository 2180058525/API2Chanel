# 任务：Agent Profile 解析

开始前读取 `../agent-common-interfaces.md`。`ProfileGeneric` 来自 Adaptix packed
string，使用 `TransportJsonParsePackedString`；HTTP/API response body 使用严格的
`TransportJsonParse`。不得在 Connector 中实现字符串搜索式 JSON helper。

## 目标文件

`ConnectorXxx.cpp`

## 目标

在 `ParseProfile`/`SetProfile` 中解析 listener profile JSON 和初始 beat 数据，并为
后续认证与运行时解析建立完整、Connector-owned 的初始状态。共同控制流和可复制骨架见
`15_agent_connector_implementation_blueprint.md`。

## ⚠️ 关键：Profile 类型不匹配会导致 Agent 瞬间崩溃

全新协议使用 `ProfileGeneric{size, data}` — 而非专用的 `ProfileXxx` 结构体。
传递给 `SetProfile` 的 `void* profile` 始终是 `AgentConfig.h` 编译出的内容。
由于 `AgentConfig.h` 对新协议没有 `BEACON_XXX` 分支，它会落入 `#else`
分支并创建 `ProfileGeneric`。如果 `SetProfile` 将 `void* profile` 强制转换为
专用的 `ProfileFeishuCalendar*`（或类似结构体），结构体布局完全错误：

| ProfileGeneric            | ProfileFeishuCalendar    |
|---------------------------|--------------------------|
| `ULONG size`              | `BYTE* app_id`           |
| `BYTE* data`              | `BYTE* app_secret`       |
|                           | `BYTE* calendar_id`      |
|                           | ...                      |

`ProfileGeneric.size`（一个小整数如 200）被读取为 `ProfileFeishuCalendar.app_id`
（一个指针），然后解引用地址 `0x000000C8` 导致**瞬间访问违规崩溃，没有任何日志、没有调试输出、什么都没有**。崩溃发生在任何日志宏或验证检查可以执行之前。

## 🔴 新协议的强制规则

```cpp
BOOL ConnectorXxx::SetProfile(void* profile, BYTE* beat, ULONG beatSize)
{
    // ✅ 正确：新协议 → 解析 ProfileGeneric JSON
    typedef struct {
        ULONG size;
        BYTE* data;
    } ProfileGenericXxx;
    ProfileGenericXxx* prof = (ProfileGenericXxx*)profile;
    TransportJsonDocument* doc = TransportJsonParsePackedString(
        prof->data, prof->size,
        (TransportLocalAllocFn)LocalAlloc,
        (TransportLocalFreeFn)LocalFree);
    // 从 doc->Root 使用 typed accessors 取字段，复制为 owned memory，
    // 然后 TransportJsonFree(doc)。

    // ❌ 绝不这样做：强制转换为 AgentConfig.h 不为该协议编译的专用结构体
    ProfileFeishuCalendar* prof = (ProfileFeishuCalendar*)profile; // 瞬间崩溃！
}
```

## 必需行为

- **新协议**：将 `void* profile` 强制转换为 `ProfileGeneric*`（或等效的本地
  typedef），从 `data/size` 使用 `TransportJsonParsePackedString` 严格解析一次，再用
  typed accessors 读取每个字段。
- **已知协议**（已有 `AgentConfig.h` 分支）：强制转换为专用的 `ProfileXxx*` 并直接读取字段。
- **绝不**为了获取 profile 类型而包含 `AgentConfig.h` — 它有条件编译，不会匹配新协议。
- 将所需字符串复制到 connector 拥有的内存中（func->LocalAlloc）。
- 如果需要握手，将 `beat` 逐字节复制到 connector 拥有的内存中。`beat` 已经由 agent core 使用 listener `encrypt_key` 加密，connector 不得修改、不得 RC4 加密/解密、不得从 `beat[4:8]` 派生真实 `AgentID`。
- `Connector::SetAgent(g_Agent)` 会在 `SetProfile` 前执行。新 connector 必须通过 `this->agent->info->agent_id` 读取真实 AgentID，并格式化为 8 位十六进制用于第三方元数据/对象名/路径。
- `TransportProfile.Watermark` 不会注入 `ProfileGeneric.data`。框架在公共打包序列中传递它，并在 Agent 端解包为 `this->agent->config->listener_type`；Connector 必须检查 `this->agent->config`，将该值格式化为 8 位小写十六进制 `listener_id`，用于所有资源范围、Envelope 与 cleanup filter。
- 为轮询间隔、超时和最大消息大小应用默认值。
- 解析并验证全部 `credential_model.operator_supplied_fields`、不可派生 selector 和通用运行参数；`operator_acquisition_groups` 中共同取得的必需成员必须全部复制、使用并在关闭时释放，不得因 profile 缺少 `runtime_derived_fields` 而失败。
- 在首次通道操作前，按 `runtime_derived_fields[].agent_resolution` 使用同一根凭证自动换取 token 并解析 calendar/folder/container/tenant 等值，或消费框架明确支持的 listener 运行时注入值。
- 在缺少必需字段时返回 `FALSE`。

## JSON 解析规则

- 必须 `#include "TransportUtils.h"`，并以当前 framework 头文件为最终签名来源。
- Profile packed string 只调用一次 `TransportJsonParsePackedString`。
- 字符串用 `TransportJsonObjectGetString`/`TransportJsonPathGetString`，整数用
  `TransportJsonObjectGetInt64`，布尔值用 `TransportJsonObjectGetBool`；嵌套对象和
  数组用 `TransportJsonObjectGet`、`TransportJsonArrayGet` 与
  `TransportJsonArraySize`。
- accessor 返回的字符串属于 document；在 `TransportJsonFree` 前使用
  `TransportStringCopy` 复制所有需长期持有的字段。
- **JSON 字段名**必须与 listener 的 `TransportConfig` JSON 标签完全匹配（例如
  `poll_interval_sec`、`recv_timeout_sec`、`max_event_length`）。
- 不得调用为旧 Connector 兼容保留的 `TransportJsonExtractString`、
  `TransportJsonExtractStringInRange`、`TransportJsonExtractInt`；不得实现
  `FindKey`、`JsonExtract*`、按引号/冒号搜索或 range-based object scan。
- 解析失败、类型错误、required 字段缺失或数值越界时释放 document 和本次新分配的
  owned values，再返回 `FALSE`；不得留下半初始化 state。

## 必需字段

直接派生自四个一阶段 artifact，不得要求独立 `AuthSpec` 或 `CommunicationStateMachine` 文件：

- `api_info.json.credential_model.operator_supplied_fields`、
  `operator_acquisition_groups`、`auth.required_fields` 与
  `auth.credential_use_contract` 的 acquisition-action-minimal listener profile mapping；
  不读取 `auth_setup.md`
- `api_info.json.credential_model.runtime_derived_fields` 的 Agent 侧解析方式；这些字段不是 profile 必填输入
- `communication_model.md` 的状态机初始条件
- `api_info.json.selected_apis` 的路径参数和通道资源 ID
- 通用运行时字段：轮询间隔、接收超时、最大对象/消息长度

## 内存规则

- 使用 `func->LocalAlloc`（或等效的运行时分配）。
- 在 `CloseConnector` 中释放所有拥有的字符串和缓冲区。
- 避免 `LocalReAlloc(NULL, ...)`；使用固定分配和复制。
- 将释放的指针置空。

## 常见错误

- 🔴 **致命**：为新协议将 `void* profile` 强制转换为专用的 `ProfileXxx*` 结构体 — 在任何日志输出之前崩溃。
- 🔴 **致命**：依赖 `AgentConfig.h` 为新协议提供 `BEACON_XXX` 分支 — 它没有，添加它是无必要的胶水代码。
- 对新协议假设 profile 是平台特定的结构体。
- 在必需凭据为空时返回成功。
- 把 access token、`calendar_id`、`folder_id`、tenant/workspace ID 等可派生值当作 profile 必填字段，或因其缺失而返回 `FALSE`。
- 存储指向 profile 缓冲区的指针而不复制。
- 在 connector 关闭时未能释放 profile 字符串。
- Go `TransportConfig` 标签与 C++ typed accessor 使用的 JSON 键名不匹配。
- 使用旧 `TransportJsonExtract*` 或私有字符串搜索 parser，导致嵌套对象、转义、
  whitespace、同名 key 或数组响应被错误解析。
- 从 encrypted `beat[4:8]` 读取 agent ID。该值是密文字节，会导致 listener 用真实 AgentID 注册，而 agent 用错误 ID 轮询任务/发送心跳。
- 在 `SetProfile` 中对 beat 调用 `EncryptRC4` 或 `DecryptRC4`。beat 加密边界属于 agent core 和 listener，不属于 connector。
- 在 `this->agent` 或 `this->agent->info` 为空时继续使用真实 AgentID。应返回 `FALSE` 并在日志中说明。
