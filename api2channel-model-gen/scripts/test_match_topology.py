import unittest
import sys
import json
from copy import deepcopy
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from match_topology import (
    build_candidate_document,
    enumerate_topology_matches,
    match,
    select_carrier_field_combinations,
)


class CarrierFieldSelectionTests(unittest.TestCase):
    def _resource(self) -> dict:
        return {
            "stable_id": True,
            "operations": ["create_file", "list_files", "download_file"],
            "carrier_operations": {
                "create": ["create_file"],
                "list": ["list_files"],
                "get": ["download_file"],
            },
            "carrier_fields": [
                {
                    "path": "appProperties.envelope",
                    "logical_fields": ["payload", "agent_id", "direction"],
                    "write_operations": ["create_file"],
                    "read_operations": ["list_files", "download_file"],
                },
                {
                    "path": "$request.media_body",
                    "logical_fields": ["payload"],
                    "write_operations": ["create_file"],
                    "read_operations": [],
                },
                {
                    "path": "$response.media_body",
                    "logical_fields": ["payload"],
                    "write_operations": [],
                    "read_operations": ["download_file"],
                },
            ],
        }

    def test_keeps_metadata_and_media_body_candidates(self) -> None:
        resource = self._resource()

        combinations = select_carrier_field_combinations(
            resource,
            {"payload", "agent_id", "direction"},
            ["create", "list", "get"],
        )

        paths = [
            tuple(field["platform_field"] for field in combination)
            for combination in combinations
        ]
        self.assertIn(("appProperties.envelope",), paths)
        self.assertIn(
            (
                "$request.media_body",
                "$response.media_body",
                "appProperties.envelope",
            ),
            paths,
        )

    def test_rejects_encoded_routing_that_is_not_list_visible(self) -> None:
        resource = deepcopy(self._resource())
        resource["carrier_fields"][0]["read_operations"] = ["download_file"]
        combinations = select_carrier_field_combinations(
            resource,
            {"payload", "agent_id", "direction"},
            ["create", "list", "get"],
        )
        self.assertEqual(combinations, [])

    def test_capacity_phase_can_select_a_non_first_topology(self) -> None:
        resource = self._resource()
        resource.update(
            {
                "resource": "node",
                "role_traits": ["scope", "container", "carrier"],
            }
        )
        data = {
            "schema_version": "2.1",
            "platform": "synthetic",
            "resource_inventory": [resource],
            "relations": [
                {
                    "from": "node",
                    "to": "node",
                    "type": "contains",
                    "operation_keys": ["create_file", "list_files", "download_file"],
                    "capabilities": ["create_child", "list_children", "direct_get"],
                }
            ],
        }
        templates = json.loads(
            (Path(__file__).resolve().parent.parent / "references" / "four-topology-templates.json")
            .read_text(encoding="utf-8")
        )

        candidates = enumerate_topology_matches(data, templates)
        selected_name = candidates[-1]["topology"]
        result = match(data, templates, selected_name)

        self.assertGreater(len(candidates), 1)
        self.assertEqual(result["topology"], selected_name)

    def test_algorithm_one_emits_every_exact_candidate_with_stable_ids(self) -> None:
        resource = self._resource()
        resource.update(
            {
                "resource": "node",
                "role_traits": ["scope", "container", "carrier"],
            }
        )
        data = {
            "schema_version": "2.1",
            "platform": "synthetic",
            "resource_inventory": [resource],
            "relations": [
                {
                    "from": "node",
                    "to": "node",
                    "type": "contains",
                    "operation_keys": ["create_file", "list_files", "download_file"],
                    "capabilities": ["create_child", "list_children", "direct_get"],
                }
            ],
        }
        templates = json.loads(
            (Path(__file__).resolve().parent.parent / "references" / "four-topology-templates.json")
            .read_text(encoding="utf-8")
        )

        first = build_candidate_document(data, templates)
        reordered = deepcopy(data)
        reordered["resource_inventory"][0]["carrier_fields"].reverse()
        second = build_candidate_document(reordered, templates)

        self.assertEqual(first, second)
        self.assertEqual(
            {item["topology"] for item in first["candidates"]},
            set(templates["selection_order"]),
        )
        self.assertEqual(
            len({item["candidate_id"] for item in first["candidates"]}),
            first["candidate_count"],
        )


if __name__ == "__main__":
    unittest.main()
