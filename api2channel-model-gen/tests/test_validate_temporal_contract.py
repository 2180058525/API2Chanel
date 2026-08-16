from __future__ import annotations

import unittest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from validate_temporal_contract import validate_temporal_contract


def sample() -> dict:
    return {
        "selected_apis": {"list_items": {}},
        "temporal_contract": {
            "status": "required",
            "fields": [
                {"id": "created", "operation_key": "list_items", "path": "response.items[].created", "location": "response", "representation": "unix_epoch", "unit": "milliseconds", "timezone": "UTC", "source": "platform response"},
                {"id": "start", "operation_key": "list_items", "path": "request.query.start", "location": "request.query", "representation": "unix_epoch", "unit": "seconds", "timezone": "UTC", "source": "created high-water"},
                {"id": "end", "operation_key": "list_items", "path": "request.query.end or platform now", "location": "request.query", "representation": "unix_epoch", "unit": "seconds", "timezone": "UTC", "source": "platform default"},
            ],
            "conversions": [{"operation_key": "list_items", "source_field": "created", "target_field": "start", "formula": "floor(created/1000)-120", "rounding": "floor", "overflow": "reject"}],
            "relations": [{"operation_key": "list_items", "left_field": "start", "operator": "<=", "right_field": "end", "normalization": "seconds UTC", "on_violation": "HTTP 400 without state mutation"}],
            "oracle_cases": [
                {"name": "convert", "kind": "unit_conversion", "operation_key": "list_items", "variant": "response_robustness", "check": "temporal", "input": "13-digit milliseconds", "expected": "10-digit seconds"},
                {"name": "valid", "kind": "valid_boundary", "operation_key": "list_items", "variant": "response_robustness", "check": "temporal", "input": "start before end", "expected": "accepted"},
                {"name": "reverse", "kind": "reversed_range", "operation_key": "list_items", "variant": "response_robustness", "check": "temporal", "input": "start after end", "expected": "rejected"},
            ],
        },
    }


class TemporalContractTests(unittest.TestCase):
    def test_valid_contract(self) -> None:
        self.assertEqual(validate_temporal_contract(sample()), [])

    def test_missing_unit_and_reverse_case_fail(self) -> None:
        data = sample()
        data["temporal_contract"]["fields"][0]["unit"] = "seconds"
        data["temporal_contract"]["oracle_cases"] = data["temporal_contract"]["oracle_cases"][:2]
        errors = validate_temporal_contract(data)
        self.assertIn("temporal relations require a reversed_range oracle case", errors)

    def test_not_applicable_requires_reason(self) -> None:
        data = {"selected_apis": {}, "temporal_contract": {"status": "not_applicable", "fields": [], "conversions": [], "relations": [], "oracle_cases": []}}
        self.assertIn("not_applicable temporal_contract requires a reason", validate_temporal_contract(data))


if __name__ == "__main__":
    unittest.main()
