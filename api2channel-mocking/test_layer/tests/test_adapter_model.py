from __future__ import annotations

import sys
import json
import tempfile
import unittest
from pathlib import Path
from types import ModuleType
from unittest.mock import patch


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
from adaptix_test.adapter_freeze import (  # noqa: E402
    _validate_capacity_selection,
    audit_adapter,
    freeze_adapter,
    verify_adapter_freeze,
)
from adaptix_test.e2e import (  # noqa: E402
    complete_runtime_observation,
    read_stable_mock_state,
    runtime_report_evidence,
    stage_run,
    validate_e2e_endpoint_switch,
)
import adaptix_test.standalone as standalone_module  # noqa: E402
from adaptix_test.standalone import HARNESS_GO, build_agent_resources  # noqa: E402
from adaptix_test.cli import (  # noqa: E402
    DEFAULT_E2E_MAX_WORKERS as CLI_DEFAULT_E2E_MAX_WORKERS,
    build_parser,
)
from compile_generated import (  # noqa: E402
    DEFAULT_E2E_MAX_WORKERS as COMPILE_DEFAULT_E2E_MAX_WORKERS,
    agent_identity_semantic_errors,
    carrier_capacity_semantic_errors,
    cleanup_test_artifacts,
    endpoint_injection_errors,
    failed_variants_from_report,
    file_object_semantic_errors,
    generated_identity_errors,
    materialized_selected_topology,
    normalize_adapter_reference,
    summarize_e2e_output,
    universal_chunk_semantic_errors,
    watermark_identity_semantic_errors,
)


def make_module() -> ModuleType:
    module = ModuleType("synthetic_platform_adapter")
    module.PROTOCOL = "synthetic"
    module.PLATFORM_CONTRACT = {
        "operation_keys": ["auth", "list", "create", "delete"],
        "carrier_binding": {
            "selected_payload_binding": {
                "binding_id": "raw_body",
                "write_surface": "$request.media_body",
                "read_surface": "$response.media_body",
            },
            "minimum_safe_raw_bytes": 10240,
            "selected_safe_raw_payload_bytes": 65536,
        },
        "temporal_contract": {
            "status": "not_applicable",
            "reason": "synthetic adapter has no time fields",
            "fields": [],
            "conversions": [],
            "relations": [],
            "oracle_cases": [],
        },
        "protected_bootstrap_operation_keys": ["auth"],
        "fault_plan": {
            "happy_path": [],
            "response_robustness": [
                {"fault": "shuffle", "operation_key": "list", "activate_after": "authentication"}
            ],
            "pagination_and_listener_restart_recovery": [
                {"fault": "two_pages", "operation_key": "list", "activate_after": "authentication"}
            ],
            "resource_discovery": [
                {"fault": "delayed_visibility", "operation_key": "list", "activate_after": "authentication"}
            ],
            "delete_as_ack": [
                {"fault": "deleted", "operation_key": "delete", "activate_after": "registration"}
            ],
        },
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
        "pagination_and_listener_restart_recovery": {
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

    def test_capacity_semantic_gate_rejects_sub_10k_chunk(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            run = Path(temp)
            listener = run / "listener"
            listener.mkdir()
            connector = run / "ConnectorSynthetic.cpp"
            (run / "api_info.json").write_text(
                json.dumps(
                    {
                        "carrier_contract": {
                            "capacity_selection": {
                                "minimum_safe_raw_bytes": 10240,
                                "selected_safe_raw_payload_bytes": 65536,
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            (listener / "transport.go").write_text(
                "const chunkRawSize = 9000\n", encoding="utf-8"
            )
            connector.write_text(
                "constexpr unsigned CHUNK_RAW_SIZE = 9000;\n", encoding="utf-8"
            )
            errors = carrier_capacity_semantic_errors(run, listener, connector)
            self.assertTrue(any("must be >= 10240" in item for item in errors))

    def test_raw_media_binding_does_not_require_base64_decode(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            run = Path(temp)
            listener = run / "listener"
            listener.mkdir()
            connector = run / "ConnectorSynthetic.cpp"
            (run / "api_info.json").write_text(
                json.dumps(
                    {
                        "carrier_contract": {
                            "capacity_selection": {
                                "selected_payload_binding": {
                                    "encoding": "binary_envelope"
                                }
                            }
                        }
                    }
                ),
                encoding="utf-8",
            )
            connector.write_text("void ConnectorSynthetic::SendDataChunked() {}\n", encoding="utf-8")
            (listener / "transport.go").write_text("package main\n", encoding="utf-8")
            errors = universal_chunk_semantic_errors(run, listener, connector)
            self.assertFalse(any("Base64 decode" in item for item in errors))

    def test_relative_adapter_path_is_resolved_before_subprocess_cwd_change(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            adapter = root / "test_adapter.py"
            adapter.write_text("PROTOCOL = 'synthetic'\n", encoding="utf-8")
            self.assertEqual(
                normalize_adapter_reference("test_adapter.py", root),
                str(adapter.resolve()),
            )

    def test_fault_plan_cannot_target_protected_auth_operation(self) -> None:
        self.module.PLATFORM_CONTRACT["fault_plan"]["response_robustness"][0][
            "operation_key"
        ] = "auth"
        with self.assertRaisesRegex(WorkspaceError, "protected bootstrap operation"):
            self.adapter.platform_contract()

    def test_fault_plan_must_exactly_cover_declared_faults(self) -> None:
        self.module.PLATFORM_CONTRACT["fault_plan"]["response_robustness"] = []
        with self.assertRaisesRegex(WorkspaceError, "must exactly cover"):
            self.adapter.platform_contract()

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


class RuntimeEvidenceTests(unittest.TestCase):
    def test_gate_f_fixture_accepts_top_level_and_rejects_listener_nested(self) -> None:
        module = make_module()

        def top_level_evaluator(ctx, state, runtime):
            multipart = runtime["multipart_driver"]
            multipart_ok = ctx.variant != "happy_path" or (
                set(multipart)
                == {
                    "enabled",
                    "fixture_bytes",
                    "queued",
                    "result_verified",
                    "failure",
                    "payload_sha256",
                    "remote_path",
                    "cat_task_id",
                }
                and multipart["enabled"] is True
                and multipart["fixture_bytes"] == 10240
                and multipart["queued"] is True
                and multipart["result_verified"] is True
                and multipart["failure"] == ""
                and len(multipart["payload_sha256"]) == 64
                and bool(multipart["remote_path"])
                and bool(multipart["cat_task_id"])
            )
            ok = (
                runtime["task_codec_ok"] is True
                and runtime["steady_state_ok"] is True
                and runtime["lifecycle_evidence"]["sequence_ok"] is True
                and multipart_ok
            )
            return [
                {"id": check_id, "ok": ok}
                for check_id in module.TEST_VARIANTS[ctx.variant]["checks"]
            ]

        module.evaluate_variant = top_level_evaluator
        adapter = LoadedAdapter(module, "synthetic", None)
        ctx = AdapterContext(None, "synthetic", "http://127.0.0.1:18080")
        self.assertEqual(adapter.audit_runtime_evaluator(ctx), [])

        def nested_evaluator(ctx, state, runtime):
            listener_result = runtime.get("listener_result") or {}
            ok = listener_result.get("task_codec_ok") is True
            return [
                {"id": check_id, "ok": ok}
                for check_id in module.TEST_VARIANTS[ctx.variant]["checks"]
            ]

        module.evaluate_variant = nested_evaluator
        errors = adapter.audit_runtime_evaluator(ctx)
        self.assertTrue(any("runtime.listener_result.task_codec_ok" in item for item in errors))

    def test_gate_f_rejects_noncanonical_multipart_fields(self) -> None:
        noncanonical_fields = (
            "ok",
            "downlink_chunks",
            "listener_to_agent_chunks",
            "uplink_chunks",
            "agent_to_listener_chunks",
            "sha256_ok",
            "source_sha256",
            "received_sha256",
            "payload_bytes",
        )
        for field in noncanonical_fields:
            with self.subTest(field=field):
                module = make_module()

                def evaluator(ctx, state, runtime, field=field):
                    runtime["multipart_driver"].copy().get(field)
                    return [
                        {"id": check_id, "ok": True}
                        for check_id in module.TEST_VARIANTS[ctx.variant]["checks"]
                    ]

                module.evaluate_variant = evaluator
                adapter = LoadedAdapter(module, "synthetic", None)
                ctx = AdapterContext(None, "synthetic", "http://127.0.0.1:18080")
                errors = adapter.audit_runtime_evaluator(ctx)
                self.assertTrue(
                    any(f"non-canonical multipart_driver key {field!r}" in item for item in errors)
                )

    def test_evaluator_and_report_share_complete_runtime_and_driver_evidence(self) -> None:
        module = make_module()
        driver_calls: list[str] = []
        driver_ids = (
            "response_robustness",
            "pagination_and_listener_restart_recovery",
            "resource_discovery",
            "delete_as_ack",
        )

        def lambda_driver(stable_id):
            return lambda: (
                driver_calls.append(stable_id)
                or {"executed": True, "stable_id": stable_id}
            )

        module.RUNTIME_DRIVERS = {
            driver_id: lambda_driver(driver_id)
            for driver_id in driver_ids
        }
        evaluated: dict[str, object] = {}

        def evaluate_variant(ctx, state, runtime):
            evaluated["runtime"] = runtime
            return [{"id": "registered", "ok": True}]

        module.evaluate_variant = evaluate_variant
        adapter = LoadedAdapter(module, "synthetic", None)
        multipart = {
            "enabled": True,
            "fixture_bytes": 10240,
            "queued": True,
            "result_verified": True,
            "failure": "",
            "payload_sha256": "b" * 64,
            "remote_path": "api2channel_multipart_fixture.txt",
            "cat_task_id": "cat-task-1",
        }
        runtime = complete_runtime_observation(
            adapter,
            {
                "listener_result": {
                    "task_codec_ok": False,
                    "steady_state_ok": False,
                    "multipart_driver": {"fixture_bytes": 0},
                },
                "runtime_errors": [],
            },
            variant="happy_path",
            run_agent=True,
            task_codec_command="pwd",
            regular_task_updates=2,
            tasks_queued=2,
            ticks=[{"tick": 1}, {"tick": 2}],
            multipart_driver=multipart,
        )
        ctx = AdapterContext(None, "synthetic", "http://127.0.0.1:18080", "happy_path")
        state = adapter.build_platform_state(ctx)
        adapter.evaluate_variant(ctx, state, runtime)
        report = runtime_report_evidence(runtime)

        self.assertIs(evaluated["runtime"], runtime)
        self.assertTrue(runtime["task_codec_ok"])
        self.assertTrue(runtime["steady_state_ok"])
        self.assertIs(runtime["multipart_driver"], multipart)
        self.assertIs(report["multipart_driver"], runtime["multipart_driver"])
        self.assertEqual(report["task_codec_ok"], runtime["task_codec_ok"])
        self.assertEqual(report["steady_state_ok"], runtime["steady_state_ok"])
        self.assertEqual(driver_calls, list(driver_ids))
        for driver_id in driver_ids:
            alias = f"run_{driver_id}"
            self.assertTrue(runtime[alias]["executed"])
            self.assertEqual(runtime[alias]["stable_id"], driver_id)
            self.assertIs(
                runtime["runtime_driver_evidence"][driver_id],
                runtime[alias],
            )

    def test_runtime_driver_contract_rejects_non_callable_entries(self) -> None:
        module = make_module()
        module.RUNTIME_DRIVERS = {"restart_all_nine_states": True}
        adapter = LoadedAdapter(module, "synthetic", None)
        with self.assertRaisesRegex(WorkspaceError, "RUNTIME_DRIVERS"):
            adapter.runtime_drivers()

    def test_runtime_driver_contract_rejects_illegal_and_colliding_ids(self) -> None:
        for driver_id in ("", " leading_space", "upperCase", "contains space", "unicode_驱动"):
            with self.subTest(driver_id=driver_id):
                module = make_module()
                module.RUNTIME_DRIVERS = {driver_id: lambda: {"executed": True}}
                adapter = LoadedAdapter(module, "synthetic", None)
                with self.assertRaisesRegex(WorkspaceError, "stable ID"):
                    adapter.runtime_drivers()

        module = make_module()
        module.RUNTIME_DRIVERS = {
            "page-sync": lambda: {"executed": True},
            "page.sync": lambda: {"executed": True},
        }
        adapter = LoadedAdapter(module, "synthetic", None)
        with self.assertRaisesRegex(WorkspaceError, "colliding runtime alias"):
            adapter.runtime_drivers()


class ListenerFirstLifecycleTests(unittest.TestCase):
    def test_running_listener_profile_precedes_agent_build(self) -> None:
        start = HARNESS_GO.index("if err := ext.Start()")
        running_profile = HARNESS_GO.index(
            "profile, err = ext.GetProfile()",
            start,
        )
        generate_profiles = HARNESS_GO.index(
            "ts.AgentPlugin.GenerateProfiles(buildProfile)",
            running_profile,
        )
        build_payload = HARNESS_GO.index(
            "ts.AgentPlugin.BuildPayload(buildProfile, agentProfiles)",
            generate_profiles,
        )

        self.assertLess(start, running_profile)
        self.assertLess(running_profile, generate_profiles)
        self.assertLess(generate_profiles, build_payload)
        self.assertIn('"profile_source":      "running_listener_instance"', HARNESS_GO)
        self.assertIn('"profile_obtained_after_start": true', HARNESS_GO)

    def test_agent_build_uses_the_running_listener_create_watermark(self) -> None:
        self.assertIn("Watermark: listenerData.Watermark", HARNESS_GO)
        self.assertIn('"watermark_source":    "listener_create_result"', HARNESS_GO)
        self.assertNotIn(
            'listenerWatermark := flag.String("listener-watermark"',
            HARNESS_GO,
        )

    def test_unstarted_get_profile_failure_remains_observable(self) -> None:
        lifecycle_branch = HARNESS_GO.index("if *startListener {")
        start = HARNESS_GO.index("if err := ext.Start()", lifecycle_branch)
        unstarted_branch = HARNESS_GO.index("} else {", start)
        unstarted_profile = HARNESS_GO.index(
            "profile, err = ext.GetProfile()",
            unstarted_branch,
        )
        unstarted_error = HARNESS_GO.index(
            'fmt.Fprintln(os.Stderr, "listener get profile:", err)',
            unstarted_profile,
        )
        profile_size = HARNESS_GO.index('result["profile_size"] = len(profile)', unstarted_error)

        self.assertLess(unstarted_branch, unstarted_profile)
        self.assertLess(unstarted_profile, unstarted_error)
        self.assertLess(unstarted_error, profile_size)


class FakeTeamserverQueueTests(unittest.TestCase):
    def test_upload_uses_realistic_hosted_and_running_task_lifecycle(self) -> None:
        self.assertIn("HostedTasks map[string][]adaptix.TaskData", HARNESS_GO)
        self.assertIn("RunningTasks map[string]map[string]adaptix.TaskData", HARNESS_GO)
        self.assertIn('recordTaskLifecycleLocked("created", taskData)', HARNESS_GO)
        self.assertIn('recordTaskLifecycleLocked("sent", task)', HARNESS_GO)
        self.assertIn('recordTaskLifecycleLocked("updated", running)', HARNESS_GO)
        self.assertIn('recordTaskLifecycleLocked("update_rejected_not_running", rejected)', HARNESS_GO)
        self.assertIn("used+len(task.Data) >= availableSize", HARNESS_GO)

    def test_upload_memory_helper_and_upload_command_are_dispatched_separately(self) -> None:
        prepare = HARNESS_GO.index('ts.MultipartStage = "memory_queued"')
        release = HARNESS_GO.index("func (ts *FakeTeamserver) releaseDeferredMultipartTask", prepare)
        enqueue_upload = HARNESS_GO.index(
            'ts.TsTaskCreate(deferred.AgentId, deferred.CommandLine, "", deferred)',
            release,
        )
        self.assertLess(prepare, release)
        self.assertLess(release, enqueue_upload)
        self.assertNotIn("tasks = append(tasks, upload, catTask, rmTask)", HARNESS_GO)

    def test_capacity_round_trip_verifies_full_upload_and_download(self) -> None:
        verify_file = HARNESS_GO.index("func (ts *FakeTeamserver) verifyMultipartFile")
        queue_cat = HARNESS_GO.index("if err := ts.queueMultipartCat(agent)", verify_file)
        verify_download = HARNESS_GO.index("func (ts *FakeTeamserver) TsDownloadClose", queue_cat)
        self.assertLess(verify_file, queue_cat)
        self.assertLess(queue_cat, verify_download)
        self.assertIn("actual != ts.MultipartPayloadSHA256", HARNESS_GO)
        self.assertIn("len(content) == ts.MultipartBytes", HARNESS_GO)
        self.assertIn('"command": "download"', HARNESS_GO)
        queue_download = HARNESS_GO[HARNESS_GO.index("func (ts *FakeTeamserver) queueMultipartCat"):HARNESS_GO.index("func (ts *FakeTeamserver) queueMultipartRm")]
        self.assertIn('"file": ts.MultipartRemotePath', queue_download)
        self.assertNotIn('"path": ts.MultipartRemotePath', queue_download)
        self.assertNotIn("if len(expected) > 2048", HARNESS_GO)

    def test_capacity_driver_runs_single_and_multichunk_fixtures(self) -> None:
        self.assertIn("MultipartFixtureSizes []int", HARNESS_GO)
        self.assertIn("ts.MultipartFixturesCompleted++", HARNESS_GO)
        self.assertIn("ts.MultipartFixtureIndex++", HARNESS_GO)
        self.assertIn('flag.Int("multipart-multichunk-bytes"', HARNESS_GO)
        self.assertIn('"multipart_fixtures_completed": ts.MultipartFixturesCompleted', HARNESS_GO)


class MockStatePersistenceTests(unittest.TestCase):
    def test_mock_state_snapshot_is_locked_and_atomically_replaced(self) -> None:
        source = (Path(__file__).parents[1] / "adaptix_test" / "mock_api.py").read_text(encoding="utf-8")
        self.assertIn("state_lock = threading.RLock()", source)
        self.assertIn("with self.state_lock:", source)
        self.assertIn("temporary.replace(cls.state_file)", source)

    def test_windows_reader_retries_until_wsl_snapshot_is_stable(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            state_path = Path(temp) / "mock_state.json"
            state_path.write_text("{}", encoding="utf-8")

            def publish() -> None:
                time.sleep(0.03)
                state_path.write_text(
                    json.dumps({"observations": {"requests": [{"path": "/ready"}]}}),
                    encoding="utf-8",
                )

            import threading
            import time

            writer = threading.Thread(target=publish)
            writer.start()
            state, evidence = read_stable_mock_state(
                state_path,
                timeout=1.0,
                poll_interval=0.02,
            )
            writer.join()
            self.assertEqual(state["observations"]["requests"][0]["path"], "/ready")
            self.assertEqual(evidence["status"], "stable")

    def test_e2e_summary_retains_pre_teardown_agent_liveness(self) -> None:
        raw = {
            "ok": False,
            "variants": [{
                "variant": "happy_path",
                "ok": False,
                "result": {
                    "checks": [],
                    "runtime_errors": [],
                    "task_codec_ok": False,
                    "steady_state_ok": False,
                    "agent_liveness": {
                        "running_before_harness_teardown": True,
                        "terminated_by_harness": True,
                        "returncode_after_harness_teardown": 1,
                        "returncode_is_runtime_failure": False,
                    },
                    "mock_state_snapshot": {"status": "stable"},
                    "listener_result": {},
                },
            }],
        }
        summary = summarize_e2e_output(json.dumps(raw), returncode=1)
        evidence = summary["variants"][0]["agent_liveness"]
        self.assertTrue(evidence["running_before_harness_teardown"])
        self.assertFalse(evidence["returncode_is_runtime_failure"])
        self.assertEqual(summary["variants"][0]["mock_state_snapshot"]["status"], "stable")


class GeneratedIdentitySemanticTests(unittest.TestCase):
    def test_connector_agent_id_must_come_from_framework(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            connector = Path(temp) / "ConnectorSynthetic.cpp"
            connector.write_text(
                "void f(){ auto id = this->agent->info->agent_id; memcpy(dst, beat, beatSize); }",
                encoding="utf-8",
            )
            self.assertEqual(agent_identity_semantic_errors(connector), [])

            connector.write_text(
                "void f(BYTE* beat){ unsigned id = beat[4] | (beat[5] << 8); }",
                encoding="utf-8",
            )
            errors = agent_identity_semantic_errors(connector)
            self.assertTrue(any("this->agent->info->agent_id" in item for item in errors))
            self.assertTrue(any("encrypted beat bytes 4..7" in item for item in errors))

    def test_generated_identity_is_exact_not_normalized(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            run = Path(temp)
            listener = run / "generated" / "listener" / "beacon_listener_feishugroupchat"
            connector = run / "generated" / "agent" / "ConnectorFeishuGroupChat.cpp"
            listener.mkdir(parents=True)
            connector.parent.mkdir(parents=True)
            (run / "api_info.json").write_text(
                json.dumps(
                    {
                        "protocol": "feishu_group_chat",
                        "listener_name": "BeaconFeishuGroupChat",
                    }
                ),
                encoding="utf-8",
            )
            (listener / "config.yaml").write_text(
                "listener_name: BeaconFeishuGroupChat\nprotocol: feishugroupchat\n",
                encoding="utf-8",
            )
            connector.write_text("", encoding="utf-8")
            errors = generated_identity_errors(run, listener, connector)
            self.assertTrue(any("differs from api_info.protocol" in item for item in errors))
            self.assertTrue(any("listener directory" in item for item in errors))

    def test_watermark_identity_rejects_generation_field(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            listener = root / "listener"
            listener.mkdir()
            connector = root / "ConnectorSynthetic.cpp"
            (listener / "pl_main.go").write_text(
                "func f() { watermark := profile.Watermark }\n",
                encoding="utf-8",
            )
            connector.write_text(
                "void f(){ auto id = this->agent->info->agent_id; const char* watermark = \"x\"; }",
                encoding="utf-8",
            )
            self.assertEqual(watermark_identity_semantic_errors(listener, connector), [])

            connector.write_text(
                "void f(){ auto generation = 1; }",
                encoding="utf-8",
            )
            errors = watermark_identity_semantic_errors(listener, connector)
            self.assertTrue(any("Watermark" in item for item in errors))
            self.assertTrue(any("generation" in item for item in errors))


class FileObjectSemanticTests(unittest.TestCase):
    def write_run(self, root: Path, model_text: str) -> tuple[Path, Path, Path]:
        run = root / "run"
        listener = run / "generated" / "listener" / "beacon_listener_synthetic"
        connector = run / "generated" / "agent" / "ConnectorSynthetic.cpp"
        listener.mkdir(parents=True)
        connector.parent.mkdir(parents=True)
        (run / "api_info.json").write_text(
            json.dumps(
                {
                    "selected_apis": {"upload_file": {"request": {"media_body": "file"}}},
                    "carrier_contract": {"binding": "file"},
                }
            ),
            encoding="utf-8",
        )
        (run / "communication_model.md").write_text(model_text, encoding="utf-8")
        (listener / "pl_main.go").write_text("package main\n", encoding="utf-8")
        connector.write_text("void connector() {}\n", encoding="utf-8")
        return run, listener, connector

    def test_rejected_topology_mention_does_not_enable_file_object_gate(self) -> None:
        model = """# Synthetic

## 已物化的平台拓扑

选中拓扑为 `listener_agent_carrier`。

| 候选 | 结论 |
|---|---|
| `listener_agent_direction_carrier` | 淘汰 |

## 生命周期
"""
        self.assertEqual(materialized_selected_topology(model), "listener_agent_carrier")
        with tempfile.TemporaryDirectory() as temp:
            run, listener, connector = self.write_run(Path(temp), model)
            self.assertEqual(file_object_semantic_errors(run, listener, connector), [])

    def test_selected_direction_topology_enables_file_object_gate(self) -> None:
        model = """# Synthetic

## 已物化的平台拓扑

选中拓扑为 `listener_agent_direction_carrier`。

## 生命周期
"""
        self.assertEqual(
            materialized_selected_topology(model),
            "listener_agent_direction_carrier",
        )
        with tempfile.TemporaryDirectory() as temp:
            run, listener, connector = self.write_run(Path(temp), model)
            errors = file_object_semantic_errors(run, listener, connector)
            self.assertTrue(any("agent folder" in item for item in errors))
            self.assertTrue(any("Agent-folder discovery" in item for item in errors))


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
            (run / "api_match.json").write_text("secret graph", encoding="utf-8")
            (run / "auth_setup.md").write_text("operator guide", encoding="utf-8")
            original = (run / "generated" / "agent" / "ConnectorSynthetic.cpp").read_bytes()
            staged, report = stage_run(run, root / "work")
            copied = (
                staged / "generated" / "agent" / "ConnectorSynthetic.cpp"
            ).read_bytes()
            self.assertEqual(copied, original)
            self.assertFalse(report["source_modified"])
            self.assertEqual(report["mode"], "compile_time_loopback_http")
            self.assertFalse((staged / "api_match.json").exists())
            self.assertFalse((staged / "auth_setup.md").exists())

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


class VariantSchedulingTests(unittest.TestCase):
    def test_five_way_parallelism_is_the_default(self) -> None:
        self.assertEqual(COMPILE_DEFAULT_E2E_MAX_WORKERS, 5)
        self.assertEqual(CLI_DEFAULT_E2E_MAX_WORKERS, 5)
        args = build_parser().parse_args(["e2e", "--run", "."])
        self.assertEqual(args.max_workers, 5)

    def test_failed_only_excludes_variants_that_already_passed(self) -> None:
        variants = [
            {"variant": "happy_path", "ok": True},
            {"variant": "response_robustness", "ok": False},
            {"variant": "pagination_and_listener_restart_recovery", "ok": True},
            {"variant": "resource_discovery", "ok": False},
            {"variant": "delete_as_ack", "ok": True},
        ]
        report = [
            {
                "level": "e2e_mock_channel",
                "details": {"e2e_summary": {"variants": variants}},
            }
        ]
        with tempfile.TemporaryDirectory() as temp:
            report_path = Path(temp) / "compile_report.json"
            report_path.write_text(json.dumps(report), encoding="utf-8")
            self.assertEqual(
                failed_variants_from_report(report_path),
                ["response_robustness", "resource_discovery"],
            )

    def test_no_remaining_failure_requires_final_full_regression(self) -> None:
        report = [
            {
                "level": "e2e_mock_channel",
                "details": {
                    "e2e_summary": {
                        "variants": [{"variant": "happy_path", "ok": True}]
                    }
                },
            }
        ]
        with tempfile.TemporaryDirectory() as temp:
            report_path = Path(temp) / "compile_report.json"
            report_path.write_text(json.dumps(report), encoding="utf-8")
            with self.assertRaisesRegex(SystemExit, "no failed variants"):
                failed_variants_from_report(report_path)


class AgentResourceCacheTests(unittest.TestCase):
    def test_common_agent_objects_build_once_and_only_connector_varies_by_port(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            asset = (
                root
                / "LLM_CC"
                / "AdaptixC2"
                / "AdaptixServer"
                / "extenders"
                / "beacon_agent"
            )
            (asset / "src_beacon" / "beacon").mkdir(parents=True)
            for name in (
                "pl_main.go",
                "pl_packer.go",
                "pl_utils.go",
                "pl_sideloading.go",
                "config.yaml",
                "ax_config.axs",
            ):
                (asset / name).write_text("fixture", encoding="utf-8")

            generated = root / "generated"
            generated.mkdir()
            connector_h = generated / "ConnectorGoogleCalendar.h"
            connector_cpp = generated / "ConnectorGoogleCalendar.cpp"
            connector_h.write_text("#pragma once", encoding="utf-8")
            connector_cpp.write_text("// connector", encoding="utf-8")
            listener = root / "listener"
            listener.mkdir()
            (listener / "config.yaml").write_text("protocol: googlecalendar", encoding="utf-8")

            calls: list[tuple[list[str], Path]] = []

            def fake_run_cmd(
                command: list[str],
                cwd: Path,
                timeout: int = 0,
                env: dict[str, str] | None = None,
            ) -> dict:
                del timeout, env
                calls.append((list(command), Path(cwd)))
                if command[:2] == ["go", "build"]:
                    plugin = Path(cwd) / "dist" / "agent_beacon.so"
                    plugin.parent.mkdir(parents=True, exist_ok=True)
                    plugin.write_bytes(b"plugin")
                if command[:2] == ["make", "x64"]:
                    objects = Path(cwd) / "objects_googlecalendar"
                    objects.mkdir(parents=True, exist_ok=True)
                    (objects / "Common.x64.o").write_bytes(b"common")
                    (objects / "ConnectorFactory.h").write_text("factory", encoding="utf-8")
                    (objects / "ConnectorGoogleCalendar.x64.o").write_bytes(b"connector")
                return {"returncode": 0}

            cache = root / "shared-cache"
            with (
                patch.object(standalone_module, "repo_root_from_here", return_value=root),
                patch.object(standalone_module, "run_cmd", side_effect=fake_run_cmd),
            ):
                first = build_agent_resources(
                    root / "worker-one",
                    [connector_h, connector_cpp],
                    listener,
                    e2e_mock_port=18080,
                    cache_dir=cache,
                )
                second = build_agent_resources(
                    root / "worker-two",
                    [connector_h, connector_cpp],
                    listener,
                    e2e_mock_port=18081,
                    cache_dir=cache,
                )

            go_builds = [command for command, _ in calls if command[:2] == ["go", "build"]]
            base_makes = [
                command
                for command, _ in calls
                if command[:2] == ["make", "x64"] and len(command) == 2
            ]
            variant_makes = [
                command
                for command, _ in calls
                if command[:2] == ["make", "x64"] and len(command) == 3
            ]
            self.assertEqual(len(go_builds), 1)
            self.assertEqual(len(base_makes), 1)
            self.assertEqual(len(variant_makes), 2)
            self.assertIn("LLMCC_E2E_MOCK_PORT=18080", variant_makes[0][2])
            self.assertIn("LLMCC_E2E_MOCK_PORT=18081", variant_makes[1][2])
            for dist in (first, second):
                strategy = json.loads(
                    (dist / "agent_resource_strategy.json").read_text(encoding="utf-8")
                )
                self.assertTrue(strategy["shared_base_objects_reused"])
                self.assertEqual(
                    strategy["variant_recompiled_objects"],
                    ["objects_googlecalendar/ConnectorGoogleCalendar.x64.o"],
                )
                self.assertTrue((dist / "objects_googlecalendar" / "Common.x64.o").exists())


class FreezeModelTests(unittest.TestCase):
    def test_cleanup_removes_only_per_run_test_staging_and_caches(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            skill_root = root / "skill"
            work_root = skill_root / "test_layer" / "work"
            run = root / "job-one"
            (work_root / "job-one-happy").mkdir(parents=True)
            (work_root / "other-job").mkdir()
            (run / "__pycache__").mkdir(parents=True)
            (run / "__pycache__" / "adapter.pyc").write_bytes(b"cache")
            (run / "test_adapter.py").write_text("pass", encoding="utf-8")

            result = cleanup_test_artifacts(run.resolve(), skill_root.resolve())

            self.assertEqual(result["errors"], [])
            self.assertFalse((work_root / "job-one-happy").exists())
            self.assertTrue((work_root / "other-job").exists())
            self.assertFalse((run / "__pycache__").exists())
            self.assertTrue((run / "test_adapter.py").exists())

    def test_capacity_audit_normalizes_jsonpath_surface_arrays(self) -> None:
        selected_binding = {
            "binding_id": "metadata_map",
            "write_surface": ["$request.body.extendedProperties.private"],
            "read_surface": ["$response.body.extendedProperties.private"],
        }
        api_info = {
            "carrier_contract": {
                "capacity_selection": {
                    "minimum_safe_raw_bytes": 10240,
                    "candidates": [
                        {
                            "payload_binding": selected_binding,
                            "hard_gates_passed": True,
                            "safe_raw_payload_bytes": 20997,
                        }
                    ],
                    "selected_payload_binding": selected_binding,
                    "selected_safe_raw_payload_bytes": 20997,
                    "evidence_status": "official_exact",
                }
            }
        }
        platform_contract = {
            "carrier_binding": {
                "selected_payload_binding": selected_binding,
                "minimum_safe_raw_bytes": 10240,
                "selected_safe_raw_payload_bytes": 20997,
            }
        }

        errors, secondary_valid = _validate_capacity_selection(
            api_info, platform_contract
        )

        self.assertEqual(errors, [])
        self.assertFalse(secondary_valid)

    def write_run(
        self,
        root: Path,
        include_extra_config: bool = False,
        nested_runtime: bool = False,
        noncanonical_multipart_field: str | None = None,
        secondary_capacity: bool = False,
    ) -> Path:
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
            "listener_restart_recovery",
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
                        "candidate_mappings": [
                            {
                                "listener_root": "root",
                                "carrier": "item",
                                "carrier_field_mappings": [
                                    {"platform_field": "$request.media_body"},
                                    {"platform_field": "$response.media_body"},
                                ],
                            }
                        ],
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
                    "schema_version": "1.6",
                    "platform": "synthetic",
                    "protocol": "synthetic",
                    "listener_name": "BeaconSynthetic",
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
                    "temporal_contract": {
                        "status": "not_applicable",
                        "reason": "synthetic fixture has no platform time fields",
                        "fields": [],
                        "conversions": [],
                        "relations": [],
                        "oracle_cases": [],
                    },
                    "carrier_contract": {
                        "capacity_selection": {
                            "minimum_safe_raw_bytes": 10240,
                            "candidates": [
                                {
                                    "payload_binding": {
                                        "binding_id": "raw_body",
                                        "write_surface": "$request.media_body",
                                        "read_surface": "$response.media_body",
                                    },
                                    "hard_gates_passed": True,
                                    "safe_raw_payload_bytes": 65536,
                                    "lower_bound_bytes": 65536,
                                    "evidence": [
                                        {
                                            "evidence_type": "official_lower_bound",
                                            "url": "https://example.test/capacity",
                                        }
                                    ],
                                }
                            ],
                            "selected_payload_binding": {
                                "binding_id": "raw_body",
                                "write_surface": "$request.media_body",
                                "read_surface": "$response.media_body",
                            },
                            "selected_safe_raw_payload_bytes": 65536,
                            "selection_rule": "hard_gates_then_max_safe_raw_capacity",
                            "evidence_status": "official_lower_bound",
                        }
                    },
                    "mock_contract": {
                        "allowed_listener_config_fields": ["poll_interval_sec"]
                    },
                }
            ),
            encoding="utf-8",
        )
        if secondary_capacity:
            api_path = run / "api_info.json"
            api_info = json.loads(api_path.read_text(encoding="utf-8"))
            api_info["feasibility"]["strict_audits"]["capacity_continuity"] = {
                "status": "test_required",
                "unknowns": ["exact provider capacity"],
                "bounded_mitigations": ["use evidenced conservative lower bound"],
                "test_obligations": ["selected binding capacity probe"],
            }
            selection = api_info["carrier_contract"]["capacity_selection"]
            selection["evidence_status"] = "secondary_test_required"
            selection["candidates"][0]["evidence"] = [
                {
                    "evidence_type": "secondary_lower_bound",
                    "url": "https://example.test/community-capacity",
                }
            ]
            api_path.write_text(json.dumps(api_info), encoding="utf-8")
        (run / "communication_model.md").write_text("synthetic model", encoding="utf-8")
        (run / "auth_setup.md").write_text("synthetic auth", encoding="utf-8")
        extra = ', "encrypt_key": "forbidden"' if include_extra_config else ""
        if nested_runtime:
            runtime_read = '''evidence = runtime.get("evidence", {})
    runtime_ok = evidence.get("task_codec_ok") is True'''
        elif noncanonical_multipart_field is not None:
            runtime_read = f'''multipart = runtime["multipart_driver"]
    runtime_ok = ctx.variant != "happy_path" or bool(multipart.get({noncanonical_multipart_field!r}))'''
        else:
            runtime_read = '''multipart = runtime["multipart_driver"]
    runtime_ok = (
        runtime["task_codec_ok"] is True
        and runtime["steady_state_ok"] is True
        and runtime["lifecycle_evidence"]["sequence_ok"] is True
        and (
            ctx.variant != "happy_path"
            or (
                multipart["enabled"] is True
                and multipart["fixture_bytes"] == 10240
                and multipart["queued"] is True
                and multipart["result_verified"] is True
                and multipart["failure"] == ""
                and len(multipart["payload_sha256"]) == 64
                and bool(multipart["remote_path"])
                and bool(multipart["cat_task_id"])
            )
        )
    )'''
        capacity_obligation = '''
        "selected binding capacity probe": {
            "variant": "happy_path",
            "checks": ["selected_binding_capacity"],
        },''' if secondary_capacity else ""
        happy_checks = '["registered", "selected_binding_capacity"]' if secondary_capacity else '["registered"]'
        source = f'''
PROTOCOL = "synthetic"
PLATFORM_CONTRACT = {{
    "operation_keys": ["auth", "list", "create", "delete"],
    "temporal_contract": {{
        "status": "not_applicable",
        "reason": "synthetic fixture has no platform time fields",
        "fields": [],
        "conversions": [],
        "relations": [],
        "oracle_cases": [],
    }},
    "carrier_binding": {{
        "selected_payload_binding": {{
            "binding_id": "raw_body",
            "write_surface": "$request.media_body",
            "read_surface": "$response.media_body",
        }},
        "minimum_safe_raw_bytes": 10240,
        "selected_safe_raw_payload_bytes": 65536,
    }},
    "protected_bootstrap_operation_keys": ["auth"],
    "fault_plan": {{
        "happy_path": [],
        "response_robustness": [],
        "pagination_and_listener_restart_recovery": [],
        "resource_discovery": [],
        "delete_as_ack": [],
    }},
    "test_obligation_map": {{
        "eventual visibility": {{
            "variant": "resource_discovery",
            "checks": ["eventual_visibility"],
        }},
        {capacity_obligation}
    }},
}}
TEST_VARIANTS = {{
    "happy_path": {{"feature": "lifecycle", "checks": {happy_checks}, "faults": []}},
    "response_robustness": {{"feature": "responses", "checks": ["parsed"], "faults": []}},
    "pagination_and_listener_restart_recovery": {{"feature": "pagination", "checks": ["paged", "same_agent_continues_polling"], "faults": []}},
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
    {runtime_read}
    return [{{"id": check, "ok": runtime_ok}} for check in TEST_VARIANTS[ctx.variant]["checks"]]
'''
        (run / "test_adapter.py").write_text(source, encoding="utf-8")
        return run

    def test_freeze_schema_seven_captures_only_published_runtime_contracts(self) -> None:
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
            self.assertEqual(manifest["schema_version"], 7)
            self.assertEqual(
                manifest["audit"]["endpoint_injection_mode"],
                "compile_time_loopback_http",
            )
            self.assertEqual(
                set(manifest["contract_inputs"]),
                {"api_info.json", "communication_model.md"},
            )
            self.assertEqual(
                manifest["audit"]["platform_contract"]["operation_keys"],
                ["auth", "list", "create", "delete"],
            )
            self.assertEqual(manifest["audit"]["runtime_evaluator_audit"], "pass")

    def test_api_match_and_auth_setup_are_not_freeze_inputs(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            run = self.write_run(Path(temp))
            freeze_adapter(
                run,
                "synthetic independent contract audit",
                adapter_ref=run / "test_adapter.py",
            )
            (run / "api_match.json").write_text("{}", encoding="utf-8")
            (run / "auth_setup.md").write_text("changed", encoding="utf-8")
            result = verify_adapter_freeze(run, adapter_ref=run / "test_adapter.py")
            self.assertTrue(result["ok"])

    def test_replace_freeze_requires_and_records_oracle_repair_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            run = self.write_run(Path(temp))
            source = run / "test_adapter.py"
            freeze_adapter(
                run,
                "synthetic independent contract audit",
                adapter_ref=source,
            )
            source.write_text(source.read_text(encoding="utf-8") + "\n# repaired\n", encoding="utf-8")
            with self.assertRaisesRegex(WorkspaceError, "repair evidence"):
                freeze_adapter(
                    run,
                    "re-audited after repair",
                    adapter_ref=source,
                    replace_existing=True,
                )
            evidence = {
                "repair_id": "oracle-page-id-type",
                "trigger": "pagination evaluator type mismatch",
                "adapter_defect": "event objects were compared with string IDs",
                "contract_evidence": "selected_apis list response exposes item IDs",
                "executable_evidence": "all extracted page IDs belong to the noise set",
                "why_not_generated_code": "the mismatch reproduces without generated behavior",
                "before": "compare page event dictionaries",
                "after": "compare extracted page IDs",
                "assertion_strength": "preserved",
                "generated_behavior_used_as_expected_answer": False,
                "affected_checks": ["noise_only_continuation"],
                "revalidation_plan": "rerun adapter audit and all variants",
            }
            result = freeze_adapter(
                run,
                "re-audited after evidence-backed repair",
                adapter_ref=source,
                replace_existing=True,
                repair_evidence=evidence,
            )
            self.assertEqual(result["oracle_repair_history"][0]["repair_id"], evidence["repair_id"])
            self.assertTrue(result["oracle_repair_history"][0]["contract_inputs_unchanged"])

    def test_freeze_rejects_unauthorized_listener_config_fields(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            run = self.write_run(Path(temp), include_extra_config=True)
            with self.assertRaises(WorkspaceError):
                audit_adapter(run, adapter_ref=run / "test_adapter.py")

    def test_freeze_rejects_carrier_capacity_below_10k(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            run = self.write_run(Path(temp))
            api_path = run / "api_info.json"
            api_info = json.loads(api_path.read_text(encoding="utf-8"))
            selection = api_info["carrier_contract"]["capacity_selection"]
            selection["selected_safe_raw_payload_bytes"] = 9000
            selection["candidates"][0]["safe_raw_payload_bytes"] = 9000
            api_path.write_text(json.dumps(api_info), encoding="utf-8")
            source_path = run / "test_adapter.py"
            source_path.write_text(
                source_path.read_text(encoding="utf-8").replace(
                    '"selected_safe_raw_payload_bytes": 65536',
                    '"selected_safe_raw_payload_bytes": 9000',
                ),
                encoding="utf-8",
            )
            with self.assertRaisesRegex(WorkspaceError, "at least 10240|>= 10240"):
                audit_adapter(run, adapter_ref=source_path)

    def test_freeze_rejects_non_maximum_selected_capacity(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            run = self.write_run(Path(temp))
            api_path = run / "api_info.json"
            api_info = json.loads(api_path.read_text(encoding="utf-8"))
            selection = api_info["carrier_contract"]["capacity_selection"]
            larger = dict(selection["candidates"][0])
            larger["payload_binding"] = {
                "binding_id": "larger_raw_body",
                "write_surface": "$request.larger_media_body",
                "read_surface": "$response.larger_media_body",
            }
            larger["safe_raw_payload_bytes"] = 1048576
            selection["candidates"].append(larger)
            api_path.write_text(json.dumps(api_info), encoding="utf-8")
            with self.assertRaisesRegex(WorkspaceError, "maximum"):
                audit_adapter(run, adapter_ref=run / "test_adapter.py")

    def test_freeze_allows_secondary_capacity_with_bounded_obligation(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            run = self.write_run(Path(temp), secondary_capacity=True)
            result = audit_adapter(run, adapter_ref=run / "test_adapter.py")
            self.assertEqual(result["adapter_contract_audit"], "pass")

    def test_freeze_rejects_nested_only_runtime_evaluator(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            run = self.write_run(Path(temp), nested_runtime=True)
            with self.assertRaisesRegex(
                WorkspaceError,
                "runtime object's top-level keys|runtime.evidence",
            ):
                audit_adapter(run, adapter_ref=run / "test_adapter.py")

    def test_freeze_rejects_noncanonical_multipart_runtime_fields(self) -> None:
        noncanonical_fields = (
            "ok",
            "downlink_chunks",
            "listener_to_agent_chunks",
            "uplink_chunks",
            "agent_to_listener_chunks",
            "sha256_ok",
            "source_sha256",
            "received_sha256",
            "payload_bytes",
        )
        for field in noncanonical_fields:
            with self.subTest(field=field), tempfile.TemporaryDirectory() as temp:
                run = self.write_run(
                    Path(temp),
                    noncanonical_multipart_field=field,
                )
                with self.assertRaisesRegex(
                    WorkspaceError,
                    "non-canonical multipart_driver key",
                ):
                    audit_adapter(run, adapter_ref=run / "test_adapter.py")


if __name__ == "__main__":
    unittest.main()
