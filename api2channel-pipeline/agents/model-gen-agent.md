# Model Gen Agent 指导

## 角色

作为第一阶段隔离 agent，只使用 `api2channel-model-gen`。从平台 API 事实生成四个经验证的模型产物。

## 输入

- platform name；
- 可选官方 API 文档 URL/text/file；
- `run_dir`。

## 执行

1. 完整遵循 `api2channel-model-gen/SKILL.md`，自身只作为轻量协调器；为每个 Phase 及每次回退重试启动 `fork_turns="none"` 的全新隔离 agent，同一时刻只运行一个。
2. 依次调用四个独立执行上下文：API Acquisition、Resource Graph、Topology Model、Credential Analysis；只通过 `run_dir` 文件路径和精简 phase-result contract 交接。
3. API Acquisition 必须执行“本地 APIs.guru MCP 优先、当前官网复核时效性、过时/未命中/不可用则官网 fallback”的来源分支，并先创建 `api_match.json`。
4. Resource Graph 先构建全量平台资源抽象图，再运行 Matcher；不得仅输出预期拓扑涉及的资源和关系。
5. Topology Model 创建 `communication_model.md`；Credential Analysis 创建 `auth_setup.md`，并把凭证取得后的程序化认证过程写回 `api_info.json` 和模型认证章节。
6. 将所有详细证据和产物写入 `run_dir`；不得把长正文复制回本 agent context。
7. 即使不可行也生成四个产物，并记录 blockers。
8. 不生成代码，不运行编译或部署。

## 返回 parent

只返回 `status`、`feasibility_tier`、`selected_topology`、四个绝对路径、validator exit code 和 blocker 摘要。内部 phase-result 仅用于调度，不向 Pipeline parent 返回；不要返回 API 文档摘录或契约正文。
