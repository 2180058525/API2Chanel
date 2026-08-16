# 任务：Agent Connector 完整实现蓝图

## 目标文件

- `ConnectorXxx.h`
- `ConnectorXxx.cpp`

## 目标

本文件把多个已实现 Connector 中稳定不变的 Adaptix 生命周期收敛为一份必实现蓝图，
避免只生成类外壳、遗漏私有 helper、保留占位函数，或把平台 API 差异误当成可以省略的
功能。

生成 Connector 时，先读取 `../agent-common-interfaces.md`，再读取本文件，最后读取
`10`、`11`、`12`、`13`、`14`、`16`、`17` 中与目标契约适用的专项规则。示例代码只说明
共同控制流；字段名、endpoint、状态码、资源层级和 Envelope 映射始终来自
`communication_model.md` 与 `api_info.json`。

## 实现完整性硬规则

生成前先在思考中建立“函数清单”，不另外写大型 IR 文件。函数清单分三组：

1. **Framework 固定函数**：每个 Connector 都必须声明并完整定义。
2. **通用控制流 helper**：只要对应能力适用，就必须声明并完整定义；分片与重组对所有
   信道无条件适用。
3. **平台物化 helper**：名称可以不同，但每个契约 operation、状态迁移和恢复入口必须
   有明确消费者。

禁止以下形式：

- 只有声明没有定义；
- 函数体只有 `return TRUE;`、`return FALSE;`、`TODO`、`not implemented`；
- 用 `(void)param` 消除告警后直接返回；
- 省略或改名规避必须存在的 chunk/reassembly helper；
- 已声明适用，却在函数体中不发 API 请求、不更新状态、不返回解析结果；
- 将“第三阶段会修复”作为第二阶段保留占位实现的理由。

除分片与重组 helper 外，不适用的私有 helper 应完全省略。所有信道的分片与重组
helper 必须在初次生成时写完并接入真实发送、poll、ACK 与 cleanup 控制流。

## 每个 Connector 固定存在的函数

| 函数 | 完成定义 |
| --- | --- |
| `ConnectorXxx()` | 初始化每个指针、handle、计数器、布尔值、时间和上限；加载必需的动态 API 或建立可延迟加载状态 |
| `~ConnectorXxx()` | 只调用幂等的 `CloseConnector()` |
| `SetProfile(...)` | 严格解析 `ProfileGeneric`、复制人工输入与 encrypted beat、读取真实 AgentID、设置默认值并验证 |
| `WaitForConnection()` | 执行认证、运行时发现、资源 verify/create，并验证 Listener Watermark 与运行时 AgentID；成功后才设置 `connected`。断连后按退避继续 poll，不得用 hello/server-hello 或 session fencing 重建身份 |
| `IsConnected()` | 返回唯一连接状态，不做网络请求 |
| `Disconnect()` | 只切换瞬时连接状态并清理本轮接收/临时状态；不得误删共享远端资源 |
| `Exchange(...)` | result 加密并发送或发送空 heartbeat，然后 poll task 并仅在收到非空数据时解密 |
| `RecvData()` / `RecvSize()` | 暴露 Connector 拥有的接收缓冲区 |
| `RecvClear()` | 在 framework 已消费数据后提交当前会话的 pending ACK/checkpoint，再释放缓冲区 |
| `Sleep(...)` | 保持秒单位，应用平台最小 poll interval 后委托 `Connector::Sleep` |
| `CloseConnector()` | 幂等关闭 handle、temp file、接收状态、profile/token/ID/checkpoint 内存和动态 API |

如果默认调试日志开启，还必须有一个真正展开 variadic 参数的 logger。

## 按能力条件存在的通用 helper

| 能力/契约 | 必须有的实现职责；函数名可按平台调整 |
| --- | --- |
| `ProfileGeneric` | `ParseProfile`：一个 document 解析一次，typed accessor 取字段，复制后释放 document |
| token/auth | `RefreshToken`/`EnsureTokenFresh`：构造正确 content type，解析 token 与 expiry，401/403 最多强制刷新重试一次 |
| HTTP | `HttpRequest`：endpoint 解析、header/body、状态码、循环读 EOF、有界 grow、空 204、错误分类和句柄清理 |
| runtime discovery | `ResolveRuntimeState`：按 operation keys 执行 self/default/list/search/create/direct-get/visibility wait |
| 资源验证 | `VerifyRoot`/`VerifyCarrierScope`：验证 exact marker、owner/tenant、type、parent/scope 和非删除状态 |
| 初始连接 | `EstablishPollingState`：使用 `SetProfile` 从 `this->agent->config->listener_type` 物化的 Listener Watermark 与运行时 AgentID，创建/验证 Agent-owned scope，并从有效 poll/heartbeat 开始通信 |
| 上行 | `SendHeartbeat`、`SendResult` 或统一 `SendEnvelope`：只做 transport encoding/chunking/API，不做 RC4 |
| 下行 | `PollTasks`/`PollInbound`：完整分页、两阶段分类、严格候选校验、dedupe、延迟 ACK |
| 删除为 ACK | `DeleteCarrier` + typed observation：只在当前会话 delivery/cleanup intent 已记录时把 404/tombstone/empty-items 收敛为完成 |
| checkpoint | `LoadCheckpoint`/`SaveCheckpoint`：仅在 Agent 本地、契约明确允许时保存 cursor/high-water/dedupe/pending ACK/assembly metadata；不得要求 Listener 重启后读取或恢复它 |
| chunking（所有信道） | 必须使用准确名称实现 `SendDataChunked`、`AcceptTaskChunk`、`OpenChunkTempFile`、`WriteChunkToTempFile`、`ReadChunkTempFile`、`FinalizeChunkAssembly`、`ResetChunkState`；详细遵循 `16` |
| resumable upload | session create、upload range、status probe、resume/finalize/expiry；不能用 simple upload 占位 |
| cleanup | `FreeOwnedState`、平台 exact-owned cleanup；不触碰 Listener root、其他 Agent 或普通用户对象 |

## 通用构造、析构与释放示例

成员必须显式初始化。不要依赖未说明的零初始化，也不要让析构函数重复一套释放逻辑。

```cpp
ConnectorXxx::ConnectorXxx()
{
    connected = FALSE;
    profile_credential = NULL;
    access_token = NULL;
    agent_id_hex = NULL;
    beat_data = NULL;
    beat_data_size = 0;
    recv_buffer = NULL;
    recv_size_val = 0;
    poll_interval_sec = DEFAULT_POLL_INTERVAL_SEC;
    recv_timeout_sec = DEFAULT_RECV_TIMEOUT_SEC;
    http_session = NULL;
    chunk_temp_file = INVALID_HANDLE_VALUE;
    chunk_temp_path = NULL;
    chunk_seen = NULL;
    chunk_part_sizes = NULL;
    chunk_object_ids = NULL;
    chunk_total = 0;
    chunk_count = 0;
}

ConnectorXxx::~ConnectorXxx()
{
    CloseConnector();
}

void ConnectorXxx::CloseConnector()
{
    connected = FALSE;
    RecvClear();
    ResetChunkState();             // 所有信道均适用
    CloseHttpHandles();
    FreeString(&access_token);
    FreeString(&profile_credential);
    FreeString(&agent_id_hex);
    if (beat_data) {
        LocalFree(beat_data);
        beat_data = NULL;
    }
    beat_data_size = 0;
}
```

实际实现中，`CloseConnector()` 调用的每个 helper 都必须幂等。分片重组不可省略；
只有没有长期 HTTP handle 时才省略对应 HTTP 成员和调用。

## `ProfileGeneric` 与 `SetProfile` 示例

只使用当前公共结构化 JSON parser。禁止复制旧案例中的 `FindKey`、
`JsonExtractString`、`TransportJsonExtractString`、按字段搜索引号/冒号、扫描
`"items"` 子串或 range-based object extraction。

```cpp
typedef struct {
    ULONG size;
    BYTE* data;
} ProfileGenericXxx;

BOOL ConnectorXxx::ParseProfile(const BYTE* data, ULONG size)
{
    TransportJsonDocument* doc = TransportJsonParsePackedString(
        data,
        size,
        (TransportLocalAllocFn)LocalAlloc,
        (TransportLocalFreeFn)LocalFree
    );
    if (!doc || !doc->Root) {
        if (doc) TransportJsonFree(doc);
        return FALSE;
    }

    const CHAR* credential = TransportJsonObjectGetString(
        doc->Root, "credential_field_from_contract");
    LONGLONG poll = 0;

    CHAR* ownedCredential = credential
        ? TransportStringCopy(credential, (TransportLocalAllocFn)LocalAlloc)
        : NULL;
    if (TransportJsonObjectGetInt64(doc->Root, "poll_interval_sec", &poll) &&
        poll >= MIN_POLL_INTERVAL_SEC && poll <= MAX_POLL_INTERVAL_SEC) {
        poll_interval_sec = (ULONG)poll;
    }

    TransportJsonFree(doc);
    if (!ownedCredential) return FALSE;
    if (profile_credential) LocalFree(profile_credential);
    profile_credential = ownedCredential;
    return TRUE;
}

BOOL ConnectorXxx::SetProfile(void* profile, BYTE* beat, ULONG beatSize)
{
    ProfileGenericXxx* generic = (ProfileGenericXxx*)profile;
    if (!generic || !generic->data || generic->size == 0 ||
        !this->agent || !this->agent->info ||
        (beatSize > 0 && !beat)) {
        return FALSE;
    }
    if (!ParseProfile(generic->data, generic->size)) return FALSE;

    agent_id_hex = (CHAR*)LocalAlloc(LPTR, 9);
    if (!agent_id_hex) return FALSE;
    _snprintf(agent_id_hex, 9, "%08x", this->agent->info->agent_id);

    beat_data = (BYTE*)LocalAlloc(LPTR, beatSize ? beatSize : 1);
    if (!beat_data) return FALSE;
    if (beatSize) memcpy(beat_data, beat, beatSize);
    beat_data_size = beatSize;     // 原始 encrypted beat，不加密、不解密
    return TRUE;
}
```

生成时用 `operator_supplied_fields` 的真实 JSON key 替换示例字段，并复制同一
acquisition group 的全部必需成员。`runtime_derived_fields` 不得成为
`ParseProfile` 的必填条件；它们由 `WaitForConnection()` 的解析流程获得。

## `WaitForConnection` 固定阶段

平台操作不同，但控制流不能缺段：

```cpp
BOOL ConnectorXxx::WaitForConnection()
{
    if (connected) return TRUE;
    if (!agent_id_hex || !beat_data) return FALSE;

    if (!EnsureTransportLoaded()) return FALSE;
    if (!EnsureAuthenticated()) return FALSE;
    if (!ResolveRuntimeState()) return FALSE;
    if (!ResolveOrCreateAgentOwnedResources()) return FALSE;
    if (!VerifyAgentOwnedResources()) return FALSE;
    ResetTransientPollState();                 // 不恢复 Listener 的进程内游标
    if (!EstablishPollingState()) return FALSE;

    connected = TRUE;
    return TRUE;
}
```

每一步的完成含义：

- `EnsureAuthenticated`：根凭证可用，token provenance/expiry 已验证；
- `ResolveRuntimeState`：所有 Agent 侧必需派生值都已由契约 operation 得到；
- `ResolveOrCreateAgentOwnedResources`：只复用 exact marker 对象；只创建模型标记为 Agent-owned 的角色并使用稳定幂等键；
- `VerifyAgentOwnedResources`：direct get 已确认 owner/tenant/type/parent/marker，必要时已通过
  visibility wait；
- `ResetTransientPollState`：连续请求失败达到阈值时，清除本地 transient poll/downlink/assembly/pending ACK；随后退避继续使用同一 Watermark + AgentID 发现状态，不能把已失效的物理对象 ID 静默复用；
- `EstablishPollingState`：Profile Watermark、运行时 AgentID 和 Agent-owned scope 已严格验证；首个 poll/heartbeat 可被 Listener 接收并触发 Listener-owned downlink 的发现/创建。

不得以 topology 差异增加显式 hello/server-hello；认证、资源解析、verify 与持续 poll 都不可删除。

## `Exchange`、接收缓冲与 `Sleep` 示例

```cpp
void ConnectorXxx::Exchange(
    BYTE* plainData,
    ULONG plainSize,
    BYTE* sessionKey)
{
    if (!connected || !sessionKey) return;

    if (plainSize > 0) {
        if (!plainData) return;
        EncryptRC4(plainData, plainSize, sessionKey, 16);
        if (!SendResult(plainData, plainSize)) {
            // 记录脱敏错误；SendResult 不再做 RC4
        }
    } else {
        SendHeartbeat();            // 空 tick，不做 RC4
    }

    if (!recv_buffer && PollTasks() &&
        recv_buffer && recv_size_val > 0) {
        DecryptRC4(recv_buffer, recv_size_val, sessionKey, 16);
    }
}

BYTE* ConnectorXxx::RecvData() { return recv_buffer; }
int ConnectorXxx::RecvSize() { return (int)recv_size_val; }

void ConnectorXxx::RecvClear()
{
    if (pending_delivery_ack) {
        CommitPendingAck();         // 若契约规定 consume 后 ACK
    }
    if (recv_buffer) {
        LocalFree(recv_buffer);
        recv_buffer = NULL;
    }
    recv_size_val = 0;
}

void ConnectorXxx::Sleep(
    HANDLE wakeupEvent,
    ULONG workingSleep,
    ULONG sleepDelay,
    ULONG jitter,
    BOOL hasOutput)
{
    if (workingSleep < poll_interval_sec)
        workingSleep = poll_interval_sec;
    Connector::Sleep(
        wakeupEvent, workingSleep, sleepDelay, jitter, hasOutput);
}
```

如果 ACK 在 durable receive commit 后立即完成，而不是 framework consume 后完成，则
删除 `pending_delivery_ack` 分支，并在 `PollTasks` 中按契约提交。不得既在 poll 又在
`RecvClear` 重复删除。

## Logger 示例

```cpp
void XxxLog(const CHAR* level, const CHAR* format, ...)
{
    CHAR line[1200] = {0};
    int prefix = _snprintf(line, sizeof(line), "[%s] ", level);
    if (prefix < 0) return;

    va_list args;
    va_start(args, format);
    int body = _vsnprintf(
        line + prefix, sizeof(line) - (size_t)prefix - 3, format, args);
    va_end(args);
    if (body < 0) body = 0;

    size_t used = (size_t)prefix + (size_t)body;
    if (used > sizeof(line) - 3) used = sizeof(line) - 3;
    line[used++] = '\r';
    line[used++] = '\n';
    line[used] = 0;
    OutputDebugStringA(line);
}
```

日志中只能记录长度、状态码、脱敏 Watermark/AgentID、方向、chunk/page 序号和错误分类。

## 平台差异化 helper 的详细功能契约

### 认证

`EnsureAuthenticated`/`RefreshToken` 必须按
`auth.credential_use_contract` 实现以下全部适用行为：

1. 使用正确 acquisition group 字段构造 token/signature/API-key 请求；
2. 按契约注入 header/query/body，不混用位置；
3. 解析 token、token type、expiry 和必需 identity；
4. 按 `auth.scope_hierarchy` 对 token 返回的 scope 做向下闭包，校验覆盖
   `selected_apis` 全部操作（每个操作的 `required_scopes` 任一命中即可）；未覆盖按
   terminal 权限错误处理，不得进入刷新重试循环；
5. 在本地保存绝对或单调 expiry，提前有界刷新；
6. API 返回契约指定的 401/403 时强制刷新并仅重放一次可安全重放的请求；
7. 429/5xx 使用 operation 的 retry budget；不把永久权限错误当成刷新循环；
8. 不记录 credential/token。

### HTTP 与 selected API wrapper

底层 `HttpRequest` 只负责 wire transport；每个 selected operation 应有一个语义 wrapper，
例如 `ListCarrierPage`、`CreateCarrier`、`GetCarrier`、`DeleteCarrier`。wrapper 必须：

- 只发送 execution slice 中声明的字段；
- 接受所有 path/scope 参数，不能从全局错误猜测 parent；
- 检查业务状态码与 HTTP 状态码；
- 对每个 JSON 响应 body 使用 `TransportJsonParse` 解析一次；raw bytes/file stream
  按契约直接流式处理；
- 返回 owned ID/token/typed observation，不返回指向已释放 JSON document 的指针；
- create 返回 ID 后先 direct-get verify，再进入 visibility wait；
- delete 支持契约化 `present/deleted_tombstone/absent/error`，不把任意 404 当成功。

HTTP body 读取必须循环到 EOF，并在 `used + got + 1` 前检查溢出和
`MAX_HTTP_RESPONSE_SIZE`。grow 必须 allocate-copy-free；失败不能伪装为空页。

### 资源发现与 topology 物化

根据 `selected_topology` 实现对应物理作用域：

| topology | Agent 侧必须解析/创建/验证 |
| --- | --- |
| `listener_agent_direction_carrier` | 解析 Listener root；创建/复用当前 Agent container 与 uplink；发布有效 poll 后只发现/验证 Listener 创建的 downlink；仅 poll 当前 downlink，绝不创建 downlink |
| `listener_agent_carrier` | Listener root；当前 Agent container；direction 由 target binding 或 Carrier 字段决定 |
| `listener_direction_carrier` | Listener root；共享 uplink/downlink scope；每个 Carrier 严格校验 `agent_id` |
| `listener_carrier` | Listener root 或单共享 scope；`agent_id` 与 direction 都由 encoded fields 严格路由 |

所有 list/find 必须完整分页并两阶段分类。多候选时按契约确定性选择或返回歧义错误；
不得取第一页第一项。create 只创建 exact protocol-owned 对象，并保存 idempotency key、
返回 ID 和 visibility 状态。

“owned”必须解释为模型中的 `creation_owner`，不能解释为“当前 Connector 能访问”。非 Agent-owned 角色即使 API 权限允许 create，也只能 discover/direct-get/verify。对于四层拓扑，downlink 的首次发现发生在有效 poll 发布之后；未发现时继续有界 poll，不得从通用 helper 走 create fallback。

### 稳定轮询身份

`EstablishPollingState` 必须：

1. 从 `agent->info->agent_id` 读取运行时 AgentID，并在 `SetProfile` 中从 `agent->config->listener_type` 取得并格式化 Listener 实例 Watermark；
2. 将所有 resource marker、Envelope 和 dedupe key 绑定到 `protocol + Watermark + AgentID + direction + msg_id`；
3. 轮询契约规定的 scope，继续跨纯噪声页翻页；
4. 先识别候选，再严格验证 protocol、Watermark、AgentID、direction、creator、TTL、hash 和 chunk bounds；
5. Listener 重启后，继续使用相同 identity 的有效 poll 重新建立它的 transient state；
6. Agent 进程重启后使用框架生成的新 AgentID，创建/发现新的 Agent scope，不与旧对象混合。

### 上行发送

`SendHeartbeat` 与 `SendResult` 可以共享 `SendEnvelope`，但调用者语义必须清楚：

- heartbeat 是空 payload/tick，必须可幂等合并或由 TTL cleanup；
- result 输入已经由 `Exchange` 使用 session key 加密；
- 先计算完整 payload/chunk hash、稳定 `msg_id` 和 total，再创建第一片；
- 每个写操作保存 physical ID；部分发布失败时仅在当前 Agent 进程按本地 checkpoint 或 exact-owned cleanup 收敛；Listener 重启后由后续 poll 重新发现/投递，不要求恢复它的进程内状态；
- 达到单对象上限时应用层分片；支持 upload session 时同时使用 resumable transport。

### 下行 polling 与两阶段分类

`PollTasks` 至少拆成“请求页 → 解析页级 continuation → 候选识别 → 候选严格处理”四步。

平台候选识别只使用契约 discriminator，例如 parent/scope、object type、ownership marker、
sender、direction 或标题前缀。非候选缺少 `data`、hash、chunk 字段时必须忽略，且不进入
dedupe/ACK。只有候选正匹配后才严格验证完整 Envelope、TTL、Watermark、AgentID、hash、
chunk bounds 和 payload。

分页循环必须：

- 使用合法 page size 或按契约省略；
- 页内无 Carrier 但有 continuation 时继续；
- 检测 token 重复；
- 单轮 budget 用尽时保存 continuation/checkpoint；
- descending/insertion-sensitive API 使用 bounded newest-page rescan + stable-ID dedupe；
- 找到一个分片不能提前结束，除非已经完成一个可交付逻辑消息且 checkpoint 已保存。

### Dedupe、ACK 与 checkpoint

至少区分 physical object ID 与 logical `msg_id`：

- physical dedupe 防止同一对象重复读取；
- logical dedupe 防止已完成 task 重复执行；
- 非候选不能写入任一 dedupe 集；
- 正匹配但畸形的候选保持未 ACK/未删除，并记录隔离/错误状态；
- ACK 只在 payload 完整校验、当前会话 delivery record/checkpoint 成功之后执行；
- Agent 本地 checkpoint 写入必须先写临时文件并原子替换，或使用契约认可的本地 storage；
- checkpoint 为 JSON 时使用结构化 JSON parser，不能使用旧字符串搜索 helper；契约
  若选择 versioned binary checkpoint，则必须逐字段长度/上限校验和原子持久化。

### Chunk、file 与 resumable

每个信道无条件完整实现 `16_chunking_and_reassembly.md`。尤其：

- `OpenChunkTempFile` 必须真正创建独占 temp file；
- `WriteChunkToTempFile` 必须 checked 64-bit offset、seek 并循环写满；
- `ReadChunkTempFile` 只在 Adaptix 需要连续 buffer 时按最终大小一次读取；
- `FinalizeChunkAssembly` 必须验证 bitmap、每片大小、最终长度与完整 hash，成功
  delivery commit 后才能安排 ACK；
- `ResetChunkState` 必须 close handle、delete temp path、释放 bitmap/size/hash/object-ID；
- 任何上述函数都不得是占位 `return FALSE`；
- `SendDataChunked` 与 `AcceptTaskChunk` 必须从真实上行发送和下行 poll 路径可达；
  仅有函数定义但没有调用视为未实现。

### Cleanup

区分三种动作：

- `Disconnect`：瞬时断连时不删除共享远端 hierarchy；清除 transient poll 状态、应用有界退避并调用 `WaitForConnection()` 继续使用同一 Watermark + AgentID；
- `CloseConnector`：幂等释放本地资源，远端只做有界 exact-owned best effort；
- Listener `agent_remove`：按通信契约删除/墓碑该 Agent 的资源，不触碰 root 或其他 Agent。

## 生成时的完成定义

以下项目用于约束一次生成的内容，不调用 structure validator、AX checker、编译器或
测试工具；正式验证仍完全属于第三阶段。写每个函数时必须同时满足：

- 头文件中每个方法在 `.cpp` 有且只有一个非占位定义；
- `.cpp` 中使用的每个成员都在头文件声明并由构造函数初始化；
- 每个 owned 指针/handle 都有唯一释放路径，`CloseConnector` 可重复调用；
- 每个 selected API operation key 都有 wrapper 或明确 call site；
- 每个状态迁移都包含成功 record、retry、terminal error、断连检测和持续 poll 恢复入口；
- `SetProfile`、每个 JSON HTTP response、JSON checkpoint 各自只解析一次 JSON
  document；raw/binary 路径不伪装成 JSON；
- 没有 `FindKey`、`JsonExtract*`、`TransportJsonExtract*`、range-based JSON object scan；
- 没有 `BYTE** chunk_parts` 或完整 Base64 分片常驻内存；
- 没有空 helper、占位返回、未使用参数假实现；
- framework 固定函数、认证、runtime discovery、handshake、heartbeat、result、task、
  pagination、ACK、cleanup、双向 chunk/reassembly 和 recovery 全部闭环。
