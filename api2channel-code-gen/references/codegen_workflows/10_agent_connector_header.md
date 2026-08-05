# 任务：Agent Connector 头文件

## 目标文件

`ConnectorXxx.h`

## 目标

为第三方通信通道声明 C++ connector 类。

开始前必须读取 `15_agent_connector_implementation_blueprint.md`。头文件不是只列
framework virtual methods 的外壳；它还必须声明目标契约实际使用的认证、HTTP、
runtime discovery、资源 verify/create、handshake、send/poll、两阶段分类、ACK、
checkpoint、chunk/resumable 和 cleanup helper。反过来，不适用的 helper 不得为了
套模板而声明。

## ⚠️ Profile 类型规则

对于**全新协议**，connector 将从框架接收 `ProfileGeneric{size, data}`
（因为 `AgentConfig.h` 中没有 `BEACON_XXX` 分支）。**不要**
定义专用的 `ProfileXxx` 结构体并期望 `AgentConfig.h` 来填充它 — 这不会
发生。只定义一个本地 typedef 来匹配 `ProfileGeneric` 布局，在 `SetProfile` 中使用它，
并从 `data` 解析 JSON。

## 必需结构

```cpp
#pragma once

#include <windows.h>
#include "Connector.h"
#include "TransportUtils.h"

class ConnectorXxx : public Connector
{
private:
    // profile 字段（所有拥有的字符串通过 func->LocalAlloc 分配）
    // agent_id_hex / 对象 ID / 游标
    // File/Object model: root/agent/uplink/downlink folder IDs
    // File/Object inbound chunks: temp handle/path、bitmap、part sizes/hashes、remote IDs；不保存所有chunk bodies
    // 接收缓冲区
    // 如果需要自包含动态加载，使用 API 函数指针结构体
    // （对于 wininet 不要依赖 ApiLoader.h — 在构造函数中加载）

    // 每个新协议通常需要
    BOOL ParseProfile(const BYTE* data, ULONG size);
    BOOL EnsureAuthenticated();
    BOOL ResolveRuntimeState();
    BOOL ResolveOrCreateAgentOwnedResources();
    BOOL VerifyAgentOwnedResources();
    BOOL DoHandshake();
    BOOL SendHeartbeat();
    BOOL SendResult(const BYTE* data, ULONG size);
    BOOL PollTasks();
    void FreeOwnedState();

    // 仅按 api_info/communication_model 适用性添加：
    // HttpRequest / selected-operation wrappers / page parser /
    // candidate classifier / checkpoint / chunk temp-file /
    // resumable upload / exact-owned cleanup

public:
    ConnectorXxx();
    ~ConnectorXxx();

    BOOL SetProfile(void* profile, BYTE* beat, ULONG beatSize) override;
    BOOL WaitForConnection() override;
    BOOL IsConnected() override;
    void Disconnect() override;
    void Exchange(BYTE* plainData, ULONG plainSize, BYTE* sessionKey) override;
    BYTE* RecvData() override;
    int RecvSize() override;
    void RecvClear() override;
    void Sleep(HANDLE wakeupEvent, ULONG workingSleep, ULONG sleepDelay, ULONG jitter, BOOL hasOutput) override;
    void CloseConnector() override;
};
```

## 规则

- 先读取 `../agent-common-interfaces.md`。不要在 Connector class 中声明已经由
  `TransportUtils`、`Encoders`、`utils`、`Crypt` 或 `Packer` 提供的通用 helper。
- 上述私有函数名是共同职责示例，可以按平台调整；但
  `15_agent_connector_implementation_blueprint.md` 的功能清单不能缺项。每个声明必须
  在 `.cpp` 中有且只有一个完整定义，不能是占位函数。
- 不要声明 `ConnectorXxxRegister`。
- 不要包含 `ConnectorManager.h`。
- 不要求编辑 `ApiLoader.h/.cpp`。
- 声明一个公共默认构造函数 `ConnectorXxx()`。框架工厂将新协议构造为 `new ConnectorXxx()`，因此仅暴露带参数构造函数（如 `ConnectorXxx(XXXFUNC*)`）的 Connector 可能单独编译通过，但复制到真实框架后会失败。
- **不要**定义专用 profile 结构体并期望 `AgentConfig.h` 提供它 — 对于新协议，profile 以 `ProfileGeneric` 形式提供。
- 声明真实 agent ID 成员，例如 `CHAR* agent_id_hex`，由 `this->agent->info->agent_id` 格式化得到。不要从 encrypted `beat[4:8]` 派生该值。
- 如需保存 beat，声明 `BYTE* beat_data` 和 `ULONG beat_data_size`，其内容必须是 `SetProfile` 收到的原始 encrypted beat 副本。
- 将协议特定的 API 函数指针结构体保持在此 connector 对内部。
- 使用默认开启的编译时调试日志宏。生成的 connector 头文件必须直接 `#define XXX_DEBUG`
  或提供等效的默认开启开关，使 agent 在真实运行时默认写入 `<protocol>_debug.log`。
  不得生成被注释掉的 `//#define XXX_DEBUG` / `// #define XXX_DEBUG` 作为默认状态。
- 日志宏仍需支持通过手动注释 `#define XXX_DEBUG` 或改动单一开关关闭日志；但默认生成结果必须开启日志。
- agent 日志不得记录完整凭据、access token、refresh token、session key、明文 task/result body 或完整加密 payload；
  只记录长度、HTTP 状态、事件/对象 ID、方向、agent_id、chunk 序号、分页/游标/sync 状态和错误码。
- 如果现有 agent 风格避免使用 STL，则避免大量使用 STL。
- File/Object模型声明root/agent/uplink/downlink folder ID；所有模型都声明
  temp-file assembly 状态。动态API表必须包含64位seek（Windows为
  `SetFilePointerEx`）、文件create/write/read/close/delete所需函数。不得声明
  `BYTE** chunk_parts`作为大文件接收策略。
- 四层拓扑即使声明 `downlink` ID，也只能通过 discover/list/get 填充该成员；不得为
  downlink 声明或生成 create fallback。`ResolveOrCreateAgentOwnedResources` 只允许创建
  Agent container 与 uplink。
- 所有信道必须声明 `SendDataChunked`、`AcceptTaskChunk`、
  `OpenChunkTempFile`、`WriteChunkToTempFile`、`ReadChunkTempFile`、
  `FinalizeChunkAssembly`、`ResetChunkState` 及完整状态，并由构造函数初始化、由
  `CloseConnector` 唯一收敛释放。只有 checkpoint、resumable 或长期 HTTP handle
  可在通信契约不需要时省略；禁止生成空 helper。

## Profile 结构体规则（新协议）

```cpp
// ✅ 正确 — 匹配 AgentConfig.h 实际给 connector 的内容：
#ifndef PROFILE_XXX_STRUCT
#define PROFILE_XXX_STRUCT
// 仅用于文档/验证。SetProfile 使用本地 ProfileGeneric typedef
// 因为 AgentConfig.h 在没有 BEACON_XXX 的情况下编译。
#endif
```

头文件可以定义一个受保护的 profile 结构体用于参考/文档，但：
- `SetProfile` 仍然必须转换为 `ProfileGeneric`（而非此结构体）并解析 JSON。
- 该结构体在新协议中不在运行时使用。
- 如果协议后来成为"已知"协议并获得 `AgentConfig.h` 分支，则该结构体必须与服务端 `PackArray` 的参数顺序完全匹配。

## API 函数指针（自包含动态加载）

如果 connector 需要 WinINet（或其他 DLL），在构造函数中通过 `LoadLibraryA` + `GetSymbolAddress` 加载。示例模式：

```cpp
struct XXXFUNC {
    DECL_API(LocalAlloc);
    DECL_API(LocalReAlloc);
    DECL_API(LocalFree);
    DECL_API(LoadLibraryA);
    DECL_API(GetProcAddress);
    DECL_API(GetLastError);
    // wininet 函数指针...
};

ConnectorXxx::ConnectorXxx()
{
    this->func = (XXXFUNC*)ApiWin->LocalAlloc(LPTR, sizeof(XXXFUNC));
    this->func->LocalAlloc = ApiWin->LocalAlloc;
    // ...
    HMODULE h = this->func->LoadLibraryA("wininet.dll");
    // 通过 GetSymbolAddress 使用哈希常量解析...
}
```

不要依赖 `ApiLoadFeishu()` 或 `ApiLoader.cpp` 中类似的辅助函数 — 这些仅适用于已知协议，并且需要编辑框架胶水代码。

## 验收检查

- `class ConnectorXxx : public Connector` 存在。
- 存在公共默认构造函数 `ConnectorXxx()`，可以通过工厂检查 `return new ConnectorXxx();` 来实例化。
- 所有虚方法都以匹配的签名声明。
- 没有框架胶水包含或注册函数。
- 所有适用的私有 helper 均已声明；所有声明均有非占位定义。
- 没有用于运行时转换的专用 `ProfileXxx` 结构体（仅 `ProfileGeneric`）。
- 没有 `agent_id` 成员注释为“from beat bytes[4:8]”。使用 `agent_id_hex` 表示真实 Adaptix AgentID。
- 生成与通用 Connector 接口兼容的头文件；stub 与真实 framework 编译由第三阶段执行。
