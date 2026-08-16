# Handoff Audit Agent

## 角色与边界

在同一个 Code-Gen 共享上下文中执行 Phase 4。该流程不是编译器或测试器，只确认生成产物对已发布契约的源级覆盖，并形成给 `api2channel-mocking` 的最小交接结果。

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
5. 所有 selected operation 的 method/path/params/body/response fields/errors；逐项核对 consumed field 的 `in` 来源：`in: response` 才出现在响应解析代码中，`in: path` 由 URL 路径取值且响应不回显时直接以路径 ID 补齐对象身份，不存在从 `data.*` 解析 `in: path` 字段的调用；
6. create→direct-get→list visibility、完整分页和 checkpoint；
7. `temporal_contract` 全字段覆盖：原生单位持久化、显式转换、舍入/溢出、统一时区与所有关系验证；逐项定位反向区间在 HTTP 前失败的源码证据；
8. Envelope、正向候选分类、AgentID/Beat/crypto；
9. 无条件 chunking/reassembly、容量约束、乱序/重复与断连后的持续 polling 恢复；确认双方都实现唯一 selected payload binding、`CHUNK_RAW_SIZE >= 10240`，且没有回退到未选中的小字段；
10. 当前进程内 delivery record、物理/逻辑 ACK、cleanup 与 tombstone；
11. 当前 Listener 生命周期状态、断连窗口、Listener 重启后的稳定身份恢复入口；
12. 多 Agent 公平性、rate limit、outstanding、Watermark/AgentID 资源隔离，以及生成源码不存在 `generation` 字段；
13. 编译期 Mock endpoint、variants 所需可观察点与测试义务。
14. 逐角色 creation-owner 与 bootstrap 顺序；对四层拓扑给出 Listener 无 uplink create、Connector 无 downlink create 的正反向源码证据。

其中第 1 与第 7 项必须形成两个不可省略的反向检查：

- 规范标识：列出 `api_info`、模型首节、Listener config/profile、Connector factory/源码常量和输出路径中的实际值；所有 `protocol` 必须逐字相等，不能把分隔形式与压缩形式视为别名。
- AgentID：指出 Connector 中读取 `agent->info->agent_id` 的位置，并搜索确认不存在从 encrypted `beat` 固定偏移 4..7 解析 ID 的路径；指出 Listener 中“先解密 beat、再解析 4..7、再与平台元数据比较、最后调用 Teamserver”的同一函数路径。只有正向证据和禁止模式都通过才可返回 `status=pass`。
- Listener Watermark：先按 `framework_identity_contract` 指出 Listener 侧来源。若为 Create-owned，定位首次安全生成、私有 customData 保存/恢复及 Create/Edit 返回同一 `ListenerData.Watermark`；若为框架注入，定位该接口在首次平台操作前的消费点。再指出 Connector `SetProfile` 中检查 `this->agent->config` 并由 `this->agent->config->listener_type` 格式化 `listener_id` 的位置。确认新协议没有从 `ProfileGeneric` JSON、operator 配置或 encrypted beat 获取该值；遗漏属于本阶段可唯一修复的生成缺陷，必须在 `generated/**` 补齐后才可返回 `status=pass`。
- 方向资源单写者：定位 Connector 创建 agent/uplink 与 Listener 创建 downlink 的 call site；同时检查 Listener 不会创建 uplink、Connector 不会创建 downlink。任一越权 create 都必须在 `generated/**` 修正后才能 `pass`。

## 判定

- `pass`：文件齐全，源级覆盖无明显缺口；这不表示编译或 E2E 已通过。
- `blocked`：上游契约缺失/矛盾或无法唯一生成；返回 Model-Gen owner。
- 发现可能的编译/运行问题：保持产物，明确交给 Mocking，不在本阶段验证。

返回 Listener 目录、Connector header/source 的绝对路径，`validation_performed=false`、`deployment_performed=false` 和最小 blocker 摘要；不要返回源码正文。
