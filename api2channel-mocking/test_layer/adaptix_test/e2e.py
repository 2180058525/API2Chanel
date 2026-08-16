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
            + ". Regenerate with the current api2channel-code-gen skill; e2e will not "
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
    staged.mkdir(parents=True)
    generated = run_dir / "generated"
    if not generated.exists():
        raise WorkspaceError(f"generated source directory is missing: {generated}")
    shutil.copytree(
        generated,
        staged / "generated",
        ignore=shutil.ignore_patterns("dist", "objects_*", "__pycache__", "*.pyc"),
    )
    for name in (
        "api_info.json",
        "communication_model.md",
        "test_adapter.py",
        "adapter_freeze.json",
    ):
        source = run_dir / name
        if source.exists():
            shutil.copy2(source, staged / name)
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


def read_stable_mock_state(
    state_path: Path,
    *,
    timeout: float = 12.0,
    poll_interval: float = 0.15,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Read a complete Mock snapshot after WSL has atomically published it.

    ``Path.replace`` is atomic in the Mock process, but a replacement performed
    through ``/mnt/<drive>`` is not guaranteed to be visible to a Windows reader
    in the same scheduling slice.  Require two consecutive, byte-identical,
    parseable snapshots with a real observations object before evaluating the
    frozen Oracle.  This is synchronization only: no state is synthesized or
    altered here.
    """
    deadline = time.monotonic() + timeout
    attempts = 0
    last_bytes: bytes | None = None
    last_error = "state file was not visible"
    while time.monotonic() < deadline:
        attempts += 1
        try:
            current_bytes = state_path.read_bytes()
            state_data = json.loads(current_bytes.decode("utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            last_bytes = None
            last_error = f"unreadable snapshot: {exc}"
        else:
            observations = state_data.get("observations") if isinstance(state_data, dict) else None
            if not isinstance(observations, dict) or not observations:
                last_bytes = None
                last_error = "snapshot has no observations object"
            elif current_bytes == last_bytes:
                return state_data, {
                    "status": "stable",
                    "attempts": attempts,
                    "state_file": str(state_path),
                }
            else:
                last_bytes = current_bytes
                last_error = "waiting for a consecutive stable snapshot"
        time.sleep(poll_interval)
    return {}, {
        "status": "unavailable",
        "attempts": attempts,
        "state_file": str(state_path),
        "reason": last_error,
    }


def remove_stale_listener_runtime(runtime_root: Path, ready_path: Path) -> None:
    """Remove a prior listener-first run without ever consuming its ready marker."""
    # The marker is the synchronization boundary.  Remove it first so a
    # transient Windows/WSL executable lock cannot make wait_for_agent_build
    # launch an agent produced by an earlier listener instance.
    try:
        ready_path.unlink(missing_ok=True)
    except OSError as exc:
        raise WorkspaceError(f"cannot remove stale agent-ready marker {ready_path}: {exc}") from exc
    if not runtime_root.exists():
        return
    last_error: OSError | None = None
    for _ in range(5):
        try:
            shutil.rmtree(runtime_root)
            return
        except OSError as exc:
            last_error = exc
            time.sleep(0.25)
    raise WorkspaceError(f"cannot reset stale listener runtime {runtime_root}: {last_error}")


def wait_for_agent_build(
    result_path: Path,
    progress_path: Path,
    listener_proc: subprocess.Popen[str],
    timeout: int,
) -> dict[str, Any]:
    deadline = time.time() + timeout
    last_error = ""
    while time.time() < deadline:
        if progress_path.exists():
            try:
                progress = json.loads(progress_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                last_error = f"invalid agent build progress: {exc}"
            else:
                stage = progress.get("stage") if isinstance(progress, dict) else None
                failure = progress.get("error") if isinstance(progress, dict) else None
                if failure:
                    raise WorkspaceError(f"agent build failed at {stage}: {failure}")
                if stage:
                    last_error = f"last agent build stage: {stage}"
        if result_path.exists():
            try:
                result = json.loads(result_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                last_error = str(exc)
            else:
                if (
                    isinstance(result, dict)
                    and result.get("generated") is True
                    and result.get("listener_started") is True
                    and result.get("profile_obtained_after_start") is True
                    and result.get("profile_source") == "running_listener_instance"
                ):
                    return result
                last_error = f"invalid agent readiness evidence: {result!r}"
        if listener_proc.poll() is not None:
            returncode = listener_proc.returncode
            output, _ = listener_proc.communicate()
            raise WorkspaceError(
                "listener exited before producing agent.exe from its running profile\n"
                f"returncode: {returncode}\n"
                f"stdout:\n{output[-6000:]}"
            )
        time.sleep(0.5)
    raise WorkspaceError(f"timed out waiting for running-listener agent build at {result_path}: {last_error}")


def complete_runtime_observation(
    adapter: Any,
    base_runtime: dict[str, Any],
    *,
    variant: str,
    run_agent: bool,
    task_codec_command: str,
    regular_task_updates: Any,
    tasks_queued: Any,
    ticks: Any,
    multipart_driver: dict[str, Any],
) -> dict[str, Any]:
    """Complete evaluator runtime evidence before any adapter check runs."""
    runtime = dict(base_runtime)
    runtime_errors = list(runtime.get("runtime_errors", []))
    runtime["task_codec_ok"] = (
        regular_task_updates >= 2
        if task_codec_command and isinstance(regular_task_updates, int)
        else False
    )
    runtime["steady_state_ok"] = (
        isinstance(regular_task_updates, int)
        and regular_task_updates >= 2
        and isinstance(tasks_queued, int)
        and tasks_queued >= 2
        and isinstance(ticks, list)
        and len(ticks) >= 2
    ) if task_codec_command else False
    runtime["multipart_driver"] = multipart_driver

    declared_evidence, direct_evidence, driver_errors = adapter.execute_runtime_drivers()
    runtime["runtime_driver_evidence"] = declared_evidence
    for runtime_key, evidence in direct_evidence.items():
        if runtime_key in runtime:
            driver_errors.append(
                f"runtime driver evidence key {runtime_key!r} collides with harness evidence"
            )
            continue
        runtime[runtime_key] = evidence
    runtime_errors.extend(driver_errors)
    runtime["runtime_errors"] = runtime_errors
    return runtime


def runtime_report_evidence(runtime: dict[str, Any]) -> dict[str, Any]:
    """Return report fields from the exact object already given to the evaluator."""
    return {
        "multipart_driver": runtime["multipart_driver"],
        "task_codec_ok": runtime["task_codec_ok"],
        "steady_state_ok": runtime["steady_state_ok"],
        "runtime_driver_evidence": runtime.get("runtime_driver_evidence", {}),
    }


def connector_multichunk_fixture_bytes(run_dir: Path) -> int:
    """Return the smallest bounded payload that forces two connector chunks."""
    patterns = (
        re.compile(r"\bCHUNK_RAW_SIZE\s*=\s*(\d+)"),
        re.compile(r"\bMAX_LOGICAL_SIZE\s*=\s*(\d+)(?:ULL|UL|LL|L)?"),
    )
    for connector in sorted((run_dir / "generated" / "agent").glob("Connector*.cpp")):
        source = connector.read_text(encoding="utf-8")
        chunk_match = patterns[0].search(source)
        maximum_match = patterns[1].search(source)
        if chunk_match is None or maximum_match is None:
            continue
        candidate = int(chunk_match.group(1)) + 1
        maximum = int(maximum_match.group(1))
        if 10240 <= candidate <= min(maximum, 1024 * 1024):
            return candidate
    return 0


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
    multipart_bytes: int = 10240,
    agent_resource_cache: Path | None = None,
) -> dict[str, Any]:
    run_dir = run_dir.resolve()
    if not 10240 <= multipart_bytes <= 1024 * 1024:
        raise WorkspaceError("multipart_bytes must be between 10240 and 1048576")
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

    env_prefix = wsl_env_prefix(repo_root_from_here(), test_root)
    build_result: dict[str, Any] = {}
    agent_path = None
    agent_executed = False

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
    listener_work_name = safe_name(work_dir.name + "-listener")
    listener_work_root = test_root / "work" / listener_work_name
    listener_runtime_dir = listener_work_root / "standalone"
    agent_ready_path = listener_runtime_dir / "agent_ready.json"
    agent_progress_path = listener_runtime_dir / "agent_build_progress.json"
    remove_stale_listener_runtime(listener_work_root, agent_ready_path)
    listener_cmd_parts = [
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
        shlex.quote(listener_work_name),
    ]
    if run_agent:
        listener_cmd_parts.append("--generate-agent")
        if agent_resource_cache is not None:
            listener_cmd_parts.extend(
                [
                    "--agent-resource-cache",
                    shlex.quote(windows_to_wsl_path(agent_resource_cache)),
                ]
            )
    if run_agent and task_codec_command:
        listener_cmd_parts.extend(["--task-codec-command", shlex.quote(task_codec_command)])
    if run_agent and variant == "happy_path":
        # The upload verifies Listener -> Agent bytes on disk; the subsequent
        # download verifies the complete Agent -> Listener byte stream.
        listener_cmd_parts.extend(["--multipart-bytes", str(multipart_bytes)])
        multichunk_bytes = connector_multichunk_fixture_bytes(staged_run)
        if multichunk_bytes:
            listener_cmd_parts.extend(["--multipart-multichunk-bytes", str(multichunk_bytes)])
    listener_cmd = " ".join(
        listener_cmd_parts
    )

    mock_proc: subprocess.Popen[str] | None = None
    listener_proc: subprocess.Popen[str] | None = None
    agent_proc: subprocess.Popen[str] | None = None
    listener_stdout = ""
    agent_stdout = ""
    agent_returncode: int | None = None
    agent_running_before_teardown = False
    try:
        mock_proc = popen_wsl(env_prefix + mock_cmd)
        wait_for_tcp("127.0.0.1", mock_port, timeout=20)

        listener_proc = popen_wsl(env_prefix + listener_cmd)

        if run_agent:
            agent_build = wait_for_agent_build(
                agent_ready_path,
                agent_progress_path,
                listener_proc,
                timeout=1800,
            )
            build_result = {
                "agent_build": agent_build,
                "listener_runtime_dir": str(listener_runtime_dir),
            }
            output_path = agent_build.get("output_path")
            if isinstance(output_path, str):
                agent_path = wsl_to_windows_path(output_path)
            if agent_path is None or not agent_path.exists():
                raise WorkspaceError(f"generated agent payload not found: {agent_path}")
            agent_proc = subprocess.Popen(
                [str(agent_path)],
                cwd=agent_path.parent,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                errors="replace",
            )
            agent_executed = True
            try:
                agent_proc.wait(timeout=agent_timeout)
            except subprocess.TimeoutExpired:
                pass
        else:
            time.sleep(2)

        try:
            listener_stdout, _ = listener_proc.communicate(timeout=hold_seconds + 90)
        except subprocess.TimeoutExpired as exc:
            raise WorkspaceError("listener e2e process timed out") from exc
    finally:
        agent_running_before_teardown = agent_proc is not None and agent_proc.poll() is None
        terminate_process(agent_proc)
        if agent_proc is not None:
            try:
                agent_stdout, _ = agent_proc.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                agent_stdout = "<agent output capture timed out>"
            agent_returncode = agent_proc.returncode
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
    tasks_queued_total = fake_ts.get("tasks_queued", 0) if isinstance(fake_ts, dict) else 0
    tasks_queued = fake_ts.get("regular_tasks_queued", tasks_queued_total) if isinstance(fake_ts, dict) else 0
    regular_task_updates = fake_ts.get("regular_task_updates", 0) if isinstance(fake_ts, dict) else 0
    ticks = fake_ts.get("ticks", []) if isinstance(fake_ts, dict) else []
    task_updates = fake_ts.get("task_updates", []) if isinstance(fake_ts, dict) else []
    task_update_ids = fake_ts.get("task_update_ids", {}) if isinstance(fake_ts, dict) else {}
    process_errors = fake_ts.get("process_errors", []) if isinstance(fake_ts, dict) else []
    multipart_queued = bool(fake_ts.get("multipart_queued")) if isinstance(fake_ts, dict) else False
    multipart_verified = bool(fake_ts.get("multipart_result_verified")) if isinstance(fake_ts, dict) else False
    multipart_failure = fake_ts.get("multipart_failure", "") if isinstance(fake_ts, dict) else ""
    multipart_stage = fake_ts.get("multipart_stage", "") if isinstance(fake_ts, dict) else ""
    multipart_file_verified = bool(fake_ts.get("multipart_file_verified")) if isinstance(fake_ts, dict) else False
    multipart_cat_verified = bool(fake_ts.get("multipart_cat_verified")) if isinstance(fake_ts, dict) else False
    multipart_helper_ids = fake_ts.get("multipart_helper_task_ids", {}) if isinstance(fake_ts, dict) else {}
    multipart_upload_id = fake_ts.get("multipart_upload_task_id", "") if isinstance(fake_ts, dict) else ""
    task_dispatch_batches = fake_ts.get("task_dispatch_batches", []) if isinstance(fake_ts, dict) else []
    multipart_driver = {
        "enabled": variant == "happy_path" and run_agent,
        "fixture_bytes": (
            (fake_ts.get("multipart_fixture_sizes") or [multipart_bytes])[0]
            if variant == "happy_path" and run_agent and isinstance(fake_ts, dict)
            else 0
        ),
        "fixture_sizes": (
            fake_ts.get("multipart_fixture_sizes", [])
            if variant == "happy_path" and run_agent and isinstance(fake_ts, dict)
            else []
        ),
        "fixtures_completed": (
            fake_ts.get("multipart_fixtures_completed", 0)
            if variant == "happy_path" and run_agent and isinstance(fake_ts, dict)
            else 0
        ),
        "queued": multipart_queued,
        "result_verified": multipart_verified,
        "failure": multipart_failure,
        "payload_sha256": (
            fake_ts.get("multipart_payload_sha256", "") if isinstance(fake_ts, dict) else ""
        ),
        "remote_path": (
            fake_ts.get("multipart_remote_path", "") if isinstance(fake_ts, dict) else ""
        ),
        "cat_task_id": (
            fake_ts.get("multipart_cat_task_id", "") if isinstance(fake_ts, dict) else ""
        ),
    }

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
        if not isinstance(regular_task_updates, int) or regular_task_updates < 2:
            processed = fake_ts.get("processed", {}) if isinstance(fake_ts, dict) else {}
            runtime_errors.append(
                "steady-state task codec failed: updates for two distinct task IDs are required, with "
                "the second task released only after a real idle Sleep cycle; "
                f"process_errors={process_errors!r}; processed_agents={list(processed.keys())!r}; "
                f"regular_updates={regular_task_updates!r}"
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
        if variant == "happy_path" and (not multipart_queued or not multipart_verified):
            runtime_errors.append(
                "capacity upload/download fixture did not complete through the real Beacon codec: "
                f"queued={multipart_queued!r}; verified={multipart_verified!r}; "
                f"failure={multipart_failure!r}"
            )
        if variant == "happy_path":
            helper_ids = (
                {task_id for task_id, present in multipart_helper_ids.items() if present}
                if isinstance(multipart_helper_ids, dict)
                else set()
            )
            helper_batch_indexes = [
                index
                for index, batch in enumerate(task_dispatch_batches)
                if isinstance(batch, list) and helper_ids.intersection(batch)
            ] if isinstance(task_dispatch_batches, list) else []
            upload_batch_indexes = [
                index
                for index, batch in enumerate(task_dispatch_batches)
                if isinstance(batch, list) and multipart_upload_id in batch
            ] if isinstance(task_dispatch_batches, list) and multipart_upload_id else []
            queue_interleaving_ok = (
                bool(helper_ids)
                and bool(helper_batch_indexes)
                and bool(upload_batch_indexes)
                and max(helper_batch_indexes) < min(upload_batch_indexes)
                and all(
                    multipart_upload_id not in task_dispatch_batches[index]
                    for index in helper_batch_indexes
                )
            )
            if not queue_interleaving_ok:
                runtime_errors.append(
                    "FakeTeamserver did not exercise the production upload queue interleaving: "
                    f"helper_ids={sorted(helper_ids)!r}; upload_id={multipart_upload_id!r}; "
                    f"dispatch_batches={task_dispatch_batches!r}"
                )
            if multipart_stage != "complete" or not multipart_file_verified or not multipart_cat_verified:
                runtime_errors.append(
                    "multipart lifecycle did not reach durable upload, cat verification, and cleanup: "
                    f"stage={multipart_stage!r}; file_verified={multipart_file_verified!r}; "
                    f"cat_verified={multipart_cat_verified!r}"
                )

    agent_build_evidence = build_result.get("agent_build", {})
    lifecycle_evidence = {
        "listener_started": (
            agent_build_evidence.get("listener_started") is True
            if isinstance(agent_build_evidence, dict)
            else False
        ),
        "profile_source": (
            agent_build_evidence.get("profile_source", "")
            if isinstance(agent_build_evidence, dict)
            else ""
        ),
        "profile_obtained_after_start": (
            agent_build_evidence.get("profile_obtained_after_start") is True
            if isinstance(agent_build_evidence, dict)
            else False
        ),
        "agent_built": (
            agent_build_evidence.get("generated") is True
            if isinstance(agent_build_evidence, dict)
            else False
        ),
        "agent_executed": agent_executed,
        "functional_assertions_evaluated": True,
    }
    lifecycle_sequence_ok = (
        not run_agent
        or (
            lifecycle_evidence["listener_started"]
            and lifecycle_evidence["profile_obtained_after_start"]
            and lifecycle_evidence["profile_source"] == "running_listener_instance"
            and lifecycle_evidence["agent_built"]
            and lifecycle_evidence["agent_executed"]
        )
    )
    lifecycle_evidence["sequence_ok"] = lifecycle_sequence_ok
    if run_agent and not lifecycle_sequence_ok:
        runtime_errors.append("listener/agent lifecycle sequence evidence is incomplete")

    state_data, state_snapshot = read_stable_mock_state(state_path)
    agent_liveness = {
        "started": agent_proc is not None,
        "running_before_harness_teardown": agent_running_before_teardown,
        "terminated_by_harness": agent_running_before_teardown,
        "returncode_after_harness_teardown": agent_returncode,
        "returncode_is_runtime_failure": bool(
            agent_proc is not None
            and not agent_running_before_teardown
            and agent_returncode not in (None, 0)
        ),
    }
    base_runtime_observation = {
        "listener_result": listener_result,
        "listener_returncode": listener_proc.returncode if listener_proc is not None else None,
        "listener_stdout_tail": listener_stdout[-3000:],
        "agent_returncode": agent_returncode,
        "agent_liveness": agent_liveness,
        "agent_stdout_tail": agent_stdout[-3000:],
        "agent_count": len(agents) if isinstance(agents, dict) else 0,
        "heartbeat_count": len(ticks) if isinstance(ticks, list) else 0,
        "tasks_queued": tasks_queued if isinstance(tasks_queued, int) else 0,
        "tasks_queued_total": tasks_queued_total if isinstance(tasks_queued_total, int) else 0,
        "task_update_count": len(task_updates) if isinstance(task_updates, list) else 0,
        "distinct_task_update_count": regular_task_updates if isinstance(regular_task_updates, int) else 0,
        "runtime_errors": runtime_errors,
        "lifecycle_evidence": lifecycle_evidence,
        "multipart_queued": multipart_queued,
        "multipart_result_verified": multipart_verified,
        "multipart_failure": multipart_failure,
    }
    runtime_observation = complete_runtime_observation(
        adapter,
        base_runtime_observation,
        variant=variant,
        run_agent=run_agent,
        task_codec_command=task_codec_command,
        regular_task_updates=regular_task_updates,
        tasks_queued=tasks_queued,
        ticks=ticks,
        multipart_driver=multipart_driver,
    )
    runtime_errors = runtime_observation["runtime_errors"]
    variant_ctx = AdapterContext(run_dir, adapter.protocol, mock_base_url, variant)
    observations = state_data.get("observations") if isinstance(state_data, dict) else None
    if not isinstance(observations, dict) or not observations:
        # A Mock state snapshot can be unavailable if its process exits before the
        # initial atomic write is visible on the Windows/WSL boundary.  Do not
        # invoke a platform evaluator with a fabricated state: retain a compact
        # diagnostic and turn every declared check into an explicit E2E failure.
        state_kind = type(state_data).__name__
        state_keys = sorted(state_data) if isinstance(state_data, dict) else []
        diagnostic = (
            "mock state has no observations object; evaluator was not invoked "
            f"(state_file={state_path}, state_type={state_kind}, keys={state_keys!r}, "
            f"snapshot={state_snapshot!r})"
        )
        runtime_errors.append(diagnostic)
        checks = [
            {"id": check_id, "ok": False, "details": diagnostic}
            for check_id in variant_spec["checks"]
        ]
    else:
        checks = adapter.evaluate_variant(variant_ctx, state_data, runtime_observation)
    checks_ok = bool(checks) and all(item["ok"] for item in checks)
    ok = base_runtime_ok and lifecycle_sequence_ok and not runtime_errors and checks_ok

    runtime_report = runtime_report_evidence(runtime_observation)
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
        "lifecycle_evidence": lifecycle_evidence,
        "task_codec_command": task_codec_command,
        **runtime_report,
        # Preserve the merged Go harness output even when standalone exits
        # before printing its final JSON object (for example, ext.Stop returns
        # a listener-loop error).  Without this, the summary only reports an
        # empty listener result and hides the actionable failure.
        "listener_stdout_tail": listener_stdout[-3000:],
        "agent_returncode": agent_returncode,
        "agent_liveness": agent_liveness,
        "mock_state_snapshot": state_snapshot,
        "agent_stdout_tail": agent_stdout[-3000:],
        "listener_result": listener_result,
    }
