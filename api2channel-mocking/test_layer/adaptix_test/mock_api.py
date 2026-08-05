from __future__ import annotations

import argparse
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from .adapters import AdapterContext, LoadedAdapter, load_adapter


class GenericMockHandler(BaseHTTPRequestHandler):
    adapter: LoadedAdapter
    state: dict[str, Any] = {}
    state_file: Path | None = None
    state_lock = threading.RLock()

    server_version = "LLMCCMockAPI/0.2"

    def log_message(self, fmt: str, *args: Any) -> None:
        print("[%s] %s" % (self.log_date_time_string(), fmt % args))

    def _body(self) -> bytes:
        if self.headers.get("Transfer-Encoding", "").lower() == "chunked":
            chunks: list[bytes] = []
            while True:
                line = self.rfile.readline()
                if not line:
                    break
                size_text = line.split(b";", 1)[0].strip()
                if not size_text:
                    continue
                size = int(size_text, 16)
                if size == 0:
                    while True:
                        trailer = self.rfile.readline()
                        if trailer in {b"\r\n", b"\n", b""}:
                            break
                    break
                chunks.append(self.rfile.read(size))
                self.rfile.read(2)
            return b"".join(chunks)
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length <= 0:
            return b""
        return self.rfile.read(length)

    def _dispatch(self) -> None:
        parsed = urlparse(self.path)
        body = self._body()
        with self.state_lock:
            response = self.adapter.handle_request(
                self.command,
                parsed.path,
                parse_qs(parsed.query),
                {key: value for key, value in self.headers.items()},
                body,
                self.state,
            )
            self._persist_state()
        status, headers, payload = normalize_response(response)
        if isinstance(payload, bytes):
            data = payload
        else:
            data = json.dumps(payload, separators=(",", ":")).encode("utf-8")
            headers.setdefault("Content-Type", "application/json")

        self.send_response(status)
        for key, value in headers.items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    @classmethod
    def _persist_state(cls) -> None:
        if cls.state_file is None:
            return
        temporary = cls.state_file.with_name(cls.state_file.name + ".tmp")
        temporary.write_text(
            json.dumps(cls.state, indent=2, ensure_ascii=False, default=str),
            encoding="utf-8",
        )
        temporary.replace(cls.state_file)

    def do_DELETE(self) -> None:
        self._dispatch()

    def do_GET(self) -> None:
        self._dispatch()

    def do_PATCH(self) -> None:
        self._dispatch()

    def do_POST(self) -> None:
        self._dispatch()

    def do_PUT(self) -> None:
        self._dispatch()


def normalize_response(response: Any) -> tuple[int, dict[str, str], Any]:
    if isinstance(response, tuple):
        if len(response) == 2:
            status, payload = response
            return int(status), {}, payload
        if len(response) == 3:
            status, headers, payload = response
            if not isinstance(headers, dict):
                raise TypeError("adapter response headers must be a dict")
            return int(status), {str(k): str(v) for k, v in headers.items()}, payload
    if isinstance(response, dict):
        return 200, {}, response
    raise TypeError("adapter handle_request must return payload, (status, payload), or (status, headers, payload)")


def run_mock_api(
    adapter: LoadedAdapter,
    host: str,
    port: int,
    run_dir: Path | None = None,
    variant: str = "happy_path",
    state_file: Path | None = None,
) -> None:
    GenericMockHandler.adapter = adapter
    ctx = AdapterContext(run_dir, adapter.protocol, f"http://127.0.0.1:{port}", variant)
    GenericMockHandler.state = adapter.build_platform_state(ctx)
    GenericMockHandler.state_file = state_file
    if state_file is not None:
        GenericMockHandler._persist_state()
    server = ThreadingHTTPServer((host, port), GenericMockHandler)
    print(json.dumps({
        "ok": True,
        "mock": adapter.protocol,
        "adapter": str(adapter.source) if adapter.source else adapter.module.__name__,
        "variant": variant,
        "feature": adapter.variant_spec(variant)["feature"],
        "url": f"http://{host}:{port}",
        "run_dir": str(run_dir) if run_dir else "",
        "state_file": str(state_file) if state_file else "",
    }, ensure_ascii=False))
    server.serve_forever()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Standalone adapter-backed mock API server for generated module tests.")
    parser.add_argument("--protocol", help="Listener protocol; inferred from --run when omitted")
    parser.add_argument("--run", type=Path, help="API2Channel run directory, used for adapter discovery")
    parser.add_argument("--adapter", help="Adapter module path or import name")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18080)
    parser.add_argument("--variant", default="happy_path")
    parser.add_argument("--state-file", type=Path)
    args = parser.parse_args(argv)

    base_url = f"http://127.0.0.1:{args.port}"
    adapter = load_adapter(args.run, args.protocol, args.adapter, base_url)
    if args.variant not in adapter.variants():
        raise ValueError(f"adapter {adapter.protocol} does not define variant {args.variant!r}")
    run_mock_api(adapter, args.host, args.port, args.run, args.variant, args.state_file)
    return 0
