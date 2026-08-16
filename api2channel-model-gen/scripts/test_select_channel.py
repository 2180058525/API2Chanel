import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from match_topology import build_candidate_document
from select_channel import normalize_profile, select, write_selection
from validate_api_match import validate as validate_api_match


class EightCapabilitySelectionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.templates = json.loads(
            (Path(__file__).resolve().parent.parent / "references" / "four-topology-templates.json")
            .read_text(encoding="utf-8")
        )
        self.api_match = {
            "schema_version": "2.1",
            "platform": "synthetic",
            "resource_inventory": [
                {
                    "resource": "node",
                    "role_traits": ["scope", "container", "carrier"],
                    "stable_id": True,
                    "operations": ["create", "list", "get"],
                    "carrier_operations": {
                        "create": ["create"],
                        "list": ["list"],
                        "get": ["get"],
                    },
                    "carrier_fields": [
                        {
                            "path": "body.small",
                            "logical_fields": ["payload", "agent_id", "direction"],
                            "write_operations": ["create"],
                            "read_operations": ["list", "get"],
                        },
                        {
                            "path": "body.large",
                            "logical_fields": ["payload", "agent_id", "direction"],
                            "write_operations": ["create"],
                            "read_operations": ["list", "get"],
                        },
                    ],
                }
            ],
            "relations": [
                {
                    "from": "node",
                    "to": "node",
                    "type": "contains",
                    "operation_keys": ["create", "list", "get"],
                    "capabilities": ["create_child", "list_children", "direct_get"],
                }
            ],
        }
        self.candidate_document = build_candidate_document(
            self.api_match, self.templates
        )
        self.profile = {
            "minimum_safe_raw_bytes": 10240,
            "minimum_round_trips_per_minute": 10.0,
            "allow_test_required": False,
        }

    def _evidence(self, capacity: int) -> dict:
        source = [{"url": "https://example.invalid/contract"}]
        return {
            "Auth": {
                "programmable": True,
                "listener_supported": True,
                "agent_supported": True,
                "single_credential_set": True,
                "request_injection": True,
                "refresh_or_nonexpiring": True,
                "operation_keys": ["create", "list", "get"],
                "evidence": source,
            },
            "Read": {
                "bounded_read": True,
                "operation_keys": ["get"],
                "evidence": source,
            },
            "Write": {
                "create_or_modify": True,
                "operation_keys": ["create"],
                "evidence": source,
            },
            "Address": {
                "deterministic_scope": True,
                "stable_resource_id": True,
                "routing_metadata_visible": True,
                "operation_keys": ["list"],
                "evidence": source,
            },
            "Persist": {
                "survives_request_boundary": True,
                "read_after_write": True,
                "retention_sufficient": True,
                "bounded_visibility": True,
                "evidence": source,
            },
            "Enumerate": {
                "detects_new_items": True,
                "bounded_incremental_read": True,
                "pagination_complete": True,
                "stable_id_visible": True,
                "operation_keys": ["list"],
                "evidence": source,
            },
            "Capacity": {
                "safe_raw_payload_bytes": capacity,
                "objects_per_mib": 10,
                "api_calls_per_mib": 30,
                "evidence_status": "official_exact_limit",
                "evidence": source,
            },
            "Rate": {
                "limit_calls_per_minute": 100,
                "worst_case_calls_per_round_trip": 5,
                "reserve_ratio": 1.0,
                "bounded_backoff": True,
                "evidence": source,
            },
        }

    def test_selects_maximum_capacity_across_all_topologies_and_bindings(self) -> None:
        evidence = {}
        capacities = {}
        for index, candidate in enumerate(self.candidate_document["candidates"]):
            capacity = 20000 + index
            capacities[candidate["candidate_id"]] = capacity
            evidence[candidate["candidate_id"]] = self._evidence(capacity)
        api_info = {
            "platform": "synthetic",
            "feasibility": {"candidate_capability_evidence": evidence},
        }

        report = select(self.candidate_document, api_info, self.profile)

        expected = max(capacities, key=capacities.get)
        self.assertEqual(report["selected_candidate_id"], expected)
        self.assertEqual(
            report["eligible_candidate_count"], self.candidate_document["candidate_count"]
        )

    def test_rejects_a_higher_capacity_candidate_with_failed_persistence(self) -> None:
        evidence = {}
        candidates = self.candidate_document["candidates"]
        for candidate in candidates:
            evidence[candidate["candidate_id"]] = self._evidence(20000)
        rejected = candidates[-1]["candidate_id"]
        evidence[rejected] = self._evidence(999999)
        evidence[rejected]["Persist"]["read_after_write"] = False
        api_info = {
            "platform": "synthetic",
            "feasibility": {"candidate_capability_evidence": evidence},
        }

        report = select(self.candidate_document, api_info, self.profile)

        self.assertNotEqual(report["selected_candidate_id"], rejected)
        rejected_report = next(
            item for item in report["evaluations"] if item["candidate_id"] == rejected
        )
        self.assertEqual(
            rejected_report["capabilities"]["Persist"]["status"], "unmatched"
        )

    def test_missing_rate_threshold_keeps_rate_unknown(self) -> None:
        candidate = self.candidate_document["candidates"][0]
        api_info = {
            "platform": "synthetic",
            "feasibility": {
                "candidate_capability_evidence": {
                    candidate["candidate_id"]: self._evidence(20000)
                }
            },
        }
        profile = normalize_profile(api_info, {})

        report = select(
            {
                **self.candidate_document,
                "candidate_count": 1,
                "candidates": [candidate],
            },
            api_info,
            profile,
        )

        self.assertIsNone(report["selected_candidate_id"])
        self.assertEqual(
            report["evaluations"][0]["capabilities"]["Rate"]["status"],
            "unknown",
        )

    def test_write_records_exact_candidate_and_keeps_api_match_valid(self) -> None:
        evidence = {
            candidate["candidate_id"]: self._evidence(20000 + index)
            for index, candidate in enumerate(self.candidate_document["candidates"])
        }
        api_info = {
            "platform": "synthetic",
            "feasibility": {"candidate_capability_evidence": evidence},
        }
        report = select(self.candidate_document, api_info, self.profile)

        with tempfile.TemporaryDirectory() as directory:
            api_match_path = Path(directory) / "api_match.json"
            api_info_path = Path(directory) / "api_info.json"
            write_selection(
                api_match_path,
                api_info_path,
                self.api_match,
                api_info,
                self.templates,
                report,
            )
            written_match = json.loads(api_match_path.read_text(encoding="utf-8"))
            written_info = json.loads(api_info_path.read_text(encoding="utf-8"))

        self.assertEqual(validate_api_match(written_match, self.templates), [])
        self.assertEqual(
            written_info["feasibility"]["selected_candidate_id"],
            report["selected_candidate_id"],
        )


if __name__ == "__main__":
    unittest.main()
