from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .adapters import AdapterContext, REQUIRED_TEST_POINTS, load_adapter
from .workspace import (
    LISTENER_NAME_PATTERN,
    WorkspaceError,
    test_layer_root_from_here,
    validate_protocol,
)


FREEZE_FILE = "adapter_freeze.json"
FREEZE_SCHEMA_VERSION = 7
REQUIRED_STRICT_AUDITS = {
    "authentication_closure",
    "api_contract_closure",
    "visibility_consistency",
    "pagination_contract",
    "ack_durability",
    "capacity_continuity",
    "identity_isolation",
    "restart_cleanup",
    "artifact_consistency",
}
CONDITIONAL_TEST_AUDITS = {
    "visibility_consistency",
    "pagination_contract",
    "restart_cleanup",
    "capacity_continuity",
}


def _validate_capacity_selection(
    api_info: dict[str, Any],
    platform_contract: dict[str, Any],
) -> tuple[list[str], bool]:
    errors: list[str] = []
    carrier_contract = api_info.get("carrier_contract")
    selection = (
        carrier_contract.get("capacity_selection")
        if isinstance(carrier_contract, dict)
        else None
    )
    if not isinstance(selection, dict):
        return ["api_info.json carrier_contract.capacity_selection must be an object"], False
    minimum = selection.get("minimum_safe_raw_bytes")
    selected_safe = selection.get("selected_safe_raw_payload_bytes")
    selected_binding = selection.get("selected_payload_binding")
    candidates = selection.get("candidates")
    if minimum != 10240:
        errors.append("capacity_selection.minimum_safe_raw_bytes must equal 10240")
    if not isinstance(selected_safe, int) or selected_safe < 10240:
        errors.append("capacity_selection.selected_safe_raw_payload_bytes must be >= 10240")
    if not isinstance(selected_binding, dict) or not selected_binding:
        errors.append("capacity_selection.selected_payload_binding must be a non-empty object")
    if not isinstance(candidates, list) or not candidates:
        errors.append("capacity_selection.candidates must be a non-empty array")
        candidates = []

    eligible: list[dict[str, Any]] = []
    selected_candidates: list[dict[str, Any]] = []
    for candidate in candidates:
        if not isinstance(candidate, dict):
            errors.append("capacity_selection candidates must be objects")
            continue
        safe = candidate.get("safe_raw_payload_bytes")
        binding = candidate.get("payload_binding")
        if candidate.get("hard_gates_passed") is True and isinstance(safe, int):
            eligible.append(candidate)
        if binding == selected_binding:
            selected_candidates.append(candidate)
    if len(selected_candidates) != 1:
        errors.append("selected_payload_binding must match exactly one capacity candidate")
    elif (
        selected_candidates[0].get("hard_gates_passed") is not True
        or selected_candidates[0].get("safe_raw_payload_bytes") != selected_safe
    ):
        errors.append("selected capacity candidate must pass hard gates and match selected_safe")

    eligible_safe = [
        candidate["safe_raw_payload_bytes"]
        for candidate in eligible
        if candidate["safe_raw_payload_bytes"] >= 10240
    ]
    if eligible_safe and selected_safe != max(eligible_safe):
        errors.append("selected capacity must be the maximum hard-gate-passing safe capacity")

    expected_adapter_binding = {
        "selected_payload_binding": selected_binding,
        "minimum_safe_raw_bytes": minimum,
        "selected_safe_raw_payload_bytes": selected_safe,
    }
    if platform_contract.get("carrier_binding") != expected_adapter_binding:
        errors.append(
            "PLATFORM_CONTRACT.carrier_binding must exactly match api_info capacity selection"
        )

    secondary_valid = False
    if selection.get("evidence_status") == "secondary_test_required" and len(selected_candidates) == 1:
        selected = selected_candidates[0]
        evidence = selected.get("evidence")
        lower_bound = selected.get("lower_bound_bytes")
        secondary_valid = (
            isinstance(lower_bound, int)
            and lower_bound >= 10240
            and isinstance(evidence, list)
            and any(
                isinstance(item, dict)
                and item.get("evidence_type") == "secondary_lower_bound"
                and isinstance(item.get("url"), str)
                and bool(item["url"])
                for item in evidence
            )
        )
        if not secondary_valid:
            errors.append(
                "secondary_test_required capacity needs a >=10240 lower bound and URL evidence"
            )
    return errors, secondary_valid


def _validate_temporal_contract(
    api_info: dict[str, Any],
    platform_contract: dict[str, Any],
    test_variants: dict[str, Any],
) -> list[str]:
    errors: list[str] = []
    contract = api_info.get("temporal_contract")
    if not isinstance(contract, dict):
        return ["api_info.json temporal_contract must be an object"]
    if platform_contract.get("temporal_contract") != contract:
        errors.append(
            "PLATFORM_CONTRACT.temporal_contract must exactly match api_info temporal_contract"
        )
    status = contract.get("status")
    fields = contract.get("fields")
    conversions = contract.get("conversions")
    relations = contract.get("relations")
    cases = contract.get("oracle_cases")
    arrays = (fields, conversions, relations, cases)
    if not all(isinstance(value, list) for value in arrays):
        errors.append("temporal_contract fields/conversions/relations/oracle_cases must be arrays")
        return errors
    if status == "not_applicable":
        if not isinstance(contract.get("reason"), str) or not contract["reason"].strip():
            errors.append("not_applicable temporal_contract requires a reason")
        if any(arrays):
            errors.append("not_applicable temporal_contract arrays must be empty")
        return errors
    if status != "required" or not fields or not cases:
        errors.append("required temporal_contract needs non-empty fields and oracle_cases")
        return errors

    selected = api_info.get("selected_apis")
    selected_keys = set(selected) if isinstance(selected, dict) else set()
    field_ids: set[str] = set()
    epoch_units = {"seconds", "milliseconds", "microseconds", "nanoseconds"}
    for field in fields:
        if not isinstance(field, dict):
            errors.append("temporal_contract fields must be objects")
            continue
        field_id = field.get("id")
        if not isinstance(field_id, str) or not field_id or field_id in field_ids:
            errors.append("temporal_contract field ids must be unique non-empty strings")
        else:
            field_ids.add(field_id)
        if field.get("operation_key") not in selected_keys:
            errors.append("temporal_contract field operation_key must reference selected_apis")
        if field.get("representation") == "unix_epoch" and field.get("unit") not in epoch_units:
            errors.append("Unix temporal fields must declare an exact epoch unit")
        for key in ("path", "location", "representation", "unit", "timezone", "source"):
            if not isinstance(field.get(key), str) or not field[key]:
                errors.append(f"temporal_contract field {key} must be non-empty")

    for collection, keys in (
        (conversions, ("operation_key", "source_field", "target_field", "formula", "rounding", "overflow")),
        (relations, ("operation_key", "left_field", "operator", "right_field", "normalization", "on_violation")),
    ):
        for entry in collection:
            if not isinstance(entry, dict) or any(
                not isinstance(entry.get(key), str) or not entry[key] for key in keys
            ):
                errors.append("temporal conversions/relations must contain complete string fields")
                continue
            if entry["operation_key"] not in selected_keys:
                errors.append("temporal conversion/relation operation_key must reference selected_apis")
            for key in ("source_field", "target_field", "left_field", "right_field"):
                if key in entry and entry[key] not in field_ids:
                    errors.append(f"temporal {key} must reference a declared field id")

    case_kinds: set[str] = set()
    for case in cases:
        if not isinstance(case, dict):
            errors.append("temporal oracle_cases must be objects")
            continue
        kind = case.get("kind")
        if isinstance(kind, str):
            case_kinds.add(kind)
        operation = case.get("operation_key")
        variant = case.get("variant")
        check = case.get("check")
        if operation not in selected_keys:
            errors.append("temporal oracle case operation_key must reference selected_apis")
        spec = test_variants.get(variant) if isinstance(variant, str) else None
        checks = spec.get("checks") if isinstance(spec, dict) else None
        if not isinstance(checks, list) or check not in checks:
            errors.append("temporal oracle case must map to a declared variant/check")
        for key in ("name", "kind", "variant", "check", "input", "expected"):
            if not isinstance(case.get(key), str) or not case[key]:
                errors.append(f"temporal oracle case {key} must be non-empty")
    if conversions and "unit_conversion" not in case_kinds:
        errors.append("temporal conversions require a unit_conversion oracle case")
    if relations and not {"valid_boundary", "reversed_range"}.issubset(case_kinds):
        errors.append("temporal relations require valid_boundary and reversed_range oracle cases")
    return errors


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _field_names(values: Any) -> set[str]:
    names: set[str] = set()
    if not isinstance(values, list):
        return names
    for value in values:
        if isinstance(value, str) and value:
            names.add(value)
        elif isinstance(value, dict):
            for key in ("field", "name", "key"):
                if isinstance(value.get(key), str) and value[key]:
                    names.add(value[key])
                    break
    return names


def _load_api_info(run_dir: Path) -> tuple[Path, dict[str, Any]]:
    path = run_dir / "api_info.json"
    if not path.exists():
        raise WorkspaceError(f"adapter audit input is missing: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise WorkspaceError(f"cannot read adapter audit contract {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise WorkspaceError(f"{path} must contain a JSON object")
    if data.get("schema_version") != "1.5":
        raise WorkspaceError(f"{path} must use API2Channel api_info schema 1.5")
    if not isinstance(data.get("protocol"), str) or not data["protocol"]:
        raise WorkspaceError(f"{path} must define a non-empty top-level protocol")
    validate_protocol(data["protocol"])
    if not isinstance(data.get("listener_name"), str) or not LISTENER_NAME_PATTERN.fullmatch(
        data["listener_name"]
    ):
        raise WorkspaceError(f"{path} listener_name must match ^Beacon[A-Za-z0-9]+$")
    feasibility = data.get("feasibility")
    if (
        not isinstance(feasibility, dict)
        or feasibility.get("feasible") is not True
        or feasibility.get("tier") not in {"proven_feasible", "test_required_feasible"}
    ):
        raise WorkspaceError(f"{path} must contain a published feasible model")
    if not isinstance(data.get("mock_contract"), dict):
        raise WorkspaceError(f"{path} must define mock_contract before adapter audit/freeze")
    return path, data


def _resolve_adapter_source(
    run_dir: Path,
    protocol: str,
    adapter_ref: str | Path | None,
) -> Path:
    candidates: list[Path] = []
    if adapter_ref:
        candidate = Path(str(adapter_ref))
        if not candidate.exists():
            raise WorkspaceError(
                "adapter freeze requires a filesystem-backed adapter; "
                f"module import references are not freezeable: {adapter_ref}"
            )
        candidates.append(candidate)
    else:
        candidates.extend([run_dir / "test_adapter.py", run_dir / "mock_adapter.py"])
        shared_root = test_layer_root_from_here() / "adapters"
        candidates.extend(
            [
                shared_root / f"{protocol}.py",
                shared_root / (protocol.replace("-", "_") + ".py"),
            ]
        )

    source = next((path.resolve() for path in candidates if path.exists()), None)
    if source is None:
        raise WorkspaceError(
            "no adapter is available for independent audit. Create runs/<job>/test_adapter.py "
            "from api_info.json and communication_model.md before code testing."
        )

    generated_root = (run_dir / "generated").resolve()
    try:
        source.relative_to(generated_root)
    except ValueError:
        pass
    else:
        raise WorkspaceError(
            "adapter must not live under generated/: adapter audit/freeze and generated-code "
            "repair must remain separate"
        )
    return source


def _source_label(run_dir: Path, source: Path) -> str:
    try:
        return source.relative_to(run_dir).as_posix()
    except ValueError:
        return str(source)


def audit_adapter(
    run_dir: Path,
    adapter_ref: str | Path | None = None,
    mock_base_url: str = "http://127.0.0.1:18080",
) -> dict[str, Any]:
    run_dir = run_dir.resolve()
    api_path, api_info = _load_api_info(run_dir)
    model_path = run_dir / "communication_model.md"
    if not model_path.exists():
        raise WorkspaceError(f"adapter audit input is missing: {model_path}")

    protocol = str(api_info["protocol"])
    source = _resolve_adapter_source(run_dir, protocol, adapter_ref)
    adapter = load_adapter(
        run_dir=run_dir,
        protocol=protocol,
        adapter_ref=source,
        mock_base_url=mock_base_url,
    )
    ctx = AdapterContext(run_dir, protocol, mock_base_url)
    config = adapter.default_listener_config(ctx)
    platform_contract = adapter.platform_contract()
    test_variants = adapter.test_variants()
    variants = adapter.variants()
    for variant in variants:
        variant_ctx = AdapterContext(run_dir, protocol, mock_base_url, variant)
        json.dumps(adapter.build_platform_state(variant_ctx), default=str)

    credential_model = api_info.get("credential_model")
    if not isinstance(credential_model, dict):
        raise WorkspaceError("api_info.json credential_model must be an object")
    operator_fields = _field_names(credential_model.get("operator_supplied_fields"))
    credential_fields = _field_names(credential_model.get("credential_fields"))
    derived_fields = _field_names(credential_model.get("runtime_derived_fields"))
    config_fields = set(config)
    mock_contract = api_info.get("mock_contract", {})
    allowed_runtime_fields = _field_names(
        mock_contract.get("allowed_listener_config_fields")
        if isinstance(mock_contract, dict)
        else []
    )
    selected_apis = api_info.get("selected_apis")
    selected_operation_keys = set(selected_apis) if isinstance(selected_apis, dict) else set()
    covered_operation_keys = set(platform_contract["operation_keys"])
    required_obligations: set[str] = set()
    errors: list[str] = []
    capacity_errors, secondary_capacity_valid = _validate_capacity_selection(
        api_info, platform_contract
    )
    errors.extend(capacity_errors)
    errors.extend(_validate_temporal_contract(api_info, platform_contract, test_variants))
    feasibility = api_info.get("feasibility", {})
    audits = feasibility.get("strict_audits", {}) if isinstance(feasibility, dict) else {}
    tier = feasibility.get("tier") if isinstance(feasibility, dict) else None
    def audit_complete(name: str) -> bool:
        audit = audits.get(name) if isinstance(audits, dict) else None
        if not isinstance(audit, dict):
            return False
        if audit.get("status") == "matched":
            return audit.get("unknowns") == []
        if (
            name in CONDITIONAL_TEST_AUDITS
            and tier == "test_required_feasible"
            and audit.get("status") == "test_required"
        ):
            if name == "capacity_continuity" and not secondary_capacity_valid:
                return False
            return (
                isinstance(audit.get("unknowns"), list)
                and bool(audit["unknowns"])
                and isinstance(audit.get("bounded_mitigations"), list)
                and bool(audit["bounded_mitigations"])
                and isinstance(audit.get("test_obligations"), list)
                and bool(audit["test_obligations"])
            )
        return False

    if (
        not isinstance(audits, dict)
        or not REQUIRED_STRICT_AUDITS.issubset(audits)
        or any(not audit_complete(name) for name in REQUIRED_STRICT_AUDITS)
    ):
        errors.append("api_info.json strict feasibility audits are incomplete")
    if isinstance(audits, dict):
        for audit in audits.values():
            if not isinstance(audit, dict) or audit.get("status") != "test_required":
                continue
            obligations = audit.get("test_obligations", [])
            if isinstance(obligations, list):
                required_obligations.update(
                    item for item in obligations if isinstance(item, str) and item
                )
    obligation_map = platform_contract["test_obligation_map"]

    errors.extend(adapter.audit_contract())
    errors.extend(adapter.audit_runtime_evaluator(ctx))
    missing_operator = sorted(operator_fields - config_fields)
    leaked_derived = sorted(derived_fields & config_fields)
    unauthorized_config = sorted(
        config_fields - operator_fields - allowed_runtime_fields
    )
    if missing_operator:
        errors.append("default_listener_config is missing operator fields: " + ", ".join(missing_operator))
    if leaked_derived:
        errors.append("default_listener_config leaks runtime-derived fields: " + ", ".join(leaked_derived))
    if unauthorized_config:
        errors.append(
            "default_listener_config contains fields outside operator inputs and "
            "mock_contract.allowed_listener_config_fields: "
            + ", ".join(unauthorized_config)
        )
    if not credential_fields.issubset(operator_fields):
        errors.append(
            "credential_model.credential_fields must be a subset of operator_supplied_fields: "
            + ", ".join(sorted(credential_fields - operator_fields))
        )
    if not selected_operation_keys:
        errors.append("api_info.json selected_apis must be a non-empty object")
    if covered_operation_keys != selected_operation_keys:
        errors.append(
            "PLATFORM_CONTRACT.operation_keys must exactly cover selected_apis; "
            f"missing={sorted(selected_operation_keys - covered_operation_keys)!r}, "
            f"extra={sorted(covered_operation_keys - selected_operation_keys)!r}"
        )
    if set(obligation_map) != required_obligations:
        errors.append(
            "PLATFORM_CONTRACT.test_obligation_map must exactly cover test_required obligations; "
            f"missing={sorted(required_obligations - set(obligation_map))!r}, "
            f"extra={sorted(set(obligation_map) - required_obligations)!r}"
        )
    for obligation, binding in obligation_map.items():
        variant = binding["variant"]
        spec = test_variants[variant]
        if not spec["applicable"]:
            errors.append(
                f"test obligation {obligation!r} maps to non-applicable variant {variant!r}"
            )
        unknown_checks = sorted(set(binding["checks"]) - set(spec["checks"]))
        if unknown_checks:
            errors.append(
                f"test obligation {obligation!r} references undeclared checks: "
                + ", ".join(unknown_checks)
            )
    if list(test_variants) != list(REQUIRED_TEST_POINTS):
        errors.append("adapter test-point ordering is invalid")
    for variant, spec in test_variants.items():
        declared_faults = set(spec["faults"])
        planned_faults = {
            entry["fault"] for entry in platform_contract["fault_plan"][variant]
        }
        if declared_faults != planned_faults:
            errors.append(
                f"fault_plan[{variant!r}] must exactly cover TEST_VARIANTS faults; "
                f"missing={sorted(declared_faults - planned_faults)!r}, "
                f"extra={sorted(planned_faults - declared_faults)!r}"
            )
    if errors:
        raise WorkspaceError("adapter audit failed: " + "; ".join(errors))

    return {
        "protocol": protocol,
        "adapter_source": source,
        "adapter_source_label": _source_label(run_dir, source),
        "adapter_sha256": _sha256(source),
        "api_info_path": api_path,
        "api_info_sha256": _sha256(api_path),
        "communication_model_path": model_path,
        "communication_model_sha256": _sha256(model_path),
        "operator_fields": sorted(operator_fields),
        "runtime_derived_fields": sorted(derived_fields),
        "allowed_runtime_config_fields": sorted(allowed_runtime_fields),
        "listener_config_fields": sorted(config_fields),
        "variants": variants,
        "test_variants": test_variants,
        "platform_contract": platform_contract,
        "endpoint_injection_mode": "compile_time_loopback_http",
        "adapter_contract_audit": "pass",
        "runtime_evaluator_audit": "pass",
    }


def _validated_repair_evidence(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise WorkspaceError("oracle repair evidence must be a JSON object")
    required_text = (
        "repair_id",
        "trigger",
        "adapter_defect",
        "contract_evidence",
        "executable_evidence",
        "why_not_generated_code",
        "before",
        "after",
        "revalidation_plan",
    )
    missing = [
        name for name in required_text
        if not isinstance(value.get(name), str) or not value[name].strip()
    ]
    if missing:
        raise WorkspaceError(
            "oracle repair evidence has missing/empty text fields: " + ", ".join(missing)
        )
    if value.get("assertion_strength") not in {"preserved", "strengthened"}:
        raise WorkspaceError(
            "oracle repair evidence assertion_strength must be preserved or strengthened"
        )
    if value.get("generated_behavior_used_as_expected_answer") is not False:
        raise WorkspaceError(
            "oracle repair evidence must state generated_behavior_used_as_expected_answer=false"
        )
    checks = value.get("affected_checks")
    if not isinstance(checks, list) or not checks or not all(
        isinstance(item, str) and item.strip() for item in checks
    ):
        raise WorkspaceError("oracle repair evidence affected_checks must be a non-empty string array")
    return {
        **value,
        "repair_id": value["repair_id"].strip(),
        "affected_checks": [item.strip() for item in checks],
    }


def freeze_adapter(
    run_dir: Path,
    audit_note: str,
    adapter_ref: str | Path | None = None,
    replace_existing: bool = False,
    repair_evidence: dict[str, Any] | None = None,
    mock_base_url: str = "http://127.0.0.1:18080",
) -> dict[str, Any]:
    run_dir = run_dir.resolve()
    note = audit_note.strip()
    if not note:
        raise WorkspaceError(
            "adapter freeze requires a non-empty audit note identifying the independent "
            "contract evidence used; e2e success is not valid evidence"
        )

    manifest_path = run_dir / FREEZE_FILE
    existing: dict[str, Any] | None = None
    existing_manifest_sha256 = ""
    if manifest_path.exists():
        try:
            loaded = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise WorkspaceError(
                f"{manifest_path} is unreadable; return to adapter audit before replacing it"
            ) from exc
        if not isinstance(loaded, dict):
            raise WorkspaceError(f"{manifest_path} must contain a JSON object")
        existing = loaded
        existing_manifest_sha256 = _sha256(manifest_path)

    audit = audit_adapter(run_dir, adapter_ref, mock_base_url)
    repair_history = list(existing.get("oracle_repair_history", [])) if existing else []
    if replace_existing:
        if existing is None:
            raise WorkspaceError("--replace-existing requires an existing adapter freeze")
        evidence = _validated_repair_evidence(repair_evidence)
        repair_history.append({
            **evidence,
            "recorded_at_utc": datetime.now(timezone.utc).isoformat(),
            "previous_freeze_sha256": existing_manifest_sha256,
            "previous_adapter_sha256": existing.get("adapter", {}).get("sha256", ""),
            "new_adapter_sha256": audit["adapter_sha256"],
            "contract_inputs_unchanged": (
                isinstance(existing.get("contract_inputs"), dict)
                and existing["contract_inputs"].get("api_info.json")
                == audit["api_info_sha256"]
                and existing["contract_inputs"].get("communication_model.md")
                == audit["communication_model_sha256"]
            ),
        })
    elif repair_evidence is not None:
        raise WorkspaceError("oracle repair evidence is only valid with --replace-existing")

    manifest = {
        "schema_version": FREEZE_SCHEMA_VERSION,
        "status": "frozen",
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "protocol": audit["protocol"],
        "adapter": {
            "source": audit["adapter_source_label"],
            "sha256": audit["adapter_sha256"],
        },
        "contract_inputs": {
            "api_info.json": audit["api_info_sha256"],
            "communication_model.md": audit["communication_model_sha256"],
        },
        "oracle_repair_history": repair_history,
        "audit": {
            "note": note,
            "generated_code_used_as_oracle": False,
            "operator_fields": audit["operator_fields"],
            "runtime_derived_fields": audit["runtime_derived_fields"],
            "allowed_runtime_config_fields": audit["allowed_runtime_config_fields"],
            "listener_config_fields": audit["listener_config_fields"],
            "variants": audit["variants"],
            "test_variants": audit["test_variants"],
            "platform_contract": audit["platform_contract"],
            "endpoint_injection_mode": audit["endpoint_injection_mode"],
            "adapter_contract_audit": audit["adapter_contract_audit"],
            "runtime_evaluator_audit": audit["runtime_evaluator_audit"],
        },
    }

    if existing is not None and not replace_existing:
        comparable_existing = dict(existing)
        comparable_existing.pop("created_at_utc", None)
        comparable_new = dict(manifest)
        comparable_new.pop("created_at_utc", None)
        if comparable_existing != comparable_new:
            raise WorkspaceError(
                "adapter or contract inputs differ from the existing freeze. Do not re-freeze "
                "during generated-code repair; return to the independent adapter audit phase "
                "and use --replace-existing only after contract-backed review."
            )
        return verify_adapter_freeze(run_dir, adapter_ref, mock_base_url)

    temporary = manifest_path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    temporary.replace(manifest_path)
    invalidated_report = run_dir / "compile_report.json"
    if replace_existing and invalidated_report.exists():
        invalidated_report.unlink()
    result = verify_adapter_freeze(run_dir, adapter_ref, mock_base_url)
    result["replaced_existing"] = replace_existing
    result["invalidated_compile_report"] = (
        str(invalidated_report) if replace_existing else ""
    )
    return result


def verify_adapter_freeze(
    run_dir: Path,
    adapter_ref: str | Path | None = None,
    mock_base_url: str = "http://127.0.0.1:18080",
) -> dict[str, Any]:
    run_dir = run_dir.resolve()
    manifest_path = run_dir / FREEZE_FILE
    if not manifest_path.exists():
        raise WorkspaceError(
            f"adapter is not frozen: {manifest_path} is missing. Complete independent adapter "
            "generation/audit, then run the adapter-freeze command before any generated-code test."
        )
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise WorkspaceError(f"adapter freeze manifest is invalid: {manifest_path}: {exc}") from exc
    if not isinstance(manifest, dict):
        raise WorkspaceError(f"adapter freeze manifest must be a JSON object: {manifest_path}")
    if manifest.get("schema_version") != FREEZE_SCHEMA_VERSION or manifest.get("status") != "frozen":
        raise WorkspaceError(f"unsupported or inactive adapter freeze manifest: {manifest_path}")
    audit_claim = manifest.get("audit")
    if not isinstance(audit_claim, dict) or audit_claim.get("generated_code_used_as_oracle") is not False:
        raise WorkspaceError("adapter freeze lacks the required independent-oracle audit claim")
    repair_history = manifest.get("oracle_repair_history")
    if not isinstance(repair_history, list):
        raise WorkspaceError("adapter freeze oracle_repair_history must be an array")
    for index, record in enumerate(repair_history):
        _validated_repair_evidence(record)
        if record.get("contract_inputs_unchanged") is not True:
            raise WorkspaceError(
                f"oracle repair history item {index} did not preserve the two contract inputs"
            )
        for hash_name in (
            "previous_freeze_sha256",
            "previous_adapter_sha256",
            "new_adapter_sha256",
        ):
            value = record.get(hash_name)
            if not isinstance(value, str) or len(value) != 64:
                raise WorkspaceError(
                    f"oracle repair history item {index} has invalid {hash_name}"
                )

    current = audit_adapter(run_dir, adapter_ref, mock_base_url)
    expected_adapter = manifest.get("adapter", {})
    expected_contracts = manifest.get("contract_inputs", {})
    mismatches: list[str] = []
    if manifest.get("protocol") != current["protocol"]:
        mismatches.append("protocol")
    if not isinstance(expected_adapter, dict):
        mismatches.append("adapter manifest")
    else:
        if expected_adapter.get("source") != current["adapter_source_label"]:
            mismatches.append("adapter source")
        if expected_adapter.get("sha256") != current["adapter_sha256"]:
            mismatches.append("adapter content")
    if not isinstance(expected_contracts, dict):
        mismatches.append("contract manifest")
    else:
        if expected_contracts.get("api_info.json") != current["api_info_sha256"]:
            mismatches.append("api_info.json")
        if expected_contracts.get("communication_model.md") != current["communication_model_sha256"]:
            mismatches.append("communication_model.md")
    if mismatches:
        raise WorkspaceError(
            "adapter freeze verification failed; code testing is blocked because these frozen "
            "inputs changed: "
            + ", ".join(mismatches)
            + ". Do not adjust them to fit generated-code failures. Return to independent adapter "
            "audit, establish contract evidence, and explicitly replace the freeze."
        )

    return {
        "ok": True,
        "status": "frozen",
        "manifest": str(manifest_path),
        "manifest_sha256": _sha256(manifest_path),
        "adapter": str(current["adapter_source"]),
        "adapter_sha256": current["adapter_sha256"],
        "protocol": current["protocol"],
        "variants": current["variants"],
        "temporal_contract": {
            "status": current["platform_contract"]["temporal_contract"].get("status"),
            "field_count": len(current["platform_contract"]["temporal_contract"].get("fields", [])),
            "conversion_count": len(current["platform_contract"]["temporal_contract"].get("conversions", [])),
            "relation_count": len(current["platform_contract"]["temporal_contract"].get("relations", [])),
            "oracle_cases": [
                item.get("name")
                for item in current["platform_contract"]["temporal_contract"].get("oracle_cases", [])
                if isinstance(item, dict)
            ],
            "adapter_contract_audit": current["adapter_contract_audit"],
        },
        "oracle_repair_history": manifest.get("oracle_repair_history", []),
    }
