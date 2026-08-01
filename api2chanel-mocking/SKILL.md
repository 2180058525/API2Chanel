---
name: api2chanel-mocking
description: 执行 API2Chanel 第三阶段隔离验证。在同一共享上下文中依次使用 Oracle Author、Oracle Audit & Freeze、Compile & E2E、Repair & Regression 四份流程 Agent 指导，先仅依据第一阶段契约构造并冻结独立 Mock 平台，再编译和测试第二阶段生成代码，只修复 generated 目录，最终输出 compile_report.json；不部署、不修改上游契约或 AdaptixC2 源码，也不启动内部子 agent。
---

# API2Chanel Mocking

把第一阶段契约当作 API 真相，把第二阶段生成代码当作被测对象。先在“源码盲区”内构造完整模拟平台并冻结，再开放生成源码执行编译、语义检查、Mock E2E 和修复回归。

## IRON RULE：阶段边界

- 允许读取第一阶段四个产物、第二阶段 `generated/**` 和当前 AdaptixC2 headers/build assets；
- Phase A 在 freeze 完成前禁止读取 `generated/**`、旧 `compile_report.json` 或历史 E2E 日志；
- freeze 后 `api_info.json`、`api_match.json`、`communication_model.md`、`auth_setup.md`、`test_adapter.py` 和 `adapter_freeze.json` 全部只读；
- 只能修复 `<run_dir>/generated/**`；
- 禁止修改上游契约来迁就代码，禁止修改公共 test harness 来迁就某个平台；
- 禁止写入或部署到 AdaptixC2 源码树；当前框架只作为只读编译依赖；
- 所有网络交互只指向动态分配的本机 loopback Mock endpoint；
- 只验证 Windows x64 目标，不声称覆盖未执行的平台；
- 禁止启动内部 subagent、child agent 或新 session。

这里的“独立 Oracle”表示输入与写入边界独立于被测源码，不表示另开上下文。

## 输入与输出

输入：

```text
<run_dir>/api_info.json
<run_dir>/api_match.json
<run_dir>/communication_model.md
<run_dir>/auth_setup.md
<run_dir>/generated/listener/<listener_dir>/...
<run_dir>/generated/agent/ConnectorXxx.h
<run_dir>/generated/agent/ConnectorXxx.cpp
```

阶段产物：

```text
<run_dir>/test_adapter.py
<run_dir>/adapter_freeze.json
<run_dir>/compile_report.json
<run_dir>/generated/**                 # 仅在修复循环中修改
```

临时 staging 位于本 Skill 的 `test_layer/work/`，默认在结束后清理。

## Process Agent Team

这里的 Agent 是共享上下文中的流程指导，不是独立执行主体。

| Phase | Agent 指导文件 | 可读范围 | 写入范围 |
|---|---|---|---|
| A1 | [`agents/oracle_author_agent.md`](agents/oracle_author_agent.md) | 四个第一阶段产物、Adapter workflow | `test_adapter.py` |
| A2 | [`agents/oracle_freeze_agent.md`](agents/oracle_freeze_agent.md) | 四个产物、adapter、workflow | `adapter_freeze.json` |
| B1 | [`agents/compile_e2e_agent.md`](agents/compile_e2e_agent.md) | 冻结输入、generated、只读框架 | `compile_report.json` 与临时 work |
| B2 | [`agents/repair_regression_agent.md`](agents/repair_regression_agent.md) | 失败项所需最小上下文 | 仅 `generated/**`，随后重写报告 |

每个 Phase 开始时完整读取对应 Agent 文件。A1/A2 即使处于共享上下文，也不得打开被测源码或测试日志；B1 开始前必须验证 freeze hash。

## 必读参考

- Oracle Phase：[`test_layer/ADAPTER_WORKFLOW.md`](test_layer/ADAPTER_WORKFLOW.md)
- Compile/Repair Phase：[`references/validation_and_repair.md`](references/validation_and_repair.md)
- 执行入口：[`scripts/compile_generated.py`](scripts/compile_generated.py)、[`test_layer/run.py`](test_layer/run.py)

## Orchestration Workflow

```text
Phase A1: ORACLE AUTHOR (source blind)
  -> contracts -> complete platform state machine + five variants
  -> test_adapter.py

Phase A2: ORACLE AUDIT & FREEZE (source blind)
  -> route/schema/state/evidence/test-obligation audit
  -> adapter_freeze.json
  -> Gate F

Phase B1: COMPILE & FULL E2E
  -> verify freeze -> structure/static -> Listener/Connector compile
  -> all applicable variants -> compile_report.json
  -> pass or failed items

Phase B2: REPAIR & REGRESSION
  -> patch generated only -> failed-only diagnosis loop
  -> mandatory final full regression
  -> Gate T
```

## Phase A1：构造独立平台 Oracle

完整读取 `agents/oracle_author_agent.md` 和 `test_layer/ADAPTER_WORKFLOW.md`。只从发布契约构造一个完整第三方平台模拟器：路由、认证、request validation、response schema、分页、最终一致性、rate/error 行为和持久平台状态都属于同一个 adapter；variant 只能设置初始状态、安排契约允许的 fault 和声明 checks，不能改变 API 规则。

`auth_setup.md` 只用于确认人工测试者如何提供输入，不能作为 endpoint、字段、认证或运行时行为的事实来源。`api_match.json` 只用于交叉核对所选 topology/mapping 确实来自全量资源图，不能替代 `api_info.selected_apis` 或已物化模型。

至少实现以下五个 variant：

1. `happy_path`：注册、空闲心跳、两个任务结果、双向 payload/file、持续运行；
2. `response_robustness`：多成功状态码、nullable/optional、响应嵌套和允许的格式差异；
3. `pagination_and_sync_recovery`：多页、纯噪声页仍有 continuation、重复/乱序、cursor 失效、最终一致性与重启 checkpoint；
4. `resource_discovery`：alias 与 canonical ID 不同，零/一/多结果、幂等 create、direct-get 和延迟 list 可见；
5. `delete_as_ack`：404/平台 deleted、200 deleted、200 empty 三种已删除终态，以及未知缺失拒绝收敛。

不适用的 variant 仍须显式 `applicable=false` 并以契约事实说明原因。

## Phase A2：审计并冻结

完整读取 `agents/oracle_freeze_agent.md`。审计必须基于可执行证据：每个 check 绑定观察到的 HTTP request、平台 state transition、持久状态或运行时产物；adapter 自己返回的常量布尔值不能证明被测代码通过。

运行：

```powershell
python test_layer/run.py adapter-freeze `
  --run <run_dir> `
  --adapter <run_dir>/test_adapter.py `
  --audit-note "contract-only oracle audit completed"
```

freeze 记录 adapter 与契约输入 hash。只要其中任一变化，原 freeze 和后续报告失效，必须回到 Phase A，而不是在 repair 中重新冻结。

## Gate F：Oracle 可作为外部判据

- adapter 没有读取、导入、正则匹配或 patch `generated/**`；
- 所有 reachable selected operations 都有严格路由和 schema；
- request/response 与状态变化来自第一阶段契约；
- 五个 variant 的适用性明确；
- 所有 test obligations 映射为 `variant → driver → observation → check → pass condition`；
- 混合列表至少包含前/中/后噪声、正候选畸形项和带 continuation 的纯噪声页；
- 通用 multipart driver 覆盖单片、多片、乱序、重复、缺片和恢复；
- freeze 校验通过。

## Phase B1：编译与完整 E2E

完整读取 `agents/compile_e2e_agent.md` 与 `references/validation_and_repair.md`。验证 freeze 后才能读取 `generated/**`。

标准入口：

```powershell
python scripts/compile_generated.py <run_dir> `
  --e2e `
  --adapter <run_dir>/test_adapter.py
```

脚本必须执行并在 `compile_report.json` 中分别报告：

- adapter freeze；
- required file/metadata/name gate；
- AX UI static contract；真实 QJSEngine 未运行时标记 `not_run`，不能伪装为 pass；
- Listener `go mod tidy`、`go test`、`make`/plugin build；
- Connector stub compile 与当前 framework compile；
- endpoint switch、认证/profile/runtime-derived、pagination、分类、chunk/file、ACK/cleanup/durable state 等语义检查；
- 全部适用 variants 的 Mock E2E；
- registration、steady heartbeat、双任务结果和 task codec 真实断言。

禁止访问真实平台 API。测试 endpoint 缺失时必须在任何真实网络请求发生前失败。

## Phase B2：只修复生成代码

完整读取 `agents/repair_regression_agent.md`。根据失败 gate 只加载必要的契约段、相关源码和对应日志，禁止把所有长日志无差别塞入修复上下文。

修复后可用：

```powershell
python scripts/compile_generated.py <run_dir> `
  --e2e `
  --adapter <run_dir>/test_adapter.py `
  --failed-only
```

`--failed-only` 只用于缩短诊断循环，不能作为发布证据。所有失败清零后必须重新运行不带 `--failed-only`、不缩减 variants 的完整命令。

如果失败源自上游契约、Oracle 或公共 harness：停止修复并返回唯一 owner；不得修改 generated 代码去迎合错误判据，也不得在 Phase B 重冻 adapter。

## 强制测试语义

- 平台混合列表中的非候选对象零副作用；正候选畸形对象失败且不 ACK；
- pagination 跨过纯噪声页、重复页项和 cursor recovery 后仍达到官方终止条件；
- create 重试复用 idempotency key，direct-get 精确验证，延迟 list 可见不会重复创建；
- alias 解析为 canonical ID 后持久化，重启不重复 bootstrap；
- 所有 payload 走统一 chunk driver；64 位 offset、bitmap/checkpoint、hash 与原子完成可观察；
- ACK 只在 durable commit 之后，三种删除终态与未知缺失严格区分；
- heartbeat 不是“一次注册成功”，必须证明持续 polling/tick；
- 至少两个任务完成完整 task/result 循环，并证明 correlation 与 exactly-once side-effect 边界；
- cleanup 只触及协议拥有且正匹配的资源，普通平台对象保持不变。

## Gate T：最终发布

只有最终完整回归的 `compile_report.json` 同时满足以下条件才 `pass`：

- freeze 当前有效；
- Listener 与 Connector 编译通过；
- 所有 mandatory static/semantic gates 通过；
- 所有适用 variants 通过；
- `e2e_mock_channel=pass`；
- `task_codec_ok=true`；
- `steady_state_ok=true`；
- 没有被 `not_run` 掩盖的 mandatory gate；
- 报告对应当前 contracts、adapter 和 generated code。

## 返回格式

只返回：

```text
status: pass | failed | blocked
run_dir: <absolute path>
adapter_freeze: pass | fail
compile: pass | fail
semantic: pass | fail
e2e: pass | fail
variants:
  passed: <int>
  failed: <int>
report: <run_dir>/compile_report.json
blockers:
  - <short item>
deployment_performed: false
```

