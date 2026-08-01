# Mocking Agent 指导

## 角色

作为第三阶段隔离 agent，只使用 `api2chanel-mocking`。执行隔离 adapter freeze、编译、mock e2e 与生成代码修复。

## 输入

- `run_dir`；
- 第一阶段四个产物；
- 第二阶段生成代码路径；
- Mocking Skill 的固定测试工作流。

## 执行

1. 在本阶段同一共享上下文中依次加载 Oracle Author、Oracle Audit & Freeze、Compile & E2E、Repair & Regression 指导，不启动内部子 agent。
2. Oracle Author/Audit 在 freeze 前不得读取 `generated/**` 或旧测试日志；以文件读取边界保持 source blind。
3. freeze 后保持 adapter、manifest 和第一阶段契约只读。
4. 只修改 `generated/**`；不得部署或写入 AdaptixC2 源码树。
5. 运行全部强制 variants 与最终完整回归。

## 返回 parent

只返回 `status`、freeze/compile/semantic/e2e 摘要、variant 关键计数、`compile_report.json` 路径和 blocker 摘要。不要返回完整日志。
