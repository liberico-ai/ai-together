"""Tests for deploy/web-proxy.py, deploy/libetech-web-proxy.service, and RUNBOOK-098 §4.6b."""
from http.server import BaseHTTPRequestHandler, HTTPServer
from socketserver import ThreadingMixIn
import http.client
import json
import os
import re
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
PROXY_SCRIPT = REPO_ROOT / "deploy" / "web-proxy.py"
UNIT_FILE = REPO_ROOT / "deploy" / "libetech-web-proxy.service"
ENV_EXAMPLE = REPO_ROOT / "deploy" / "web-proxy.env.example"
RUNBOOK_098 = REPO_ROOT / "docs" / "RUNBOOK-098-20261207.md"

SAMPLE_SHA = "02ca7979cc0504035a4c1101962416449e46f5d6"
SAMPLE_DIGEST = "583ef272c9f6c4c90dfc67db0ad03c25796b4295e2b6f026a50b0acd546857e3"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait_port(port: int, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return
        except OSError:
            time.sleep(0.05)
    raise AssertionError(f"Port 127.0.0.1:{port} did not open within {timeout}s")


class _ThreadedServer(ThreadingMixIn, HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def _start_mock_backend(slow_event: threading.Event | None = None):
    received = []
    lock = threading.Lock()

    class BackendHandler(BaseHTTPRequestHandler):
        def _handle(self):
            length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(length) if length > 0 else b""
            with lock:
                received.append({
                    "method": self.command,
                    "path": self.path,
                    "headers": {k.lower(): v for k, v in self.headers.items()},
                    "body": body.decode("utf-8", errors="replace"),
                })
            if self.path.startswith("/slow"):
                if slow_event is not None:
                    slow_event.set()
                time.sleep(0.4)
                payload = b'{"ok":true,"slow":true}'
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return

            payload = json.dumps({
                "ok": True,
                "data": {
                    "status": "ready",
                    "version": "0.9.8",
                    "sourceSha": SAMPLE_SHA,
                    "buildDigest": SAMPLE_DIGEST,
                },
            }).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        do_GET = _handle
        do_POST = _handle
        do_PUT = _handle
        do_DELETE = _handle
        do_PATCH = _handle
        do_HEAD = _handle
        do_OPTIONS = _handle

        def log_message(self, fmt, *args):
            return

    port = _free_port()
    srv = _ThreadedServer(("127.0.0.1", port), BackendHandler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, port, received


def _spawn_proxy(
    listen_port: int,
    backend_port: int,
    *,
    allowed_sources: str | None = "127.0.0.1",
    allowed_hosts: str | None = "app.example.invalid",
    listen_host: str | None = None,
) -> subprocess.Popen:
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "PROXY_LISTEN_PORT": str(listen_port),
        "PROXY_BACKEND_HOST": "127.0.0.1",
        "PROXY_BACKEND_PORT": str(backend_port),
        "PROXY_BACKEND_TIMEOUT": "5",
    }
    if listen_host is not None:
        env["PROXY_LISTEN_HOST"] = listen_host
    if allowed_sources is not None:
        env["PROXY_ALLOWED_SOURCES"] = allowed_sources
    if allowed_hosts is not None:
        env["PROXY_ALLOWED_HOSTS"] = allowed_hosts
    return subprocess.Popen(
        [sys.executable, "-u", str(PROXY_SCRIPT)],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def _raw_http(port: int, method: str, path: str, host: str | None, body: bytes = b""):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    headers = {}
    if host is not None:
        headers["Host"] = host
    if body or method == "POST":
        headers["Content-Length"] = str(len(body))
    conn.putrequest(method, path, skip_host=True)
    for k, v in headers.items():
        conn.putheader(k, v)
    conn.endheaders(body if body else None)
    resp = conn.getresponse()
    data = resp.read().decode("utf-8", errors="replace")
    status, reason = resp.status, resp.reason
    conn.close()
    return status, reason, data


# --- Gate 3: Fail-closed startup validation & unit/env hygiene ---

@pytest.mark.parametrize(
    "sources,hosts,expected_var",
    [
        (None, "app.example.invalid", "PROXY_ALLOWED_SOURCES"),
        ("", "app.example.invalid", "PROXY_ALLOWED_SOURCES"),
        (" ,  , ", "app.example.invalid", "PROXY_ALLOWED_SOURCES"),
        ("*", "app.example.invalid", "PROXY_ALLOWED_SOURCES"),
        ("127.0.0.1", None, "PROXY_ALLOWED_HOSTS"),
        ("127.0.0.1", "", "PROXY_ALLOWED_HOSTS"),
        ("127.0.0.1", " , ", "PROXY_ALLOWED_HOSTS"),
        ("127.0.0.1", "*", "PROXY_ALLOWED_HOSTS"),
        (None, None, "PROXY_ALLOWED_SOURCES"),
    ],
)
def test_proxy_refuses_to_start_when_allowlists_missing_or_empty(sources, hosts, expected_var):
    port = _free_port()
    proc = _spawn_proxy(port, 3148, allowed_sources=sources, allowed_hosts=hosts)
    out, err = proc.communicate(timeout=5)
    assert proc.returncode != 0, f"Expected non-zero exit, got 0 (stderr={err!r})"
    assert expected_var in err
    if sources is None and hosts is None:
        assert "PROXY_ALLOWED_HOSTS" in err


def test_unit_and_env_example_conventions_and_no_non_loopback_ipv4():
    unit_text = UNIT_FILE.read_text(encoding="utf-8")
    assert "Requires=libetech-ai-os.service" in unit_text
    assert "After=libetech-ai-os.service" in unit_text
    assert "TimeoutStopSec=90" in unit_text
    assert "EnvironmentFile=/home/iptech/.local/share/libetech-ai-os/config/web-proxy.env" in unit_text

    env_text = ENV_EXAMPLE.read_text(encoding="utf-8")
    assert "PROXY_LISTEN_HOST=127.0.0.1" in env_text
    assert "PROXY_ALLOWED_SOURCES=" in env_text
    assert "PROXY_ALLOWED_HOSTS=" in env_text

    ipv4_re = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
    for path in (PROXY_SCRIPT, UNIT_FILE, ENV_EXAMPLE):
        text = path.read_text(encoding="utf-8")
        ips = set(ipv4_re.findall(text))
        non_loopback = {ip for ip in ips if not ip.startswith("127.")}
        assert not non_loopback, f"{path.name} contains non-loopback IPv4: {non_loopback}"


# --- Gate 2: Proxy decision table & forwarding behavior ---

def test_proxy_decision_table_and_forwarding_headers():
    backend, backend_port, received = _start_mock_backend()
    try:
        # Allowed source (127.0.0.1)
        port_ok = _free_port()
        proc_ok = _spawn_proxy(
            port_ok,
            backend_port,
            allowed_sources="127.0.0.1,::1",
            allowed_hosts="app.example.invalid",
        )
        try:
            _wait_port(port_ok)

            # Normal path + valid Host (plain, :443, :80) -> 200 forwarded
            for host in ("app.example.invalid", "app.example.invalid:443", "APP.EXAMPLE.INVALID:80"):
                st, _, _ = _raw_http(port_ok, "GET", "/api/health", host)
                assert st == 200
            st, _, _ = _raw_http(port_ok, "POST", "/api/health", "app.example.invalid", b'{"ping":1}')
            assert st == 200

            # Verify forwarding headers on last request
            last = received[-1]
            assert last["headers"]["host"] == "app.example.invalid"
            assert last["headers"]["x-forwarded-for"] == "127.0.0.1"
            assert last["headers"]["x-forwarded-proto"] == "https"
            assert last["headers"]["x-forwarded-host"] == "app.example.invalid"

            forwarded_before_blocked = len(received)

            # Bridge paths (GET & POST, exact & subpath, valid & invalid Host) -> 403 Blocked (checked before Host!)
            for method in ("GET", "POST", "PUT", "DELETE"):
                for path in ("/api/bridge", "/api/bridge?x=1", "/api/bridge/x", "/api/bridge/a/b"):
                    for host in ("app.example.invalid", "wrong.example.invalid", None):
                        st, reason, body = _raw_http(port_ok, method, path, host)
                        assert st == 403, (method, path, host, st)
                        assert reason == "Blocked"
                        assert "Blocked" in body

            # Normal path + invalid Host -> 403 Forbidden (NOT Blocked)
            for method in ("GET", "POST"):
                for bad_host in ("wrong.example.invalid", "app.example.invalid:8443", "app.example.invalid/x", "", None):
                    st, reason, body = _raw_http(port_ok, method, "/api/health", bad_host)
                    assert st == 403, (method, bad_host, st)
                    assert reason != "Blocked"
                    assert "Blocked" not in body

            assert len(received) == forwarded_before_blocked, "Blocked requests reached backend!"
        finally:
            proc_ok.send_signal(signal.SIGTERM)
            proc_ok.wait(timeout=5)

        # Disallowed source (only ::1 allowed, connecting from 127.0.0.1) -> 403 Forbidden (checked BEFORE bridge!)
        port_deny = _free_port()
        proc_deny = _spawn_proxy(
            port_deny,
            backend_port,
            allowed_sources="::1",
            allowed_hosts="app.example.invalid",
        )
        try:
            _wait_port(port_deny)
            before_deny = len(received)
            for method in ("GET", "POST"):
                for path in ("/api/health", "/api/bridge", "/api/bridge/x"):
                    for host in ("app.example.invalid", "wrong.example.invalid"):
                        st, reason, body = _raw_http(port_deny, method, path, host)
                        assert st == 403
                        assert reason != "Blocked"
                        assert "Blocked" not in body
            assert len(received) == before_deny, "Disallowed source reached backend!"
        finally:
            proc_deny.send_signal(signal.SIGTERM)
            proc_deny.wait(timeout=5)
    finally:
        backend.shutdown()
        backend.server_close()


# --- Gate 4: SIGTERM red (old deadlock) & green (patched proxy) ---

def test_sigterm_old_logic_deadlocks_red_case():
    """Reproduce the old deadlock where signal handler calls server.shutdown() on serve_forever() thread."""
    port = _free_port()
    old_logic = (
        "import signal, sys\n"
        "from http.server import BaseHTTPRequestHandler, HTTPServer\n"
        "from socketserver import ThreadingMixIn\n"
        "class S(ThreadingMixIn, HTTPServer):\n"
        "    daemon_threads = True\n"
        "    allow_reuse_address = True\n"
        f"srv = S(('127.0.0.1', {port}), BaseHTTPRequestHandler)\n"
        "def _stop(sig, _f):\n"
        "    sys.stderr.write(f'Signal {sig}, shutting down\\n')\n"
        "    sys.stderr.flush()\n"
        "    srv.shutdown()\n"
        "signal.signal(signal.SIGTERM, _stop)\n"
        "srv.serve_forever()\n"
    )
    proc = subprocess.Popen(
        [sys.executable, "-u", "-c", old_logic],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        _wait_port(port)
        proc.send_signal(signal.SIGTERM)
        with pytest.raises(subprocess.TimeoutExpired):
            proc.wait(timeout=1.2)
    finally:
        proc.kill()
        _, err = proc.communicate(timeout=5)
        assert "Signal 15, shutting down" in err


def test_sigterm_patched_proxy_exits_0_with_open_conn_and_inflight_request():
    slow_started = threading.Event()
    backend, backend_port, _ = _start_mock_backend(slow_event=slow_started)
    port = _free_port()
    proc = _spawn_proxy(
        port,
        backend_port,
        allowed_sources="127.0.0.1",
        allowed_hosts="app.example.invalid",
    )
    idle_sock = None
    try:
        _wait_port(port)

        # Hold an open idle TCP connection
        idle_sock = socket.create_connection(("127.0.0.1", port), timeout=5)

        # Start an in-flight request that takes 0.4s on the backend
        inflight_result = {}

        def _do_slow():
            try:
                inflight_result["resp"] = _raw_http(port, "GET", "/slow", "app.example.invalid")
            except Exception as exc:
                inflight_result["err"] = repr(exc)

        req_thread = threading.Thread(target=_do_slow, daemon=True)
        req_thread.start()
        assert slow_started.wait(timeout=3.0), "In-flight request did not reach backend"

        t0 = time.monotonic()
        proc.send_signal(signal.SIGTERM)
        # Duplicate SIGTERM must be harmless and ignored
        time.sleep(0.05)
        if proc.poll() is None:
            proc.send_signal(signal.SIGTERM)

        out, err = proc.communicate(timeout=5.0)
        elapsed = time.monotonic() - t0
        assert proc.returncode == 0, f"Expected exit 0, got {proc.returncode}; stderr={err!r}"
        assert elapsed < 5.0
        assert err.count("Signal 15, shutting down") == 1

        req_thread.join(timeout=3.0)
        idle_sock.close()
        idle_sock = None

        # Port must be released and immediately re-bindable
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as check_sock:
            check_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            check_sock.bind(("127.0.0.1", port))
    finally:
        if idle_sock is not None:
            idle_sock.close()
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)
        backend.shutdown()
        backend.server_close()


# --- Gate 1, Gate 6 & Round-2 P1-1/P1-2: Runbook 098 §4.0, §4.6b & §9.4 extracted directly from markdown ---

SAMPLE_097_SHA = "543ba01e4f908b6e82d2f5ce6f828556b83a6266"
SAMPLE_097_DIGEST = "adff3a5ece0419104e7aa05b8d60b2c9aaef1f35970856ee18be75bca9fbeeea"


def _extract_heading_bash(heading_prefix: str) -> str:
    text = RUNBOOK_098.read_text(encoding="utf-8")
    pattern = re.escape(heading_prefix) + r"\b.*?```bash\n(.*?)\n```"
    m = re.search(pattern, text, re.DOTALL)
    assert m, f"Could not locate bash block under {heading_prefix!r} in RUNBOOK-098-20261207.md"
    return m.group(1)


def _start_gate_mock_server(
    mode: str,
    *,
    version: str = "0.9.8",
    sha: str = SAMPLE_SHA,
    digest: str = SAMPLE_DIGEST,
    cloudflare_headers: bool = False,
):
    """Serve backend + public routes according to the test scenario mode."""

    class Handler(BaseHTTPRequestHandler):
        def _send_cf_headers(self, include_cf: bool):
            if include_cf:
                self.send_header("Server", "cloudflare")
                self.send_header("CF-Ray", "8f1234567890abcd-SIN")

        def _respond(
            self,
            code: int,
            body: bytes,
            reason: str | None = None,
            content_type: str = "text/plain",
            extra_headers: dict[str, str] | None = None,
            include_cf: bool | None = None,
            stall_incomplete: bool = False,
        ):
            self.send_response(code, reason)
            if include_cf is None:
                include_cf = cloudflare_headers
            self._send_cf_headers(include_cf)
            self.send_header("Content-Type", content_type)
            for k, v in (extra_headers or {}).items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(body) + (64 if stall_incomplete else 0)))
            self.end_headers()
            self.wfile.write(body)
            self.wfile.flush()
            if stall_incomplete:
                time.sleep(2.5)

        def _send_proxy_blocked(self, *, include_cf: bool | None = None, extra_headers: dict[str, str] | None = None):
            # Emit exact BaseHTTPRequestHandler.send_error(403, "Blocked") HTML body
            from http.server import DEFAULT_ERROR_MESSAGE
            body = (
                DEFAULT_ERROR_MESSAGE
                % {
                    "code": 403,
                    "message": "Blocked",
                    "explain": BaseHTTPRequestHandler.responses[403][1],
                }
            ).encode("utf-8")
            self._respond(
                403,
                body,
                reason="Blocked",
                content_type="text/html;charset=utf-8",
                extra_headers=extra_headers,
                include_cf=include_cf,
            )

        def _handle(self):
            if mode == "timeout" and self.path.startswith("/pub/"):
                time.sleep(3.0)
                return

            if self.path == "/backend/api/health":
                payload = json.dumps({
                    "ok": True,
                    "data": {
                        "status": "ready",
                        "version": version,
                        "sourceSha": sha,
                        "buildDigest": digest,
                    },
                }).encode("utf-8")
                self._respond(
                    200,
                    payload,
                    content_type="application/json",
                    include_cf=False,
                    stall_incomplete=(mode == "backend_200_curl28"),
                )
                return

            if self.path == "/pub/api/health":
                if mode == "health_403":
                    self._respond(403, b"Access denied by edge WAF", reason="Forbidden")
                    return
                ver = ("0.9.7" if version == "0.9.8" else "0.9.8") if mode == "wrong_version" else version
                use_sha = ("0" * 40 if mode == "wrong_sha" else sha)
                use_digest = ("0" * 64 if mode == "wrong_digest" else digest)
                payload = json.dumps({
                    "ok": True,
                    "data": {
                        "status": "ready",
                        "version": ver,
                        "sourceSha": use_sha,
                        "buildDigest": use_digest,
                    },
                }).encode("utf-8")
                self._respond(
                    200,
                    payload,
                    content_type="application/json",
                    stall_incomplete=(mode == "public_200_curl28"),
                )
                return

            if self.path == "/pub/login":
                if mode == "control_403":
                    self._respond(403, b"Forbidden", reason="Forbidden")
                    return
                self._respond(200, b"<html>login</html>", content_type="text/html")
                return

            if self.path in ("/pub/api/bridge", "/pub/api/bridge/x"):
                if mode == "bridge_403_no_blocked":
                    self._respond(403, b"Forbidden", reason="Forbidden")
                    return
                if mode == "bridge_403_request_blocked_body":
                    self._respond(
                        403,
                        b"<html><body><h1>Request Blocked</h1><p>WAF denied request.</p></body></html>",
                        reason="Forbidden",
                        content_type="text/html",
                    )
                    return
                if mode == "bridge_403_request_blocked_header":
                    self._respond(
                        403,
                        b"Access Denied",
                        reason="Forbidden",
                        content_type="text/plain",
                        extra_headers={"X-Edge-WAF": "Request Blocked"},
                    )
                    return
                if mode == "bridge_403_send_error_forbidden":
                    # Proxy's own send_error(403) (source/Host deny) emits Message: Forbidden., NOT Blocked.
                    self.send_error(403)
                    return
                if mode == "bridge_403_minimal_stub":
                    self._respond(403, b"<p>Message: Blocked.</p>", reason="Blocked", content_type="text/html")
                    return
                if mode == "bridge_route_edge_mismatch":
                    # Health & control had CF headers (cloudflare_headers=True), bridge omits them (direct route!)
                    self._send_proxy_blocked(include_cf=(not cloudflare_headers))
                    return
                if mode == "bridge_route_via_mismatch":
                    self._send_proxy_blocked(extra_headers={"Via": "1.1 rogue-proxy"})
                    return
                self._send_proxy_blocked()
                return

            self._respond(404, b"Not found")

        do_GET = _handle
        do_POST = _handle

        def log_message(self, fmt, *args):
            return

    port = _free_port()
    srv = _ThreadedServer(("127.0.0.1", port), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, port


def _write_common_shims(
    bin_dir: Path,
    *,
    host_name: str,
    listener_matches: bool = True,
    initial_states: list[str] | None = None,
    frag_path: Path | None = None,
    web_env: Path | None = None,
) -> Path:
    state_file = bin_dir / "states.json"
    calls_log = bin_dir / "systemctl.log"
    states = list(initial_states or ["active"])
    state_file.write_text(json.dumps(states), encoding="utf-8")
    fake_pid = 424242

    systemctl_shim = bin_dir / "systemctl"
    systemctl_shim.write_text(
        f"#!{sys.executable}\n"
        "import json, sys\n"
        "from pathlib import Path\n"
        f"state_file = Path({str(state_file)!r})\n"
        f"calls_log = Path({str(calls_log)!r})\n"
        "args = sys.argv[1:]\n"
        "with calls_log.open('a', encoding='utf-8') as f:\n"
        "    f.write(' '.join(args) + '\\n')\n"
        "states = json.loads(state_file.read_text(encoding='utf-8'))\n"
        "if 'is-active' in args:\n"
        "    cur = states[0]\n"
        "    if len(states) > 1:\n"
        "        state_file.write_text(json.dumps(states[1:]), encoding='utf-8')\n"
        "    print(cur)\n"
        "    sys.exit(0 if cur == 'active' else 3)\n"
        "if 'start' in args:\n"
        "    state_file.write_text(json.dumps(['active']), encoding='utf-8')\n"
        "    sys.exit(0)\n"
        "if 'show' in args and 'MainPID' in args:\n"
        f"    print({fake_pid})\n"
        "    sys.exit(0)\n"
        "if 'show' in args and 'FragmentPath' in args:\n"
        f"    print({str(frag_path or '')!r})\n"
        "    sys.exit(0)\n"
        "if 'show' in args and 'DropInPaths' in args:\n"
        "    print('')\n"
        "    sys.exit(0)\n"
        "if 'show' in args and 'EnvironmentFiles' in args:\n"
        f"    print({f'{web_env} (ignore_errors=no)' if web_env else ''!r})\n"
        "    sys.exit(0)\n"
        "if 'show' in args and 'PartOf' in args:\n"
        "    print('PartOf=\\nBindsTo=\\nRequires=libetech-ai-os.service\\nAfter=libetech-ai-os.service')\n"
        "    sys.exit(0)\n"
        "sys.exit(1)\n",
        encoding="utf-8",
    )
    systemctl_shim.chmod(0o755)

    ss_shim = bin_dir / "ss"
    pid_for_ss = fake_pid if listener_matches else 999999
    ss_shim.write_text(
        "#!/bin/sh\n"
        f'echo "LISTEN 0 5 127.0.0.1:3149 *:* users:((\\"python3\\",pid={pid_for_ss},fd=3))"\n',
        encoding="utf-8",
    )
    ss_shim.chmod(0o755)

    host_shim = bin_dir / "hostname"
    host_shim.write_text(f"#!/bin/sh\necho '{host_name}'\n", encoding="utf-8")
    host_shim.chmod(0o755)
    return calls_log


def _run_4_6b_three_steps(
    mode: str,
    *,
    gate_id: str = "4.6b",
    version: str = "0.9.8",
    sha: str = SAMPLE_SHA,
    digest: str = SAMPLE_DIGEST,
    listener_matches: bool = True,
    initial_states: list[str] | None = None,
    server_host: str = "d1-ai1",
    public_host: str = "d1-ai1",
    cloudflare_headers: bool = False,
    extra_public_env: dict[str, str] | None = None,
):
    s1 = _extract_heading_bash("#### 4.6b-1")
    s2 = _extract_heading_bash("#### 4.6b-2")
    s3 = _extract_heading_bash("#### 4.6b-3")
    srv, port = _start_gate_mock_server(
        mode,
        version=version,
        sha=sha,
        digest=digest,
        cloudflare_headers=cloudflare_headers,
    )
    try:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            srv_bin = root / "bin-srv"
            pub_bin = root / "bin-pub"
            srv_bin.mkdir()
            pub_bin.mkdir()
            calls_log = _write_common_shims(
                srv_bin,
                host_name=server_host,
                listener_matches=listener_matches,
                initial_states=initial_states,
            )
            _write_common_shims(pub_bin, host_name=public_host)

            receipt_dir = root / "receipts"
            receipt_dir.mkdir()
            deploy_log = root / "deploy.log"
            deploy_log.write_text("DEPLOY_TS=20261212T010000Z\n", encoding="utf-8")
            run_id = f"{gate_id}-test-run-001"
            timeout_s = "1" if mode in ("timeout", "public_200_curl28", "backend_200_curl28") else "5"

            base_env = {
                "GATE_ID": gate_id,
                "RUN_ID": run_id,
                "BACKEND_HEALTH_URL": f"http://127.0.0.1:{port}/backend/api/health",
                "PUBLIC_BASE_URL": f"http://127.0.0.1:{port}/pub",
                "PROXY_CONTROL_PATH": "/login",
                "EXPECTED_VERSION": version,
                "EXPECTED_SOURCE_SHA": sha,
                "EXPECTED_BUILD_DIGEST": digest,
                "PROBE_TIMEOUT": timeout_s,
                "RECEIPT_DIR": str(receipt_dir),
                "DEPLOY_LOG": str(deploy_log),
            }

            r1 = subprocess.run(
                ["bash", "-c", s1],
                env={**base_env, "PATH": f"{srv_bin}:{os.environ.get('PATH', '/usr/bin:/bin')}"},
                capture_output=True,
                text=True,
                timeout=15,
            )
            calls = calls_log.read_text(encoding="utf-8").splitlines() if calls_log.exists() else []
            if r1.returncode != 0:
                return r1, calls, deploy_log.read_text(encoding="utf-8")

            pub_env = {**base_env, "PATH": f"{pub_bin}:{os.environ.get('PATH', '/usr/bin:/bin')}"}
            if extra_public_env:
                pub_env.update(extra_public_env)
            r2 = subprocess.run(
                ["bash", "-c", s2],
                env=pub_env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            if r2.returncode != 0:
                return r2, calls, deploy_log.read_text(encoding="utf-8")

            r3 = subprocess.run(
                ["bash", "-c", s3],
                env={**base_env, "PATH": f"{srv_bin}:{os.environ.get('PATH', '/usr/bin:/bin')}"},
                capture_output=True,
                text=True,
                timeout=15,
            )
            return r3, calls, deploy_log.read_text(encoding="utf-8")
    finally:
        srv.shutdown()
        srv.server_close()


def _run_4_0_three_steps(
    mode: str,
    *,
    server_host: str = "d1-ai1",
    public_host: str = "d1-ai1",
    cloudflare_headers: bool = False,
):
    s1 = _extract_heading_bash("#### 4.0-1")
    s2 = _extract_heading_bash("#### 4.0-2")
    s3 = _extract_heading_bash("#### 4.0-3")
    srv, port = _start_gate_mock_server(
        mode,
        version="0.9.7",
        sha=SAMPLE_097_SHA,
        digest=SAMPLE_097_DIGEST,
        cloudflare_headers=cloudflare_headers,
    )
    try:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            home = root / "home"
            unit_dir = home / ".config/systemd/user"
            unit_dir.mkdir(parents=True)
            b_dir = root / "b"
            (b_dir / "config").mkdir(parents=True)
            rel097 = str(b_dir / "releases/0.9.7-adff3a5ece04")
            web_env = b_dir / "config/web.env"
            web_env.write_text(f"LIBETECH_BUILD_DIGEST={SAMPLE_097_DIGEST}\n", encoding="utf-8")
            frag = unit_dir / "libetech-ai-os.service"
            frag.write_text(f"[Service]\nWorkingDirectory={rel097}\n", encoding="utf-8")

            srv_bin = root / "bin-srv"
            pub_bin = root / "bin-pub"
            srv_bin.mkdir()
            pub_bin.mkdir()
            _write_common_shims(srv_bin, host_name=server_host, frag_path=frag, web_env=web_env)
            _write_common_shims(pub_bin, host_name=public_host)

            receipt_dir = root / "receipts"
            receipt_dir.mkdir()
            deploy_log = root / "deploy.log"
            deploy_log.write_text("DEPLOY_TS=20261212T010000Z\n", encoding="utf-8")
            run_id = "4.0-test-run-001"
            timeout_s = "1" if mode in ("timeout", "public_200_curl28", "backend_200_curl28") else "5"

            base_env = {
                "HOME": str(home),
                "B": str(b_dir),
                "REL097": rel097,
                "GATE_ID": "4.0",
                "RUN_ID": run_id,
                "BACKEND_HEALTH_URL": f"http://127.0.0.1:{port}/backend/api/health",
                "PUBLIC_BASE_URL": f"http://127.0.0.1:{port}/pub",
                "PROXY_CONTROL_PATH": "/login",
                "EXPECTED_VERSION": "0.9.7",
                "EXPECTED_SOURCE_SHA": SAMPLE_097_SHA,
                "EXPECTED_BUILD_DIGEST": SAMPLE_097_DIGEST,
                "PROBE_TIMEOUT": timeout_s,
                "RECEIPT_DIR": str(receipt_dir),
                "DEPLOY_LOG": str(deploy_log),
            }

            r1 = subprocess.run(
                ["bash", "-c", s1],
                env={**base_env, "PATH": f"{srv_bin}:{os.environ.get('PATH', '/usr/bin:/bin')}"},
                capture_output=True,
                text=True,
                timeout=15,
            )
            if r1.returncode != 0:
                return r1
            assert "OK-4.0" not in r1.stdout.splitlines()

            r2 = subprocess.run(
                ["bash", "-c", s2],
                env={**base_env, "PATH": f"{pub_bin}:{os.environ.get('PATH', '/usr/bin:/bin')}"},
                capture_output=True,
                text=True,
                timeout=15,
            )
            if r2.returncode != 0:
                return r2
            assert "OK-4.0" not in r2.stdout.splitlines()

            r3 = subprocess.run(
                ["bash", "-c", s3],
                env={**base_env, "PATH": f"{srv_bin}:{os.environ.get('PATH', '/usr/bin:/bin')}"},
                capture_output=True,
                text=True,
                timeout=15,
            )
            return r3
    finally:
        srv.shutdown()
        srv.server_close()


def test_runbook_4_6b_pass_and_transitional_start_only():
    res, calls, _ = _run_4_6b_three_steps("ok", initial_states=["deactivating", "inactive"])
    assert res.returncode == 0, f"stderr={res.stderr}\nstdout={res.stdout}"
    assert "OK-4.6b" in res.stdout.splitlines()
    assert any("start libetech-web-proxy.service" in c for c in calls)
    assert not any("restart" in c for c in calls), f"Must never call restart: {calls}"


@pytest.mark.parametrize(
    "mode",
    [
        "health_403",            # (a) health returns generic 403
        "bridge_403_no_blocked", # (b) bridge returns 403 without Blocked marker
        "timeout",               # (c) timeout
        "wrong_sha",             # (d) wrong SHA
        "wrong_version",         # (d) wrong version
        "wrong_digest",          # (d) wrong buildDigest
        "control_403",           # control path fails
    ],
)
def test_runbook_4_6b_negative_cases_fail_closed(mode):
    res, _, _ = _run_4_6b_three_steps(mode)
    combined = res.stdout + "\n" + res.stderr
    assert res.returncode != 0, f"Mode {mode} unexpectedly succeeded: {combined}"
    assert "CHƯA ĐẠT" in combined
    assert "OK-4.6b" not in combined
    assert "OK-4.6b-PUBLIC" not in combined


def test_runbook_4_6b_listener_pid_mismatch_fails_closed():
    res, _, _ = _run_4_6b_three_steps("ok", listener_matches=False)
    combined = res.stdout + "\n" + res.stderr
    assert res.returncode != 0
    assert "CHƯA ĐẠT" in combined
    assert "OK-4.6b" not in combined


def test_runbook_098_has_no_loopback_3149_and_valid_bash_blocks():
    text = RUNBOOK_098.read_text(encoding="utf-8")
    assert "127.0.0.1:3149" not in text
    assert "Version 1.13" in text
    assert "1.12 ngày 12/12/2026" in text
    assert "Restart web kéo proxy theo. Restart riêng proxy giữ nguyên PID web." in text
    assert "29,314 ms (29,3 mili giây, khoảng 0,03 giây) từ SIGTERM đến `Stopped`" in text

    blocks = re.findall(r"```bash\n(.*?)\n```", text, re.DOTALL)
    assert len(blocks) >= 56
    for idx, block in enumerate(blocks, 1):
        res = subprocess.run(["bash", "-n"], input=block, text=True, capture_output=True)
        assert res.returncode == 0, f"Bash block #{idx} failed bash -n: {res.stderr}"


# --- Round-2 Criterion 1: P1-1 HTTP evidence hardening (§4.0 and §4.6b) ---

@pytest.mark.parametrize(
    "mode",
    [
        "bridge_403_request_blocked_body",    # (a) generic 403 containing "Request Blocked"
        "bridge_403_request_blocked_header",  # (a) generic 403 containing "Request Blocked" in header
        "public_200_curl28",                  # (b) HTTP 200 + valid JSON, but curl exits 28
        "backend_200_curl28",                 # (b) backend HTTP 200 + valid JSON, but curl exits 28
        "bridge_403_send_error_forbidden",    # (d) proxy send_error(403) without "Blocked"
        "bridge_403_minimal_stub",            # (d) non-send_error stub "<p>Message: Blocked.</p>"
    ],
)
def test_runbook_4_6b_p1_1_false_positives_fail_closed(mode):
    res, _, _ = _run_4_6b_three_steps(mode)
    combined = res.stdout + "\n" + res.stderr
    assert res.returncode != 0, f"Mode {mode} unexpectedly passed: {combined}"
    assert "CHƯA ĐẠT" in combined
    assert "OK-4.6b" not in combined


@pytest.mark.parametrize(
    "mode",
    [
        "bridge_403_request_blocked_body",
        "bridge_403_request_blocked_header",
        "public_200_curl28",
        "backend_200_curl28",
        "wrong_sha",
        "wrong_digest",
        "bridge_403_no_blocked",
        "bridge_403_send_error_forbidden",
    ],
)
def test_runbook_4_0_p1_1_negative_cases_fail_closed(mode):
    res = _run_4_0_three_steps(mode)
    combined = res.stdout + "\n" + res.stderr
    assert res.returncode != 0, f"§4.0 mode {mode} unexpectedly passed: {combined}"
    assert "CHƯA ĐẠT" in combined
    assert "OK-4.0" not in combined


def test_runbook_4_0_three_step_valid_passes():
    res = _run_4_0_three_steps("ok", cloudflare_headers=True)
    assert res.returncode == 0, f"stderr={res.stderr}\nstdout={res.stdout}"
    assert "OK-4.0" in res.stdout.splitlines()


# --- Round-2 Criterion 2: Same-route proof for bridge vs health & control ---

@pytest.mark.parametrize(
    "mode,cf_headers,extra_env",
    [
        ("bridge_route_edge_mismatch", True, None),
        ("bridge_route_edge_mismatch", False, None),
        ("bridge_route_via_mismatch", True, None),
        ("ok", False, {"BRIDGE_BASE_URL": "http://127.0.0.1:9999/other"}),
    ],
)
def test_runbook_4_6b_bridge_different_route_fails_closed(mode, cf_headers, extra_env):
    res, _, _ = _run_4_6b_three_steps(mode, cloudflare_headers=cf_headers, extra_public_env=extra_env)
    combined = res.stdout + "\n" + res.stderr
    assert res.returncode != 0, f"Route mismatch unexpectedly passed: {combined}"
    assert "CHƯA ĐẠT" in combined
    assert "OK-4.6b" not in combined


def test_runbook_4_6b_passes_against_real_web_proxy_py():
    """Verify the exact send_error(403, 'Blocked') emitted by deploy/web-proxy.py passes §4.6b 3-step gate through a Cloudflare-like edge."""
    backend, backend_port, _ = _start_mock_backend()
    proxy_port = _free_port()
    proc = _spawn_proxy(
        proxy_port,
        backend_port,
        allowed_sources="127.0.0.1",
        allowed_hosts="app.example.invalid",
    )

    # Simulate Cloudflare tunnel edge in front of real deploy/web-proxy.py:
    # forwards Host=app.example.invalid, rewrites Server to cloudflare, adds CF-Ray,
    # and normalizes HTTP status reason phrase (as Cloudflare HTTP/2 edge does).
    class EdgeHandler(BaseHTTPRequestHandler):
        def _fwd(self):
            length = int(self.headers.get("Content-Length", 0))
            req_body = self.rfile.read(length) if length > 0 else b""
            conn = http.client.HTTPConnection("127.0.0.1", proxy_port, timeout=5)
            headers = {"Host": "app.example.invalid"}
            if self.command == "POST" or req_body:
                headers["Content-Length"] = str(len(req_body))
            conn.request(self.command, self.path, body=req_body if req_body else None, headers=headers)
            resp = conn.getresponse()
            resp_body = resp.read()
            ct = resp.getheader("Content-Type", "application/octet-stream")
            status = resp.status
            conn.close()
            # Intentionally use standard reason phrase (e.g. "Forbidden", NOT "Blocked") like Cloudflare edge
            self.send_response(status)
            self.send_header("Server", "cloudflare")
            self.send_header("CF-Ray", "8f0000000000abcd-SIN")
            self.send_header("Content-Type", ct)
            self.send_header("Content-Length", str(len(resp_body)))
            self.end_headers()
            self.wfile.write(resp_body)

        do_GET = _fwd
        do_POST = _fwd

        def log_message(self, fmt, *args):
            return

    edge_port = _free_port()
    edge_srv = _ThreadedServer(("127.0.0.1", edge_port), EdgeHandler)
    threading.Thread(target=edge_srv.serve_forever, daemon=True).start()
    try:
        _wait_port(proxy_port)
        s1 = _extract_heading_bash("#### 4.6b-1")
        s2 = _extract_heading_bash("#### 4.6b-2")
        s3 = _extract_heading_bash("#### 4.6b-3")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            bdir = root / "bin"
            bdir.mkdir()
            _write_common_shims(bdir, host_name="d1-ai1")
            rdir = root / "receipts"
            rdir.mkdir()
            env = {
                "PATH": f"{bdir}:{os.environ.get('PATH', '/usr/bin:/bin')}",
                "GATE_ID": "4.6b",
                "RUN_ID": "4.6b-real-proxy-test",
                "BACKEND_HEALTH_URL": f"http://127.0.0.1:{backend_port}/api/health",
                "PUBLIC_BASE_URL": f"http://127.0.0.1:{edge_port}",
                "PROXY_CONTROL_PATH": "/login",
                "EXPECTED_VERSION": "0.9.8",
                "EXPECTED_SOURCE_SHA": SAMPLE_SHA,
                "EXPECTED_BUILD_DIGEST": SAMPLE_DIGEST,
                "PROBE_TIMEOUT": "5",
                "RECEIPT_DIR": str(rdir),
            }
            for step_script, should_have_ok in ((s1, False), (s2, False), (s3, True)):
                r = subprocess.run(["bash", "-c", step_script], env=env, capture_output=True, text=True, timeout=15)
                assert r.returncode == 0, f"stderr={r.stderr}\nstdout={r.stdout}"
                if should_have_ok:
                    assert "OK-4.6b" in r.stdout.splitlines()
                else:
                    assert "OK-4.6b" not in r.stdout.splitlines()
    finally:
        edge_srv.shutdown()
        edge_srv.server_close()
        proc.send_signal(signal.SIGTERM)
        proc.wait(timeout=5)
        backend.shutdown()
        backend.server_close()


# --- Round-2 Criterion 3 & 4: Two-host receipt & seal flow (valid + negative) ---

def test_runbook_two_host_seal_valid_4_0_4_6b_and_9_4_rollback():
    # Two distinct hosts (d1-ai1 server + verifier-ext public), even when d1-ai1 is blocked by Cloudflare:
    # Step 1 never calls Cloudflare, Step 2 runs on verifier-ext, Step 3 seals both receipts.
    r40 = _run_4_0_three_steps("ok", server_host="d1-ai1", public_host="verifier-ext", cloudflare_headers=True)
    assert r40.returncode == 0, f"§4.0 two-host failed: {r40.stderr}\n{r40.stdout}"
    assert "mode=two-host" in r40.stdout
    assert "OK-4.0" in r40.stdout.splitlines()

    r46b, _, log46b = _run_4_6b_three_steps(
        "ok",
        gate_id="4.6b",
        server_host="d1-ai1",
        public_host="verifier-ext",
        cloudflare_headers=True,
    )
    assert r46b.returncode == 0, f"§4.6b two-host failed: {r46b.stderr}\n{r46b.stdout}"
    assert "mode=two-host" in r46b.stdout
    assert "OK-4.6b" in r46b.stdout.splitlines()
    assert "# OK-4.6b-SEALED " in log46b

    r94, _, log94 = _run_4_6b_three_steps(
        "ok",
        gate_id="9.4",
        version="0.9.7",
        sha=SAMPLE_097_SHA,
        digest=SAMPLE_097_DIGEST,
        server_host="d1-ai1",
        public_host="verifier-ext",
        cloudflare_headers=True,
    )
    assert r94.returncode == 0, f"§9.4 rollback two-host failed: {r94.stderr}\n{r94.stdout}"
    assert "mode=two-host" in r94.stdout
    assert "OK-9.4" in r94.stdout.splitlines()
    assert "# OK-9.4-SEALED " in log94


def _resign_receipt(rec: dict) -> str:
    import hashlib
    body = {k: v for k, v in rec.items() if k != "receiptSha256"}
    body["receiptSha256"] = hashlib.sha256(
        json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    ).hexdigest()
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


@pytest.mark.parametrize(
    "case",
    [
        "missing_server_receipt",
        "missing_public_receipt",
        "stale_public_receipt",
        "max_age_over_cap",
        "wrong_run_id",
        "wrong_version",
        "wrong_sha",
        "wrong_digest",
        "tampered_public_receipt_bad_sha",
        "public_receipt_bridge_route_mismatch",
    ],
)
def test_runbook_two_host_seal_negative_cases(case):
    s1 = _extract_heading_bash("#### 4.6b-1")
    s2 = _extract_heading_bash("#### 4.6b-2")
    s3 = _extract_heading_bash("#### 4.6b-3")
    srv, port = _start_gate_mock_server("ok", cloudflare_headers=True)
    try:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            srv_bin = root / "bin-srv"
            pub_bin = root / "bin-pub"
            srv_bin.mkdir()
            pub_bin.mkdir()
            _write_common_shims(srv_bin, host_name="d1-ai1")
            _write_common_shims(pub_bin, host_name="verifier-ext")
            rdir = root / "receipts"
            rdir.mkdir()
            run_id = "4.6b-neg-seal-001"
            base_env = {
                "GATE_ID": "4.6b",
                "RUN_ID": run_id,
                "BACKEND_HEALTH_URL": f"http://127.0.0.1:{port}/backend/api/health",
                "PUBLIC_BASE_URL": f"http://127.0.0.1:{port}/pub",
                "PROXY_CONTROL_PATH": "/login",
                "EXPECTED_VERSION": "0.9.8",
                "EXPECTED_SOURCE_SHA": SAMPLE_SHA,
                "EXPECTED_BUILD_DIGEST": SAMPLE_DIGEST,
                "PROBE_TIMEOUT": "5",
                "RECEIPT_DIR": str(rdir),
            }

            r1 = subprocess.run(
                ["bash", "-c", s1],
                env={**base_env, "PATH": f"{srv_bin}:{os.environ.get('PATH', '/usr/bin:/bin')}"},
                capture_output=True,
                text=True,
                timeout=15,
            )
            assert r1.returncode == 0
            r2 = subprocess.run(
                ["bash", "-c", s2],
                env={**base_env, "PATH": f"{pub_bin}:{os.environ.get('PATH', '/usr/bin:/bin')}"},
                capture_output=True,
                text=True,
                timeout=15,
            )
            assert r2.returncode == 0

            srv_file = rdir / f"gate-4.6b-{run_id}-server.json"
            pub_file = rdir / f"gate-4.6b-{run_id}-public.json"
            seal_env = {**base_env, "PATH": f"{srv_bin}:{os.environ.get('PATH', '/usr/bin:/bin')}"}

            if case == "missing_server_receipt":
                srv_file.unlink()
            elif case == "missing_public_receipt":
                pub_file.unlink()
            elif case == "stale_public_receipt":
                import datetime
                rec = json.loads(pub_file.read_text(encoding="utf-8"))
                old_ep = rec["issuedEpoch"] - 1200
                rec["issuedEpoch"] = old_ep
                rec["issuedAt"] = datetime.datetime.fromtimestamp(old_ep, tz=datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                pub_file.write_text(_resign_receipt(rec) + "\n", encoding="utf-8")
            elif case == "max_age_over_cap":
                seal_env["MAX_RECEIPT_AGE_SECONDS"] = "3600"
            elif case == "wrong_run_id":
                rec = json.loads(pub_file.read_text(encoding="utf-8"))
                rec["runId"] = "4.6b-different-run"
                pub_file.write_text(_resign_receipt(rec) + "\n", encoding="utf-8")
            elif case == "wrong_version":
                seal_env["EXPECTED_VERSION"] = "0.9.7"
            elif case == "wrong_sha":
                seal_env["EXPECTED_SOURCE_SHA"] = SAMPLE_097_SHA
            elif case == "wrong_digest":
                seal_env["EXPECTED_BUILD_DIGEST"] = SAMPLE_097_DIGEST
            elif case == "tampered_public_receipt_bad_sha":
                rec = json.loads(pub_file.read_text(encoding="utf-8"))
                rec["host"] = "forged-host"
                pub_file.write_text(json.dumps(rec) + "\n", encoding="utf-8")
            elif case == "public_receipt_bridge_route_mismatch":
                rec = json.loads(pub_file.read_text(encoding="utf-8"))
                rec["probes"]["bridge_post"]["routeKey"] = "http://other:3149|3149|deadbeef|direct"
                pub_file.write_text(_resign_receipt(rec) + "\n", encoding="utf-8")

            r3 = subprocess.run(["bash", "-c", s3], env=seal_env, capture_output=True, text=True, timeout=15)
            combined = r3.stdout + "\n" + r3.stderr
            assert r3.returncode != 0, f"Seal case {case} unexpectedly succeeded: {combined}"
            assert "CHƯA ĐẠT" in combined
            assert "OK-4.6b" not in combined
    finally:
        srv.shutdown()
        srv.server_close()


# --- Round-2 Criterion 5: Unified gate synchronization across §4.0, §4.6b, §9.4 ---

def test_runbook_gate_sync_no_manual_ok_bypass():
    text = RUNBOOK_098.read_text(encoding="utf-8")
    assert "printf '# OK-4.0-PUBLIC" not in text
    assert "printf '# OK-4.6b-PUBLIC" not in text
    assert "printf '# OK-9.4-PUBLIC" not in text
    for heading in ("#### 4.0-1", "#### 4.0-2", "#### 4.0-3", "#### 4.6b-1", "#### 4.6b-2", "#### 4.6b-3"):
        block = _extract_heading_bash(heading)
        assert "libetech-gate-receipt-v1" in block
        if heading.endswith(("-1", "-2")):
            assert 'echo "OK-' not in block
            assert 'print(f"OK-' not in block
        else:
            assert 'print(f"OK-{gate_id}")' in block


# --- Round-3 P1-1 & P1-2: Per-measurement probeId binding & strict seal-line field validation ---

def _gate_scripts_and_release(gate_id: str) -> tuple[str, str, str, str, str, str]:
    if gate_id == "4.0":
        return (
            _extract_heading_bash("#### 4.0-1"),
            _extract_heading_bash("#### 4.0-2"),
            _extract_heading_bash("#### 4.0-3"),
            "0.9.7",
            SAMPLE_097_SHA,
            SAMPLE_097_DIGEST,
        )
    if gate_id == "4.6b":
        return (
            _extract_heading_bash("#### 4.6b-1"),
            _extract_heading_bash("#### 4.6b-2"),
            _extract_heading_bash("#### 4.6b-3"),
            "0.9.8",
            SAMPLE_SHA,
            SAMPLE_DIGEST,
        )
    if gate_id == "9.4":
        return (
            _extract_heading_bash("#### 4.6b-1"),
            _extract_heading_bash("#### 4.6b-2"),
            _extract_heading_bash("#### 4.6b-3"),
            "0.9.7",
            SAMPLE_097_SHA,
            SAMPLE_097_DIGEST,
        )
    raise ValueError(f"Unsupported gate_id: {gate_id}")


def _setup_gate_workspace(
    root: Path,
    *,
    server_host: str = "d1-ai1",
    public_host: str = "d1-ai1",
    deploy_ts: str = "20261212T030000Z",
):
    home = root / "home"
    unit_dir = home / ".config/systemd/user"
    unit_dir.mkdir(parents=True)
    b_dir = root / "b"
    (b_dir / "config").mkdir(parents=True)
    rel097 = str(b_dir / "releases/0.9.7-adff3a5ece04")
    web_env = b_dir / "config/web.env"
    web_env.write_text(f"LIBETECH_BUILD_DIGEST={SAMPLE_097_DIGEST}\n", encoding="utf-8")
    frag = unit_dir / "libetech-ai-os.service"
    frag.write_text(f"[Service]\nWorkingDirectory={rel097}\n", encoding="utf-8")

    srv_bin = root / "bin-srv"
    pub_bin = root / "bin-pub"
    srv_bin.mkdir()
    pub_bin.mkdir()
    _write_common_shims(srv_bin, host_name=server_host, frag_path=frag, web_env=web_env)
    _write_common_shims(pub_bin, host_name=public_host)

    deploy_log = root / "deploy.log"
    deploy_log.write_text(f"DEPLOY_TS={deploy_ts}\n", encoding="utf-8")
    return home, b_dir, rel097, srv_bin, pub_bin, deploy_log


def _sha256_file(path: Path) -> str:
    import hashlib
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _parse_kv(stdout: str, key: str) -> str:
    m = re.search(rf"^{re.escape(key)}=(.+)$", stdout, re.MULTILINE)
    assert m, f"Expected {key}=... in stdout:\n{stdout}"
    return m.group(1)


@pytest.mark.parametrize("gate_id", ["4.0", "4.6b", "9.4"])
def test_round3_c1_c2_receipt_reuse_rejected_and_unique_ids_same_deploy_ts(gate_id):
    """Criterion 1 & 2: Two runs with same DEPLOY_TS get distinct IDs; reusing RUN_ID on Run B rejects Run A's public receipt."""
    s1, s2, s3, ver, sha, dig = _gate_scripts_and_release(gate_id)
    srv_ok, port_ok = _start_gate_mock_server("ok", version=ver, sha=sha, digest=dig, cloudflare_headers=True)
    srv_403, port_403 = _start_gate_mock_server("health_403", version=ver, sha=sha, digest=dig, cloudflare_headers=True)
    try:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            home, b_dir, rel097, srv_bin, pub_bin, deploy_log = _setup_gate_workspace(
                root, server_host="d1-ai1", public_host="d1-ai1"
            )
            rdir = root / "receipts"
            rdir.mkdir()
            common = {
                "PATH": f"{srv_bin}:{os.environ.get('PATH', '/usr/bin:/bin')}",
                "HOME": str(home),
                "B": str(b_dir),
                "REL097": rel097,
                "DEPLOY_TS": "20261212T030000Z",
                "GATE_ID": gate_id,
                "BACKEND_HEALTH_URL": f"http://127.0.0.1:{port_ok}/backend/api/health",
                "PUBLIC_BASE_URL": f"http://127.0.0.1:{port_ok}/pub",
                "PROXY_CONTROL_PATH": "/login",
                "EXPECTED_VERSION": ver,
                "EXPECTED_SOURCE_SHA": sha,
                "EXPECTED_BUILD_DIGEST": dig,
                "PROBE_TIMEOUT": "5",
                "RECEIPT_DIR": str(rdir),
                "DEPLOY_LOG": str(deploy_log),
            }

            # Criterion 2a: Two default runs with identical DEPLOY_TS generate distinct run_id and probe_id
            r1_a = subprocess.run(["bash", "-c", s1], env=common, capture_output=True, text=True, timeout=15)
            assert r1_a.returncode == 0, r1_a.stderr
            run_id_a = _parse_kv(r1_a.stdout, "run_id")
            probe_id_a = _parse_kv(r1_a.stdout, "probe_id")

            r1_other = subprocess.run(["bash", "-c", s1], env=common, capture_output=True, text=True, timeout=15)
            assert r1_other.returncode == 0, r1_other.stderr
            run_id_other = _parse_kv(r1_other.stdout, "run_id")
            probe_id_other = _parse_kv(r1_other.stdout, "probe_id")
            assert run_id_other != run_id_a
            assert probe_id_other != probe_id_a

            # Complete Run A (steps 2 & 3) -> seals OK
            env_a = {**common, "RUN_ID": run_id_a}
            r2_a = subprocess.run(["bash", "-c", s2], env=env_a, capture_output=True, text=True, timeout=15)
            assert r2_a.returncode == 0, r2_a.stderr
            r3_a = subprocess.run(["bash", "-c", s3], env=env_a, capture_output=True, text=True, timeout=15)
            assert r3_a.returncode == 0, r3_a.stderr
            assert f"OK-{gate_id}" in r3_a.stdout.splitlines()

            # Criterion 1 + 2b: Run B intentionally reuses RUN_ID (and even passes PROBE_ID from A in env);
            # Step 1 must mint a fresh probe_id, Step 2 fails with Cloudflare 403 leaving Run A's public receipt on disk,
            # and Step 3 MUST reject Run A's public receipt without printing OK or changing DEPLOY_LOG.
            env_b = {
                **common,
                "RUN_ID": run_id_a,
                "PROBE_ID": probe_id_a,
                "PUBLIC_BASE_URL": f"http://127.0.0.1:{port_403}/pub",
            }
            r1_b = subprocess.run(["bash", "-c", s1], env=env_b, capture_output=True, text=True, timeout=15)
            assert r1_b.returncode == 0, r1_b.stderr
            probe_id_b = _parse_kv(r1_b.stdout, "probe_id")
            assert probe_id_b != probe_id_a

            r2_b = subprocess.run(["bash", "-c", s2], env={**env_b, "PROBE_ID": ""}, capture_output=True, text=True, timeout=15)
            assert r2_b.returncode != 0
            assert "CHƯA ĐẠT" in (r2_b.stdout + r2_b.stderr)

            log_sha_before = _sha256_file(deploy_log)
            r3_b = subprocess.run(["bash", "-c", s3], env={**common, "RUN_ID": run_id_a}, capture_output=True, text=True, timeout=15)
            log_sha_after = _sha256_file(deploy_log)
            combined = r3_b.stdout + "\n" + r3_b.stderr
            assert r3_b.returncode != 0, f"Run B unexpectedly sealed with Run A public receipt: {combined}"
            assert "CHƯA ĐẠT" in combined
            assert f"OK-{gate_id}" not in r3_b.stdout.splitlines()
            assert log_sha_before == log_sha_after
    finally:
        srv_ok.shutdown()
        srv_ok.server_close()
        srv_403.shutdown()
        srv_403.server_close()


@pytest.mark.parametrize("gate_id", ["4.0", "4.6b", "9.4"])
@pytest.mark.parametrize("topology", ["single-host", "two-host"])
def test_round3_c3_c5_valid_single_and_two_host_and_safe_deploy_log_source(gate_id, topology):
    """Criterion 3 & 5: Valid single-host and isolated two-host flows seal OK; DEPLOY_LOG grows by 1 safe comment line."""
    s1, s2, s3, ver, sha, dig = _gate_scripts_and_release(gate_id)
    srv, port = _start_gate_mock_server("ok", version=ver, sha=sha, digest=dig, cloudflare_headers=True)
    try:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pub_host = "d1-ai1" if topology == "single-host" else "verifier-ext"
            home, b_dir, rel097, srv_bin, pub_bin, deploy_log = _setup_gate_workspace(
                root, server_host="d1-ai1", public_host=pub_host
            )
            srv_rdir = root / "receipts-srv"
            pub_rdir = srv_rdir if topology == "single-host" else (root / "receipts-pub")
            srv_rdir.mkdir(exist_ok=True)
            pub_rdir.mkdir(exist_ok=True)

            base_srv = {
                "PATH": f"{srv_bin}:{os.environ.get('PATH', '/usr/bin:/bin')}",
                "HOME": str(home),
                "B": str(b_dir),
                "REL097": rel097,
                "DEPLOY_TS": "20261212T030000Z",
                "GATE_ID": gate_id,
                "BACKEND_HEALTH_URL": f"http://127.0.0.1:{port}/backend/api/health",
                "PUBLIC_BASE_URL": f"http://127.0.0.1:{port}/pub",
                "PROXY_CONTROL_PATH": "/login",
                "EXPECTED_VERSION": ver,
                "EXPECTED_SOURCE_SHA": sha,
                "EXPECTED_BUILD_DIGEST": dig,
                "PROBE_TIMEOUT": "5",
                "RECEIPT_DIR": str(srv_rdir),
                "DEPLOY_LOG": str(deploy_log),
            }

            # Step 1 (no pre-set RUN_ID -> generated uniquely)
            r1 = subprocess.run(["bash", "-c", s1], env=base_srv, capture_output=True, text=True, timeout=15)
            assert r1.returncode == 0, r1.stderr
            run_id = _parse_kv(r1.stdout, "run_id")
            probe_id = _parse_kv(r1.stdout, "probe_id")

            # Step 2: on single-host, omit PROBE_ID (auto-bound from server receipt file);
            # on two-host, use isolated RECEIPT_DIR without server receipt file and pass PROBE_ID.
            pub_env = {
                **base_srv,
                "PATH": f"{pub_bin}:{os.environ.get('PATH', '/usr/bin:/bin')}",
                "RUN_ID": run_id,
                "RECEIPT_DIR": str(pub_rdir),
            }
            if topology == "two-host":
                pub_env["PROBE_ID"] = probe_id
            r2 = subprocess.run(["bash", "-c", s2], env=pub_env, capture_output=True, text=True, timeout=15)
            assert r2.returncode == 0, r2.stderr
            pub_receipt_line = _parse_kv(r2.stdout, "GATE_PUBLIC_RECEIPT")

            lines_before = deploy_log.read_text(encoding="utf-8").splitlines()
            clean_env_before = subprocess.run(
                ["env", "-i", "PATH=/usr/bin:/bin", "bash", "-c", 'source "$1"; env | sort', "_", str(deploy_log)],
                capture_output=True,
                text=True,
                check=True,
            ).stdout

            seal_env = {**base_srv, "RUN_ID": run_id}
            if topology == "two-host":
                seal_env["PUBLIC_RECEIPT"] = f"GATE_PUBLIC_RECEIPT={pub_receipt_line}"
            r3 = subprocess.run(["bash", "-c", s3], env=seal_env, capture_output=True, text=True, timeout=15)
            assert r3.returncode == 0, f"stderr={r3.stderr}\nstdout={r3.stdout}"
            assert f"OK-{gate_id}" in r3.stdout.splitlines()
            assert f"mode={topology}" in r3.stdout

            # Criterion 5: exactly 1 new line starting with "# ", sourcing in clean bash runs nothing & creates no vars
            lines_after = deploy_log.read_text(encoding="utf-8").splitlines()
            assert len(lines_after) == len(lines_before) + 1
            added = lines_after[-1]
            assert added.startswith(f"# OK-{gate_id}-SEALED ")
            assert not any(ord(c) < 0x20 or ord(c) == 0x7F for c in added)

            clean_env_after = subprocess.run(
                ["env", "-i", "PATH=/usr/bin:/bin", "bash", "-c", 'source "$1"; env | sort', "_", str(deploy_log)],
                capture_output=True,
                text=True,
                check=True,
            ).stdout
            assert clean_env_after == clean_env_before
    finally:
        srv.shutdown()
        srv.server_close()


@pytest.mark.parametrize("gate_id", ["4.0", "4.6b"])
@pytest.mark.parametrize(
    "field_kind,bad_val",
    [
        ("srv_host", "d1-ai1\nPWNED=1"),
        ("srv_host", "d1-ai1\n"),
        ("srv_host", "d1-ai1\rPWNED=1"),
        ("srv_host", "d1-ai1\x1b[31m"),
        ("srv_host", "d1-ai1\x00x"),
        ("srv_host", "d1-ai1\tx"),
        ("srv_host", "d1-ai1;touch"),
        ("pub_host", "verifier\nPWNED=1"),
        ("pub_host", "verifier\rPWNED=1"),
        ("pub_host", "verifier\x07x"),
        ("pub_host", "verifier\x00x"),
        ("run_id", "4.6b-x\nPWNED=1"),
        ("run_id", "4.6b-x\rPWNED=1"),
        ("run_id", "4.6b-x\x1by"),
        ("run_id", "../escape"),
        ("probe_id", "a" * 10 + "\nPWNED=1" + "b" * 6),
        ("probe_id", "a" * 10 + "\r" + "b" * 13),
        ("probe_id", "a" * 10 + "\x00" + "b" * 13),
        ("version", "0.9.8\nPWNED=1"),
        ("version", "0.9.8\rPWNED=1"),
        ("version", "0.9.8\x1b"),
        ("sha", "02ca79\nPWNED=1" + "0" * 26),
        ("sha", "02ca79\rPWNED=1" + "0" * 26),
        ("sha", "02ca79\x07" + "0" * 33),
        ("digest", "583ef2\nPWNED=1" + "0" * 50),
        ("digest", "583ef2\rPWNED=1" + "0" * 50),
        ("digest", "583ef2\x1b" + "0" * 57),
    ],
)
def test_round3_c4_malformed_seal_fields_rejected_with_valid_checksum(gate_id, field_kind, bad_val):
    """Criterion 4: Every field interpolated into the seal line rejects LF/CR/ctrl/unsafe chars even with valid checksums."""
    s1, s2, s3, ver, sha, dig = _gate_scripts_and_release(gate_id)
    srv, port = _start_gate_mock_server("ok", version=ver, sha=sha, digest=dig, cloudflare_headers=True)
    try:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            home, b_dir, rel097, srv_bin, _, deploy_log = _setup_gate_workspace(root)
            rdir = root / "receipts"
            rdir.mkdir()
            run_id = f"{gate_id}-c4-base"
            env = {
                "PATH": f"{srv_bin}:{os.environ.get('PATH', '/usr/bin:/bin')}",
                "HOME": str(home),
                "B": str(b_dir),
                "REL097": rel097,
                "GATE_ID": gate_id,
                "RUN_ID": run_id,
                "BACKEND_HEALTH_URL": f"http://127.0.0.1:{port}/backend/api/health",
                "PUBLIC_BASE_URL": f"http://127.0.0.1:{port}/pub",
                "PROXY_CONTROL_PATH": "/login",
                "EXPECTED_VERSION": ver,
                "EXPECTED_SOURCE_SHA": sha,
                "EXPECTED_BUILD_DIGEST": dig,
                "PROBE_TIMEOUT": "5",
                "RECEIPT_DIR": str(rdir),
                "DEPLOY_LOG": str(deploy_log),
            }
            r1 = subprocess.run(["bash", "-c", s1], env=env, capture_output=True, text=True, timeout=15)
            r2 = subprocess.run(["bash", "-c", s2], env=env, capture_output=True, text=True, timeout=15)
            assert r1.returncode == 0 and r2.returncode == 0

            srv_path = rdir / f"gate-{gate_id}-{run_id}-server.json"
            pub_path = rdir / f"gate-{gate_id}-{run_id}-public.json"
            s_rec = json.loads(srv_path.read_text(encoding="utf-8"))
            p_rec = json.loads(pub_path.read_text(encoding="utf-8"))

            seal_env = dict(env)
            if field_kind == "srv_host":
                s_rec["host"] = bad_val
            elif field_kind == "pub_host":
                p_rec["host"] = bad_val
            elif field_kind == "run_id":
                s_rec["runId"] = bad_val
                p_rec["runId"] = bad_val
                seal_env["RUN_ID"] = bad_val
            elif field_kind == "probe_id":
                s_rec["probeId"] = bad_val
                p_rec["probeId"] = bad_val
            elif field_kind == "version":
                s_rec["backend"]["version"] = bad_val
                p_rec["probes"]["health"]["version"] = bad_val
                seal_env["EXPECTED_VERSION"] = bad_val
            elif field_kind == "sha":
                s_rec["backend"]["sourceSha"] = bad_val
                p_rec["probes"]["health"]["sourceSha"] = bad_val
                seal_env["EXPECTED_SOURCE_SHA"] = bad_val
            elif field_kind == "digest":
                s_rec["backend"]["buildDigest"] = bad_val
                p_rec["probes"]["health"]["buildDigest"] = bad_val
                seal_env["EXPECTED_BUILD_DIGEST"] = bad_val

            mut_srv = rdir / "mut-srv.json"
            mut_pub = rdir / "mut-pub.json"
            mut_srv.write_text(_resign_receipt(s_rec) + "\n", encoding="utf-8")
            mut_pub.write_text(_resign_receipt(p_rec) + "\n", encoding="utf-8")
            seal_env["SERVER_RECEIPT_FILE"] = str(mut_srv)
            seal_env["PUBLIC_RECEIPT_FILE"] = str(mut_pub)

            before_sha = _sha256_file(deploy_log)
            r3 = subprocess.run(["bash", "-c", s3], env=seal_env, capture_output=True, text=True, timeout=15)
            after_sha = _sha256_file(deploy_log)
            combined = r3.stdout + "\n" + r3.stderr
            assert r3.returncode != 0, f"{gate_id}/{field_kind}={bad_val!r} unexpectedly passed: {combined}"
            assert "CHƯA ĐẠT" in combined
            assert f"OK-{gate_id}" not in r3.stdout.splitlines()
            assert before_sha == after_sha
    finally:
        srv.shutdown()
        srv.server_close()


@pytest.mark.parametrize("gate_id", ["4.0", "4.6b"])
@pytest.mark.parametrize("log_kind", ["missing", "symlink", "directory"])
def test_round3_deploy_log_invalid_target_fails_closed(gate_id, log_kind):
    """Cowork note: When DEPLOY_LOG is set to a missing path, symlink, or directory, Step 3 must fail closed."""
    s1, s2, s3, ver, sha, dig = _gate_scripts_and_release(gate_id)
    srv, port = _start_gate_mock_server("ok", version=ver, sha=sha, digest=dig, cloudflare_headers=True)
    try:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            home, b_dir, rel097, srv_bin, _, real_log = _setup_gate_workspace(root)
            rdir = root / "receipts"
            rdir.mkdir()
            run_id = f"{gate_id}-badlog"
            env = {
                "PATH": f"{srv_bin}:{os.environ.get('PATH', '/usr/bin:/bin')}",
                "HOME": str(home),
                "B": str(b_dir),
                "REL097": rel097,
                "GATE_ID": gate_id,
                "RUN_ID": run_id,
                "BACKEND_HEALTH_URL": f"http://127.0.0.1:{port}/backend/api/health",
                "PUBLIC_BASE_URL": f"http://127.0.0.1:{port}/pub",
                "PROXY_CONTROL_PATH": "/login",
                "EXPECTED_VERSION": ver,
                "EXPECTED_SOURCE_SHA": sha,
                "EXPECTED_BUILD_DIGEST": dig,
                "PROBE_TIMEOUT": "5",
                "RECEIPT_DIR": str(rdir),
            }
            r1 = subprocess.run(["bash", "-c", s1], env=env, capture_output=True, text=True, timeout=15)
            r2 = subprocess.run(["bash", "-c", s2], env=env, capture_output=True, text=True, timeout=15)
            assert r1.returncode == 0 and r2.returncode == 0

            if log_kind == "missing":
                bad_log = root / "does-not-exist.log"
            elif log_kind == "symlink":
                bad_log = root / "link.log"
                bad_log.symlink_to(real_log)
            else:
                bad_log = root / "adir"
                bad_log.mkdir()

            before_real = _sha256_file(real_log)
            r3 = subprocess.run(
                ["bash", "-c", s3],
                env={**env, "DEPLOY_LOG": str(bad_log)},
                capture_output=True,
                text=True,
                timeout=15,
            )
            combined = r3.stdout + "\n" + r3.stderr
            assert r3.returncode != 0, f"{gate_id}/{log_kind} unexpectedly passed: {combined}"
            assert "CHƯA ĐẠT" in combined
            assert f"OK-{gate_id}" not in r3.stdout.splitlines()
            assert _sha256_file(real_log) == before_real
    finally:
        srv.shutdown()
        srv.server_close()


@pytest.mark.parametrize("gate_id", ["4.0", "4.6b", "9.4"])
def test_round3_c1b_stale_server_receipt_env_conflicts_with_new_server_file(gate_id):
    """Criterion 1b: Stale SERVER_RECEIPT env holding Run A must be rejected when Run B wrote a new server receipt file."""
    s1, s2, s3, ver, sha, dig = _gate_scripts_and_release(gate_id)
    srv_ok, port_ok = _start_gate_mock_server("ok", version=ver, sha=sha, digest=dig, cloudflare_headers=True)
    srv_403, port_403 = _start_gate_mock_server("health_403", version=ver, sha=sha, digest=dig, cloudflare_headers=True)
    try:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            home, b_dir, rel097, srv_bin, _, deploy_log = _setup_gate_workspace(
                root, server_host="d1-ai1", public_host="d1-ai1"
            )
            rdir = root / "receipts"
            rdir.mkdir()
            common = {
                "PATH": f"{srv_bin}:{os.environ.get('PATH', '/usr/bin:/bin')}",
                "HOME": str(home),
                "B": str(b_dir),
                "REL097": rel097,
                "DEPLOY_TS": "20261212T030000Z",
                "GATE_ID": gate_id,
                "BACKEND_HEALTH_URL": f"http://127.0.0.1:{port_ok}/backend/api/health",
                "PUBLIC_BASE_URL": f"http://127.0.0.1:{port_ok}/pub",
                "PROXY_CONTROL_PATH": "/login",
                "EXPECTED_VERSION": ver,
                "EXPECTED_SOURCE_SHA": sha,
                "EXPECTED_BUILD_DIGEST": dig,
                "PROBE_TIMEOUT": "5",
                "RECEIPT_DIR": str(rdir),
                "DEPLOY_LOG": str(deploy_log),
            }

            # Run A seals OK; capture Run A's inline SERVER_RECEIPT
            r1_a = subprocess.run(["bash", "-c", s1], env=common, capture_output=True, text=True, timeout=15)
            assert r1_a.returncode == 0, r1_a.stderr
            run_id_a = _parse_kv(r1_a.stdout, "run_id")
            srv_rcpt_a = _parse_kv(r1_a.stdout, "GATE_SERVER_RECEIPT")
            env_a = {**common, "RUN_ID": run_id_a}
            r2_a = subprocess.run(["bash", "-c", s2], env=env_a, capture_output=True, text=True, timeout=15)
            assert r2_a.returncode == 0, r2_a.stderr
            # Passing matching SERVER_RECEIPT inline alongside identical file still seals cleanly
            r3_a = subprocess.run(
                ["bash", "-c", s3],
                env={**env_a, "SERVER_RECEIPT": f"GATE_SERVER_RECEIPT={srv_rcpt_a}"},
                capture_output=True,
                text=True,
                timeout=15,
            )
            assert r3_a.returncode == 0, r3_a.stderr
            assert f"OK-{gate_id}" in r3_a.stdout.splitlines()

            # Run B reuses RUN_ID of A -> writes fresh server receipt B to disk; Cloudflare returns 403 -> public receipt A remains on disk
            env_b = {
                **common,
                "RUN_ID": run_id_a,
                "PUBLIC_BASE_URL": f"http://127.0.0.1:{port_403}/pub",
            }
            r1_b = subprocess.run(["bash", "-c", s1], env=env_b, capture_output=True, text=True, timeout=15)
            assert r1_b.returncode == 0, r1_b.stderr
            r2_b = subprocess.run(["bash", "-c", s2], env=env_b, capture_output=True, text=True, timeout=15)
            assert r2_b.returncode != 0

            # Step 3 B with stale SERVER_RECEIPT=A still set in env must fail closed and leave DEPLOY_LOG byte-identical
            before = _sha256_file(deploy_log)
            r3_b = subprocess.run(
                ["bash", "-c", s3],
                env={**common, "RUN_ID": run_id_a, "SERVER_RECEIPT": f"GATE_SERVER_RECEIPT={srv_rcpt_a}"},
                capture_output=True,
                text=True,
                timeout=15,
            )
            after = _sha256_file(deploy_log)
            combined = r3_b.stdout + "\n" + r3_b.stderr
            assert r3_b.returncode != 0, f"Case 1b ({gate_id}) unexpectedly sealed with stale SERVER_RECEIPT: {combined}"
            assert "CHƯA ĐẠT" in combined
            assert f"OK-{gate_id}" not in r3_b.stdout.splitlines()
            assert before == after
    finally:
        srv_ok.shutdown()
        srv_ok.server_close()
        srv_403.shutdown()
        srv_403.server_close()


@pytest.mark.parametrize("gate_id", ["4.0", "4.6b", "9.4"])
def test_round3_c1b_two_host_fresh_public_receipt_env_overrides_stale_public_file(gate_id):
    """Two-host control for 1b: stale public receipt file A on server must NOT block sealing when fresh PUBLIC_RECEIPT B matches Server B's probeId."""
    s1, s2, s3, ver, sha, dig = _gate_scripts_and_release(gate_id)
    srv, port = _start_gate_mock_server("ok", version=ver, sha=sha, digest=dig, cloudflare_headers=True)
    try:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            home, b_dir, rel097, srv_bin, pub_bin, deploy_log = _setup_gate_workspace(
                root, server_host="d1-ai1", public_host="verifier-ext"
            )
            srv_rdir = root / "receipts-srv"
            pub_rdir = root / "receipts-pub"
            srv_rdir.mkdir()
            pub_rdir.mkdir()
            common_srv = {
                "PATH": f"{srv_bin}:{os.environ.get('PATH', '/usr/bin:/bin')}",
                "HOME": str(home),
                "B": str(b_dir),
                "REL097": rel097,
                "DEPLOY_TS": "20261212T030000Z",
                "GATE_ID": gate_id,
                "BACKEND_HEALTH_URL": f"http://127.0.0.1:{port}/backend/api/health",
                "PUBLIC_BASE_URL": f"http://127.0.0.1:{port}/pub",
                "PROXY_CONTROL_PATH": "/login",
                "EXPECTED_VERSION": ver,
                "EXPECTED_SOURCE_SHA": sha,
                "EXPECTED_BUILD_DIGEST": dig,
                "PROBE_TIMEOUT": "5",
                "RECEIPT_DIR": str(srv_rdir),
                "DEPLOY_LOG": str(deploy_log),
            }

            # Run A: leaves stale public receipt A on disk in server's RECEIPT_DIR
            r1_a = subprocess.run(["bash", "-c", s1], env=common_srv, capture_output=True, text=True, timeout=15)
            assert r1_a.returncode == 0, r1_a.stderr
            run_id_a = _parse_kv(r1_a.stdout, "run_id")
            probe_id_a = _parse_kv(r1_a.stdout, "probe_id")
            r2_a = subprocess.run(
                ["bash", "-c", s2],
                env={
                    **common_srv,
                    "PATH": f"{pub_bin}:{os.environ.get('PATH', '/usr/bin:/bin')}",
                    "RUN_ID": run_id_a,
                    "PROBE_ID": probe_id_a,
                    "RECEIPT_DIR": str(srv_rdir),
                },
                capture_output=True,
                text=True,
                timeout=15,
            )
            assert r2_a.returncode == 0, r2_a.stderr
            pub_rcpt_a = _parse_kv(r2_a.stdout, "GATE_PUBLIC_RECEIPT")
            assert (srv_rdir / f"gate-{gate_id}-{run_id_a}-public.json").is_file()

            # Run B: reuses RUN_ID of A; server writes fresh server receipt B; external host produces fresh PUBLIC_RECEIPT B
            r1_b = subprocess.run(
                ["bash", "-c", s1],
                env={**common_srv, "RUN_ID": run_id_a},
                capture_output=True,
                text=True,
                timeout=15,
            )
            assert r1_b.returncode == 0, r1_b.stderr
            probe_id_b = _parse_kv(r1_b.stdout, "probe_id")
            assert probe_id_b != probe_id_a

            r2_b = subprocess.run(
                ["bash", "-c", s2],
                env={
                    **common_srv,
                    "PATH": f"{pub_bin}:{os.environ.get('PATH', '/usr/bin:/bin')}",
                    "RUN_ID": run_id_a,
                    "PROBE_ID": probe_id_b,
                    "RECEIPT_DIR": str(pub_rdir),
                },
                capture_output=True,
                text=True,
                timeout=15,
            )
            assert r2_b.returncode == 0, r2_b.stderr
            pub_rcpt_b = _parse_kv(r2_b.stdout, "GATE_PUBLIC_RECEIPT")

            # Passing stale PUBLIC_RECEIPT A via env still fails closed on probeId mismatch
            before_neg = _sha256_file(deploy_log)
            r3_stale_pub = subprocess.run(
                ["bash", "-c", s3],
                env={**common_srv, "RUN_ID": run_id_a, "PUBLIC_RECEIPT": f"GATE_PUBLIC_RECEIPT={pub_rcpt_a}"},
                capture_output=True,
                text=True,
                timeout=15,
            )
            assert r3_stale_pub.returncode != 0
            assert "CHƯA ĐẠT" in (r3_stale_pub.stdout + r3_stale_pub.stderr)
            assert f"OK-{gate_id}" not in r3_stale_pub.stdout.splitlines()
            assert _sha256_file(deploy_log) == before_neg

            # Passing fresh PUBLIC_RECEIPT B via env MUST seal OK even though stale public file A remains on disk on server
            r3_ok = subprocess.run(
                ["bash", "-c", s3],
                env={**common_srv, "RUN_ID": run_id_a, "PUBLIC_RECEIPT": f"GATE_PUBLIC_RECEIPT={pub_rcpt_b}"},
                capture_output=True,
                text=True,
                timeout=15,
            )
            assert r3_ok.returncode == 0, f"Two-host control failed: stderr={r3_ok.stderr}\nstdout={r3_ok.stdout}"
            assert f"OK-{gate_id}" in r3_ok.stdout.splitlines()
            assert "mode=two-host" in r3_ok.stdout
            assert f"probe={probe_id_b[:12]}" in r3_ok.stdout
    finally:
        srv.shutdown()
        srv.server_close()
