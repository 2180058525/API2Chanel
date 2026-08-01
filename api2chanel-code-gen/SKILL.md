---
name: api2chanel-code-gen
description: 仅执行 API2Chanel 第二阶段代码生成。在同一共享上下文中依次使用 Contract Intake、Listener Generation、Connector Generation、Generation Handoff Audit 四份流程 Agent 指导，只依据已发布的 communication_model.md 与 api_info.json 生成 AdaptixC2 Listener 和 Connector 源码。用于第一阶段模型通过后创建 generated 代码；不读取 api_match.json 或 auth_setup.md，不编译、不运行 Mock、不修复、不部署，也不启动内部子 agent。
---

# API2Chanel Code Gen

把第一阶段已物化的平台通信模型翻译成 AdaptixC2 Listener 与 Connector。流程拆成四份相对独立的指导文件，但由同一个 Code-Gen 执行主体在一个连续上下文中串行完成。

## IRON RULE：阶段边界

- 只读 `<run_dir>/communication_model.md` 与 `<run_dir>/api_info.json`；
- 禁止读取、接收或推导 `<run_dir>/api_match.json` 与 `<run_dir>/auth_setup.md`；
- 只写 `<run_dir>/generated/**`；
- 禁止运行结构检查器、静态检查、`go mod tidy`、`go test`、`make`、C++ 编译或 Mock E2E；
- 禁止进行失败驱动修复；所有编译、验证和修复均属于 `api2chanel-mocking`；
- 禁止写入或部署到 AdaptixC2 源码树；
- 禁止启动 subagent、child agent、新 session 或隔离内部上下文。

输入不完整或相互矛盾时返回 `blocked`，不得读取第一阶段内部产物补洞，也不得猜测平台字段。

## 输入与输出

输入必须是绝对路径：

```text
<run_dir>/communication_model.md
<run_dir>/api_info.json
<run_dir>/
```

只生成：

```text
<run_dir>/generated/listener/<listener_dir>/...
<run_dir>/generated/agent/ConnectorXxx.h
<run_dir>/generated/agent/ConnectorXxx.cpp
```

不得生成新的模型、匹配结果、凭证说明、测试 adapter、编译报告或部署文件。

## Process Agent Team

这里的 Agent 是共享上下文中的流程说明，不是新的执行主体。

| Phase | Agent 指导文件 | 职责 | 写入范围 |
|---|---|---|---|
| 1 | [`agents/contract_intake_agent.md`](agents/contract_intake_agent.md) | 校验发布契约，提取唯一生成计划 | 不写源码 |
| 2 | [`agents/listener_generation_agent.md`](agents/listener_generation_agent.md) | 生成完整 Listener | `generated/listener/<listener_dir>/**` |
| 3 | [`agents/connector_generation_agent.md`](agents/connector_generation_agent.md) | 生成完整 Connector | `generated/agent/ConnectorXxx.h/.cpp` |
| 4 | [`agents/generation_handoff_agent.md`](agents/generation_handoff_agent.md) | 源级交接审计与产物清单 | 只修正生成时遗漏；不运行工具 |

进入每个 Phase 前完整读取对应指导文件，并重新读取其声明的输入文件。相对独立表示每个流程只依赖落盘契约和已生成文件，不表示上下文隔离。

## 参考资料路由

- 全部 Phase：[`references/00_overview.md`](references/codegen_workflows/00_overview.md)、[`references/01_contracts_and_conventions.md`](references/codegen_workflows/01_contracts_and_conventions.md)
- Listener：`references/codegen_workflows/02_*.md` 至 `09_*.md`、`16_*.md`、`18_*.md`
- Connector：`references/codegen_workflows/10_*.md` 至 `18_*.md`
- 框架接口：[`references/agent-common-interfaces.md`](references/agent-common-interfaces.md)
- 结构参考：[`references/reference-implementation.md`](references/reference-implementation.md) 与 `assets/reference_implementations/`

参考实现只用于确认工程形状和框架惯例，不能覆盖本次 `communication_model.md`、`api_info.json` 或当前 AdaptixC2 接口约束。

## Orchestration Workflow

```text
Phase 0: INTAKE
  -> 确认 run_dir 与两个唯一输入

Phase 1: CONTRACT INTAKE
  -> [contract_intake_agent]
  -> topology / identity / auth / operations / state / limits / tests
  -> Gate P：生成计划闭合

Phase 2: LISTENER GENERATION
  -> [listener_generation_agent]
  -> Listener metadata + UI + lifecycle + API client + durable transport
  -> Gate L：Listener 文件集完整

Phase 3: CONNECTOR GENERATION
  -> [connector_generation_agent]
  -> Connector header + implementation + platform transport
  -> Gate A：Connector 文件集完整

Phase 4: HANDOFF AUDIT
  -> [generation_handoff_agent]
  -> 仅做源级契约覆盖核对
  -> PUBLISHED or BLOCKED
```

## Phase 1：只从发布契约制定生成计划

完整读取 `agents/contract_intake_agent.md`。`communication_model.md` 标题后的第一个正式章节必须提供“已物化的平台拓扑”；`api_info.json` 必须提供该模型实际使用的 `selected_apis`、认证使用契约、字段映射、容量和状态契约。

提取且交叉核对：

- protocol、Listener/Connector 标识和合法文件名；
- 实际资源树、role binding、parent/scope 与所有权标记；
- Carrier payload、AgentID、direction、message/chunk ID 的真实字段；
- create、direct-get、list/poll、ACK、cleanup、bootstrap 与认证 operation；
- request/response schema、分页、错误、限流、可见性和容量；
- 零个或一个 credential set、人工字段、同次取得分组、runtime-derived fields；
- Envelope、九类 durable state、完整 transition、crash recovery 和测试义务。

任一生成所需事实只存在于 `api_match.json` 或 `auth_setup.md`，说明第一阶段发布契约不合格，应 `blocked` 并回退 Model-Gen。

## Phase 2：Listener 生成要求

完整读取 `agents/listener_generation_agent.md`，按本次模型生成 Listener 的 metadata、build、UI、主生命周期、平台 API client、durable transport、消息映射、加密边界、ACK/cleanup/recovery 和测试 endpoint switch。

Listener 必须：

- UI/Profile 只暴露 `operator_supplied_fields`，不让用户填写 runtime-derived IDs；
- 保留同次人工操作共同取得的 credential acquisition group；
- 先 bootstrap/discover runtime IDs，再持久化并使用；
- create 后 direct-get，再按契约处理最终一致性的 list 可见性；
- list/poll 完整分页，持久化 checkpoint，并处理 cursor 过期；
- 先按所有权、类型、scope、direction 正向识别候选，再严格解析协议对象；
- 非候选对象零副作用；正匹配畸形候选不 ACK、不删除；
- durable delivery commit 后才执行物理 ACK；物理 ACK 失败进入 durable cleanup/逻辑 ACK；
- 用平台容量和 HTTP/parser 上限推导分片，不写任意固定大小；
- 使用模型规定的真实 AgentID、Beat、加密和 session 边界。

## Phase 3：Connector 生成要求

完整读取 `agents/connector_generation_agent.md`，生成公开默认构造函数、`ProfileGeneric` 解析、平台请求、交换循环、分页、分类、分片、重组、认证和资源清理。

Connector 必须：

- 遵循当前框架 public interface 和 factory 约定；
- 不重复实现仓库已有 JSON helper；
- `Sleep` 使用框架规定的秒语义；
- logger 使用格式串/变参契约；
- AgentID 只来自 Adaptix 协议层，平台 resource ID 只用于运输定位；
- Heartbeat 不自行解释任务语义，只传递协议帧；
- 支持多 Agent、公平轮询、per-Agent outstanding 和模型规定的 resource isolation；
- 和 Listener 使用完全相同的 Envelope、字段映射、chunking、ACK、认证和 endpoint switch。

## 生成时不可破坏的不变量

1. 只有零个或一个 credential set，Listener 与 Agent 使用同一集合。
2. Alias 只做输入兼容；落盘与运行时始终使用 canonical identifier。
3. 任何 list/search/poll 都不能只处理第一页，除非契约明确证明 single-page。
4. 所有 payload 都走统一分片/重组路径，包括单片消息。
5. 分片边界由序列化后的平台请求大小验证，不只按原始 payload 长度估算。
6. ACK 不能早于完整验证、重组、上层交付和 durable commit。
7. cleanup 只能作用于正匹配且由本协议拥有的资源。
8. 不在源码、默认配置或日志中硬编码/打印 secret、token 或完整 payload。
9. 正常构建不依赖 Mock；测试 endpoint 只能由编译期开关和动态 loopback 端口启用。
10. 所有模型中的 `test_required` 义务必须保留可观察点，不能在代码生成时静默删除。

## Gate P：发布契约可生成

- 两个输入属于同一 platform、protocol 和 schema 版本；
- topology 已物化且不是候选列表；
- 所有被调用 operation 都有精确 request/response 和 consumed fields；
- 认证、bootstrap、分页、容量、ACK、durable state、cleanup 和错误处理闭合；
- 标识和文件名不含未解析占位符；
- 不需要从禁止输入补任何信息。

未通过 Gate P 时不得生成部分代码后声称成功。

## Gate L / Gate A：文件集完整

Listener 必须至少形成可供第三阶段编译的 metadata、build、UI/config 和运行时源码集合。Connector 必须同时存在 `.h` 与 `.cpp`，类名、factory、protocol 和 Listener 元数据一致。

这些门禁只检查生成内容是否齐全，不运行任何检查器或编译器。

## Phase 4：Generation Handoff Audit

完整读取 `agents/generation_handoff_agent.md`。逐项把两个发布契约映射到源码位置，确认没有遗漏后返回路径。发现生成过程中的直接遗漏可在 `generated/**` 内补齐；发现上游事实缺失或矛盾必须 `blocked`，不得猜测；发现需要编译或运行才能判断的问题直接交给 Mocking，不在本阶段测试。

## 返回格式

只返回：

```text
status: pass | blocked
run_dir: <absolute path>
artifacts:
  listener_dir: <absolute path>
  connector_header: <absolute path>
  connector_source: <absolute path>
blockers:
  - <short item>
validation_performed: false
deployment_performed: false
```

