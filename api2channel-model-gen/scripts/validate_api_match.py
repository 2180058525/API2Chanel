#!/usr/bin/env python3
"""Validate the complete resource-graph and topology-selection contract."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from match_topology import match as recompute_topology_match


SCHEMA_VERSION = "2.1"
TOP_LEVEL_FIELDS = {
    "schema_version",
    "platform",
    "resource_inventory",
    "relations",
    "topology_match",
}
RESOURCE_FIELDS = {
    "resource",
    "role_traits",
    "stable_id",
    "operations",
    "carrier_operations",
    "carrier_fields",
}
CARRIER_FIELD_FIELDS = {
    "path",
    "logical_fields",
    "write_operations",
    "read_operations",
}
RELATION_FIELDS = {"from", "to", "type", "operation_keys", "capabilities"}
MATCH_FIELDS = {
    "topology",
    "candidate_mappings",
    "blockers",
    "generated_by",
}
ROLE_TRAITS = {"scope", "container", "carrier"}
CONTAINS_CAPABILITIES = {"create_child", "list_children", "direct_get"}
OPERATION_GROUPS = {"create", "list", "get"}


def load_object(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return value


def nonempty_string(value: Any) -> bool:
    return isinstance(value, str) and bool(value)


def string_set(value: Any) -> set[str] | None:
    if not isinstance(value, list) or not value:
        return None
    if not all(nonempty_string(item) for item in value):
        return None
    if len(value) != len(set(value)):
        return None
    return set(value)


def string_set_allow_empty(value: Any) -> set[str] | None:
    if not isinstance(value, list):
        return None
    if not all(nonempty_string(item) for item in value):
        return None
    if len(value) != len(set(value)):
        return None
    return set(value)


def exact_fields(
    value: dict[str, Any], allowed: set[str], label: str, errors: list[str]
) -> None:
    extra = set(value) - allowed
    if extra:
        errors.append(f"{label} contains unsupported fields: {', '.join(sorted(extra))}")


def validate_resource(
    resource: Any, index: int, resources: dict[str, dict[str, Any]], errors: list[str]
) -> None:
    label = f"resource_inventory[{index}]"
    if not isinstance(resource, dict):
        errors.append(f"{label} must be an object")
        return
    exact_fields(resource, RESOURCE_FIELDS, label, errors)

    resource_id = resource.get("resource")
    if not nonempty_string(resource_id):
        errors.append(f"{label}.resource must be a non-empty string")
        return
    if resource_id in resources:
        errors.append(f"duplicate resource: {resource_id}")
    else:
        resources[resource_id] = resource

    traits = string_set_allow_empty(resource.get("role_traits"))
    if traits is None or not traits <= ROLE_TRAITS:
        errors.append(
            f"{label}.role_traits must be unique values from scope/container/carrier"
        )
        traits = set()

    operations = string_set(resource.get("operations"))
    if operations is None:
        errors.append(f"{label}.operations must be a non-empty unique string array")
        operations = set()

    is_carrier = "carrier" in traits
    if not is_carrier:
        if any(
            field in resource
            for field in ("stable_id", "carrier_operations", "carrier_fields")
        ):
            errors.append(
                f"{label} is not a Carrier and must not contain Carrier-only fields"
            )
        return

    if not isinstance(resource.get("stable_id"), bool):
        errors.append(f"{label}.stable_id must be boolean for a Carrier")

    contract = resource.get("carrier_operations")
    if not isinstance(contract, dict):
        errors.append(f"{label}.carrier_operations must be an object")
        contract = {}
    else:
        exact_fields(contract, OPERATION_GROUPS, f"{label}.carrier_operations", errors)

    groups: dict[str, set[str]] = {}
    for group in sorted(OPERATION_GROUPS):
        refs = string_set_allow_empty(contract.get(group))
        if refs is None:
            errors.append(
                f"{label}.carrier_operations.{group} must be a unique string array"
            )
            refs = set()
        elif not refs <= operations:
            errors.append(
                f"{label}.carrier_operations.{group} references unknown operations"
            )
        groups[group] = refs

    carrier_fields = resource.get("carrier_fields")
    if not isinstance(carrier_fields, list) or not carrier_fields:
        errors.append(f"{label}.carrier_fields must be a non-empty array")
        return

    covered_logical: set[str] = set()
    covered_writes: set[str] = set()
    covered_reads: set[str] = set()
    paths: set[str] = set()
    for field_index, field in enumerate(carrier_fields):
        field_label = f"{label}.carrier_fields[{field_index}]"
        if not isinstance(field, dict):
            errors.append(f"{field_label} must be an object")
            continue
        exact_fields(field, CARRIER_FIELD_FIELDS, field_label, errors)
        path = field.get("path")
        if not nonempty_string(path):
            errors.append(f"{field_label}.path must be a non-empty string")
        elif path in paths:
            errors.append(f"{field_label}.path is duplicated")
        else:
            paths.add(path)

        logical = string_set(field.get("logical_fields"))
        writes = string_set_allow_empty(field.get("write_operations"))
        reads = string_set_allow_empty(field.get("read_operations"))
        if logical is None:
            errors.append(f"{field_label}.logical_fields must be a non-empty unique string array")
            logical = set()
        if writes is None:
            errors.append(f"{field_label}.write_operations must be a unique string array")
            writes = set()
        if reads is None:
            errors.append(f"{field_label}.read_operations must be a unique string array")
            reads = set()
        if not writes and not reads:
            errors.append(f"{field_label} must be used by at least one read or write operation")
        if not writes <= operations or not reads <= operations:
            errors.append(f"{field_label} references unknown operations")
        covered_logical |= logical
        covered_writes |= writes
        covered_reads |= reads

    if "payload" not in covered_logical:
        errors.append(f"{label}.carrier_fields must map the payload logical field")
    # A complete Carrier closure is a matcher condition, not an inventory condition.
    # Keeping partial operation groups here allows api_match.json to represent every
    # discovered platform resource without pretending that each one is topology-usable.


def validate(data: dict[str, Any], templates: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    exact_fields(data, TOP_LEVEL_FIELDS, "api_match.json", errors)
    if set(data) != TOP_LEVEL_FIELDS:
        missing = TOP_LEVEL_FIELDS - set(data)
        if missing:
            errors.append(f"api_match.json missing fields: {', '.join(sorted(missing))}")

    if data.get("schema_version") != SCHEMA_VERSION:
        errors.append(f"schema_version must be {SCHEMA_VERSION}")
    if not nonempty_string(data.get("platform")):
        errors.append("platform must be a non-empty string")

    inventory = data.get("resource_inventory")
    resources: dict[str, dict[str, Any]] = {}
    if not isinstance(inventory, list) or not inventory:
        errors.append("resource_inventory must be a non-empty array")
    else:
        for index, resource in enumerate(inventory):
            validate_resource(resource, index, resources, errors)

    relations = data.get("relations")
    if not isinstance(relations, list):
        errors.append("relations must be an array")
    else:
        seen_edges: set[tuple[str, str]] = set()
        for index, relation in enumerate(relations):
            label = f"relations[{index}]"
            if not isinstance(relation, dict):
                errors.append(f"{label} must be an object")
                continue
            exact_fields(relation, RELATION_FIELDS, label, errors)
            source = relation.get("from")
            target = relation.get("to")
            if not nonempty_string(source) or source not in resources:
                errors.append(f"{label}.from must reference a resource")
            if not nonempty_string(target) or target not in resources:
                errors.append(f"{label}.to must reference a resource")
            if relation.get("type") != "contains":
                errors.append(f"{label}.type must be contains")
            if isinstance(source, str) and isinstance(target, str):
                edge = (source, target)
                if edge in seen_edges:
                    errors.append(f"duplicate contains edge: {source} -> {target}")
                seen_edges.add(edge)

            operation_keys = string_set(relation.get("operation_keys"))
            if operation_keys is None:
                errors.append(f"{label}.operation_keys must be a non-empty unique string array")
                operation_keys = set()
            endpoint_operations = set()
            if isinstance(source, str) and source in resources:
                endpoint_operations |= set(resources[source].get("operations", []))
            if isinstance(target, str) and target in resources:
                endpoint_operations |= set(resources[target].get("operations", []))
            if not operation_keys <= endpoint_operations:
                errors.append(f"{label}.operation_keys reference unknown endpoint operations")

            capabilities = string_set_allow_empty(relation.get("capabilities"))
            if capabilities is None or not capabilities <= CONTAINS_CAPABILITIES:
                errors.append(
                    f"{label}.capabilities must be unique values from create_child, list_children, direct_get"
                )

    topology_match = data.get("topology_match")
    if not isinstance(topology_match, dict):
        errors.append("topology_match must be an object")
        return errors
    exact_fields(topology_match, MATCH_FIELDS, "topology_match", errors)
    if set(topology_match) != MATCH_FIELDS:
        missing = MATCH_FIELDS - set(topology_match)
        if missing:
            errors.append(f"topology_match missing fields: {', '.join(sorted(missing))}")
    if topology_match.get("generated_by") != "deterministic_topology_matcher":
        errors.append("topology_match.generated_by is invalid")
    if not isinstance(topology_match.get("candidate_mappings"), list):
        errors.append("topology_match.candidate_mappings must be an array")
    if not isinstance(topology_match.get("blockers"), list) or not all(
        nonempty_string(item) for item in topology_match.get("blockers", [])
    ):
        errors.append("topology_match.blockers must be a string array")

    if not errors:
        selected_topology = topology_match.get("topology")
        expected = recompute_topology_match(
            data,
            templates,
            selected_topology if isinstance(selected_topology, str) else None,
        )
        if topology_match != expected:
            errors.append("topology_match does not equal deterministic recomputation")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("api_match", type=Path, help="Path to api_match.json")
    parser.add_argument(
        "--templates",
        type=Path,
        default=Path(__file__).resolve().parent.parent
        / "references"
        / "four-topology-templates.json",
    )
    args = parser.parse_args()

    try:
        data = load_object(args.api_match)
        templates = load_object(args.templates)
        errors = validate(data, templates)
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        print(f"VALIDATION ERROR: {exc}", file=sys.stderr)
        return 1

    if errors:
        for error in errors:
            print(f"VALIDATION ERROR: {error}", file=sys.stderr)
        return 1

    result = data["topology_match"]
    if result["topology"] is None:
        print("MATCH NOT SUCCEEDED: " + "; ".join(result["blockers"]))
        return 2

    print(f"MATCH SUCCEEDED: {result['topology']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
