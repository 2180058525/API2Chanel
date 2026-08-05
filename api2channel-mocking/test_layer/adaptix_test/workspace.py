from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any


class WorkspaceError(RuntimeError):
    pass


PROTOCOL_PATTERN = re.compile(r"^[a-z][a-z0-9]*$")
LISTENER_NAME_PATTERN = re.compile(r"^Beacon[A-Za-z0-9]+$")
FORBIDDEN_PROTOCOL_TERMS = (
    "adaptix",
    "beacon",
    "listener",
    "connector",
    "channel",
    "c2",
)


def repo_root_from_here() -> Path:
    override = os.environ.get("API2CHANNEL_REPO_PARENT") or os.environ.get("LLMCC_REPO_PARENT")
    if override:
        return Path(override).resolve()
    return Path(__file__).resolve().parents[4]


def test_layer_root_from_here() -> Path:
    override = os.environ.get("LLMCC_TEST_LAYER_ROOT")
    if override:
        return Path(override).resolve()
    return Path(__file__).resolve().parents[1]


def safe_name(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", value).strip("_") or "run"


def validate_protocol(protocol: str) -> None:
    if not PROTOCOL_PATTERN.fullmatch(protocol):
        raise WorkspaceError(
            "protocol must match ^[a-z][a-z0-9]*$ and use a concise platform "
            f"name such as gdrive: {protocol}"
        )
    if any(term in protocol for term in FORBIDDEN_PROTOCOL_TERMS):
        raise WorkspaceError(
            "protocol contains a forbidden framework/role term "
            f"({', '.join(FORBIDDEN_PROTOCOL_TERMS)}): {protocol}"
        )
    if re.search(r"v[0-9]+$", protocol):
        raise WorkspaceError(
            "protocol has an unnecessary version suffix; use a stable concise "
            f"platform name unless concurrent incompatible versions are documented: {protocol}"
        )


def run_cmd(
    command: list[str],
    cwd: Path,
    timeout: int = 600,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    merged_env = os.environ.copy()
    if env:
        merged_env.update(env)
    merged_env.setdefault("GOPROXY", "https://proxy.golang.org,direct")
    merged_env.setdefault("GOSUMDB", "sum.golang.org")
    merged_env.setdefault("GOTOOLCHAIN", "local")
    completed = subprocess.run(command, cwd=cwd, env=merged_env, text=True, capture_output=True, timeout=timeout, check=False)
    if completed.returncode != 0:
        raise WorkspaceError(
            "command failed\n"
            f"cwd: {cwd}\n"
            f"cmd: {' '.join(command)}\n"
            f"stdout:\n{completed.stdout[-6000:]}\n"
            f"stderr:\n{completed.stderr[-6000:]}"
        )
    return completed


def discover_generated(run_dir: Path, listener_dir: Path | None, connector_dir: Path | None) -> tuple[Path, list[Path]]:
    if listener_dir is None:
        candidates = [
            p
            for p in (run_dir / "generated" / "listener").glob("*")
            if p.is_dir() and (p / "config.yaml").exists() and (p / "Makefile").exists()
        ]
        if len(candidates) != 1:
            raise WorkspaceError(f"expected one generated listener under {run_dir}/generated/listener, got {len(candidates)}")
        listener_dir = candidates[0]
    if connector_dir is None:
        connector_dir = run_dir / "generated" / "agent"
    connectors = sorted(connector_dir.glob("Connector*.h")) + sorted(connector_dir.glob("Connector*.cpp"))
    if not connectors:
        raise WorkspaceError(f"no Connector*.h/cpp files found in {connector_dir}")
    if not any(path.suffix == ".cpp" for path in connectors):
        raise WorkspaceError(f"no Connector*.cpp found in {connector_dir}")
    return listener_dir.resolve(), connectors


def read_listener_metadata(listener_dir: Path) -> tuple[str, str]:
    config = listener_dir / "config.yaml"
    if not config.exists():
        raise WorkspaceError(f"listener config.yaml not found: {config}")
    values: dict[str, str] = {}
    for raw in config.read_text(encoding="utf-8").splitlines():
        if ":" not in raw or raw.lstrip().startswith("#"):
            continue
        key, value = raw.split(":", 1)
        values[key.strip()] = value.strip().strip("\"'")
    name = values.get("listener_name")
    protocol = values.get("protocol")
    if not name or not protocol:
        raise WorkspaceError(f"listener_name/protocol missing in {config}")
    if not LISTENER_NAME_PATTERN.fullmatch(name):
        raise WorkspaceError(
            f"listener_name must match ^Beacon[A-Za-z0-9]+$: {name}"
        )
    validate_protocol(protocol)
    return name, protocol


def default_agent_config() -> dict[str, Any]:
    return {
        "os": "Windows",
        "arch": "x64",
        "format": "Exe",
        "sleep": "3s",
        "jitter": 0,
        "svcname": "AdaptixTest",
        "is_killdate": False,
        "kill_date": "",
        "kill_time": "",
        "is_workingtime": False,
        "start_time": "",
        "end_time": "",
        "iat_hiding": False,
        "is_sideloading": False,
        "sideloading_content": "",
        "dns_resolvers": "",
        "doh_resolvers": "",
        "dns_mode": "udp",
        "user_agent": "Mozilla/5.0",
        "use_proxy": False,
        "proxy_type": "http",
        "proxy_host": "",
        "proxy_port": 0,
        "proxy_username": "",
        "proxy_password": "",
        "rotation_mode": "sequential",
    }


def load_json_file(path: Path | None, default: dict[str, Any] | None = None) -> dict[str, Any]:
    if path is None:
        return dict(default or {})
    with path.open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise WorkspaceError(f"{path} must contain a JSON object")
    merged = dict(default or {})
    merged.update(data)
    return merged
