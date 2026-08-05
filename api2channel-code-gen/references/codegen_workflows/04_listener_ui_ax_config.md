# 任务：Listener UI `ax_config.axs`

## 目标文件

`beacon_listener_<protocol>/ax_config.axs`

## 目标

使用当前 AdaptixClient 已实现的 AX 表单桥接 API，生成能被 Create Listener
对话框实际加载、编辑和序列化的 listener 配置 UI。

此文件属于低自由度 framework integration。不得凭经验猜测或编造 UI API。

## 🔴 API 与案例的唯一事实来源

生成前必须读取目标 AdaptixC2 checkout 中的以下文件：

1. `AdaptixClient/Headers/Client/AxScript/BridgeForm.h`
   - 这是 `form.*` 可调用 API 的白名单。
2. `AdaptixClient/Source/UI/Widgets/ListenersWidget.cpp`
   - 这是 `ListenerUI` 返回值和客户端接纳条件的事实来源。
3. 至少一个同一 checkout 中已实现且可见的 listener UI：
   - `AdaptixServer/extenders/beacon_listener_http/ax_config.axs`
   - `AdaptixServer/extenders/beacon_listener_dns/ax_config.axs`
   - 或同版本另一个已工作的 `beacon_listener_*/ax_config.axs`。

若上述 framework checkout 不在预期路径，先在 workspace 中定位实际
`BridgeForm.h`、`ListenersWidget.cpp` 和已工作的 listener `.axs`。找不到事实来源时
停止生成 UI 文件并报告 blocker；不得用想象中的 helper API 补齐。

`assets/reference_implementations/` 中索引登记的 `.axs` 可以作为文件级 Adaptix UI pattern，
但不能覆盖当前 checkout 的 `BridgeForm.h` 和 `ListenersWidget.cpp`。

## 🔴 禁止编造 API

- 只能调用当前 `BridgeForm.h` 的 `public Q_SLOTS` 中实际声明的 `form.*` 方法，
  以及已在当前 framework 的工作案例中验证过的 widget 方法。
- `ax.*` 只能调用当前客户端桥接层实际声明且工作案例已使用的通用 helper。
- 不得根据函数名“看起来合理”而生成调用。
- 生成后必须逐个提取 `form.<method>` 和 `ax.<method>`：
  - 每个 `form.<method>` 必须能在 `BridgeForm.h` 中找到精确声明；
  - 每个 `ax.<method>` 必须能在对应 Bridge header/source 中找到精确声明，
    或在当前 checkout 的工作 listener `.axs` 中找到相同调用。
- 任何无法证明存在的调用均为生成失败。

以下是已知的错误示例，除非当前 checkout 明确新增并声明了同名 API，否则必须拒绝：

```javascript
ax.password_input(...)
ax.number_input(...)
ax.parse_listener_config()
ax.form()
```

当前 Adaptix v1.2 风格的表单控件由全局 `form` 创建，例如：

```javascript
form.create_textline(...)
form.create_spin()
form.create_label(...)
form.create_gridlayout()
form.create_panel()
form.create_container()
```

不要把示例列表误当永久完整 API；仍须以目标 checkout 的 `BridgeForm.h` 为准。

## 必需接口与返回契约

必须定义：

```javascript
function ListenerUI(mode_create)
```

该函数必须返回对象，且四个属性名称和类型固定：

```javascript
return {
    ui_panel: panel,         // form.create_panel() 返回的 QObject wrapper
    ui_container: container, // form.create_container() 返回的 QObject wrapper
    ui_height: 400,          // 正整数
    ui_width: 500            // 正整数
};
```

不得返回 JSON 字符串、container 自身、普通字段 map、`form.to_json()` 或其他自定义结构。

客户端会执行以下强制类型检查：

- `ListenerUI` 必须 callable；
- 调用结果必须是 object 且不是 error；
- `ui_panel` 必须是 `AxPanelWrapper`；
- `ui_container` 必须是 `AxContainerWrapper`；
- 缺少或类型错误时，该 listener 会从 Create Listener 选项中被跳过。

## 标准生成结构

按当前 framework 工作案例生成以下结构：

```javascript
function ListenerUI(mode_create)
{
    let labelPat = form.create_label("Fine-grained GitHub PAT:");
    let textPat = form.create_textline("");

    let labelPoll = form.create_label("Poll interval (seconds):");
    let spinPoll = form.create_spin();
    spinPoll.setRange(60, 3600);
    spinPoll.setValue(60);

    let layout = form.create_gridlayout();
    layout.addWidget(labelPat, 0, 0, 1, 1);
    layout.addWidget(textPat, 0, 1, 1, 1);
    layout.addWidget(labelPoll, 1, 0, 1, 1);
    layout.addWidget(spinPoll, 1, 1, 1, 1);

    let container = form.create_container();
    container.put("pat", textPat);
    container.put("poll_interval_sec", spinPoll);

    let panel = form.create_panel();
    panel.setLayout(layout);

    return {
        ui_panel: panel,
        ui_container: container,
        ui_height: 260,
        ui_width: 560
    };
}
```

示例中的字段仅展示 Adaptix UI 结构；实际字段、标签、默认值和范围必须来自
`api_info.json.credential_model`、`auth.credential_use_contract` 和 `TransportConfig`，
不得读取 `auth_setup.md` 或复制平台细节。

## 字段规则

- 只为 `credential_model.operator_supplied_fields`、不可派生 selector 和需要 operator
  调整的通用运行参数创建 UI 控件。
- `operator_acquisition_groups` 只用于计算人工获取动作，不用于删除控件。同一 JSON/
  创建动作共同给出的 ID、secret 等字段若在 `operator_supplied_fields` 中，必须各自进入
  UI/container；框架支持时可增加一次导入/粘贴 bundle 后自动填充，但底层键必须保留。
- `credential_model.runtime_derived_fields` 不得有 UI 控件，也不得要求 operator 填写。
  可由根凭证/API 获得的 access token、tenant/workspace/calendar/folder/drive ID 必须由
  listener 初始化逻辑自动解析。
- 每个可编辑的 `TransportConfig` 字段必须有一个 UI 控件；运行时派生值放入内部
  resolved state，不进入 container。
- `container.put(key, widget)` 的 key 必须精确等于 Go `TransportConfig` 的 `json` 标签。
- 密钥或 token 使用当前 framework 实际支持的 text-line 类控件；如果 checkout 没有
  password widget，不得编造 `password_input`。不得在 UI、默认值或日志中硬编码凭据。
- 轮询间隔、超时、最大大小和重试限制使用 `form.create_spin()`，并调用已验证的
  `setRange(min,max)` 与 `setValue(default)`。范围必须符合 API 契约。
- `protocol` 通常由 listener 派生，除非 framework 要求，否则不让用户编辑。
- 使用 `mode_create` 只控制工作案例已证明可用的 `setEnabled` 等行为；不得自行解析旧配置。

## 创建、编辑与持久化契约

- 创建时客户端调用 `ui_container.toJson()` 生成 listener config。
- 编辑时客户端重新调用 `ListenerUI(false)`，随后调用
  `ui_container.fromJson(listenerData)` 恢复已有字段。
- profile 加载同样由客户端调用 container 的 `fromJson` 完成。
- 因此 `ListenerUI` 不得调用 `ax.parse_listener_config()` 或任何自行读取旧配置的 helper。
- 所有需要持久化的字段都必须进入 `container.put`；只创建 widget 而不 put 的值不会进入
  listener config。

## 强制验证

生成 `ax_config.axs` 后必须执行以下检查：

1. **API allowlist**
   - 列出全部 `form.*`/`ax.*` 调用并与当前 checkout 的 Bridge 声明逐项核对；
   - 存在未声明调用时失败。
2. **返回结构**
   - `ListenerUI` 返回 object；
   - 包含 `ui_panel`、`ui_container`、`ui_height`、`ui_width`；
   - panel 来自 `form.create_panel()`，container 来自 `form.create_container()`。
3. **字段一致性**
   - `container.put` keys 与 `TransportConfig` JSON 标签、operator fields 和调优字段一致；
   - 没有 runtime-derived field。
4. **真实客户端接纳**
   - 当可构建/运行 AdaptixClient 测试工具时，用 QJSEngine/当前 AX bridge 执行脚本，
     调用 `ListenerUI(true)` 并复现 `ListenersWidget.cpp` 的类型检查；
   - 若环境不能执行客户端测试，至少完成上述源码级 allowlist、返回结构和工作案例对照，
     并将“AX runtime 未验证”明确交给 compile-test，不得声称 UI 已通过。

## 验收检查

- Create Listener 对话框不会因脚本 error 或错误返回类型跳过该 listener。
- UI container 序列化后的键与 `TransportConfig` 匹配。
- 创建模式只要求最小人工 auth 和确实不可派生 selector。
- co-issued 必需 auth 字段完整保留。
- 编辑/profile 恢复依赖 framework `container.fromJson`，不会调用不存在的解析 API。
- 没有硬编码凭据，也没有未经证明存在的 AX/form API。

## 常见错误

- 使用 `ax.password_input`、`ax.number_input`、`ax.parse_listener_config` 等不存在的 API。
- 使用 `ax.form()` 创建另一套虚构 form abstraction。
- 返回 JSON 字符串或普通 map，而不是 panel/container wrapper。
- 创建 panel/container 但遗漏 `panel.setLayout(...)` 或 `container.put(...)`。
- UI 键使用驼峰命名，而 Go 使用蛇形命名标签。
- 省略状态机所需的 auth 字段。
- 添加了 `TransportConfig` 中不存在的字段。
- 把可派生资源 ID 或短期 access token 暴露成必填控件。
- 只通过 Go/C++ 编译和 mock e2e 就宣称 AX UI 可用；这些测试不会自动执行客户端脚本。
