from __future__ import annotations

import copy
import importlib
import importlib.util
import json
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType
from typing import Any

from .workspace import WorkspaceError, discover_generated, read_listener_metadata


REQUIRED_TEST_POINTS = (
    "happy_path",
    "response_robustness",
    "pagination_and_sync_recovery",
    "resource_discovery",
    "delete_as_ack",
)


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
        if (
            not isinstance(operation_keys, list)
            or not operation_keys
            or not all(isinstance(item, str) and item.strip() for item in operation_keys)
        ):
            raise WorkspaceError("PLATFORM_CONTRACT.operation_keys must be a non-empty string list")
        if not isinstance(obligation_map, dict):
            raise WorkspaceError("PLATFORM_CONTRACT.test_obligation_map must be an object")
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
        return {
            "operation_keys": list(dict.fromkeys(item.strip() for item in operation_keys)),
            "test_obligation_map": normalized_map,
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
    for variant in loaded.variants():
        variant_ctx = AdapterContext(resolved_run, resolved_protocol, mock_base_url, variant)
        json.dumps(loaded.build_platform_state(variant_ctx), default=str)
    return loaded
