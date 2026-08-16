#!/usr/bin/env python3
"""Validate authorization scope coverage for an api_info.json contract.

Semantics (`auth.scope_mode`):
1. `required` (the default for backward compatibility) keeps the existing
   OR-list + downward-closure rules unchanged.
2. `not_applicable` is only valid when official evidence establishes that the
   selected API family does not use authorization scopes. Every selected
   operation must explicitly declare `scope_requirement=not_applicable`, carry
   a direct official `scope_evidence_url`, and use `required_scopes=[]`.
3. In `required` mode, every selected operation must declare a non-empty
   `required_scopes` OR-list (any one authorizes the endpoint), each entry
   backed by official evidence.
4. auth.scopes is the FINAL granted/requested scope set (what auth_setup.md
   authorization URL requests and what runtime token validation must accept).
5. auth.scope_hierarchy edges {superset -> subset} encode the platform's
   documented scope subsumption (a higher-scope covers the lower-scope), each
   edge backed by official evidence.
6. effective(auth.scopes) = downward closure of the granted set under the
   hierarchy. A selected operation is covered iff
   effective(auth.scopes) intersect required_scopes is non-empty.
7. Unknown relations are never assumed: an operation whose required scope is
   neither granted exactly nor reachable through a documented hierarchy edge is
   reported as uncovered (fail-closed).

Exit code 0 only when the schema checks pass and every selected operation is
covered.

Usage:
    python validate_scope_coverage.py <api_info.json>
"""

import json
import sys


SCOPE_MODES = {"required", "not_applicable"}


def is_direct_url(value: object) -> bool:
    return isinstance(value, str) and value.startswith(("https://", "http://"))


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: python validate_scope_coverage.py <api_info.json>")
        return 2

    path = sys.argv[1]
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)

    errors: list = []
    warnings: list = []

    auth = data.get("auth")
    if not isinstance(auth, dict):
        errors.append("auth must be an object")
        auth = {}
    scope_mode = auth.get("scope_mode", "required")
    if scope_mode not in SCOPE_MODES:
        errors.append("auth.scope_mode must be required or not_applicable")
        scope_mode = "required"
    scope_not_applicable = scope_mode == "not_applicable"

    if scope_not_applicable:
        if not isinstance(auth.get("scope_not_applicable_reason"), str) or not auth.get(
            "scope_not_applicable_reason", ""
        ).strip():
            errors.append(
                "auth.scope_not_applicable_reason must be non-empty when "
                "auth.scope_mode=not_applicable"
            )
        if not is_direct_url(auth.get("scope_not_applicable_evidence_url")):
            errors.append(
                "auth.scope_not_applicable_evidence_url must be a direct official "
                "HTTP(S) URL when auth.scope_mode=not_applicable"
            )

    selected = data.get("selected_apis")
    if not isinstance(selected, dict) or not selected:
        errors.append("selected_apis must be a non-empty object keyed by operation_key")
        selected = {}

    ops: list = []
    for key, op in selected.items():
        if not isinstance(op, dict):
            errors.append(f"selected_apis.{key} must be an object")
            continue
        req = op.get("required_scopes")
        if scope_not_applicable:
            if req != []:
                errors.append(
                    f"selected_apis.{key}.required_scopes must be [] when "
                    "auth.scope_mode=not_applicable"
                )
            if op.get("scope_requirement") != "not_applicable":
                errors.append(
                    f"selected_apis.{key}.scope_requirement must be "
                    "not_applicable when auth.scope_mode=not_applicable"
                )
            if not is_direct_url(op.get("scope_evidence_url")):
                errors.append(
                    f"selected_apis.{key}.scope_evidence_url must be a direct "
                    "official HTTP(S) URL"
                )
            continue
        if not isinstance(req, list) or not req:
            errors.append(
                f"selected_apis.{key}.required_scopes must be a non-empty list "
                f"(official OR-list with evidence); found {req!r}"
            )
            continue
        scopes = set()
        for entry in req:
            if isinstance(entry, str) and entry:
                scopes.add(entry)
            elif isinstance(entry, dict):
                scope = entry.get("scope")
                if not isinstance(scope, str) or not scope:
                    errors.append(
                        f"selected_apis.{key}.required_scopes entry must carry "
                        f"a non-empty scope string: {entry!r}"
                    )
                    continue
                scopes.add(scope)
                if not entry.get("evidence_url"):
                    warnings.append(
                        f"selected_apis.{key}.required_scopes[{scope}] lacks "
                        f"evidence_url (official endpoint scope matrix required)"
                    )
            else:
                errors.append(
                    f"selected_apis.{key}.required_scopes entries must be scope "
                    f"strings or {{scope, evidence_url}} objects"
                )
        if scopes:
            ops.append((key, scopes))

    granted_raw = auth.get("scopes")
    if scope_not_applicable:
        if granted_raw != []:
            errors.append(
                "auth.scopes must be [] when auth.scope_mode=not_applicable"
            )
        granted_raw = []
    elif not isinstance(granted_raw, list) or not granted_raw:
        errors.append(
            "auth.scopes must be a non-empty list: the final granted (requested) "
            "scope set that covers every selected operation"
        )
        granted_raw = []
    if not all(isinstance(s, str) and s for s in granted_raw):
        errors.append("auth.scopes entries must be non-empty scope strings")
    granted = set(granted_raw)

    hierarchy = auth.get("scope_hierarchy")
    if scope_not_applicable and hierarchy != []:
        errors.append(
            "auth.scope_hierarchy must be [] when auth.scope_mode=not_applicable"
        )
        hierarchy = []
    if hierarchy is None:
        warnings.append(
            "auth.scope_hierarchy missing; coverage will require exact matches only"
        )
        hierarchy = []
    if not isinstance(hierarchy, list):
        errors.append("auth.scope_hierarchy must be a list of {superset, subset, evidence_url?}")
        hierarchy = []

    edges: list = []
    for i, e in enumerate(hierarchy):
        if not isinstance(e, dict):
            errors.append(f"auth.scope_hierarchy[{i}] must be an object")
            continue
        sup, sub = e.get("superset"), e.get("subset")
        if not isinstance(sup, str) or not sup or not isinstance(sub, str) or not sub:
            errors.append(
                f"auth.scope_hierarchy[{i}] requires non-empty superset and subset"
            )
            continue
        edges.append((sup, sub))
        if not e.get("evidence_url"):
            warnings.append(
                f"auth.scope_hierarchy[{i}] edge {sup} -> {sub} lacks evidence_url "
                f"(official scope matrix required)"
            )

    # Acyclicity: an edge superset -> subset must never allow a path back up.
    graph: dict = {}
    for sup, sub in edges:
        graph.setdefault(sup, []).append(sub)

    visiting: set = set()
    visited: set = set()

    def has_cycle(node: str) -> bool:
        if node in visiting:
            return True
        if node in visited:
            return False
        visiting.add(node)
        for nxt in graph.get(node, []):
            if has_cycle(nxt):
                return True
        visiting.discard(node)
        visited.add(node)
        return False

    for sup in list(graph):
        if has_cycle(sup):
            errors.append(f"auth.scope_hierarchy contains a cycle reachable from {sup}")
            break

    # Downward closure: a granted superset brings its documented subsets along.
    effective = set(granted)
    changed = True
    while changed:
        changed = False
        for sup, sub in edges:
            if sup in effective and sub not in effective:
                effective.add(sub)
                changed = True

    uncovered = []
    for key, req in ops:
        if not (effective & req):
            uncovered.append(
                {
                    "operation_key": key,
                    "required_scopes": sorted(req),
                    "effective_scopes": sorted(effective),
                }
            )

    ok = not errors and not uncovered
    result = {
        "ok": ok,
        "status": (
            "not_applicable"
            if ok and scope_not_applicable
            else ("covered" if ok else ("uncovered" if not errors else "invalid"))
        ),
        "scope_mode": scope_mode,
        "selected_operation_count": len(selected) if scope_not_applicable else len(ops),
        "granted_scopes": sorted(granted),
        "hierarchy_edges": [f"{sup} -> {sub}" for sup, sub in edges],
        "effective_scopes": sorted(effective),
        "uncovered_operations": uncovered,
        "schema_errors": errors,
        "warnings": warnings,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
