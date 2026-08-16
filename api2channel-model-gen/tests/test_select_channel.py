import json
import hashlib
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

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
            "schema_version": "3.1",
            "platform": "synthetic",
            "protocol": "synthetic",
            "listener_name": "BeaconSynthetic",
            "api_version": "v1",
            "base_urls": ["https://example.invalid"],
            "analysis": {},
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
                            "binding_id": "small",
                            "path": "body.small",
                            "logical_fields": ["payload", "agent_id", "direction"],
                            "write_operations": ["create"],
                            "read_operations": ["list", "get"],
                        },
                        {
                            "binding_id": "large",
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
            "assessment": {
                "evaluation_profile": {
                    "minimum_safe_raw_bytes": 10240,
                    "minimum_round_trips_per_minute": 1.0,
                    "allow_test_required": True,
                },
                "capability_fact_catalog": {},
                "candidate_fact_refs": {},
                "candidate_selection": {},
                "selected_candidate_id": None,
                "selected_topology": None,
                "strict_audits": {},
                "discrepancies": [],
            },
        }
        self.candidate_document = build_candidate_document(
            self.api_match, self.templates
        )
        self.profile = {
            "minimum_safe_raw_bytes": 10240,
            "minimum_round_trips_per_minute": 1.0,
            "allow_test_required": True,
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

    def _install_evidence(self, api_match: dict, evidence: dict) -> None:
        catalog = {}
        refs = {}
        for candidate_id, dimensions in evidence.items():
            refs[candidate_id] = []
            for dimension, value in dimensions.items():
                digest = hashlib.sha256(
                    json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
                ).hexdigest()[:12]
                fact_id = f"{dimension.lower()}_{digest}"
                catalog.setdefault(
                    fact_id, {"capability": dimension, "value": value}
                )
                refs[candidate_id].append(fact_id)
        api_match["assessment"]["capability_fact_catalog"] = catalog
        api_match["assessment"]["candidate_fact_refs"] = refs

    def test_selects_maximum_capacity_across_all_topologies_and_bindings(self) -> None:
        evidence = {}
        capacities = {}
        for index, candidate in enumerate(self.candidate_document["candidates"]):
            capacity = 20000 + index
            capacities[candidate["candidate_id"]] = capacity
            evidence[candidate["candidate_id"]] = self._evidence(capacity)
        api_match = deepcopy(self.api_match)
        self._install_evidence(api_match, evidence)

        report = select(self.candidate_document, api_match, self.profile)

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
        api_match = deepcopy(self.api_match)
        self._install_evidence(api_match, evidence)

        report = select(self.candidate_document, api_match, self.profile)

        self.assertNotEqual(report["selected_candidate_id"], rejected)
        rejected_report = next(
            item for item in report["evaluations"] if item["candidate_id"] == rejected
        )
        self.assertEqual(
            rejected_report["capabilities"]["Persist"]["status"], "unmatched"
        )

    def test_missing_rate_target_defaults_to_one_trip_per_minute(self) -> None:
        candidate = self.candidate_document["candidates"][0]
        api_match = deepcopy(self.api_match)
        self._install_evidence(
            api_match, {candidate["candidate_id"]: self._evidence(20000)}
        )
        profile = normalize_profile(api_match, {})

        report = select(
            {
                **self.candidate_document,
                "candidate_count": 1,
                "candidates": [candidate],
            },
            api_match,
            profile,
        )

        self.assertEqual(report["selected_candidate_id"], candidate["candidate_id"])
        self.assertEqual(
            report["evaluations"][0]["capabilities"]["Rate"]["status"],
            "matched",
        )

    def test_unpublished_numeric_rate_is_test_required_and_selectable(self) -> None:
        candidate = self.candidate_document["candidates"][0]
        evidence = self._evidence(20000)
        evidence["Rate"] = {
            "bounded_backoff": True,
            "evidence": [{"url": "https://example.invalid/rate-limits"}],
        }
        api_match = deepcopy(self.api_match)
        self._install_evidence(api_match, {candidate["candidate_id"]: evidence})

        report = select(
            {**self.candidate_document, "candidate_count": 1, "candidates": [candidate]},
            api_match,
            self.profile,
        )

        rate = report["evaluations"][0]["capabilities"]["Rate"]
        self.assertEqual(rate["status"], "test_required")
        self.assertEqual(report["selected_candidate_id"], candidate["candidate_id"])

    def test_known_rate_above_one_trip_per_minute_is_matched(self) -> None:
        candidate = self.candidate_document["candidates"][0]
        evidence = self._evidence(20000)
        evidence["Rate"].update(
            {
                "limit_calls_per_minute": 25,
                "worst_case_calls_per_round_trip": 5,
            }
        )
        api_match = deepcopy(self.api_match)
        self._install_evidence(api_match, {candidate["candidate_id"]: evidence})

        report = select(
            {**self.candidate_document, "candidate_count": 1, "candidates": [candidate]},
            api_match,
            self.profile,
        )

        self.assertEqual(
            report["evaluations"][0]["capabilities"]["Rate"]["status"],
            "matched",
        )
        self.assertEqual(report["selected_candidate_id"], candidate["candidate_id"])

    def test_known_rate_below_one_trip_per_minute_is_unmatched(self) -> None:
        candidate = self.candidate_document["candidates"][0]
        evidence = self._evidence(20000)
        evidence["Rate"].update(
            {
                "limit_calls_per_minute": 4,
                "worst_case_calls_per_round_trip": 5,
            }
        )
        api_match = deepcopy(self.api_match)
        self._install_evidence(api_match, {candidate["candidate_id"]: evidence})

        report = select(
            {**self.candidate_document, "candidate_count": 1, "candidates": [candidate]},
            api_match,
            self.profile,
        )

        rate = report["evaluations"][0]["capabilities"]["Rate"]
        self.assertEqual(rate["status"], "unmatched")
        self.assertIsNone(report["selected_candidate_id"])
        self.assertTrue(any("below 1 round trip/minute" in item for item in rate["blockers"]))

    def test_explicit_zero_rate_is_unmatched(self) -> None:
        candidate = self.candidate_document["candidates"][0]
        evidence = self._evidence(20000)
        evidence["Rate"].update(
            {
                "limit_calls_per_minute": 0,
            }
        )
        api_match = deepcopy(self.api_match)
        self._install_evidence(api_match, {candidate["candidate_id"]: evidence})

        report = select(
            {**self.candidate_document, "candidate_count": 1, "candidates": [candidate]},
            api_match,
            self.profile,
        )

        self.assertEqual(
            report["evaluations"][0]["capabilities"]["Rate"]["status"],
            "unmatched",
        )

    def test_write_records_exact_candidate_and_keeps_api_match_valid(self) -> None:
        evidence = {
            candidate["candidate_id"]: self._evidence(20000 + index)
            for index, candidate in enumerate(self.candidate_document["candidates"])
        }
        api_match = deepcopy(self.api_match)
        self._install_evidence(api_match, evidence)
        report = select(self.candidate_document, api_match, self.profile)

        with tempfile.TemporaryDirectory() as directory:
            api_match_path = Path(directory) / "api_match.json"
            write_selection(
                api_match_path,
                api_match,
                self.templates,
                report,
            )
            written_match = json.loads(api_match_path.read_text(encoding="utf-8"))

        self.assertEqual(validate_api_match(written_match, self.templates), [])
        self.assertEqual(
            written_match["assessment"]["selected_candidate_id"],
            report["selected_candidate_id"],
        )
        self.assertEqual(len(written_match["topology_match"]["candidate_mappings"]), 1)
        self.assertEqual(
            written_match["topology_match"]["selected_candidate_id"],
            report["selected_candidate_id"],
        )

    def test_validator_rejects_duplicate_capability_facts(self) -> None:
        evidence = {
            candidate["candidate_id"]: self._evidence(20000)
            for candidate in self.candidate_document["candidates"]
        }
        api_match = deepcopy(self.api_match)
        self._install_evidence(api_match, evidence)
        report = select(self.candidate_document, api_match, self.profile)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "api_match.json"
            write_selection(path, api_match, self.templates, report)
            written = json.loads(path.read_text(encoding="utf-8"))
        fact_id, fact = next(
            iter(written["assessment"]["capability_fact_catalog"].items())
        )
        written["assessment"]["capability_fact_catalog"][fact_id + "_copy"] = deepcopy(fact)
        self.assertTrue(validate_api_match(written, self.templates))


if __name__ == "__main__":
    unittest.main()
