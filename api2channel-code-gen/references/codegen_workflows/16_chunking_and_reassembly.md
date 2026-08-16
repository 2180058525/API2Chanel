# 任务：大负载分片与重组

## 目标文件

- `beacon_listener_<protocol>/pl_transport.go`
- `ConnectorXxx.cpp`
- `ConnectorXxx.h`（分片状态字段）

## 目标

每个第三方通道对单个 API 对象都有负载大小限制（如评论正文限制、事件描述限制、消息长度限制）。本工作流定义如何在发送方将大型 Adaptix task/result 字节拆分为多个 API 对象（分片），以及如何在接收方将这些分片重新组装为完整消息。

## 适用范围：所有信道

每个生成信道都必须实现双向应用层分片与重组。平台容量只决定
`CHUNK_RAW_SIZE`，不决定是否生成该能力。即使单对象容量看似足以容纳常见命令、
当前 mock 只发送小任务、平台支持 resumable upload，或 topology 不是 File/Object，
也不得省略。

- Listener → Agent：Listener 分片发送 task/file；Agent 落盘重组。
- Agent → Listener：Agent 分片发送 result/file；Listener 有界重组。
- `total=1` 是分片协议的单片退化形式，仍执行字段、size、hash、identity 与 ACK
  顺序校验。
- resumable/session upload 只承载某个应用层对象，不能替代应用层分片。

## 分片大小确定

原始分片大小（`CHUNK_RAW_SIZE`）必须从以下全部限制中取最小值推导：

1. `api_info.json.carrier_contract.capacity_selection` 选中 binding 的已证明安全容量；该值必须至少为 10240 bytes。只有 secondary lower-bound 时仍使用其保守安全值生成代码，同时保留真实平台验证义务。
2. 接收端完整 Envelope JSON parser 的输入上限，仅在完整 Envelope 实际进入该 parser 时适用。先从当前 framework 公共 JSON实现读取 `MAX_ENVELOPE_PARSE_SIZE`；raw/media body 采用流式二进制读取时，正文不受 metadata JSON parser 限制。
3. HTTP 单对象读取与单页响应的有界容量；列表会内联完整 payload 时，还要把分页
   wrapper、同页其他对象和 footer 算入 `MAX_HTTP_RESPONSE_SIZE`。
4. payload 嵌入 JSON/text 字段并经过 Base64 编码时，必须同时满足：
   `4 * ceil(CHUNK_RAW_SIZE / 3) + ENVELOPE_OVERHEAD_MAX <=`
   `min(平台对象限制, MAX_ENVELOPE_PARSE_SIZE, 单对象HTTP读取上限)`。
5. 使用真实 compact serializer、最坏字段长度、Base64 膨胀、JSON escaping 和
   request/list wrapper 计算安全上限；非末片应接近有效瓶颈，但必须保留明确余量。
6. 若推导结果低于 10240 raw bytes，Code-Gen 必须 blocked 并回退 Model-Gen；不能生成约 1.2KB 等低容量信道。满足门禁后，非末片应接近已选 operational safe maximum，不能无依据缩小。

当前 Adaptix 公共 `TransportJsonParse` 的默认输入上限是 8 MiB。生成前必须读取当前
`TransportUtils.cpp` 重新确认，不能把这个数永久硬编码为框架事实。在上限仍为 8 MiB
且 Envelope 的 Base64 数据位于 JSON string 中时，默认使用不超过 4 MiB 的 raw chunk；
理论上接近 6 MiB 已没有 Envelope/字段增长余量，不能作为安全默认值。必须在 Listener
和 Connector 中使用相同的 `CHUNK_RAW_SIZE`，并在 Connector 加入编译期不变量或等价
静态断言，证明最坏 encoded Envelope 不超过 parser 上限。

上述 8 MiB/4 MiB 规则只适用于 Envelope 作为 JSON parser 输入的 binding。若选中的是文件正文/raw media，routing metadata JSON 与 payload byte stream 必须分开解析，`CHUNK_RAW_SIZE` 取正文/HTTP stream/client memory 的安全最小值；不得因为 metadata parser 较小就把大正文通道降为 metadata 承载。

应用层 `CHUNK_RAW_SIZE` 与 resumable/session upload 的 transport chunk 是两层独立
概念。例如应用层可以是 4 MiB，而上传同一个 JSON 对象时 HTTP `Content-Range` PUT
可以是 8 MiB；不得把 transport chunk 大小复制成应用层分片大小。

**记录选择的 `CHUNK_RAW_SIZE` 及其理由——包括平台限制、接收端 parser 限制、
最坏 serialized Envelope 大小、余量以及 transport chunk 大小。**

同时记录它与 `capacity_selection.selected_safe_raw_payload_bytes` 的关系。为使 Mock semantic gate 可机器验证，Connector 必须定义十进制整数字面量 `CHUNK_RAW_SIZE`，Listener 必须定义同值十进制整数字面量 `chunkRawSize`；二者不得用表达式或运行时配置隐藏。`CHUNK_RAW_SIZE >= 10240` 是生成硬门禁；若出于 `MAX_LOGICAL_SIZE` 或内存策略选择小于已证明安全上限的值，必须给出可验证的硬上限而不是“更保守/更简单”。

## 按 Reference Model 物化承载方式

所有模型共享同一逻辑分片不变量，但平台对象的物化方式可以不同：

- `Chat/Message Reply-Thread Channel Model` 与 `File/Object Folder Message Channel Model` 使用独立 message/object chunks，并通过 `msg_id`、`seq`/`chunk_index`、`total`/`chunk_total`、总大小和 hash 组成有界 chunk set；File/Object 的 Agent 接收必须使用 temp-file offset assembly，per-Agent方向目录遵循Listener/Agent transport工作流，resumable upload选择遵循API client工作流。
- `Calendar/Event Linked-Channel Model` 使用连续 Base64 文本跨 linked event nodes 分片：非最后节点不带 delimiter，最后节点带 delimiter，`location.name` 指向下一节点；不得额外改造成 one-event-per-chunk envelope queue。重组成功后必须 PATCH 最后节点，将 description 替换为 delimiter 后的 trailing data；没有 trailing data 时清空 description，再将该节点作为 active channel，避免已消费 fragment 阻塞后续命令。

若 `communication_model.md` 的实例化行为与这里的通用说明不同，只允许调整平台对象
链接、字段编码和 ACK API，不得取消双向分片、完整性校验、重组、断连后的持续 polling 或清理；不得要求 Listener 重启后恢复旧 assembly。

## 无条件必实现函数

生成前把下表加入函数清单。名称固定，头文件声明、实现定义和真实调用缺一不可。

| 侧 | 函数 | 必须完成的职责 |
| --- | --- | --- |
| Connector | `SendDataChunked` | 计算总大小/hash，生成稳定 `msg_id`，逐片独立 Base64 和发布，记录物理 ID 与当前 Agent 进程可用的进度 |
| Connector | `AcceptTaskChunk` | 严格校验 Envelope/identity/bounds/hash，逐片 decode，处理重复/冲突并驱动落盘 |
| Connector | `OpenChunkTempFile` | 为 `agent_id + msg_id` create-new 独占文件，验证配额并初始化 assembly |
| Connector | `WriteChunkToTempFile` | checked 64-bit offset、seek、循环写满；写成功后才提交 Seen/size |
| Connector | `ReadChunkTempFile` | 仅在 framework 要连续 buffer 时验证长度、一次分配并循环读取 |
| Connector | `FinalizeChunkAssembly` | 验证 bitmap、非末片 stride、末片、总长度、完整 hash，提交 delivery 后安排 ACK |
| Connector | `ResetChunkState` | 幂等 close/delete/free/zero；成功、失败、超时、关闭路径均可调用 |
| Listener | `splitPayload` | 按同一 `CHUNK_RAW_SIZE` 生成独立 raw chunks 与完整 Envelope |
| Listener | `acceptChunk` | 以 `agent_id + msg_id` 隔离 assembly，处理乱序、重复、冲突和累计上限 |
| Listener | `finalizeChunkAssembly` | 验证所有分片、总长度和完整 hash；delivery commit 后返回 ACK 对象集合 |
| Listener | `cleanupChunkAssemblies` | 按 timeout、并发数、累计字节和关闭事件清理局部状态与 exact-owned orphan |

禁止用别名绕过这些函数。平台 API wrapper 可以另命名，但必须由上述函数调用或调用
上述函数。静态存在但没有从 `iSend`/上行发送、`iRecv`/poll、ACK 或 cleanup 路径可达，
等同未实现。

同时必须定义并记录以下有界容量，禁止生成“任意大小”或依赖整数自然溢出的实现：

- `MAX_CHUNKS`：单个逻辑消息允许的最大分片数。
- `MAX_LOGICAL_SIZE`：满足
  `ceil(MAX_LOGICAL_SIZE / CHUNK_RAW_SIZE) <= MAX_CHUNKS`，并为 Adaptix task
  header、加密和命令封装预留空间；所有乘加运算先做溢出检查。
- `MAX_ENVELOPE_PARSE_SIZE`：当前接收端实际使用的完整 JSON parser 输入上限；发送方
  生成的任一最坏 Envelope 必须严格小于该值。
- `MAX_HTTP_RESPONSE_SIZE`：根据合法 `page_size`、单对象最大信封、Base64/JSON 转义开销和分页 footer 推导，而不是复用文件大小上限。
- 实际单文件上限：必须小于逻辑消息上限；在 listener 接受/打包任务前验证并返回明确错误，不能在发送部分分片后才失败。

若目标文件可能超过 `MAX_LOGICAL_SIZE`，不得只提高 `MAX_CHUNKS` 并把整份文件常驻内存。应生成应用层流式分段：每个传输段使用独立 `transfer_id`/段号和有界大小，Agent 按偏移写入临时文件，逐段校验，全部完成后原子提交；同一 Agent 进程可从已确认段恢复，Listener 重启后以不变的 Watermark + AgentID 持续 polling 并重建其 transient state。

## 已验证故障模式：大分片响应扩容失败

分片并不意味着单次 HTTP 响应一定很小。`CHUNK_RAW_SIZE` 经 Base64 后约膨胀为 `4/3`，再嵌入对象 JSON 和列表响应；例如 24KiB 原始分片会形成超过 32KiB 的响应。若 Connector 初始只分配 8KiB，且使用不能可靠移动固定内存块的扩容方式，普通命令会通过，而文件任务会在读取第一页时静默失败。结果表现为：服务端已创建分片、Agent 未完成分页、文件未落盘，随后任务也无法回传。

生成的 HTTP/API 读取代码必须：

1. 循环读取到 EOF，不得假设一次 read 得到完整 JSON。
2. 在 `used + incoming + 1` 前做无符号溢出检查，并受 `MAX_HTTP_RESPONSE_SIZE` 约束。
3. 需要扩容时使用语义可靠的 grow：分配更大堆块、复制 `used` 字节、释放旧块，再继续读取；只有已证明 allocator/flags 支持移动时才可原地 reallocate。
4. 扩容失败、超过上限或响应截断时记录包含 method、status、已读大小和上限的错误；不得把它当成“本页无消息”。
5. 用最坏单页响应验证扩容路径；测试数据必须让响应超过初始容量，不能只测单分片小命令。

C++/`LocalAlloc` 推荐模式：

```cpp
BYTE* next = (BYTE*)LocalAlloc(LPTR, new_cap);
if (!next) { /* fail loudly */ }
memcpy(next, buffer, used);
LocalFree(buffer);
buffer = next;
capacity = new_cap;
```

不得默认 `LocalAlloc(LPTR)` 返回的固定内存可通过 `LocalReAlloc(..., 0)` 可靠扩展。

## 分片间时间间隔

对于有速率限制的通道（如 Notion 上 3 req/s），在分片创建之间插入小延迟以避免突发限流：

- 默认：分片 API 调用之间 **400ms**。
- 如果通道速率限制更高（如 10 req/s），减少到 100–200ms。
- 如果通道速率限制更低（如 1 req/s），增加到 800–1000ms。
- 始终通过常量使延迟可配置，不要硬编码在发送循环深处。

## 分片信封字段

每个数据 Envelope 必须携带：

- `msg_id` — 一个逻辑消息的所有分片相同；每次发送生成一次。
- `seq` — 消息内从零开始的分片索引。
- `total` — 总分片数；必须至少为 1。
- `data` — 仅此分片的 base64 编码原始字节。
- `chunk_size` — 当前 raw chunk 解码后的精确字节数。
- `chunk_sha256` — 当前 raw chunk 的 SHA-256。
- `payload_size` — 完整逻辑 payload 的精确字节数，所有分片一致。
- `payload_sha256` — 完整逻辑 payload 的 SHA-256，所有分片一致。
- `listener_id`（Watermark）、`agent_id`、`direction`、`kind` — 按通信契约绑定身份、方向和消息类型；同一 assembly 中必须一致。

单分片消息：`seq=0`，`total=1` — 立即处理，无需重组。

## Listener 端 (`pl_transport.go`) 要求

### `iSend()` — Listener -> Agent

当原始 task 数据超过 `CHUNK_RAW_SIZE` 时：

1. 为整个逻辑消息生成一个 `msg_id`。
2. 按 `CHUNK_RAW_SIZE` 切片循环遍历数据。
3. 对于每个切片：
   a. 仅对该切片进行 Base64 编码。
   b. 使用 `msg_id`、`seq`、`total`、此切片的 base64 数据构建信封。
   c. 创建第三方对象（评论、消息、事件等）。
   d. 如果不是最后一个分片，sleep `CHUNK_DELAY`（尊重 context 取消）。
4. 记录每个分片的创建（`seq+1/total`）。

### `iRecv()` — Listener <- Agent（结果重组）

解码单个 result 对象后：

1. 如果 `total <= 1`：立即处理（单个分片或心跳）。
2. 如果 `total > 1`：
   a. 从真实 `agent_id + ":" + msg_id` 构建键；不得引入 `connectionID` 或第二逻辑会话 ID。
   b. 维护每个 Transport（或每个连接）的 `*chunkAssembly` 映射。
   c. 在新 `msg_id` 的第一个分片时，分配组装结构：`Total`、`Parts [][]byte`、`Seen []bool`、`Count`、`CommentIDs`/`ObjectIDs []string`。
   d. 将每个分片存储在其 `seq` 索引处；跟踪 `Count`。
   e. 当 `Count == Total` 时：
      - 将所有部分连接为 `assembled []byte`。
      - 删除/确认所有分片对象（评论、消息、事件）。
      - 从映射中移除组装。
      - 返回组装后的字节。
3. 验证 `seq` 范围（`0 <= seq < total`）；丢弃无效分片。
4. 验证同一 `msg_id` 的 `total`、逻辑总大小、hash 和身份字段始终一致；不一致时只终止该逻辑消息的组装，不影响其他 `msg_id`。

### 组装清理

- **时间限制**：定期扫描组装映射，删除任何超过 `recv_timeout` 秒且缺少分片的旧组装。同时删除过时分片对象。
- **内存限制**：如果映射增长超过合理限制（如 32 个待处理组装），删除最旧的不完整组装。
- 在 listener 停止或连接关闭时，清理该连接的所有待处理组装。

### `chunkAssembly` 类型

```go
type chunkAssembly struct {
    Total      int
    Parts      [][]byte
    Seen       []bool
    Count      int
    ObjectIDs  []string   // 重组后用于确认/删除的 ID
    CreatedAt  time.Time
}
```

Listener 端必须限制每个 assembly 和所有 assembly 的累计内存。只要
`MAX_LOGICAL_SIZE` 超过其明确内存预算，就使用 temp-file/streaming assembly；
不得因 topology 不是 File/Object 而无限缓存。Agent 端一律不得照抄此内存结构。

## Agent 端 (`ConnectorXxx.cpp`) 要求

所有信道都必须声明并真实实现本节 helper。禁止固定 `return FALSE/TRUE`、未使用参数、
TODO、空函数体，或定义后不从真实收发路径调用。

### `SendData()` — Agent -> Listener（结果分片）

镜像 listener 的 `iSend()` 逻辑：

1. 生成一个 `msg_id`（16 个十六进制字符，随机）。
2. 从 `size / CHUNK_RAW_SIZE` 计算 `total` 分片数。
3. 对于每个分片，使用正确的 `seq`/`total` 构建信封 JSON。
4. 调用通道的创建对象 API（评论、消息、事件）。
5. 分片之间 sleep `CHUNK_DELAY_MS`。

### `RecvDataInternal()` — Agent <- Listener（落盘重组）

所有模型的 Agent 入站重组统一采用落盘模式。GDrive 只能作为文件 API 与 Windows
落盘调用方式的结构参考，平台对象状态机仍来自当前契约：

1. 发送方对每个raw chunk独立Base64；Agent下载一个对象后立即只decode当前片。
2. `total <= 1`时验证size/hash后直接交付。`total > 1`时创建该`msg_id`独占assembly。
3. assembly状态只保存：
   ```cpp
   CHAR*   chunk_msg_id;
   ULONG   chunk_total;
   ULONG   chunk_count;
   ULONG   chunk_raw_stride;
   HANDLE  chunk_temp_file;
   CHAR*   chunk_temp_path;
   BYTE*   chunk_seen;
   ULONG*  chunk_part_sizes;
   CHAR**  chunk_object_ids;
   ```
4. 创建temp file前验证`total`、logical size、stride和`seq * stride`的64位乘加不会溢出，并检查磁盘配额。
5. 每片decode后校验raw size/hash，使用`SetFilePointerEx`或等价64位seek定位到`seq * chunk_raw_stride`，循环写满当前decoded bytes。写成功后才设置`chunk_seen[seq]`和size。
6. 重复相同片幂等忽略；相同seq内容/hash冲突时只终止该assembly。
7. 当`chunk_count == chunk_total`时验证所有非末片等于stride、末片合法、最终文件长度/完整hash一致：
   - 最终目标为本地文件时直接flush、close并atomic rename/commit，不读取到内存。
   - Adaptix task exchange必须返回连续`BYTE*`时，才按最终raw size一次分配，seek到0并顺序读temp file到`recv_buffer`。
8. 上层成功交付并提交dedupe后删除/确认所有remote objects；关闭并删除temp file，随后调用`ResetChunkState()`。
9. 任一decode/seek/write/read/allocate失败时记录明确错误、关闭并删除temp file；remote objects保留供重试或进入契约化orphan cleanup。

禁止保存`BYTE** chunk_parts`、保存完整Base64 strings、收齐后拼接encoded文本再decode，或按Base64后的逻辑大小一次预分配。

如果 framework 限制 Connector 同时只能维护一个组装，则在当前组装未完成时忽略/延后其他 `msg_id`，并依靠下一次有界回扫重新读取；**不得因看到另一个心跳、server-hello、task 或 result 的 `msg_id` 而重置当前组装**。

### `ResetChunkState()`

```cpp
void ResetChunkState() {
    // 若handle有效先CloseHandle；若path存在再DeleteFile。
    // 释放chunk_seen、chunk_part_sizes、chunk_object_ids各字符串、msg_id和temp_path。
    // 将所有handle/pointer/count/stride字段重置为invalid/NULL/0。
}
```

从以下位置调用：
- 构造函数（初始化为 NULL/0）。
- 析构函数。
- 成功重组后。
- 当前逻辑消息组装出错或超时时。
- 连接关闭或 carrier rotation 时。

不得在每次 poll 结束时无条件重置仍在 `recv_timeout` 内的部分组装。发布方可能仍在创建后续分片；保留部分状态并在后续 poll 补齐。

`OpenChunkTempFile` 必须生成当前 Agent/`msg_id` 独占路径并使用 create-new 语义；
`WriteChunkToTempFile` 必须用 checked 64-bit `seq * stride`、`SetFilePointerEx` 和
循环写满；`ReadChunkTempFile` 必须验证最终文件长度并只在 Adaptix 连续 buffer 边界
分配一次。任何一步失败都关闭 handle、删除本地 temp path，并保留远端对象供重试或
契约化 orphan cleanup。

### `FinalizeChunkAssembly()`

必须按以下顺序实现，任一步失败都不得 ACK：

1. 验证 `chunk_count == chunk_total` 且 bitmap 无空洞。
2. 使用 checked 64-bit 加法累计 `chunk_part_sizes`；所有非末片必须等于
   `chunk_raw_stride`，末片必须在 `(0, stride]`。
3. flush 后读取实际文件长度并与 Envelope 的 `payload_size` 和累计值一致。
4. 流式计算完整 payload hash 并常量时间比较 `payload_sha256`。
5. 若 framework 需要连续 task buffer，调用 `ReadChunkTempFile`；否则直接 atomic
   rename/commit 文件。
6. 当前会话 delivery record/checkpoint 成功后才把所有 `chunk_object_ids` 放入 pending ACK；
   ACK 完成后记录 logical dedupe。
7. 最后调用 `ResetChunkState`。交付、checkpoint 或 ACK 失败时保留足够恢复信息，
   不得把远端分片误判为已消费。

### 乱序、重复、冲突与并发

- 允许任意顺序到达；offset 由 `seq * stride` 决定，不能用到达顺序 append。
- 相同 physical ID 或相同 `seq+hash+size` 重复到达时幂等忽略，不增加 count。
- 相同 `seq` 但 size/hash/data 不同是冲突：隔离该 `agent_id+msg_id`，保留审计信息，
  不影响其他 assembly。
- 新 `msg_id`、heartbeat、hello 或另一 Agent 的消息不能清除当前未超时 assembly。
- 若 Connector 受框架限制只能持有一个本地 assembly，必须延后其他消息并在后续
  bounded rescan 继续，不能覆盖状态。
- 强制 `MAX_CHUNKS`、`MAX_LOGICAL_SIZE`、每 Agent/全局同时 assembly 数、累计暂存
  字节和 timeout；验证先于任何数组分配、乘法或文件扩展。

## 分片分页与并发发布

分片列表必须遵守完整分页 workflow，且考虑“读取时发送方仍在追加分片”：

1. 每轮先复制响应中的 `has_more`/next token，再解析或原地反转义大型对象，避免对象处理破坏分页 footer。
2. 每页逐个处理并以稳定 physical object ID 去重；不能因第一页已有一个分片就停止翻页。
3. descending list 不得持久化一个会跳过后来新建对象的旧 cursor。使用 newest-page bounded rescan + high-water/dedupe，或契约明确支持的稳定 cursor。
4. offset/page-token 在并发插入时可能漂移；使用稳定排序、重叠窗口或回扫，直到获得全部 `seq`，而不是假定第 N 页始终对应固定分片。
5. 单页响应的 `page_size` 必须同时满足官方边界与 `MAX_HTTP_RESPONSE_SIZE`。必要时降低到合法最小值逐对象读取，但仍要完整消费所有 continuation pages。
6. 未收齐时保留组装到后续 poll；收齐并验证逻辑总大小/hash 后才向 Adaptix 交付和 ACK/删除物理分片。

必须测试以下时序：先发布部分分片、Agent 开始分页、再发布剩余分片；另一个逻辑消息或心跳穿插其中；最终原消息仍完整重组且后续普通命令可以回传。

还必须执行容量边界测试：构造至少两个应用层分片的逻辑 payload，令非末片达到
`CHUNK_RAW_SIZE`，用真实 serializer 验证每个 encoded Envelope 小于
`MAX_ENVELOPE_PARSE_SIZE`，接收端完成 JSON parse → Base64 decode → temp-file
offset write → hash/reassembly。再构造“安全上限多 1 byte”或等价超限对象，验证其在
有界时间内被明确拒绝且不被 ACK；不得只用几百字节的普通命令声称分片链路已验证。

## 头文件 (`ConnectorXxx.h`) 要求

添加到 connector 类：

```cpp
// 入站task/file对象的落盘分片重组状态
CHAR*  chunk_msg_id       = NULL;
ULONG  chunk_total        = 0;
ULONG  chunk_count        = 0;
ULONG  chunk_raw_stride   = 0;
HANDLE chunk_temp_file    = INVALID_HANDLE_VALUE;
CHAR*  chunk_temp_path    = NULL;
BYTE*  chunk_seen         = NULL;
ULONG* chunk_part_sizes   = NULL;
CHAR** chunk_object_ids   = NULL;
ULONG* chunk_part_hashes  = NULL; // 或保存强 hash 的等价结构
ULONGLONG chunk_payload_size = 0;
CHAR*  chunk_payload_sha256 = NULL;
BOOL   OpenChunkTempFile(const CHAR* msg_id);
BOOL   WriteChunkToTempFile(ULONG seq, const BYTE* data, ULONG size);
BOOL   ReadChunkTempFile(BYTE** out_data, ULONG* out_size); // 仅framework连续buffer边界
BOOL   SendDataChunked(const BYTE* data, ULONG size, const CHAR* kind);
BOOL   AcceptTaskChunk(/* parsed validated envelope + physical object ID */);
BOOL   FinalizeChunkAssembly(BYTE** out_data, ULONG* out_size);
void   ResetChunkState();
```

在私有方法部分声明 `ResetChunkState()`。

## 与其他工作流的集成

- **06_listener_transport_state.md**：`TransportXxx` 结构体必须包含 `recvChunks map[string]*chunkAssembly`。
- **08_message_mapping_and_crypto.md**：信封字段 `seq`、`total`、`msg_id` 在此定义；分片是它们的主要用例。
- **12_agent_transport_http_api.md**：Agent 第三方 API 调用必须处理每个分片的对象创建和重组后的批量删除。
- **00_overview.md**：横切规则："通过分片处理大负载，分片大小根据通道 API 限制推导。"

## 常见错误

- 对不同逻辑消息使用相同的 `msg_id`（每次发送生成新 ID）。
- 未验证 `seq` 范围是否在 `total` 之内。
- 在所有分片到达之前删除分片对象 → 数据丢失。
- 重组后不删除分片对象 → 在服务上泄漏对象。
- 用新 `msg_id` 无条件覆盖尚未完成的组装 → 心跳或另一任务导致大文件永久丢失。
- 对重组后的数据使用固定大小的栈缓冲区 → 大负载时栈溢出（使用 `LocalAlloc` / 堆）。
- 重组后忘记释放 `chunk_object_ids`、关闭 temp handle 或删除 temp path。
- 不处理相同分片到达两次的情况（幂等：如果 `Seen[seq]` 已经为 true 则跳过）。
- 不检查通道 API 限制就硬编码分片大小。
- 只按平台上传上限确定分片，忽略接收端 JSON parser 上限；结果是对象上传和下载都
  成功，但在读取 `data` 字段、Base64 decode 之前就被 parser 拒绝。
- 把 resumable upload 的 8 MiB transport chunk 当作 8 MiB raw application chunk；
  Base64 后的 Envelope 会超过 8 MiB parser 上限。
- 在有限速的通道上跳过分片间延迟 → 429 错误。
- HTTP 初始缓冲区小于 Base64+JSON 后的单对象响应，却没有测试可靠扩容路径。
- 把 HTTP 读取/扩容失败当成空页 → pagination 停止且后续任务阻塞。
- 只限制单分片大小，不限制 `total`、累计大小和同时组装数量 → 内存耗尽或整数溢出。
- 在 descending 列表中跨 poll 复用旧 page token → 跳过新创建的分片。
- 文件超过逻辑消息上限时继续提高分片数 → 数千 API 对象、长时间占用内存和限流；应改用可恢复的流式分段。
- 下载全部 Base64 chunks 后才统一 decode，或用 `BYTE**` 保存所有 decoded parts → 大文件导致内存线性膨胀；应逐片 decode 并按 64 位偏移落盘。
- `chunk_index * stride` 用 32 位计算或 `SetFilePointer` 定位 → 几百 MB/更大传输出现截断、覆盖；使用 checked 64 位乘法与 `SetFilePointerEx`。
