"""Transport-only adapter. The AI OS backend owns identity and project authorization.

Two principals, two key files. The bot (`bridge.json`) reads and links only. The intake/delivery adapter
(`intake.json`) posts group messages and reports outbox receipts. Neither decides, assigns or accepts anything.
"""
from __future__ import annotations
import asyncio
import argparse
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import fcntl
import functools
import hashlib
import hmac
import http.client
import json
import logging
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import sys
import time
import unicodedata
import urllib.error
import urllib.request
import uuid

VERSION = "0.3.8"
PLUGIN_NAME = "libetech-ai-os-bridge"
PROFILE_NAME = "libetech"
PLUGIN_RUNTIME_FILE = "plugin-runtime.json"
PLUGIN_RUNTIME_LOCK = "plugin-runtime.lock"
OUTBOX_STATUS_FILE = "outbox-status.json"
EXPECTED_HOME = Path("/home/iptech/.hermes/profiles/libetech")
ORIGIN = "http://127.0.0.1:3148"
ENDPOINT = ORIGIN + "/api/bridge"
INTAKE_PATH = "/api/bridge/intake/events"
PULL_PATH = "/api/bridge/outbox/pull"
RECEIPT_PATH = "/api/bridge/outbox/receipts"
# Each route signs with exactly one principal's key file: the bot key never reaches an intake route, nor the reverse.
ROUTE_KEYS = {"/api/bridge": "bridge.json", INTAKE_PATH: "intake.json", PULL_PATH: "intake.json", RECEIPT_PATH: "intake.json"}
MAX_EVENT_BYTES = 16384
MAX_RECEIPT_BYTES = 4096
MAX_RECEIPTS = 10
MAX_TEXT_UNITS = 4096
MAX_ATTACHMENT_BYTES = 20971520
ALLOWED_MIME = frozenset({
    "image/jpeg", "image/png", "image/webp", "application/pdf", "text/plain", "text/csv",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
})
SPOOL_LIMIT = 1000
# A spooled event the backend keeps ANSWERING with a retryable status leaves the head after this many answers, or once
# it has been spooled longer than SPOOL_MAX_AGE; it moves to intake-dead.jsonl. No answer at all never counts.
SPOOL_MAX_ATTEMPTS = 5
SPOOL_MAX_AGE = timedelta(hours=24)
# intake-dead.jsonl never grows past this (R3-6): checked before every append, file size plus the line(s) to be written.
DEAD_LIMIT_BYTES = 64 * 1024 * 1024
# The intake route's answer that does not confirm the event was stored (Codex round 2): retried and counted like a 5xx,
# never dropped and never taken as stored. Only the server's IntakeAck confirms storage.
INTAKE_RESPONSE_INVALID = "INTAKE_RESPONSE_INVALID"
# Work the hook may do inside the gateway's dispatch path, per message: one live POST plus HOOK_REPLAYS spooled ones,
# each with HOOK_TIMEOUT seconds; the spool lock is waited on for at most SPOOL_LOCK_SECONDS.
HOOK_TIMEOUT = 2
HOOK_REPLAYS = 5
SPOOL_LOCK_SECONDS = 1.0
# Runtime intake.json (never in the repo): {"key": ..., "hookEnabled": true, "chats": ["<group chat id>", ...], "poolChats": [...]}.
# poolChats (GIAO VIỆC 5 B) lists the shared groups, DISJOINT from chats: a pool id is never also an intake chat, so removing it from poolChats switches that group off
# and can never turn it into a full-text chat. Its messages become pool items on the server, so the plugin strips text, file names and sender labels and
# downloads nothing before anything is spooled or sent; the hash it sends is a keyed HMAC under a key the plugin creates in its own folder.
INTAKE_CONFIG_FIELDS = frozenset({"key", "hookEnabled", "chats", "poolChats"})
# Gateway hook observed for intake. Not verified against the running gateway (plan, stop point 3).
INTAKE_HOOK = "pre_gateway_dispatch"
LOG = logging.getLogger("libetech_ai_os_bridge")
POSITIVE = re.compile(r"[1-9][0-9]{0,19}\Z")
APPROVAL_ID = re.compile(r"[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}\Z")
UUID = APPROVAL_ID
GROUP_CHAT = re.compile(r"-[1-9][0-9]{0,19}\Z")
MEDIA_GROUP = re.compile(r"[0-9A-Za-z_-]{1,64}\Z")
CODE = re.compile(r"[A-Z0-9_]{1,64}\Z")
# This plugin's own commands. Typed in a group by mistake (a pairing code, say), they never reach intake.
OWN_COMMAND = re.compile(r"/(?:libetech(?:[-_][^\s@]*)?|duyet)(?:@\S*)?", re.IGNORECASE)
# A reconcile receipt must carry a lease token, which the server does not compare for that phase.
# Without a journal line there is no token to repeat, so the nil UUID says "none known" instead of inventing one.
NIL_LEASE = "00000000-0000-0000-0000-000000000000"
APPROVAL_KINDS = ("registration", "access_change")
APPROVAL_ROLES = {"viewer": "Chỉ đọc", "engineer": "Thực hiện", "manager": "Điều phối",
                  "technical": "Nghiệm thu kỹ thuật", "business": "Nghiệm thu nghiệp vụ"}
REPORT_PERMISSIONS = {"people_read": "Xem điểm nhân sự", "quality_review": "Đánh giá phản hồi",
                      "report_approve": "Chốt kết quả"}

def validated_context(values):
    if (values.get("platform") != "telegram" or values.get("profile") != "libetech"
        or not POSITIVE.fullmatch(values.get("user_id", ""))
        or not POSITIVE.fullmatch(values.get("message_id", ""))):
        raise ValueError("BOUND_TELEGRAM_REQUIRED")
    chat, kind, actor = values.get("chat_id", ""), values.get("chat_type", ""), values["user_id"]
    if not ((kind in {"private", "dm"} and chat == actor)
            or (kind in {"group", "supergroup"} and re.fullmatch(r"-[1-9][0-9]{0,19}", chat))):
        raise ValueError("CHAT_IDENTITY_MISMATCH")
    return {"telegramId": actor, "chatId": chat, "chatType": kind,
            "profile": "libetech", "messageId": values["message_id"]}

def tool_context():
    # No process-environment fallback: concurrent profiles must never share an actor.
    from gateway import session_context
    result = {}
    for name in ("PLATFORM", "PROFILE", "USER_ID", "CHAT_ID", "CHAT_TYPE", "MESSAGE_ID", "ID", "KEY"):
        variable = session_context._VAR_MAP.get("HERMES_SESSION_" + name)
        value = variable.get() if variable else session_context._UNSET
        result[name.lower()] = "" if value is session_context._UNSET else str(value or "")
    if not result["id"] or not result["key"]:
        raise ValueError("BOUND_SESSION_REQUIRED")
    return validated_context(result)

def command_context(source):
    # The gateway supplies source to native command handlers before any model turn.
    if source is None or getattr(source, "is_bot", False) or getattr(source, "profile_route_rejected", False):
        raise ValueError("BOUND_TELEGRAM_REQUIRED")
    platform = getattr(source, "platform", None)
    values = {name: str(getattr(source, name, "") or "") for name in ("profile", "user_id", "chat_id", "chat_type", "message_id")}
    values["platform"] = str(getattr(platform, "value", platform) or "")
    return validated_context(values)

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError("BRIDGE_REDIRECT_DENIED")

class BackendError(ValueError):
    """An error answer from the backend. str() is the code; `status` is the HTTP status (0 if unknown); `reason` narrows a code with several causes."""
    def __init__(self, code, status, reason=None):
        super().__init__(code)
        self.status = status
        # one of the reasons the bot has a sentence for, or nothing: any other word from the wire is dropped and never reaches a reply or the model
        self.reason = reason if isinstance(reason, str) and reason in SCOPE_REPLIES else None

def _encode(payload):
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()

def _read_private_json(path):
    """An owner-only JSON object. Missing, a symlink, or not a JSON object: BRIDGE_NOT_CONFIGURED."""
    if path.is_symlink() or path.parent.is_symlink() or not path.is_file():
        raise ValueError("BRIDGE_NOT_CONFIGURED")
    if stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise ValueError("BRIDGE_CONFIG_PERMISSIONS")
    try:
        value = json.loads(path.read_text())
    except (OSError, ValueError):
        raise ValueError("BRIDGE_NOT_CONFIGURED") from None
    if not isinstance(value, dict):
        raise ValueError("BRIDGE_NOT_CONFIGURED")
    return value

def _key_of(config):
    key = config.get("key")
    if not isinstance(key, str) or len(key) < 43:
        raise ValueError("BRIDGE_NOT_CONFIGURED")
    return key

def _read_key(path):
    return _key_of(_read_private_json(path))

def call_backend(home, payload, *, path="/api/bridge", key_file="bridge.json", timeout=5):
    if home.resolve() != EXPECTED_HOME:
        raise ValueError("PROFILE_SCOPE_MISMATCH")
    if not isinstance(path, str) or ROUTE_KEYS.get(path) != key_file:
        raise ValueError("BRIDGE_ROUTE_DENIED")
    key = _read_key(home / "runtime/libetech-ai-os" / key_file)
    raw = _encode(payload)
    timestamp, nonce = str(int(time.time() * 1000)), secrets.token_urlsafe(24)
    # The signed text carries this route's own path, so a body signed for one route is refused by every other.
    text = timestamp.encode() + b"\n" + nonce.encode() + b"\nPOST\n" + path.encode() + b"\n" + raw
    headers = {"Content-Type": "application/json", "X-Libetech-Timestamp": timestamp,
               "X-Libetech-Nonce": nonce, "X-Libetech-Signature": hmac.new(key.encode(), text, hashlib.sha256).hexdigest()}
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    request = urllib.request.Request(ORIGIN + path, data=raw, headers=headers, method="POST")
    try:
        response = opener.open(request, timeout=timeout)
    except urllib.error.HTTPError as exc:
        response = exc
    status = int(getattr(response, "status", None) or getattr(response, "code", None) or 0)
    with response:
        content = response.read(65537)
        if len(content) > 65536:
            raise ValueError("BRIDGE_RESPONSE_TOO_LARGE")
        try:
            result = json.loads(content)
        except ValueError:
            raise BackendError("BRIDGE_UNAVAILABLE", status) from None
        error = result.get("error") if isinstance(result, dict) else None
        if not isinstance(result, dict) or error:
            code = error.get("code") if isinstance(error, dict) else None
            reason = error.get("reason") if isinstance(error, dict) else None
            raise BackendError(str(code or "BRIDGE_UNAVAILABLE"), status, reason)
        return result["data"]

def _failure_kind(error):
    """How the intake path treats one failed POST. No class deletes the message (Codex round 3, rulings R3-1..R3-8).
    network:  no answer (status 0, OSError, HTTPException). Kept in order and retried; never counted.
    answered: the backend answered 404, 408, 429 or 5xx, or answered without confirming storage (INTAKE_RESPONSE_INVALID,
              classed by that code, whatever its status). Retried, counted against SPOOL_MAX_ATTEMPTS and SPOOL_MAX_AGE.
              Any other unexpected local error while sending (neither a network error nor an answered status: R3-7) is in this class
              too: it says nothing certain about the message or the channel, so a transient fault cannot mass-dead-letter
              the backlog and a poison line still leaves the head after SPOOL_MAX_ATTEMPTS.
    channel:  the channel is refused, which says nothing about the message: 401 (bad signature, clock drift, key not yet
              rotated on both sides), a redirect (BRIDGE_REDIRECT_DENIED, R3-7), or a local configuration error raised
              from the profile home and the fixed route before the payload is read (PROFILE_SCOPE_MISMATCH,
              BRIDGE_ROUTE_DENIED, R3-9). The drain stops at that line, keeps it and every later line in order, counts
              nothing; a live message is spooled behind them. The fixed code (INTAKE_AUTH_DENIED for 401, else the
              error's own code) is logged each time.
    disabled: this gateway's intake key file is missing or unsafe. Nothing new is spooled; what is spooled stays.
    refused:  only an answered HTTP status that is not retryable and not 401 (403, 409, 413, 422...). Retrying cannot
              help: the message moves to the dead-letter file with the server's code as reason (R3-4)."""
    if isinstance(error, BackendError):
        if str(error) == INTAKE_RESPONSE_INVALID:
            return "answered"
        if error.status == 0:
            return "network"
        if error.status == 401:
            return "channel"
        return "answered" if error.status >= 500 or error.status in (404, 408, 429) else "refused"
    if isinstance(error, ValueError):
        if str(error) in ("BRIDGE_NOT_CONFIGURED", "BRIDGE_CONFIG_PERMISSIONS"):
            return "disabled"
        return "channel" if str(error) in CHANNEL_CODES else "answered"
    return "network" if isinstance(error, (OSError, http.client.HTTPException)) else "answered"

# Local refusals that apply to every line alike, never to one message (R3-7, R3-9): a redirect, and the configuration
# checks call_backend makes from the profile home and the fixed intake route/key file before it reads the payload.
CHANNEL_CODES = frozenset({"BRIDGE_REDIRECT_DENIED", "PROFILE_SCOPE_MISMATCH", "BRIDGE_ROUTE_DENIED"})

def _channel_code(error):
    """The fixed code logged for a refused channel: INTAKE_AUTH_DENIED for a 401, else the error's own code."""
    if isinstance(error, BackendError) and error.status == 401:
        return "INTAKE_AUTH_DENIED"
    return safe_error(error)["error"]

def safe_error(error):
    code = str(error) if isinstance(error, ValueError) else "BRIDGE_UNAVAILABLE"
    if not re.fullmatch(r"[A-Z][A-Z0-9_]{1,80}", code):
        code = "BRIDGE_UNAVAILABLE"
    return {"ok": False, "error": code, "bridgeVersion": VERSION}

# ---- What a person is told (GIAO VIỆC 5 D) ----
# One sentence per refusal code: the cause and the next step, ending with the code so an operator can look it up. No sentence names a project, a business unit,
# a group or a person, and none carries anything the server sent: only the code and the fixed `reason` choose it.
REPLIES = {
    "BRIDGE_UNCONFIGURED": "Máy chủ AI OS chưa bật cầu nối cho bot. Báo người vận hành.",
    "IDENTITY_UNAVAILABLE": "Máy chủ AI OS chưa bật phần đăng nhập. Báo người vận hành.",
    "BRIDGE_AUTH_DENIED": "AI OS không nhận chữ ký của bot (cấu hình cầu nối hoặc đồng hồ máy chủ, không phải quyền của bạn). Báo người vận hành.",
    "BRIDGE_REPLAY": "AI OS coi yêu cầu này là gửi lại. Gõ lại lệnh một lần nữa.",
    "RATE_LIMITED": "Đã gửi quá nhiều yêu cầu trong thời gian ngắn. Đợi vài phút rồi thử lại.",
    "PAYLOAD_TOO_LARGE": "Nội dung gửi lên quá lớn. Gửi ngắn hơn.",
    "INVALID_INPUT": "AI OS không đọc được yêu cầu này. Kiểm lại cú pháp lệnh rồi gửi lại.",
    "INTERNAL_ERROR": "AI OS gặp lỗi nội bộ khi xử lý. Thử lại sau; nếu vẫn lỗi, báo người vận hành kèm giờ gửi.",
    "TELEGRAM_NOT_LINKED": "Tài khoản Telegram này chưa ghép với tài khoản AI OS. Đăng nhập AI OS, mở mục «Ghép tài khoản Telegram», tạo mã, rồi gửi /libetech_link <mã> trong tin nhắn riêng với bot.",
    "NO_PROJECT_ACCESS": "Tài khoản AI OS của bạn chưa được giao dự án và chưa có trong danh sách Team Tech. Nhờ người quản trị thêm bạn vào một dự án hoặc vào danh sách Team Tech.",
    "UNAUTHENTICATED": "Tài khoản AI OS đã ghép với Telegram này đang không hoạt động. Nhờ người quản trị kiểm tra tài khoản.",
    "PAIRING_INVALID": "Mã ghép đã hết hạn hoặc đã dùng. Tạo mã mới trong AI OS rồi gửi /libetech_link <mã> trong tin nhắn riêng.",
    "INVALID_PAIRING_CODE": "Mã ghép chưa đúng dạng (43 ký tự). Chép lại nguyên dòng lệnh từ AI OS.",
    "IDENTITY_CONFLICT": "Telegram này hoặc tài khoản AI OS này đã ghép ở chỗ khác. Gỡ liên kết cũ trong AI OS, hoặc nhờ người quản trị.",
    "PRIVATE_CHAT_REQUIRED": "Lệnh này chỉ dùng trong tin nhắn riêng với bot. Mở chat riêng rồi gửi lại.",
    "APPROVER_REQUIRED": "Tài khoản của bạn không phải người duyệt phiếu cấp tài khoản này. Nếu bạn cho là sai, nhờ người quản trị kiểm tra.",
    "APPROVAL_NOT_FOUND": "Không có phiếu duyệt này. Gõ /duyet để xem phiếu đang chờ bạn.",
    "APPROVERS_NOT_READY": "Phiếu chưa mở được vì chưa đủ người duyệt đã ghép Telegram. Nhờ các người duyệt ghép Telegram rồi thử lại.",
    "APPROVERS_CHANGED": "Danh sách người duyệt đã đổi nên phiếu cũ không còn dùng. Nhờ người đề xuất lập phiếu mới.",
    "APPROVAL_NOT_READY": "Phiếu chưa đủ số xác nhận còn hiệu lực. Chờ đủ xác nhận rồi áp.",
    "APPROVAL_CLOSED": "Phiếu này đã kết thúc hoặc hết hạn. Gõ /duyet để xem phiếu còn chờ.",
    "VOTE_LOCKED": "Lựa chọn của bạn cho phiếu này đã ghi và không đổi được. Gõ /duyet để xem phiếu còn lại.",
    "BRIDGE_UNAVAILABLE": "Bot chưa nhận được câu trả lời của AI OS (mất kết nối, quá thời gian chờ hoặc trả lời hỏng). Thử lại sau ít phút; nếu kéo dài, báo người vận hành.",
    "BRIDGE_RESPONSE_TOO_LARGE": "AI OS trả lời quá lớn nên bot không đọc được. Báo người vận hành.",
    "BRIDGE_REDIRECT_DENIED": "Địa chỉ AI OS của bot bị chuyển hướng nên bot dừng gửi. Báo người vận hành.",
    "BRIDGE_NOT_CONFIGURED": "Cầu nối của bot chưa được cấu hình trên máy chủ gateway. Báo người vận hành.",
    "BRIDGE_CONFIG_PERMISSIONS": "Tệp cấu hình cầu nối của bot sai quyền truy cập nên bot không dùng. Báo người vận hành.",
    "PROFILE_SCOPE_MISMATCH": "Bot này không chạy đúng hồ sơ được phép gọi AI OS. Dùng đúng bot AI OS; nếu đúng bot đó, báo người vận hành.",
    "BRIDGE_ROUTE_DENIED": "Bot bị chặn gọi đường này của AI OS. Báo người vận hành.",
    "USE_CODE_AND_FULL_SHA": "Cú pháp: /libetech_check <mã việc> <SHA đầy đủ 40 ký tự>.",
    "USE_APPROVAL_ID": "Gõ /duyet để chọn phiếu, hoặc gửi đúng mã phiếu sau lệnh.",
    "NO_ARGUMENTS_EXPECTED": "Lệnh này không nhận thêm chữ sau tên lệnh. Gõ lại chỉ tên lệnh.",
    "INVALID_REQUEST": "Mã việc hoặc SHA chưa đúng dạng. Mã việc gồm chữ hoa, số và gạch nối; SHA đủ 40 ký tự.",
    "BOUND_SESSION_REQUIRED": "Bot chưa nhận được phiên chat đã xác thực từ gateway. Gửi lại tin; nếu vẫn lỗi, báo người vận hành.",
    "BOUND_TELEGRAM_REQUIRED": "Bot không xác định được người gửi Telegram đã xác thực. Gửi lại trực tiếp từ tài khoản của bạn, không qua bot khác.",
    "CHAT_IDENTITY_MISMATCH": "Người gửi không khớp với loại cuộc trò chuyện. Gửi lại trực tiếp từ tài khoản của bạn.",
    "APPROVAL_INVALID": "Phiếu đọc về không đúng dạng nên bot không hỏi bạn. Báo người vận hành.",
    "APPROVAL_SCOPE_UNAVAILABLE": "Bot không đọc được đủ phạm vi quyền của phiếu nên không cho bấm. Duyệt trong AI OS hoặc báo người vận hành.",
    "APPROVAL_SCOPE_TOO_LONG": "Phiếu có quá nhiều quyền để hiện trong một thẻ. Duyệt trong AI OS.",
}
# SCOPE_DENIED has several causes; the server names the one that happened.
SCOPE_REPLIES = {
    "CHAT_SOURCE_INVALID": "AI OS không nhận cuộc trò chuyện này vì người gửi và chat không khớp. Gửi lại trực tiếp trong tin nhắn riêng với bot.",
    "NO_PROJECT_YET": "Bạn chưa thuộc dự án nào trên AI OS nên chưa đọc được hồ sơ. Nhờ người quản trị thêm bạn vào dự án.",
    "NOT_PROJECT_MEMBER": "Bạn không thuộc dự án gắn với nhóm này. Nhờ người quản trị thêm bạn vào dự án, hoặc hỏi trong tin nhắn riêng với bot về dự án của bạn.",
    "CHAT_NOT_MAPPED": "Nhóm này không gắn với dự án nào trên AI OS nên bot không đọc hồ sơ ở đây. Hỏi trong tin nhắn riêng với bot hoặc trong nhóm đã gắn dự án.",
    "RECORD_NOT_FOUND": "Không thấy hồ sơ đúng mã việc và SHA trong phạm vi bạn được đọc. Kiểm lại mã việc và SHA đầy đủ 40 ký tự.",
}
# A server without `reason` (0.9.2 and older): the status still separates "no such record" from the access causes.
SCOPE_BY_STATUS = {
    404: SCOPE_REPLIES["RECORD_NOT_FOUND"],
    403: "AI OS không cho đọc ở cuộc trò chuyện này: nhóm chưa gắn dự án, hoặc bạn không thuộc dự án của nhóm. Hỏi trong tin nhắn riêng với bot; nếu vẫn bị từ chối, nhờ người quản trị thêm bạn vào dự án.",
}
FALLBACK_REPLY = "AI OS từ chối yêu cầu và bot chưa có câu giải thích cho mã này. Báo người vận hành kèm mã."
RELAY_INSTRUCTION = "Gửi cho người dùng nguyên văn câu trong \"reply\". Không tự giải thích mã lỗi và không đoán nguyên nhân khác."

def reply_for(code, status=0, reason=None):
    if code == "SCOPE_DENIED":
        text = SCOPE_REPLIES.get(reason) or SCOPE_BY_STATUS.get(status) or SCOPE_BY_STATUS[403]
    else:
        text = REPLIES.get(code, FALLBACK_REPLY)
    return f"{text} (mã {code})"

def reply_to(error):
    """The sentence for a failure caught on a command or tool path; the code comes from safe_error, so free text never reaches it."""
    return reply_for(safe_error(error)["error"], getattr(error, "status", 0), getattr(error, "reason", None))

def read_request(params, context):
    if (not isinstance(params, dict) or set(params) != {"code", "source_sha"}
        or not isinstance(params["code"], str) or not re.fullmatch(r"[A-Z0-9-]{3,40}", params["code"])
        or not isinstance(params["source_sha"], str) or not re.fullmatch(r"[a-f0-9]{40}", params["source_sha"])):
        raise ValueError("INVALID_REQUEST")
    return {"operation": "reconciliation", "context": context, "code": params["code"], "sourceSha": params["source_sha"]}

# ---- Intake and delivery adapter (intake principal, `intake.json`) ----
# Hermes 0.22.5 caches Telegram media before pre_gateway_dispatch. MessageEvent carries media_urls/media_types and
# raw_message, not attachment/download_attachment. The latter shape remains supported for older synthetic callers.

def _now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")

def _iso(moment):
    return moment.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")

def _units(text):
    return len(text.encode("utf-16-le", "surrogatepass")) // 2

def _cut_units(text, limit):
    """Longest prefix within `limit` UTF-16 units (the unit the server's 4 096 limit counts), never splitting a character."""
    kept, used = [], 0
    for char in text:
        width = 2 if ord(char) > 0xFFFF else 1
        if used + width > limit:
            break
        kept.append(char)
        used += width
    return "".join(kept)

# An optional field the gateway handed over malformed: left out of the body and logged by name, never guessed.
_DROPPED = object()

def _optional_id(value):
    if value is None or value == "":
        return None
    if type(value) is int:
        value = str(value)
    return value if isinstance(value, str) and POSITIVE.fullmatch(value) else _DROPPED

def _optional_album(value):
    if value is None or value == "":
        return None
    if type(value) is int:
        value = str(value)
    return value if isinstance(value, str) and MEDIA_GROUP.fullmatch(value) else _DROPPED

def _parse_iso(value):
    """An aware ISO 8601 time, or None (naive, unreadable or not a string)."""
    if not isinstance(value, str) or len(value) > 40:
        return None
    try:
        moment = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
    except ValueError:
        return None
    return moment if moment.utcoffset() is not None else None

def _optional_stamp(value):
    """An aware datetime, epoch seconds (Telegram's `date`) or an aware ISO string, as the wire time. None when absent;
    _DROPPED when naive or unreadable, so a naive time is never read as UTC and never replaced by "now"."""
    if value is None or value == "":
        return None
    if isinstance(value, str):
        value = _parse_iso(value)
    try:
        if isinstance(value, datetime) and value.utcoffset() is not None:
            return _iso(value)
        if type(value) in (int, float) and value > 0:
            return _iso(datetime.fromtimestamp(value, timezone.utc))
    except (OverflowError, OSError, ValueError):
        pass
    return _DROPPED

def _own_command(text):
    words = text.split(None, 1)
    return bool(words) and OWN_COMMAND.fullmatch(words[0]) is not None

def _raw_addressed_to_bot(raw_message, context):
    """Use the original, placement-bound Telegram message after Hermes strips the @mention.

    Hermes dispatches a mentioned group message without copying its trigger decision to MessageEvent. The PTB
    message still carries the bot identity and Telegram entities. Never infer addressing from generated attribution
    text or from a mention of a different bot.
    """
    if raw_message is None or getattr(raw_message, "sender_chat", None) is not None:
        return False
    raw_chat = getattr(raw_message, "chat", None)
    raw_user = getattr(raw_message, "from_user", None)
    if (str(getattr(raw_chat, "id", "") or "") != context["chatId"]
            or str(getattr(raw_message, "message_id", "") or "") != context["messageId"]
            or str(getattr(raw_user, "id", "") or "") != context["telegramId"]
            or getattr(raw_user, "is_bot", False)):
        return False
    try:
        bot = raw_message.get_bot()
        bot_id = str(getattr(bot, "id", "") or "")
        username = str(getattr(bot, "username", "") or "").lstrip("@").lower()
    except (AttributeError, RuntimeError):
        return False
    if not bot_id:
        return False
    reply_user = getattr(getattr(raw_message, "reply_to_message", None), "from_user", None)
    if str(getattr(reply_user, "id", "") or "") == bot_id:
        return True
    for entities, parser_name in ((getattr(raw_message, "entities", None), "parse_entity"),
                                  (getattr(raw_message, "caption_entities", None), "parse_caption_entity")):
        parser = getattr(raw_message, parser_name, None)
        for entity in entities or ():
            kind = getattr(getattr(entity, "type", None), "value", getattr(entity, "type", None))
            if kind == "text_mention" and str(getattr(getattr(entity, "user", None), "id", "") or "") == bot_id:
                return True
            if kind in ("mention", "bot_command") and username and callable(parser):
                try:
                    span = str(parser(entity) or "").lower()
                except (ValueError, TypeError):
                    continue
                if span == "@" + username or (kind == "bot_command" and span.endswith("@" + username)):
                    return True
    return False


def intake_event(event, chats=None, pool_chats=frozenset(), pool_key=None):
    """Intake body built from the gateway's Telegram event; identity and placement never come from the text.
    None: not a person's message in a Telegram group of the libetech profile, a route the gateway rejected, a chat not
    in `chats` (the gateway-side allowlist from intake.json, which the hook always passes; the server's allowlist stays
    authoritative), no `chats` at all (None: fails closed, never permissive), one of this plugin's own commands, or an
    empty message without a file. In a pool chat (`pool_chats`, a subset of `chats`) only a message that calls the bot is taken, and its body carries no text, only the
    HMAC of the text (`pool_key`: the 32 key bytes, or a function that returns them; none: the message is not taken). Never raises for a malformed
    optional field: that field is dropped with INTAKE_FIELD_DROPPED in the log and the message is still recorded."""
    source = getattr(event, "source", None)
    if event is None or source is None or getattr(event, "internal", False) is True:
        return None
    if (getattr(source, "is_bot", False) or getattr(event, "is_bot", False)
            or getattr(source, "profile_route_rejected", False)):
        return None
    platform = getattr(source, "platform", None)
    values = {name: str(getattr(source, name, "") or "") for name in ("profile", "user_id", "chat_id", "chat_type")}
    values["message_id"] = str(getattr(source, "message_id", "") or getattr(event, "message_id", "") or "")
    values["platform"] = str(getattr(platform, "value", platform) or "")
    if values["chat_type"] not in ("group", "supergroup"):
        return None
    raw_message = getattr(event, "raw_message", None)
    recovered_sender = False
    if not values["user_id"] and raw_message is not None:
        # Hermes' shared group-context mode deliberately clears source.user_id before dispatch.
        # Recover only from the original Telegram object, with both placement IDs bound to source.
        raw_user = getattr(raw_message, "from_user", None)
        raw_chat = getattr(raw_message, "chat", None)
        if (raw_user is not None and getattr(raw_message, "sender_chat", None) is None
                and getattr(raw_user, "is_bot", False) is False
                and str(getattr(raw_chat, "id", "") or "") == values["chat_id"]
                and str(getattr(raw_message, "message_id", "") or "") == values["message_id"]):
            values["user_id"] = str(getattr(raw_user, "id", "") or "")
            recovered_sender = True
    try:
        context = dict(validated_context(values))
    except ValueError:
        return None
    # Before anything is downloaded, spooled or posted: only the chats this gateway may take. No list: none.
    if chats is None or context["chatId"] not in chats:
        return None
    # Shared-context mode also prepends an attribution line to event.text. Record the
    # Telegram message itself, not that generated line; never parse it for an actor ID.
    text = (getattr(raw_message, "text", None) or getattr(raw_message, "caption", None) or "") if recovered_sender else getattr(event, "text", "")
    text = text.encode("utf-8", "replace").decode("utf-8") if isinstance(text, str) else ""
    if _own_command(text):
        return None
    if not text.strip() and getattr(event, "attachment", None) is None and not getattr(event, "media_urls", None):
        return None
    dropped = []
    def optional(name, value):
        if value is _DROPPED:
            dropped.append(name)
            return None
        return value
    topic = optional("topicId", _optional_id(getattr(source, "thread_id", None)))
    reply = optional("replyToMessageId", _optional_id(getattr(event, "reply_to_message_id", None)))
    album = optional("mediaGroupId", _optional_album(
        getattr(event, "media_group_id", None) or getattr(raw_message, "media_group_id", None)))
    edited = optional("editedAt", _optional_stamp(
        getattr(event, "edited_at", None) or getattr(raw_message, "edit_date", None)))
    # observedAt is required by the intake schema, so an absent or unusable gateway time becomes the time seen here.
    observed = optional("observedAt", _optional_stamp(getattr(event, "timestamp", None))) or _now()
    for name in dropped:
        LOG.warning("libetech intake: %s %s", "INTAKE_FIELD_DROPPED", name)
    if album:
        context["mediaGroupId"] = album
    if topic:
        context["topicId"] = topic
    if reply:
        context["replyToMessageId"] = reply
    addressed = (text.lstrip().startswith("/") or _raw_addressed_to_bot(raw_message, context)
                 or getattr(event, "reply_expected", None) is True
                 or getattr(event, "reply_to_is_own_message", False) is True
                 or getattr(event, "mentions_bot", False) is True or getattr(event, "reply_to_bot", False) is True)
    forwarded = any(getattr(raw_message, name, None) is not None for name in (
        "forward_origin", "forward_date", "forward_from", "forward_from_chat"))
    if context["chatId"] in pool_chats:
        # A shared group: nothing of the message leaves the gateway but its pointers and the hash of the text (AGENTS.md, IBS HI). Not calling the bot: not taken at all.
        if not addressed:
            return None
        key = pool_key() if callable(pool_key) else pool_key
        if not isinstance(key, bytes) or len(key) != 32:
            return None
        return dict({"context": context, "observedAt": observed}, **({"editedAt": edited} if edited else {}), addressed=True, spooled=False,
                    forwarded=forwarded or getattr(event, "forwarded", False) is True, text="", textTruncated=False,
                    contentHash=hmac.new(key, text.encode(), hashlib.sha256).hexdigest(), traceId=str(uuid.uuid4()))
    payload = {"context": context, "observedAt": observed}
    if edited:
        payload["editedAt"] = edited
    payload.update(addressed=addressed, spooled=False,
                   forwarded=forwarded or getattr(event, "forwarded", False) is True,
                   text=text, textTruncated=False, contentHash=hashlib.sha256(text.encode()).hexdigest(),
                   traceId=str(uuid.uuid4()))
    return payload

def fit_event(payload):
    """Cut only the text until the signed body is at most MAX_EVENT_BYTES and the text at most 4 096 UTF-16 units.
    contentHash stays the hash of the full text, taken before any cut."""
    event = dict(payload)
    text = event.get("text", "")
    if not isinstance(text, str):
        raise ValueError("INTAKE_EVENT_INVALID")
    text = text.encode("utf-8", "replace").decode("utf-8")
    if not event.get("textTruncated") and text:
        # a body with no text (a pool message) keeps the keyed hash it was built with; the hash of nothing is no evidence of anything
        event["contentHash"] = hashlib.sha256(text.encode()).hexdigest()
    # PostgreSQL text refuses U+0000, so NUL is removed from the text that is SENT, after hashing: contentHash stays
    # the hash of the full original text (brief), so it is not the hash of the sent text when a NUL was removed.
    # Removing NUL alone does not set textTruncated.
    text = text.replace("\x00", "")
    full = {**event, "text": text, "textTruncated": bool(event.get("textTruncated"))}
    if _units(text) <= MAX_TEXT_UNITS and len(_encode(full)) <= MAX_EVENT_BYTES:
        return full
    text = _cut_units(text, MAX_TEXT_UNITS)
    def fits(count):
        return len(_encode({**event, "text": text[:count], "textTruncated": True})) <= MAX_EVENT_BYTES
    if not fits(0):
        raise ValueError("EVENT_TOO_LARGE")
    low, high = 0, len(text)
    while low < high:
        middle = (low + high + 1) // 2
        if fits(middle):
            low = middle
        else:
            high = middle - 1
    return {**event, "text": text[:low], "textTruncated": True}

def _runtime_dir(home):
    if Path(home).resolve() != EXPECTED_HOME:
        raise ValueError("PROFILE_SCOPE_MISMATCH")
    folder = Path(home) / "runtime/libetech-ai-os"
    if folder.is_symlink() or not folder.is_dir():
        raise ValueError("BRIDGE_NOT_CONFIGURED")
    return folder

def _open_private(path, flags):
    """Owner-only runtime file, never through a symlink; an existing file others can read is refused."""
    descriptor = os.open(path, flags | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0), 0o600)
    info = os.fstat(descriptor)
    if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) & 0o077:
        os.close(descriptor)
        raise ValueError("RUNTIME_FILE_PERMISSIONS")
    return descriptor

def _write_all(descriptor, data):
    view = memoryview(data)
    while view:
        view = view[os.write(descriptor, view):]

def _read_lines(path):
    """Non-empty lines. Split on "\\n" only: JSON keeps U+2028 and U+0085 unescaped, which splitlines() would cut."""
    try:
        descriptor = _open_private(path, os.O_RDONLY)
    except FileNotFoundError:
        return []
    with os.fdopen(descriptor, "rb") as handle:
        return [line for line in handle.read().decode("utf-8", "replace").split("\n") if line]

def _append_line(path, line):
    descriptor = _open_private(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT)
    try:
        _write_all(descriptor, line.encode() + b"\n")
        os.fsync(descriptor)
    finally:
        os.close(descriptor)

def _write_atomic(path, data):
    temporary = path.with_name(f".{path.name}.{secrets.token_hex(8)}.tmp")
    done = False
    try:
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0), 0o600)
        try:
            _write_all(descriptor, data)
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
        os.replace(temporary, path)
        done = True
    finally:
        if not done and os.path.lexists(temporary):
            os.unlink(temporary)

@contextmanager
def _locked(path):
    """Exclusive spool lock, never waited on for long: the hook runs in the gateway's dispatch path. Still held by
    another process after SPOOL_LOCK_SECONDS: SPOOL_BUSY (submit_event then dead-letters the caller's message, unlocked)."""
    descriptor = _open_private(path, os.O_RDWR | os.O_CREAT)
    try:
        deadline = time.monotonic() + SPOOL_LOCK_SECONDS
        while True:
            try:
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise ValueError("SPOOL_BUSY") from None
                time.sleep(0.05)
        yield
    finally:
        os.close(descriptor)

def _field(raw, name):
    return raw.get(name) if isinstance(raw, dict) else getattr(raw, name, None)

def _file_name(value):
    if not isinstance(value, str):
        return ""
    name = re.sub(r"[\x00-\x1f\x7f]", "", re.split(r"[\\/]", value)[-1])
    # Bidi overrides, zero-width and other format (Cf) characters can disguise a name such as "x\u202efdp.exe" (Sec M4).
    name = "".join(ch for ch in name if unicodedata.category(ch) != "Cf")
    return _cut_units(name, 200)

def store_attachment(home, raw, download):
    """Keep the bytes of an allowed file under its sha256; the backend only ever gets locator, hash, type and size.
    The file is never opened or parsed. Not stored: {'state': 'failed', 'reasonCode': ...}."""
    mime = _field(raw, "mime_type")
    mime = mime.strip().lower() if isinstance(mime, str) else ""
    declared = _field(raw, "file_size")
    declared = declared if type(declared) is int and declared >= 0 else None
    name = _file_name(_field(raw, "file_name"))
    def failed(reason, size=declared):
        result = {"state": "failed", "reasonCode": reason}
        if mime:
            result["mimeType"] = mime[:100]
        if size is not None:
            result["sizeBytes"] = size
        if name:
            result["fileName"] = name
        return result
    if mime not in ALLOWED_MIME:
        return failed("UNSUPPORTED_TYPE")
    if declared is not None and declared > MAX_ATTACHMENT_BYTES:
        return failed("TOO_LARGE")
    if not callable(download):
        return failed("DOWNLOAD_UNAVAILABLE")
    try:
        data = download()
    except Exception:  # the cause may name the chat or file; only the reason code leaves this function
        return failed("DOWNLOAD_UNAVAILABLE")
    if not isinstance(data, (bytes, bytearray)) or not data:
        return failed("DOWNLOAD_UNAVAILABLE")
    if len(data) > MAX_ATTACHMENT_BYTES:
        return failed("TOO_LARGE", len(data))
    digest = hashlib.sha256(data).hexdigest()
    try:
        folder = _runtime_dir(home) / "attachments"
        # exist_ok: two hooks may create it at once. Whoever created it, it must be an owner-only real folder.
        folder.mkdir(mode=0o700, exist_ok=True)
        info = os.lstat(folder)
        if not stat.S_ISDIR(info.st_mode) or stat.S_IMODE(info.st_mode) & 0o077:
            raise ValueError("STORE_UNAVAILABLE")
        _write_atomic(folder / digest, bytes(data))
    except (OSError, ValueError):
        return failed("STORE_UNAVAILABLE", len(data))
    result = {"state": "stored", "locator": "gw://libetech/attachments/" + digest, "sha256": digest,
              "mimeType": mime, "sizeBytes": len(data)}
    if name:
        result["fileName"] = name
    return result

def store_cached_media(home, event):
    """Copy one gateway-cached Telegram file into the plugin's durable store.

    The inbound path is a gateway-owned absolute cache path, never a path from Telegram text or a file name. Refuse
    symlinks, paths outside this profile's media caches, and files over the plugin's cap before opening any bytes.
    """
    urls, types = getattr(event, "media_urls", None), getattr(event, "media_types", None)
    if not isinstance(urls, list) or len(urls) != 1 or not isinstance(types, list) or len(types) != 1:
        return {"state": "failed", "reasonCode": "MULTIPLE_OR_INVALID_MEDIA"}
    if not isinstance(urls[0], str) or not isinstance(types[0], str):
        return {"state": "failed", "reasonCode": "INVALID_MEDIA"}
    try:
        path = Path(urls[0])
        if not path.is_absolute() or path.is_symlink():
            raise ValueError("CACHE_PATH_DENIED")
        roots = tuple(Path(home) / suffix for suffix in (
            "cache/images", "cache/audio", "cache/videos", "cache/documents",
            "image_cache", "audio_cache", "video_cache", "document_cache"))
        resolved = path.resolve(strict=True)
        # Compare with lexical cache roots: resolving a symlinked root would accidentally bless its outside target.
        if not any(resolved.is_relative_to(root.absolute()) for root in roots):
            raise ValueError("CACHE_PATH_DENIED")
        info = resolved.stat()
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("CACHE_PATH_DENIED")
        raw_message = getattr(event, "raw_message", None)
        document = getattr(raw_message, "document", None)
        file_name = getattr(document, "file_name", None) or path.name
        metadata = {"mime_type": types[0], "file_size": info.st_size, "file_name": file_name}
        def read():
            descriptor = os.open(resolved, os.O_RDONLY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0))
            try:
                current = os.fstat(descriptor)
                if not stat.S_ISREG(current.st_mode) or current.st_dev != info.st_dev or current.st_ino != info.st_ino:
                    raise ValueError("CACHE_CHANGED")
                with os.fdopen(descriptor, "rb", closefd=False) as stream:
                    return stream.read(MAX_ATTACHMENT_BYTES + 1)
            finally:
                os.close(descriptor)
        return store_attachment(home, metadata, read)
    except (OSError, ValueError):
        return {"state": "failed", "reasonCode": "CACHE_UNAVAILABLE"}

def _line(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))

def _dead_line(entry, reason):
    """One dead-letter line: the spool entry {"firstSpooledAt", "attempts", "event"} plus "deadAt" and "reason"."""
    return _line(dict(entry, deadAt=_now(), reason=reason))

def _dead_size(dead_path):
    """Current size of the dead-letter file; 0 when it does not exist yet."""
    try:
        return os.lstat(dead_path).st_size
    except FileNotFoundError:
        return 0

def _pointer_record(payload, error):
    """What a message that could not be built leaves in the dead-letter file (R3-8): its pointers only, never text, file
    name or bytes. `payload` is the intake body as far as it was built (its context is already validated and allowed).
    Cannot raise: a field that is not a plain id is left out."""
    record = {"pointerOnly": True}
    try:
        context = payload.get("context") if isinstance(payload, dict) else None
        for name in ("chatId", "messageId", "topicId"):
            value = context.get(name) if isinstance(context, dict) else None
            if isinstance(value, str) and re.fullmatch(r"-?[0-9]{1,21}", value):
                record[name] = value
    except Exception:  # a hostile mapping; the record keeps what it has
        pass
    try:
        name = type(error).__name__
        if isinstance(name, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", name):
            record["errorType"] = name
    except Exception:  # the class name is decoration; never needed
        pass
    return record

def _spool_entry(line):
    """(entry, first spooled time) of one spool line, or None when the line is not one."""
    try:
        entry = json.loads(line)
    except ValueError:
        return None
    if (not isinstance(entry, dict) or set(entry) != {"firstSpooledAt", "attempts", "event"}
            or type(entry["attempts"]) is not int or entry["attempts"] < 0 or not isinstance(entry["event"], dict)):
        return None
    spooled = _parse_iso(entry["firstSpooledAt"])
    return (entry, spooled) if spooled is not None else None

class Spool:
    """Events the backend could not take yet, oldest first, at most SPOOL_LIMIT, owner-only. One JSON line each:
    {"firstSpooledAt": ISO time, "attempts": retryable answers so far, "event": the intake body}.
    Lines that can never be delivered move to intake-dead.jsonl (owner-only) with a reason, never silently."""
    def __init__(self, home):
        self.home = home
        # Set by drain: True when it stopped with a line it did not settle (or never got to walk the spool).
        self.blocked = True

    def _paths(self):
        folder = _runtime_dir(self.home)
        return folder / "intake-spool.jsonl", folder / "intake-spool.lock", folder / "intake-dead.jsonl"

    def pending(self):
        return len(_read_lines(self._paths()[0]))

    def put(self, payload, *, attempts=0):
        path, lock, _ = self._paths()
        line = _line({"firstSpooledAt": _now(), "attempts": attempts, "event": payload})
        with _locked(lock):
            if len(_read_lines(path)) >= SPOOL_LIMIT:
                raise ValueError("SPOOL_FULL")
            _append_line(path, line)

    def drain(self, send, *, limit=None):
        """Replay oldest first with spooled=True, at most `limit` sends. Returns the number sent.
        No answer (network) or no usable key: stop, keep the line and its order, count nothing.
        Answered 404/408/429/5xx or INTAKE_RESPONSE_INVALID: count one attempt; at SPOOL_MAX_ATTEMPTS, or when spooled
        longer than SPOOL_MAX_AGE, the line moves to the dead-letter file (INTAKE_DEAD_LETTER) and the drain continues;
        otherwise it stays at the head with its new count. Channel refused (401): stop, keep the line and its order, count
        nothing, log INTAKE_AUTH_DENIED. Message refused (403, 409, 413, 422...): dead-lettered with its code, the drain
        continues. Sending twice after a crash is harmless: the backend keys events by chat and message id.
        A SPOOL_BUSY from the commit propagates; submit_event handles it (nothing consumed is lost: replay is keyed)."""
        self.blocked = True
        path, lock, dead_path = self._paths()
        lines = _read_lines(path)
        now = datetime.now(timezone.utc)
        sent = calls = start = index = 0
        dead, head = [], []
        committed = True
        dead_size = [_dead_size(dead_path)]
        def bury(value, reason):
            """False when the dead-letter file is full (R3-6): the line then stays in the spool and the drain stops."""
            line = _dead_line(value, reason)
            if dead_size[0] + len(line.encode()) + 1 > DEAD_LIMIT_BYTES:
                LOG.warning("libetech intake spool: %s", "INTAKE_DEAD_FULL")
                return False
            dead_size[0] += len(line.encode()) + 1
            dead.append(line)
            LOG.warning("libetech intake spool: %s %s", "INTAKE_DEAD_LETTER", reason)
            return True
        try:
            while index < len(lines):
                parsed = _spool_entry(lines[index])
                if parsed is None:
                    if not bury({"line": lines[index]}, "SPOOL_LINE_UNREADABLE"):
                        break
                    index += 1
                    continue
                if limit is not None and calls >= limit:
                    break
                entry, spooled_at = parsed
                calls += 1
                try:
                    send(dict(entry["event"], spooled=True))
                    sent += 1
                except Exception as error:
                    kind = _failure_kind(error)
                    if kind in ("network", "disabled"):
                        break
                    if kind == "channel":
                        LOG.warning("libetech intake spool: %s", _channel_code(error))
                        break
                    if kind == "refused":
                        if not bury(entry, safe_error(error)["error"]):
                            break
                    else:
                        entry["attempts"] += 1
                        if entry["attempts"] >= SPOOL_MAX_ATTEMPTS:
                            if not bury(entry, "INTAKE_RETRY_LIMIT"):
                                break
                        elif now - spooled_at > SPOOL_MAX_AGE:
                            if not bury(entry, "INTAKE_TOO_OLD"):
                                break
                        else:
                            head = [_line(entry)]
                            index += 1
                            break
                index += 1
                if index - start >= 50:
                    if not self._commit(path, lock, dead_path, lines[start:index], [], dead):
                        committed = False
                        break
                    start, dead = index, []
            else:
                self.blocked = False
        finally:
            if committed:
                self._commit(path, lock, dead_path, lines[start:index], head, dead)
        return sent

    def bury(self, payload, *, attempts, reason):
        """Append one message the spool could not take, or the backend refused, to the dead-letter file, WITHOUT the
        spool lock (R3-1): one os.write of the whole line on an O_APPEND descriptor, so it never interleaves with another
        writer's line. A short write or any error: INTAKE_LOST is logged (a disk failure); nothing is raised."""
        try:
            data = (_dead_line({"firstSpooledAt": _now(), "attempts": attempts, "event": payload}, reason) + "\n").encode()
            descriptor = _open_private(self._paths()[2], os.O_WRONLY | os.O_APPEND | os.O_CREAT)
            try:
                if os.fstat(descriptor).st_size + len(data) > DEAD_LIMIT_BYTES:
                    # R3-6: the file is full; nothing is written, and the message is reported lost, not raised.
                    LOG.warning("libetech intake: %s %s", "INTAKE_LOST", "DEAD_FULL")
                    return {"ok": False, "lost": True, "reason": "DEAD_FULL"}
                if os.write(descriptor, data) != len(data):
                    raise OSError("DEAD_LETTER_SHORT_WRITE")
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
        except Exception:  # the cause may carry a path; only the fixed code and the reason code are logged
            LOG.warning("libetech intake: %s %s", "INTAKE_LOST", reason)
            return {"ok": False, "lost": True, "reason": reason}
        LOG.warning("libetech intake: %s %s", "INTAKE_DEAD_LETTER", reason)
        return {"ok": False, "deadLettered": True, "reason": reason}

    @staticmethod
    def _commit(path, lock, dead_path, consumed, head, dead):
        """Replace the lines this drain settled by `head` (the head line with its new count, if any), after appending
        the dead ones. Nothing is written if another drain settled the same lines first.
        False (nothing written, INTAKE_DEAD_FULL logged) when the dead lines would take the dead-letter file past
        DEAD_LIMIT_BYTES (R3-6, re-checked under the lock): every consumed line stays in the spool; the sent ones are
        replayed under their key, the dead ones wait."""
        if not consumed:
            return True
        with _locked(lock):
            current = _read_lines(path)
            if current[:len(consumed)] != consumed:
                return True
            if dead:
                if _dead_size(dead_path) + sum(len(line.encode()) + 1 for line in dead) > DEAD_LIMIT_BYTES:
                    LOG.warning("libetech intake spool: %s", "INTAKE_DEAD_FULL")
                    return False
                _append_line(dead_path, "\n".join(dead))
            _write_atomic(path, "".join(line + "\n" for line in head + current[len(consumed):]).encode())
        return True

def _stored_ack(data):
    """True when the answer is the server's IntakeAck for a stored event: `persisted` is the JSON value true and
    `sourceEventId` a non-empty string."""
    return (isinstance(data, dict) and data.get("persisted") is True
            and isinstance(data.get("sourceEventId"), str) and bool(data["sourceEventId"]))

def submit_event(home, payload, spool, *, timeout=5, replays=None):
    """Post one fitted event on the intake key. Spooled events go first (at most `replays` of them), so the backend
    never sees a newer message before an older one; while any remain, the new message is spooled behind them.
    No message is ever deleted: it ends in the backend (a valid IntakeAck), the spool, or the dead-letter file; if even the
    dead-letter write fails, INTAKE_LOST is logged. Never raises.
    No answer: spooled. Answered 404/408/429/5xx: spooled with that answer counted. An answer that does not confirm
    storage (a 2xx without the IntakeAck, not JSON, or too large): INTAKE_RESPONSE_INVALID, spooled and counted the same.
    401 or a redirect (channel refused): spooled uncounted, its fixed code logged. An unexpected local error: spooled and
    counted like a 5xx. 403, 422 and other answered refusals: dead-lettered with the code. The spool cannot take it
    (SPOOL_BUSY, SPOOL_FULL, ...): dead-lettered with that reason; the dead-letter file full: INTAKE_LOST DEAD_FULL.
    Intake key file missing or unsafe: nothing is spooled, the code returned (unchanged)."""
    def post(event):
        # status: the answer's own where call_backend reports it, else 0 (not known here). It is never used to class
        # this failure: _failure_kind classes INTAKE_RESPONSE_INVALID by its code.
        status = 0
        try:
            data = call_backend(home, event, path=INTAKE_PATH, key_file="intake.json", timeout=timeout)
        except BackendError as error:
            if not 200 <= error.status < 300:
                raise
            data, status = None, error.status  # a 2xx that is not JSON, not a JSON object, or carries an error
        except KeyError:
            data = None  # a JSON object with neither "data" nor "error"
        except ValueError as error:
            if str(error) != "BRIDGE_RESPONSE_TOO_LARGE":
                raise
            data = None  # an answer over 64 KiB, never read
        if not _stored_ack(data):
            LOG.warning("libetech intake: %s", INTAKE_RESPONSE_INVALID)
            raise BackendError(INTAKE_RESPONSE_INVALID, status)
        return data
    def keep(attempts):
        try:
            spool.put(payload, attempts=attempts)
        except Exception as error:
            return spool.bury(payload, attempts=attempts, reason=safe_error(error)["error"])
        return {"ok": False, "spooled": True}
    try:
        if spool.pending():
            try:
                spool.drain(post, limit=replays)
                behind = spool.pending()
            except Exception as error:
                # SPOOL_BUSY (or a disk error) while the drain commits (R3-2): what it sent stays in the spool and is
                # replayed under its key; the new message goes first only if the drain walked the whole spool.
                LOG.warning("libetech intake spool: %s", safe_error(error)["error"])
                behind = spool.blocked
            if behind:
                return keep(0)
    except Exception as error:
        return spool.bury(payload, attempts=0, reason=safe_error(error)["error"])
    try:
        return {"ok": True, "data": post(payload)}
    except Exception as error:
        kind = _failure_kind(error)
        if kind == "disabled":
            return {"ok": False, "error": safe_error(error)["error"]}
        if kind == "refused":
            return spool.bury(payload, attempts=0, reason=safe_error(error)["error"])
        if kind == "channel":
            LOG.warning("libetech intake: %s", _channel_code(error))
        return keep(1 if kind == "answered" else 0)

def _pool_hash_key(home):
    """The gateway-local key of the pool hash: 32 random bytes, created by this plugin on first use in its own runtime folder (O_EXCL, owner-only), never logged,
    never sent. Losing it only makes the next edit of each message look like a revision. An unreadable or unsafe key file is an error, never a weaker key."""
    path = _runtime_dir(home) / "pool-hash.key"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags, 0o600)
    except FileExistsError:
        fd = None
    if fd is not None:
        try:
            os.write(fd, secrets.token_bytes(32))
        finally:
            os.close(fd)
    info = os.lstat(path)
    if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_size != 32:
        raise ValueError("POOL_KEY_UNSAFE")
    with open(path, "rb") as handle:
        return handle.read()

def _intake_config(home):
    """Runtime intake.json, read on every hook call so an operator can switch intake off without a restart.
    "hookEnabled" must be the JSON value true for the hook to do anything (absent: false). "chats" lists the group chat
    ids this gateway may take; it mirrors the server's intake.chats, which stays authoritative (absent: none).
    Missing or malformed: BRIDGE_NOT_CONFIGURED; unsafe mode: BRIDGE_CONFIG_PERMISSIONS; any other field or a wrong
    type: INTAKE_CONFIG_INVALID."""
    config = _read_private_json(_runtime_dir(home) / "intake.json")
    _key_of(config)
    enabled = config.get("hookEnabled", False)
    chats = config.get("chats", [])
    pool = config.get("poolChats", [])
    if (set(config) - INTAKE_CONFIG_FIELDS or type(enabled) is not bool or not isinstance(chats, list)
            or not all(isinstance(chat, str) and GROUP_CHAT.fullmatch(chat) for chat in chats)
            or not isinstance(pool, list) or not all(isinstance(chat, str) and GROUP_CHAT.fullmatch(chat) and chat not in chats for chat in pool)):
        raise ValueError("INTAKE_CONFIG_INVALID")
    return {"hookEnabled": enabled, "chats": frozenset(chats), "poolChats": frozenset(pool)}

def _intake_hook_enabled(home):
    """Registration only: an absent intake.json is the ordinary case and says nothing; a present one that cannot be
    used is logged by code."""
    if not os.path.lexists(Path(home) / "runtime/libetech-ai-os/intake.json"):
        return False
    try:
        return _intake_config(home)["hookEnabled"]
    except Exception as error:
        LOG.warning("libetech intake hook not registered: %s", safe_error(error)["error"])
        return False

def intake_hook(profile_home, /, *args, **kwargs):
    """Observe one gateway message. Always None: never blocks, rewrites or reroutes dispatch, never raises into the
    gateway, and logs fixed codes only (no text, chat id or name). `profile_home` is positional-only, so a gateway
    keyword named `home` (or anything else) cannot collide with it.
    Bounded work: intake.json first (missing or malformed: nothing else happens); a chat outside its "chats" stops
    before download, spool or POST; then at most HOOK_REPLAYS spooled events and one live POST, each with HOOK_TIMEOUT."""
    payload = None
    try:
        _flag_sibling_duplicate_if_detected(profile_home)
        config = _intake_config(profile_home)
        if not config["hookEnabled"]:
            return None
        event = kwargs["event"] if "event" in kwargs else (args[0] if args else None)
        payload = intake_event(event, chats=config["chats"] | config["poolChats"], pool_chats=config["poolChats"], pool_key=lambda: _pool_hash_key(profile_home))
        if payload is None:
            return None
        raw = getattr(event, "attachment", None)
        if payload["context"]["chatId"] in config["poolChats"]:
            pass  # a pool chat: no file is read, downloaded or recorded, not even its name
        elif getattr(event, "media_urls", None):
            payload["attachment"] = store_cached_media(profile_home, event)
        elif raw is not None:
            payload["attachment"] = store_attachment(profile_home, raw, getattr(event, "download_attachment", None))
        result = submit_event(profile_home, fit_event(payload), Spool(profile_home),
                              timeout=HOOK_TIMEOUT, replays=HOOK_REPLAYS)
        # A dead-lettered or lost message was already logged by Spool.bury with its fixed code.
        if result.get("spooled"):
            LOG.warning("libetech intake: %s", "INTAKE_SPOOLED")
        elif not result.get("ok") and "error" in result:
            LOG.warning("libetech intake: %s", result["error"])
    except Exception as error:
        LOG.warning("libetech intake: %s", safe_error(error)["error"])
        if payload is not None:
            # R3-8: the message was ours (allowed chat) but could not be built or submitted: keep its pointers only.
            try:
                Spool(profile_home).bury(_pointer_record(payload, error), attempts=0, reason="INTAKE_BUILD_FAILED")
            except Exception:  # bury never raises; this guard only keeps that promise towards the gateway
                LOG.warning("libetech intake: %s %s", "INTAKE_LOST", "INTAKE_BUILD_FAILED")
    return None

async def intake_hook_async(profile_home, /, *args, **kwargs):
    """Keep the gateway event loop free while waiting for the durable intake attempt to finish."""
    return await asyncio.to_thread(intake_hook, profile_home, *args, **kwargs)

TEMPLATES = {
    "intake.received": ("Đã ghi nhận, mã {ref}. PM sẽ xác nhận loại và dự án; đây chưa phải việc đã giao.", ("ref",)),
    "intake.recovered": ("Kết nối đã khôi phục. Tin lúc {observedAt} đã được ghi nhận, mã {ref}.", ("observedAt", "ref")),
    "intake.attachment_failed": ("Đã ghi nhận nội dung, mã {ref}, nhưng chưa lưu được tệp đính kèm. Vui lòng gửi lại tệp.", ("ref",)),
    "intake.pool_received": ("Đã nhận, mã {ref}. Chưa gán dự án. Đây chưa phải việc đã tạo.", ("ref",)),
    "account_approval.pending": ("Có phiếu Tech chờ anh/chị xác nhận. Gõ /duyet trong chat riêng này.", ()),
    # Reminders (GIAO VIỆC 5 F): the only messages that answer nothing. The server sends them only to groups the operator configured.
    "reminder.golive_status": ("Nhắc GO LIVE — {project}, ngày {date}.\nChưa gửi yêu cầu việc: {noRequest}.\n"
                               "Có việc đang mở chưa có bằng chứng: {noEvidence}.", ("project", "date", "noRequest", "noEvidence")),
    "reminder.bom_meeting": ("Nhắc họp BoM — {project}: ngày {date} lúc {time} (giờ Việt Nam). Nguồn giờ họp: {source}.",
                             ("project", "date", "time", "source")),
    "reminder.bom_meeting_question": ("Họp BoM — {project}: tin {source} báo đổi giờ nhưng chưa rõ áp cho buổi ngày {date} hay cho cả lịch định kỳ. "
                                      "Lịch này tạm ngừng nhắc đến khi một ghế BoM ghi lại trên web, mục «Lịch họp BoM».", ("project", "source", "date")),
}
# Why a file was not stored (the server's fixed list): one sentence each, with what to do. Anything else keeps the general sentence above.
ATTACHMENT_REPLIES = {
    "TOO_LARGE": "Đã ghi nhận nội dung, mã {ref}, nhưng chưa lưu được tệp đính kèm vì tệp lớn hơn 20 MB. Gửi tệp nhỏ hơn, tách tệp, hoặc gửi đường dẫn tới tệp.",
    "UNSUPPORTED_TYPE": "Đã ghi nhận nội dung, mã {ref}, nhưng chưa lưu được tệp đính kèm vì loại tệp này chưa được nhận. Bot nhận ảnh JPG, PNG, WebP; PDF; TXT; CSV; Word, Excel, PowerPoint (.docx, .xlsx, .pptx). Đổi sang một loại đó rồi gửi lại.",
    "DOWNLOAD_UNAVAILABLE": "Đã ghi nhận nội dung, mã {ref}, nhưng chưa lưu được tệp đính kèm vì bot không tải được tệp từ Telegram. Gửi lại tệp; nếu vẫn lỗi, gửi đường dẫn tới tệp.",
    "STORE_UNAVAILABLE": "Đã ghi nhận nội dung, mã {ref}, nhưng chưa lưu được tệp đính kèm vì máy chủ chưa lưu được tệp. Gửi lại sau ít phút; nếu vẫn lỗi, báo người vận hành kèm mã.",
}
TEMPLATE_PARAMS = {"ref": re.compile(r"IN-[0-9A-F]{8}\Z"),
                   "observedAt": re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?(?:Z|[+-]\d{2}:\d{2})\Z")}
PLACEHOLDER = re.compile(r"\{(\w+)\}")
REMINDER_DATE = re.compile(r"\d{4}-\d{2}-\d{2}\Z")
REMINDER_TIME = re.compile(r"(?:[01]\d|2[0-3]):[0-5]\d\Z")

def _plain_line(value, shortest, longest):
    """One line of names for a group message: no control, invisible or line-separator character, and nothing that mentions, runs a command or opens a placeholder."""
    return (isinstance(value, str) and shortest <= len(value) <= longest and not any(c in "@<>/\\{}" for c in value)
            and not any(unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp") for c in value))

def _reminder_value(template, name, value):
    """The text a reminder parameter puts in the message, or None when it does not have the expected shape."""
    if name == "project":
        return value if _plain_line(value, 1, 80) else None
    if name in ("noRequest", "noEvidence"):
        return (value or "không có") if _plain_line(value, 0, 900) else None
    if not isinstance(value, str):
        return None
    if name == "date":
        if not REMINDER_DATE.fullmatch(value):
            return None
        try:
            return datetime.strptime(value, "%Y-%m-%d").strftime("%d/%m/%Y")
        except ValueError:
            return None
    if name == "time":
        return value if REMINDER_TIME.fullmatch(value) else None
    if name == "source":
        # the meeting reminder may name the base schedule; the question always names the message that raised it
        if template == "reminder.bom_meeting":
            if value == "base":
                return "lịch gốc"
            return "tin " + value if TEMPLATE_PARAMS["ref"].fullmatch(value) else None
        return value if TEMPLATE_PARAMS["ref"].fullmatch(value) else None
    return None

_PM_ACTIONS = {
    "owner": "BoM đối chiếu người nhận và mốc mới, đổi người cần một ghế BoM dự án xác nhận",
    "blocked": "BoM gỡ vướng và hẹn mốc kiểm lại",
    "card": "Tìm đúng thẻ LBROS và gắn mã một lần",
    "technical": "Kiểm kỹ thuật phiên bản đã trình",
    "output": "Kiểm đầu ra đúng phiên bản đã đạt kỹ thuật",
    "authority": "Rà thẩm quyền và người kiểm độc lập",
    "evidence": "Đối chiếu bằng chứng cho việc nguồn báo xong",
    "classify": "Xác định nơi nghiệm thu trước khi chốt mốc",
    "late": "Báo phương án bù tiến độ và mốc mới cho BoM",
    "today": "Kiểm kết quả đến hạn hôm nay",
    "missing": "Chốt mốc tiếp theo hoặc lý do chưa có hạn với BoM",
    "follow": "Xem lại lý do chưa có hạn",
    "stale": "Đối chiếu bước tiếp theo với người thực hiện",
    "returned": "Bổ sung hồ sơ bị trả lại",
    "access": "BoM kiểm quyền dự án và liên kết Telegram",
}


_IDLE_GROUPS = (
    ("idleDays", "Chưa đổi phiên bản"),
    ("idleCard", "Chưa gắn thẻ LBROS"),
    ("idleReported", "Bảng báo xong, chưa nghiệm thu"),
)


def _pm_render(params):
    invalid = ValueError("TEMPLATE_PARAMS_INVALID")
    if (not isinstance(params, dict) or not all(isinstance(v, str) for v in params.values())
            or params.get("bu") not in ("LBRC", "XECA", "IBS HI")
            or set(params) - {"bu", "date", "stats", "idleDays", "idleCard", "idleReported", "watch", "more"} - set(_PM_ACTIONS)
            or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", params.get("date", ""))):
        raise invalid
    try:
        date = datetime.strptime(params["date"], "%Y-%m-%d").strftime("%d/%m/%Y")
    except ValueError:
        raise invalid from None
    lines = [f"AiTogether · {params['bu']} · {date}"]
    size = {"LBRC": 21, "XECA": 8, "IBS HI": 19}[params["bu"]]
    if "stats" in params:
        if not re.fullmatch(r"(?:[0-9]{1,2},){10}[0-9]{1,2}", params["stats"]):
            raise invalid
        stats = list(map(int, params["stats"].split(",")))
        if stats[0] != size or max(stats) > size:
            raise invalid
        total, done, late, today, missing, cards, blocked, evidence, review, linked, stale = stats
        lines += [f"BoM · {total} việc · {done} đủ hai chữ ký · {linked} theo LBROS.",
                  f"{late} quá hạn · {today} đến hạn hôm nay · {blocked} vướng · {stale} lâu chưa cập nhật theo mốc 5 ngày làm việc.",
                  f"{missing} thiếu hạn · {cards} chờ mã thẻ. Các nhóm có thể trùng nhau.",
                  f"{evidence} cần bằng chứng · {review} chờ ký."]
    seen = set()
    for action, label in _PM_ACTIONS.items():
        if action not in params:
            continue
        if not re.fullmatch(r"[1-9][0-9]{0,3}(?:,[1-9][0-9]{0,3}){0,20}", params[action]):
            raise invalid
        ids = params[action].split(",")
        if seen.intersection(ids) or len(ids) != len(set(ids)):
            raise invalid
        seen.update(ids)
        lines.append(f"• STT {', '.join(ids)} · {label}.")
    idle_seen = set()
    for key, label in _IDLE_GROUPS:
        if key not in params:
            continue
        if "stats" not in params:
            raise invalid
        ages = params[key].split(",")
        if not all(re.fullmatch(r"[1-9]\d{0,3}=[1-9]\d{0,6}", x, re.ASCII) for x in ages):
            raise invalid
        stts = [x.split("=")[0] for x in ages]
        if len(stts) != len(set(stts)) or idle_seen.intersection(stts):
            raise invalid
        idle_seen.update(stts)
        if len(idle_seen) > size:
            raise invalid
        lines.append(f"{label} · STT " + ", ".join(x.replace("=", " · ") + " ngày" for x in ages))
    if "watch" in params:
        entries = params["watch"].split(",")
        if len(entries) > 24:
            raise invalid
        grouped = {"W": [], "R": []}
        known = set()
        for entry in entries:
            if not re.fullmatch(r"[1-9]\d{0,3}:[A-Z][A-Z0-9]{1,9}:[A-Z]{2,8}-\d{1,6}:[WR]:[LTF]:\d{1,7}:[WARM]", entry, re.ASCII):
                raise invalid
            project, source, code, side, due, idle, reason = entry.split(":")
            key = (project, source, code)
            if (key in known or (side == "R" and reason not in ("R", "M")) or
                    (side == "W" and reason == "R") or ("stats" not in params and reason != "W")):
                raise invalid
            known.add(key)
            timing = {"L": "quá hẹn", "T": "hôm nay", "F": "chưa đến hẹn"}[due]
            age = f" · đứng {int(idle)} ngày" if int(idle) else ""
            flag = {"W": "", "R": "", "M": " · đối chiếu người làm", "A": " · điều phối nhận thay"}[reason]
            grouped[side].append(f"• {source}/{code} · {timing}{age}{flag}")
        for side, label in (("W", "Chờ người làm"), ("R", "Chờ bên giao trả lời")):
            if grouped[side]:
                lines.extend([label, *grouped[side]])
    if "more" in params:
        if "watch" not in params or not re.fullmatch(r"[1-9][0-9]{0,6}", params["more"]):
            raise invalid
        lines.append(f"Còn {params['more']} mã khác. Xem tại AiTogether.")
    if len(seen) > size or (not seen and "stats" not in params and "watch" not in params):
        raise invalid
    bom = {"stats", "technical", "output", "card"}
    origin = os.environ.get("LIBETECH_PM_WEB_ORIGIN", "")
    if origin and not re.fullmatch(r"https://[a-zA-Z0-9.-]+(?::[0-9]{1,5})?", origin):
        raise invalid
    lines.append("Việc nội bộ ghi một lần tại AiTogether. Việc BU chỉ cập nhật trên LBROS.")
    if origin:
        lines.append(origin + "/" + ("bom/progress" if bom.intersection(params) else ""))
    return "\n".join(lines)


def render(template, params):
    """Fixed text per template; parameters are references, times, dates and (for reminders) a project name and name lists, each checked by shape. A failed
    attachment picks its sentence by the fixed `attachmentReason`. Other params are ignored."""
    if template == "pm.digest":
        return _pm_render(params)
    if not isinstance(template, str) or template not in TEMPLATES:
        raise ValueError("TEMPLATE_UNKNOWN")
    text, names = TEMPLATES[template]
    if not isinstance(params, dict):
        raise ValueError("TEMPLATE_PARAMS_INVALID")
    if template == "intake.attachment_failed":
        reason = params.get("attachmentReason")
        if isinstance(reason, str):
            text = ATTACHMENT_REPLIES.get(reason, text)
    values = {}
    for name in names:
        value = params.get(name)
        if template.startswith("reminder."):
            value = _reminder_value(template, name, value)
        elif not isinstance(value, str) or not TEMPLATE_PARAMS[name].fullmatch(value):
            value = None
        if value is None:
            raise ValueError("TEMPLATE_PARAMS_INVALID")
        values[name] = value
    # one pass: a value is never read again as a placeholder
    return PLACEHOLDER.sub(lambda match: values.get(match.group(1), match.group(0)), text)

class SendRejected(Exception):
    """Raised by a send adapter when Telegram refuses for good: bot blocked, removed from the chat, chat not found."""
    def __init__(self, code="SEND_REJECTED"):
        super().__init__(code)
        self.code = code if isinstance(code, str) and CODE.fullmatch(code) else "SEND_REJECTED"

class SendNotAttempted(Exception):
    """Raised by a send adapter when the connection failed before the request left the gateway."""

def _send_failure(error):
    """Outcome and fixed code of a failed send. Anything not known to be unsent is uncertain: reconcile, never resend."""
    if isinstance(error, SendRejected):
        return "failed_permanent", error.code
    if isinstance(error, PermissionError):
        return "failed_permanent", "SEND_FORBIDDEN"
    if isinstance(error, (SendNotAttempted, ConnectionRefusedError)):
        return "failed_retryable", "SEND_UNREACHABLE"
    if isinstance(error, TimeoutError):
        return "uncertain", "SEND_TIMEOUT"
    return "uncertain", "SEND_UNKNOWN"

class _JournalView:
    STATES = ("sending", "sent", "failed", "receipt", "reported", "rejected")
    PHASES = ("send", "reconcile")

    def __init__(self, lines):
        self.damaged = False
        self.attempts = {}
        self.order = []
        for line in lines:
            try:
                entry = json.loads(line)
            except ValueError:
                entry = None
            if self._valid(entry):
                self.add(entry)
            else:
                self.damaged = True

    @classmethod
    def _valid(cls, entry):
        if (not isinstance(entry, dict) or entry.get("state") not in cls.STATES
                or not isinstance(entry.get("outboxId"), str) or not UUID.fullmatch(entry["outboxId"])
                or type(entry.get("attemptNo")) is not int or entry["attemptNo"] < 1):
            return False
        state = entry["state"]
        if state == "sending":
            return isinstance(entry.get("leaseToken"), str) and bool(UUID.fullmatch(entry["leaseToken"]))
        if state == "sent":
            return isinstance(entry.get("telegramMessageId"), str) and bool(POSITIVE.fullmatch(entry["telegramMessageId"]))
        if state == "receipt":
            return entry.get("phase") in cls.PHASES and isinstance(entry.get("receipt"), dict)
        if state in ("reported", "rejected"):
            return entry.get("phase") in cls.PHASES
        return True

    def add(self, entry):
        key = (entry["outboxId"], entry["attemptNo"])
        record = self.attempts.setdefault(key, {"sending": None, "sent": None, "receipts": {}, "closed": {}})
        state = entry["state"]
        if state in ("sending", "sent"):
            record[state] = record[state] or entry
        elif state == "receipt" and entry["phase"] not in record["receipts"]:
            record["receipts"][entry["phase"]] = entry["receipt"]
            self.order.append((key, entry["phase"]))
        elif state in ("reported", "rejected"):
            record["closed"].setdefault(entry["phase"], (state, entry.get("code")))

    def attempt(self, outbox_id, attempt_no):
        return self.attempts.get((outbox_id, attempt_no))

    def pending(self):
        """Receipts journaled but neither accepted nor refused by the backend, in journal order."""
        return [self.attempts[key]["receipts"][phase] for key, phase in self.order
                if phase not in self.attempts[key]["closed"]]

class SendJournal:
    """Append-only, owner-only record of what this gateway did with each delivery attempt. 'sending' is on disk
    before Telegram is called and 'sent' with the message id right after, so a reconcile request is answered from
    this record and never guessed. No chat id, text or exception message is written here."""
    def __init__(self, home):
        self.home = home
        self._view = None

    def _path(self):
        return _runtime_dir(self.home) / "send-journal.jsonl"

    def _append(self, entry):
        entry = {**entry, "at": _now()}
        try:
            _append_line(self._path(), json.dumps(entry, ensure_ascii=False, separators=(",", ":")))
        except (OSError, ValueError) as error:
            raise ValueError("JOURNAL_UNAVAILABLE") from error
        if self._view is not None:
            self._view.add(entry)

    def view(self, refresh=False):
        if self._view is None or refresh:
            try:
                self._view = _JournalView(_read_lines(self._path()))
            except (OSError, ValueError) as error:
                raise ValueError("JOURNAL_UNAVAILABLE") from error
        return self._view

    def sending(self, outbox_id, attempt_no, lease_token):
        self._append({"state": "sending", "outboxId": outbox_id, "attemptNo": attempt_no, "leaseToken": lease_token})

    def sent(self, outbox_id, attempt_no, message_id):
        self._append({"state": "sent", "outboxId": outbox_id, "attemptNo": attempt_no, "telegramMessageId": str(message_id)})

    def failed(self, outbox_id, attempt_no, outcome, error_code):
        self._append({"state": "failed", "outboxId": outbox_id, "attemptNo": attempt_no, "outcome": outcome, "errorCode": error_code})

    def queued(self, receipt):
        self._append({"state": "receipt", "outboxId": receipt["outboxId"], "attemptNo": receipt["attemptNo"],
                      "phase": receipt["phase"], "receipt": dict(receipt)})

    def reported(self, receipt):
        self._append({"state": "reported", "outboxId": receipt["outboxId"], "attemptNo": receipt["attemptNo"], "phase": receipt["phase"]})

    def rejected(self, receipt, code):
        self._append({"state": "rejected", "outboxId": receipt["outboxId"], "attemptNo": receipt["attemptNo"],
                      "phase": receipt["phase"], "code": code if isinstance(code, str) and CODE.fullmatch(code) else "RECEIPT_REJECTED"})

def _attempt_key(item):
    if not isinstance(item, dict):
        return None
    outbox_id, attempt_no = item.get("outboxId"), item.get("attemptNo")
    if not isinstance(outbox_id, str) or not UUID.fullmatch(outbox_id) or type(attempt_no) is not int or attempt_no < 1:
        return None
    return outbox_id, attempt_no

def _delivery_target(item):
    audience, chat = item.get("audience"), item.get("chatId")
    topic, reply = item.get("topicId", ""), item.get("replyToMessageId")
    envelope = item.get("envelope")
    payload = envelope.get("payload") if isinstance(envelope, dict) else None
    if (audience not in ("group", "dm") or not isinstance(chat, str)
            or not (GROUP_CHAT if audience == "group" else POSITIVE).fullmatch(chat)
            or not isinstance(topic, str) or (topic and not POSITIVE.fullmatch(topic))
            or not (reply is None or (isinstance(reply, str) and POSITIVE.fullmatch(reply)))
            or (audience == "dm" and (topic or reply is not None)) or not isinstance(payload, dict)):
        raise ValueError("DELIVERY_INVALID")
    return chat, topic or None, reply, payload.get("template"), payload.get("params")

def _deliver(item, send, journal, summary, allowed, reminder_chats=frozenset()):
    """`allowed`: the group chat ids of intake.json "chats" and "poolChats". A group target outside it is refused before anything is
    journaled or sent (Security M5: the target comes from the backend; this is defence in depth). DM targets are the
    linked private chats the backend checks, not group chats, so the list does not apply to them. A reminder (a message
    that answers nothing) goes only to a group of "chats": never to a shared group or a private chat."""
    key = _attempt_key(item)
    lease = item.get("leaseToken") if key else None
    if key is None or not isinstance(lease, str) or not UUID.fullmatch(lease):
        summary["skipped"] += 1  # cannot be named in a receipt; its lease expires and the backend asks to reconcile
        return None
    outbox_id, attempt_no = key
    def receipt(outcome, **extra):
        made = {"outboxId": outbox_id, "attemptNo": attempt_no, "leaseToken": lease, "phase": "send",
                "outcome": outcome, **extra, "reportedAt": _now()}
        journal.queued(made)
        return made
    seen = journal.view().attempt(outbox_id, attempt_no)
    if seen and seen["sent"]:  # already on Telegram for this attempt: never a second time
        summary["delivered"] += 1
        return receipt("delivered", telegramMessageId=seen["sent"]["telegramMessageId"])
    if seen and seen["sending"]:
        summary["uncertain"] += 1
        return receipt("uncertain", errorCode="SEND_STATE_UNKNOWN")
    try:
        chat_id, topic_id, reply_to, template, params = _delivery_target(item)
        if item.get("audience") == "group" and chat_id not in allowed:
            raise ValueError("TARGET_NOT_ALLOWED")
        if isinstance(template, str) and template.startswith("reminder.") and (item.get("audience") != "group" or chat_id not in reminder_chats):
            raise ValueError("TARGET_NOT_ALLOWED")
        if template == "pm.digest" and item.get("audience") != "dm":
            raise ValueError("TARGET_NOT_ALLOWED")
        text = render(template, params)
    except ValueError as error:
        summary["failed"] += 1
        return receipt("failed_permanent", errorCode=safe_error(error)["error"])
    journal.sending(outbox_id, attempt_no, lease)
    try:
        message_id = send(chat_id, topic_id, reply_to, text)
    except Exception as error:
        outcome, code = _send_failure(error)
        journal.failed(outbox_id, attempt_no, outcome, code)
        summary["uncertain" if outcome == "uncertain" else "failed"] += 1
        return receipt(outcome, errorCode=code)
    message_id = str(message_id) if type(message_id) in (int, str) else ""
    if not POSITIVE.fullmatch(message_id):
        journal.failed(outbox_id, attempt_no, "uncertain", "SEND_NO_MESSAGE_ID")
        summary["uncertain"] += 1
        return receipt("uncertain", errorCode="SEND_NO_MESSAGE_ID")
    journal.sent(outbox_id, attempt_no, message_id)
    summary["delivered"] += 1
    return receipt("delivered", telegramMessageId=message_id)

def _reconcile(item, journal, summary):
    """Answer an uncertain attempt from the journal only: 'sent' → delivered; 'sending' without 'sent' → no answer
    (left for a person); no line at all → not_sent. A damaged journal never answers not_sent."""
    key = _attempt_key(item)
    if key is None:
        summary["skipped"] += 1
        return None
    view = journal.view()
    seen = view.attempt(*key)
    if seen and ("reconcile" in seen["closed"] or "reconcile" in seen["receipts"]):
        summary["skipped"] += 1  # already answered, refused, or waiting to be resubmitted: never twice
        return None
    sending = seen["sending"] if seen else None
    if seen and seen["sent"]:
        outcome, extra = "delivered", {"telegramMessageId": seen["sent"]["telegramMessageId"]}
        lease = sending["leaseToken"] if sending else NIL_LEASE
    elif sending or view.damaged:
        summary["held"] += 1
        return None
    else:
        outcome, extra, lease = "not_sent", {}, NIL_LEASE
    made = {"outboxId": key[0], "attemptNo": key[1], "leaseToken": lease, "phase": "reconcile",
            "outcome": outcome, **extra, "reportedAt": _now()}
    journal.queued(made)
    summary["reconciled"] += 1
    return made

def _receipt_batches(receipts):
    """At most MAX_RECEIPTS per batch, within MAX_RECEIPT_BYTES, and one receipt per (outboxId, attemptNo): the
    backend names a refusal by that pair only."""
    batches, current, keys = [], [], set()
    for receipt in receipts:
        key = (receipt["outboxId"], receipt["attemptNo"])
        if current and (len(current) >= MAX_RECEIPTS or key in keys
                        or len(_encode({"receipts": current + [receipt]})) > MAX_RECEIPT_BYTES):
            batches.append(current)
            current, keys = [], set()
        current.append(receipt)
        keys.add(key)
    if current:
        batches.append(current)
    return batches

def _refusals(answer, batch):
    """The refusals of a 2xx answer by (outboxId, attemptNo), or None when the answer does not account for the batch exactly:
    `accepted` and `replayed` are non-negative integers (not bool), every refusal names a distinct receipt of the batch, and
    accepted + replayed + refusals equals the batch size (Codex P1: an answer that settles nothing must not close anything)."""
    if not isinstance(answer, dict) or not isinstance(answer.get("rejected"), list):
        return None
    counts = (answer.get("accepted"), answer.get("replayed"))
    if any(type(count) is not int or count < 0 for count in counts):
        return None
    keys = {(receipt["outboxId"], receipt["attemptNo"]) for receipt in batch}
    refused = {}
    for item in answer["rejected"]:
        key = _attempt_key(item)
        if key is None or key not in keys or key in refused:
            return None
        code = item.get("code")
        refused[key] = code if isinstance(code, str) and CODE.fullmatch(code) else "RECEIPT_REJECTED"
    if sum(counts) + len(refused) != len(batch):
        return None
    return refused

def _process_start_time():
    """Return Linux /proc/self/stat field 22 (clock ticks since boot) for PID-reuse verification, or None."""
    try:
        raw = Path("/proc/self/stat").read_text(encoding="utf-8")
        after_comm = raw.rsplit(")", 1)[1].split()
        value = int(after_comm[19])
        return value if value >= 0 else None
    except (FileNotFoundError, IndexError, PermissionError, ValueError, OSError):
        return None

def _load_existing_runtime_profiles(path):
    if path.is_symlink():
        raise ValueError("RUNTIME_FILE_PERMISSIONS")
    try:
        descriptor = _open_private(path, os.O_RDONLY)
    except FileNotFoundError:
        return []
    with os.fdopen(descriptor, "rb") as handle:
        raw = handle.read(65537)
    if len(raw) > 65536:
        return []
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return []
    profiles = parsed.get("profiles") if isinstance(parsed, dict) else None
    return [item for item in profiles if isinstance(item, dict)] if isinstance(profiles, list) else []

def _detect_sibling_bridge_modules():
    """Scan sys.modules for any OTHER loaded module representing another copy of this bridge plugin.

    Matches modules with PLUGIN_NAME == "libetech-ai-os-bridge" or bridge route markers (PULL_PATH +
    INTAKE_PATH + callable register) from a different resolved source file. Never raises.
    """
    current_file = None
    try:
        current_file = str(Path(__file__).resolve())
    except Exception:
        current_file = None
    siblings = []
    seen_ids = set()
    for mod in list(sys.modules.values()):
        if mod is None or id(mod) in seen_ids:
            continue
        seen_ids.add(id(mod))
        try:
            mod_dict = getattr(mod, "__dict__", None)
            if not isinstance(mod_dict, dict) or mod_dict is globals():
                continue
            is_bridge = (
                mod_dict.get("PLUGIN_NAME") == PLUGIN_NAME
                or (
                    mod_dict.get("PULL_PATH") == PULL_PATH
                    and mod_dict.get("INTAKE_PATH") == INTAKE_PATH
                    and callable(mod_dict.get("register"))
                )
            )
            if not is_bridge:
                continue
            mod_file = mod_dict.get("__file__")
            resolved_mod_file = str(Path(mod_file).resolve()) if isinstance(mod_file, str) and mod_file else None
            if current_file and resolved_mod_file and resolved_mod_file == current_file:
                continue
            raw_ver = mod_dict.get("VERSION")
            siblings.append({
                "version": raw_ver if isinstance(raw_ver, str) and re.fullmatch(r"[0-9A-Za-z._-]{1,32}", raw_ver) else None,
                "path": str(Path(resolved_mod_file).parent)[:240] if resolved_mod_file else None,
            })
        except Exception:
            continue
    return siblings

def _flag_sibling_duplicate_if_detected(home):
    """Best-effort runtime check on handler/hook invocation: if a sibling bridge module is loaded in
    sys.modules (e.g., an older copy loaded after 0.3.7 in the same gateway PID), record duplicateDetected=True.
    Zero disk I/O when clean; never raises."""
    try:
        if Path(home).resolve() != EXPECTED_HOME:
            return
        if not _detect_sibling_bridge_modules():
            return
        _record_plugin_runtime_receipt(home)
    except Exception:
        pass

def _gateway_main_pid():
    """Only the user manager can identify the current gateway across restarts.

    Cron/probe processes can inherit the profile, environment and service cgroup.
    Do not infer ownership from those, from argv, or from the previous receipt.
    """
    runtime = f"/run/user/{os.getuid()}"
    try:
        result = subprocess.run(
            ["/usr/bin/systemctl", "--user", "--no-pager", "show",
             "hermes-gateway.service", "--property=MainPID", "--value"],
            env={"XDG_RUNTIME_DIR": runtime, "DBUS_SESSION_BUS_ADDRESS": f"unix:path={runtime}/bus",
                 "LC_ALL": "C"},
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=1.0, check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if not re.fullmatch(rb"[1-9][0-9]{0,9}\n?", result.stdout):
        return None
    pid = int(result.stdout)
    return pid if 1 < pid <= 2**31 - 1 else None


def _record_plugin_runtime_receipt(home, *, loaded_path=None, version=None):
    """Write atomic 0600 runtime/libetech-ai-os/plugin-runtime.json during register(ctx).

    Bound to the live gateway PID (and Linux /proc/self/stat start_time when available). If two copies
    of this plugin (different version or path, or a sibling bridge module detected in sys.modules) exist
    inside the same gateway PID (27/11 incident), all entries remain with `duplicateDetected: True`.
    """
    pid = os.getpid()
    owner = _gateway_main_pid()
    if owner is None:
        raise ValueError("GATEWAY_IDENTITY_UNVERIFIED")
    if owner != pid:
        return  # A cron worker must not even touch the receipt lock.
    folder = _runtime_dir(home)
    target = folder / PLUGIN_RUNTIME_FILE
    if target.is_symlink():
        raise ValueError("RUNTIME_FILE_PERMISSIONS")
    now_iso = _now()
    start_time = _process_start_time()
    siblings = _detect_sibling_bridge_modules()
    resolved_path = str(loaded_path if loaded_path is not None else Path(__file__).resolve().parent)[:240]
    loaded_version = str(version if version is not None else VERSION)
    entry = {
        "profile": PROFILE_NAME,
        "pluginName": PLUGIN_NAME,
        "loadedVersion": loaded_version,
        "loadedPath": resolved_path,
        "verificationMethod": "runtime_receipt",
        "duplicateDetected": bool(siblings),
        "observedAt": now_iso,
        "gatewayPid": pid,
    }
    if start_time is not None:
        entry["gatewayStartTime"] = start_time

    with _locked(folder / PLUGIN_RUNTIME_LOCK):
        # A late registration from the previous gateway must not replace its successor.
        if _gateway_main_pid() != pid:
            raise ValueError("GATEWAY_IDENTITY_UNVERIFIED")
        if target.is_symlink():
            raise ValueError("RUNTIME_FILE_PERMISSIONS")
        existing = _load_existing_runtime_profiles(target)
        kept = []
        replaced = False
        for item in existing:
            if item.get("profile") != PROFILE_NAME or item.get("pluginName") != PLUGIN_NAME:
                kept.append(item)
                continue
            # Drop stale receipts from previous gateway PIDs (or recycled PIDs with a different start_time).
            if item.get("gatewayPid") != pid:
                continue
            if start_time is not None and item.get("gatewayStartTime") not in (None, start_time):
                continue
            if item.get("loadedVersion") == loaded_version and item.get("loadedPath") == resolved_path:
                kept.append(entry)
                replaced = True
            else:
                kept.append(dict(item))
        if not replaced:
            kept.append(entry)
        for sib in siblings:
            if not any(
                item.get("profile") == PROFILE_NAME
                and item.get("pluginName") == PLUGIN_NAME
                and item.get("loadedVersion") == sib["version"]
                and item.get("loadedPath") == sib["path"]
                for item in kept
            ):
                sib_entry = {
                    "profile": PROFILE_NAME,
                    "pluginName": PLUGIN_NAME,
                    "loadedVersion": sib["version"],
                    "loadedPath": sib["path"],
                    "verificationMethod": "runtime_receipt",
                    "duplicateDetected": True,
                    "observedAt": now_iso,
                    "gatewayPid": pid,
                }
                if start_time is not None:
                    sib_entry["gatewayStartTime"] = start_time
                kept.append(sib_entry)
        same_plugin = [
            i for i, item in enumerate(kept)
            if item.get("profile") == PROFILE_NAME and item.get("pluginName") == PLUGIN_NAME
        ]
        if len(same_plugin) > 1 or siblings:
            for i in same_plugin:
                kept[i] = {**kept[i], "duplicateDetected": True}
        _write_atomic(target, _encode({"observedAt": now_iso, "profiles": kept[:50]}))

def _parse_outbox_counts(raw):
    if not isinstance(raw, dict):
        return None
    counts = {}
    for key in ("pending", "uncertain", "dead"):
        value = raw.get(key)
        if type(value) is not int or value < 0 or value > 1_000_000:
            return None
        counts[key] = value
    return counts

def _write_outbox_status(home, counts):
    """Write atomic 0600 runtime/libetech-ai-os/outbox-status.json matching outboxStatusFileSchema."""
    folder = _runtime_dir(home)
    target = folder / OUTBOX_STATUS_FILE
    if target.is_symlink():
        raise ValueError("RUNTIME_FILE_PERMISSIONS")
    payload = {
        "observedAt": _now(),
        "pendingCount": counts["pending"],
        "uncertainCount": counts["uncertain"],
        "deadCount": counts["dead"],
    }
    _write_atomic(target, _encode(payload))

def _report_batch(home, journal, batch, summary, report_state=None):
    """True when every receipt of the batch is settled (accepted or refused for good); False leaves them pending."""
    if report_state is not None:
        report_state["counts"] = None
    try:
        answer = call_backend(home, {"receipts": batch}, path=RECEIPT_PATH, key_file="intake.json")
    except Exception as error:
        if isinstance(error, BackendError) and error.status in (413, 422):
            if len(batch) > 1:  # refused as a whole: find the bad one instead of refusing all of them
                for receipt in batch:
                    if not _report_batch(home, journal, [receipt], summary, report_state):
                        return False
                return True
            journal.rejected(batch[0], str(error))
            summary["rejected"] += 1
            return True
        summary.update(ok=False, error=safe_error(error)["error"])
        return False
    refused = _refusals(answer, batch)
    if refused is None:  # nothing of the batch is journaled: every receipt stays pending for the next pass
        summary.update(ok=False, error="RECEIPT_RESPONSE_INVALID")
        return False
    for receipt in batch:
        code = refused.get((receipt["outboxId"], receipt["attemptNo"]))
        if code:  # refused receipts are journaled with their code and never resubmitted
            journal.rejected(receipt, code)
            summary["rejected"] += 1
        else:
            journal.reported(receipt)
            summary["reported"] += 1
    if report_state is not None:
        report_state["counts"] = _parse_outbox_counts(answer.get("counts"))
    return True

def _report(home, journal, receipts, summary, report_state=None):
    for batch in _receipt_batches(receipts):
        if not _report_batch(home, journal, batch, summary, report_state):
            return

def drain_outbox(home, send, journal, *, limit=10, write_status=False):
    """One delivery pass on the intake key: resubmit pending receipts, pull, send each delivery once
    (journal 'sending' → send → journal 'sent'), answer reconcile requests from the journal, report receipts.
    `send(chat_id, topic_id, reply_to, text)` returns the Telegram message id. The user timer calls this with
    telegram_sender and write_status=True; tests inject a fake sender."""
    if type(limit) is not int or not 1 <= limit <= 10:
        raise ValueError("INVALID_LIMIT")
    summary = {"ok": True, "delivered": 0, "failed": 0, "uncertain": 0, "reconciled": 0, "held": 0, "skipped": 0,
               "reported": 0, "rejected": 0, "pending": 0}
    pull_counts = None
    pulled_deliveries = 0
    fresh = []
    report_state = {"counts": None}
    skipped_deliveries = 0
    try:
        _report(home, journal, journal.view(refresh=True).pending(), summary)
        pulled = call_backend(home, {"limit": limit}, path=PULL_PATH, key_file="intake.json")
        if (not isinstance(pulled, dict) or not isinstance(pulled.get("deliveries"), list)
                or not isinstance(pulled.get("reconcile"), list)
                or len(pulled["deliveries"]) > 10 or len(pulled["reconcile"]) > 10):
            raise ValueError("OUTBOX_RESPONSE_INVALID")
        pull_counts = _parse_outbox_counts(pulled.get("counts"))
        pulled_deliveries = len(pulled["deliveries"])
        config = _intake_config(home) if pulled["deliveries"] else None
        allowed = (config["chats"] | config["poolChats"]) if config else frozenset()
        reminder_chats = config["chats"] if config else frozenset()
        fresh = [receipt for receipt in (_deliver(item, send, journal, summary, allowed, reminder_chats) for item in pulled["deliveries"]) if receipt]
        skipped_deliveries = summary["skipped"]
        fresh += [receipt for receipt in (_reconcile(item, journal, summary) for item in pulled["reconcile"]) if receipt]
        _report(home, journal, fresh, summary, report_state)
    except Exception as error:
        summary.update(ok=False, error=safe_error(error)["error"])
    final_view = None
    try:
        final_view = journal.view()
        summary["pending"] = len(final_view.pending())
    except ValueError as error:
        summary.update(ok=False, error=safe_error(error)["error"])
    # N3 + S2: Write outbox-status.json strictly from authoritative backend counts returned AFTER applying receipts
    # (from /api/bridge/outbox/receipts when receipts were reported, or /api/bridge/outbox/pull on an idle pass).
    # Never guess state transitions on the worker and never fabricate 0s when counts are absent or the pass failed.
    final_counts = None
    if (
        write_status
        and summary["ok"]
        and final_view is not None
        and not final_view.damaged
        and summary["pending"] == 0
        and skipped_deliveries == 0
    ):
        if fresh:
            final_counts = report_state["counts"]
        elif pulled_deliveries == 0:
            final_counts = pull_counts
    if final_counts is not None:
        try:
            _write_outbox_status(home, final_counts)
        except Exception as error:
            LOG.warning("libetech outbox status not written: %s", safe_error(error)["error"])
    return summary

def telegram_sender(token):
    """Return a sender for a single, plain-text Telegram Bot API message.

    The template renderer has already validated the body, and _delivery_target plus intake.json have checked the
    destination. No parse mode is used. A reply anchor is mandatory when supplied: Telegram must not silently
    publish an acknowledgement as a new root message if the source was deleted.
    """
    if not isinstance(token, str) or not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]{20,}", token):
        raise ValueError("TELEGRAM_NOT_CONFIGURED")
    opener = urllib.request.build_opener()
    def send(chat_id, topic_id, reply_to, content):
        body = {"chat_id": chat_id, "text": content, "disable_web_page_preview": True}
        if topic_id and topic_id != "1":
            body["message_thread_id"] = int(topic_id)
        if reply_to:
            body["reply_parameters"] = {"message_id": int(reply_to), "allow_sending_without_reply": False}
        request = urllib.request.Request(
            "https://api.telegram.org/bot" + token + "/sendMessage",
            data=json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        try:
            response = opener.open(request, timeout=25)
        except urllib.error.HTTPError as error:
            # A Telegram 400/403 is an explicit refusal, so the message did not land. All other failures are
            # uncertain (including a lost HTTP answer), and the journal prevents automatic re-send.
            if error.code in (400, 403):
                raise SendRejected("TELEGRAM_REFUSED") from None
            raise
        with response:
            raw = response.read(4097)
        if len(raw) > 4096:
            raise ValueError("TELEGRAM_RESPONSE_INVALID")
        try:
            result = json.loads(raw)
            message_id = result["result"]["message_id"] if result.get("ok") is True else None
        except (ValueError, TypeError, KeyError, AttributeError):
            message_id = None
        if type(message_id) is not int or message_id <= 0:
            raise ValueError("TELEGRAM_RESPONSE_INVALID")
        return message_id
    return send

def outbox_worker_once(home):
    """One periodic pull, scoped to the active LibeTech profile and its existing Telegram credential."""
    if Path(home).resolve() != EXPECTED_HOME or os.environ.get("HERMES_HOME") != str(EXPECTED_HOME):
        raise ValueError("PROFILE_SCOPE_MISMATCH")
    env_file = Path(home) / ".env"
    if env_file.is_symlink():
        raise ValueError("TELEGRAM_NOT_CONFIGURED")
    descriptor = _open_private(env_file, os.O_RDONLY)
    try:
        with os.fdopen(descriptor, "r", encoding="utf-8", closefd=False) as stream:
            body = stream.read(65537)
    finally:
        os.close(descriptor)
    if len(body) > 65536:
        raise ValueError("TELEGRAM_NOT_CONFIGURED")
    found = [line.split("=", 1)[1].strip() for line in body.splitlines()
             if line.startswith("TELEGRAM_BOT_TOKEN=")]
    if len(found) != 1:
        raise ValueError("TELEGRAM_NOT_CONFIGURED")
    token = found[0]
    if len(token) > 1 and token[0] in "\"'" and token[-1] == token[0]:
        token = token[1:-1]
    return drain_outbox(home, telegram_sender(token), SendJournal(home), write_status=True)

def outbox_worker_main(argv=None):
    parser = argparse.ArgumentParser(description="Run one LibeTech AI OS outbox pass")
    parser.add_argument("--once", action="store_true", required=True)
    args = parser.parse_args(argv)
    del args
    try:
        home = Path(os.environ.get("HERMES_HOME", ""))
        # The timer owns a separate lock so two starts never pull the same lease concurrently.
        with _locked(_runtime_dir(home) / "outbox-worker.lock"):
            summary = outbox_worker_once(home)
        print(json.dumps({"ok": summary["ok"], "delivered": summary["delivered"],
                          "uncertain": summary["uncertain"], "failed": summary["failed"],
                          "pending": summary["pending"], "error": summary.get("error")}, separators=(",", ":")))
        return 0 if summary["ok"] else 1
    except Exception as error:
        print(json.dumps({"ok": False, "error": safe_error(error)["error"]}, separators=(",", ":")))
        return 1

def _grant_texts(details):
    if not isinstance(details, list) or not 1 <= len(details) <= 30:
        raise ValueError("APPROVAL_SCOPE_UNAVAILABLE")
    grants = []
    for item in details:
        if not isinstance(item, dict) or item.get("role") not in APPROVAL_ROLES:
            raise ValueError("APPROVAL_SCOPE_UNAVAILABLE")
        name, permissions = item.get("name"), item.get("reportPermissions")
        if not isinstance(name, str) or not name.strip() or not isinstance(permissions, list):
            raise ValueError("APPROVAL_SCOPE_UNAVAILABLE")
        if any(permission not in REPORT_PERMISSIONS for permission in permissions):
            raise ValueError("APPROVAL_SCOPE_UNAVAILABLE")
        clean_name = re.sub(r"\s+", " ", name).strip()
        text = f"{clean_name} ({APPROVAL_ROLES[item['role']]})"
        if permissions:
            text += " + " + ", ".join(REPORT_PERMISSIONS[p] for p in permissions)
        grants.append(text)
    return grants

def approval_question(row):
    """Show the exact frozen grants in human terms before asking for a vote. No ballot or project id is shown."""
    if not isinstance(row, dict) or not APPROVAL_ID.fullmatch(str(row.get("id", ""))):
        raise ValueError("APPROVAL_INVALID")
    # Rows from before access-change ballots carry no kind; such a row is a registration and has no previous grants.
    kind = row.get("kind", "registration")
    if kind not in APPROVAL_KINDS or (kind == "registration" and row.get("previous_grant_details") is not None):
        raise ValueError("APPROVAL_INVALID")
    details = row.get("grant_details")
    frozen = row.get("grants")
    if not isinstance(details, list) or not isinstance(frozen, list) or len(details) != len(frozen):
        raise ValueError("APPROVAL_SCOPE_UNAVAILABLE")
    grants = _grant_texts(details)
    # The current grants are frozen with the ballot and are never empty (grants are min 1); an empty list means a
    # project did not resolve, so the card is not shown rather than shown short.
    previous = _grant_texts(row.get("previous_grant_details")) if kind == "access_change" else None
    person = re.sub(r"\s+", " ", str(row.get("name", ""))).strip()
    username = str(row.get("username", ""))
    reason = re.sub(r"\s+", " ", str(row.get("reason", ""))).strip()
    if not person or not username or not reason:
        raise ValueError("APPROVAL_INVALID")
    if kind == "access_change":
        question = (f"Đổi quyền cho {person} ({username})?\nQuyền hiện tại: {'; '.join(previous)}\n"
                    f"Quyền sau khi đổi: {'; '.join(grants)}\nCăn cứ: {reason}\nChọn Yes hoặc No.")
    else:
        question = (f"Cấp tài khoản cho {person} ({username})?\n"
                    f"Quyền sẽ cấp: {'; '.join(grants)}.\nCăn cứ: {reason}\nChọn Yes hoặc No.")
    if len(question) > 1800:
        raise ValueError("APPROVAL_SCOPE_TOO_LONG")
    return question

def register(ctx):
    from hermes_constants import get_hermes_home
    home = get_hermes_home().resolve()
    # Registration is side-effect free for Hermes capability probing.
    # The actual request checks the profile before reading credentials or sending.

    def read(params, **kwargs):
        del kwargs
        _flag_sibling_duplicate_if_detected(home)
        try:
            result = call_backend(home, read_request(params, tool_context()))
            return json.dumps({"ok": True, "data": result, "bridgeVersion": VERSION}, ensure_ascii=False)
        except Exception as error:
            reason = getattr(error, "reason", None)
            return json.dumps({**safe_error(error), **({"reason": reason} if reason else {}),
                               "reply": reply_to(error), "instruction": RELAY_INSTRUCTION}, ensure_ascii=False)

    def link(raw_args, *, source=None):
        _flag_sibling_duplicate_if_detected(home)
        try:
            context = command_context(source)
            if context["chatType"] not in {"private", "dm"}:
                raise ValueError("PRIVATE_CHAT_REQUIRED")
            code = raw_args.strip()
            if not re.fullmatch(r"[A-Za-z0-9_-]{43}", code):
                raise ValueError("INVALID_PAIRING_CODE")
            call_backend(home, {"operation": "pair", "context": context, "code": code})
            return "Đã xác minh và ghép Telegram với tài khoản LibeTech AI OS. Quyền dự án giữ nguyên."
        except Exception as error:
            return reply_to(error)

    def check(raw_args, *, source=None):
        _flag_sibling_duplicate_if_detected(home)
        try:
            parts = raw_args.strip().split()
            if len(parts) != 2:
                raise ValueError("USE_CODE_AND_FULL_SHA")
            result = call_backend(home, read_request({"code": parts[0], "source_sha": parts[1]}, command_context(source)))
            return json.dumps({"ok": True, "data": result, "bridgeVersion": VERSION}, ensure_ascii=False)
        except Exception as error:
            return reply_to(error)

    def access_pending(raw_args, *, source=None):
        _flag_sibling_duplicate_if_detected(home)
        try:
            if raw_args.strip():
                raise ValueError("NO_ARGUMENTS_EXPECTED")
            context = command_context(source)
            if context["chatType"] not in {"private", "dm"}:
                raise ValueError("PRIVATE_CHAT_REQUIRED")
            result = call_backend(home, {"operation": "account_approval_pending", "context": context})
            return json.dumps({"ok": True, "pending": result}, ensure_ascii=False)
        except Exception as error:
            return reply_to(error)

    def access_vote(raw_args, *, source=None, choice):
        _flag_sibling_duplicate_if_detected(home)
        try:
            approval_id = raw_args.strip()
            if not APPROVAL_ID.fullmatch(approval_id):
                raise ValueError("USE_APPROVAL_ID")
            context = command_context(source)
            if context["chatType"] not in {"private", "dm"}:
                raise ValueError("PRIVATE_CHAT_REQUIRED")
            result = call_backend(home, {"operation": "account_approval_vote", "context": context,
                                         "approvalId": approval_id, "choice": choice})
            return json.dumps({"ok": True, "approval": result}, ensure_ascii=False)
        except Exception as error:
            return reply_to(error)

    def access_review(raw_args, *, source=None):
        """One short DM command, then one Yes/No card per pending ballot."""
        _flag_sibling_duplicate_if_detected(home)
        try:
            if raw_args.strip():
                raise ValueError("NO_ARGUMENTS_EXPECTED")
            context = command_context(source)
            if context["chatType"] not in {"private", "dm"}:
                raise ValueError("PRIVATE_CHAT_REQUIRED")
            pending = call_backend(home, {"operation": "account_approval_pending", "context": context})
            if not isinstance(pending, list):
                raise ValueError("APPROVAL_INVALID")
            if not pending:
                return "Không có phiếu cần xác nhận."
            recorded, kinds = [], set()
            for row in pending:
                selection = ctx.ask_choice(approval_question(row), [
                    {"value": "yes", "label": "Yes · Đồng ý"},
                    {"value": "no", "label": "No · Từ chối"},
                ])
                if selection not in {"yes", "no"}:
                    return ("Đã dừng; phiếu chưa chọn không được ghi nhận. "
                            + (f"Đã ghi {len(recorded)} phiếu trước đó." if recorded else ""))
                call_backend(home, {"operation": "account_approval_vote", "context": context,
                                    "approvalId": row["id"],
                                    "choice": "agree" if selection == "yes" else "reject"})
                recorded.append(f"{row['name']}: {selection.upper()}")
                kinds.add(row.get("kind", "registration"))
            # Say what the vote did not do for the kinds actually voted on (code m-9): a vote never applies anything.
            not_done = ("Chưa tự áp quyền mới hay cấp lời mời nào." if kinds == set(APPROVAL_KINDS)
                        else "Chưa tự áp quyền mới." if kinds == {"access_change"} else "Chưa tự cấp lời mời.")
            return "Đã ghi lựa chọn Telegram: " + "; ".join(recorded) + ". " + not_done
        except Exception as error:
            return reply_to(error)

    ctx.register_tool(name="libetech_os_read", toolset="libetech-ai-os-bridge", handler=read, schema={
        "name": "libetech_os_read", "description": "Read an AI OS reconciliation at the exact full SHA for the linked Telegram user. Read only; a source closure is not acceptance. When the result has ok=false, send the user the sentence in reply exactly as written and do not explain the error code yourself.",
        "parameters": {"type": "object", "properties": {"code": {"type": "string"}, "source_sha": {"type": "string"}}, "required": ["code", "source_sha"], "additionalProperties": False}})
    # Native commands prevent the pairing secret from entering the model/tool argument history.
    ctx.register_command("libetech-link", handler=link, description="Ghép tài khoản AI OS trong tin nhắn riêng", args_hint="<mã ghép>")
    ctx.register_command("libetech-check", handler=check, description="Đọc hồ sơ AI OS đúng SHA trong phạm vi được giao", args_hint="<mã việc> <SHA đầy đủ>")
    ctx.register_command("libetech-access-pending", handler=access_pending,
                         description="Xem phiếu cấp tài khoản Tech chờ mình duyệt trong DM")
    ctx.register_command("libetech-access-approve", handler=lambda args, *, source=None: access_vote(args, source=source, choice="agree"),
                         description="Đồng ý cấp tài khoản Tech qua Telegram", args_hint="<mã phiếu>")
    ctx.register_command("libetech-access-reject", handler=lambda args, *, source=None: access_vote(args, source=source, choice="reject"),
                         description="Từ chối cấp tài khoản Tech qua Telegram", args_hint="<mã phiếu>")
    ctx.register_command("duyet", handler=access_review,
                         description="Xem phiếu Tech trong chat riêng và chọn Yes hoặc No")
    # Intake is a separate principal with its own key file, and its hook is a deliberate step: only with gateway hook
    # support and "hookEnabled": true in intake.json (the key file alone is not enough). Otherwise the plugin registers
    # exactly what it did before. The hook only observes; the separate user timer owns periodic outbox delivery.
    if hasattr(ctx, "register_hook") and _intake_hook_enabled(home):
        try:
            ctx.register_hook(INTAKE_HOOK, functools.partial(intake_hook_async, home))
        except Exception as error:
            LOG.warning("libetech intake hook not registered: %s", safe_error(error)["error"])
    # N2: Record atomic 0600 PID-bound runtime receipt only for the configured LibeTech profile.
    # Probing with another HERMES_HOME stays side-effect free; write errors are swallowed so plugin load never breaks.
    if home == EXPECTED_HOME:
        try:
            _record_plugin_runtime_receipt(home)
        except Exception as error:
            LOG.warning("libetech runtime receipt not written: %s", safe_error(error)["error"])

if __name__ == "__main__":
    raise SystemExit(outbox_worker_main())
