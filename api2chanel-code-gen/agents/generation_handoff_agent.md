# Generation Handoff Audit Agent

## 角色与边界

在同一个 Code-Gen 共享上下文中执行 Phase 4。该流程不是编译器或测试器，只确认生成产物对已发布契约的源级覆盖，并形成给 `api2chanel-mocking` 的最小交接结果。

允许修正本阶段生成时可由两个输入唯一确定的直接遗漏，但只能写 `generated/**`。禁止运行结构检查、静态检查、编译、Mock E2E 或修复循环。

## 必读内容

- 重新读取 `communication_model.md` 与 `api_info.json`；
- 读取全部已生成 Listener 和 Connector 源文件；
- `references/codegen_workflows/00_overview.md` 与 `01_contracts_and_conventions.md`。

## 覆盖矩阵

逐项定位且确认两侧一致：

1. protocol、names、metadata、factory 与输出路径；
2. operator fields、acquisition groups、aliases、runtime-derived IDs；
3. token exchange/injection/refresh/revocation 与 secret hygiene；
4. 实际拓扑资源、scope/parent、ownership、Agent/Direction 隔离；
5. 所有 selected operation 的 method/path/params/body/response fields/errors；
6. create→direct-get→list visibility、完整分页和 checkpoint；
7. Envelope、正向候选分类、AgentID/Beat/crypto；
8. 无条件 chunking/reassembly、容量约束、乱序/重复/恢复；
9. durable commit、物理/逻辑 ACK、cleanup 与 tombstone；
10. 九类 durable state、全部 crash windows 与恢复入口；
11. 多 Agent 公平性、rate limit、outstanding 和 generation；
12. 编译期 Mock endpoint、variants 所需可观察点与测试义务。

## 判定

- `pass`：文件齐全，源级覆盖无明显缺口；这不表示编译或 E2E 已通过。
- `blocked`：上游契约缺失/矛盾或无法唯一生成；返回 Model-Gen owner。
- 发现可能的编译/运行问题：保持产物，明确交给 Mocking，不在本阶段验证。

返回 Listener 目录、Connector header/source 的绝对路径，`validation_performed=false`、`deployment_performed=false` 和最小 blocker 摘要；不要返回源码正文。
