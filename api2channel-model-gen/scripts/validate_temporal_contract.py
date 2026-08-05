#!/usr/bin/env python3
"""Validate API2Channel's machine-readable platform time contract."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


REPRESENTATIONS = {"unix_epoch", "rfc3339", "date", "duration", "opaque"}
EPOCH_UNITS = {"seconds", "milliseconds", "microseconds", "nanoseconds"}
NON_EPOCH_UNITS = {"not_applicable", "calendar_days"}
LOCATIONS = {"request.path", "request.query", "request.body", "response", "state"}
TIMEZONES = {"UTC", "offset_preserved", "platform_defined", "not_applicable"}
RELATION_OPERATORS = {"<", "<=", ">", ">="}
CASE_KINDS = {
    "valid_boundary",
    "unit_conversion",
    "reversed_range",
    "equal_boundary",
    "future_value",
    "timezone_offset",
}


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def validate_temporal_contract(api_info: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    selected = api_info.get("selected_apis")
    selected_keys = set(selected) if isinstance(selected, dict) else set()
    contract = api_info.get("temporal_contract")
    if not isinstance(contract, dict):
        return ["temporal_contract must be an object"]

    status = contract.get("status")
    fields = contract.get("fields")
    conversions = contract.get("conversions")
    relations = contract.get("relations")
    cases = contract.get("oracle_cases")
    arrays = {
        "fields": fields,
        "conversions": conversions,
        "relations": relations,
        "oracle_cases": cases,
    }
    for name, value in arrays.items():
        if not isinstance(value, list):
            errors.append(f"temporal_contract.{name} must be an array")

    if status == "not_applicable":
        if not _text(contract.get("reason")):
            errors.append("not_applicable temporal_contract requires a reason")
        for name, value in arrays.items():
            if isinstance(value, list) and value:
                errors.append(f"not_applicable temporal_contract.{name} must be empty")
        return errors
    if status != "required":
        errors.append("temporal_contract.status must be required or not_applicable")
        return errors
    if not isinstance(fields, list) or not fields:
        errors.append("required temporal_contract.fields must be non-empty")
        return errors

    field_ids: set[str] = set()
    for index, field in enumerate(fields):
        prefix = f"temporal_contract.fields[{index}]"
        if not isinstance(field, dict):
            errors.append(prefix + " must be an object")
            continue
        operation = field.get("operation_key")
        path = field.get("path")
        field_id = field.get("id")
        if not _text(field_id) or field_id in field_ids:
            errors.append(prefix + ".id must be a unique non-empty string")
        else:
            field_ids.add(field_id)
        if operation not in selected_keys:
            errors.append(prefix + ".operation_key must reference selected_apis")
        if not _text(path):
            errors.append(prefix + ".path must be a non-empty string")
        if field.get("location") not in LOCATIONS:
            errors.append(prefix + ".location is invalid")
        representation = field.get("representation")
        unit = field.get("unit")
        if representation not in REPRESENTATIONS:
            errors.append(prefix + ".representation is invalid")
        elif representation == "unix_epoch" and unit not in EPOCH_UNITS:
            errors.append(prefix + ".unit must state the exact Unix epoch unit")
        elif representation != "unix_epoch" and unit not in NON_EPOCH_UNITS:
            errors.append(prefix + ".unit must be not_applicable or calendar_days")
        if field.get("timezone") not in TIMEZONES:
            errors.append(prefix + ".timezone is invalid")
        if not _text(field.get("source")):
            errors.append(prefix + ".source must identify provenance")

    if not isinstance(conversions, list):
        conversions = []
    for index, conversion in enumerate(conversions):
        prefix = f"temporal_contract.conversions[{index}]"
        if not isinstance(conversion, dict):
            errors.append(prefix + " must be an object")
            continue
        if conversion.get("operation_key") not in selected_keys:
            errors.append(prefix + ".operation_key must reference selected_apis")
        if conversion.get("source_field") not in field_ids:
            errors.append(prefix + ".source_field must reference a temporal field id")
        if conversion.get("target_field") not in field_ids:
            errors.append(prefix + ".target_field must reference a temporal field id")
        for name in ("formula", "rounding", "overflow"):
            if not _text(conversion.get(name)):
                errors.append(prefix + f".{name} must be a non-empty string")

    if not isinstance(relations, list):
        relations = []
    for index, relation in enumerate(relations):
        prefix = f"temporal_contract.relations[{index}]"
        if not isinstance(relation, dict):
            errors.append(prefix + " must be an object")
            continue
        if relation.get("operation_key") not in selected_keys:
            errors.append(prefix + ".operation_key must reference selected_apis")
        if relation.get("left_field") not in field_ids:
            errors.append(prefix + ".left_field must reference a temporal field id")
        if relation.get("right_field") not in field_ids:
            errors.append(prefix + ".right_field must reference a temporal field id")
        if relation.get("operator") not in RELATION_OPERATORS:
            errors.append(prefix + ".operator is invalid")
        if not _text(relation.get("normalization")) or not _text(relation.get("on_violation")):
            errors.append(prefix + " must define normalization and on_violation")

    if not isinstance(cases, list) or not cases:
        errors.append("required temporal_contract.oracle_cases must be non-empty")
        cases = []
    case_kinds: set[str] = set()
    case_names: set[str] = set()
    for index, case in enumerate(cases):
        prefix = f"temporal_contract.oracle_cases[{index}]"
        if not isinstance(case, dict):
            errors.append(prefix + " must be an object")
            continue
        name = case.get("name")
        if not _text(name) or name in case_names:
            errors.append(prefix + ".name must be a unique non-empty string")
        else:
            case_names.add(name)
        kind = case.get("kind")
        if kind not in CASE_KINDS:
            errors.append(prefix + ".kind is invalid")
        else:
            case_kinds.add(kind)
        if case.get("operation_key") not in selected_keys:
            errors.append(prefix + ".operation_key must reference selected_apis")
        for key in ("variant", "check", "input", "expected"):
            if not _text(case.get(key)):
                errors.append(prefix + f".{key} must be a non-empty string")

    if conversions and "unit_conversion" not in case_kinds:
        errors.append("temporal conversions require a unit_conversion oracle case")
    if relations and "valid_boundary" not in case_kinds:
        errors.append("temporal relations require a valid_boundary oracle case")
    if relations and "reversed_range" not in case_kinds:
        errors.append("temporal relations require a reversed_range oracle case")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("api_info", type=Path)
    args = parser.parse_args()
    try:
        data = json.loads(args.api_info.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"invalid api_info.json: {exc}", file=sys.stderr)
        return 2
    if not isinstance(data, dict):
        print("invalid api_info.json: top level must be an object", file=sys.stderr)
        return 2
    errors = validate_temporal_contract(data)
    if errors:
        for error in errors:
            print(error, file=sys.stderr)
        return 1
    print("temporal_contract: valid")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
