from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from validate_release_identity import REQUIRED_STRICT_AUDITS, validate


def api_info() -> dict:
    return {
        "schema_version": "1.6",
        "platform": "Example Platform",
        "protocol": "example",
        "listener_name": "BeaconExample",
        "api_version": "v1",
        "base_urls": ["https://api.example.invalid"],
        "feasibility": {
            "status": "pending",
            "feasible": False,
            "tier": None,
            "blockers": [],
            "strict_audits": {
                "pagination": {"status": "matched", "test_obligations": []}
            },
        },
        "auth": {},
        "credential_model": {},
        "selected_apis": {},
        "temporal_contract": {},
        "carrier_contract": {},
        "state_transitions": {},
        "ack_contract": {},
        "cleanup_contract": {},
        "durable_state_contract": {},
        "framework_identity_contract": {},
        "mock_contract": {},
    }


def api_match() -> dict:
    return {
        "schema_version": "3.1",
        "platform": "Example Platform",
        "protocol": "example",
        "listener_name": "BeaconExample",
    }


MODEL = """# Model

| field | value |
|---|---|
| platform | Example Platform |
| protocol | example |
| listener_name | BeaconExample |
"""


class ReleaseIdentityTests(unittest.TestCase):
    def run_validation(self, info: dict, match: dict | None = None) -> list[str]:
        with tempfile.TemporaryDirectory() as raw_dir:
            run_dir = Path(raw_dir)
            (run_dir / "api_info.json").write_text(
                json.dumps(info), encoding="utf-8"
            )
            (run_dir / "api_match.json").write_text(
                json.dumps(match if match is not None else api_match()), encoding="utf-8"
            )
            (run_dir / "communication_model.md").write_text(
                MODEL, encoding="utf-8"
            )
            return validate(run_dir)

    def test_accepts_compact_runtime_contract(self) -> None:
        self.assertEqual(self.run_validation(api_info()), [])

    def test_rejects_analysis_leak(self) -> None:
        info = copy.deepcopy(api_info())
        info["analysis"] = {}
        self.assertTrue(self.run_validation(info))

    def test_rejects_candidate_assessment_leak(self) -> None:
        info = copy.deepcopy(api_info())
        info["feasibility"]["candidate_selection"] = {}
        self.assertTrue(self.run_validation(info))

    def test_rejects_verbose_strict_audit(self) -> None:
        info = copy.deepcopy(api_info())
        info["feasibility"]["strict_audits"]["pagination"]["evidence"] = []
        self.assertTrue(self.run_validation(info))

    def test_accepts_final_audit_projection(self) -> None:
        info = api_info()
        info["feasibility"].update(
            {"status": "pass", "feasible": True, "tier": "proven_feasible"}
        )
        info["feasibility"]["strict_audits"] = {
            name: {"status": "matched", "test_obligations": []}
            for name in REQUIRED_STRICT_AUDITS
        }
        match = api_match()
        match["assessment"] = {
            "strict_audits": {
                name: {"status": "matched", "unknowns": []}
                for name in REQUIRED_STRICT_AUDITS
            }
        }
        self.assertEqual(self.run_validation(info, match), [])

    def test_rejects_inconsistent_final_audit_projection(self) -> None:
        info = api_info()
        info["feasibility"].update(
            {"status": "pass", "feasible": True, "tier": "proven_feasible"}
        )
        info["feasibility"]["strict_audits"] = {
            name: {"status": "matched", "test_obligations": []}
            for name in REQUIRED_STRICT_AUDITS
        }
        match = api_match()
        match["assessment"] = {
            "strict_audits": {
                name: {"status": "matched", "unknowns": []}
                for name in REQUIRED_STRICT_AUDITS
            }
        }
        info["feasibility"]["strict_audits"]["pagination_contract"]["status"] = (
            "test_required"
        )
        self.assertTrue(self.run_validation(info, match))

    def test_rejects_product_version_as_protocol(self) -> None:
        info = api_info()
        info["protocol"] = "YouTubeDataAPIv3"
        self.assertTrue(self.run_validation(info))

    def test_rejects_non_beacon_listener_name(self) -> None:
        info = api_info()
        info["listener_name"] = "YouTubeListener"
        self.assertTrue(self.run_validation(info))


if __name__ == "__main__":
    unittest.main()
