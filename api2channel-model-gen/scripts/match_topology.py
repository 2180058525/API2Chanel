#!/usr/bin/env python3
"""Enumerate every structural channel candidate in a platform resource graph.

The public algorithm in this module does not select a winner.  A candidate is
the exact tuple ``(topology, role_mapping, carrier_binding)`` and gets a
stable content-derived ``candidate_id``.  ``select_channel.py`` consumes the
complete candidate set and performs the eight-capability filtering step.

The legacy ``match`` function and ``--topology/--write`` CLI remain available
so published assessment artifacts and ``validate_api_match.py`` stay
reproducible while the public workflow uses the two-algorithm interface.
"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import sys
from pathlib import Path
from typing import Any


SCHEMA_VERSION = "3.1"
GENERATED_FIELD = "topology_match"
BASE_FIELDS = (
    "schema_version",
    "platform",
    "protocol",
    "listener_name",
    "api_version",
    "base_urls",
    "analysis",
    "resource_inventory",
    "relations",
    "assessment",
)
CANDIDATE_SET_SCHEMA_VERSION = "1.1"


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


def satisfying_edges(
    index: dict[tuple[str, str, str], list[dict[str, Any]]],
    source: str,
    target: str,
    required_capabilities: set[str],
) -> list[dict[str, Any]]:
    """Return deterministic structural evidence for one required edge."""
    matches = [
        relation
        for relation in index.get((source, target, "contains"), [])
        if required_capabilities <= strings(relation.get("capabilities"))
    ]
    return sorted(
        matches,
        key=lambda item: json.dumps(item, ensure_ascii=False, sort_keys=True),
    )


def select_carrier_bindings(
    resource: dict[str, Any],
    required_logical_fields: set[str],
    required_operation_groups: list[str],
) -> list[dict[str, Any]]:
    """Return minimal, semantically distinct Carrier bindings.

    ``binding_id`` groups the write, direct-get/download, and optional list
    projection of one coherent platform surface.  One candidate chooses one
    payload binding plus only the additional binding groups required for list-
    visible routing.  Arbitrary field supersets are never candidates.
    """
    if resource.get("stable_id") is not True:
        return []

    operations = strings(resource.get("operations"))
    contract = resource.get("carrier_operations")
    if not isinstance(contract, dict):
        return []

    groups: dict[str, set[str]] = {}
    for group in required_operation_groups:
        refs = strings(contract.get(group))
        if not refs or not refs <= operations:
            return []
        groups[group] = refs

    raw_fields = resource.get("carrier_fields")
    if not isinstance(raw_fields, list) or not raw_fields:
        return []

    fields: list[dict[str, Any]] = []
    for field in raw_fields:
        if not isinstance(field, dict):
            continue
        binding_id = field.get("binding_id")
        path = field.get("path")
        logical_fields = strings(field.get("logical_fields"))
        write_operations = strings(field.get("write_operations"))
        read_operations = strings(field.get("read_operations"))
        if (
            not isinstance(binding_id, str)
            or not binding_id
            or not isinstance(path, str)
            or not path
            or not logical_fields
        ):
            continue
        if not write_operations <= operations or not read_operations <= operations:
            continue
        fields.append(
            {
                "binding_id": binding_id,
                "platform_field": path,
                "logical_fields": sorted(logical_fields),
                "write_operations": sorted(write_operations),
                "read_operations": sorted(read_operations),
            }
        )

    fields.sort(key=lambda item: (item["binding_id"], item["platform_field"]))
    # list/search discovers stable IDs and routing metadata.  Payload closure is
    # provided by direct-get/download, so raw media bodies are valid Carriers.
    required_reads = groups.get("get", set())
    required_list_reads = groups.get("list", set())
    required_writes = groups.get("create", set())
    required_routing_fields = required_logical_fields - {"payload"}

    by_binding: dict[str, list[dict[str, Any]]] = {}
    for field in fields:
        by_binding.setdefault(field["binding_id"], []).append(field)

    def closure(binding_ids: tuple[str, ...]) -> tuple[
        list[dict[str, Any]], set[str], set[str], set[str], set[str], set[str], set[str]
    ]:
        combination = [
            field
            for binding_id in binding_ids
            for field in by_binding[binding_id]
        ]
        logical = set().union(*(set(item["logical_fields"]) for item in combination))
        writes = set().union(*(set(item["write_operations"]) for item in combination))
        reads = set().union(*(set(item["read_operations"]) for item in combination))
        write_logical = set().union(*(
            set(item["logical_fields"])
            for item in combination
            if set(item["write_operations"]) & required_writes
        ))
        read_logical = set().union(*(
            set(item["logical_fields"])
            for item in combination
            if set(item["read_operations"]) & required_reads
        ))
        list_logical = set().union(*(
            set(item["logical_fields"])
            for item in combination
            if set(item["read_operations"]) & required_list_reads
        ))
        return combination, logical, writes, reads, write_logical, read_logical, list_logical

    def is_valid(binding_ids: tuple[str, ...]) -> bool:
        _, logical, writes, reads, write_logical, read_logical, list_logical = closure(
            binding_ids
        )
        return (
            required_logical_fields <= logical
            and required_logical_fields <= write_logical
            and required_logical_fields <= read_logical
            and required_routing_fields <= list_logical
            and required_writes <= writes
            and required_reads <= reads
        )

    payload_bindings = []
    for binding_id in sorted(by_binding):
        _, _, _, _, write_logical, read_logical, _ = closure((binding_id,))
        if "payload" in write_logical and "payload" in read_logical:
            payload_bindings.append(binding_id)

    valid: list[dict[str, Any]] = []
    all_binding_ids = sorted(by_binding)
    for payload_binding_id in payload_bindings:
        remaining = [item for item in all_binding_ids if item != payload_binding_id]
        minimal_sets: list[frozenset[str]] = []
        for size in range(0, len(remaining) + 1):
            for extra in itertools.combinations(remaining, size):
                binding_set = frozenset((payload_binding_id, *extra))
                if any(previous < binding_set for previous in minimal_sets):
                    continue
                ordered = tuple(sorted(binding_set))
                if not is_valid(ordered):
                    continue
                minimal_sets.append(binding_set)
                combination, *_ = closure(ordered)
                valid.append(
                    {
                        "carrier_binding": {
                            "payload_binding_id": payload_binding_id,
                            "routing_binding_ids": sorted(
                                binding_set - {payload_binding_id}
                            ),
                        },
                        "carrier_field_mappings": combination,
                    }
                )
    return sorted(
        valid,
        key=lambda item: json.dumps(item["carrier_binding"], sort_keys=True),
    )


def select_carrier_field_combinations(
    resource: dict[str, Any],
    required_logical_fields: set[str],
    required_operation_groups: list[str],
) -> list[list[dict[str, Any]]]:
    """Compatibility projection of the semantic binding enumerator."""
    return [
        item["carrier_field_mappings"]
        for item in select_carrier_bindings(
            resource, required_logical_fields, required_operation_groups
        )
    ]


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
        carrier_bindings = select_carrier_bindings(
            resources[mapping["carrier"]], required_fields, required_groups
        )
        if not carrier_bindings:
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
        for binding in carrier_bindings:
            result = dict(mapping)
            result.update(binding)
            matches.append(result)

    return matches


def enumerate_topology_matches(
    data: dict[str, Any], templates: dict[str, Any]
) -> list[dict[str, Any]]:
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
    candidates: list[dict[str, Any]] = []
    for topology_name in templates["selection_order"]:
        mappings = match_one(
            by_name[topology_name], resources, relations, templates["global_requirements"]
        )
        if mappings:
            candidates.append(
                {
                    "topology": topology_name,
                    "candidate_mappings": mappings,
                }
            )
    return candidates


def _candidate_identity(candidate: dict[str, Any]) -> dict[str, Any]:
    return {
        "topology": candidate["topology"],
        "role_mapping": candidate["role_mapping"],
        "carrier_binding": candidate["carrier_binding"],
    }


def candidate_id(candidate: dict[str, Any]) -> str:
    """Return a stable ID for an exact topology/mapping/binding tuple."""
    canonical = json.dumps(
        _candidate_identity(candidate),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return "cand_" + hashlib.sha256(canonical).hexdigest()[:16]


def enumerate_channel_candidates(
    data: dict[str, Any], templates: dict[str, Any]
) -> list[dict[str, Any]]:
    """Flatten all topology groups into exact, independently auditable candidates."""
    grouped = enumerate_topology_matches(data, templates)
    inventory = {
        resource["resource"]: resource for resource in data["resource_inventory"]
    }
    relation_by_edge = relation_index(data["relations"])
    template_by_name = {item["name"]: item for item in templates["topologies"]}
    topology_rank = {
        name: rank for rank, name in enumerate(templates["selection_order"])
    }
    required_capabilities = set(
        templates["global_requirements"]["contains_capabilities"]
    )

    results: list[dict[str, Any]] = []
    seen_ids: dict[str, dict[str, Any]] = {}
    for topology_group in grouped:
        topology_name = topology_group["topology"]
        template = template_by_name[topology_name]
        for mapping in topology_group["candidate_mappings"]:
            role_mapping = {
                role: mapping[role]
                for role in template["roles"]
            }
            carrier_resource = inventory[role_mapping["carrier"]]
            operation_groups = {
                group: sorted(strings(carrier_resource["carrier_operations"].get(group)))
                for group in templates["global_requirements"].get(
                    "carrier_operation_groups", ["create", "list", "get"]
                )
            }
            contains_edges: list[dict[str, Any]] = []
            for source_role, target_role in template["required_contains"]:
                source_resource = role_mapping[source_role]
                target_resource = role_mapping[target_role]
                edge_evidence = satisfying_edges(
                    relation_by_edge,
                    source_resource,
                    target_resource,
                    required_capabilities,
                )
                contains_edges.append(
                    {
                        "source_role": source_role,
                        "target_role": target_role,
                        "source_resource": source_resource,
                        "target_resource": target_resource,
                        "operation_keys": sorted(
                            set().union(
                                *(strings(item.get("operation_keys")) for item in edge_evidence)
                            )
                        ),
                        "capabilities": sorted(required_capabilities),
                    }
                )

            exact_candidate = {
                "topology": topology_name,
                "topology_rank": topology_rank[topology_name],
                "role_mapping": role_mapping,
                "carrier_binding": mapping["carrier_binding"],
                "carrier_field_mappings": mapping["carrier_field_mappings"],
                "required_logical_fields": sorted(
                    template["required_carrier_fields"]
                ),
                "operation_groups": operation_groups,
                "contains_edges": contains_edges,
            }
            exact_candidate["candidate_id"] = candidate_id(exact_candidate)
            prior = seen_ids.get(exact_candidate["candidate_id"])
            if prior is not None and _candidate_identity(prior) != _candidate_identity(
                exact_candidate
            ):
                raise ValueError(
                    f"candidate ID collision: {exact_candidate['candidate_id']}"
                )
            if prior is None:
                seen_ids[exact_candidate["candidate_id"]] = exact_candidate
                results.append(exact_candidate)

    return sorted(
        results,
        key=lambda item: (item["topology_rank"], item["candidate_id"]),
    )


def build_candidate_document(
    data: dict[str, Any], templates: dict[str, Any]
) -> dict[str, Any]:
    """Build Algorithm 1's complete, deterministic output document."""
    candidates = enumerate_channel_candidates(data, templates)
    return {
        "schema_version": CANDIDATE_SET_SCHEMA_VERSION,
        "platform": data["platform"],
        "source_api_match_schema_version": data["schema_version"],
        "candidate_count": len(candidates),
        "candidates": candidates,
        "blockers": []
        if candidates
        else [
            "no topology satisfies the resource roles, contains edges, and Carrier "
            "create/list/get/field mapping"
        ],
        "generated_by": "deterministic_topology_candidate_enumerator",
    }


def match(
    data: dict[str, Any],
    templates: dict[str, Any],
    selected_topology: str | None = None,
    selected_candidate_id: str | None = None,
) -> dict[str, Any]:
    candidates = enumerate_channel_candidates(data, templates)
    selected: dict[str, Any] | None = None
    if selected_candidate_id is not None:
        selected = next(
            (
                candidate
                for candidate in candidates
                if candidate["candidate_id"] == selected_candidate_id
            ),
            None,
        )
    elif selected_topology is not None:
        selected = next(
            (
                candidate
                for candidate in candidates
                if candidate["topology"] == selected_topology
            ),
            None,
        )
    elif candidates:
        selected = candidates[0]

    if selected is not None:
        mapping = {
            **selected["role_mapping"],
            "carrier_binding": selected["carrier_binding"],
            "carrier_field_mappings": selected["carrier_field_mappings"],
        }
        return {
            "topology": selected["topology"],
            "selected_candidate_id": selected["candidate_id"],
            "candidate_mappings": [mapping],
            "blockers": [],
            "generated_by": "deterministic_topology_matcher",
        }

    requested = selected_candidate_id or selected_topology
    return {
        "topology": None,
        "selected_candidate_id": None,
        "candidate_mappings": [],
        "blockers": [
            f"requested candidate/topology {requested!r} is not structurally feasible"
            if requested is not None
            else "no topology satisfies the resource roles, contains edges, and Carrier "
            "create/list/get/binding closure"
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
    parser.add_argument(
        "--output",
        type=Path,
        help="optional temporary path for the complete candidate-set JSON",
    )
    parser.add_argument(
        "--list-candidates",
        action="store_true",
        help="compatibility alias; complete candidates are now the default output",
    )
    parser.add_argument(
        "--topology",
        help="write the capacity-selected topology after global candidate comparison",
    )
    args = parser.parse_args()

    try:
        data = load_object(args.api_match)
        templates = load_object(args.templates)
        if args.write and not args.force and GENERATED_FIELD in data:
            raise ValueError(
                "input already contains topology_match; use --force to replace it"
            )
        if args.write:
            if args.output or args.list_candidates:
                raise ValueError("--write cannot be combined with --output/--list-candidates")
            result = match(data, templates, args.topology)
            if result["topology"] is not None and not args.topology:
                raise ValueError(
                    "--write requires --topology after global capacity comparison; "
                    "run select_channel.py first"
                )
            output = {field: data[field] for field in BASE_FIELDS}
            output[GENERATED_FIELD] = result
            args.api_match.write_text(
                json.dumps(output, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            return 0 if result["topology"] else 2

        if args.topology:
            raise ValueError("--topology is only valid with legacy --write")
        document = build_candidate_document(data, templates)
        rendered = json.dumps(document, ensure_ascii=False, indent=2) + "\n"
        if args.output:
            args.output.write_text(rendered, encoding="utf-8")
        else:
            print(rendered, end="")
        return 0 if document["candidates"] else 2
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        print(f"MATCH ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
