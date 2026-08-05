#!/usr/bin/env python3
"""Validate that every consumed field in api_info.json declares its origin.

Each ``selected_apis.<operation>.consumed_fields`` entry must carry an explicit
``in`` origin so downstream stages never guess whether a field comes from the
response body, the request URL path, query parameters, the request body,
response headers, or local derivation.  A field that the platform does not echo
in the response body (for example ``chat_id`` on a get-by-id operation) must be
declared ``in: path`` with a URL-template placeholder; it is an error to mark it
``in: response`` with a ``data.*`` pointer (the get-chat regression), and it is
an error to omit ``in`` entirely.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


ALLOWED_ORIGINS = {"response", "path", "query", "header", "request", "derived"}


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _op_path(op: dict[str, Any]) -> str:
    path = op.get("path")
    return path if isinstance(path, str) else ""


def validate_consumed_fields(api_info: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    selected = api_info.get("selected_apis")
    if not isinstance(selected, dict) or not selected:
        return ["selected_apis must be a non-empty object"]

    for op_key, op in sorted(selected.items()):
        if not isinstance(op, dict):
            errors.append(f"{op_key}: operation must be an object")
            continue
        consumed = op.get("consumed_fields")
        if not isinstance(consumed, dict):
            continue
        path_template = _op_path(op)
        for field, spec in sorted(consumed.items()):
            if not isinstance(spec, dict):
                errors.append(f"{op_key}.consumed_fields.{field}: must be an object")
                continue
            origin = spec.get("in")
            if not _text(origin):
                errors.append(
                    f"{op_key}.consumed_fields.{field}: missing required 'in' "
                    f"origin ({', '.join(sorted(ALLOWED_ORIGINS))})"
                )
                continue
            if origin not in ALLOWED_ORIGINS:
                errors.append(
                    f"{op_key}.consumed_fields.{field}: invalid 'in'={origin!r}"
                )
                continue

            field_path = spec.get("path")
            field_path = field_path if isinstance(field_path, str) else ""
            data_pointer = field_path.startswith("data.")
            template = field_path.startswith("{") and field_path.endswith("}")

            if origin == "response":
                if not _text(field_path):
                    errors.append(
                        f"{op_key}.consumed_fields.{field}: in=response requires "
                        "a non-empty response-body path"
                    )
                elif field_path.startswith("{"):
                    errors.append(
                        f"{op_key}.consumed_fields.{field}: in=response cannot use "
                        f"a URL template placeholder ({field_path!r})"
                    )
            elif origin == "path":
                if not template:
                    errors.append(
                        f"{op_key}.consumed_fields.{field}: in=path requires a "
                        "URL-template placeholder path like '{chat_id}'"
                    )
                elif "{" + field_path.strip("{}") + "}" not in path_template:
                    errors.append(
                        f"{op_key}.consumed_fields.{field}: placeholder "
                        f"{field_path!r} is not present in operation path "
                        f"{path_template!r}"
                    )
            elif origin == "query":
                if data_pointer or field_path.startswith("{"):
                    errors.append(
                        f"{op_key}.consumed_fields.{field}: in=query must reference "
                        "a query parameter name, not a response-body pointer or URL "
                        "placeholder"
                    )
            elif origin == "request":
                if data_pointer or field_path.startswith("{"):
                    errors.append(
                        f"{op_key}.consumed_fields.{field}: in=request must "
                        "reference a request-side field, not a response-body pointer "
                        "or URL placeholder"
                    )
            elif origin == "header":
                if data_pointer or field_path.startswith("{"):
                    errors.append(
                        f"{op_key}.consumed_fields.{field}: in=header must "
                        "reference a header name, not a response-body pointer or "
                        "URL placeholder"
                    )
            elif origin == "derived":
                if data_pointer:
                    errors.append(
                        f"{op_key}.consumed_fields.{field}: in=derived must not "
                        "point into the response body"
                    )

            if data_pointer and origin != "response":
                errors.append(
                    f"{op_key}.consumed_fields.{field}: path {field_path!r} is a "
                    f"response-body pointer but in={origin!r}; only in=response may "
                    "consume response-body fields"
                )

        response_nesting = op.get("response_nesting")
        if _text(response_nesting) and "implicit" in response_nesting:
            implicit_fields = [
                field
                for field, spec in consumed.items()
                if isinstance(spec, dict) and spec.get("in") == "response"
            ]
            if implicit_fields:
                errors.append(
                    f"{op_key}: response_nesting marks a field implicit but "
                    f"{', '.join(implicit_fields)} is declared in=response"
                )
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("api_info", type=Path)
    args = parser.parse_args()
    try:
        api_info = json.loads(args.api_info.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"cannot read {args.api_info}: {exc}", file=sys.stderr)
        return 1
    errors = validate_consumed_fields(api_info)
    if errors:
        print("consumed_fields: invalid")
        for error in errors:
            print("  - " + error)
        return 1
    print("consumed_fields: valid")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
