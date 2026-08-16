#!/usr/bin/env python3
"""Validate the canonical cross-stage identity of one Model-Gen release."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path


PROTOCOL_PATTERN = re.compile(r"^[a-z][a-z0-9]*$")
LISTENER_NAME_PATTERN = re.compile(r"^Beacon[A-Za-z0-9]+$")
FORBIDDEN_PROTOCOL_TERMS = (
    "adaptix",
    "beacon",
    "listener",
    "connector",
    "channel",
    "c2",
)
IDENTITY_ROW = re.compile(
    r"^\|\s*(platform|protocol|listener_name)\s*\|\s*`?([^|`]+?)`?\s*\|",
    re.IGNORECASE,
)
API_INFO_SCHEMA_VERSION = "1.6"
API_MATCH_SCHEMA_VERSION = "3.1"
FORBIDDEN_API_INFO_FIELDS = {"analysis", "assessment"}
API_INFO_FIELDS = {
    "schema_version",
    "platform",
    "protocol",
    "listener_name",
    "api_version",
    "base_urls",
    "feasibility",
    "auth",
    "credential_model",
    "selected_apis",
    "temporal_contract",
    "carrier_contract",
    "state_transitions",
    "ack_contract",
    "cleanup_contract",
    "durable_state_contract",
    "framework_identity_contract",
    "mock_contract",
}
FEASIBILITY_FIELDS = {"status", "feasible", "tier", "blockers", "strict_audits"}
FORBIDDEN_FEASIBILITY_FIELDS = {
    "evaluation_profile",
    "candidate_capability_evidence",
    "capability_fact_catalog",
    "candidate_fact_refs",
    "candidate_selection",
    "selected_candidate_id",
    "selected_topology",
    "discrepancies",
}
COMPACT_AUDIT_FIELDS = {"status", "test_obligations"}
REQUIRED_STRICT_AUDITS = {
    "authentication_closure",
    "api_contract_closure",
    "visibility_consistency",
    "pagination_contract",
    "ack_durability",
    "capacity_continuity",
    "identity_isolation",
    "listener_restart_recovery",
    "artifact_consistency",
}


def load_object(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read {path.name}: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{path.name} must contain a JSON object")
    return value


def model_identity(path: Path) -> dict[str, str]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise ValueError(f"cannot read {path.name}: {exc}") from exc
    values: dict[str, str] = {}
    for line in lines:
        match = IDENTITY_ROW.match(line.strip())
        if match:
            values[match.group(1).lower()] = match.group(2).strip()
    return values


def validate(run_dir: Path) -> list[str]:
    errors: list[str] = []
    api_info_path = run_dir / "api_info.json"
    api_match_path = run_dir / "api_match.json"
    model_path = run_dir / "communication_model.md"
    try:
        api_info = load_object(api_info_path)
        api_match = load_object(api_match_path)
        model = model_identity(model_path)
    except ValueError as exc:
        return [str(exc)]

    canonical = {
        "platform": api_info.get("platform"),
        "protocol": api_info.get("protocol"),
        "listener_name": api_info.get("listener_name"),
    }
    if api_info.get("schema_version") != API_INFO_SCHEMA_VERSION:
        errors.append(f"api_info.json schema_version must be {API_INFO_SCHEMA_VERSION}")
    if api_match.get("schema_version") != API_MATCH_SCHEMA_VERSION:
        errors.append(f"api_match.json schema_version must be {API_MATCH_SCHEMA_VERSION}")
    missing = API_INFO_FIELDS - set(api_info)
    extra = set(api_info) - API_INFO_FIELDS
    if missing:
        errors.append(
            "api_info.json is missing runtime fields: " + ", ".join(sorted(missing))
        )
    if extra:
        errors.append(
            "api_info.json contains unsupported fields: " + ", ".join(sorted(extra))
        )
    leaked = FORBIDDEN_API_INFO_FIELDS & set(api_info)
    if leaked:
        errors.append(
            "api_info.json contains assessment-only fields: "
            + ", ".join(sorted(leaked))
        )
    feasibility = api_info.get("feasibility")
    if not isinstance(feasibility, dict):
        errors.append("api_info.json feasibility must be an object")
        feasibility = {}
    else:
        missing_feasibility = FEASIBILITY_FIELDS - set(feasibility)
        extra_feasibility = set(feasibility) - FEASIBILITY_FIELDS
        if missing_feasibility:
            errors.append(
                "api_info.json feasibility is missing fields: "
                + ", ".join(sorted(missing_feasibility))
            )
        if extra_feasibility:
            errors.append(
                "api_info.json feasibility contains unsupported fields: "
                + ", ".join(sorted(extra_feasibility))
            )
    leaked = FORBIDDEN_FEASIBILITY_FIELDS & set(feasibility)
    if leaked:
        errors.append(
            "api_info.json feasibility contains candidate-assessment fields: "
            + ", ".join(sorted(leaked))
        )
    audits = feasibility.get("strict_audits", {})
    if not isinstance(audits, dict):
        errors.append("api_info.json feasibility.strict_audits must be an object")
    else:
        for name, audit in audits.items():
            if not isinstance(audit, dict):
                errors.append(f"strict audit {name} must be an object")
                continue
            extra = set(audit) - COMPACT_AUDIT_FIELDS
            if extra:
                errors.append(
                    f"strict audit {name} contains assessment detail: "
                    + ", ".join(sorted(extra))
                )
    assessment = api_match.get("assessment")
    full_audits = (
        assessment.get("strict_audits", {})
        if isinstance(assessment, dict)
        else {}
    )
    if feasibility.get("feasible") is True:
        if not isinstance(full_audits, dict):
            errors.append("api_match.json assessment.strict_audits must be an object")
        else:
            missing_audits = REQUIRED_STRICT_AUDITS - set(full_audits)
            if missing_audits:
                errors.append(
                    "api_match.json is missing final strict audits: "
                    + ", ".join(sorted(missing_audits))
                )
            expected_audits = {
                name: {
                    "status": audit.get("status"),
                    "test_obligations": audit.get("test_obligations", []),
                }
                for name, audit in full_audits.items()
                if isinstance(audit, dict)
            }
            if audits != expected_audits:
                errors.append(
                    "api_info.json compact strict audits differ from api_match.json"
                )
    for key, value in canonical.items():
        if not isinstance(value, str) or not value.strip() or value != value.strip():
            errors.append(f"api_info.json {key} must be a non-empty trimmed string")

    protocol = canonical["protocol"]
    if isinstance(protocol, str):
        if not PROTOCOL_PATTERN.fullmatch(protocol):
            errors.append("protocol must match ^[a-z][a-z0-9]*$")
        if any(term in protocol for term in FORBIDDEN_PROTOCOL_TERMS):
            errors.append("protocol contains a forbidden framework/role term")
        if re.search(r"v[0-9]+$", protocol):
            errors.append("protocol must not use a version suffix without a documented incompatibility")

    listener_name = canonical["listener_name"]
    if isinstance(listener_name, str) and not LISTENER_NAME_PATTERN.fullmatch(listener_name):
        errors.append("listener_name must match ^Beacon[A-Za-z0-9]+$")

    for key, expected in canonical.items():
        if api_match.get(key) != expected:
            errors.append(f"api_match.json {key} differs from api_info.json {key}")
    for key, expected in canonical.items():
        actual = model.get(key)
        if actual is None:
            errors.append(
                "communication_model.md must begin with a 模型标识 table containing "
                f"an exact {key} row"
            )
        elif actual != expected:
            errors.append(
                f"communication_model.md {key} differs from api_info.json: "
                f"expected={expected!r}, actual={actual!r}"
            )
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Validate API2Channel canonical platform/protocol/listener identity."
    )
    parser.add_argument("run_dir", type=Path)
    args = parser.parse_args()
    errors = validate(args.run_dir.resolve())
    result = {"status": "pass" if not errors else "fail", "errors": errors}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
