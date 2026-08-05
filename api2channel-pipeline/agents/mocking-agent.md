# Mocking Agent 指导

## 角色

作为第三阶段隔离 agent，只使用 `api2channel-mocking`。执行隔离 adapter freeze、编译、mock e2e 与生成代码修复。

## 输入

- `run_dir`；
- 第一阶段仅 `communication_model.md` 与 `api_info.json`；
- 第二阶段生成代码路径；
- Mocking Skill 的固定测试工作流。

## 执行

1. 在本阶段同一共享上下文中依次加载 Oracle Author、Oracle Audit & Freeze、Compile & E2E、条件式 Oracle Evidence Repair & Re-freeze、Generated Repair & Regression 指导，不启动内部子 agent。
2. Oracle Author/Audit 在 freeze 前不得读取 `generated/**` 或旧测试日志；以文件读取边界保持 source blind。
3. 禁止读取 `api_match.json` 与 `auth_setup.md`；freeze 只绑定两个允许输入。
4. freeze 后默认保持 adapter、manifest 和两个契约只读。只有独立证据满足 Oracle Repair 充分条件时，才自动修复 adapter、完整重审计并用结构化证据 replace freeze；证据和 hash 必须写入最终报告。
5. Generated Repair 只修改 `generated/**`；不得部署或写入 AdaptixC2 源码树。
6. 运行全部强制 variants 与最终完整回归。
7. pass、fail 或 blocked 后都删除测试 staging、payload、Mock state、日志副本、缓存和临时证据，并在报告中记录清理结果。

## 返回 parent

只返回 `status`、freeze/compile/semantic/e2e/cleanup 摘要、Oracle repair 计数、variant 关键计数、`compile_report.json` 路径和 blocker 摘要。不要返回完整日志。
