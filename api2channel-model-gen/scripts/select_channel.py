#!/usr/bin/env python3
"""Evaluate and deterministically select one channel from all topology candidates.

Algorithm 2 consumes Algorithm 1's exact candidates plus a deduplicated fact
catalog and per-candidate fact references from ``api_match.assessment``.  It checks
the eight-dimensional profile ``Auth, Read, Write, Address, Persist,
Enumerate, Capacity, Rate`` for every candidate before applying a stable
selection order.

The script never guesses missing platform facts.  Missing facts are reported
as ``unknown``; explicit contradictions or failed thresholds are
``unmatched``.  Only candidates whose eight dimensions are all ``matched``
are selectable by default.  A profile may opt into bounded ``test_required``
evidence for conditional experiments.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any, Iterable

from match_topology import (
    BASE_FIELDS,
    GENERATED_FIELD,
    build_candidate_document,
    candidate_id as recompute_candidate_id,
    load_object,
    match,
)


REPORT_SCHEMA_VERSION = "1.0"
DIMENSIONS = (
    "Auth",
    "Read",
    "Write",
    "Address",
    "Persist",
    "Enumerate",
    "Capacity",
    "Rate",
)
DEFAULT_MINIMUM_SAFE_RAW_BYTES = 10240
DEFAULT_MINIMUM_ROUND_TRIPS_PER_MINUTE = 1.0
PROVEN_CAPACITY_EVIDENCE = {
    "official_exact_limit",
    "official_lower_bound",
    "empirical_probe",
}
EVIDENCE_OBJECT_KEYS = {"url", "source", "probe_id", "observation", "reference"}


def nonempty_string(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def string_set(value: Any) -> set[str]:
    if not isinstance(value, list):
        return set()
    return {item for item in value if nonempty_string(item)}


def finite_number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def positive_number(value: Any) -> float | None:
    number = finite_number(value)
    return number if number is not None and number > 0 else None


def nonnegative_number(value: Any) -> float | None:
    number = finite_number(value)
    return number if number is not None and number >= 0 else None


def evidence_items(block: dict[str, Any]) -> list[Any]:
    value = block.get("evidence")
    if not isinstance(value, list):
        return []
    valid: list[Any] = []
    for item in value:
        if nonempty_string(item):
            valid.append(item)
            continue
        if not isinstance(item, dict):
            continue
        if any(
            key in EVIDENCE_OBJECT_KEYS
            and (nonempty_string(item[key]) or isinstance(item[key], (int, float)))
            for key in item
        ):
            valid.append(item)
    return valid


def obligations_complete(block: dict[str, Any]) -> bool:
    return bool(block.get("bounded_mitigations")) and bool(
        block.get("test_obligations")
    )


def capability_block(
    all_evidence: dict[str, Any], candidate_id: str, dimension: str
) -> dict[str, Any]:
    candidate_evidence = all_evidence.get(candidate_id, {})
    if not isinstance(candidate_evidence, dict):
        return {}
    for key in (dimension, dimension.lower()):
        value = candidate_evidence.get(key)
        if isinstance(value, dict):
            return value
    return {}


def result(
    status: str,
    checked_items: Iterable[str],
    blockers: Iterable[str] = (),
    evidence: Iterable[Any] = (),
    metrics: dict[str, Any] | None = None,
) -> dict[str, Any]:
    value: dict[str, Any] = {
        "status": status,
        "checked_items": sorted(set(checked_items)),
        "blockers": sorted(set(blockers)),
        "evidence": list(evidence),
    }
    if metrics:
        value["metrics"] = metrics
    return value


def required_flags(
    block: dict[str, Any],
    flags: Iterable[str],
    checked_items: list[str],
    blockers: list[str],
) -> None:
    for flag in flags:
        value = block.get(flag)
        checked_items.append(flag)
        if value is False:
            blockers.append(f"{flag}=false")
        elif value is not True:
            blockers.append(f"{flag} is not proven")


def covered_operation_keys(
    block: dict[str, Any], required: set[str], blockers: list[str]
) -> None:
    declared = string_set(block.get("operation_keys"))
    missing = sorted(required - declared)
    if missing:
        blockers.append("missing operation evidence: " + ", ".join(missing))


def finish_boolean_check(
    block: dict[str, Any], checked: list[str], blockers: list[str]
) -> dict[str, Any]:
    evidence = evidence_items(block)
    if not evidence:
        blockers.append("direct or empirical evidence is missing")
    if any(item.endswith("=false") for item in blockers):
        status = "unmatched"
    elif blockers:
        status = "unknown"
    else:
        status = "matched"
    return result(status, checked, blockers, evidence)


def operation_groups(candidate: dict[str, Any]) -> dict[str, set[str]]:
    raw = candidate.get("operation_groups", {})
    if not isinstance(raw, dict):
        return {"create": set(), "list": set(), "get": set()}
    return {
        group: string_set(raw.get(group)) for group in ("create", "list", "get")
    }


def evaluate_auth(candidate: dict[str, Any], block: dict[str, Any]) -> dict[str, Any]:
    groups = operation_groups(candidate)
    required_operations = set().union(*groups.values())
    checked: list[str] = []
    blockers: list[str] = []
    required_flags(
        block,
        (
            "programmable",
            "listener_supported",
            "agent_supported",
            "single_credential_set",
            "request_injection",
            "refresh_or_nonexpiring",
        ),
        checked,
        blockers,
    )
    covered_operation_keys(block, required_operations, blockers)
    return finish_boolean_check(block, checked, blockers)


def evaluate_read(candidate: dict[str, Any], block: dict[str, Any]) -> dict[str, Any]:
    get_operations = operation_groups(candidate)["get"]
    payload_reads = {
        operation
        for field in candidate.get("carrier_field_mappings", [])
        if "payload" in string_set(field.get("logical_fields"))
        for operation in string_set(field.get("read_operations"))
    }
    checked = ["structural_get_operations", "payload_read_mapping"]
    blockers: list[str] = []
    if not get_operations:
        blockers.append("candidate has no direct-get/read operation")
    if not get_operations <= payload_reads:
        blockers.append("payload is not readable through every required get operation")
    required_flags(block, ("bounded_read",), checked, blockers)
    covered_operation_keys(block, get_operations, blockers)
    return finish_boolean_check(block, checked, blockers)


def evaluate_write(candidate: dict[str, Any], block: dict[str, Any]) -> dict[str, Any]:
    create_operations = operation_groups(candidate)["create"]
    payload_writes = {
        operation
        for field in candidate.get("carrier_field_mappings", [])
        if "payload" in string_set(field.get("logical_fields"))
        for operation in string_set(field.get("write_operations"))
    }
    checked = ["structural_create_operations", "payload_write_mapping"]
    blockers: list[str] = []
    if not create_operations:
        blockers.append("candidate has no create/write operation")
    if not create_operations <= payload_writes:
        blockers.append("payload is not writable through every required create operation")
    required_flags(block, ("create_or_modify",), checked, blockers)
    covered_operation_keys(block, create_operations, blockers)
    return finish_boolean_check(block, checked, blockers)


def evaluate_address(candidate: dict[str, Any], block: dict[str, Any]) -> dict[str, Any]:
    checked = ["stable_candidate_identity", "closed_contains_path"]
    blockers: list[str] = []
    if recompute_candidate_id(candidate) != candidate.get("candidate_id"):
        blockers.append("candidate_id does not match candidate content")
    if not candidate.get("contains_edges"):
        blockers.append("candidate has no structural contains proof")
    required_flags(
        block,
        ("deterministic_scope", "stable_resource_id", "routing_metadata_visible"),
        checked,
        blockers,
    )
    covered_operation_keys(block, operation_groups(candidate)["list"], blockers)
    return finish_boolean_check(block, checked, blockers)


def evaluate_persist(candidate: dict[str, Any], block: dict[str, Any]) -> dict[str, Any]:
    del candidate
    checked: list[str] = []
    blockers: list[str] = []
    required_flags(
        block,
        (
            "survives_request_boundary",
            "read_after_write",
            "retention_sufficient",
            "bounded_visibility",
        ),
        checked,
        blockers,
    )
    return finish_boolean_check(block, checked, blockers)


def evaluate_enumerate(
    candidate: dict[str, Any], block: dict[str, Any]
) -> dict[str, Any]:
    list_operations = operation_groups(candidate)["list"]
    checked = ["structural_list_operations"]
    blockers: list[str] = []
    if not list_operations:
        blockers.append("candidate has no list/search operation")
    required_flags(
        block,
        (
            "detects_new_items",
            "bounded_incremental_read",
            "pagination_complete",
            "stable_id_visible",
        ),
        checked,
        blockers,
    )
    covered_operation_keys(block, list_operations, blockers)
    return finish_boolean_check(block, checked, blockers)


def evaluate_capacity(block: dict[str, Any], profile: dict[str, Any]) -> dict[str, Any]:
    checked = ["safe_raw_payload_bytes", "capacity_evidence_status"]
    blockers: list[str] = []
    evidence = evidence_items(block)
    safe_bytes = positive_number(block.get("safe_raw_payload_bytes"))
    minimum = profile["minimum_safe_raw_bytes"]
    evidence_status = block.get("evidence_status")
    metrics = {
        "safe_raw_payload_bytes": safe_bytes,
        "minimum_safe_raw_bytes": minimum,
        "objects_per_mib": finite_number(block.get("objects_per_mib")),
        "api_calls_per_mib": finite_number(block.get("api_calls_per_mib")),
        "evidence_status": evidence_status,
    }
    if safe_bytes is None:
        blockers.append("safe_raw_payload_bytes is missing")
    elif safe_bytes < minimum:
        blockers.append(
            f"safe_raw_payload_bytes {safe_bytes:g} is below {minimum:g}"
        )
    if not evidence:
        blockers.append("capacity evidence is missing")

    if safe_bytes is not None and safe_bytes < minimum:
        status = "unmatched"
    elif evidence_status in PROVEN_CAPACITY_EVIDENCE and not blockers:
        status = "matched"
    elif (
        evidence_status == "secondary_lower_bound"
        and not blockers
        and obligations_complete(block)
    ):
        status = "test_required"
    else:
        if evidence_status not in PROVEN_CAPACITY_EVIDENCE | {"secondary_lower_bound"}:
            blockers.append("capacity evidence_status is missing or unsupported")
        elif evidence_status == "secondary_lower_bound" and not obligations_complete(block):
            blockers.append("secondary evidence lacks bounded test obligations")
        status = "unknown"
    return result(status, checked, blockers, evidence, metrics)


def calculate_rate(block: dict[str, Any]) -> tuple[float | None, list[str]]:
    blockers: list[str] = []
    reserve_ratio = finite_number(block.get("reserve_ratio"))
    if reserve_ratio is None:
        reserve_ratio = 1.0
    if not 0 < reserve_ratio <= 1:
        blockers.append("reserve_ratio must be in (0, 1]")
        return None, blockers

    global_limit = nonnegative_number(block.get("limit_calls_per_minute"))
    global_cost = positive_number(block.get("worst_case_calls_per_round_trip"))
    throughput_bounds: list[float] = []
    if global_limit is not None or global_cost is not None:
        if global_limit is None or global_cost is None:
            blockers.append("global rate limit and round-trip cost must be provided together")
        else:
            throughput_bounds.append(global_limit * reserve_ratio / global_cost)

    limits = block.get("operation_limits_per_minute")
    costs = block.get("worst_case_operation_calls_per_round_trip")
    if isinstance(limits, dict) or isinstance(costs, dict):
        if not isinstance(limits, dict) or not isinstance(costs, dict) or not costs:
            blockers.append("per-operation rate limits and costs must be non-empty objects")
        else:
            total_cost = 0.0
            for operation, raw_cost in costs.items():
                cost = positive_number(raw_cost)
                if cost is None:
                    blockers.append(f"invalid round-trip call cost for {operation}")
                    continue
                total_cost += cost
                limit = nonnegative_number(limits.get(operation))
                if limit is not None:
                    throughput_bounds.append(limit * reserve_ratio / cost)
                elif "*" not in limits:
                    blockers.append(f"missing rate limit for {operation}")
            shared_limit = nonnegative_number(limits.get("*"))
            if shared_limit is not None and total_cost > 0:
                throughput_bounds.append(shared_limit * reserve_ratio / total_cost)

    return (min(throughput_bounds) if throughput_bounds else None), blockers


def evaluate_rate(block: dict[str, Any], profile: dict[str, Any]) -> dict[str, Any]:
    checked = [
        "rate_limit",
        "worst_case_calls_per_round_trip",
        "reserve_ratio",
        "bounded_backoff",
    ]
    evidence = evidence_items(block)
    throughput, blockers = calculate_rate(block)
    minimum = profile["minimum_round_trips_per_minute"]
    metrics = {
        "sustainable_round_trips_per_minute": throughput,
        "minimum_round_trips_per_minute": minimum,
    }
    below_minimum = throughput is not None and throughput < minimum
    if below_minimum:
        blockers.append(
            f"sustainable rate {throughput:g} is below {minimum:g} round trip/minute"
        )
    if block.get("bounded_backoff") is False:
        blockers.append("bounded_backoff=false")
    elif block.get("bounded_backoff") is not True:
        blockers.append("bounded_backoff is not proven")
    if not evidence:
        blockers.append("rate evidence is missing")

    if below_minimum or "bounded_backoff=false" in blockers:
        status = "unmatched"
    elif blockers:
        status = "unknown"
    elif throughput is None:
        status = "test_required"
    else:
        status = "matched"
    return result(status, checked, blockers, evidence, metrics)


def normalize_profile(api_match: dict[str, Any], supplied: dict[str, Any] | None) -> dict[str, Any]:
    assessment = api_match.get("assessment", {})
    embedded = (
        assessment.get("evaluation_profile", {})
        if isinstance(assessment, dict)
        else {}
    )
    raw = supplied if supplied is not None else embedded
    if not isinstance(raw, dict):
        raise ValueError("evaluation profile must be an object")
    minimum_bytes = positive_number(
        raw.get("minimum_safe_raw_bytes", DEFAULT_MINIMUM_SAFE_RAW_BYTES)
    )
    if minimum_bytes is None:
        raise ValueError("minimum_safe_raw_bytes must be positive")
    minimum_rate = positive_number(
        raw.get(
            "minimum_round_trips_per_minute",
            DEFAULT_MINIMUM_ROUND_TRIPS_PER_MINUTE,
        )
    )
    if minimum_rate != DEFAULT_MINIMUM_ROUND_TRIPS_PER_MINUTE:
        raise ValueError("minimum_round_trips_per_minute must be exactly 1")
    allow_test_required = raw.get("allow_test_required", True)
    if not isinstance(allow_test_required, bool):
        raise ValueError("allow_test_required must be boolean")
    return {
        "minimum_safe_raw_bytes": int(minimum_bytes),
        "minimum_round_trips_per_minute": minimum_rate,
        "allow_test_required": allow_test_required,
    }


def candidate_evidence(api_match: dict[str, Any]) -> dict[str, Any]:
    assessment = api_match.get("assessment", {})
    if not isinstance(assessment, dict):
        return {}
    catalog = assessment.get("capability_fact_catalog", {})
    candidate_refs = assessment.get("candidate_fact_refs", {})
    if not isinstance(catalog, dict) or not isinstance(candidate_refs, dict):
        return {}

    result: dict[str, dict[str, Any]] = {}
    for candidate_id, refs in candidate_refs.items():
        if not isinstance(candidate_id, str) or not isinstance(refs, list):
            raise ValueError("candidate_fact_refs must map candidate IDs to fact-ID arrays")
        dimensions: dict[str, Any] = {}
        for fact_id in refs:
            if not isinstance(fact_id, str) or fact_id not in catalog:
                raise ValueError(f"candidate {candidate_id} references unknown fact {fact_id!r}")
            fact = catalog[fact_id]
            if not isinstance(fact, dict):
                raise ValueError(f"capability fact {fact_id} must be an object")
            dimension = fact.get("capability")
            value = fact.get("value")
            if dimension not in DIMENSIONS or not isinstance(value, dict):
                raise ValueError(
                    f"capability fact {fact_id} must define capability and object value"
                )
            if dimension in dimensions:
                raise ValueError(
                    f"candidate {candidate_id} references multiple {dimension} facts"
                )
            dimensions[dimension] = value
        result[candidate_id] = dimensions
    return result


def evaluate_candidate(
    candidate: dict[str, Any], all_evidence: dict[str, Any], profile: dict[str, Any]
) -> dict[str, Any]:
    candidate_key = candidate["candidate_id"]
    capabilities = {
        "Auth": evaluate_auth(candidate, capability_block(all_evidence, candidate_key, "Auth")),
        "Read": evaluate_read(candidate, capability_block(all_evidence, candidate_key, "Read")),
        "Write": evaluate_write(candidate, capability_block(all_evidence, candidate_key, "Write")),
        "Address": evaluate_address(candidate, capability_block(all_evidence, candidate_key, "Address")),
        "Persist": evaluate_persist(candidate, capability_block(all_evidence, candidate_key, "Persist")),
        "Enumerate": evaluate_enumerate(candidate, capability_block(all_evidence, candidate_key, "Enumerate")),
        "Capacity": evaluate_capacity(capability_block(all_evidence, candidate_key, "Capacity"), profile),
        "Rate": evaluate_rate(capability_block(all_evidence, candidate_key, "Rate"), profile),
    }
    statuses = {name: capabilities[name]["status"] for name in DIMENSIONS}
    acceptable = {"matched"}
    if profile["allow_test_required"]:
        acceptable.add("test_required")
    eligible = all(status in acceptable for status in statuses.values())
    blockers = [
        f"{name}: {message}"
        for name in DIMENSIONS
        for message in capabilities[name]["blockers"]
        if capabilities[name]["status"] not in acceptable
    ]
    for name in DIMENSIONS:
        status = capabilities[name]["status"]
        if status not in acceptable and not capabilities[name]["blockers"]:
            blockers.append(f"{name}: status {status} is not allowed by the profile")
    return {
        "candidate_id": candidate_key,
        "topology": candidate["topology"],
        "role_mapping": candidate["role_mapping"],
        "carrier_field_mappings": candidate["carrier_field_mappings"],
        "capabilities": capabilities,
        "capability_vector": statuses,
        "eligible": eligible,
        "blockers": blockers,
    }


def ranking_key(
    evaluation: dict[str, Any], candidates_by_id: dict[str, dict[str, Any]]
) -> tuple[Any, ...]:
    candidate = candidates_by_id[evaluation["candidate_id"]]
    capabilities = evaluation["capabilities"]
    capacity = capabilities["Capacity"].get("metrics", {})
    rate = capabilities["Rate"].get("metrics", {})
    test_required_count = sum(
        item["status"] == "test_required" for item in capabilities.values()
    )
    safe_bytes = finite_number(capacity.get("safe_raw_payload_bytes")) or 0.0
    round_trips = finite_number(rate.get("sustainable_round_trips_per_minute")) or 0.0
    calls_per_mib = finite_number(capacity.get("api_calls_per_mib"))
    objects_per_mib = finite_number(capacity.get("objects_per_mib"))
    return (
        test_required_count,
        -safe_bytes,
        -round_trips,
        calls_per_mib if calls_per_mib is not None else math.inf,
        objects_per_mib if objects_per_mib is not None else math.inf,
        candidate["topology_rank"],
        candidate["candidate_id"],
    )


def compact_evaluation(evaluation: dict[str, Any]) -> dict[str, Any]:
    """Keep selection facts without duplicating candidates or evidence catalogs."""
    capabilities: dict[str, Any] = {}
    for name in DIMENSIONS:
        source = evaluation["capabilities"][name]
        item: dict[str, Any] = {
            "status": source["status"],
            "blockers": source.get("blockers", []),
        }
        if source.get("metrics"):
            item["metrics"] = source["metrics"]
        capabilities[name] = item
    return {
        "candidate_id": evaluation["candidate_id"],
        "topology": evaluation["topology"],
        "capabilities": capabilities,
        "capability_vector": evaluation["capability_vector"],
        "eligible": evaluation["eligible"],
        "blockers": evaluation["blockers"],
    }


def select(
    candidate_document: dict[str, Any], api_match: dict[str, Any], profile: dict[str, Any]
) -> dict[str, Any]:
    candidates = candidate_document.get("candidates")
    if not isinstance(candidates, list):
        raise ValueError("candidate document must contain a candidates array")
    candidates_by_id: dict[str, dict[str, Any]] = {}
    for candidate in candidates:
        if not isinstance(candidate, dict) or not nonempty_string(candidate.get("candidate_id")):
            raise ValueError("every candidate must have a candidate_id")
        identifier = candidate["candidate_id"]
        if identifier in candidates_by_id:
            raise ValueError(f"duplicate candidate_id: {identifier}")
        if recompute_candidate_id(candidate) != identifier:
            raise ValueError(f"candidate content does not match {identifier}")
        candidates_by_id[identifier] = candidate

    all_evidence = candidate_evidence(api_match)
    evaluations = [
        evaluate_candidate(candidate, all_evidence, profile) for candidate in candidates
    ]
    eligible = [item for item in evaluations if item["eligible"]]
    selected = min(eligible, key=lambda item: ranking_key(item, candidates_by_id)) if eligible else None
    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "platform": candidate_document.get("platform"),
        "profile": profile,
        "candidate_count": len(candidates),
        "eligible_candidate_count": len(eligible),
        "selected_candidate_id": selected["candidate_id"] if selected else None,
        "selected_topology": selected["topology"] if selected else None,
        "selection_rule": (
            "all_8_capabilities_then_fewer_test_required_then_max_capacity_then_"
            "max_rate_then_min_calls_then_min_objects_then_topology_rank_then_candidate_id"
        ),
        "evaluations": [compact_evaluation(item) for item in evaluations],
        "blockers": []
        if selected
        else ["no candidate satisfies the eight-capability evaluation profile"],
        "generated_by": "deterministic_eight_capability_selector",
    }


def load_candidate_document(
    path: Path | None, api_match: dict[str, Any], templates: dict[str, Any]
) -> dict[str, Any]:
    expected = build_candidate_document(api_match, templates)
    if path is None:
        return expected
    supplied = load_object(path)
    if supplied != expected:
        raise ValueError("candidate document does not equal deterministic recomputation")
    return supplied


def write_selection(
    api_match_path: Path,
    api_match: dict[str, Any],
    templates: dict[str, Any],
    report: dict[str, Any],
) -> None:
    selected_id = report["selected_candidate_id"]
    selected_topology = report["selected_topology"]
    if selected_id and selected_topology:
        topology_match = match(
            api_match,
            templates,
            selected_topology=selected_topology,
            selected_candidate_id=selected_id,
        )
    else:
        topology_match = {
            "topology": None,
            "selected_candidate_id": None,
            "candidate_mappings": [],
            "blockers": report["blockers"],
            "generated_by": "deterministic_topology_matcher",
        }
    output_match = {field: api_match[field] for field in BASE_FIELDS}
    output_match[GENERATED_FIELD] = topology_match

    assessment = output_match.get("assessment")
    if not isinstance(assessment, dict):
        assessment = {}
        output_match["assessment"] = assessment
    assessment["candidate_selection"] = report
    assessment["selected_candidate_id"] = selected_id
    assessment["selected_topology"] = selected_topology

    api_match_path.write_text(
        json.dumps(output_match, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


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
    parser.add_argument(
        "--candidates",
        type=Path,
        help="optional Algorithm-1 output; it is verified by deterministic recomputation",
    )
    parser.add_argument("--profile", type=Path, help="optional evaluation profile JSON")
    parser.add_argument("--output", type=Path, help="optional selection-report path")
    parser.add_argument(
        "--write",
        action="store_true",
        help="write selected topology and exact selection report to api_match",
    )
    args = parser.parse_args()

    try:
        api_match = load_object(args.api_match)
        templates = load_object(args.templates)
        supplied_profile = load_object(args.profile) if args.profile else None
        profile = normalize_profile(api_match, supplied_profile)
        candidates = load_candidate_document(args.candidates, api_match, templates)
        report = select(candidates, api_match, profile)
        rendered = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
        if args.output:
            args.output.write_text(rendered, encoding="utf-8")
        else:
            print(rendered, end="")
        if args.write:
            write_selection(
                args.api_match,
                api_match,
                templates,
                report,
            )
        return 0 if report["selected_candidate_id"] else 2
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        print(f"SELECTION ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
