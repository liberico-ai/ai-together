#!/usr/bin/env bash
# Weekly restore rehearsal for LibeTech AI OS backups (GV-11 · V4 · B2).
# Picks latest archive in LIBETECH_BACKUP_DIR, verifies SHA-256, creates an isolated temporary database,
# applies migrations of the running release, runs docs/RUNBOOK-RESTORE-AFTER-023.md §3 verbatim
# (restore-plan.py -> pre-restore.sql -> pg_restore --disable-triggers -> [pre-023 023] -> post-restore.sql),
# always drops the temporary database (even on error), and atomically writes 0600 latest-restore-receipt.json.
# Never prints raw psql/pg_restore output or credentials; only safe fixed codes (PRE-RESTORE-nn / POST-RESTORE-nn / VERIFY-ERR-*).
set -euo pipefail
umask 0077

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="${LIBETECH_APP_DIR:-$(cd "$SCRIPT_DIR/.." && pwd)}"
PYTHON_BIN="${LIBETECH_PYTHON_BIN:-python3}"
BACKUP_DIR="${LIBETECH_BACKUP_DIR:-/home/iptech/.local/share/libetech-ai-os/backups}"
RECEIPT_FILE="${LIBETECH_BACKUP_VERIFY_RECEIPT:-${BACKUP_DIR%/}/latest-restore-receipt.json}"
MIGRATIONS_DIR="${LIBETECH_MIGRATIONS_DIR:-$APP_DIR/migrations}"
VERIFY_DB_PREFIX="${LIBETECH_VERIFY_DB_PREFIX:-libetech_verify_}"
MAINT_DB="${LIBETECH_VERIFY_MAINT_DB:-postgres}"
HERMES_SCAN_DIRS_EXTRA="${LIBETECH_HERMES_SCAN_DIRS:-}"

RESTORE_PLAN="$APP_DIR/deploy/restore-plan.py"
PRE_RESTORE_SQL="$APP_DIR/deploy/pre-restore.sql"
POST_RESTORE_SQL="$APP_DIR/deploy/post-restore.sql"

log_err() {
  printf '%s\n' "$1" >&2
}

if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
  log_err "VERIFY-ERR-PYTHON: python3 executable not found"
  exit 1
fi

for req_file in "$RESTORE_PLAN" "$PRE_RESTORE_SQL" "$POST_RESTORE_SQL"; do
  if [[ ! -f "$req_file" || -L "$req_file" ]]; then
    log_err "VERIFY-ERR-DEPLOY-FILES: required restore helper missing or invalid"
    exit 1
  fi
done

if [[ ! -d "$MIGRATIONS_DIR" || -L "$MIGRATIONS_DIR" ]]; then
  log_err "VERIFY-ERR-MIGRATIONS-DIR: migrations directory missing or invalid"
  exit 1
fi

# Resolve psql and pg_restore binaries (LIBETECH_PG_BIN_DIR -> d1-ai1 pgroot -> PATH).
PSQL_BIN=""
PG_RESTORE_BIN=""
if [[ -n "${LIBETECH_PG_BIN_DIR:-}" ]]; then
  PSQL_BIN="${LIBETECH_PG_BIN_DIR%/}/psql"
  PG_RESTORE_BIN="${LIBETECH_PG_BIN_DIR%/}/pg_restore"
elif [[ -x "/home/iptech/.local/share/libetech-ai-os/pgroot/usr/lib/postgresql/16/bin/psql" ]]; then
  PSQL_BIN="/home/iptech/.local/share/libetech-ai-os/pgroot/usr/lib/postgresql/16/bin/psql"
  PG_RESTORE_BIN="/home/iptech/.local/share/libetech-ai-os/pgroot/usr/lib/postgresql/16/bin/pg_restore"
  if [[ -d "/home/iptech/.local/share/libetech-ai-os/pgroot/usr/lib/x86_64-linux-gnu" ]]; then
    export LD_LIBRARY_PATH="/home/iptech/.local/share/libetech-ai-os/pgroot/usr/lib/x86_64-linux-gnu${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
  fi
else
  PSQL_BIN="$(command -v psql || true)"
  PG_RESTORE_BIN="$(command -v pg_restore || true)"
fi

if [[ -z "$PSQL_BIN" || ! -x "$PSQL_BIN" || -z "$PG_RESTORE_BIN" || ! -x "$PG_RESTORE_BIN" ]]; then
  log_err "VERIFY-ERR-PG-BINS: psql or pg_restore binary not found or not executable"
  exit 1
fi

if [[ -n "${LIBETECH_PG_LIB_DIR:-}" && -d "${LIBETECH_PG_LIB_DIR}" ]]; then
  export LD_LIBRARY_PATH="${LIBETECH_PG_LIB_DIR}${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
fi

SCRATCH_DIR=""
LOCK_DIR=""
LOCK_HELD=0
TEMP_DB=""
DB_CREATED=0
ARCHIVE_NAME=""
ARCHIVE_PATH=""
ARCHIVE_SHA=""
RECEIPT_WRITTEN=0

write_receipt() {
  local archive_name="$1"
  local archive_sha="$2"
  local passed_flag="$3"
  local matched_tables="${4:-}"
  "$PYTHON_BIN" -I - "$RECEIPT_FILE" "$archive_name" "$archive_sha" "$passed_flag" "$matched_tables" <<'PY'
import datetime, json, os, re, secrets, sys
from pathlib import Path

receipt_raw, archive_name, archive_sha, passed_raw, matched_raw = sys.argv[1:6]
target = Path(receipt_raw)
if target.is_symlink():
    sys.stderr.write("VERIFY-ERR-RECEIPT-SYMLINK: receipt target must not be a symlink\n")
    raise SystemExit(2)

if not re.fullmatch(r"[A-Za-z0-9._-]+\.(?:dump|sql\.gz|tar\.gz)", archive_name):
    sys.stderr.write("VERIFY-ERR-RECEIPT-ARCHIVE: invalid archiveName\n")
    raise SystemExit(2)

if not re.fullmatch(r"[a-f0-9]{64}", archive_sha):
    sys.stderr.write("VERIFY-ERR-RECEIPT-SHA: invalid archiveSha256\n")
    raise SystemExit(2)

payload = {
    "verifiedAt": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
    "archiveName": archive_name,
    "archiveSha256": archive_sha,
    "passed": passed_raw == "true",
}
if matched_raw and re.fullmatch(r"\d+", matched_raw):
    mt = int(matched_raw)
    if 0 <= mt <= 10000:
        payload["matchedTables"] = mt

parent = target.parent
if parent.is_symlink() or not parent.is_dir():
    sys.stderr.write("VERIFY-ERR-RECEIPT-DIR: receipt parent directory invalid\n")
    raise SystemExit(2)

tmp_path = parent / f".{target.name}.{secrets.token_hex(8)}.tmp"
data = (json.dumps(payload, separators=(",", ":")) + "\n").encode("utf-8")
done = False
try:
    fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        os.write(fd, data)
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(tmp_path, target)
    dfd = os.open(parent, os.O_RDONLY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)
    done = True
finally:
    if not done and os.path.lexists(tmp_path):
        os.unlink(tmp_path)
PY
}

fail_verify() {
  local err_msg="$1"
  local exit_code="${2:-1}"
  if [[ "$RECEIPT_WRITTEN" -eq 0 && -n "$ARCHIVE_NAME" && "$ARCHIVE_SHA" =~ ^[a-f0-9]{64}$ ]]; then
    write_receipt "$ARCHIVE_NAME" "$ARCHIVE_SHA" "false" "" >/dev/null 2>&1 || true
    RECEIPT_WRITTEN=1
  fi
  log_err "$err_msg"
  exit "$exit_code"
}

on_signal() {
  local sig_code="$1"
  if [[ "$RECEIPT_WRITTEN" -eq 0 && -n "$ARCHIVE_NAME" && "$ARCHIVE_SHA" =~ ^[a-f0-9]{64}$ ]]; then
    write_receipt "$ARCHIVE_NAME" "$ARCHIVE_SHA" "false" "" >/dev/null 2>&1 || true
    RECEIPT_WRITTEN=1
  fi
  log_err "VERIFY-ERR-INTERRUPTED: backup verification terminated before completion"
  exit "$sig_code"
}

cleanup() {
  local rc=$?
  # S5 safety net: any unexpected non-zero exit after latest-archive discovery leaves passed=false,
  # while never overwriting an already-written receipt (S2) and never touching receipts on VERIFY-ERR-LOCKED.
  if [[ "$rc" -ne 0 && "$RECEIPT_WRITTEN" -eq 0 && -n "$ARCHIVE_NAME" && "$ARCHIVE_SHA" =~ ^[a-f0-9]{64}$ ]]; then
    write_receipt "$ARCHIVE_NAME" "$ARCHIVE_SHA" "false" "" >/dev/null 2>&1 || true
    RECEIPT_WRITTEN=1
  fi
  # S1: DB_CREATED is set ONLY AFTER CREATE DATABASE succeeds, and cleared AFTER verified drop (S2).
  if [[ "$DB_CREATED" -eq 1 && -n "$TEMP_DB" ]]; then
    "$PSQL_BIN" -X -q -w -d "$MAINT_DB" \
      -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '${TEMP_DB}' AND pid <> pg_backend_pid();" \
      >/dev/null 2>&1 || true
    "$PSQL_BIN" -X -q -w -d "$MAINT_DB" \
      -c "DROP DATABASE IF EXISTS \"${TEMP_DB}\" WITH (FORCE);" \
      >/dev/null 2>&1 || \
    "$PSQL_BIN" -X -q -w -d "$MAINT_DB" \
      -c "DROP DATABASE IF EXISTS \"${TEMP_DB}\";" \
      >/dev/null 2>&1 || true
  fi
  if [[ "$LOCK_HELD" -eq 1 && -n "$LOCK_DIR" && -d "$LOCK_DIR" ]]; then
    rm -f "$LOCK_DIR/pid" "$LOCK_DIR/.pid.$$" >/dev/null 2>&1 || true
    rmdir "$LOCK_DIR" >/dev/null 2>&1 || true
  fi
  if [[ -n "$SCRATCH_DIR" && -d "$SCRATCH_DIR" ]]; then
    rm -rf "$SCRATCH_DIR" >/dev/null 2>&1 || true
  fi
}
trap cleanup EXIT
trap 'on_signal 130' INT
trap 'on_signal 143' TERM

extract_restore_code() {
  local err_file="$1"
  local fallback="$2"
  "$PYTHON_BIN" -I - "$err_file" "$fallback" <<'PY'
import re, sys
from pathlib import Path
err_file, fallback = sys.argv[1:3]
try:
    text = Path(err_file).read_text(encoding="utf-8", errors="replace")
except OSError:
    text = ""
m = re.search(r"\b(?:PRE-RESTORE|POST-RESTORE)-[0-9]{2}\b", text)
print(m.group(0) if m else fallback)
PY
}

# Step 1: Validate backup directory, receipt path, prefix, and reject Hermes paths or symlinks.
"$PYTHON_BIN" -I - "$BACKUP_DIR" "$RECEIPT_FILE" "$VERIFY_DB_PREFIX" "$MAINT_DB" "$HERMES_SCAN_DIRS_EXTRA" <<'PY'
import os, re, stat, sys
from pathlib import Path

backup_dir_raw, receipt_raw, db_prefix, maint_db, extra_hermes = sys.argv[1:6]
backup_dir_raw = backup_dir_raw.rstrip("/") or "/" if backup_dir_raw else ""
receipt_raw = receipt_raw.rstrip("/") or "/" if receipt_raw else ""

if not re.fullmatch(r"[a-z][a-z0-9_]{0,30}", db_prefix):
    sys.stderr.write("VERIFY-ERR-DB-PREFIX: invalid LIBETECH_VERIFY_DB_PREFIX\n")
    raise SystemExit(2)

if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,62}", maint_db):
    sys.stderr.write("VERIFY-ERR-MAINT-DB: invalid LIBETECH_VERIFY_MAINT_DB\n")
    raise SystemExit(2)

if not backup_dir_raw or not os.path.isabs(backup_dir_raw):
    sys.stderr.write("VERIFY-ERR-DIR: LIBETECH_BACKUP_DIR must be an absolute path\n")
    raise SystemExit(2)

bp = Path(backup_dir_raw)
if not bp.exists() or bp.is_symlink() or not bp.is_dir():
    sys.stderr.write("VERIFY-ERR-DIR: backup directory missing, not a directory, or is a symlink\n")
    raise SystemExit(2)

rp = Path(receipt_raw)
if rp.is_symlink() or not rp.parent.exists() or rp.parent.is_symlink() or not rp.parent.is_dir():
    sys.stderr.write("VERIFY-ERR-RECEIPT-PATH: receipt path or parent directory invalid or symlink\n")
    raise SystemExit(2)

forbidden_raw = [
    "/home/iptech/.hermes",
    "/home/iptech/.hermes/plugins",
    "/home/iptech/.hermes/hermes-agent/plugins",
    "/home/iptech/.hermes/profiles/libetech/plugins",
    os.path.expanduser("~/.hermes"),
    os.path.expanduser("~/.hermes/plugins"),
]
hermes_home = os.environ.get("HERMES_HOME", "").strip()
if hermes_home:
    forbidden_raw.append(hermes_home)
    forbidden_raw.append(os.path.join(hermes_home, "plugins"))
if extra_hermes:
    for item in re.split(r"[:,]", extra_hermes):
        item = item.strip()
        if item:
            forbidden_raw.append(item)

for check_path in (backup_dir_raw, str(rp.parent)):
    c_real = os.path.realpath(check_path)
    for fpath in forbidden_raw:
        f_real = os.path.realpath(fpath)
        try:
            common = os.path.commonpath([c_real, f_real])
        except ValueError:
            continue
        if common == f_real or common == c_real:
            sys.stderr.write("VERIFY-ERR-HERMES-PATH: backup or receipt directory overlaps Hermes scan path\n")
            raise SystemExit(2)
PY

# Step 2: Acquire atomic verify lock with stale-lock recovery (S6).
# Live lock exits VERIFY-ERR-LOCKED without overwriting any existing receipt (S5).
LOCK_DIR="$BACKUP_DIR/.verify.lock.d"
acquire_lock() {
  local attempt status
  for attempt in 1 2; do
    if mkdir "$LOCK_DIR" 2>/dev/null; then
      printf '%s\n' "$$" > "$LOCK_DIR/.pid.$$"
      mv -f "$LOCK_DIR/.pid.$$" "$LOCK_DIR/pid"
      LOCK_HELD=1
      return 0
    fi
    status="$("$PYTHON_BIN" -I - "$LOCK_DIR" <<'PY'
import errno, os, re, shutil, sys, time

lock_dir = sys.argv[1]
pid_file = os.path.join(lock_dir, "pid")
raw = ""
for _ in range(3):
    try:
        with open(pid_file, "r", encoding="utf-8") as fh:
            raw = fh.read().strip()
        if raw:
            break
    except OSError:
        pass
    time.sleep(0.05)

if not re.fullmatch(r"[1-9][0-9]*", raw):
    try:
        age = time.time() - os.lstat(lock_dir).st_mtime
    except OSError:
        print("retry")
        raise SystemExit(0)
    if age < 5:
        print("locked")
        raise SystemExit(0)
else:
    pid = int(raw)
    try:
        os.kill(pid, 0)
        print("locked")
        raise SystemExit(0)
    except PermissionError:
        print("locked")
        raise SystemExit(0)
    except ProcessLookupError:
        pass
    except OSError as exc:
        if exc.errno != errno.ESRCH:
            print("locked")
            raise SystemExit(0)

stale_tmp = f"{lock_dir}.stale.{os.getpid()}"
try:
    os.rename(lock_dir, stale_tmp)
except OSError:
    print("locked")
    raise SystemExit(0)
shutil.rmtree(stale_tmp, ignore_errors=True)
print("recovered")
PY
)"
    if [[ "$status" == "recovered" ]]; then
      log_err "VERIFY-WARN-STALE-LOCK: removed stale lock from dead process"
      continue
    elif [[ "$status" == "retry" ]]; then
      continue
    else
      log_err "VERIFY-ERR-LOCKED: another backup verification holds the directory lock"
      LOCK_DIR=""
      return 1
    fi
  done
  log_err "VERIFY-ERR-LOCKED: another backup verification holds the directory lock"
  LOCK_DIR=""
  return 1
}
if ! acquire_lock; then
  exit 1
fi

# Step 3 (S5): Discover latest archive + sidecar SHA immediately after acquiring lock so any
# subsequent failure (tmpdir/space, DB URL/config, copy, timeout) records passed=false for it.
DISCOVER_OUT="$("$PYTHON_BIN" -I - "$BACKUP_DIR" <<'PY'
import os, re, stat, sys

backup_dir = sys.argv[1]
safe_re = re.compile(r"^[A-Za-z0-9._-]+\.(?:dump|sql\.gz|tar\.gz)$")

latest = None
for entry in os.listdir(backup_dir):
    if not safe_re.fullmatch(entry):
        continue
    full = os.path.join(backup_dir, entry)
    try:
        st = os.lstat(full)
    except OSError:
        continue
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        continue
    if latest is None or (st.st_mtime_ns, entry) > (latest[0], latest[1]):
        latest = (st.st_mtime_ns, entry, full)

if latest is None:
    print("\t\t")
    raise SystemExit(0)

_, archive_name, full_path = latest
sidecar_sha = ""
sidecar_path = full_path + ".sha256"
try:
    st_s = os.lstat(sidecar_path)
    if not stat.S_ISLNK(st_s.st_mode) and stat.S_ISREG(st_s.st_mode) and st_s.st_size <= 1024:
        with open(sidecar_path, "r", encoding="utf-8") as fh:
            raw = fh.read().strip()
        m = re.match(r"^([a-f0-9]{64})(?:\s|$)", raw)
        if m:
            sidecar_sha = m.group(1)
except OSError:
    sidecar_sha = ""

print(f"{archive_name}\t{full_path}\t{sidecar_sha}")
PY
)"
IFS=$'\t' read -r ARCHIVE_NAME ARCHIVE_PATH ARCHIVE_SHA <<< "$DISCOVER_OUT"

# Step 3b: Create private 0700 scratch directory (failures leave passed=false via fail_verify).
if [[ -n "${LIBETECH_VERIFY_TMP_DIR:-}" ]]; then
  if [[ ! -d "${LIBETECH_VERIFY_TMP_DIR}" || -L "${LIBETECH_VERIFY_TMP_DIR}" ]]; then
    fail_verify "VERIFY-ERR-TMPDIR: LIBETECH_VERIFY_TMP_DIR must be an existing non-symlink directory"
  fi
  if ! SCRATCH_DIR="$(mktemp -d "${LIBETECH_VERIFY_TMP_DIR%/}/verify-backup.XXXXXX" 2>/dev/null)"; then
    fail_verify "VERIFY-ERR-TMPDIR: failed to create temporary scratch directory"
  fi
else
  if ! SCRATCH_DIR="$(mktemp -d 2>/dev/null)"; then
    fail_verify "VERIFY-ERR-TMPDIR: failed to create temporary scratch directory"
  fi
fi
chmod 0700 "$SCRATCH_DIR"

# Step 4: Resolve superuser PostgreSQL connection cleanly (S3: fail-closed URL parse, never tracebacks; S5: failures leave passed=false).
PG_ENV_FILE="$SCRATCH_DIR/pg.env"
PG_PASS_TMP="$SCRATCH_DIR/pgpass"
set +e
DB_CFG_ERR="$("$PYTHON_BIN" -I - "$PG_ENV_FILE" "$PG_PASS_TMP" 2>&1 <<'PY'
import os, shlex, stat, sys
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

env_out, pgpass_tmp = sys.argv[1:3]

url = (
    os.environ.get("LIBETECH_VERIFY_ADMIN_DATABASE_URL", "").strip()
    or os.environ.get("LIBETECH_BACKUP_DATABASE_URL", "").strip()
)
url_file = (
    os.environ.get("LIBETECH_VERIFY_ADMIN_DATABASE_URL_FILE", "").strip()
    or os.environ.get("LIBETECH_BACKUP_DATABASE_URL_FILE", "").strip()
)
if not url and url_file:
    p = Path(url_file)
    try:
        st = os.lstat(p)
    except OSError:
        sys.stderr.write("VERIFY-ERR-DB-CONFIG: database URL file is unreadable\n")
        raise SystemExit(2)
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode) or (stat.S_IMODE(st.st_mode) & 0o077):
        sys.stderr.write("VERIFY-ERR-DB-PERMS: database URL file must be a regular 0600 file\n")
        raise SystemExit(2)
    try:
        url = p.read_text(encoding="utf-8").strip()
    except OSError:
        sys.stderr.write("VERIFY-ERR-DB-CONFIG: database URL file is unreadable\n")
        raise SystemExit(2)

existing_pgpass = os.environ.get("PGPASSFILE", "").strip()
if existing_pgpass:
    pp = Path(existing_pgpass)
    try:
        st = os.lstat(pp)
    except OSError:
        sys.stderr.write("VERIFY-ERR-PGPASS: PGPASSFILE is unreadable\n")
        raise SystemExit(2)
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode) or (stat.S_IMODE(st.st_mode) & 0o077):
        sys.stderr.write("VERIFY-ERR-PGPASS-PERMS: PGPASSFILE must be a regular 0600 file\n")
        raise SystemExit(2)

exports = {}
if url:
    try:
        parsed = urlsplit(url)
        if parsed.scheme not in ("postgres", "postgresql"):
            raise ValueError("scheme")
        if parsed.fragment:
            raise ValueError("fragment")
        if not parsed.path or parsed.path == "/":
            raise ValueError("path")
        qs = parse_qs(parsed.query, keep_blank_values=False)
        host = parsed.hostname or (qs.get("host", [""])[0].strip())
        if parsed.port is not None:
            port_num = int(parsed.port)
        else:
            port_raw = qs.get("port", ["5432"])[0].strip() or "5432"
            port_num = int(port_raw)
        if port_num < 1 or port_num > 65535:
            raise ValueError("port")
        port = str(port_num)
        user = unquote(parsed.username) if parsed.username else (qs.get("user", [""])[0].strip())
        password = unquote(parsed.password) if parsed.password is not None else None
        sslmode = qs.get("sslmode", [""])[0].strip()
        dbname = unquote(parsed.path.lstrip("/"))
        if not dbname or "/" in dbname:
            raise ValueError("dbname")
    except Exception:
        sys.stderr.write("VERIFY-ERR-DB-URL: invalid PostgreSQL connection URL\n")
        raise SystemExit(2)

    if host:
        exports["PGHOST"] = host
    exports["PGPORT"] = port
    if user:
        exports["PGUSER"] = user
    if sslmode:
        exports["PGSSLMODE"] = sslmode
    if password is not None:
        def esc(v: str) -> str:
            return v.replace("\\", "\\\\").replace(":", "\\:")
        # Wildcard database '*' covers maintenance DB and ephemeral temporary verify DB.
        pgpass_host = "*" if (not host or host.startswith("/")) else host
        line = f"{esc(pgpass_host)}:{esc(port)}:*:{esc(user or '*')}:{esc(password)}\n"
        fd = os.open(pgpass_tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        try:
            os.write(fd, line.encode("utf-8"))
            os.fsync(fd)
        finally:
            os.close(fd)
        exports["PGPASSFILE"] = pgpass_tmp

lines = [f"export {k}={shlex.quote(v)}" for k, v in exports.items()]
fd = os.open(env_out, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
try:
    os.write(fd, ("\n".join(lines) + ("\n" if lines else "")).encode("utf-8"))
    os.fsync(fd)
finally:
    os.close(fd)
PY
)"
DB_CFG_RC=$?
set -e
if [[ "$DB_CFG_RC" -ne 0 ]]; then
  # Only pass through safe fixed VERIFY-ERR-* codes; never leak arbitrary stderr.
  SAFE_CFG_CODE="$(printf '%s' "$DB_CFG_ERR" | grep -oE 'VERIFY-ERR-[A-Z0-9-]+' | head -n 1 || true)"
  fail_verify "${SAFE_CFG_CODE:-VERIFY-ERR-DB-CONFIG}: invalid PostgreSQL connection configuration" 2
fi

# shellcheck disable=SC1090
source "$PG_ENV_FILE"
unset LIBETECH_VERIFY_ADMIN_DATABASE_URL LIBETECH_VERIFY_ADMIN_DATABASE_URL_FILE LIBETECH_BACKUP_DATABASE_URL LIBETECH_BACKUP_DATABASE_URL_FILE PGDATABASE

# Step 5: Require archive found, copy to private 0600 scratch file, verify SHA-256 against sidecar.
if [[ -z "$ARCHIVE_NAME" || -z "$ARCHIVE_PATH" ]]; then
  log_err "VERIFY-ERR-NO-ARCHIVE: no backup archive found in backup directory"
  exit 3
fi

ARCHIVE_COPY="$SCRATCH_DIR/archive.dump"
set +e
COPY_OUT="$("$PYTHON_BIN" -I - "$ARCHIVE_PATH" "$ARCHIVE_COPY" "$ARCHIVE_SHA" <<'PY'
import hashlib, os, stat, sys

full_path, copy_dest, sidecar_sha = sys.argv[1:4]

def hash_readonly(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(1 << 20)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()

try:
    st = os.lstat(full_path)
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        raise OSError("not regular")
    fd_out = os.open(copy_dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    h = hashlib.sha256()
    copied_bytes = 0
    with open(full_path, "rb") as src, os.fdopen(fd_out, "wb") as dst:
        while True:
            chunk = src.read(1 << 20)
            if not chunk:
                break
            dst.write(chunk)
            h.update(chunk)
            copied_bytes += len(chunk)
        dst.flush()
        os.fsync(dst.fileno())
    computed_sha = h.hexdigest()
    sha_ok = "1" if (copied_bytes > 0 and sidecar_sha and sidecar_sha == computed_sha) else "0"
    print(f"ok\t{computed_sha}\t{sha_ok}")
except OSError:
    fallback_sha = sidecar_sha
    if not fallback_sha:
        try:
            fallback_sha = hash_readonly(full_path)
        except OSError:
            fallback_sha = ""
    print(f"copy_err\t{fallback_sha}\t0")
    raise SystemExit(1)
PY
)"
COPY_RC=$?
set -e

IFS=$'\t' read -r COPY_STATUS COMPUTED_SHA SHA_OK <<< "$COPY_OUT"
if [[ "$COMPUTED_SHA" =~ ^[a-f0-9]{64}$ ]]; then
  ARCHIVE_SHA="$COMPUTED_SHA"
fi
if [[ "$COPY_RC" -ne 0 || "$COPY_STATUS" != "ok" ]]; then
  fail_verify "VERIFY-ERR-COPY: failed to copy backup archive for verification"
fi
if [[ "$SHA_OK" != "1" ]]; then
  fail_verify "VERIFY-ERR-SHA-MISMATCH: archive SHA-256 missing, empty, or does not match .sha256 sidecar"
fi

# Step 6 (S1): Create isolated temporary database.
# Set DB_CREATED=1 ONLY AFTER CREATE DATABASE succeeds so cleanup never terminates/drops a pre-existing DB.
RAND_SUFFIX="$("$PYTHON_BIN" -I -c 'import secrets; print(secrets.token_hex(4))')"
TEMP_DB="${VERIFY_DB_PREFIX}$(date -u +%s)_${RAND_SUFFIX}"

if ! "$PSQL_BIN" -X -q -w -v ON_ERROR_STOP=1 -v VERBOSITY=terse -v SHOW_CONTEXT=never \
  -d "$MAINT_DB" -c "CREATE DATABASE \"${TEMP_DB}\"" >"$SCRATCH_DIR/create.out" 2>"$SCRATCH_DIR/create.err"; then
  fail_verify "VERIFY-ERR-CREATE-DB: failed to create temporary verification database"
fi
DB_CREATED=1

# Step 7: Apply all migrations of the running release in lexical order (migrations/001..NNN*.sql, excluding rollback/).
MIG_FILES=()
while IFS= read -r mig; do
  [[ -n "$mig" ]] && MIG_FILES+=("$mig")
done < <("$PYTHON_BIN" -I - "$MIGRATIONS_DIR" <<'PY'
import os, re, sys
mig_dir = sys.argv[1]
files = sorted(f for f in os.listdir(mig_dir) if re.fullmatch(r"\d+.*\.sql", f) and os.path.isfile(os.path.join(mig_dir, f)))
if not files:
    raise SystemExit(1)
for f in files:
    print(os.path.join(mig_dir, f))
PY
)
if [[ "${#MIG_FILES[@]}" -eq 0 ]]; then
  fail_verify "VERIFY-ERR-NO-MIGRATIONS: no migration SQL files found"
fi

for mig in "${MIG_FILES[@]}"; do
  if ! "$PSQL_BIN" -X -q -w -v ON_ERROR_STOP=1 -v VERBOSITY=terse -v SHOW_CONTEXT=never \
    -d "$TEMP_DB" -f "$mig" >"$SCRATCH_DIR/mig.out" 2>"$SCRATCH_DIR/mig.err"; then
    fail_verify "VERIFY-ERR-MIGRATE: failed applying migration $(basename "$mig")"
  fi
done

# Step 8 (§3 step 3): Target tables + deploy/restore-plan.py classification & completeness gate.
TABLES_SQL="$("$PYTHON_BIN" -I "$RESTORE_PLAN" --tables-sql)"
if ! TARGET_TABLES="$("$PSQL_BIN" -X -q -At -w -v ON_ERROR_STOP=1 -d "$TEMP_DB" -c "$TABLES_SQL" 2>"$SCRATCH_DIR/tables.err")"; then
  fail_verify "VERIFY-ERR-TABLES-SQL: failed querying target tables"
fi

set +e
"$PG_RESTORE_BIN" --list "$ARCHIVE_COPY" >"$SCRATCH_DIR/archive.list" 2>"$SCRATCH_DIR/list.err"
LIST_RC=$?
set -e
if [[ "$LIST_RC" -ne 0 ]]; then
  fail_verify "VERIFY-ERR-PG-RESTORE-LIST: pg_restore --list failed"
fi

set +e
ARCHIVE_KIND="$("$PYTHON_BIN" -I "$RESTORE_PLAN" --tables "$TARGET_TABLES" <"$SCRATCH_DIR/archive.list" 2>"$SCRATCH_DIR/plan.err")"
PLAN_RC=$?
set -e
if [[ "$PLAN_RC" -ne 0 || ( "$ARCHIVE_KIND" != "post-023" && "$ARCHIVE_KIND" != "pre-023" ) ]]; then
  fail_verify "VERIFY-ERR-RESTORE-PLAN: archive rejected by deploy/restore-plan.py"
fi

MATCHED_TABLES="$("$PYTHON_BIN" -I - "$TARGET_TABLES" "$ARCHIVE_KIND" <<'PY'
import sys
tables_raw, kind = sys.argv[1:3]
wanted = {t.strip() for t in tables_raw.splitlines() if t.strip() and t.strip() != "public.schema_migrations"}
if kind == "pre-023":
    wanted -= {"public.source_revision_positions", "public.intake_thread_heads"}
print(len(wanted))
PY
)"

# Step 9 (§3 step 4): deploy/pre-restore.sql — target must be empty.
set +e
"$PSQL_BIN" -X -q -w -v ON_ERROR_STOP=1 -v VERBOSITY=terse -v SHOW_CONTEXT=never \
  -d "$TEMP_DB" -f "$PRE_RESTORE_SQL" >"$SCRATCH_DIR/pre.out" 2>"$SCRATCH_DIR/pre.err"
PRE_RC=$?
set -e
if [[ "$PRE_RC" -ne 0 ]]; then
  ERR_CODE="$(extract_restore_code "$SCRATCH_DIR/pre.err" "VERIFY-ERR-PRE-RESTORE")"
  fail_verify "$ERR_CODE"
fi

# Step 10 (§3 step 5): pg_restore with the exact 5 arguments from RUNBOOK-RESTORE-AFTER-023.md §3.
set +e
"$PG_RESTORE_BIN" --exit-on-error --single-transaction --data-only --no-owner --disable-triggers \
  -w -d "$TEMP_DB" "$ARCHIVE_COPY" >"$SCRATCH_DIR/restore.out" 2>"$SCRATCH_DIR/restore.err"
RESTORE_RC=$?
set -e
if [[ "$RESTORE_RC" -ne 0 ]]; then
  fail_verify "VERIFY-ERR-PG-RESTORE: pg_restore failed"
fi

# Step 11 (§3 step 6): pre-023 archives only — verify no positions carried, then re-apply migration 023.
if [[ "$ARCHIVE_KIND" == "pre-023" ]]; then
  PRE023_SQL="$("$PYTHON_BIN" -I "$RESTORE_PLAN" --pre-023-check-sql)"
  PRE023_COUNT="$("$PSQL_BIN" -X -q -At -w -v ON_ERROR_STOP=1 -d "$TEMP_DB" -c "$PRE023_SQL" 2>"$SCRATCH_DIR/pre023.err" || echo "err")"
  if [[ "$PRE023_COUNT" != "0" ]]; then
    fail_verify "VERIFY-ERR-PRE023-POSITIONS: pre-023 archive unexpectedly carries subject_thread_seq"
  fi
  if ! "$PSQL_BIN" -X -q -w -v ON_ERROR_STOP=1 -v VERBOSITY=terse -v SHOW_CONTEXT=never \
    -d "$TEMP_DB" -f "$MIGRATIONS_DIR/023_thread_order.sql" >"$SCRATCH_DIR/re023.out" 2>"$SCRATCH_DIR/re023.err"; then
    fail_verify "VERIFY-ERR-REAPPLY-023: failed re-applying migrations/023_thread_order.sql"
  fi
fi

# Step 12 (§3 step 7): deploy/post-restore.sql — verify triggers, thread numbering, foreign keys, and probe write.
set +e
"$PSQL_BIN" -X -q -At -w -v ON_ERROR_STOP=1 -v VERBOSITY=terse -v SHOW_CONTEXT=never \
  -d "$TEMP_DB" -c "SET libetech.archive_kind = '${ARCHIVE_KIND}'" -f - < "$POST_RESTORE_SQL" \
  >"$SCRATCH_DIR/post.out" 2>"$SCRATCH_DIR/post.err"
POST_RC=$?
set -e
if [[ "$POST_RC" -ne 0 ]]; then
  ERR_CODE="$(extract_restore_code "$SCRATCH_DIR/post.err" "VERIFY-ERR-POST-RESTORE")"
  fail_verify "$ERR_CODE"
fi

if ! "$PYTHON_BIN" -I - "$SCRATCH_DIR/post.out" "$ARCHIVE_KIND" <<'PY'
import json, sys
from pathlib import Path
out_file, expected_kind = sys.argv[1:3]
lines = [line.strip() for line in Path(out_file).read_text(encoding="utf-8", errors="replace").splitlines() if line.strip()]
if not lines:
    raise SystemExit(1)
try:
    obj = json.loads(lines[-1])
except ValueError:
    raise SystemExit(1)
if not isinstance(obj, dict) or obj.get("post_restore") != "pass" or obj.get("archive_kind") != expected_kind:
    raise SystemExit(1)
if "held_by_project" not in obj:
    raise SystemExit(1)
held = obj["held_by_project"]
if held is not None:
    if not isinstance(held, list):
        raise SystemExit(1)
    for item in held:
        if not isinstance(item, dict):
            raise SystemExit(1)
        for k in ("project_no", "revisions", "threads"):
            v = item.get(k)
            if isinstance(v, bool) or not isinstance(v, int) or v < 0:
                raise SystemExit(1)
PY
then
  fail_verify "VERIFY-ERR-POST-RESTORE-JSON: post-restore.sql did not return expected pass JSON"
fi

# Step 13 (S2): Explicitly drop temporary DB and verify it is gone BEFORE writing passed=true receipt.
"$PSQL_BIN" -X -q -w -d "$MAINT_DB" \
  -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '${TEMP_DB}' AND pid <> pg_backend_pid();" \
  >"$SCRATCH_DIR/drop_term.out" 2>"$SCRATCH_DIR/drop_term.err" || true

set +e
"$PSQL_BIN" -X -q -w -v ON_ERROR_STOP=1 -v VERBOSITY=terse -v SHOW_CONTEXT=never \
  -d "$MAINT_DB" -c "DROP DATABASE IF EXISTS \"${TEMP_DB}\" WITH (FORCE);" \
  >"$SCRATCH_DIR/drop.out" 2>"$SCRATCH_DIR/drop.err"
DROP_RC=$?
if [[ "$DROP_RC" -ne 0 ]]; then
  "$PSQL_BIN" -X -q -w -v ON_ERROR_STOP=1 -v VERBOSITY=terse -v SHOW_CONTEXT=never \
    -d "$MAINT_DB" -c "DROP DATABASE IF EXISTS \"${TEMP_DB}\";" \
    >"$SCRATCH_DIR/drop2.out" 2>"$SCRATCH_DIR/drop2.err"
  DROP_RC=$?
fi
set -e
if [[ "$DROP_RC" -ne 0 ]]; then
  fail_verify "VERIFY-ERR-DROP-TEMP-DB: failed to drop temporary verification database"
fi

set +e
STILL_EXISTS="$("$PSQL_BIN" -X -q -At -w -v ON_ERROR_STOP=1 -d "$MAINT_DB" \
  -c "SELECT 1 FROM pg_database WHERE datname = '${TEMP_DB}';" 2>"$SCRATCH_DIR/drop_chk.err")"
CHK_RC=$?
set -e
if [[ "$CHK_RC" -ne 0 || -n "${STILL_EXISTS// /}" ]]; then
  fail_verify "VERIFY-ERR-DROP-TEMP-DB: temporary verification database still exists after drop"
fi
DB_CREATED=0

# Step 14: Atomically write 0600 latest-restore-receipt.json matching backupReceiptSchema.
write_receipt "$ARCHIVE_NAME" "$ARCHIVE_SHA" "true" "$MATCHED_TABLES"
RECEIPT_WRITTEN=1
printf '{"event":"verify_backup_done","archiveName":"%s","archiveSha256":"%s","archiveKind":"%s","passed":true,"matchedTables":%s}\n' \
  "$ARCHIVE_NAME" "$ARCHIVE_SHA" "$ARCHIVE_KIND" "$MATCHED_TABLES"
