from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

from project_phase_input import project


class PhaseProjectionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.templates = json.loads(
            (Path(__file__).resolve().parent.parent / "references" / "four-topology-templates.json")
            .read_text(encoding="utf-8")
        )
        self.data = {
            "schema_version": "3.1",
            "platform": "synthetic",
            "protocol": "synthetic",
            "listener_name": "BeaconSynthetic",
            "api_version": "v1",
            "base_urls": ["https://example.invalid"],
            "analysis": {
                "operation_index": [{"operation_key": "create"}],
                "candidate_operation_contracts": {"create": {}},
                "resource_catalog_coverage": {},
                "authentication_primitives": {"kind": "token"},
                "official_verification": {},
                "bootstrap_reachability": {},
            },
            "resource_inventory": [
                {
                    "resource": "node",
                    "role_traits": ["scope", "container", "carrier"],
                    "stable_id": True,
                    "operations": ["create", "list", "get"],
                    "carrier_operations": {
                        "create": ["create"], "list": ["list"], "get": ["get"]
                    },
                    "carrier_fields": [
                        {
                            "binding_id": "body",
                            "path": "body",
                            "logical_fields": ["payload", "agent_id", "direction"],
                            "write_operations": ["create"],
                            "read_operations": ["list", "get"],
                        }
                    ],
                }
            ],
            "relations": [
                {
                    "from": "node", "to": "node", "type": "contains",
                    "operation_keys": ["create", "list", "get"],
                    "capabilities": ["create_child", "list_children", "direct_get"],
                }
            ],
            "assessment": {
                "evaluation_profile": {}, "capability_fact_catalog": {},
                "candidate_fact_refs": {}, "candidate_selection": {},
                "selected_candidate_id": None, "selected_topology": None,
                "strict_audits": {}, "discrepancies": [],
            },
            "topology_match": None,
        }

    def test_topology_projection_omits_full_operation_index(self) -> None:
        value = project(self.data, "topology", self.templates)
        self.assertNotIn("operation_index", value["analysis"])
        self.assertGreater(value["candidate_document"]["candidate_count"], 0)

    def test_credential_projection_omits_resource_graph(self) -> None:
        value = project(self.data, "credential", self.templates)
        self.assertNotIn("resource_inventory", value)
        self.assertNotIn("candidate_operation_contracts", value["analysis"])


if __name__ == "__main__":
    unittest.main()
