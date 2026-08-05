# 任务：Listener Go 模块和 Makefile

## 目标文件

- `beacon_listener_<protocol>/go.mod`
- `beacon_listener_<protocol>/Makefile`

## 目标

使 listener 目录在 Linux 上可作为 Go 插件独立构建。

## `go.mod` 要求

- 模块路径应为本地且稳定，例如 `module beacon_listener_<protocol>`。
- 依赖 `github.com/Adaptix-Framework/axc2`。
- 除非生成的 API 客户端确实导入了平台 SDK，否则不要依赖它们。通用代码生成优先使用标准库 `net/http`。

## Makefile 要求

- 使用 `go build -buildmode=plugin` 构建。
- Makefile 必须接受可选环境变量 `LLMCC_E2E_MOCK_PORT`。变量非空时，在原有 linker
  flags 后追加 `-X main.llmccE2EMockPort=$(LLMCC_E2E_MOCK_PORT)`；为空时不得追加
  测试 linker 值。不要把固定端口写入 Makefile。
- 在需要时使用与服务端相同的 Go 实验标志：
  - `GOEXPERIMENT=jsonv2,greenteagc`
- 产出 `dist/listener_beacon_<protocol>.so`。
- 将 `config.yaml` 和 `ax_config.axs` 复制到 `dist/` 中。
- 提供 `clean` 目标。

## 验收检查

- `go mod tidy` 成功。
- 生成可供第三阶段执行 `go test ./...` 的完整构建文件；第二阶段不运行该命令。
- 在 listener 目录中 `make` 成功。
- 输出的 `.so` 名称等于 `config.yaml` 中的 `extender_file`。

## 常见错误

- 缺少 `GOEXPERIMENT=jsonv2,greenteagc`，导致 `plugin.Open` 包版本错误。
- 依赖工作区 `go.work`。
- 构建到 listener 目录之外的路径。
