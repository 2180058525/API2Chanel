#!/usr/bin/env python3
"""Validate the complete resource-graph and topology-selection contract."""

from __future__ import annotations

import argparse
import json
import sys
import re
from pathlib import Path
from typing import Any

from match_topology import build_candidate_document, match as recompute_topology_match
from select_channel import normalize_profile, select


SCHEMA_VERSION = "3.1"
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
TOP_LEVEL_FIELDS = {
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
    "topology_match",
}
ASSESSMENT_FIELDS = {
    "evaluation_profile",
    "capability_fact_catalog",
    "candidate_fact_refs",
    "candidate_selection",
    "selected_candidate_id",
    "selected_topology",
    "strict_audits",
    "discrepancies",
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
    "binding_id",
    "path",
    "logical_fields",
    "write_operations",
    "read_operations",
}
RELATION_FIELDS = {"from", "to", "type", "operation_keys", "capabilities"}
MATCH_FIELDS = {
    "topology",
    "selected_candidate_id",
    "candidate_mappings",
    "blockers",
    "generated_by",
}
ROLE_TRAITS = {"scope", "container", "carrier"}
CONTAINS_CAPABILITIES = {"create_child", "list_children", "direct_get"}
OPERATION_GROUPS = {"create", "list", "get"}
CONDITIONAL_TEST_AUDITS = {
    "visibility_consistency",
    "pagination_contract",
    "listener_restart_recovery",
    "capacity_continuity",
}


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
        binding_id = field.get("binding_id")
        if not nonempty_string(binding_id):
            errors.append(f"{field_label}.binding_id must be a non-empty string")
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
    for field in ("protocol", "listener_name", "api_version"):
        if not nonempty_string(data.get(field)):
            errors.append(f"{field} must be a non-empty string")
    protocol = data.get("protocol")
    if isinstance(protocol, str) and protocol:
        if not PROTOCOL_PATTERN.fullmatch(protocol):
            errors.append("protocol must match ^[a-z][a-z0-9]*$")
        if any(term in protocol for term in FORBIDDEN_PROTOCOL_TERMS):
            errors.append("protocol contains a forbidden framework/role term")
        if re.search(r"v[0-9]+$", protocol):
            errors.append("protocol must not use a version suffix without a documented incompatibility")
    listener_name = data.get("listener_name")
    if isinstance(listener_name, str) and listener_name:
        if not LISTENER_NAME_PATTERN.fullmatch(listener_name):
            errors.append("listener_name must match ^Beacon[A-Za-z0-9]+$")
    if not isinstance(data.get("base_urls"), list) or not all(
        nonempty_string(item) for item in data.get("base_urls", [])
    ):
        errors.append("base_urls must be a string array")
    if not isinstance(data.get("analysis"), dict):
        errors.append("analysis must be an object")

    assessment = data.get("assessment")
    if not isinstance(assessment, dict):
        errors.append("assessment must be an object")
        assessment = {}
    else:
        exact_fields(assessment, ASSESSMENT_FIELDS, "assessment", errors)
        missing = ASSESSMENT_FIELDS - set(assessment)
        if missing:
            errors.append(
                "assessment missing fields: " + ", ".join(sorted(missing))
            )
    if not isinstance(assessment.get("evaluation_profile"), dict):
        errors.append("assessment.evaluation_profile must be an object")
    fact_catalog = assessment.get("capability_fact_catalog")
    if not isinstance(fact_catalog, dict):
        errors.append("assessment.capability_fact_catalog must be an object")
        fact_catalog = {}
    else:
        canonical_facts: dict[str, str] = {}
        for fact_id, fact in fact_catalog.items():
            label = f"assessment.capability_fact_catalog.{fact_id}"
            if not nonempty_string(fact_id) or not isinstance(fact, dict):
                errors.append(f"{label} must be an object with a non-empty ID")
                continue
            exact_fields(fact, {"capability", "value"}, label, errors)
            if fact.get("capability") not in {
                "Auth", "Read", "Write", "Address", "Persist",
                "Enumerate", "Capacity", "Rate",
            }:
                errors.append(f"{label}.capability is invalid")
            if not isinstance(fact.get("value"), dict):
                errors.append(f"{label}.value must be an object")
            else:
                canonical = json.dumps(
                    {"capability": fact.get("capability"), "value": fact["value"]},
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                )
                prior = canonical_facts.get(canonical)
                if prior is not None:
                    errors.append(
                        f"{label} duplicates capability fact {prior}; reuse its fact ID"
                    )
                else:
                    canonical_facts[canonical] = fact_id
    candidate_refs = assessment.get("candidate_fact_refs")
    if not isinstance(candidate_refs, dict):
        errors.append("assessment.candidate_fact_refs must be an object")
        candidate_refs = {}
    else:
        for candidate_key, refs in candidate_refs.items():
            if not nonempty_string(candidate_key):
                errors.append("assessment.candidate_fact_refs has an invalid candidate ID")
                continue
            ref_set = string_set_allow_empty(refs)
            if ref_set is None:
                errors.append(
                    f"assessment.candidate_fact_refs.{candidate_key} must be a unique string array"
                )
            elif not ref_set <= set(fact_catalog):
                errors.append(
                    f"assessment.candidate_fact_refs.{candidate_key} references unknown facts"
                )
    if not isinstance(assessment.get("candidate_selection"), dict):
        errors.append("assessment.candidate_selection must be an object")
    if not isinstance(assessment.get("strict_audits"), dict):
        errors.append("assessment.strict_audits must be an object")
    else:
        for name, audit in assessment["strict_audits"].items():
            label = f"assessment.strict_audits.{name}"
            if not isinstance(audit, dict):
                errors.append(f"{label} must be an object")
                continue
            status = audit.get("status")
            if status not in {"matched", "test_required", "unmatched"}:
                errors.append(f"{label}.status is invalid")
                continue
            unknowns = audit.get("unknowns")
            if not isinstance(unknowns, list) or not all(
                nonempty_string(item) for item in unknowns
            ):
                errors.append(f"{label}.unknowns must be a string array")
            if status == "matched" and unknowns != []:
                errors.append(f"{label} matched audit must have unknowns=[]")
            if status == "test_required":
                if name not in CONDITIONAL_TEST_AUDITS:
                    errors.append(f"{label} is not allowed to be test_required")
                if not isinstance(unknowns, list) or not unknowns:
                    errors.append(f"{label}.unknowns must be non-empty for test_required")
                for field in ("bounded_mitigations", "test_obligations"):
                    value = audit.get(field)
                    if not isinstance(value, list) or not value or not all(
                        nonempty_string(item) for item in value
                    ):
                        errors.append(
                            f"{label}.{field} must be a non-empty string array"
                        )
    if not isinstance(assessment.get("discrepancies"), list):
        errors.append("assessment.discrepancies must be an array")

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
        candidate_document = build_candidate_document(data, templates)
        candidate_ids = {
            item["candidate_id"] for item in candidate_document["candidates"]
        }
        extra_refs = set(candidate_refs) - candidate_ids
        if extra_refs:
            errors.append(
                "assessment.candidate_fact_refs contains unknown candidates: "
                + ", ".join(sorted(extra_refs))
            )
        profile = normalize_profile(data, None)
        expected_selection = select(candidate_document, data, profile)
        if assessment.get("candidate_selection") != expected_selection:
            errors.append("assessment.candidate_selection does not equal deterministic recomputation")
        if assessment.get("selected_candidate_id") != expected_selection.get(
            "selected_candidate_id"
        ):
            errors.append("assessment.selected_candidate_id is inconsistent")
        if assessment.get("selected_topology") != expected_selection.get(
            "selected_topology"
        ):
            errors.append("assessment.selected_topology is inconsistent")

        selected_topology = expected_selection.get("selected_topology")
        if isinstance(selected_topology, str):
            expected_match = recompute_topology_match(
                data,
                templates,
                selected_topology=selected_topology,
                selected_candidate_id=expected_selection.get("selected_candidate_id"),
            )
        else:
            expected_match = {
                "topology": None,
                "selected_candidate_id": None,
                "candidate_mappings": [],
                "blockers": expected_selection["blockers"],
                "generated_by": "deterministic_topology_matcher",
            }
        if topology_match != expected_match:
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
