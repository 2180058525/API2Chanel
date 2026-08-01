from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from .adapters import AdapterContext, load_adapter
from .adapter_freeze import verify_adapter_freeze
from .workspace import WorkspaceError, repo_root_from_here, safe_name, test_layer_root_from_here


def windows_to_wsl_path(path: Path) -> str:
    resolved = path.resolve()
    try:
        completed = subprocess.run(
            ["wsl.exe", "wslpath", "-a", resolved.as_posix()],
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            timeout=10,
            check=False,
        )
        if completed.returncode == 0 and completed.stdout.strip():
            return completed.stdout.strip()
    except Exception:
        pass
    text = resolved.as_posix()
    match = re.match(r"^([A-Za-z]):/(.*)$", text)
    if match:
        return f"/mnt/{match.group(1).lower()}/{match.group(2)}"
    return text


def wsl_to_windows_path(path: str) -> Path:
    try:
        completed = subprocess.run(
            ["wsl.exe", "wslpath", "-w", path],
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            timeout=10,
            check=False,
        )
        if completed.returncode == 0 and completed.stdout.strip():
            return Path(completed.stdout.strip())
    except Exception:
        pass
    match = re.match(r"^/mnt/([A-Za-z])/(.*)$", path)
    if match:
        drive = match.group(1).upper()
        rest = match.group(2).replace("/", os.sep)
        return Path(f"{drive}:{os.sep}{rest}")
    return Path(path)


def run_wsl(command: str, timeout: int = 900) -> subprocess.CompletedProcess[str]:
    completed = subprocess.run(
        ["wsl.exe", "sh", "-lc", command],
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        timeout=timeout,
        check=False,
    )
    if completed.returncode != 0:
        raise WorkspaceError(
            "WSL command failed\n"
            f"cmd: {command}\n"
            f"stdout:\n{completed.stdout[-6000:]}\n"
            f"stderr:\n{completed.stderr[-6000:]}"
        )
    return completed


def wsl_env_prefix(repo_parent: Path, test_root: Path) -> str:
    return (
        "LLMCC_REPO_PARENT="
        + shlex.quote(windows_to_wsl_path(repo_parent))
        + " LLMCC_TEST_LAYER_ROOT="
        + shlex.quote(windows_to_wsl_path(test_root))
        + " "
    )


def popen_wsl(command: str) -> subprocess.Popen[str]:
    return subprocess.Popen(
        ["wsl.exe", "sh", "-lc", command],
        text=True,
        encoding="utf-8",
        errors="replace",
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )


def extract_json_object(output: str) -> dict[str, Any]:
    decoder = json.JSONDecoder()
    for index, char in enumerate(output):
        if char != "{":
            continue
        try:
            parsed, end = decoder.raw_decode(output[index:])
        except json.JSONDecodeError:
            continue
        if output[index + end :].strip() == "":
            if isinstance(parsed, dict):
                return parsed
            break
    raise WorkspaceError(f"could not parse JSON object from output:\n{output[-6000:]}")


def validate_e2e_endpoint_switch(staged_run: Path) -> dict[str, Any]:
    listener_root = staged_run / "generated" / "listener"
    agent_root = staged_run / "generated" / "agent"
    go_files = sorted(listener_root.rglob("*.go"))
    makefiles = sorted(listener_root.rglob("Makefile"))
    cpp_files = sorted(agent_root.glob("Connector*.cpp"))
    go_text = "\n".join(
        path.read_text(encoding="utf-8", errors="ignore") for path in go_files
    )
    make_text = "\n".join(
        path.read_text(encoding="utf-8", errors="ignore") for path in makefiles
    )
    cpp_text = "\n".join(
        path.read_text(encoding="utf-8", errors="ignore") for path in cpp_files
    )
    missing: list[str] = []
    if "llmccE2EMockPort" not in go_text:
        missing.append("listener variable llmccE2EMockPort")
    if "LLMCC_E2E_MOCK_PORT" not in make_text or "llmccE2EMockPort" not in make_text:
        missing.append("listener Makefile test-port ldflag")
    if "LLMCC_E2E_MOCK_PORT" not in cpp_text:
        missing.append("Connector compile-time LLMCC_E2E_MOCK_PORT switch")
    if missing:
        raise WorkspaceError(
            "generated code lacks the compile-time loopback HTTP endpoint contract: "
            + ", ".join(missing)
            + ". Regenerate with the current api2chanel-code-gen skill; e2e will not "
            "rewrite URLs or risk contacting real platform endpoints."
        )
    return {
        "mode": "compile_time_loopback_http",
        "listener_variable": "llmccE2EMockPort",
        "connector_macro": "LLMCC_E2E_MOCK_PORT",
        "source_modified": False,
    }


def stage_run(run_dir: Path, work_dir: Path) -> tuple[Path, dict[str, Any]]:
    staged = work_dir / "source_run"
    if staged.exists():
        shutil.rmtree(staged)
    shutil.copytree(run_dir, staged, ignore=shutil.ignore_patterns("dist", "objects_*"))
    injection = validate_e2e_endpoint_switch(staged)
    return staged, injection


def ensure_wsl_available() -> None:
    if shutil.which("wsl.exe") is None:
        raise WorkspaceError("wsl.exe not found; this e2e command must be launched from Windows with WSL installed")
    missing = []
    for command in ["python3", "go", "make"]:
        completed = subprocess.run(
            ["wsl.exe", "sh", "-lc", f"command -v {shlex.quote(command)} >/dev/null"],
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            timeout=30,
            check=False,
        )
        if completed.returncode != 0:
            missing.append(command)
    if missing:
        raise WorkspaceError(
            "WSL is available, but required build tools are missing: "
            + ", ".join(missing)
            + ". Install them in the default WSL distro, then rerun the e2e command."
        )


def wait_for_tcp(host: str, port: int, timeout: int) -> None:
    import socket

    deadline = time.time() + timeout
    last_error = ""
    while time.time() < deadline:
        try:
            with socket.create_connection((host, port), timeout=1):
                return
        except OSError as exc:
            last_error = str(exc)
            time.sleep(0.5)
    raise WorkspaceError(f"timed out waiting for {host}:{port}: {last_error}")


def terminate_process(proc: subprocess.Popen[str] | None, timeout: int = 10) -> None:
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=timeout)


def run_e2e(
    run_dir: Path,
    work_name: str | None = None,
    mock_port: int = 18080,
    hold_seconds: int = 35,
    run_agent: bool = True,
    agent_timeout: int = 25,
    task_codec_command: str = "pwd",
    adapter_ref: str | Path | None = None,
    variant: str = "happy_path",
) -> dict[str, Any]:
    run_dir = run_dir.resolve()
    mock_base_url = f"http://127.0.0.1:{mock_port}"
    freeze_result = verify_adapter_freeze(run_dir, adapter_ref, mock_base_url)
    ensure_wsl_available()

    repo = repo_root_from_here() / "LLM_CC"
    test_root = test_layer_root_from_here()
    work_dir = test_root / "work" / safe_name(work_name or f"{run_dir.name}-{variant}-wsl-e2e")
    if work_dir.exists():
        shutil.rmtree(work_dir)
    work_dir.mkdir(parents=True)

    adapter = load_adapter(run_dir, None, adapter_ref, mock_base_url)
    if variant not in adapter.variants():
        raise WorkspaceError(f"adapter {adapter.protocol} does not define variant {variant!r}")
    variant_spec = adapter.variant_spec(variant)
    adapter_ctx = AdapterContext(run_dir, adapter.protocol, mock_base_url, variant)
    staged_run, endpoint_injection = stage_run(run_dir, work_dir)
    endpoint_injection["base_url"] = mock_base_url
    endpoint_injection["port"] = mock_port
    state_path = work_dir / "mock_state.json"

    listener_config = work_dir / "listener_config.mock.json"
    listener_config.write_text(
        json.dumps(adapter.default_listener_config(adapter_ctx), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    test_run = test_root / "run.py"
    staged_wsl = windows_to_wsl_path(staged_run)
    config_wsl = windows_to_wsl_path(listener_config)
    run_py_wsl = windows_to_wsl_path(test_run)

    build_cmd = " ".join(
        [
            "python3",
            shlex.quote(run_py_wsl),
            "standalone",
            "--run",
            shlex.quote(staged_wsl),
            "--listener-config",
            shlex.quote(config_wsl),
            "--generate-agent",
            "--e2e-mock-port",
            str(mock_port),
            "--skip-connector",
            "--work-name",
            shlex.quote(safe_name(work_dir.name + "-build")),
        ]
    )
    env_prefix = wsl_env_prefix(repo_root_from_here(), test_root)
    build_output = run_wsl(env_prefix + build_cmd, timeout=1800).stdout
    build_result = extract_json_object(build_output)
    agent_path = None
    agent_dist_path = None
    agent_build = build_result.get("agent_build")
    if isinstance(agent_build, dict):
        output_path = agent_build.get("output_path")
        if isinstance(output_path, str):
            agent_path = wsl_to_windows_path(output_path)
    agent_builder_dist = build_result.get("agent_builder_dist")
    if isinstance(agent_builder_dist, str):
        agent_dist_path = wsl_to_windows_path(agent_builder_dist)

    mock_cmd = " ".join(
        [
            "python3",
            shlex.quote(run_py_wsl),
            "mock-api",
            "--protocol",
            shlex.quote(adapter.protocol),
            "--run",
            shlex.quote(staged_wsl),
            "--host",
            "0.0.0.0",
            "--port",
            str(mock_port),
            "--variant",
            shlex.quote(variant),
            "--state-file",
            shlex.quote(windows_to_wsl_path(state_path)),
        ]
    )
    if adapter.source is not None:
        mock_cmd += " --adapter " + shlex.quote(windows_to_wsl_path(adapter.source))
    elif adapter_ref:
        mock_cmd += " --adapter " + shlex.quote(str(adapter_ref))
    listener_cmd = " ".join(
        [
            "python3",
            shlex.quote(run_py_wsl),
            "standalone",
            "--run",
            shlex.quote(staged_wsl),
            "--listener-config",
            shlex.quote(config_wsl),
            "--start-listener",
            "--e2e-mock-port",
            str(mock_port),
            "--hold-seconds",
            str(hold_seconds),
            "--skip-connector",
            "--work-name",
            shlex.quote(safe_name(work_dir.name + "-listener")),
        ]
    )
    if task_codec_command:
        if agent_dist_path is None:
            raise WorkspaceError("agent builder dist is missing; cannot run task codec assertion")
        listener_cmd += " " + " ".join(
            [
                "--agent-plugin",
                shlex.quote(windows_to_wsl_path(agent_dist_path / "agent_beacon.so")),
                "--agent-module-dir",
                shlex.quote(windows_to_wsl_path(agent_dist_path)),
                "--task-codec-command",
                shlex.quote(task_codec_command),
            ]
        )

    mock_proc: subprocess.Popen[str] | None = None
    listener_proc: subprocess.Popen[str] | None = None
    agent_proc: subprocess.Popen[str] | None = None
    listener_stdout = ""
    try:
        mock_proc = popen_wsl(env_prefix + mock_cmd)
        wait_for_tcp("127.0.0.1", mock_port, timeout=20)

        listener_proc = popen_wsl(env_prefix + listener_cmd)
        time.sleep(6)

        if run_agent:
            if agent_path is None or not agent_path.exists():
                raise WorkspaceError(f"generated agent payload not found: {agent_path}")
            agent_proc = subprocess.Popen([str(agent_path)], cwd=agent_path.parent)
            try:
                agent_proc.wait(timeout=agent_timeout)
            except subprocess.TimeoutExpired:
                pass

        try:
            listener_stdout, _ = listener_proc.communicate(timeout=hold_seconds + 90)
        except subprocess.TimeoutExpired as exc:
            raise WorkspaceError("listener e2e process timed out") from exc
    finally:
        terminate_process(agent_proc)
        terminate_process(listener_proc)
        terminate_process(mock_proc)

    try:
        listener_result = extract_json_object(listener_stdout)
    except Exception:
        listener_result = {}

    harness = listener_result.get("listener_harness", {})
    fake_ts = harness.get("fake_teamserver", {}) if isinstance(harness, dict) else {}
    agents = fake_ts.get("agents", {}) if isinstance(fake_ts, dict) else {}
    task_queued = bool(fake_ts.get("task_queued")) if isinstance(fake_ts, dict) else False
    tasks_queued = fake_ts.get("tasks_queued", 0) if isinstance(fake_ts, dict) else 0
    ticks = fake_ts.get("ticks", []) if isinstance(fake_ts, dict) else []
    task_updates = fake_ts.get("task_updates", []) if isinstance(fake_ts, dict) else []
    task_update_ids = fake_ts.get("task_update_ids", {}) if isinstance(fake_ts, dict) else {}
    process_errors = fake_ts.get("process_errors", []) if isinstance(fake_ts, dict) else []

    base_runtime_ok = (
        bool(agents)
        if run_agent
        else bool(harness.get("started")) if isinstance(harness, dict) else False
    )
    runtime_errors: list[str] = []
    if listener_proc is not None and listener_proc.returncode != 0:
        runtime_errors.append("listener e2e process failed")
    if run_agent and not base_runtime_ok:
        runtime_errors.append("agent did not register through the mock platform")
    if run_agent and task_codec_command:
        if not task_queued:
            runtime_errors.append("no real encoded task was queued")
        if not isinstance(task_update_ids, dict) or len(task_update_ids) < 2:
            processed = fake_ts.get("processed", {}) if isinstance(fake_ts, dict) else {}
            runtime_errors.append(
                "steady-state task codec failed: updates for two distinct task IDs are required, with "
                "the second task released only after a real idle Sleep cycle; "
                f"process_errors={process_errors!r}; processed_agents={list(processed.keys())!r}"
            )
        if not isinstance(tasks_queued, int) or tasks_queued < 2:
            runtime_errors.append(
                f"steady-state task codec failed: expected two queued tasks, got {tasks_queued!r}"
            )
        if not isinstance(ticks, list) or len(ticks) < 2:
            runtime_errors.append(
                "steady-state heartbeat failed: at least two listener ticks are required "
                "across the idle Sleep cycle"
            )

    state_data: dict[str, Any] = {}
    if state_path.exists():
        try:
            state_data = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            state_data = {}
    runtime_observation = {
        "listener_result": listener_result,
        "listener_returncode": listener_proc.returncode if listener_proc is not None else None,
        "listener_stdout_tail": listener_stdout[-3000:],
        "agent_count": len(agents) if isinstance(agents, dict) else 0,
        "heartbeat_count": len(ticks) if isinstance(ticks, list) else 0,
        "tasks_queued": tasks_queued if isinstance(tasks_queued, int) else 0,
        "task_update_count": len(task_updates) if isinstance(task_updates, list) else 0,
        "distinct_task_update_count": len(task_update_ids)
        if isinstance(task_update_ids, dict)
        else 0,
        "runtime_errors": runtime_errors,
    }
    variant_ctx = AdapterContext(run_dir, adapter.protocol, mock_base_url, variant)
    checks = adapter.evaluate_variant(variant_ctx, state_data, runtime_observation)
    checks_ok = bool(checks) and all(item["ok"] for item in checks)
    ok = base_runtime_ok and not runtime_errors and checks_ok

    return {
        "ok": ok,
        "mode": "wsl-e2e",
        "variant": variant,
        "feature": variant_spec["feature"],
        "checks": checks,
        "runtime_errors": runtime_errors,
        "work_dir": str(work_dir),
        "staged_run": str(staged_run),
        "endpoint_injection": endpoint_injection,
        "adapter": str(adapter.source) if adapter.source else adapter.module.__name__,
        "adapter_freeze": freeze_result,
        "mock_base_url": mock_base_url,
        "build_result": build_result,
        "agent_path": str(agent_path) if agent_path else "",
        "task_codec_command": task_codec_command,
        "task_codec_ok": (
            len(task_update_ids) >= 2
            if task_codec_command and isinstance(task_update_ids, dict)
            else False
        ),
        "steady_state_ok": (
            isinstance(task_update_ids, dict)
            and len(task_update_ids) >= 2
            and isinstance(tasks_queued, int)
            and tasks_queued >= 2
            and isinstance(ticks, list)
            and len(ticks) >= 2
        ) if task_codec_command else False,
        "listener_result": listener_result,
    }
