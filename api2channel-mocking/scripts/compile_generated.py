#!/usr/bin/env python3
from __future__ import annotations

import json
import argparse
import os
import re
import shutil
import shlex
import subprocess
import sys
from pathlib import Path


DEFAULT_E2E_MAX_WORKERS = 5


def run(
    command: list[str],
    cwd: Path,
    timeout: int = 180,
    env: dict[str, str] | None = None,
    capture_full_stdout: bool = False,
) -> dict:
    merged_env = os.environ.copy()
    if env:
        merged_env.update(env)
    merged_env.setdefault("GOPROXY", "https://proxy.golang.org,direct")
    merged_env.setdefault("GOSUMDB", "sum.golang.org")
    merged_env.setdefault("GOTOOLCHAIN", "local")
    try:
        completed = subprocess.run(
            command,
            cwd=cwd,
            env=merged_env,
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            timeout=timeout,
            check=False,
        )
        result = {
            "command": command,
            "cwd": str(cwd),
            "returncode": completed.returncode,
            "stdout": completed.stdout[-12000:],
            "stderr": completed.stderr[-12000:],
        }
        if capture_full_stdout:
            result["_full_stdout"] = completed.stdout
        return result
    except Exception as exc:
        return {
            "command": command,
            "cwd": str(cwd),
            "returncode": -1,
            "stdout": "",
            "stderr": f"{type(exc).__name__}: {exc}",
        }


def wslpath(path: Path) -> str:
    completed = subprocess.run(
        ["wsl.exe", "wslpath", "-a", path.resolve().as_posix()],
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        timeout=10,
        check=False,
    )
    if completed.returncode == 0 and completed.stdout.strip():
        return completed.stdout.strip()
    text = path.resolve().as_posix()
    if len(text) > 2 and text[1] == ":":
        return "/mnt/" + text[0].lower() + text[2:]
    return text


def run_shell_script(
    command: list[str],
    cwd: Path,
    timeout: int = 180,
    env: dict[str, str] | None = None,
) -> dict:
    if os.name != "nt":
        return run(command, cwd, timeout, env=env)
    if shutil.which("wsl.exe") is None:
        return {
            "command": command,
            "cwd": str(cwd),
            "returncode": -1,
            "stdout": "",
            "stderr": "wsl.exe not found; cannot run shell script on Windows",
        }
    script = wslpath(Path(command[0]))
    args = [wslpath(Path(arg)) if Path(arg).drive else arg for arg in command[1:]]
    wsl_cwd = wslpath(cwd)
    env_args: list[str] = []
    for key, value in (env or {}).items():
        converted = wslpath(Path(value)) if Path(value).drive else value
        env_args.append(f"{key}={shlex.quote(converted)}")
    command_text = " ".join(["env"] + env_args + [shlex.quote(script)] + [shlex.quote(arg) for arg in args])
    shell_cmd = "cd " + shlex.quote(wsl_cwd) + " && " + command_text
    completed = subprocess.run(
        ["wsl.exe", "sh", "-lc", shell_cmd],
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        timeout=timeout,
        check=False,
    )
    return {
        "command": command,
        "cwd": str(cwd),
        "returncode": completed.returncode,
        "stdout": completed.stdout[-12000:],
        "stderr": completed.stderr[-12000:],
    }


def find_one(paths: list[Path], label: str) -> Path:
    if not paths:
        raise SystemExit(f"missing {label}")
    if len(paths) > 1:
        names = "\n".join(str(path) for path in paths)
        raise SystemExit(f"multiple {label} candidates:\n{names}")
    return paths[0]


def iter_method_bodies(source: str, method_name: str):
    pattern = re.compile(
        rf"void\s+(?P<qualified>(?:[A-Za-z_]\w*::)+{re.escape(method_name)})\s*"
        rf"\((?P<params>[^)]*)\)\s*\{{"
    )
    for match in pattern.finditer(source):
        depth = 1
        pos = match.end()
        while pos < len(source) and depth:
            if source[pos] == "{":
                depth += 1
            elif source[pos] == "}":
                depth -= 1
            pos += 1
        if depth == 0:
            yield match.group("qualified"), match.group("params"), source[match.end():pos - 1]


def connector_semantic_errors(connector_cpp: Path) -> list[str]:
    source = connector_cpp.read_text(encoding="utf-8", errors="replace")
    errors: list[str] = []

    for qualified, _params, body in iter_method_bodies(source, "Sleep"):
        delegates_to_framework = "Connector::Sleep" in body
        converts_to_milliseconds = bool(re.search(r"(?:\*\s*1000\b|\b1000\s*\*)", body))
        rewrites_working_sleep = bool(re.search(r"\bworkingSleep\s*=", body))
        calls_os_wait = bool(
            re.search(r"\bWaitForSingleObject\s*\(", body)
            or re.search(r"(?<!Connector)::Sleep\s*\(", body)
        )

        if delegates_to_framework and converts_to_milliseconds and rewrites_working_sleep:
            errors.append(
                f"{qualified}: converts a value to milliseconds before passing workingSleep "
                "to Connector::Sleep; framework Sleep inputs are seconds"
            )
        if calls_os_wait and not delegates_to_framework:
            errors.append(
                f"{qualified}: bypasses Connector::Sleep with a direct millisecond wait; "
                "preserve framework workingSleep/sleepDelay/jitter semantics and delegate in seconds"
            )

    for qualified, params, body in iter_method_bodies(source, "Debug"):
        if "..." not in params:
            continue
        has_vararg_start = bool(re.search(r"\bva_start\s*\(", body))
        has_formatter = bool(re.search(r"\b(?:vsnprintf|_vsnprintf|wvsprintfA|wvsprintfW)\s*\(", body))
        if not (has_vararg_start and has_formatter):
            errors.append(
                f"{qualified}: variadic logger does not render format arguments with va_list; "
                "runtime logs would retain placeholders such as %s or %lu"
            )

    return errors


def agent_identity_semantic_errors(connector_cpp: Path) -> list[str]:
    """Reject the recurring encrypted-beat AgentID confusion before runtime."""
    source = connector_cpp.read_text(encoding="utf-8", errors="replace")
    errors: list[str] = []
    framework_agent_id = re.search(
        r"(?:this\s*->\s*)?agent\s*->\s*info\s*->\s*agent_id\b",
        source,
    )
    if framework_agent_id is None:
        errors.append(
            "AgentID contract: Connector must obtain the real AgentID from "
            "this->agent->info->agent_id after SetAgent"
        )

    fixed_index = re.compile(
        r"\b(?:beat|beat_data)\s*\[\s*[4-7]\s*\]",
        re.IGNORECASE,
    )
    fixed_pointer = re.compile(
        r"\b(?:beat|beat_data)\s*\+\s*4\b",
        re.IGNORECASE,
    )
    if fixed_index.search(source) or fixed_pointer.search(source):
        errors.append(
            "AgentID contract: Connector reads encrypted beat bytes 4..7; beat is opaque "
            "ciphertext and must only be copied/transported"
        )
    return errors


def watermark_identity_semantic_errors(listener_dir: Path, connector_cpp: Path) -> list[str]:
    """Require framework Listener Watermark and reject the removed generation field."""
    connector_source = connector_cpp.read_text(encoding="utf-8", errors="replace")
    listener_source = "\n".join(
        path.read_text(encoding="utf-8", errors="replace")
        for path in listener_dir.glob("*.go")
    )
    errors: list[str] = []
    if "watermark" not in connector_source.lower():
        errors.append(
            "Listener identity contract: Connector must obtain listener_id from "
            "TransportProfile.Watermark"
        )
    if re.search(r"\bgeneration\b", connector_source, re.IGNORECASE) or re.search(
        r"\bgeneration\b", listener_source, re.IGNORECASE
    ):
        errors.append(
            "Listener identity contract: generated protocol must not define or transport generation"
        )
    return errors


def generated_identity_errors(run_dir: Path, listener_dir: Path, connector_cpp: Path) -> list[str]:
    """Compare generated names with the sole canonical identity in api_info.json."""
    errors: list[str] = []
    try:
        api_info = json.loads((run_dir / "api_info.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return [f"identity contract: cannot read api_info.json: {exc}"]
    protocol = api_info.get("protocol")
    listener_name = api_info.get("listener_name")
    if not isinstance(protocol, str) or not protocol:
        errors.append("identity contract: api_info.protocol is missing")
        return errors
    if not isinstance(listener_name, str) or not re.fullmatch(r"Beacon[A-Za-z0-9]+", listener_name):
        errors.append("identity contract: api_info.listener_name is missing or invalid")
        return errors

    values: dict[str, str] = {}
    config_path = listener_dir / "config.yaml"
    for raw in config_path.read_text(encoding="utf-8", errors="replace").splitlines():
        if ":" in raw and not raw.lstrip().startswith("#"):
            key, value = raw.split(":", 1)
            values[key.strip()] = value.strip().strip("\"'")
    if values.get("protocol") != protocol:
        errors.append(
            "identity contract: Listener config protocol differs from api_info.protocol: "
            f"expected={protocol!r}, actual={values.get('protocol')!r}"
        )
    if values.get("listener_name") != listener_name:
        errors.append(
            "identity contract: Listener config listener_name differs from api_info.listener_name: "
            f"expected={listener_name!r}, actual={values.get('listener_name')!r}"
        )
    expected_dir = f"beacon_listener_{protocol}"
    if listener_dir.name != expected_dir:
        errors.append(
            f"identity contract: listener directory must be {expected_dir!r}, "
            f"got {listener_dir.name!r}"
        )
    connector_suffix = listener_name.removeprefix("Beacon")
    expected_connector = f"Connector{connector_suffix}.cpp"
    if connector_cpp.name != expected_connector:
        errors.append(
            f"identity contract: Connector filename must be {expected_connector!r}, "
            f"got {connector_cpp.name!r}"
        )
    return errors


def endpoint_injection_errors(listener_dir: Path, connector_cpp: Path) -> list[str]:
    go_source = "\n".join(
        path.read_text(encoding="utf-8", errors="replace")
        for path in listener_dir.rglob("*.go")
    )
    makefile = (listener_dir / "Makefile").read_text(
        encoding="utf-8", errors="replace"
    )
    connector_source = connector_cpp.read_text(
        encoding="utf-8", errors="replace"
    )
    errors: list[str] = []

    if not re.search(r"\bvar\s+llmccE2EMockPort\s+string\b", go_source):
        errors.append(
            "listener endpoint contract: missing package string variable llmccE2EMockPort"
        )
    if (
        "LLMCC_E2E_MOCK_PORT" not in makefile
        or not re.search(
            r"-X\s+(?:['\"])?main\.llmccE2EMockPort(?:=|\$)",
            makefile,
        )
    ):
        errors.append(
            "listener endpoint contract: Makefile does not inject "
            "main.llmccE2EMockPort from LLMCC_E2E_MOCK_PORT"
        )
    if "LLMCC_E2E_MOCK_PORT" not in connector_source:
        errors.append(
            "Connector endpoint contract: missing LLMCC_E2E_MOCK_PORT compile-time switch"
        )
    if "http://127.0.0.1:" not in go_source:
        errors.append(
            "listener endpoint contract: test switch does not construct a loopback HTTP origin"
        )
    if "http://127.0.0.1:" not in connector_source:
        errors.append(
            "Connector endpoint contract: test switch does not construct a loopback HTTP origin"
        )
    for config_name in ("config.yaml", "ax_config.axs"):
        config_path = listener_dir / config_name
        if not config_path.exists():
            continue
        config_text = config_path.read_text(encoding="utf-8", errors="replace")
        if "llmccE2EMockPort" in config_text or "LLMCC_E2E_MOCK_PORT" in config_text:
            errors.append(
                f"endpoint contract: {config_name} exposes the test-only mock port"
            )
    return errors


def _defined_function_body(source: str, qualified_name: str) -> str | None:
    match = re.search(
        rf"\b{re.escape(qualified_name)}\s*\([^;{{}}]*\)\s*(?:const\s*)?\{{",
        source,
    )
    if not match:
        return None
    depth = 1
    pos = match.end()
    while pos < len(source) and depth:
        if source[pos] == "{":
            depth += 1
        elif source[pos] == "}":
            depth -= 1
        pos += 1
    return source[match.end():pos - 1] if depth == 0 else None


def selected_payload_requires_base64_decode(run_dir: Path) -> bool:
    """Keep the generic Base64 gate for text bindings, but not raw media."""
    try:
        api_info = json.loads((run_dir / "api_info.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        # Preserve the stricter historical check when the contract is unreadable.
        return True
    carrier_contract = api_info.get("carrier_contract")
    selection = (
        carrier_contract.get("capacity_selection")
        if isinstance(carrier_contract, dict)
        else None
    )
    binding = (
        selection.get("selected_payload_binding")
        if isinstance(selection, dict)
        else None
    )
    encoding = binding.get("encoding") if isinstance(binding, dict) else None
    return str(encoding).lower() not in {
        "binary",
        "binary_envelope",
        "raw",
        "raw_media",
    }


def universal_chunk_semantic_errors(
    run_dir: Path,
    listener_dir: Path,
    connector_cpp: Path,
) -> list[str]:
    connector_header = connector_cpp.with_suffix(".h")
    connector_source = connector_cpp.read_text(encoding="utf-8", errors="replace")
    connector_all = connector_source
    if connector_header.exists():
        connector_all += "\n" + connector_header.read_text(
            encoding="utf-8", errors="replace"
        )
    listener_source = "\n".join(
        path.read_text(encoding="utf-8", errors="replace")
        for path in listener_dir.glob("*.go")
    )
    errors: list[str] = []

    connector_class_match = re.search(
        r"\bclass\s+(Connector[A-Za-z0-9_]+)\s*:\s*public\s+Connector\b",
        connector_all,
    )
    connector_class = connector_class_match.group(1) if connector_class_match else None
    connector_functions = (
        "SendDataChunked",
        "AcceptTaskChunk",
        "OpenChunkTempFile",
        "WriteChunkToTempFile",
        "ReadChunkTempFile",
        "FinalizeChunkAssembly",
        "ResetChunkState",
    )
    for name in connector_functions:
        if not re.search(rf"\b{re.escape(name)}\s*\(", connector_all):
            errors.append(f"all-channel chunk contract: Connector is missing {name}")
            continue
        qualified = f"{connector_class}::{name}" if connector_class else name
        body = _defined_function_body(connector_source, qualified)
        if body is None:
            errors.append(f"all-channel chunk contract: {name} has no complete definition")
            continue
        compact = re.sub(r"(?s)/\*.*?\*/|//[^\r\n]*|\s+", "", body)
        compact_without_void_casts = re.sub(r"\(void\)[^;]+;", "", compact)
        if (
            not compact_without_void_casts
            or compact_without_void_casts in {"returnTRUE;", "returnFALSE;"}
            or re.search(r"\b(?:TODO|not\s+implemented)\b", body, re.IGNORECASE)
        ):
            errors.append(f"all-channel chunk contract: {name} is a placeholder")
        definition_count = len(
            re.findall(rf"\b{re.escape(qualified)}\s*\(", connector_source)
        )
        total_count = len(re.findall(rf"\b{re.escape(name)}\s*\(", connector_source))
        if definition_count == 1 and total_count <= 1:
            errors.append(
                f"all-channel chunk contract: {name} is defined but unreachable from runtime flow"
            )

    required_connector_markers = {
        "checked 64-bit temp-file seek": r"\bSetFilePointerEx\s*\(",
        "temp-file write": r"\bWriteFile\s*\(",
        "chunk bitmap/state": r"\bchunk_(?:seen|received|part_sizes)\b",
        "logical payload hash": r"\b(?:payload_sha256|payload_hash|SHA256)\b",
    }
    if selected_payload_requires_base64_decode(run_dir):
        required_connector_markers["per-chunk Base64 decode"] = (
            r"\b(?:TransportBase64Decode|Base64Decode)\s*\("
        )
    for label, pattern in required_connector_markers.items():
        if not re.search(pattern, connector_all, re.IGNORECASE):
            errors.append(f"all-channel chunk contract: Connector lacks {label}")

    listener_functions = (
        "splitPayload",
        "acceptChunk",
        "finalizeChunkAssembly",
        "cleanupChunkAssemblies",
    )
    for name in listener_functions:
        definition = re.search(
            rf"\bfunc\s+(?:\([^)]*\)\s*)?{re.escape(name)}\s*\(",
            listener_source,
        )
        if not definition:
            errors.append(f"all-channel chunk contract: Listener is missing {name}")
            continue
        if len(re.findall(rf"\b{re.escape(name)}\s*\(", listener_source)) <= 1:
            errors.append(
                f"all-channel chunk contract: Listener {name} is defined but unreachable from runtime flow"
            )

    listener_markers = {
        "chunk identity": r"\b(?:msg_id|MsgID)\b",
        "chunk index": r"\b(?:chunk_index|ChunkIndex|\bseq\b|\bSeq\b)",
        "chunk total": r"\b(?:chunk_total|ChunkTotal|\btotal\b|\bTotal\b)",
        "assembly timeout/cleanup": r"\b(?:timeout|expires|CreatedAt|createdAt)\b",
        "payload hash": r"\b(?:payload_sha256|PayloadSHA256|payloadHash|sha256)\b",
    }
    for label, pattern in listener_markers.items():
        if not re.search(pattern, listener_source, re.IGNORECASE):
            errors.append(f"all-channel chunk contract: Listener lacks {label}")

    return errors


def carrier_capacity_semantic_errors(
    run_dir: Path,
    listener_dir: Path,
    connector_cpp: Path,
) -> list[str]:
    errors: list[str] = []
    api_info_path = run_dir / "api_info.json"
    try:
        api_info = json.loads(api_info_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return [f"capacity contract: cannot read api_info.json: {exc}"]
    carrier_contract = api_info.get("carrier_contract")
    selection = (
        carrier_contract.get("capacity_selection")
        if isinstance(carrier_contract, dict)
        else None
    )
    if not isinstance(selection, dict):
        return ["capacity contract: carrier_contract.capacity_selection is missing"]
    selected_safe = selection.get("selected_safe_raw_payload_bytes")
    if selection.get("minimum_safe_raw_bytes") != 10240:
        errors.append("capacity contract: minimum_safe_raw_bytes must equal 10240")
    if not isinstance(selected_safe, int) or selected_safe < 10240:
        errors.append("capacity contract: selected_safe_raw_payload_bytes must be >= 10240")
        return errors

    connector_text = connector_cpp.read_text(encoding="utf-8", errors="replace")
    listener_text = "\n".join(
        path.read_text(encoding="utf-8", errors="replace")
        for path in listener_dir.rglob("*.go")
    )
    connector_match = re.search(
        r"\bCHUNK_RAW_SIZE\b[^=;\r\n]*=\s*(\d+)", connector_text
    )
    listener_match = re.search(
        r"\b(?:chunkRawSize|CHUNK_RAW_SIZE)\b[^=;\r\n]*=\s*(\d+)",
        listener_text,
    )
    if connector_match is None:
        errors.append("capacity contract: Connector lacks literal CHUNK_RAW_SIZE")
    if listener_match is None:
        errors.append("capacity contract: Listener lacks literal chunkRawSize")
    if connector_match is not None and listener_match is not None:
        connector_size = int(connector_match.group(1))
        listener_size = int(listener_match.group(1))
        if connector_size != listener_size:
            errors.append("capacity contract: Listener and Connector chunk sizes differ")
        if connector_size < 10240:
            errors.append("capacity contract: CHUNK_RAW_SIZE must be >= 10240")
        if connector_size > selected_safe:
            errors.append(
                "capacity contract: CHUNK_RAW_SIZE exceeds selected_safe_raw_payload_bytes"
            )
    return errors


def materialized_selected_topology(model_text: str) -> str:
    section_match = re.search(
        r"(?ms)^##\s*已物化的平台拓扑\s*$\n(?P<body>.*?)(?=^##\s|\Z)",
        model_text,
    )
    if not section_match:
        return ""
    section = section_match.group("body")
    selected_match = re.search(
        r"(?:选中|已选)拓扑\s*(?:为|[:：=])\s*`?([a-z][a-z0-9_]*)`?",
        section,
        re.IGNORECASE,
    )
    if selected_match:
        return selected_match.group(1).lower()
    table_match = re.search(
        r"(?im)^\|\s*(?:topology|拓扑)\s*\|\s*`?([a-z][a-z0-9_]*)`?\s*\|",
        section,
    )
    return table_match.group(1).lower() if table_match else ""


def file_object_semantic_errors(
    run_dir: Path,
    listener_dir: Path,
    connector_cpp: Path,
) -> list[str]:
    api_info_path = run_dir / "api_info.json"
    model_path = run_dir / "communication_model.md"
    if not api_info_path.exists() or not model_path.exists():
        return []
    try:
        api_info = json.loads(api_info_path.read_text(encoding="utf-8"))
        model_text = model_path.read_text(encoding="utf-8", errors="replace")
    except (OSError, json.JSONDecodeError):
        return []

    runtime_slice = json.dumps(
        {
            "selected_apis": api_info.get("selected_apis", {}),
            "carrier_contract": api_info.get("carrier_contract", {}),
        },
        ensure_ascii=False,
    ).lower()
    selected_topology = materialized_selected_topology(model_text)
    is_file_object = (
        selected_topology == "listener_agent_direction_carrier"
        and any(
            marker in runtime_slice
            for marker in ("file", "folder", "blob", "media_body", "upload_session")
        )
    )
    if not is_file_object:
        return []

    connector_parts = [connector_cpp.read_text(encoding="utf-8", errors="replace")]
    connector_header = connector_cpp.with_suffix(".h")
    if connector_header.exists():
        connector_parts.append(connector_header.read_text(encoding="utf-8", errors="replace"))
    connector_source = "\n".join(connector_parts)
    listener_source = "\n".join(
        path.read_text(encoding="utf-8", errors="replace")
        for path in listener_dir.glob("*.go")
    )
    connector_lower = connector_source.lower()
    listener_lower = listener_source.lower()
    errors: list[str] = []

    connector_terms = {
        "agent folder": ("agent_folder", "agentfolder"),
        "uplink folder": ("uplink",),
        "downlink folder": ("downlink",),
        "steady poll": ("poll", "heartbeat"),
        "Listener Watermark": ("watermark",),
    }
    for label, alternatives in connector_terms.items():
        if not any(term in connector_lower for term in alternatives):
            errors.append(f"File/Object connector is missing {label} state/flow")

    listener_terms = {
        "Agent-folder discovery": ("listfolders", "list_folders", "child folder"),
        "uplink polling": ("uplink",),
        "downlink creation": ("downlink",),
        "valid poll registration": ("poll", "heartbeat"),
        "Listener Watermark": ("watermark",),
    }
    for label, alternatives in listener_terms.items():
        if not any(term in listener_lower for term in alternatives):
            errors.append(f"File/Object listener is missing {label}")

    if "setfilepointerex" not in connector_lower:
        errors.append("File/Object connector does not use a 64-bit temp-file seek (SetFilePointerEx)")
    if not re.search(r"\bwritefile\s*\(", connector_source, re.IGNORECASE):
        errors.append("File/Object connector does not write decoded chunks to a temp file")
    if not re.search(r"chunk[_a-z]*temp|temp[_a-z]*file", connector_lower):
        errors.append("File/Object connector has no explicit chunk temp-file assembly state")
    if re.search(r"\bBYTE\s*\*\s*\*\s*chunk_(?:parts|buffers|data)\b", connector_source):
        errors.append(
            "File/Object connector stores all decoded chunk bodies in BYTE**; "
            "use per-chunk decode plus temp-file offset writes"
        )

    upload_strategy = api_info.get("upload_strategy", {})
    selected_mode = str(upload_strategy.get("selected_mode", "")).lower()
    resumable_contract = selected_mode == "resumable"
    if not resumable_contract:
        for operation in api_info.get("selected_apis", {}).values():
            if not isinstance(operation, dict):
                continue
            session = operation.get("upload_session", {})
            if isinstance(session, dict) and session.get("kind") == "resumable_upload":
                resumable_contract = True
                break
    if resumable_contract:
        combined_lower = connector_lower + "\n" + listener_lower
        if "resumable" not in combined_lower:
            errors.append("resumable upload is selected but no resumable implementation is present")
        if not any(
            marker in combined_lower
            for marker in ("content-range", "contents-range", "chunksize", "chunk_size", "upload session")
        ):
            errors.append(
                "resumable upload is selected but range/progress or transport-chunk handling is missing"
            )

    return errors


def summarize_e2e_output(output: str, returncode: int) -> dict:
    try:
        parsed = json.loads(output)
    except json.JSONDecodeError:
        return {"ok": returncode == 0, "variants": [], "parse_error": "e2e output was not JSON"}

    variants = []
    for item in parsed.get("variants", []):
        if not isinstance(item, dict):
            continue
        result = item.get("result") if isinstance(item.get("result"), dict) else item
        listener_result = result.get("listener_result", {}) if isinstance(result, dict) else {}
        listener_harness = listener_result.get("listener_harness", {}) if isinstance(listener_result, dict) else {}
        fake_teamserver = listener_harness.get("fake_teamserver", {}) if isinstance(listener_harness, dict) else {}
        agents = fake_teamserver.get("agents", {}) if isinstance(fake_teamserver, dict) else {}
        ticks = fake_teamserver.get("ticks", []) if isinstance(fake_teamserver, dict) else []
        tasks_queued = fake_teamserver.get("tasks_queued", 0) if isinstance(fake_teamserver, dict) else 0
        task_updates = fake_teamserver.get("task_updates", []) if isinstance(fake_teamserver, dict) else []
        task_update_ids = fake_teamserver.get("task_update_ids", {}) if isinstance(fake_teamserver, dict) else {}
        variants.append({
            "variant": item.get("variant", result.get("variant", "")),
            "feature": result.get("feature", item.get("variant", "")),
            "ok": bool(item.get("ok")),
            "checks": result.get("checks", []),
            "runtime_errors": result.get("runtime_errors", []),
            "task_codec_ok": bool(result.get("task_codec_ok")),
            "steady_state_ok": bool(result.get("steady_state_ok")),
            "agent_count": len(agents) if isinstance(agents, dict) else 0,
            "heartbeat_count": len(ticks) if isinstance(ticks, list) else 0,
            "tasks_queued": tasks_queued if isinstance(tasks_queued, int) else 0,
            "task_update_count": len(task_updates) if isinstance(task_updates, list) else 0,
            "distinct_task_update_count": len(task_update_ids) if isinstance(task_update_ids, dict) else 0,
            "lifecycle_evidence": result.get("lifecycle_evidence", {}),
            "multipart_driver": result.get("multipart_driver", {}),
            # A long-running Agent is intentionally terminated by the E2E
            # harness at the end of the observation window.  Preserve the
            # pre-teardown liveness evidence so its post-termination return
            # code cannot be mistaken for a runtime failure.
            "agent_liveness": result.get("agent_liveness", {}),
            "mock_state_snapshot": result.get("mock_state_snapshot", {}),
            "listener_stdout_tail": (
                result.get("listener_stdout_tail", "")
                if not item.get("ok")
                else ""
            ),
            "agent_returncode": result.get("agent_returncode"),
            "agent_stdout_tail": (
                result.get("agent_stdout_tail", "")
                if not item.get("ok")
                else ""
            ),
            "error": str(item.get("error", result.get("error", ""))),
        })
    contract_ok = bool(variants) and all(
        item["ok"]
        and item["task_codec_ok"]
        and item["steady_state_ok"]
        and item["heartbeat_count"] >= 2
        and item["tasks_queued"] >= 2
        and item["distinct_task_update_count"] >= 2
        for item in variants
    )
    steady_state_ok = contract_ok
    return {
        "ok": bool(parsed.get("ok")) and returncode == 0 and contract_ok,
        "contract_ok": contract_ok,
        "steady_state_ok": steady_state_ok,
        "skipped": parsed.get("skipped", []),
        "variants": variants,
    }


def failed_variants_from_report(report_path: Path) -> list[str]:
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SystemExit(f"cannot read prior compile report for --failed-only: {exc}") from exc
    for item in report if isinstance(report, list) else []:
        if item.get("level") != "e2e_mock_channel":
            continue
        summary = item.get("details", {}).get("e2e_summary", {})
        variants = summary.get("variants", []) if isinstance(summary, dict) else []
        failed = [
            str(variant.get("variant"))
            for variant in variants
            if isinstance(variant, dict) and variant.get("variant") and not variant.get("ok")
        ]
        if failed:
            return list(dict.fromkeys(failed))
    raise SystemExit("--failed-only requested, but the prior report contains no failed variants")


def normalize_adapter_reference(value: str | None, cwd: Path | None = None) -> str | None:
    """Resolve filesystem adapter arguments before subprocess cwd changes."""
    if not value:
        return value
    candidate = Path(value)
    if not candidate.is_absolute() and cwd is not None:
        candidate = cwd / candidate
    if candidate.exists():
        return str(candidate.resolve())
    return value


def cleanup_test_artifacts(run_dir: Path, skill_root: Path) -> dict:
    """Remove per-run test staging while preserving audit and generated source artifacts."""
    removed: list[str] = []
    errors: list[str] = []
    work_root = (skill_root / "test_layer" / "work").resolve()
    safe_prefix = re.sub(r"[^A-Za-z0-9_.-]+", "-", run_dir.name).strip("-.") or "run"

    targets: list[Path] = []
    if work_root.exists():
        for child in work_root.iterdir():
            if child.name == safe_prefix or child.name.startswith(safe_prefix + "-"):
                targets.append(child)
    targets.extend(path for path in run_dir.rglob("__pycache__") if path.is_dir())
    targets.extend(
        path for path in (run_dir / ".pytest_cache", run_dir / ".mypy_cache")
        if path.exists()
    )

    for target in sorted(set(targets), key=lambda item: len(item.parts), reverse=True):
        try:
            resolved = target.resolve()
            allowed = (
                resolved == work_root
                or work_root in resolved.parents
                or run_dir in resolved.parents
            )
            if not allowed:
                errors.append(f"refused cleanup outside approved roots: {resolved}")
                continue
            if resolved.is_dir():
                shutil.rmtree(resolved)
            elif resolved.exists():
                resolved.unlink()
            removed.append(str(resolved))
        except OSError as exc:
            errors.append(f"{target}: {type(exc).__name__}: {exc}")

    for pyc in run_dir.rglob("*.pyc"):
        try:
            pyc.unlink()
            removed.append(str(pyc.resolve()))
        except OSError as exc:
            errors.append(f"{pyc}: {type(exc).__name__}: {exc}")

    return {
        "removed": sorted(set(removed)),
        "errors": errors,
        "retained_audit_artifacts": [
            str(run_dir / "test_adapter.py"),
            str(run_dir / "adapter_freeze.json"),
            str(run_dir / "compile_report.json"),
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Compile and optionally e2e-test generated Adaptix C2 modules.")
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--e2e", action="store_true", help="Run the skill-bundled test_layer/run.py e2e after compile checks pass")
    parser.add_argument("--adapter", help="Adapter path/import name for e2e; defaults to run/test_adapter.py or skill test_layer/adapters/<protocol>.py")
    parser.add_argument("--mock-port", type=int, default=18080)
    parser.add_argument("--hold-seconds", type=int, default=90)
    parser.add_argument("--agent-timeout", type=int, default=45)
    parser.add_argument("--task-codec-command", default="pwd")
    parser.add_argument("--e2e-variants", help="Comma-separated functional test variants; defaults to all applicable TEST_VARIANTS")
    parser.add_argument(
        "--failed-only",
        action="store_true",
        help=(
            "Run only variants marked failed in the existing compile_report.json; "
            "already-passing variants stay skipped until the mandatory final full regression"
        ),
    )
    parser.add_argument(
        "--max-workers",
        type=int,
        default=DEFAULT_E2E_MAX_WORKERS,
        help=(
            "Maximum concurrent e2e variants (default: 5); each variant receives "
            "an isolated port, platform state, Listener, and Agent"
        ),
    )
    parser.add_argument("--keep-test-work", action="store_true", help="Preserve staged test/build directories instead of cleaning them")
    args = parser.parse_args()

    run_dir = args.run_dir.resolve()
    args.adapter = normalize_adapter_reference(args.adapter, Path.cwd())
    if args.failed_only:
        if args.e2e_variants:
            raise SystemExit("--failed-only and --e2e-variants are mutually exclusive")
        args.e2e_variants = ",".join(
            failed_variants_from_report(run_dir / "compile_report.json")
        )
    skill_root = Path(__file__).resolve().parents[1]
    repo_root = Path(__file__).resolve().parents[3]
    generated = run_dir / "generated"
    listener_root = generated / "listener"
    agent_root = generated / "agent"

    listener_dir = find_one(
        [p for p in listener_root.glob("*") if p.is_dir() and (p / "config.yaml").exists() and (p / "Makefile").exists()],
        "listener directory",
    )
    connector_cpp = find_one(list(agent_root.rglob("Connector*.cpp")), "ConnectorXxx.cpp")

    report: list[dict] = []

    required_listener_files = ["config.yaml", "go.mod", "Makefile", "pl_main.go", "pl_transport.go", "ax_config.axs"]
    missing = [name for name in required_listener_files if not (listener_dir / name).exists()]
    report.append({
        "level": "structure",
        "status": "pass" if not missing else "fail",
        "summary": "required generated files exist" if not missing else "missing generated listener files",
        "details": {
            "listener_dir": str(listener_dir),
            "connector_cpp": str(connector_cpp),
            "missing": missing,
        },
    })

    if args.e2e:
        test_layer_root = skill_root / "test_layer"
        sys.path.insert(0, str(test_layer_root))
        try:
            from adaptix_test.adapter_freeze import verify_adapter_freeze

            freeze_result = verify_adapter_freeze(
                run_dir,
                args.adapter,
                f"http://127.0.0.1:{args.mock_port}",
            )
            report.append({
                "level": "adapter_freeze",
                "status": "pass",
                "summary": "independently audited adapter and contract inputs are frozen",
                "details": freeze_result,
            })
            report.append({
                "level": "platform_temporal_contract",
                "status": "pass",
                "summary": "platform time formats, units, conversions, relations, and Oracle cases are independently audited",
                "details": freeze_result.get("temporal_contract", {}),
            })
            repair_history = freeze_result.get("oracle_repair_history", [])
            if repair_history:
                report.append({
                    "level": "oracle_repair_history",
                    "status": "pass",
                    "summary": "evidence-backed Oracle repairs were re-audited and re-frozen",
                    "details": {"repairs": repair_history},
                })
        except Exception as exc:
            report.append({
                "level": "adapter_freeze",
                "status": "fail",
                "summary": "adapter must be independently audited and frozen before code testing",
                "details": {"error": f"{type(exc).__name__}: {exc}"},
            })
            cleanup = cleanup_test_artifacts(run_dir, skill_root)
            report.append({
                "level": "test_artifact_cleanup",
                "status": "pass" if not cleanup["errors"] else "fail",
                "summary": "temporary test artifacts removed" if not cleanup["errors"] else "temporary test artifact cleanup failed",
                "details": cleanup,
            })
            report_path = run_dir / "compile_report.json"
            report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
            print(json.dumps({"status": "fail", "report": str(report_path)}, indent=2))
            return 1

    semantic_errors = generated_identity_errors(run_dir, listener_dir, connector_cpp)
    semantic_errors.extend(connector_semantic_errors(connector_cpp))
    semantic_errors.extend(agent_identity_semantic_errors(connector_cpp))
    semantic_errors.extend(watermark_identity_semantic_errors(listener_dir, connector_cpp))
    semantic_errors.extend(endpoint_injection_errors(listener_dir, connector_cpp))
    semantic_errors.extend(
        universal_chunk_semantic_errors(run_dir, listener_dir, connector_cpp)
    )
    semantic_errors.extend(
        carrier_capacity_semantic_errors(run_dir, listener_dir, connector_cpp)
    )
    semantic_errors.extend(file_object_semantic_errors(run_dir, listener_dir, connector_cpp))
    report.append({
        "level": "connector_semantic_contract",
        "status": "pass" if not semantic_errors else "fail",
        "summary": (
            "connector endpoint, framework sleep-unit, logging, and model-specific semantic contracts passed; platform API time semantics are enforced separately by temporal_contract Oracle cases"
            if not semantic_errors
            else "generated code violates endpoint, framework sleep-unit, logging, or model-specific semantic contracts"
        ),
        "details": {
            "connector_cpp": str(connector_cpp),
            "errors": semantic_errors,
        },
    })

    if not missing:
        if shutil.which("go"):
            tidy = run(["go", "mod", "tidy"], listener_dir)
            report.append({
                "level": "listener_go_mod_tidy",
                "status": "pass" if tidy["returncode"] == 0 else "fail",
                "summary": "go mod tidy passed" if tidy["returncode"] == 0 else "go mod tidy failed",
                "details": tidy,
            })
            if tidy["returncode"] == 0:
                test = run(["go", "test", "./..."], listener_dir)
                report.append({
                    "level": "listener_go_test",
                    "status": "pass" if test["returncode"] == 0 else "fail",
                    "summary": "go test passed" if test["returncode"] == 0 else "go test failed",
                    "details": test,
                })
        else:
            report.append({"level": "listener_go_test", "status": "fail", "summary": "go not found", "details": {}})

    stub_script = skill_root / "assets" / "cpp_compile_stub" / "compile_connector.sh"
    if not stub_script.exists():
        stub_script = repo_root / "LLM_CC" / "cpp_compile_stub" / "compile_connector.sh"
    if stub_script.exists():
        compile_env = {
            "LLMCC_ADAPTIX_ROOT": str(repo_root / "LLM_CC" / "AdaptixC2")
        }
        cpp = run_shell_script(
            [str(stub_script), str(connector_cpp)], repo_root, env=compile_env
        )
        report.append({
            "level": "connector_stub_compile",
            "status": "pass" if cpp["returncode"] == 0 else "fail",
            "summary": "connector stub compile passed" if cpp["returncode"] == 0 else "connector stub compile failed",
            "details": cpp,
        })
        framework_cpp = run_shell_script(
            [str(stub_script), "--framework", str(connector_cpp)],
            repo_root,
            env=compile_env,
        )
        report.append({
            "level": "connector_framework_compile",
            "status": "pass" if framework_cpp["returncode"] == 0 else "fail",
            "summary": (
                "connector compile against current Adaptix framework passed"
                if framework_cpp["returncode"] == 0
                else "connector compile against current Adaptix framework failed"
            ),
            "details": framework_cpp,
        })
    else:
        report.append({
            "level": "connector_stub_compile",
            "status": "fail",
            "summary": "compile_connector.sh not found",
            "details": {"path": str(stub_script)},
        })

    compile_status = "pass" if all(item["status"] == "pass" for item in report) else "fail"
    if args.e2e:
        if compile_status != "pass":
            report.append({
                "level": "e2e_mock_channel",
                "status": "fail",
                "summary": "skipped because compile checks failed",
                "details": {},
            })
        else:
            test_runner = skill_root / "test_layer" / "run.py"
            if not test_runner.exists():
                test_runner = repo_root / "LLM_CC" / "Test" / "run.py"
            test_layer_root = test_runner.parent
            e2e_cmd = [
                sys.executable,
                str(test_runner),
                "e2e",
                "--run",
                str(run_dir),
                "--mock-port",
                str(args.mock_port),
                "--hold-seconds",
                str(args.hold_seconds),
                "--agent-timeout",
                str(args.agent_timeout),
                "--task-codec-command",
                args.task_codec_command,
            ]
            if args.adapter:
                e2e_cmd.extend(["--adapter", args.adapter])
            if args.e2e_variants:
                e2e_cmd.extend(["--variants", args.e2e_variants])
            e2e_cmd.extend(["--max-workers", str(max(1, args.max_workers))])
            if args.keep_test_work:
                e2e_cmd.append("--keep-work")
            e2e_env = os.environ.copy()
            e2e_env["API2CHANNEL_REPO_PARENT"] = str(repo_root)
            e2e_env["LLMCC_REPO_PARENT"] = str(repo_root)
            e2e_env["LLMCC_TEST_LAYER_ROOT"] = str(test_layer_root)
            e2e = run(
                e2e_cmd,
                repo_root,
                timeout=max(600, args.hold_seconds + args.agent_timeout + 1950),
                env=e2e_env,
                capture_full_stdout=True,
            )
            e2e_summary = summarize_e2e_output(e2e.pop("_full_stdout", ""), e2e["returncode"])
            e2e["stdout"] = json.dumps(e2e_summary, ensure_ascii=False)
            e2e["e2e_summary"] = e2e_summary
            e2e_passed = bool(e2e_summary.get("ok"))
            report.append({
                "level": "e2e_mock_channel",
                "status": "pass" if e2e_passed else "fail",
                "summary": (
                    "mock e2e variants passed registration and steady-state heartbeat/task-result checks"
                    if e2e_passed
                    else "mock e2e variant or steady-state contract failed"
                ),
                "details": {
                    **e2e,
                    "test_runner": str(test_runner),
                    "test_layer_root": str(test_layer_root),
                },
            })

    cleanup = cleanup_test_artifacts(run_dir, skill_root)
    report.append({
        "level": "test_artifact_cleanup",
        "status": "pass" if not cleanup["errors"] else "fail",
        "summary": "temporary test artifacts removed" if not cleanup["errors"] else "temporary test artifact cleanup failed",
        "details": cleanup,
    })
    report_path = run_dir / "compile_report.json"
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    status = "pass" if all(item["status"] == "pass" for item in report) else "fail"
    print(json.dumps({"status": status, "report": str(report_path)}, indent=2))
    return 0 if status == "pass" else 1


if __name__ == "__main__":
    raise SystemExit(main())
