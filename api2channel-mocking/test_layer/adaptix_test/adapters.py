from __future__ import annotations

import copy
import importlib
import importlib.util
import json
import re
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any, Callable

from .workspace import WorkspaceError, discover_generated, read_listener_metadata


REQUIRED_TEST_POINTS = (
    "happy_path",
    "response_robustness",
    "pagination_and_listener_restart_recovery",
    "resource_discovery",
    "delete_as_ack",
)

CANONICAL_RUNTIME_KEYS = (
    "task_codec_ok",
    "steady_state_ok",
    "lifecycle_evidence",
    "multipart_driver",
)

CANONICAL_MULTIPART_KEYS = (
    "enabled",
    "fixture_bytes",
    "queued",
    "result_verified",
    "failure",
    "payload_sha256",
    "remote_path",
    "cat_task_id",
)

_RUNTIME_DRIVER_ID = re.compile(r"^[a-z][a-z0-9_.-]*$")


def _runtime_driver_alias(driver_id: str) -> str:
    """Map one validated stable driver ID to its canonical runtime key."""
    return "run_" + re.sub(r"[.-]", "_", driver_id)


class _ForbiddenEvidenceContainer(dict[str, Any]):
    """Poison container used only by the pre-freeze evaluator audit."""

    def _reject(self) -> None:
        raise WorkspaceError(
            "evaluate_variant must read canonical evidence from the runtime object's "
            "top-level keys, not runtime.evidence"
        )

    def __getitem__(self, key: object) -> Any:
        self._reject()

    def get(self, key: object, default: Any = None) -> Any:
        self._reject()

    def __bool__(self) -> bool:
        self._reject()

    def __iter__(self):
        self._reject()

    def items(self):
        self._reject()

    def keys(self):
        self._reject()

    def values(self):
        self._reject()

    def copy(self):
        self._reject()


class _ListenerResultCanonicalGuard(dict[str, Any]):
    """Allow platform detail reads but reject canonical-key indirection."""

    def __init__(self, forbidden_keys: set[str]):
        super().__init__()
        self.forbidden_keys = forbidden_keys

    def _check(self, key: object) -> None:
        if isinstance(key, str) and key in self.forbidden_keys:
            raise WorkspaceError(
                f"evaluate_variant must read runtime.{key} directly, not "
                f"runtime.listener_result.{key}"
            )

    def __getitem__(self, key: object) -> Any:
        self._check(key)
        return super().__getitem__(key)

    def get(self, key: object, default: Any = None) -> Any:
        self._check(key)
        return super().get(key, default)

    def __contains__(self, key: object) -> bool:
        self._check(key)
        return super().__contains__(key)

    def __bool__(self) -> bool:
        # Keep ``runtime.get("listener_result") or {}`` on the guarded path.
        return True

    def copy(self):
        return self


class _CanonicalMultipartEvidence(dict[str, Any]):
    """Exact Gate F multipart shape that rejects compatibility-field reads."""

    def _check(self, key: object) -> None:
        if key not in CANONICAL_MULTIPART_KEYS:
            raise WorkspaceError(
                f"evaluate_variant read non-canonical multipart_driver key {key!r}; "
                f"allowed keys are {CANONICAL_MULTIPART_KEYS!r}"
            )

    def __getitem__(self, key: object) -> Any:
        self._check(key)
        return super().__getitem__(key)

    def get(self, key: object, default: Any = None) -> Any:
        self._check(key)
        return super().get(key, default)

    def __contains__(self, key: object) -> bool:
        self._check(key)
        return super().__contains__(key)

    def copy(self):
        # Keep ``runtime["multipart_driver"].copy().get(...)`` guarded too.
        return self


@dataclass
class AdapterContext:
    run_dir: Path | None
    protocol: str
    mock_base_url: str
    variant: str = "happy_path"


@dataclass
class LoadedAdapter:
    module: ModuleType
    protocol: str
    source: Path | None

    def default_listener_config(self, ctx: AdapterContext) -> dict[str, Any]:
        func = getattr(self.module, "default_listener_config", None)
        if not callable(func):
            raise WorkspaceError(
                f"adapter {self.module.__name__} does not define default_listener_config(ctx)"
            )
        data = func(ctx)
        if not isinstance(data, dict):
            raise WorkspaceError("adapter default_listener_config(ctx) must return a JSON object")
        return data

    def handle_request(
        self,
        method: str,
        path: str,
        query: dict[str, list[str]],
        headers: dict[str, str],
        body: bytes,
        state: dict[str, Any],
    ) -> Any:
        func = getattr(self.module, "handle_request", None)
        if not callable(func):
            raise WorkspaceError(f"adapter {self.module.__name__} does not define handle_request(...)")
        return func(method, path, query, headers, body, state)

    def platform_contract(self) -> dict[str, Any]:
        raw = getattr(self.module, "PLATFORM_CONTRACT", None)
        if not isinstance(raw, dict):
            raise WorkspaceError("adapter must define PLATFORM_CONTRACT")
        operation_keys = raw.get("operation_keys")
        obligation_map = raw.get("test_obligation_map")
        protected_keys = raw.get("protected_bootstrap_operation_keys")
        fault_plan = raw.get("fault_plan")
        carrier_binding = raw.get("carrier_binding")
        temporal_contract = raw.get("temporal_contract")
        if (
            not isinstance(operation_keys, list)
            or not operation_keys
            or not all(isinstance(item, str) and item.strip() for item in operation_keys)
        ):
            raise WorkspaceError("PLATFORM_CONTRACT.operation_keys must be a non-empty string list")
        if not isinstance(obligation_map, dict):
            raise WorkspaceError("PLATFORM_CONTRACT.test_obligation_map must be an object")
        if not isinstance(carrier_binding, dict):
            raise WorkspaceError("PLATFORM_CONTRACT.carrier_binding must be an object")
        if not isinstance(temporal_contract, dict):
            raise WorkspaceError("PLATFORM_CONTRACT.temporal_contract must be an object")
        required_binding_keys = {
            "selected_payload_binding",
            "minimum_safe_raw_bytes",
            "selected_safe_raw_payload_bytes",
        }
        if set(carrier_binding) != required_binding_keys:
            raise WorkspaceError(
                "PLATFORM_CONTRACT.carrier_binding must contain exactly "
                + ", ".join(sorted(required_binding_keys))
            )
        if (
            not isinstance(carrier_binding.get("selected_payload_binding"), dict)
            or not carrier_binding["selected_payload_binding"]
            or carrier_binding.get("minimum_safe_raw_bytes") != 10240
            or not isinstance(carrier_binding.get("selected_safe_raw_payload_bytes"), int)
            or carrier_binding["selected_safe_raw_payload_bytes"] < 10240
        ):
            raise WorkspaceError(
                "PLATFORM_CONTRACT.carrier_binding must declare the selected binding "
                "and a safe raw capacity of at least 10240 bytes"
            )
        if not isinstance(protected_keys, list) or not all(
            isinstance(item, str) and item.strip() for item in protected_keys
        ):
            raise WorkspaceError(
                "PLATFORM_CONTRACT.protected_bootstrap_operation_keys must be a string list"
            )
        normalized_operations = list(dict.fromkeys(item.strip() for item in operation_keys))
        unknown_protected = sorted(set(protected_keys) - set(normalized_operations))
        if unknown_protected:
            raise WorkspaceError(
                "protected bootstrap operation keys are not in operation_keys: "
                + ", ".join(unknown_protected)
            )
        if not isinstance(fault_plan, dict) or list(fault_plan) != list(REQUIRED_TEST_POINTS):
            raise WorkspaceError(
                "PLATFORM_CONTRACT.fault_plan must contain the five canonical test points in order"
            )
        normalized_fault_plan: dict[str, list[dict[str, str]]] = {}
        for variant in REQUIRED_TEST_POINTS:
            entries = fault_plan.get(variant)
            if not isinstance(entries, list):
                raise WorkspaceError(f"fault_plan[{variant!r}] must be a list")
            normalized_entries: list[dict[str, str]] = []
            for entry in entries:
                if not isinstance(entry, dict):
                    raise WorkspaceError(f"fault_plan[{variant!r}] entries must be objects")
                fault = str(entry.get("fault", "")).strip()
                operation_key = str(entry.get("operation_key", "")).strip()
                activate_after = str(entry.get("activate_after", "")).strip()
                valid_activation = activate_after in {"authentication", "registration"} or (
                    activate_after.startswith("first_success:")
                    and activate_after.removeprefix("first_success:") in normalized_operations
                )
                if (
                    not fault
                    or operation_key not in set(normalized_operations) | {"__runtime__"}
                    or not valid_activation
                ):
                    raise WorkspaceError(f"invalid fault plan entry for {variant!r}: {entry!r}")
                if operation_key in protected_keys:
                    raise WorkspaceError(
                        f"fault {fault!r} targets protected bootstrap operation {operation_key!r}"
                    )
                normalized_entries.append(
                    {
                        "fault": fault,
                        "operation_key": operation_key,
                        "activate_after": activate_after,
                    }
                )
            normalized_fault_plan[variant] = normalized_entries
        normalized_map: dict[str, dict[str, Any]] = {}
        for obligation, binding in obligation_map.items():
            if not isinstance(obligation, str) or not obligation.strip() or not isinstance(binding, dict):
                raise WorkspaceError("test_obligation_map entries must map non-empty strings to objects")
            variant = str(binding.get("variant", "")).strip()
            checks = binding.get("checks")
            if (
                variant not in REQUIRED_TEST_POINTS
                or not isinstance(checks, list)
                or not checks
                or not all(isinstance(item, str) and item.strip() for item in checks)
            ):
                raise WorkspaceError(
                    f"invalid test obligation binding for {obligation!r}"
                )
            normalized_map[obligation.strip()] = {
                "variant": variant,
                "checks": list(dict.fromkeys(item.strip() for item in checks)),
            }
        variants = self.test_variants()
        for variant, spec in variants.items():
            declared_faults = set(spec["faults"])
            planned_faults = {entry["fault"] for entry in normalized_fault_plan[variant]}
            if declared_faults != planned_faults:
                raise WorkspaceError(
                    f"fault_plan[{variant!r}] must exactly cover TEST_VARIANTS faults; "
                    f"missing={sorted(declared_faults - planned_faults)!r}, "
                    f"extra={sorted(planned_faults - declared_faults)!r}"
                )
        return {
            "operation_keys": normalized_operations,
            "protected_bootstrap_operation_keys": list(
                dict.fromkeys(item.strip() for item in protected_keys)
            ),
            "fault_plan": normalized_fault_plan,
            "test_obligation_map": normalized_map,
            "carrier_binding": carrier_binding,
            "temporal_contract": temporal_contract,
        }

    def test_variants(self) -> dict[str, dict[str, Any]]:
        raw = getattr(self.module, "TEST_VARIANTS", None)
        if not isinstance(raw, dict):
            raise WorkspaceError("adapter must define TEST_VARIANTS")
        if list(raw) != list(REQUIRED_TEST_POINTS):
            raise WorkspaceError(
                "TEST_VARIANTS must contain the five canonical test points in order: "
                + ", ".join(REQUIRED_TEST_POINTS)
            )
        normalized: dict[str, dict[str, Any]] = {}
        for name in REQUIRED_TEST_POINTS:
            spec = raw.get(name)
            if not isinstance(spec, dict):
                raise WorkspaceError(f"TEST_VARIANTS[{name!r}] must be an object")
            applicable = bool(spec.get("applicable", True))
            feature = str(spec.get("feature", "")).strip()
            checks = spec.get("checks", [])
            faults = spec.get("faults", [])
            reason = str(spec.get("not_applicable_reason", "")).strip()
            if not feature:
                raise WorkspaceError(f"TEST_VARIANTS[{name!r}].feature is required")
            if not isinstance(faults, list) or not all(
                isinstance(item, str) and item.strip() for item in faults
            ):
                raise WorkspaceError(f"TEST_VARIANTS[{name!r}].faults must be a string list")
            if applicable:
                if (
                    not isinstance(checks, list)
                    or not checks
                    or not all(isinstance(item, str) and item.strip() for item in checks)
                ):
                    raise WorkspaceError(
                        f"TEST_VARIANTS[{name!r}].checks must be non-empty when applicable"
                    )
            elif not reason:
                raise WorkspaceError(
                    f"TEST_VARIANTS[{name!r}] requires not_applicable_reason"
                )
            if name == "happy_path" and not applicable:
                raise WorkspaceError("happy_path must be applicable for a feasible channel")
            normalized[name] = {
                "feature": feature,
                "applicable": applicable,
                "not_applicable_reason": reason,
                "faults": list(dict.fromkeys(item.strip() for item in faults)),
                "checks": list(dict.fromkeys(item.strip() for item in checks))
                if isinstance(checks, list)
                else [],
            }
        return normalized

    def variants(self) -> list[str]:
        return [
            name
            for name, spec in self.test_variants().items()
            if spec["applicable"]
        ]

    def variant_spec(self, variant: str) -> dict[str, Any]:
        specs = self.test_variants()
        if variant not in specs:
            raise WorkspaceError(f"adapter does not define test variant {variant!r}")
        spec = specs[variant]
        if not spec["applicable"]:
            raise WorkspaceError(
                f"test variant {variant!r} is not applicable: "
                f"{spec['not_applicable_reason']}"
            )
        return spec

    def initial_platform_state(self, ctx: AdapterContext) -> dict[str, Any]:
        func = getattr(self.module, "initial_platform_state", None)
        if not callable(func):
            raise WorkspaceError("adapter must define initial_platform_state(ctx)")
        base_ctx = AdapterContext(ctx.run_dir, ctx.protocol, ctx.mock_base_url, "")
        data = func(base_ctx)
        if not isinstance(data, dict):
            raise WorkspaceError("initial_platform_state(ctx) must return a JSON object")
        return copy.deepcopy(data)

    def configure_variant(
        self,
        ctx: AdapterContext,
        state: dict[str, Any],
    ) -> dict[str, Any]:
        func = getattr(self.module, "configure_variant", None)
        if not callable(func):
            raise WorkspaceError("adapter must define configure_variant(ctx, state)")
        result = func(ctx, state)
        configured = state if result is None else result
        if not isinstance(configured, dict):
            raise WorkspaceError("configure_variant(ctx, state) must return/mutate a JSON object")
        configured["_variant"] = ctx.variant
        configured.setdefault("_events", [])
        configured.setdefault("_faults", list(self.variant_spec(ctx.variant)["faults"]))
        return configured

    def build_platform_state(self, ctx: AdapterContext) -> dict[str, Any]:
        state = self.initial_platform_state(ctx)
        return self.configure_variant(ctx, state)

    def evaluate_variant(
        self,
        ctx: AdapterContext,
        state: dict[str, Any],
        runtime: dict[str, Any],
    ) -> list[dict[str, Any]]:
        func = getattr(self.module, "evaluate_variant", None)
        if not callable(func):
            raise WorkspaceError("adapter must define evaluate_variant(ctx, state, runtime)")
        raw = func(ctx, state, runtime)
        if not isinstance(raw, list):
            raise WorkspaceError("evaluate_variant must return a list of check objects")
        checks: list[dict[str, Any]] = []
        for item in raw:
            if (
                not isinstance(item, dict)
                or not isinstance(item.get("id"), str)
                or not item["id"].strip()
                or not isinstance(item.get("ok"), bool)
            ):
                raise WorkspaceError(
                    "evaluate_variant checks require non-empty id and boolean ok"
                )
            checks.append(
                {
                    "id": item["id"].strip(),
                    "ok": item["ok"],
                    "details": item.get("details", ""),
                }
            )
        expected = self.variant_spec(ctx.variant)["checks"]
        actual_ids = [item["id"] for item in checks]
        if len(actual_ids) != len(set(actual_ids)):
            raise WorkspaceError("evaluate_variant returned duplicate check IDs")
        if set(actual_ids) != set(expected):
            raise WorkspaceError(
                f"evaluate_variant check closure mismatch for {ctx.variant}: "
                f"expected={expected!r}, actual={actual_ids!r}"
            )
        return checks

    def runtime_drivers(self) -> dict[str, Callable[[], dict[str, Any]]]:
        """Return adapter-declared runtime evidence drivers.

        The fixed driver interface is a zero-argument callable returning a
        JSON object. A mapping key is the stable driver ID; callable names do
        not participate in the evidence schema. Each ID deterministically
        maps to the direct evaluator key ``run_<sanitized_id>``.
        """
        raw = getattr(self.module, "RUNTIME_DRIVERS", {})
        if raw is None:
            return {}
        if not isinstance(raw, dict):
            raise WorkspaceError("adapter RUNTIME_DRIVERS must be an object")
        drivers: dict[str, Callable[[], dict[str, Any]]] = {}
        aliases: dict[str, str] = {}
        for driver_id, driver in raw.items():
            if (
                not isinstance(driver_id, str)
                or not _RUNTIME_DRIVER_ID.fullmatch(driver_id)
                or not callable(driver)
            ):
                raise WorkspaceError(
                    "RUNTIME_DRIVERS entries require a callable and a stable ID matching "
                    "^[a-z][a-z0-9_.-]*$"
                )
            alias = _runtime_driver_alias(driver_id)
            previous_id = aliases.get(alias)
            if previous_id is not None:
                raise WorkspaceError(
                    "RUNTIME_DRIVERS stable IDs produce a colliding runtime alias: "
                    f"{previous_id!r} and {driver_id!r} both map to {alias!r}"
                )
            aliases[alias] = driver_id
            drivers[driver_id] = driver
        return drivers

    def execute_runtime_drivers(
        self,
    ) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]], list[str]]:
        """Execute runtime drivers and return declared, direct, and error evidence."""
        declared: dict[str, dict[str, Any]] = {}
        direct: dict[str, dict[str, Any]] = {}
        errors: list[str] = []
        for driver_id, driver in self.runtime_drivers().items():
            try:
                result = driver()
            except Exception as exc:  # Keep the E2E report machine-readable.
                result = {
                    "executed": False,
                    "error_type": type(exc).__name__,
                    "error": str(exc),
                }
                errors.append(f"runtime driver {driver_id!r} failed: {exc}")
            if not isinstance(result, dict):
                errors.append(
                    f"runtime driver {driver_id!r} must return a JSON object, "
                    f"got {type(result).__name__}"
                )
                result = {
                    "executed": False,
                    "error": "runtime driver returned a non-object result",
                }
            try:
                json.dumps(result)
            except (TypeError, ValueError) as exc:
                errors.append(f"runtime driver {driver_id!r} returned non-JSON evidence: {exc}")
                result = {
                    "executed": False,
                    "error": "runtime driver returned non-JSON evidence",
                }
            declared[driver_id] = result
            direct[_runtime_driver_alias(driver_id)] = result
        return declared, direct, errors

    def audit_runtime_evaluator(self, ctx: AdapterContext) -> list[str]:
        """Exercise every evaluator with the canonical E2E runtime shape."""
        declared, direct, errors = self.execute_runtime_drivers()
        forbidden_nested_keys = set(CANONICAL_RUNTIME_KEYS) | set(direct)
        for variant in self.variants():
            variant_ctx = AdapterContext(
                ctx.run_dir,
                ctx.protocol,
                ctx.mock_base_url,
                variant,
            )
            runtime: dict[str, Any] = {
                "listener_result": _ListenerResultCanonicalGuard(forbidden_nested_keys),
                # Deliberately poison this non-canonical compatibility shape.
                "evidence": _ForbiddenEvidenceContainer(),
                "listener_returncode": 0,
                "listener_stdout_tail": "",
                "agent_count": 1,
                "heartbeat_count": 2,
                "tasks_queued": 2,
                "tasks_queued_total": 2,
                "task_update_count": 2,
                "distinct_task_update_count": 2,
                "runtime_errors": [],
                "task_codec_ok": True,
                "steady_state_ok": True,
                "lifecycle_evidence": {
                    "listener_started": True,
                    "profile_source": "running_listener_instance",
                    "profile_obtained_after_start": True,
                    "agent_built": True,
                    "agent_executed": True,
                    "functional_assertions_evaluated": True,
                    "sequence_ok": True,
                },
                "multipart_driver": _CanonicalMultipartEvidence({
                    "enabled": variant == "happy_path",
                    "fixture_bytes": 10240 if variant == "happy_path" else 0,
                    "queued": variant == "happy_path",
                    "result_verified": variant == "happy_path",
                    "failure": "",
                    "payload_sha256": "a" * 64 if variant == "happy_path" else "",
                    "remote_path": (
                        "api2channel_multipart_fixture.txt"
                        if variant == "happy_path"
                        else ""
                    ),
                    "cat_task_id": "gate-f-cat-task" if variant == "happy_path" else "",
                }),
                "runtime_driver_evidence": declared,
            }
            runtime.update(direct)
            try:
                state = self.build_platform_state(variant_ctx)
                self.evaluate_variant(variant_ctx, state, runtime)
            except Exception as exc:
                errors.append(
                    f"canonical runtime evaluator fixture failed for {variant!r}: {exc}"
                )
        return errors

    def audit_contract(self) -> list[str]:
        func = getattr(self.module, "adapter_contract_audit", None)
        if not callable(func):
            return []
        data = func()
        if data is None:
            return []
        if not isinstance(data, list) or not all(isinstance(item, str) for item in data):
            raise WorkspaceError(
                "adapter adapter_contract_audit() must return None or a list of error strings"
            )
        return data


def discover_protocol(run_dir: Path | None, explicit_protocol: str | None = None) -> str:
    if explicit_protocol:
        return explicit_protocol
    if run_dir is None:
        raise WorkspaceError("protocol is required when --run is not provided")
    listener_dir, _ = discover_generated(run_dir.resolve(), None, None)
    _, protocol = read_listener_metadata(listener_dir)
    return protocol


def _load_module_from_path(path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location("llmcc_test_adapter_" + path.stem, path)
    if spec is None or spec.loader is None:
        raise WorkspaceError(f"cannot load adapter module from {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _candidate_adapter_paths(run_dir: Path | None, protocol: str) -> list[Path]:
    candidates: list[Path] = []
    if run_dir is not None:
        candidates.extend([run_dir / "test_adapter.py", run_dir / "mock_adapter.py"])
    repo_test = Path(__file__).resolve().parents[1]
    candidates.append(repo_test / "adapters" / f"{protocol}.py")
    candidates.append(repo_test / "adapters" / (protocol.replace("-", "_") + ".py"))
    return candidates


def load_adapter(
    run_dir: Path | None = None,
    protocol: str | None = None,
    adapter_ref: str | Path | None = None,
    mock_base_url: str = "http://127.0.0.1:18080",
) -> LoadedAdapter:
    resolved_run = run_dir.resolve() if run_dir is not None else None
    resolved_protocol = discover_protocol(resolved_run, protocol)

    source: Path | None = None
    if adapter_ref:
        ref = str(adapter_ref)
        maybe_path = Path(ref)
        if maybe_path.exists():
            source = maybe_path.resolve()
            module = _load_module_from_path(source)
        else:
            module = importlib.import_module(ref)
    else:
        module = None
        for candidate in _candidate_adapter_paths(resolved_run, resolved_protocol):
            if candidate.exists():
                source = candidate.resolve()
                module = _load_module_from_path(source)
                break
        if module is None:
            raise WorkspaceError(
                "no test adapter found. Create runs/<job>/test_adapter.py from the frozen "
                "contracts or add a reusable adapter under test_layer/adapters/."
            )

    adapter_protocol = str(getattr(module, "PROTOCOL", resolved_protocol))
    if adapter_protocol != resolved_protocol:
        aliases = {str(item) for item in getattr(module, "ALIASES", [])}
        if resolved_protocol not in aliases:
            raise WorkspaceError(
                f"adapter protocol mismatch: run uses {resolved_protocol}, "
                f"adapter declares {adapter_protocol}"
            )

    loaded = LoadedAdapter(module=module, protocol=resolved_protocol, source=source)
    ctx = AdapterContext(resolved_run, resolved_protocol, mock_base_url)
    json.dumps(loaded.default_listener_config(ctx))
    loaded.platform_contract()
    loaded.test_variants()
    loaded.runtime_drivers()
    for variant in loaded.variants():
        variant_ctx = AdapterContext(resolved_run, resolved_protocol, mock_base_url, variant)
        json.dumps(loaded.build_platform_state(variant_ctx), default=str)
    return loaded
