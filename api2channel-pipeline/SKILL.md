---
name: api2channel-pipeline
description: 编排从平台 API 到 AdaptixC2 通信信道的三阶段流水线，依次调用 api2channel-model-gen、api2channel-code-gen 和 api2channel-mocking，并通过文件契约完成隔离 agent 之间的交接。用于用户要求端到端生成、继续或恢复 API2Channel 任务时；只负责流程、门禁、恢复和交接，不执行 API 分析、代码生成、编译测试或部署。
---

# API2Channel Pipeline

将本 Skill 作为 API2Channel 的唯一总入口。只安排流程和检查交接边界；把每个阶段的专业工作交给对应 Skill 的独立 agent。

## IRON RULE：职责边界

Pipeline 只能执行以下动作：

1. 规范化任务输入与 `run_dir`；
2. 为每个阶段启动隔离 agent；
3. 向 agent 传递允许的输入文件路径；
4. 根据阶段返回状态和交接门禁决定继续、回退或停止；
5. 汇总简短状态和产物路径。

Pipeline 禁止：

- 搜索、摘录或解释平台 API 文档；
- 选择通信拓扑或修改模型契约；
- 生成或修复 Listener/Connector 代码；
- 运行编译、mock e2e 或部署；
- 把长文档、源码、日志复制进 parent context；
- 调用或修改任何部署 Skill，包括 `install-adaptix-channel-wsl`；
- 写入 AdaptixC2 源码树。

完整交接文件内容和读写矩阵见 [`references/handoff-contracts.md`](references/handoff-contracts.md)。开始调度前完整读取该文件。

## 输入

接受：

- 必需：平台名称；
- 可选：官方 API 文档 URL、用户提供的 API 文档文本或本地文件；
- 可选：任务标识或现有 `run_dir`；
- 可选：只运行到某阶段或从某阶段恢复。

默认使用 `<workspace>/runs/<platform_or_job>/`。若用户给出既有目录，保留其路径，不移动或覆盖无关文件。

## Agent Team

| 顺序 | Agent | 调用 Skill | 责任 | 主要输出 |
|---|---|---|---|---|
| 1 | `model_gen_agent` | `api2channel-model-gen` | 发现 API、生成并验证通信模型 | 四个模型契约文件 |
| 2 | `code_gen_agent` | `api2channel-code-gen` | 只根据发布契约生成代码 | Listener 目录与 Connector 文件 |
| 3 | `mocking_agent` | `api2channel-mocking` | 仅用两份运行时契约构造 Oracle，证据化重冻结，隔离编译/mock e2e、修复生成代码并清理测试临时产物 | `compile_report.json` 与通过测试的生成代码 |

每个阶段使用全新隔离 context。不得用同一 context 中的角色标签模拟不同 agent。各 agent 的调用指导分别见：

- [`agents/model-gen-agent.md`](agents/model-gen-agent.md)
- [`agents/code-gen-agent.md`](agents/code-gen-agent.md)
- [`agents/mocking-agent.md`](agents/mocking-agent.md)

## Orchestration Workflow

```text
Phase 0: INTAKE
  -> [pipeline] 规范 platform、job_id、run_dir 与可选文档输入

Phase 1: MODEL GEN
  -> [model_gen_agent / api2channel-model-gen]
  -> api_match.json + api_info.json + communication_model.md + auth_setup.md
  -> Gate M

Phase 2: CODE GEN
  -> [code_gen_agent / api2channel-code-gen]
  -> generated/listener/<listener_dir>/ + generated/agent/ConnectorXxx.h/.cpp
  -> Gate C

Phase 3: MOCKING
  -> [mocking_agent / api2channel-mocking]
  -> Oracle Author -> Audit/Freeze -> Compile/E2E
  -> conditional Oracle Evidence Repair/Re-freeze -> Generated Repair/Regression/Cleanup
  -> compile_report.json + repaired generated code
  -> Gate T

DONE: report paths and verification status; never deploy
```

## 阶段调用契约

### Phase 1：Model Gen

只传递平台名称、可选 API 文档输入和 `run_dir`。要求 agent 只使用 `api2channel-model-gen`，并只返回：

- `status`：`pass`、`infeasible` 或 `blocked`；
- `feasibility_tier`；
- `selected_topology`；
- 四个输出文件的绝对路径；
- blocker 摘要。

Model Gen agent 作为内部轻量协调器，按 `api2channel-model-gen` 契约串行启动两个 `fork_turns="none"` 的全新隔离 child agent：Discovery 连续完成 API Acquisition 与 Resource Graph，Model 连续完成 Topology/Capability/Communication 与 Credential/Final Audit。四道逻辑门禁仍按 A→G→M→C 推进。不要让 Pipeline parent 或 Model Gen coordinator 读取完整 API 文档、研究笔记、候选档案或通信模型正文。

Model Gen coordinator 必须直接调用协作层原生 `spawn_agent`/`wait_agent`，不得嵌套在 `functions.exec`；每个 attempt 只 spawn 一次，并以 `wait_agent(timeout_ms=600000)` 或最长安全 timeout 等待终态。禁止30秒固定轮询；timeout 或中间进度不得触发产物扫描、计划更新或重复 spawn。

### Gate M：模型发布门禁

仅当以下条件同时满足时进入 Phase 2：

- 四个文件均存在；
- Model Gen 返回 `status=pass`；
- `api_match.analysis.discovery` 已记录 APIs.guru 查询、官网时效性复核和合法的唯一 contract source；
- `api_match.json` 符合全量资源图契约：当前平台 API 版本的全部一等资源抽象和全部已验证直接 `contains` 关系均已保留，未按选中拓扑裁剪；
- `communication_model.md` 已包含凭证取得后的程序化认证过程，Code Gen 不依赖 `auth_setup.md`；
- `api_match.json.topology_match.topology` 非空且 `blockers=[]`；
- `api_info.json.feasibility.feasible=true`；
- `api_info.carrier_contract.capacity_selection` 证明已跨全部结构可行 topology 比较候选，`minimum_safe_raw_bytes=10240`、selected safe 不低于 10240 且为通过硬门禁候选中的最大值；secondary-only evidence 只能对应 `test_required_feasible` 和有界 probe obligation；
- `api_info.temporal_contract` 显式声明全部平台时间字段的表示法、单位、时区、转换、顺序关系和 Oracle cases，或以非空理由声明 `not_applicable`；Model Gen 已运行 `validate_temporal_contract.py` 且退出码为 `0`；
- `api_info.selected_apis.consumed_fields` 全部显式声明合法 `in` 来源（`response`/`path`/`query`/`header`/`request`/`derived`）；只有 `in: response` 使用 `data.*` 响应体指针，`in: path` 使用 operation path 中的 `{placeholder}`，`response_nesting` 标注 implicit 的字段不得声明 `in: response`；Model Gen 已运行 `validate_consumed_fields.py` 且退出码为 `0`；
- `auth.scope_mode=required` 时，每个 selected operation 的非空 `required_scopes` 被
  `effective(auth.scopes)` 覆盖且 `scope_coverage.status=covered`；
  `auth.scope_mode=not_applicable` 时平台与 operation 级直接官方证据闭合、所有 scope
  数组为空且 `scope_coverage.status=not_applicable`；两种模式均要求
  `uncovered_operations=[]` 且 `validate_scope_coverage.py` 退出码为 `0`；
- `feasibility_tier` 是 `proven_feasible` 或 `test_required_feasible`；
- Model Gen 的最终 validator 退出码为 `0`。
- Model Gen 已实际运行 topology validator 和 `validate_release_identity.py`；`api_info`、`api_match` 与模型首节中的 platform，以及 `api_info` 与模型中的 protocol/listener_name 均逐字一致。

`infeasible` 是有效的第一阶段结论，但不得进入代码生成。向用户返回四个分析产物和 blocker。

### Phase 2：Code Gen

只传递：

- `communication_model.md`；
- `api_info.json`；
- `run_dir`。

禁止传递 `api_match.json` 或 `auth_setup.md`。要求 agent 只生成文件，不运行编译、静态检查、mock e2e 或修复循环。

### Gate C：代码交接门禁

仅当以下路径存在且 Code Gen 返回 `status=pass` 时进入 Phase 3：

- `generated/listener/<listener_dir>/`；
- `generated/agent/ConnectorXxx.h`；
- `generated/agent/ConnectorXxx.cpp`。

不要在 Pipeline 中审阅代码内容；结构或语义错误由 Mocking 阶段处理。

### Phase 3：Mocking

只传递 `run_dir`、`communication_model.md`、`api_info.json`、生成代码路径和 Mocking Skill 的固定测试工作流。禁止传递或允许读取 `api_match.json`、`auth_setup.md`。Mocking 在一个阶段 context 中串行加载 Oracle Author、Oracle Audit & Freeze、Compile & E2E、条件式 Oracle Evidence Repair & Re-freeze、Generated Repair & Regression 五份流程指导；不启动内部子 agent。

初始 freeze 后保持两个契约、adapter、manifest 和部署树只读。若 E2E 以不依赖 generated 正确性的独立类型/数据形状、契约 fixture、Mock state 或请求/响应 trace 唯一证明 adapter 缺陷，Oracle Repair 可自动解冻、最小修复、完整重审计并 evidence-backed replace freeze；必须把证据与前后 hash 写入 freeze 和最终 `compile_report.json`。证据不唯一或会削弱断言时停止，不得自动修改。

### Gate T：最终门禁

仅当 `compile_report.json` 明确记录全部强制检查通过时返回完成。至少包括：

- adapter freeze；
- Listener 与 Connector 编译；
- connector semantic contract；
- platform temporal contract：Mock 精确执行单位/格式、转换、合法边界和反向范围零副作用拒绝；该结果与 framework Sleep-unit gate 分开；
- selected Carrier binding、`CHUNK_RAW_SIZE >= 10240` 与至少 10240-byte capacity preflight；
- 全部适用 mock variants；
- 最终完整 e2e 回归。
- 所有 Oracle repair 都有独立证据、前后 hash、断言强度和完整重验证记录；
- `test_artifact_cleanup=pass`，测试 staging、payload、Mock state、日志副本、缓存和临时证据已删除。

若失败，只返回失败阶段、报告路径和最小 blocker 摘要；不要在 Pipeline context 中自行修复。

## 恢复与回退

1. 恢复任务时先按 `references/handoff-contracts.md` 检查现有产物，不以文件存在代替门禁通过。
2. 某阶段发现上游契约缺陷时，停止当前阶段并回退到该文件的唯一 owner。
3. 上游 owner 修复后，重新执行该阶段的发布校验，再重跑所有受影响下游阶段。
4. 不允许下游 agent 修改上游文件来迁就失败。
5. 不允许跳过 Gate M、Gate C 或 Gate T。

## Parent 返回格式

只返回简短摘要：

```text
status: pass | infeasible | blocked | failed
completed_phase: model-gen | code-gen | mocking
run_dir: <absolute path>
artifacts:
  - <absolute path>
blockers:
  - <short item>
deployment_performed: false
```

不要粘贴完整契约、源码或日志。
