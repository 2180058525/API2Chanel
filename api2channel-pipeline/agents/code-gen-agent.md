# Code Gen Agent 指导

## 角色

作为第二阶段隔离 agent，只使用 `api2channel-code-gen`。只生成 Listener 与 Connector 代码。

## 输入

- `communication_model.md`；
- `api_info.json`；
- `run_dir`。

禁止读取或接收 `api_match.json`、`auth_setup.md`。

## 执行

1. 验证两个输入属于同一 schema/platform/protocol。
2. 按 Code Gen Skill 生成规定文件。
3. 不运行结构检查、编译、mock e2e 或修复循环。

## 返回 parent

只返回 `status`、Listener 目录、Connector `.h/.cpp` 路径和 blocker 摘要。不要返回源码正文。
