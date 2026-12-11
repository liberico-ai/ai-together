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


# --- Gate 1 & Gate 6: Runbook 098 §4.6b extracted directly from markdown ---

def _extract_section_4_6b_bash() -> str:
    text = RUNBOOK_098.read_text(encoding="utf-8")
    m = re.search(r"### 4\.6b\b.*?```bash\n(.*?)\n```", text, re.DOTALL)
    assert m, "Could not locate bash block in ### 4.6b of RUNBOOK-098-20261207.md"
    return m.group(1)


def _start_4_6b_mock_server(mode: str):
    """Serve backend + public routes according to the test scenario mode."""

    class Handler(BaseHTTPRequestHandler):
        def _respond(self, code: int, body: bytes, reason: str | None = None, content_type: str = "text/plain"):
            self.send_response(code, reason)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _handle(self):
            if mode == "timeout" and self.path.startswith("/pub/"):
                time.sleep(3.0)
                return

            if self.path == "/backend/api/health":
                payload = json.dumps({
                    "ok": True,
                    "data": {
                        "status": "ready",
                        "version": "0.9.8",
                        "sourceSha": SAMPLE_SHA,
                        "buildDigest": SAMPLE_DIGEST,
                    },
                }).encode("utf-8")
                self._respond(200, payload, content_type="application/json")
                return

            if self.path == "/pub/api/health":
                if mode == "health_403":
                    self._respond(403, b"Access denied by edge WAF", reason="Forbidden")
                    return
                ver = "0.9.7" if mode == "wrong_version" else "0.9.8"
                sha = ("543ba01e4f908b6e82d2f5ce6f828556b83a6266" if mode == "wrong_sha" else SAMPLE_SHA)
                digest = ("0" * 64 if mode == "wrong_digest" else SAMPLE_DIGEST)
                payload = json.dumps({
                    "ok": True,
                    "data": {
                        "status": "ready",
                        "version": ver,
                        "sourceSha": sha,
                        "buildDigest": digest,
                    },
                }).encode("utf-8")
                self._respond(200, payload, content_type="application/json")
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
                self._respond(403, b"<p>Message: Blocked.</p>", reason="Blocked", content_type="text/html")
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


def _run_4_6b_block(
    mode: str,
    *,
    listener_matches: bool = True,
    initial_states: list[str] | None = None,
):
    script = _extract_section_4_6b_bash()
    srv, port = _start_4_6b_mock_server(mode)
    try:
        with tempfile.TemporaryDirectory() as td:
            bin_dir = Path(td) / "bin"
            bin_dir.mkdir()
            state_file = Path(td) / "states.json"
            calls_log = Path(td) / "systemctl.log"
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

            env = {
                "PATH": f"{bin_dir}:{os.environ.get('PATH', '/usr/bin:/bin')}",
                "BACKEND_HEALTH_URL": f"http://127.0.0.1:{port}/backend/api/health",
                "PUBLIC_BASE_URL": f"http://127.0.0.1:{port}/pub",
                "PROXY_CONTROL_PATH": "/login",
                "EXPECTED_VERSION": "0.9.8",
                "EXPECTED_SOURCE_SHA": SAMPLE_SHA,
                "EXPECTED_BUILD_DIGEST": SAMPLE_DIGEST,
                "PROBE_TIMEOUT": "1" if mode == "timeout" else "5",
            }
            res = subprocess.run(
                ["bash", "-c", script],
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            calls = calls_log.read_text(encoding="utf-8").splitlines() if calls_log.exists() else []
            return res, calls
    finally:
        srv.shutdown()
        srv.server_close()


def test_runbook_4_6b_pass_and_transitional_start_only():
    res, calls = _run_4_6b_block("ok", initial_states=["deactivating", "inactive"])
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
    res, _ = _run_4_6b_block(mode)
    combined = res.stdout + "\n" + res.stderr
    assert res.returncode != 0, f"Mode {mode} unexpectedly succeeded: {combined}"
    assert "CHƯA ĐẠT" in combined
    assert "OK-4.6b" not in combined
    assert "OK-4.6b-PUBLIC" not in combined


def test_runbook_4_6b_listener_pid_mismatch_fails_closed():
    res, _ = _run_4_6b_block("ok", listener_matches=False)
    combined = res.stdout + "\n" + res.stderr
    assert res.returncode != 0
    assert "CHƯA ĐẠT" in combined
    assert "OK-4.6b" not in combined


def test_runbook_098_has_no_loopback_3149_and_valid_bash_blocks():
    text = RUNBOOK_098.read_text(encoding="utf-8")
    assert "127.0.0.1:3149" not in text
    assert "Version 1.12" in text
    assert "Restart web kéo proxy theo. Restart riêng proxy giữ nguyên PID web." in text
    assert "29,314 ms (29,3 mili giây, khoảng 0,03 giây) từ SIGTERM đến `Stopped`" in text

    blocks = re.findall(r"```bash\n(.*?)\n```", text, re.DOTALL)
    assert len(blocks) >= 50
    for idx, block in enumerate(blocks, 1):
        res = subprocess.run(["bash", "-n"], input=block, text=True, capture_output=True)
        assert res.returncode == 0, f"Bash block #{idx} failed bash -n: {res.stderr}"
