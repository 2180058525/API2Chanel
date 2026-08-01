# 任务：编译期 Mock Endpoint 开关

## 目标

让正式构建只使用 `api_info.json.selected_apis` 中的官方 HTTPS endpoint，让第三阶段
Mock E2E 在不改写 generated source 的情况下，把 Listener 与 Connector 编译到动态
`http://127.0.0.1:<port>`。该开关只验证 API、状态机和持续通信功能，不承担 TLS、
证书或 SNI 测试。

## Listener

在 API client 包声明唯一测试变量：

```go
var llmccE2EMockPort string
```

集中实现 endpoint helper：

1. 变量为空时原样返回正式 URL。
2. 非空时用 `strconv.Atoi` 严格解析，要求 `1..65535`。
3. 用 `net/url` 解析正式 URL。
4. 仅把 `Scheme` 改为 `http`，把 `Host` 改为
   `net.JoinHostPort("127.0.0.1", port)`。
5. 保留正式 path 与 raw query；认证、API、upload/download 全部调用该 helper。
6. 非法测试端口或 URL 立即返回错误，禁止回退真实 endpoint。

Makefile 必须把测试端口作为可选 linker 值注入：

```make
LDFLAGS := -s -w
ifneq ($(strip $(LLMCC_E2E_MOCK_PORT)),)
LDFLAGS += -X main.llmccE2EMockPort=$(strip $(LLMCC_E2E_MOCK_PORT))
endif
```

正式构建未设置环境变量时不得包含测试 linker 值。

## Connector

只使用编译宏：

```cpp
#if defined(LLMCC_E2E_MOCK_PORT)
#if LLMCC_E2E_MOCK_PORT < 1 || LLMCC_E2E_MOCK_PORT > 65535
#error "LLMCC_E2E_MOCK_PORT must be in 1..65535"
#endif
#endif
```

底层 HTTP helper 接收正式 URL 并先解析其 path/query。定义宏时构造
`http://127.0.0.1:<LLMCC_E2E_MOCK_PORT>` 作为 scheme/authority；未定义时使用正式
scheme/authority。两条路径复用同一请求构造、header、body、响应读取和错误分类逻辑。
URL parser 必须支持显式 HTTP 端口，并把该端口传给 `InternetConnectA`。

不得：

- 在正式 URL 常量旁硬编码固定测试端口；
- 从 Profile、UI、listener config、credential、checkpoint 或远端响应读取测试地址；
- 允许测试宏指定 host、scheme 或完整 URL；
- 只覆盖主 API 而遗漏 token、discovery、upload/download endpoint；
- 测试失败时回退到真实平台。

## 交接检查

- 正式 endpoint 默认值与 `api_info.json` 一致。
- Listener 源码、Makefile 和 Connector 源码包含规定的三个固定标识。
- 生产编译不注入端口；Mock E2E 编译注入 runner 分配的端口。
- Mock 收到的 path/query 与官方 endpoint 一致。
- Profile/UI/config 中没有测试 endpoint 字段。
