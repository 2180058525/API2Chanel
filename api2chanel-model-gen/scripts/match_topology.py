#!/usr/bin/env python3
"""Infer one communication topology from a complete platform resource graph."""

from __future__ import annotations

import argparse
import itertools
import json
import sys
from pathlib import Path
from typing import Any


SCHEMA_VERSION = "2.1"
GENERATED_FIELD = "topology_match"
BASE_FIELDS = ("schema_version", "platform", "resource_inventory", "relations")


def load_object(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return value


def strings(value: Any) -> set[str]:
    if not isinstance(value, list):
        return set()
    return {item for item in value if isinstance(item, str) and item}


def resource_traits(resource: dict[str, Any]) -> set[str]:
    return strings(resource.get("role_traits"))


def relation_index(
    relations: list[dict[str, Any]],
) -> dict[tuple[str, str, str], list[dict[str, Any]]]:
    result: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for relation in relations:
        key = (relation.get("from"), relation.get("to"), relation.get("type"))
        if not all(isinstance(part, str) and part for part in key):
            continue
        result.setdefault(key, []).append(relation)
    return result


def edge_satisfies(
    index: dict[tuple[str, str, str], list[dict[str, Any]]],
    source: str,
    target: str,
    required_capabilities: set[str],
) -> bool:
    return any(
        required_capabilities <= strings(relation.get("capabilities"))
        for relation in index.get((source, target, "contains"), [])
    )


def select_carrier_fields(
    resource: dict[str, Any],
    required_logical_fields: set[str],
    required_operation_groups: list[str],
) -> list[dict[str, Any]] | None:
    """Return the smallest deterministic physical-field mapping for a Carrier."""
    if resource.get("stable_id") is not True:
        return None

    operations = strings(resource.get("operations"))
    contract = resource.get("carrier_operations")
    if not isinstance(contract, dict):
        return None

    groups: dict[str, set[str]] = {}
    for group in required_operation_groups:
        refs = strings(contract.get(group))
        if not refs or not refs <= operations:
            return None
        groups[group] = refs

    raw_fields = resource.get("carrier_fields")
    if not isinstance(raw_fields, list) or not raw_fields:
        return None

    fields: list[dict[str, Any]] = []
    for field in raw_fields:
        if not isinstance(field, dict):
            continue
        path = field.get("path")
        logical_fields = strings(field.get("logical_fields"))
        write_operations = strings(field.get("write_operations"))
        read_operations = strings(field.get("read_operations"))
        if not isinstance(path, str) or not path or not logical_fields:
            continue
        if not write_operations <= operations or not read_operations <= operations:
            continue
        fields.append(
            {
                "platform_field": path,
                "logical_fields": sorted(logical_fields),
                "write_operations": sorted(write_operations),
                "read_operations": sorted(read_operations),
            }
        )

    fields.sort(key=lambda item: item["platform_field"])
    required_reads = groups.get("list", set()) | groups.get("get", set())
    required_writes = groups.get("create", set())

    for size in range(1, len(fields) + 1):
        for combination in itertools.combinations(fields, size):
            logical = set().union(
                *(set(item["logical_fields"]) for item in combination)
            )
            writes = set().union(
                *(set(item["write_operations"]) for item in combination)
            )
            reads = set().union(
                *(set(item["read_operations"]) for item in combination)
            )
            if (
                required_logical_fields <= logical
                and required_writes <= writes
                and required_reads <= reads
            ):
                return list(combination)
    return None


def candidate_domains(
    roles: dict[str, list[str]], resources: dict[str, dict[str, Any]]
) -> dict[str, list[str]]:
    return {
        role: sorted(
            resource_id
            for resource_id, resource in resources.items()
            if set(required_traits) <= resource_traits(resource)
        )
        for role, required_traits in roles.items()
    }


def match_one(
    topology: dict[str, Any],
    resources: dict[str, dict[str, Any]],
    relations: list[dict[str, Any]],
    global_requirements: dict[str, Any],
) -> list[dict[str, Any]]:
    roles = topology["roles"]
    domains = candidate_domains(roles, resources)
    if any(not values for values in domains.values()):
        return []

    index = relation_index(relations)
    required_contains = set(global_requirements["contains_capabilities"])
    required_fields = set(topology["required_carrier_fields"])
    required_groups = global_requirements.get(
        "carrier_operation_groups", ["create", "list", "get"]
    )
    role_names = list(roles)
    matches: list[dict[str, Any]] = []

    for values in itertools.product(*(domains[role] for role in role_names)):
        mapping = dict(zip(role_names, values))
        carrier_fields = select_carrier_fields(
            resources[mapping["carrier"]], required_fields, required_groups
        )
        if carrier_fields is None:
            continue
        if not all(
            edge_satisfies(
                index,
                mapping[source_role],
                mapping[target_role],
                required_contains,
            )
            for source_role, target_role in topology["required_contains"]
        ):
            continue
        result = dict(mapping)
        result["carrier_field_mappings"] = carrier_fields
        matches.append(result)

    return matches


def match(data: dict[str, Any], templates: dict[str, Any]) -> dict[str, Any]:
    if data.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(f"schema_version must be {SCHEMA_VERSION}")
    if not isinstance(data.get("platform"), str) or not data["platform"]:
        raise ValueError("platform must be a non-empty string")

    inventory = data.get("resource_inventory")
    relations = data.get("relations")
    if not isinstance(inventory, list) or not inventory:
        raise ValueError("resource_inventory must be a non-empty array")
    if not isinstance(relations, list):
        raise ValueError("relations must be an array")

    for index, relation in enumerate(relations):
        if not isinstance(relation, dict):
            raise ValueError(f"relations[{index}] must be an object")
        if relation.get("type") != "contains":
            raise ValueError(f"relations[{index}].type must be contains")

    resources: dict[str, dict[str, Any]] = {}
    for index, resource in enumerate(inventory):
        if not isinstance(resource, dict):
            raise ValueError(f"resource_inventory[{index}] must be an object")
        resource_id = resource.get("resource")
        if not isinstance(resource_id, str) or not resource_id:
            raise ValueError(f"resource_inventory[{index}].resource is required")
        if resource_id in resources:
            raise ValueError(f"duplicate resource: {resource_id}")
        resources[resource_id] = resource

    by_name = {item["name"]: item for item in templates["topologies"]}
    for topology_name in templates["selection_order"]:
        mappings = match_one(
            by_name[topology_name], resources, relations, templates["global_requirements"]
        )
        if mappings:
            return {
                "topology": topology_name,
                "candidate_mappings": mappings,
                "blockers": [],
                "generated_by": "deterministic_topology_matcher",
            }

    return {
        "topology": None,
        "candidate_mappings": [],
        "blockers": [
            "no topology satisfies the resource roles, contains edges, and Carrier "
            "create/list/get/field mapping"
        ],
        "generated_by": "deterministic_topology_matcher",
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("api_match", type=Path)
    parser.add_argument(
        "--templates",
        type=Path,
        default=Path(__file__).resolve().parent.parent
        / "references"
        / "four-topology-templates.json",
    )
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    try:
        data = load_object(args.api_match)
        templates = load_object(args.templates)
        if not args.force and GENERATED_FIELD in data:
            raise ValueError(
                "input already contains topology_match; use --force to replace it"
            )
        result = match(data, templates)
        if args.write:
            output = {field: data[field] for field in BASE_FIELDS}
            output[GENERATED_FIELD] = result
            args.api_match.write_text(
                json.dumps(output, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
        else:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result["topology"] else 2
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        print(f"MATCH ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
