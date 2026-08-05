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

    if api_match.get("platform") != canonical["platform"]:
        errors.append("api_match.json platform differs from api_info.json platform")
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
