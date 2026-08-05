from __future__ import annotations

import argparse
import concurrent.futures
import json
import shutil
import socket
import sys
import tempfile
from pathlib import Path

from .workspace import WorkspaceError, safe_name
from .standalone import standalone_run
from .mock_api import main as mock_api_main
from .e2e import run_e2e
from .adapter_freeze import freeze_adapter, verify_adapter_freeze


DEFAULT_E2E_MAX_WORKERS = 5


def cmd_standalone(args: argparse.Namespace) -> int:
    result = standalone_run(
        run_dir=args.run,
        listener_config=args.listener_config,
        work_name=args.work_name,
        listener_name=args.listener_name,
        start_listener=args.start_listener,
        hold_seconds=args.hold_seconds,
        hosted_b64=args.hosted_b64,
        skip_listener=args.skip_listener,
        skip_connector=args.skip_connector,
        generate_agent=args.generate_agent,
        agent_config_path=args.agent_config,
        listener_watermark=args.listener_watermark,
        agent_watermark=args.agent_watermark,
        agent_plugin=args.agent_plugin,
        agent_module_dir=args.agent_module_dir,
        task_codec_command=args.task_codec_command,
        multipart_bytes=args.multipart_bytes,
        multipart_multichunk_bytes=args.multipart_multichunk_bytes,
        e2e_mock_port=args.e2e_mock_port,
        agent_resource_cache=args.agent_resource_cache,
    )
    returncode = result.pop("_command_returncode", 0)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    if not isinstance(returncode, int) or isinstance(returncode, bool):
        raise WorkspaceError("standalone command returned an invalid process status")
    return returncode


def cmd_mock_api(args: argparse.Namespace) -> int:
    argv = ["--host", args.host, "--port", str(args.port)]
    if args.protocol:
        argv.extend(["--protocol", args.protocol])
    if args.run:
        argv.extend(["--run", str(args.run)])
    if args.adapter:
        argv.extend(["--adapter", args.adapter])
    if args.variant:
        argv.extend(["--variant", args.variant])
    if args.state_file:
        argv.extend(["--state-file", str(args.state_file)])
    return mock_api_main(argv)


def cmd_adapter_freeze(args: argparse.Namespace) -> int:
    repair_evidence = None
    if args.repair_evidence:
        try:
            repair_evidence = json.loads(args.repair_evidence.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise WorkspaceError(
                f"cannot read oracle repair evidence {args.repair_evidence}: {exc}"
            ) from exc
    result = freeze_adapter(
        run_dir=args.run,
        adapter_ref=args.adapter,
        audit_note=args.audit_note,
        replace_existing=args.replace_existing,
        repair_evidence=repair_evidence,
        mock_base_url=args.mock_base_url,
    )
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


def cmd_adapter_check(args: argparse.Namespace) -> int:
    result = verify_adapter_freeze(
        run_dir=args.run,
        adapter_ref=args.adapter,
        mock_base_url=args.mock_base_url,
    )
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


def cmd_e2e(args: argparse.Namespace) -> int:
    from .adapters import load_adapter

    mock_base_url = f"http://127.0.0.1:{args.mock_port}"
    verify_adapter_freeze(args.run, args.adapter, mock_base_url)
    adapter = load_adapter(args.run, None, args.adapter, mock_base_url)
    variants = [item.strip() for item in args.variants.split(",") if item.strip()] if args.variants else adapter.variants()
    declared_variants = adapter.test_variants()
    unknown = [item for item in variants if item not in declared_variants]
    not_applicable = [
        item for item in variants
        if item in declared_variants and not declared_variants[item]["applicable"]
    ]
    if unknown:
        raise WorkspaceError("unknown test variants: " + ", ".join(unknown))
    if not_applicable:
        raise WorkspaceError("requested variants are not applicable: " + ", ".join(not_applicable))
    ports: list[int] = []
    candidate = args.mock_port
    while len(ports) < len(variants):
        if candidate > 65535:
            raise WorkspaceError("not enough free mock ports at or above --mock-port")
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            try:
                probe.bind(("127.0.0.1", candidate))
            except OSError:
                candidate += 1
                continue
        ports.append(candidate)
        candidate += 1
    work_root = Path(__file__).resolve().parents[1] / "work"
    work_root.mkdir(parents=True, exist_ok=True)
    shared_agent_cache = Path(
        tempfile.mkdtemp(
            prefix=f"{safe_name(args.run.name)}-agent-resource-",
            dir=work_root,
        )
    )

    def cleanup_variant(variant: str, result: dict | None = None) -> list[str]:
        if args.keep_work:
            return []
        names: set[str] = set()
        if result and isinstance(result.get("work_dir"), str):
            names.add(Path(result["work_dir"]).name)
        base = (
            f"{args.work_name}-{variant}"
            if args.work_name
            else f"{args.run.name}-{variant}-wsl-e2e"
        )
        names.update({base, base + "-build", base + "-listener"})
        removed: list[str] = []
        root = work_root.resolve()
        for name in names:
            target = (work_root / name).resolve()
            if target.parent != root or not target.exists():
                continue
            shutil.rmtree(target)
            removed.append(str(target))
        return removed

    def execute(index_variant: tuple[int, str]) -> tuple[int, dict]:
        index, variant = index_variant
        result: dict | None = None
        try:
            result = run_e2e(
                run_dir=args.run,
                work_name=(
                    f"{args.work_name}-{variant}" if args.work_name else None
                ),
                mock_port=ports[index],
                hold_seconds=args.hold_seconds,
                run_agent=not args.no_run_agent,
                agent_timeout=args.agent_timeout,
                task_codec_command=args.task_codec_command,
                adapter_ref=args.adapter,
                variant=variant,
                multipart_bytes=args.multipart_bytes,
                agent_resource_cache=shared_agent_cache,
            )
            result["mock_port"] = ports[index]
            return index, result
        except Exception as exc:
            return index, {
                "ok": False,
                "variant": variant,
                "mock_port": ports[index],
                "error": f"{type(exc).__name__}: {exc}",
            }
        finally:
            cleanup_variant(variant, result)

    indexed = list(enumerate(variants))
    ordered: list[dict | None] = [None] * len(indexed)
    workers = max(1, min(args.max_workers, len(indexed) or 1))
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            for index, item in pool.map(execute, indexed):
                ordered[index] = item
    finally:
        if not args.keep_work and shared_agent_cache.exists():
            shutil.rmtree(shared_agent_cache)
    results = [item for item in ordered if isinstance(item, dict)]
    failures = [item for item in results if not item.get("ok")]
    result = {
        "ok": not failures,
        "mode": "wsl-e2e-variants",
        "adapter": str(adapter.source) if adapter.source else adapter.module.__name__,
        "test_points": declared_variants,
        "skipped": [
            {
                "variant": name,
                "reason": spec["not_applicable_reason"],
            }
            for name, spec in declared_variants.items()
            if not spec["applicable"]
        ],
        "max_workers": workers,
        "agent_resource_cache": "preserved" if args.keep_work else "removed",
        "cleanup": "preserved" if args.keep_work else "temporary work removed",
        "variants": results,
    }
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if not failures else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Build and exercise API2Channel-generated Adaptix listener/Connector modules in an isolated test runtime."
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    standalone = sub.add_parser(
        "standalone",
        help="Isolated generated-module test using current framework build assets without starting AdaptixServer",
    )
    standalone.add_argument("--run", required=True, type=Path, help="API2Channel run directory")
    standalone.add_argument("--listener-config", type=Path, help="JSON config for listener Create/GetProfile")
    standalone.add_argument("--listener-name", help="Concrete listener instance name")
    standalone.add_argument("--work-name", help="Name under the skill-bundled test_layer/work directory")
    standalone.add_argument("--start-listener", action="store_true", help="Call listener.Start(); may touch real platform APIs")
    standalone.add_argument("--hold-seconds", type=int, default=0, help="Keep started listener alive before Stop")
    standalone.add_argument("--hosted-b64", default="", help="Fake hosted bytes returned once by TsAgentGetHostedAll")
    standalone.add_argument("--skip-listener", action="store_true")
    standalone.add_argument("--skip-connector", action="store_true")
    standalone.add_argument(
        "--generate-agent",
        action="store_true",
        help=(
            "After --start-listener succeeds, use agent_beacon.so with that exact running "
            "listener profile to generate the Windows agent payload"
        ),
    )
    standalone.add_argument("--agent-config", type=Path, help="JSON overrides for agent generation")
    standalone.add_argument("--listener-watermark", default="a1b2c3d4", help="8 hex chars used in the generated listener transport profile")
    standalone.add_argument("--agent-watermark", default="be4c0149", help="8 hex chars used as beacon agent watermark")
    standalone.add_argument("--agent-plugin", type=Path, help=argparse.SUPPRESS)
    standalone.add_argument("--agent-module-dir", type=Path, help=argparse.SUPPRESS)
    standalone.add_argument("--task-codec-command", default="", help=argparse.SUPPRESS)
    standalone.add_argument("--multipart-bytes", type=int, default=0, help=argparse.SUPPRESS)
    standalone.add_argument("--multipart-multichunk-bytes", type=int, default=0, help=argparse.SUPPRESS)
    standalone.add_argument("--e2e-mock-port", type=int, default=0, help=argparse.SUPPRESS)
    standalone.add_argument("--agent-resource-cache", type=Path, help=argparse.SUPPRESS)
    standalone.set_defaults(func=cmd_standalone)

    mock_api = sub.add_parser("mock-api", help="Run a standalone mock third-party API server")
    mock_api.add_argument("--protocol", help="Listener protocol; inferred from --run when omitted")
    mock_api.add_argument("--run", type=Path, help="API2Channel run directory, used for adapter discovery")
    mock_api.add_argument("--adapter", help="Adapter module path or import name")
    mock_api.add_argument("--host", default="127.0.0.1")
    mock_api.add_argument("--port", type=int, default=18080)
    mock_api.add_argument("--variant", default="happy_path")
    mock_api.add_argument("--state-file", type=Path)
    mock_api.set_defaults(func=cmd_mock_api)

    adapter_freeze = sub.add_parser(
        "adapter-freeze",
        help="Freeze an independently audited adapter and its contract inputs before generated-code testing",
    )
    adapter_freeze.add_argument("--run", required=True, type=Path, help="API2Channel run directory")
    adapter_freeze.add_argument("--adapter", help="Filesystem path to the audited adapter; defaults to run/shared discovery")
    adapter_freeze.add_argument("--mock-base-url", default="http://127.0.0.1:18080")
    adapter_freeze.add_argument(
        "--audit-note",
        required=True,
        help="Contract evidence used for independent audit; e2e output is not valid evidence",
    )
    adapter_freeze.add_argument(
        "--replace-existing",
        action="store_true",
        help="Replace an old freeze after evidence-backed Oracle repair and independent re-audit",
    )
    adapter_freeze.add_argument(
        "--repair-evidence",
        type=Path,
        help=(
            "JSON evidence record required with --replace-existing; embedded into the new "
            "freeze and subsequent compile_report.json"
        ),
    )
    adapter_freeze.set_defaults(func=cmd_adapter_freeze)

    adapter_check = sub.add_parser(
        "adapter-check",
        help="Verify that adapter and contract inputs still match adapter_freeze.json",
    )
    adapter_check.add_argument("--run", required=True, type=Path, help="API2Channel run directory")
    adapter_check.add_argument("--adapter", help="Filesystem path to the frozen adapter")
    adapter_check.add_argument("--mock-base-url", default="http://127.0.0.1:18080")
    adapter_check.set_defaults(func=cmd_adapter_check)

    e2e = sub.add_parser("e2e", help="Run mock API + listener in WSL and execute the generated Windows agent locally")
    e2e.add_argument("--run", required=True, type=Path, help="API2Channel run directory")
    e2e.add_argument("--work-name", help="Name under the skill-bundled test_layer/work directory")
    e2e.add_argument("--mock-port", type=int, default=18080, help="Mock API port exposed from WSL to Windows")
    e2e.add_argument("--hold-seconds", type=int, default=35, help="Seconds to keep the WSL listener running")
    e2e.add_argument("--agent-timeout", type=int, default=25, help="Seconds to wait before stopping the local agent process")
    e2e.add_argument(
        "--no-run-agent",
        action="store_true",
        help="Only verify WSL mock/listener startup; skip agent payload generation and execution",
    )
    e2e.add_argument("--task-codec-command", default="pwd", help="Beacon built-in command used for true task codec/channel assertion")
    e2e.add_argument(
        "--multipart-bytes",
        type=int,
        default=10240,
        help=argparse.SUPPRESS,
    )
    e2e.add_argument("--adapter", help="Adapter module path/import name; defaults to runs/<job>/test_adapter.py or skill test_layer/adapters/<protocol>.py")
    e2e.add_argument("--variants", help="Comma-separated functional test variants; defaults to all applicable TEST_VARIANTS")
    e2e.add_argument(
        "--max-workers",
        type=int,
        default=DEFAULT_E2E_MAX_WORKERS,
        help=(
            "Maximum concurrent test variants (default: 5); each uses an isolated "
            "port, platform state, Listener, and Agent"
        ),
    )
    e2e.add_argument("--keep-work", action="store_true", help="Preserve staged test/build directories for manual debugging")
    e2e.set_defaults(func=cmd_e2e)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (WorkspaceError, Exception) as exc:
        if not isinstance(exc, SystemExit):
            print(f"[API2Channel/Mocking] {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
