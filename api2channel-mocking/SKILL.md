---
name: api2channel-mocking
description: 执行 API2Channel 第三阶段隔离验证。在同一共享上下文中依次使用 Oracle Author、Oracle Audit & Freeze、Compile & E2E、条件式 Oracle Evidence Repair & Re-freeze、Generated Repair & Regression 五份流程 Agent 指导；仅以 communication_model.md 与 api_info.json 为第一阶段输入，生成并冻结独立 Mock，自动证据化修复确定的 adapter 缺陷，编译测试并只修复 generated 代码，最终清理测试临时产物并输出 compile_report.json；不部署、不修改上游契约或 AdaptixC2 源码，也不启动内部子 agent。
---

# API2Channel Mocking

把第一阶段契约当作 API 真相，把第二阶段生成代码当作被测对象。先在“源码盲区”内构造完整模拟平台并冻结，再开放生成源码执行编译、语义检查、Mock E2E 和修复回归。

## IRON RULE：阶段边界

- 第一阶段只允许读取 `api_info.json` 与 `communication_model.md`；禁止读取 `api_match.json` 或 `auth_setup.md`；
- 允许读取第二阶段 `generated/**` 和当前 AdaptixC2 headers/build assets；
- Phase A 在 freeze 完成前禁止读取 `generated/**`、旧 `compile_report.json` 或历史 E2E 日志；
- freeze 后两个契约、`test_adapter.py` 和 `adapter_freeze.json` 只读；只有 B2 Oracle Evidence Repair 在证据充分时可修改 adapter 并 evidence-backed replace freeze；
- B3 只能修复 `<run_dir>/generated/**`；
- 禁止修改上游契约来迁就代码，禁止修改公共 test harness 来迁就某个平台；
- 禁止写入或部署到 AdaptixC2 源码树；当前框架只作为只读编译依赖；
- 所有网络交互只指向动态分配的本机 loopback Mock endpoint；
- 一次 E2E 只能使用一个 Listener 实例：先成功 `Listener.Start()`，再把该运行实例的真实 `GetProfile()` 结果交给 `agent.so` 生成 `agent.exe`，随后运行该 `agent.exe` 并测试功能；禁止先用临时 Listener/profile 构造 Agent、再另启一个 Listener；
- 只验证 Windows x64 目标，不声称覆盖未执行的平台；
- 禁止启动内部 subagent、child agent 或新 session。

这里的“独立 Oracle”表示输入与写入边界独立于被测源码，不表示另开上下文。

## 输入与输出

输入：

```text
<run_dir>/api_info.json
<run_dir>/communication_model.md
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

临时 staging 位于本 Skill 的 `test_layer/work/`。每次测试结束（pass、fail 或 blocked）都必须删除该 run 的 staging、构建 payload、Mock state、日志副本、缓存和临时证据；只保留 `test_adapter.py`、`adapter_freeze.json`、`compile_report.json` 与修复后的 `generated/**`。清理结果必须写入报告，清理失败是 Gate T blocker。

## Process Agent Team

这里的 Agent 是共享上下文中的流程指导，不是独立执行主体。

| Phase | Agent 指导文件 | 可读范围 | 写入范围 |
|---|---|---|---|
| A1 | [`agents/oracle_author_agent.md`](agents/oracle_author_agent.md) | 两个第一阶段输入、Adapter workflow | `test_adapter.py` |
| A2 | [`agents/oracle_freeze_agent.md`](agents/oracle_freeze_agent.md) | 两个输入、adapter、workflow | `adapter_freeze.json` |
| B1 | [`agents/compile_e2e_agent.md`](agents/compile_e2e_agent.md) | 冻结输入、generated、只读框架 | `compile_report.json` 与临时 work |
| B2 | [`agents/oracle_repair_agent.md`](agents/oracle_repair_agent.md) | 两个输入、冻结 adapter、独立失败证据 | `test_adapter.py`、新 freeze；证据嵌入报告 |
| B3 | [`agents/repair_regression_agent.md`](agents/repair_regression_agent.md) | generated 失败项所需最小上下文 | 仅 `generated/**`，随后重写报告 |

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
  -> start Listener -> same-instance profile -> agent.so builds agent.exe
  -> run agent.exe -> all applicable variants, up to five in parallel -> compile_report.json
  -> pass or failed items

Phase B2: ORACLE EVIDENCE REPAIR & RE-FREEZE (conditional)
  -> independent proof -> patch adapter -> full re-audit
  -> evidence-backed replace freeze -> invalidate all old test results

Phase B3: GENERATED REPAIR & REGRESSION
  -> patch generated only -> failed-only diagnosis loop
  -> keep passed variants skipped while failures remain
  -> once all five have passed, mandatory five-way parallel full regression
  -> remove all per-run test staging and record cleanup
  -> Gate T
```

## Phase A1：构造独立平台 Oracle

完整读取 `agents/oracle_author_agent.md` 和 `test_layer/ADAPTER_WORKFLOW.md`。只从发布契约构造一个完整第三方平台模拟器：路由、认证、request validation、response schema、分页、最终一致性、rate/error 行为和持久平台状态都属于同一个 adapter；variant 只能设置初始状态、安排契约允许的 fault 和声明 checks，不能改变 API 规则。必须显式发布 protected bootstrap operation 与逐 fault 的 operation/activation plan；五类 canonical variant 不得破坏 token exchange、认证或其前置基线。

只依据 `api_info.selected_apis`、credential/carrier/mock contracts 与 `communication_model.md` 的已物化拓扑和生命周期。Model-Gen 的 Gate M 已负责全量资源图与拓扑一致性；第三阶段禁止重新读取 `api_match.json`。人工配置文件也不是编译/Mock 输入。

`api_info.temporal_contract` 是强制 Oracle 输入。Adapter 必须逐值镜像到
`PLATFORM_CONTRACT.temporal_contract`，按声明的格式/单位解析所有时间字段，执行转换、舍入、
溢出和跨字段关系验证。存在转换时必须实际观察 `unit_conversion` case；存在关系时必须让合法
边界成功并让反向范围以平台错误且零状态变化失败。不得用 Mock 当前时间或宽松解析掩盖错误单位。

至少实现以下五个 variant：

1. `happy_path`：注册、空闲心跳、两个任务结果、双向 payload/file、持续运行；
2. `response_robustness`：多成功状态码、nullable/optional、响应嵌套和允许的格式差异；
3. `pagination_and_listener_restart_recovery`：多页、纯噪声页仍有 continuation、重复/乱序、cursor 失效、最终一致性，以及 Listener 重启后同一运行 Agent 以稳定 Watermark/AgentID 持续 polling 的自动恢复；
4. `resource_discovery`：alias 与 canonical ID 不同，零/一/多结果、幂等 create、direct-get 和延迟 list 可见；四层拓扑还必须延迟暴露 Agent 创建的 uplink，验证 Listener 不补建 uplink、Agent 不预建 downlink，且有效 poll 后只出现一个 Listener 创建的 downlink；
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

freeze 只记录 adapter、`api_info.json` 与 `communication_model.md` 的 hash。任一变化都会使原 freeze 和报告失效。adapter 的确定缺陷交给 B2；两个契约变化则回退 Model-Gen。

## Gate F：Oracle 可作为外部判据

- adapter 没有读取、导入、正则匹配或 patch `generated/**`；
- 所有 reachable selected operations 都有严格路由和 schema；
- `temporal_contract` 通过确定性校验并与 `PLATFORM_CONTRACT` 完全一致；每个 Oracle case 的 variant/check 已声明，request trace 与平台 state 证明单位转换和顺序拒绝真实发生；
- scope 覆盖与平台 scope 规则：`auth.scope_coverage.status=covered`、
  `uncovered_operations=[]`；Mock 按 `auth.scope_hierarchy` 向下闭包对越权 endpoint
  返回 403 且零副作用，不允许契约存在未覆盖的所选操作；
- request/response 与状态变化来自第一阶段契约；
- 成功响应体只回显 `in: response` 的 consumed fields；`in: path/query/header/request/derived` 字段一律不出现在响应体（例如 get-by-id 响应不含路径参数 ID），adapter 必须提供可执行 check 证明生成代码从路径/上下文取得这些字段而非等待响应回显；
- 五个 variant 的适用性明确；
- `faults` 与 `fault_plan` 精确对应，所有 protected bootstrap operation 未被 fault 命中，每个 fault 只在 exact operation 和 activation barrier 后生效；
- adapter `PROTOCOL` 与 `api_info.protocol` 逐字相等且通过 canonical protocol validator；
- adapter 精确实现 `capacity_selection.selected_payload_binding`，拒绝未选中的小字段；capacity fixture 至少为 10240 raw bytes，并覆盖 create/write→list ID discovery→direct-get/download→byte length/SHA-256；
- 所有 test obligations 映射为 `variant → driver → observation → check → pass condition`；
- 混合列表至少包含前/中/后噪声、正候选畸形项和带 continuation 的纯噪声页；
- 通用 multipart driver 覆盖单片、多片、乱序、重复、缺片、同进程收敛和 Listener 重启后的持续 polling 恢复；
- 四层拓扑的 adapter 记录方向容器创建时序，并能证明 `agent/uplink → valid poll → downlink`；任何有效 poll 前 downlink 或第二个同角色物理容器都必须使 freeze/check 失败；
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
- endpoint switch、认证/profile/runtime-derived、Watermark/AgentID provenance、pagination、分类、chunk/file、ACK/cleanup、当前 Listener 生命周期状态和 Listener 重启恢复等语义检查；
- 平台时间契约：字段单位/格式、转换、舍入/溢出、合法边界、反向范围拒绝与零副作用；该项必须与框架 `Sleep()` 秒语义分开报告；
- 全部适用 variants 的 Mock E2E；
- 五个 applicable variants 默认以最多五路并发启动，每路使用独立端口、平台状态、Listener 和 Agent；公共 Agent plugin 与 connector-independent/port-independent 对象只能在本次回归中共享构建一次，每个 worker 只重编译带自身 loopback Mock 端口的 generated Connector 对象，随后必须通过真实 `agent_beacon.so BuildPayload()` 编译该运行 Listener profile 对应的 `config.o` 并链接，禁止每个 variant 删除预编译对象后完整重编译 Agent；`happy_path` worker 同时承担 capacity preflight，公共 harness 必须让生成代码按唯一 selected binding 双向传输至少 10240 raw bytes 的单 Carrier fixture，并验证平台请求 surface、读取路径、长度与 SHA-256；只有当契约允许构造 `logical_payload > CHUNK_RAW_SIZE` 时再运行 multipart preflight，验证真实应用层多片。缺少驱动时立即归类为 `harness`；
- 每个 variant 的顺序证据：`listener_started → agent_built_from_running_listener_profile → agent_executed → functional_assertions`；
- Agent 构建 profile 与正在运行的 Listener 必须来自同一实例；`listener_id` 等 runtime-derived identity 只能由该实例生成并原样进入 Agent profile，harness 不得随机构造第二份 profile，也不得把该字段暴露为人工输入；
- registration、steady heartbeat、双任务结果和 task codec 真实断言。
- source/runtime gate 必须证明 `CHUNK_RAW_SIZE >= 10240`、不超过 `selected_safe_raw_payload_bytes`，且 Listener/Connector 未使用候选列表中未选中的小 metadata/text binding；

禁止访问真实平台 API。测试 endpoint 缺失时必须在任何真实网络请求发生前失败。

## Phase B2：证据化解冻与修复 Adapter

完整读取 `agents/oracle_repair_agent.md`。Compile/E2E 报告 `oracle` 失败时，只有独立类型/数据形状、契约 fixture、Mock state 或请求/响应 trace 能在不假定 generated 正确的情况下唯一证明 adapter 错误，才允许自动解冻。

每次修复必须保持或增强断言，生成结构化 `oracle_repair_evidence.json`，执行 adapter 自测与完整审计，再用 `--replace-existing --repair-evidence <path>` 重冻结。新 freeze 保存前后 adapter hash、旧 freeze hash、两份契约 hash 不变结论和证据；`compile_generated.py` 必须把 `oracle_repair_history` 写入最终 `compile_report.json`。重冻结后旧编译/E2E 结果全部作废，从 B1 完整重跑。

证据不唯一、需要降低断言、修改公共 harness 或修改契约时停止并返回 owner，不自动修复。

## Phase B3：只修复生成代码

完整读取 `agents/repair_regression_agent.md`。根据失败 gate 只加载必要的契约段、相关源码和对应日志，禁止把所有长日志无差别塞入修复上下文。

修复后可用：

```powershell
python scripts/compile_generated.py <run_dir> `
  --e2e `
  --adapter <run_dir>/test_adapter.py `
  --failed-only
```

`--failed-only` 只用于缩短诊断循环，不能作为发布证据。每轮只选择上一份报告中仍失败的 variants，已经通过的 variants 暂不重跑；修复后继续对剩余失败项最多五路并发执行。上一轮剩余失败项全部通过，表示五个 variant 已累计通过，此时必须重新运行不带 `--failed-only`、不缩减 variants 的完整命令，让五个 applicable variants 再次五路并行。只有这次最终全量结果可以进入 Gate T。

用户明确授权只做定向验证时，可以用 `--e2e-variants happy_path` 和缩短的观察窗验证当前 blocker；这种结果只能报告 targeted/partial，不得标记 Gate T `pass`，也不替代日后的完整发布回归。

如果失败源自 Oracle，转入 B2；如果源自上游契约、公共 harness 或环境，停止并返回唯一 owner。不得修改 generated 代码去迎合错误判据。

## 强制测试语义

- 平台混合列表中的非候选对象零副作用；正候选畸形对象失败且不 ACK；
- semantic gate 必须拒绝任何从 encrypted Connector beat 固定偏移 4..7 解析 AgentID 的代码，并要求 `agent->info->agent_id` 正向证据；
- pagination 跨过纯噪声页、重复页项和 cursor recovery 后仍达到官方终止条件；
- create 重试复用 idempotency key，direct-get 精确验证，延迟 list 可见不会重复创建；
- 四层拓扑中方向容器遵守单写者和顺序：Agent 创建 agent/uplink，Listener 在有效 poll 后创建 downlink；延迟可见期间不得出现对端补建、poll 前 downlink 或同 parent 下两个同角色容器；
- alias 解析为 canonical ID 后在当前 Listener 生命周期内使用；重启后必须观察同一运行 Agent 以相同 Watermark/AgentID 继续 polling 并恢复运行态；
- 所有 payload 走统一 chunk driver；64 位 offset、bitmap/checkpoint、hash 与原子完成可观察；
- capacity/multipart driver 使用真实 `agent.so` task codec：不少于 10240 字节的确定性内容经 `upload` 完整下行并在 Agent 文件系统核对，再经 `download` 完整上行；两端都核对长度与 SHA-256，禁止 Mock 直接注入伪造 Envelope。仅在逻辑大小可达时额外断言多片；
- ACK 只在当前 Listener 生命周期内 delivery record 之后，三种删除终态与未知缺失严格区分；Listener/服务器重启后内存 record 可丢弃，但不得要求 Agent 更换身份或重新握手。
- heartbeat 不是“一次注册成功”，必须证明持续 polling/tick；
- Mock 必须按真实平台规则拒绝错误时间单位、不可解析格式与反向范围；`create_time`/`updated` 等 response 字段和 `start_time`/`timeMin` 等 request 字段不能因同名而假定同单位；
- Agent payload 必须在 Listener 启动成功后由 `agent.so` 基于同一运行实例的 profile 生成；运行 payload 后才能开始 registration/heartbeat/task/file 等功能断言；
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
- 所有 `oracle_repair_history` 项均包含独立证据、前后 hash、`assertion_strength` 和完整重验证结论；
- `test_artifact_cleanup=pass`，且临时 staging、测试 payload、Mock state、日志副本、缓存和临时证据已删除。

## 返回格式

只返回：

```text
status: pass | failed | blocked
run_dir: <absolute path>
adapter_freeze: pass | fail
compile: pass | fail
semantic: pass | fail
e2e: pass | fail
cleanup: pass | fail
oracle_repairs: <int>
variants:
  passed: <int>
  failed: <int>
report: <run_dir>/compile_report.json
blockers:
  - <short item>
deployment_performed: false
```
