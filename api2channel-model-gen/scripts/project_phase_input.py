#!/usr/bin/env python3
"""Project small, phase-specific views from api_match.json to stdout.

The projection is diagnostic/working context only and is never a fifth release
artifact.  It prevents later Model-Gen phases from repeatedly loading the full
research and candidate archive.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from match_topology import build_candidate_document, load_object


IDENTITY_FIELDS = (
    "schema_version",
    "platform",
    "protocol",
    "listener_name",
    "api_version",
    "base_urls",
)


def subset(value: Any, fields: tuple[str, ...]) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    return {field: value[field] for field in fields if field in value}


def project(data: dict[str, Any], phase: str, templates: dict[str, Any]) -> dict[str, Any]:
    result = {field: data.get(field) for field in IDENTITY_FIELDS}
    analysis = data.get("analysis", {})
    assessment = data.get("assessment", {})

    if phase == "resource-graph":
        result["analysis"] = subset(
            analysis,
            (
                "resource_catalog_coverage",
                "operation_index",
                "candidate_operation_contracts",
                "official_verification",
            ),
        )
        result["resource_inventory"] = data.get("resource_inventory", [])
        result["relations"] = data.get("relations", [])
    elif phase == "topology":
        result["analysis"] = subset(
            analysis,
            (
                "candidate_operation_contracts",
                "authentication_primitives",
                "official_verification",
            ),
        )
        result["resource_inventory"] = data.get("resource_inventory", [])
        result["relations"] = data.get("relations", [])
        result["candidate_document"] = build_candidate_document(data, templates)
        result["assessment"] = subset(
            assessment,
            (
                "evaluation_profile",
                "capability_fact_catalog",
                "candidate_fact_refs",
                "candidate_selection",
                "selected_candidate_id",
                "selected_topology",
            ),
        )
    elif phase == "credential":
        result["analysis"] = subset(
            analysis,
            (
                "authentication_primitives",
                "official_verification",
                "bootstrap_reachability",
            ),
        )
        result["topology_match"] = data.get("topology_match")
        result["assessment"] = subset(
            assessment,
            (
                "selected_candidate_id",
                "selected_topology",
                "strict_audits",
                "discrepancies",
            ),
        )
    else:
        raise ValueError(f"unsupported phase: {phase}")
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("api_match", type=Path)
    parser.add_argument(
        "--phase",
        required=True,
        choices=("resource-graph", "topology", "credential"),
    )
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
        print(json.dumps(project(data, args.phase, templates), ensure_ascii=False))
        return 0
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        print(f"PROJECTION ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
