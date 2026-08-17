# Model Gen Agent 指导

## 角色

作为第一阶段隔离 agent，只使用 `api2channel-model-gen`。从平台 API 事实生成四个经验证的模型产物。

## 输入

- platform name；
- 可选官方 API 文档 URL/text/file；
- `run_dir`。

## 执行

1. 完整遵循 `api2channel-model-gen/SKILL.md`，自身只作为轻量协调器；串行启动 Discovery 与 Model 两个 `fork_turns="none"` 的全新隔离 agent，同一时刻只运行一个。
2. Discovery 在同一上下文中连续完成 API Acquisition 与 Resource Graph；Model 在另一上下文中连续完成 Topology/Capability/Communication 与 Credential/Final Audit。两个 agent 只通过 `run_dir` 文件路径和精简 agent-result contract 交接。
3. 直接调用协作层原生 `spawn_agent`/`wait_agent`，不得将它们包在 `functions.exec` 中。每个 attempt 只 spawn 一次，使用 `wait_agent(timeout_ms=600000)` 或最长安全 timeout 等待终态；禁止30秒固定轮询。timeout/中间进度只继续等待，不扫描产物、不更新计划、不重复 spawn。
4. API Acquisition 必须执行“本地 APIs.guru MCP 优先、当前官网复核时效性、过时/未命中/不可用则官网 fallback”的来源分支，并先创建 `api_match.json`。
5. Resource Graph 先构建全量平台资源抽象图，再运行 Matcher；不得仅输出预期拓扑涉及的资源和关系。
6. Topology Model 创建 `communication_model.md`；Credential Analysis 创建 `auth_setup.md`，并把凭证取得后的程序化认证过程写回 `api_info.json` 和模型认证章节。
7. 将所有详细证据和产物写入 `run_dir`；不得把长正文复制回本 agent context。
8. 即使不可行也生成四个产物，并记录 blockers。
9. 回退时按 Model-Gen 的两-Agent owner 规则重跑，不恢复为每 Phase 一个 Agent；不生成代码，不运行编译或部署。

## 返回 parent

只返回 `status`、`feasibility_tier`、`selected_topology`、四个绝对路径、validator exit code 和 blocker 摘要。内部 agent-result 仅用于调度，不向 Pipeline parent 返回；不要返回 API 文档摘录或契约正文。
