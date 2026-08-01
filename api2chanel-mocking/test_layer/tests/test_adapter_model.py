from __future__ import annotations

import sys
import json
import tempfile
import unittest
from pathlib import Path
from types import ModuleType


TEST_LAYER = Path(__file__).resolve().parents[1]
if str(TEST_LAYER) not in sys.path:
    sys.path.insert(0, str(TEST_LAYER))
SCRIPTS = TEST_LAYER.parent / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from adaptix_test.adapters import (  # noqa: E402
    AdapterContext,
    LoadedAdapter,
    REQUIRED_TEST_POINTS,
)
from adaptix_test.workspace import WorkspaceError  # noqa: E402
from adaptix_test.adapter_freeze import audit_adapter, freeze_adapter  # noqa: E402
from adaptix_test.e2e import stage_run, validate_e2e_endpoint_switch  # noqa: E402
from compile_generated import endpoint_injection_errors  # noqa: E402


def make_module() -> ModuleType:
    module = ModuleType("synthetic_platform_adapter")
    module.PROTOCOL = "synthetic"
    module.PLATFORM_CONTRACT = {
        "operation_keys": ["auth", "list", "create", "delete"],
        "test_obligation_map": {
            "eventual visibility": {
                "variant": "resource_discovery",
                "checks": ["eventual_visibility"],
            }
        },
    }
    module.TEST_VARIANTS = {
        "happy_path": {
            "feature": "channel_lifecycle",
            "faults": [],
            "checks": ["registered"],
        },
        "response_robustness": {
            "feature": "response_parsing",
            "faults": ["shuffle"],
            "checks": ["parsed"],
        },
        "pagination_and_sync_recovery": {
            "feature": "pagination",
            "faults": ["two_pages"],
            "checks": ["all_pages"],
        },
        "resource_discovery": {
            "feature": "discovery",
            "faults": ["delayed_visibility"],
            "checks": ["eventual_visibility"],
        },
        "delete_as_ack": {
            "feature": "ack",
            "faults": ["deleted"],
            "checks": ["acked"],
        },
    }
    module.default_listener_config = lambda ctx: {"token": "mock"}
    module.initial_platform_state = lambda ctx: {
        "objects": {},
        "base_protocol": ctx.protocol,
    }

    def configure_variant(ctx, state):
        state["configured_variant"] = ctx.variant
        return state

    module.configure_variant = configure_variant
    module.handle_request = lambda method, path, query, headers, body, state: {
        "ok": True
    }

    def evaluate_variant(ctx, state, runtime):
        return [
            {"id": check_id, "ok": True, "details": state["configured_variant"]}
            for check_id in module.TEST_VARIANTS[ctx.variant]["checks"]
        ]

    module.evaluate_variant = evaluate_variant
    return module


class AdapterModelTests(unittest.TestCase):
    def setUp(self) -> None:
        self.module = make_module()
        self.adapter = LoadedAdapter(self.module, "synthetic", None)
        self.ctx = AdapterContext(None, "synthetic", "http://127.0.0.1:18080")

    def test_five_test_points_are_canonical(self) -> None:
        self.assertEqual(
            list(self.adapter.test_variants()),
            list(REQUIRED_TEST_POINTS),
        )

    def test_variants_overlay_one_base_platform(self) -> None:
        happy = self.adapter.build_platform_state(
            AdapterContext(None, "synthetic", self.ctx.mock_base_url, "happy_path")
        )
        discovery = self.adapter.build_platform_state(
            AdapterContext(
                None,
                "synthetic",
                self.ctx.mock_base_url,
                "resource_discovery",
            )
        )
        self.assertEqual(happy["base_protocol"], discovery["base_protocol"])
        self.assertEqual(happy["configured_variant"], "happy_path")
        self.assertEqual(discovery["configured_variant"], "resource_discovery")
        self.assertIsNot(happy["objects"], discovery["objects"])

    def test_evaluation_requires_exact_check_closure(self) -> None:
        variant_ctx = AdapterContext(
            None,
            "synthetic",
            self.ctx.mock_base_url,
            "resource_discovery",
        )
        state = self.adapter.build_platform_state(variant_ctx)
        checks = self.adapter.evaluate_variant(variant_ctx, state, {})
        self.assertEqual([item["id"] for item in checks], ["eventual_visibility"])

        self.module.evaluate_variant = lambda ctx, state, runtime: []
        with self.assertRaises(WorkspaceError):
            self.adapter.evaluate_variant(variant_ctx, state, {})

    def test_old_subcase_only_adapter_is_rejected(self) -> None:
        del self.module.TEST_VARIANTS
        self.module.VARIANT_SUBCASES = {"happy_path": ["old"]}
        with self.assertRaises(WorkspaceError):
            self.adapter.test_variants()


class EndpointInjectionTests(unittest.TestCase):
    def write_generated_run(self, root: Path, complete: bool = True) -> Path:
        run = root / "run"
        listener = run / "generated" / "listener" / "listener_synthetic"
        agent = run / "generated" / "agent"
        listener.mkdir(parents=True)
        agent.mkdir(parents=True)
        (listener / "pl_client.go").write_text(
            'package main\nvar llmccE2EMockPort string\n'
            'var mockOrigin = "http://127.0.0.1:"\n',
            encoding="utf-8",
        )
        (listener / "Makefile").write_text(
            "LDFLAGS += -X main.llmccE2EMockPort=$(LLMCC_E2E_MOCK_PORT)\n",
            encoding="utf-8",
        )
        connector = (
            '#ifdef LLMCC_E2E_MOCK_PORT\n'
            'static const char* mockOrigin = "http://127.0.0.1:";\n'
            "#endif\n"
        )
        if not complete:
            connector = "static const char* production = \"https://example.invalid\";\n"
        (agent / "ConnectorSynthetic.cpp").write_text(connector, encoding="utf-8")
        return run

    def test_stage_copy_preserves_generated_source_and_reports_injection(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            run = self.write_generated_run(root)
            original = (run / "generated" / "agent" / "ConnectorSynthetic.cpp").read_bytes()
            staged, report = stage_run(run, root / "work")
            copied = (
                staged / "generated" / "agent" / "ConnectorSynthetic.cpp"
            ).read_bytes()
            self.assertEqual(copied, original)
            self.assertFalse(report["source_modified"])
            self.assertEqual(report["mode"], "compile_time_loopback_http")

    def test_missing_connector_switch_is_rejected_before_runtime(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            run = self.write_generated_run(Path(temp), complete=False)
            with self.assertRaises(WorkspaceError):
                validate_e2e_endpoint_switch(run)

    def test_static_endpoint_contract_accepts_complete_switch(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            run = self.write_generated_run(Path(temp))
            listener = (
                run / "generated" / "listener" / "listener_synthetic"
            )
            connector = (
                run / "generated" / "agent" / "ConnectorSynthetic.cpp"
            )
            self.assertEqual(
                endpoint_injection_errors(listener, connector),
                [],
            )


class FreezeModelTests(unittest.TestCase):
    def write_run(self, root: Path, include_extra_config: bool = False) -> Path:
        run = root / "run"
        run.mkdir()
        audit_names = [
            "authentication_closure",
            "api_contract_closure",
            "visibility_consistency",
            "pagination_contract",
            "ack_durability",
            "capacity_continuity",
            "identity_isolation",
            "restart_cleanup",
            "artifact_consistency",
        ]
        audits = {
            name: {
                "status": "matched",
                "unknowns": [],
            }
            for name in audit_names
        }
        audits["visibility_consistency"] = {
            "status": "test_required",
            "unknowns": ["visibility timing"],
            "bounded_mitigations": ["bounded retry"],
            "test_obligations": ["eventual visibility"],
        }
        (run / "api_match.json").write_text(
            json.dumps(
                {
                    "schema_version": "2.1",
                    "platform": "synthetic",
                    "resource_inventory": [],
                    "relations": [],
                    "topology_match": {
                        "topology": "listener_carrier",
                        "candidate_mappings": [{"listener_root": "root", "carrier": "item"}],
                        "blockers": [],
                        "generated_by": "deterministic_topology_matcher",
                    },
                }
            ),
            encoding="utf-8",
        )
        (run / "api_info.json").write_text(
            json.dumps(
                {
                    "schema_version": "1.4",
                    "platform": "synthetic",
                    "protocol": "synthetic",
                    "feasibility": {
                        "status": "pass",
                        "feasible": True,
                        "tier": "test_required_feasible",
                        "strict_audits": audits,
                        "blockers": [],
                    },
                    "credential_model": {
                        "operator_supplied_fields": ["token"],
                        "credential_fields": ["token"],
                        "runtime_derived_fields": ["root_id"],
                    },
                    "selected_apis": {
                        "auth": {},
                        "list": {},
                        "create": {},
                        "delete": {},
                    },
                    "mock_contract": {
                        "allowed_listener_config_fields": ["poll_interval_sec"]
                    },
                }
            ),
            encoding="utf-8",
        )
        (run / "communication_model.md").write_text("synthetic model", encoding="utf-8")
        (run / "auth_setup.md").write_text("synthetic auth", encoding="utf-8")
        extra = ', "encrypt_key": "forbidden"' if include_extra_config else ""
        source = f'''
PROTOCOL = "synthetic"
PLATFORM_CONTRACT = {{
    "operation_keys": ["auth", "list", "create", "delete"],
    "test_obligation_map": {{
        "eventual visibility": {{
            "variant": "resource_discovery",
            "checks": ["eventual_visibility"],
        }},
    }},
}}
TEST_VARIANTS = {{
    "happy_path": {{"feature": "lifecycle", "checks": ["registered"], "faults": []}},
    "response_robustness": {{"feature": "responses", "checks": ["parsed"], "faults": []}},
    "pagination_and_sync_recovery": {{"feature": "pagination", "checks": ["paged"], "faults": []}},
    "resource_discovery": {{"feature": "discovery", "checks": ["eventual_visibility"], "faults": []}},
    "delete_as_ack": {{"feature": "ack", "checks": ["acked"], "faults": []}},
}}
def default_listener_config(ctx):
    return {{"token": "mock", "poll_interval_sec": 1{extra}}}
def initial_platform_state(ctx):
    return {{"objects": {{}}}}
def configure_variant(ctx, state):
    state["configured"] = ctx.variant
    return state
def handle_request(method, path, query, headers, body, state):
    return {{"ok": True}}
def evaluate_variant(ctx, state, runtime):
    return [{{"id": check, "ok": True}} for check in TEST_VARIANTS[ctx.variant]["checks"]]
'''
        (run / "test_adapter.py").write_text(source, encoding="utf-8")
        return run

    def test_freeze_schema_five_captures_platform_and_auth_contract(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            run = self.write_run(Path(temp))
            result = freeze_adapter(
                run,
                "synthetic independent contract audit",
                adapter_ref=run / "test_adapter.py",
            )
            self.assertTrue(result["ok"])
            manifest = json.loads(
                (run / "adapter_freeze.json").read_text(encoding="utf-8")
            )
            self.assertEqual(manifest["schema_version"], 5)
            self.assertEqual(
                manifest["audit"]["endpoint_injection_mode"],
                "compile_time_loopback_http",
            )
            self.assertTrue(manifest["contract_inputs"]["auth_setup.md"])
            self.assertEqual(
                manifest["audit"]["platform_contract"]["operation_keys"],
                ["auth", "list", "create", "delete"],
            )

    def test_legacy_api_match_schema_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            run = self.write_run(Path(temp))
            match_path = run / "api_match.json"
            api_match = json.loads(match_path.read_text(encoding="utf-8"))
            api_match["schema_version"] = "1.3"
            match_path.write_text(json.dumps(api_match), encoding="utf-8")
            with self.assertRaises(WorkspaceError):
                audit_adapter(
                    run,
                    adapter_ref=run / "test_adapter.py",
                )

    def test_freeze_rejects_unauthorized_listener_config_fields(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            run = self.write_run(Path(temp), include_extra_config=True)
            with self.assertRaises(WorkspaceError):
                audit_adapter(run, adapter_ref=run / "test_adapter.py")


if __name__ == "__main__":
    unittest.main()
