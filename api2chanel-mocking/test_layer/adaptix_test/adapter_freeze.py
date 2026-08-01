from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .adapters import AdapterContext, REQUIRED_TEST_POINTS, load_adapter
from .workspace import WorkspaceError, test_layer_root_from_here


FREEZE_FILE = "adapter_freeze.json"
FREEZE_SCHEMA_VERSION = 5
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
}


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
    if data.get("schema_version") != "1.4":
        raise WorkspaceError(f"{path} must use API2Chanel api_info schema 1.4")
    if not isinstance(data.get("protocol"), str) or not data["protocol"]:
        raise WorkspaceError(f"{path} must define a non-empty top-level protocol")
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


def _load_api_match(run_dir: Path) -> tuple[Path, dict[str, Any]]:
    path = run_dir / "api_match.json"
    if not path.exists():
        raise WorkspaceError(f"adapter audit input is missing: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise WorkspaceError(f"cannot read match contract {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise WorkspaceError(f"{path} must contain a JSON object")
    if data.get("schema_version") != "2.1":
        raise WorkspaceError(f"{path} must use API2Chanel api_match schema 2.1")
    if not isinstance(data.get("resource_inventory"), list) or not isinstance(
        data.get("relations"), list
    ):
        raise WorkspaceError(f"{path} must contain the complete resource graph")
    topology_match = data.get("topology_match")
    if (
        not isinstance(topology_match, dict)
        or not isinstance(topology_match.get("topology"), str)
        or not topology_match["topology"]
        or not isinstance(topology_match.get("candidate_mappings"), list)
        or not topology_match["candidate_mappings"]
        or topology_match.get("blockers") != []
        or topology_match.get("generated_by") != "deterministic_topology_matcher"
    ):
        raise WorkspaceError(f"{path} must contain a successful deterministic topology match")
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
            "from api_match.json, api_info.json, and communication_model.md before code testing."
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
    match_path, api_match = _load_api_match(run_dir)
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
    if errors:
        raise WorkspaceError("adapter audit failed: " + "; ".join(errors))

    return {
        "protocol": protocol,
        "selected_topology": api_match["topology_match"]["topology"],
        "api_match_path": match_path,
        "api_match_sha256": _sha256(match_path),
        "adapter_source": source,
        "adapter_source_label": _source_label(run_dir, source),
        "adapter_sha256": _sha256(source),
        "api_info_path": api_path,
        "api_info_sha256": _sha256(api_path),
        "communication_model_path": model_path,
        "communication_model_sha256": _sha256(model_path),
        "auth_setup_path": run_dir / "auth_setup.md",
        "auth_setup_sha256": _sha256(run_dir / "auth_setup.md")
        if (run_dir / "auth_setup.md").exists()
        else "",
        "operator_fields": sorted(operator_fields),
        "runtime_derived_fields": sorted(derived_fields),
        "allowed_runtime_config_fields": sorted(allowed_runtime_fields),
        "listener_config_fields": sorted(config_fields),
        "variants": variants,
        "test_variants": test_variants,
        "platform_contract": platform_contract,
        "endpoint_injection_mode": "compile_time_loopback_http",
        "adapter_contract_audit": "pass",
    }


def freeze_adapter(
    run_dir: Path,
    audit_note: str,
    adapter_ref: str | Path | None = None,
    replace_existing: bool = False,
    mock_base_url: str = "http://127.0.0.1:18080",
) -> dict[str, Any]:
    run_dir = run_dir.resolve()
    note = audit_note.strip()
    if not note:
        raise WorkspaceError(
            "adapter freeze requires a non-empty audit note identifying the independent "
            "contract evidence used; e2e success is not valid evidence"
        )

    audit = audit_adapter(run_dir, adapter_ref, mock_base_url)
    manifest_path = run_dir / FREEZE_FILE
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
            "api_match.json": audit["api_match_sha256"],
            "api_info.json": audit["api_info_sha256"],
            "communication_model.md": audit["communication_model_sha256"],
            "auth_setup.md": audit["auth_setup_sha256"],
        },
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
        },
    }

    if manifest_path.exists() and not replace_existing:
        try:
            existing = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise WorkspaceError(
                f"{manifest_path} is unreadable; return to adapter audit and use "
                "--replace-existing after independent review"
            ) from exc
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
        if expected_contracts.get("api_match.json") != current["api_match_sha256"]:
            mismatches.append("api_match.json")
        if expected_contracts.get("api_info.json") != current["api_info_sha256"]:
            mismatches.append("api_info.json")
        if expected_contracts.get("communication_model.md") != current["communication_model_sha256"]:
            mismatches.append("communication_model.md")
        if expected_contracts.get("auth_setup.md", "") != current["auth_setup_sha256"]:
            mismatches.append("auth_setup.md")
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
    }
