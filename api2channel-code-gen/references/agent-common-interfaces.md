# Agent 公共接口目录

生成或修改 `ConnectorXxx.h/.cpp` 前必须读取本文件，并以当前
`AdaptixC2/AdaptixServer/extenders/beacon_agent/src_beacon/beacon/` 中的头文件为最终
签名来源。

## `TransportUtils.h/.cpp`

面向第三方 HTTP/API Connector 的公共传输辅助层。Connector 必须优先使用这些接口，
不得再实现同义的协议私有 helper。

### JSON

- `TransportJsonParse`：严格解析具有明确长度的网络 JSON；允许 JSON 空白，不接受 NUL
  或其他尾随数据。
- `TransportJsonParsePackedString`：解析 Adaptix `PackArray` 字符串；只在边界剥离计入
  长度的末尾 NUL，再调用严格解析器。
- `TransportJsonFree`：释放 document 及其全部节点。
- `TransportJsonObjectGet`、`TransportJsonArrayGet`、`TransportJsonGetPath`：对象、数组
  和点路径访问。
- `TransportJsonObjectGetString`、`TransportJsonPathGetString`、
  `TransportJsonObjectGetBool`、`TransportJsonObjectGetInt64`：typed accessors。
- `TransportJsonArraySize`、`TransportJsonGetString`、`TransportJsonGetNumber`、
  `TransportJsonGetBool`、`TransportJsonGetInt64`、`TransportJsonIsNull`：值访问。
- `TransportJsonEscapeString`、`TransportJsonAppendEscaped`：生成 JSON 字符串内容。

每个输入包或 HTTP response body 只调用一次 parser；后续字段全部从同一个 document
读取。不得生成 `JsonGetString`、`ExtractObject`、字符串搜索式 JSON parser 或在每取
一个字段时重新解析同一 body。

生成分片协议前必须读取当前 `TransportUtils.cpp` 中
`TRANSPORT_JSON_MAX_INPUT`（或其后续等价限制）。当前实现为 8 MiB，超过上限时
`TransportJsonParse` 会在解析 Envelope、取得 `data` 和执行 Base64 decode 之前直接
失败。当选中 binding 把 payload 放入 JSON string 时，`CHUNK_RAW_SIZE` 必须按完整 Base64+JSON Envelope 反推，并遵循 `16_chunking_and_reassembly.md`；不得按第三方平台对象上限或 resumable transport chunk 单独决定。选中 raw/media body 时，正文必须走有界流式二进制读取，只解析独立 routing metadata JSON，此时不得把 `TRANSPORT_JSON_MAX_INPUT` 错当作正文容量。无论哪种 binding，解析器上限都不得被 Connector 绕过或随意提高。

当前 framework header 仍可能为了旧 Connector 兼容而暴露
`TransportJsonExtractString`、`TransportJsonExtractStringInRange`、
`TransportJsonExtractInt`、`TransportJsonDecodeStringRange` 和
`TransportJsonUnescapeString`。这些是历史兼容接口，不是新代码生成接口。新
Connector 不得调用它们，也不得从旧 reference implementation 复制 `FindKey`、
按引号/冒号搜索、range-based object scan 或同义私有 helper。Profile、
JSON HTTP response、Envelope 和 JSON checkpoint 一律使用上面的 document + typed
accessor 接口；契约明确为 raw bytes、file stream 或 versioned binary checkpoint 的
内容不应伪装成 JSON。

### 编码

- `TransportBase64Encode`、`TransportBase64Decode`：标准 Base64。
- `TransportBase64UrlEncode`：JWT/JWS 使用的无 padding Base64URL。
- `TransportUrlEncode`：RFC 3986 percent encoding，保留 ALPHA / DIGIT /
  `-._~`。

不得在 Connector 中复制 Base64 alphabet、decoder table、Base64URL 字符替换循环或
percent-encoding 循环。

### 字符串

- `TransportStringLength`
- `TransportStringCopy`
- `TransportStringEqual`
- `TransportStringStartsWith`

这些接口负责 Connector 常见的空指针语义和 `LocalAlloc` 所有权。不得生成平台前缀
版本的 `XxxLen`、`XxxCopy`、`XxxEqual`、`XxxStartsWith` 实现。

## `Encoders.h/.cpp`

Agent 的低层 Base64 primitive：

- `b64_encode`
- `b64_decoded_size`
- `b64_decode`

新 Connector 应使用 `TransportUtils` 包装层；只有修改公共编码层本身时才直接调用
这些 primitive。

## `utils.h/.cpp`

Agent 核心通用能力：

- `MemAllocLocal`、`MemReallocLocal`、`MemFreeLocal`
- pipe/socket read-write helpers
- `GenerateRandom32`
- `StrChrA`、`StrTokA`、`StrIndexA`、`StrLCopyA`、`StrLenA`、`StrCmpA`、
  `StrNCmpA` 及大小写比较
- 时间、用户、主机、域和进程信息 helper

Transport Connector 优先使用 `TransportUtils` 的空值安全字符串接口；不要复制
`strlen`/`strcmp` wrapper。

## `Crypt.h/.cpp`

- `RC4Init`
- `RC4EncryptDecrypt`
- `EncryptRC4`
- `DecryptRC4`

仅用于 workflow 规定的 Adaptix exchange boundary。不得在 Connector 中再实现 RC4，
也不得对 `SetProfile` 收到的 encrypted beat 再加密或解密。

## `Packer.h/.cpp`

提供 Adaptix binary framing 的 `Pack*`/`Unpack*`。第三方平台 JSON、form 和 URL
encoding 不使用 `Packer`。注意 `PackArray`/packed string 的长度可能包含末尾 NUL；
profile JSON 必须使用 `TransportJsonParsePackedString`。

## 生成前重复检查

在写 Connector 前搜索公共目录：

```text
rg "Base64|Json|UrlEncode|StringCopy|StringEqual|StartsWith|RC4|Pack" \
  AdaptixServer/extenders/beacon_agent/src_beacon/beacon
```

若公共接口已经覆盖需求，直接 include 对应头文件。只有公共接口确实缺失且该能力与
平台无关时，才先把实现加入相应公共文件，再由 Connector 调用；不得把通用实现放进
`ConnectorXxx.cpp`。平台 API endpoint、资源状态机、认证字段映射和协议对象命名仍属于
Connector，不得错误上移到公共层。
