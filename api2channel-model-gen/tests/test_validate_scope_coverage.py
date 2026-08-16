#!/usr/bin/env python3
"""Regression tests for required and not-applicable scope modes."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "validate_scope_coverage.py"


def run_validator(data: dict) -> tuple[int, dict]:
    with tempfile.TemporaryDirectory() as temp_dir:
        path = Path(temp_dir) / "api_info.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        completed = subprocess.run(
            [sys.executable, str(SCRIPT), str(path)],
            check=False,
            capture_output=True,
            text=True,
        )
    return completed.returncode, json.loads(completed.stdout)


def scoped_sample() -> dict:
    evidence = "https://example.com/official/scopes"
    return {
        "selected_apis": {
            "create_item": {
                "required_scopes": [{"scope": "write", "evidence_url": evidence}]
            }
        },
        "auth": {
            "scope_mode": "required",
            "scopes": ["write"],
            "scope_hierarchy": [],
        },
    }


def scopeless_sample() -> dict:
    evidence = "https://example.com/official/api-auth"
    return {
        "selected_apis": {
            "create_item": {
                "scope_requirement": "not_applicable",
                "required_scopes": [],
                "scope_evidence_url": evidence,
            }
        },
        "auth": {
            "scope_mode": "not_applicable",
            "scope_not_applicable_reason": "The official API uses a direct API key and defines no authorization scopes.",
            "scope_not_applicable_evidence_url": evidence,
            "scopes": [],
            "scope_hierarchy": [],
        },
    }


class ValidateScopeCoverageTest(unittest.TestCase):
    def test_required_mode_remains_valid(self):
        code, result = run_validator(scoped_sample())
        self.assertEqual(code, 0)
        self.assertEqual(result["status"], "covered")

    def test_not_applicable_mode_is_valid_with_official_evidence(self):
        code, result = run_validator(scopeless_sample())
        self.assertEqual(code, 0)
        self.assertEqual(result["status"], "not_applicable")
        self.assertEqual(result["selected_operation_count"], 1)

    def test_not_applicable_mode_requires_platform_evidence(self):
        data = scopeless_sample()
        del data["auth"]["scope_not_applicable_evidence_url"]
        code, result = run_validator(data)
        self.assertEqual(code, 1)
        self.assertTrue(any("evidence_url" in error for error in result["schema_errors"]))

    def test_not_applicable_mode_rejects_operation_scope(self):
        data = scopeless_sample()
        data["selected_apis"]["create_item"]["required_scopes"] = ["write"]
        code, result = run_validator(data)
        self.assertEqual(code, 1)
        self.assertTrue(any("must be []" in error for error in result["schema_errors"]))

    def test_required_mode_still_rejects_empty_scopes(self):
        data = scoped_sample()
        data["selected_apis"]["create_item"]["required_scopes"] = []
        data["auth"]["scopes"] = []
        code, result = run_validator(data)
        self.assertEqual(code, 1)
        self.assertEqual(result["scope_mode"], "required")


if __name__ == "__main__":
    unittest.main()
