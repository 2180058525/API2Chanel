# 任务：Listener 元数据 `config.yaml`

## 目标文件

`beacon_listener_<protocol>/config.yaml`

## 目标

向 Adaptix 描述 listener 插件，并编码 listener/connector 匹配契约。

## 必需字段

```yaml
extender_type: "listener"
extender_file: "listener_beacon_<protocol>.so"
ax_file: "ax_config.axs"

listener_name: "BeaconXxx"
listener_type: "external"
protocol: "<protocol>"
```

## 规则

- `listener_name` 全局唯一，应为 `BeaconXxx`。
- `protocol` 必须匹配 `^[a-z][a-z0-9]*$`，使用简洁的平台名或常见简称，例如
  `gdrive`。不得包含点、下划线、连字符或空格；不得添加 `adaptix`、`beacon`、
  `listener`、`connector`、`channel`、`c2` 等冗余前后缀；无并存兼容性需求时
  不得追加版本号。
- `protocol` 必须与 listener profile JSON 中的 `protocol` 匹配。
- `extender_file` 必须与 Makefile 输出的插件名加 `.so` 后缀匹配。
- 保持文件最小化。不要在 `config.yaml` 中放置凭据。
- 不要在此处添加 host 注册路径。

## 验收检查

- YAML 可解析。
- `extender_type` 精确为 `"listener"`。
- `listener_name` 映射到 `ConnectorXxx`。
- `protocol` 稳定、简洁、为小写字母数字，并可通过 Teamserver
  `ValidSBNString` 注册校验。
- `extender_file` 与生成的 Makefile `PLUGIN_NAME` 匹配。
