#!/usr/bin/env python3
"""Reverse proxy for libetech-ai-os: web-only, blocks /api/bridge.

Sits between the configured tunnel/reverse-proxy source(s) and the Next.js
backend (default 127.0.0.1:3148). Only configured source IPs and Host headers
may connect; the bridge pairing API is never forwarded.
"""
from http.server import BaseHTTPRequestHandler, HTTPServer
from socketserver import ThreadingMixIn
import http.client
import os
import signal
import sys
from threading import Thread

LISTEN_HOST = os.environ.get("PROXY_LISTEN_HOST", "127.0.0.1").strip() or "127.0.0.1"
LISTEN_PORT = int(os.environ.get("PROXY_LISTEN_PORT", "3149"))
BACKEND_HOST = os.environ.get("PROXY_BACKEND_HOST", "127.0.0.1").strip() or "127.0.0.1"
BACKEND_PORT = int(os.environ.get("PROXY_BACKEND_PORT", "3148"))
BACKEND_TIMEOUT = int(os.environ.get("PROXY_BACKEND_TIMEOUT", "30"))

ALLOWED_SOURCES = frozenset()
ALLOWED_HOSTS = frozenset()
BLOCKED_PATH_PREFIXES = ("/api/bridge",)


def _parse_required_allowlist(env_name, *, lowercase=False):
    raw = os.environ.get(env_name, "")
    values = []
    for part in raw.split(","):
        item = part.strip()
        if not item:
            continue
        if lowercase:
            item = item.lower()
        if item == "*":
            raise ValueError(f"{env_name} must not contain wildcard '*'")
        values.append(item)
    if not values:
        raise ValueError(f"{env_name} is required and must not be empty")
    return frozenset(values)


def _load_allowlists():
    errors = []
    sources = frozenset()
    hosts = frozenset()
    try:
        sources = _parse_required_allowlist("PROXY_ALLOWED_SOURCES", lowercase=False)
    except ValueError as exc:
        errors.append(str(exc))
    try:
        hosts = _parse_required_allowlist("PROXY_ALLOWED_HOSTS", lowercase=True)
    except ValueError as exc:
        errors.append(str(exc))
    if errors:
        raise ValueError("; ".join(errors))
    return sources, hosts


def _allowed_request_host(raw):
    """Hostname of the incoming Host header if it is on ALLOWED_HOSTS.

    Only the Host the proxy received is used. Origin and X-Forwarded-Host
    are never substituted. Optional :80/:443 is the same name, not a new domain.
    """
    host = (raw or "").strip().lower()
    if (not host) or any(ch in host for ch in "/\\@") or host.startswith("["):
        return None
    name, sep, port = host.partition(":")
    if sep and port not in ("80", "443"):
        return None
    if name in ALLOWED_HOSTS:
        return name
    return None


HOP_BY_HOP = frozenset((
    "connection", "keep-alive", "proxy-authenticate",
    "proxy-authorization", "te", "trailers",
    "transfer-encoding", "upgrade",
))


class ProxyHandler(BaseHTTPRequestHandler):
    server_version = "libetech-web-proxy/1.0"
    protocol_version = "HTTP/1.1"

    def _proxy(self):
        client_ip = self.client_address[0]
        if client_ip not in ALLOWED_SOURCES:
            self.send_error(403)
            return

        path_part = self.path.split("?", 1)[0]
        for prefix in BLOCKED_PATH_PREFIXES:
            if path_part == prefix or path_part.startswith(prefix + "/"):
                self.send_error(403, "Blocked")
                return

        request_host = _allowed_request_host(self.headers.get("Host", ""))
        if request_host is None:
            self.send_error(403)
            return

        content_length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(content_length) if content_length > 0 else None

        fwd_headers = {}
        for key, val in self.headers.items():
            if key.lower() not in HOP_BY_HOP and key.lower() != "host":
                fwd_headers[key] = val
        fwd_headers["Host"] = request_host
        fwd_headers["X-Forwarded-For"] = client_ip
        fwd_headers["X-Forwarded-Proto"] = "https"
        fwd_headers["X-Forwarded-Host"] = request_host

        try:
            conn = http.client.HTTPConnection(
                BACKEND_HOST, BACKEND_PORT, timeout=BACKEND_TIMEOUT)
            conn.request(self.command, self.path, body=body, headers=fwd_headers)
            resp = conn.getresponse()
        except Exception:
            self.send_error(502)
            return

        self.send_response_only(resp.status, resp.reason)
        for key, val in resp.getheaders():
            if key.lower() not in HOP_BY_HOP:
                self.send_header(key, val)
        self.send_header("Connection", "close")
        self.end_headers()

        try:
            while True:
                chunk = resp.read(16384)
                if not chunk:
                    break
                self.wfile.write(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            conn.close()

    do_GET = _proxy
    do_POST = _proxy
    do_PUT = _proxy
    do_DELETE = _proxy
    do_PATCH = _proxy
    do_HEAD = _proxy
    do_OPTIONS = _proxy

    def log_message(self, fmt, *args):
        sys.stderr.write(
            "%s %s %s\n" % (self.client_address[0], self.log_date_time_string(), fmt % args))


class ThreadedHTTPServer(ThreadingMixIn, HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def main():
    global ALLOWED_SOURCES, ALLOWED_HOSTS
    try:
        ALLOWED_SOURCES, ALLOWED_HOSTS = _load_allowlists()
    except ValueError as exc:
        sys.stderr.write(f"Configuration error: {exc}\n")
        sys.stderr.flush()
        sys.exit(2)

    server = ThreadedHTTPServer((LISTEN_HOST, LISTEN_PORT), ProxyHandler)

    stopping = False

    def _shutdown(signum, _frame):
        nonlocal stopping
        if stopping:
            return
        stopping = True
        sys.stderr.write(f"Signal {signum}, shutting down\n")
        sys.stderr.flush()
        # shutdown() waits for serve_forever() to exit, so use another thread.
        Thread(target=server.shutdown, name="proxy-shutdown", daemon=True).start()

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)

    sys.stderr.write(
        f"libetech-web-proxy listening {LISTEN_HOST}:{LISTEN_PORT}"
        f" → {BACKEND_HOST}:{BACKEND_PORT}\n"
        f"  allowed sources: {', '.join(sorted(ALLOWED_SOURCES))}\n"
        f"  allowed hosts:   {', '.join(sorted(ALLOWED_HOSTS))}\n"
        f"  blocked paths:   {', '.join(BLOCKED_PATH_PREFIXES)}\n"
    )
    sys.stderr.flush()
    try:
        server.serve_forever()
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
