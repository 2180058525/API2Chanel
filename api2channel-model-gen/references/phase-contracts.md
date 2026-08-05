# Model Gen 内部四 Agent 契约

## 1. 执行语义

- 四个 Agent 是顺序加载的流程指导文件，不是 subagent、child agent 或独立 session。
- 全流程使用同一个 Model-Gen context；每个 Agent 开始时仍必须重新读取其声明的输入文件。
- 上游落盘产物是交接权威。共享记忆不能替代文件中的 schema、证据或决定。
- 第一阶段只发布四个文件，不创建内部 handoff 文件。

## 2. Phase 输入输出

### Phase 1：API Acquisition Agent

指导文件：`agents/api_acquisition_agent.md`。

输入平台/API 家族/版本、用户文档和 run directory。先查询本地 APIs.guru MCP，再用官网判断契约是否过时。创建 `api_info.json`，写完整 endpoint/resource index、候选 operation 详细契约、认证原语、官方来源和初始 pending feasibility。

不得分配资源 role traits，不创建 `api_match.json`，不设计人工凭证字段。

### Phase 2：Resource Graph Agent

指导文件：`agents/resource_graph_agent.md`。

读取 `api_info.json`，创建 schema 2.1 的 `api_match.json` 基础图：

- `schema_version`；
- `platform`；
- 当前 API 家族/版本的全量一等资源 `resource_inventory`；
- 全部已验证直接 `contains` 关系。

允许 `role_traits=[]`、一个资源多个 traits、不完整 Carrier 和 capability 不完整的 contains 边。不得按拓扑裁剪，不得写 `topology_match`。

### Phase 3：Topology Model Agent

指导文件：`agents/topology_model_agent.md`。

只用脚本写 `api_match.topology_match`，从候选映射中物化实际平台模型，创建 `communication_model.md`。同时从 Phase 1 的候选 operation contract 收敛 `api_info.selected_apis`，并写 Carrier、transition、ACK、cleanup、durable state 与 mock runtime contracts。

模型的认证章节必须建立明确交接边界，等待 Phase 4 填入真实 credential use；不得编造或要求 Code Gen 读取 `auth_setup.md`。

### Phase 4：Credential Analysis Agent

指导文件：`agents/credential_agent.md`。

读取前三个产物，确定人工字段、acquisition groups、runtime-derived fields 和 one-credential viability。创建 `auth_setup.md`，写 `api_info.auth`、`credential_model` 和 bootstrap proof，并把凭证取得后的程序化认证过程写入 `communication_model.md`。

最后写 `api_info.feasibility`，执行跨产物审计和 Validator。

## 3. 文件所有权与允许更新

| 范围 | 创建者 | 后续允许更新 |
|---|---|---|
| `api_info.analysis.discovery/sources/resource_catalog/operation contracts` | API Acquisition | Credential 只补认证验证/bootstrap；其他缺口必须回退 Phase 1 |
| `api_match.schema/platform/resource_inventory/relations` | Resource Graph | 无；错误必须回退 Phase 2 |
| `api_match.topology_match` | Deterministic Matcher | 无；只能重跑脚本 |
| `api_info.selected_apis` 与 runtime contracts | Topology Model | Credential 只做一致性检查；改变 operation 必须回退 Phase 3 |
| `communication_model.md` 非认证章节 | Topology Model | Credential 仅更新认证章节及直接认证引用 |
| `api_info.auth/credential_model` | Credential | Credential |
| `auth_setup.md` | Credential | Credential |
| `api_info.feasibility` | Credential | Credential |

## 4. 文件交接

```text
API Acquisition
  └─ api_info.json
       ↓
Resource Graph
  └─ api_match.json (no topology_match)
       ↓
Topology Model
  ├─ api_match.json (matcher result)
  ├─ api_info.json (selected runtime slice)
  └─ communication_model.md
       ↓
Credential Analysis
  ├─ api_info.json (auth + final feasibility)
  ├─ communication_model.md (authentication lifecycle completed)
  └─ auth_setup.md
```

交接只传文件路径和数行状态摘要，不在 prompt 中复制文件正文。

## 5. Gate 与回退

| 发现问题 | 回退 Phase | 必须重跑 |
|---|---|---|
| Guru/官网来源、版本、API 字段或 auth primitive 错误 | API Acquisition | Phase 1-4 |
| 资源清单、trait、Carrier 字段或 contains 关系错误 | Resource Graph | Phase 2-4 |
| Matcher 不一致、mapping、selected API 或模型生命周期错误 | Topology Model | Phase 3-4 |
| operator field、credential use、bootstrap 或 auth setup 错误 | Credential Analysis | Phase 4 |

后续 Agent 不得通过扩充 `api_match.json`、编造官方事实或让 Code Gen 读取 `auth_setup.md` 来修复问题。
