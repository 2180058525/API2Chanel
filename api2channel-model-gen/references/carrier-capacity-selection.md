# Carrier 容量发现与选择

## 1. 硬门禁

`MIN_SAFE_RAW_CARRIER_BYTES = 10240`。

这里的容量是**单个 Carrier 在扣除 Envelope、序列化、编码和安全余量后可承载的原始 payload 字节数**，不是字段字符数、HTTP request 总大小或整个逻辑消息大小。任何候选的 `safe_raw_payload_bytes < 10240` 都不可发布；若没有候选达到下限，则平台在当前 API/权限/资源模型下不可行，禁止为了得到可运行结果选择小字段。

本规则不要求生成代码同时实现两种承载方式。Model-Gen 必须枚举和比较可用 payload surface，最终只发布一个选中的 Carrier binding；Code-Gen 必须忠实实现该 binding。

## 2. 候选 payload surface

必须检查所有可写且可经有界读取恢复的 surface，包括：

- JSON/text 内容字段；
- metadata、property、description 等小字段；
- 文件正文、raw/media body、multipart attachment；
- blob/object content；
- resumable/session upload 最终形成的对象正文。

列表接口只需返回稳定 Carrier ID 和候选分类所需的 routing metadata。载荷可以由随后一次有界 direct-get/download 取得；不得要求 payload 本身 list-visible，也不得因为 raw body 不在 JSON schema 中就漏掉它。request 与 response body 使用 `$request.media_body`、`$response.media_body` 或同等明确的真实绑定表示。

## 3. 容量证据等级

容量事实按以下等级记录，并保留直接 URL、访问日期、适用 API/operation 和单位：

1. `official_exact_limit`：官方明确最大值；
2. `official_lower_bound`：官方没有给上限，但官方用例、上传协议或产品约束证明至少支持某个大小；
3. `empirical_probe`：对目标 API 做过有界、可清理、hash round-trip 的实测；
4. `secondary_lower_bound`：可信非官方文档、SDK issue、社区实测或供应商支持答复给出的可复核下界。

非官方资料具有参考价值，但只能补充容量候选和下界，不能覆盖官方 endpoint、schema、权限或认证事实。若资料证明单文件成功支持 100 MiB，即使没有明确“最大 100 MiB”，也必须记录 `lower_bound_bytes >= 104857600`，不能把容量写成 unknown 或退回 90 字节字段。KB/MB 等产品标称的十进制/二进制换算若不影响下界超过 10240 raw bytes，不得单独造成 blocker；记录保守下界和 probe 义务即可。不得把下界误写成精确上限。

只有 secondary evidence 时允许进入 `test_required_feasible`，但必须附带真实平台容量验证义务；不得声称 `proven_feasible`。

## 4. 安全容量计算

每个候选至少记录：

- `payload_binding`、create/write、list/discover、direct-get/download operation；
- `evidence[]`、`lower_bound_bytes`、可选 `exact_limit_bytes`；
- Envelope/serializer/encoding overhead；
- HTTP client、stream、parser、内存与产品配置上限；
- `safe_raw_payload_bytes`、`objects_per_mib`、`api_calls_per_mib`；
- rejection reason 或选择理由。

`payload_binding` 必须是机器可读对象，至少包含唯一 `binding_id`、`write_surface`、`read_surface`、`discovery_surface`、`content_type` 和 `encoding`。request/response 路径不同但属于同一正文 transport 时仍放在同一个 binding 内；不能只写“file body”自然语言。

`safe_raw_payload_bytes` 必须取已证明容量边界与所有运行时硬上限的最小值，再扣除最坏情况 overhead 和安全余量。raw/media body 的正文若采用流式读取，不得套用 JSON parser 或 Base64-in-JSON 的上限；metadata JSON 仍单独受其 parser 限制。禁止无依据地把安全容量缩到很小的固定值。

在认证、权限、隔离、稳定 ID、分页、ACK、恢复与 cleanup 等硬条件均满足后，按以下顺序选择：

1. `safe_raw_payload_bytes` 最大；
2. 每 MiB Carrier 对象数和 API 调用数更少；
3. 速率限制、最终一致性窗口、读写可靠性和清理成本更优。

容量不是压倒安全性的理由，但满足硬条件后必须“越大越好”；不得以字段更少、代码更简单或 list 直接带 payload 为理由选择更小候选。

## 5. 容量未知时的有界探测

有真实凭证且不会造成不可接受副作用时，从 10 KiB 开始按指数级探测（例如 10 KiB、64 KiB、256 KiB、1 MiB、8 MiB、64 MiB），出现失败边界后可做有界二分。每次探测必须记录 create/upload、返回 stable ID、direct get/download、字节数与 SHA-256、状态码、错误类型和 cleanup 结果，并遵守配额和速率限制。

没有凭证或用户未授权真实平台写入时，不得伪造探测结果；使用已有下界选择候选并生成明确的 `unknown → bounded probe → round-trip hash → cleanup → pass condition` 义务。

## 6. 发布契约

`api_info.json.carrier_contract.capacity_selection` 至少包含：

```json
{
  "minimum_safe_raw_bytes": 10240,
  "candidates": [
    {
      "payload_binding": {
        "binding_id": "raw_media_body",
        "write_surface": "$request.media_body",
        "read_surface": "$response.media_body",
        "discovery_surface": "items[].id+items[].appProperties.route",
        "content_type": "application/octet-stream",
        "encoding": "raw"
      },
      "hard_gates_passed": true,
      "safe_raw_payload_bytes": 10485760,
      "evidence": []
    }
  ],
  "selected_payload_binding": {
    "binding_id": "raw_media_body",
    "write_surface": "$request.media_body",
    "read_surface": "$response.media_body",
    "discovery_surface": "items[].id+items[].appProperties.route",
    "content_type": "application/octet-stream",
    "encoding": "raw"
  },
  "selected_safe_raw_payload_bytes": 0,
  "selection_rule": "hard_gates_then_max_safe_raw_capacity",
  "evidence_status": "official_exact|official_lower_bound|empirical|secondary_test_required"
}
```

`selected_safe_raw_payload_bytes` 必须不少于 10240，并与 `communication_model.md`、Code-Gen 的 `CHUNK_RAW_SIZE` 上限推导及 Mocking 边界用例一致。候选、计算或证据缺失时 Gate M 失败。

选中的 binding 必须逐字段等于 `candidates[].payload_binding` 中一个 `hard_gates_passed=true` 的候选；`selected_safe_raw_payload_bytes` 必须等于该候选容量，并等于所有通过硬门禁候选中的最大 `safe_raw_payload_bytes`。
