#!/usr/bin/env bash
# Periodic PostgreSQL logical backup for LibeTech AI OS (GV-11 · V4 · B1).
# Runs docs/RUNBOOK-RESTORE-AFTER-023.md §2 exactly:
#   pg_dump -Fc --data-only --exclude-table-data=public.schema_migrations
# Atomic 0600 publish (.sha256 before .dump), free-space pre-check, retention after verify,
# refuses symlink or Hermes scan-path backup directories, and never logs credentials or DB rows.
set -euo pipefail
umask 0077

PYTHON_BIN="${LIBETECH_PYTHON_BIN:-python3}"
BACKUP_DIR="${LIBETECH_BACKUP_DIR:-/home/iptech/.local/share/libetech-ai-os/backups}"
BACKUP_KEEP="${LIBETECH_BACKUP_KEEP:-7}"
BACKUP_PREFIX="${LIBETECH_BACKUP_PREFIX:-libetech-ai-os}"
MIN_FREE_EXPLICIT="${LIBETECH_BACKUP_MIN_FREE_BYTES:-}"
MIN_FREE_DEFAULT="536870912"
HERMES_SCAN_DIRS_EXTRA="${LIBETECH_HERMES_SCAN_DIRS:-}"

log_err() {
  printf '%s\n' "$1" >&2
}

if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
  log_err "BACKUP-ERR-PYTHON: python3 executable not found"
  exit 1
fi

# Resolve PostgreSQL binaries (prefers explicit LIBETECH_PG_BIN_DIR, then d1-ai1 pgroot, then PATH).
PG_DUMP_BIN=""
if [[ -n "${LIBETECH_PG_BIN_DIR:-}" ]]; then
  PG_DUMP_BIN="${LIBETECH_PG_BIN_DIR%/}/pg_dump"
elif [[ -x "/home/iptech/.local/share/libetech-ai-os/pgroot/usr/lib/postgresql/16/bin/pg_dump" ]]; then
  PG_DUMP_BIN="/home/iptech/.local/share/libetech-ai-os/pgroot/usr/lib/postgresql/16/bin/pg_dump"
  if [[ -d "/home/iptech/.local/share/libetech-ai-os/pgroot/usr/lib/x86_64-linux-gnu" ]]; then
    export LD_LIBRARY_PATH="/home/iptech/.local/share/libetech-ai-os/pgroot/usr/lib/x86_64-linux-gnu${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
  fi
else
  PG_DUMP_BIN="$(command -v pg_dump || true)"
fi

if [[ -z "$PG_DUMP_BIN" || ! -x "$PG_DUMP_BIN" ]]; then
  log_err "BACKUP-ERR-PGDUMP-BIN: pg_dump binary not found or not executable"
  exit 1
fi

if [[ -n "${LIBETECH_PG_LIB_DIR:-}" && -d "${LIBETECH_PG_LIB_DIR}" ]]; then
  export LD_LIBRARY_PATH="${LIBETECH_PG_LIB_DIR}${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
fi

SCRATCH_DIR="$(mktemp -d)"
chmod 0700 "$SCRATCH_DIR"
LOCK_DIR=""
LOCK_HELD=0
TMP_DUMP=""
TMP_SHA=""
FINAL_DUMP=""
FINAL_SHA=""
PUBLISHED=0

cleanup() {
  if [[ -n "$TMP_DUMP" && -e "$TMP_DUMP" ]]; then
    rm -f "$TMP_DUMP" >/dev/null 2>&1 || true
  fi
  if [[ -n "$TMP_SHA" && -e "$TMP_SHA" ]]; then
    rm -f "$TMP_SHA" >/dev/null 2>&1 || true
  fi
  if [[ "$PUBLISHED" -eq 0 && -n "$FINAL_SHA" && -e "$FINAL_SHA" && ! -e "$FINAL_DUMP" ]]; then
    rm -f "$FINAL_SHA" >/dev/null 2>&1 || true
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
trap 'exit 130' INT
trap 'exit 143' TERM

# Step 1: Validate inputs, backup dir safety (reject symlink & Hermes scan paths), prepare 0700 dir.
"$PYTHON_BIN" -I - "$BACKUP_DIR" "$BACKUP_KEEP" "$BACKUP_PREFIX" "$MIN_FREE_EXPLICIT" "$MIN_FREE_DEFAULT" "$HERMES_SCAN_DIRS_EXTRA" <<'PY'
import os, re, stat, sys
from pathlib import Path

backup_dir_raw, keep_raw, prefix, min_free_explicit, min_free_default, extra_hermes = sys.argv[1:7]
backup_dir_raw = backup_dir_raw.rstrip("/") or "/" if backup_dir_raw else ""

if not re.fullmatch(r"[A-Za-z0-9._-]{1,40}", prefix):
    sys.stderr.write("BACKUP-ERR-PREFIX: invalid LIBETECH_BACKUP_PREFIX\n")
    raise SystemExit(2)

if not re.fullmatch(r"\d+", keep_raw) or int(keep_raw) < 2 or int(keep_raw) > 365:
    sys.stderr.write("BACKUP-ERR-INVALID-KEEP: LIBETECH_BACKUP_KEEP must be an integer between 2 and 365\n")
    raise SystemExit(2)

for label, val in (("min_free_explicit", min_free_explicit), ("min_free_default", min_free_default)):
    if val and (not re.fullmatch(r"\d+", val) or int(val) < 1):
        sys.stderr.write(f"BACKUP-ERR-CONFIG: invalid {label}\n")
        raise SystemExit(2)

if not backup_dir_raw or not os.path.isabs(backup_dir_raw):
    sys.stderr.write("BACKUP-ERR-DIR: LIBETECH_BACKUP_DIR must be an absolute path\n")
    raise SystemExit(2)

backup_path = Path(backup_dir_raw)
if backup_path.is_symlink():
    sys.stderr.write("BACKUP-ERR-DIR-SYMLINK: backup directory must not be a symlink\n")
    raise SystemExit(2)

# Check that no non-existing leaf component is itself a symlink
cur = backup_path
while not cur.exists() and cur != cur.parent:
    if cur.is_symlink():
        sys.stderr.write("BACKUP-ERR-DIR-SYMLINK: backup directory path contains a symlink\n")
        raise SystemExit(2)
    cur = cur.parent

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

backup_real = os.path.realpath(backup_dir_raw)
for fpath in forbidden_raw:
    f_real = os.path.realpath(fpath)
    try:
        common = os.path.commonpath([backup_real, f_real])
    except ValueError:
        continue
    if common == f_real or common == backup_real:
        sys.stderr.write("BACKUP-ERR-HERMES-PATH: backup directory overlaps a Hermes root or plugin scan path\n")
        raise SystemExit(2)

if backup_path.exists():
    st = os.lstat(backup_path)
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
        sys.stderr.write("BACKUP-ERR-DIR: backup path exists and is not a regular directory\n")
        raise SystemExit(2)
    try:
        os.chmod(backup_path, 0o700)
    except OSError:
        sys.stderr.write("BACKUP-ERR-DIR-PERMS: cannot enforce mode 0700 on backup directory\n")
        raise SystemExit(2)
    st_after = os.lstat(backup_path)
    if stat.S_IMODE(st_after.st_mode) & 0o077:
        sys.stderr.write("BACKUP-ERR-DIR-PERMS: backup directory must be mode 0700\n")
        raise SystemExit(2)
else:
    backup_path.mkdir(parents=True, mode=0o700, exist_ok=True)
    os.chmod(backup_path, 0o700)
PY

# Step 2: Acquire atomic per-directory lock with stale-lock recovery (S6).
LOCK_DIR="$BACKUP_DIR/.backup.lock.d"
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
      log_err "BACKUP-WARN-STALE-LOCK: removed stale lock from dead process"
      continue
    elif [[ "$status" == "retry" ]]; then
      continue
    else
      log_err "BACKUP-ERR-LOCKED: another backup run holds the directory lock"
      LOCK_DIR=""
      return 1
    fi
  done
  log_err "BACKUP-ERR-LOCKED: another backup run holds the directory lock"
  LOCK_DIR=""
  return 1
}
if ! acquire_lock; then
  exit 1
fi

# Step 3: Resolve PostgreSQL connection without placing passwords in argv or logs (S3: fail-closed URL parse, never tracebacks).
PG_ENV_FILE="$SCRATCH_DIR/pg.env"
PG_PASS_TMP="$SCRATCH_DIR/pgpass"
"$PYTHON_BIN" -I - "$PG_ENV_FILE" "$PG_PASS_TMP" <<'PY'
import os, shlex, stat, sys
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

env_out, pgpass_tmp = sys.argv[1:3]

url = os.environ.get("LIBETECH_BACKUP_DATABASE_URL", "").strip()
url_file = os.environ.get("LIBETECH_BACKUP_DATABASE_URL_FILE", "").strip()
if not url and url_file:
    p = Path(url_file)
    try:
        st = os.lstat(p)
    except OSError:
        sys.stderr.write("BACKUP-ERR-DB-CONFIG: LIBETECH_BACKUP_DATABASE_URL_FILE is unreadable\n")
        raise SystemExit(2)
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode) or (stat.S_IMODE(st.st_mode) & 0o077):
        sys.stderr.write("BACKUP-ERR-DB-PERMS: LIBETECH_BACKUP_DATABASE_URL_FILE must be a regular 0600 file\n")
        raise SystemExit(2)
    try:
        url = p.read_text(encoding="utf-8").strip()
    except OSError:
        sys.stderr.write("BACKUP-ERR-DB-CONFIG: LIBETECH_BACKUP_DATABASE_URL_FILE is unreadable\n")
        raise SystemExit(2)

existing_pgpass = os.environ.get("PGPASSFILE", "").strip()
if existing_pgpass:
    pp = Path(existing_pgpass)
    try:
        st = os.lstat(pp)
    except OSError:
        sys.stderr.write("BACKUP-ERR-PGPASS: PGPASSFILE is unreadable\n")
        raise SystemExit(2)
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode) or (stat.S_IMODE(st.st_mode) & 0o077):
        sys.stderr.write("BACKUP-ERR-PGPASS-PERMS: PGPASSFILE must be a regular 0600 file\n")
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
        sys.stderr.write("BACKUP-ERR-DB-URL: invalid PostgreSQL connection URL\n")
        raise SystemExit(2)

    if host:
        exports["PGHOST"] = host
    exports["PGPORT"] = port
    if user:
        exports["PGUSER"] = user
    if sslmode:
        exports["PGSSLMODE"] = sslmode
    exports["PGDATABASE"] = dbname
    if password is not None:
        def esc(v: str) -> str:
            return v.replace("\\", "\\\\").replace(":", "\\:")
        pgpass_host = "*" if (not host or host.startswith("/")) else host
        line = f"{esc(pgpass_host)}:{esc(port)}:{esc(dbname)}:{esc(user or '*')}:{esc(password)}\n"
        fd = os.open(pgpass_tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        try:
            os.write(fd, line.encode("utf-8"))
            os.fsync(fd)
        finally:
            os.close(fd)
        exports["PGPASSFILE"] = pgpass_tmp
else:
    if not os.environ.get("PGDATABASE", "").strip():
        sys.stderr.write("BACKUP-ERR-DB-CONFIG: set LIBETECH_BACKUP_DATABASE_URL, LIBETECH_BACKUP_DATABASE_URL_FILE, or PGDATABASE\n")
        raise SystemExit(2)

lines = [f"export {k}={shlex.quote(v)}" for k, v in exports.items()]
fd = os.open(env_out, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
try:
    os.write(fd, ("\n".join(lines) + ("\n" if lines else "")).encode("utf-8"))
    os.fsync(fd)
finally:
    os.close(fd)
PY

# shellcheck disable=SC1090
source "$PG_ENV_FILE"
unset LIBETECH_BACKUP_DATABASE_URL LIBETECH_BACKUP_DATABASE_URL_FILE

# Step 4: Pre-dump free space check (>= 2x latest archive size, or configured min free bytes) + choose unique UTC archive name.
PLAN_OUT="$("$PYTHON_BIN" -I - "$BACKUP_DIR" "$BACKUP_PREFIX" "$MIN_FREE_EXPLICIT" "$MIN_FREE_DEFAULT" <<'PY'
import datetime, os, re, secrets, stat, sys

backup_dir, prefix, min_free_explicit, min_free_default = sys.argv[1:5]
safe_re = re.compile(r"^[A-Za-z0-9._-]+\.(?:dump|sql\.gz|tar\.gz)$")

latest_mtime = -1
latest_name = ""
latest_size = 0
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
    if (st.st_mtime_ns, entry) > (latest_mtime, latest_name):
        latest_mtime = st.st_mtime_ns
        latest_name = entry
        latest_size = st.st_size

vfs = os.statvfs(backup_dir)
free_bytes = vfs.f_bavail * vfs.f_frsize
if latest_size > 0:
    required_bytes = 2 * latest_size
    if min_free_explicit:
        required_bytes = max(required_bytes, int(min_free_explicit))
else:
    required_bytes = int(min_free_explicit) if min_free_explicit else int(min_free_default)

if free_bytes < required_bytes:
    sys.stderr.write(
        f"BACKUP-ERR-LOW-SPACE: free_bytes={free_bytes} < required_bytes={required_bytes}\n"
    )
    raise SystemExit(2)

stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
archive_name = f"{prefix}-{stamp}.dump"
if os.path.lexists(os.path.join(backup_dir, archive_name)) or os.path.lexists(os.path.join(backup_dir, archive_name + ".sha256")):
    chosen = None
    for seq in range(1, 100):
        cand = f"{prefix}-{stamp}-{seq:02d}.dump"
        if not os.path.lexists(os.path.join(backup_dir, cand)) and not os.path.lexists(os.path.join(backup_dir, cand + ".sha256")):
            chosen = cand
            break
    if not chosen:
        sys.stderr.write("BACKUP-ERR-NAME-COLLISION: too many backups within the same UTC second\n")
        raise SystemExit(2)
    archive_name = chosen

nonce = secrets.token_hex(6)
print(f"{archive_name}\t{nonce}")
PY
)"

IFS=$'\t' read -r ARCHIVE_NAME NONCE <<< "$PLAN_OUT"
TMP_DUMP="$BACKUP_DIR/.tmp.${ARCHIVE_NAME}.$$.${NONCE}.dump.part"
TMP_SHA="$BACKUP_DIR/.tmp.${ARCHIVE_NAME}.$$.${NONCE}.sha256.part"
FINAL_DUMP="$BACKUP_DIR/$ARCHIVE_NAME"
FINAL_SHA="$BACKUP_DIR/${ARCHIVE_NAME}.sha256"

# Step 5: Exact §2 logical dump command (never add -t, -T, or any extra --exclude-table-data).
set +e
"$PG_DUMP_BIN" -Fc --data-only --exclude-table-data=public.schema_migrations -w -f "$TMP_DUMP" 2>"$SCRATCH_DIR/pg_dump.err"
PG_DUMP_RC=$?
set -e
if [[ "$PG_DUMP_RC" -ne 0 ]]; then
  log_err "BACKUP-ERR-PGDUMP: pg_dump failed (exit=${PG_DUMP_RC})"
  exit "$PG_DUMP_RC"
fi

# Step 6: fsync dump, compute SHA-256, publish .sha256 BEFORE .dump atomically (0600), verify, then prune older pairs.
SUMMARY_JSON="$("$PYTHON_BIN" -I - "$BACKUP_DIR" "$ARCHIVE_NAME" "$TMP_DUMP" "$TMP_SHA" "$FINAL_DUMP" "$FINAL_SHA" "$BACKUP_PREFIX" "$BACKUP_KEEP" <<'PY'
import hashlib, json, os, re, stat, sys

backup_dir, archive_name, tmp_dump, tmp_sha, final_dump, final_sha, prefix, keep_raw = sys.argv[1:9]
keep = int(keep_raw)

def fsync_dir(path: str) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)

def sha256_regular(path: str) -> tuple[str, int]:
    st = os.lstat(path)
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        raise RuntimeError("BACKUP-ERR-TEMP-TYPE: dump file is not a regular file")
    h = hashlib.sha256()
    total = 0
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(1 << 20)
            if not chunk:
                break
            h.update(chunk)
            total += len(chunk)
    return h.hexdigest(), total

# Enforce 0600 and fsync temp dump before hashing.
try:
    st_tmp = os.lstat(tmp_dump)
except OSError:
    sys.stderr.write("BACKUP-ERR-NO-DUMP: temporary dump file missing after pg_dump\n")
    raise SystemExit(1)

if stat.S_ISLNK(st_tmp.st_mode) or not stat.S_ISREG(st_tmp.st_mode) or st_tmp.st_size <= 0:
    sys.stderr.write("BACKUP-ERR-EMPTY-DUMP: pg_dump produced an empty or invalid file\n")
    raise SystemExit(1)

os.chmod(tmp_dump, 0o600)
fd_dump = os.open(tmp_dump, os.O_RDWR | os.O_NOFOLLOW)
try:
    os.fsync(fd_dump)
finally:
    os.close(fd_dump)

sha_hex, size_bytes = sha256_regular(tmp_dump)
if size_bytes <= 0 or not re.fullmatch(r"[a-f0-9]{64}", sha_hex):
    sys.stderr.write("BACKUP-ERR-HASH: failed to compute SHA-256 for dump\n")
    raise SystemExit(1)

for target in (final_sha, final_dump):
    if os.path.islink(target):
        sys.stderr.write("BACKUP-ERR-TARGET-SYMLINK: target backup path is a symlink\n")
        raise SystemExit(1)

# Write .sha256 temp file (0600 + fsync), publish .sha256 BEFORE .dump so observer never sees .dump without .sha256.
sha_line = f"{sha_hex}  {archive_name}\n".encode("utf-8")
fd_sha = os.open(tmp_sha, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
try:
    os.write(fd_sha, sha_line)
    os.fsync(fd_sha)
finally:
    os.close(fd_sha)

os.replace(tmp_sha, final_sha)
fsync_dir(backup_dir)
os.replace(tmp_dump, final_dump)
fsync_dir(backup_dir)

# Independent post-publish verification before any retention deletion.
verified_sha, verified_size = sha256_regular(final_dump)
with open(final_sha, "r", encoding="utf-8") as fh:
    sidecar_raw = fh.read().strip()
sidecar_match = re.match(r"^([a-f0-9]{64})(?:\s|$)", sidecar_raw)
if not sidecar_match or sidecar_match.group(1) != verified_sha or verified_size != size_bytes:
    for p_bad in (final_dump, final_sha):
        try:
            os.unlink(p_bad)
        except OSError:
            pass
    sys.stderr.write("BACKUP-ERR-POST-VERIFY: published archive SHA-256 verification failed\n")
    raise SystemExit(1)

# Prune ONLY older managed archives matching <prefix>-YYYYMMDDTHHMMSSZ[-NN].dump (pairs of .dump + .sha256).
managed_re = re.compile(rf"^{re.escape(prefix)}-[0-9]{{8}}T[0-9]{{6}}Z(?:-[0-9]{{2,4}})?\.dump$")
managed = []
for entry in os.listdir(backup_dir):
    if not managed_re.fullmatch(entry):
        continue
    full = os.path.join(backup_dir, entry)
    try:
        st = os.lstat(full)
    except OSError:
        continue
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        continue
    managed.append((st.st_mtime_ns, entry, full))

managed.sort(key=lambda item: (item[0], item[1]), reverse=True)
protected = {archive_name}
for _, name, _ in managed:
    if len(protected) >= keep:
        break
    protected.add(name)

pruned = 0
for _, name, full in managed:
    if name in protected:
        continue
    sha_pair = full + ".sha256"
    try:
        os.unlink(full)
    except FileNotFoundError:
        pass
    try:
        st_pair = os.lstat(sha_pair)
        if not stat.S_ISLNK(st_pair.st_mode) and stat.S_ISREG(st_pair.st_mode):
            os.unlink(sha_pair)
    except FileNotFoundError:
        pass
    pruned += 1

if pruned > 0:
    fsync_dir(backup_dir)

print(json.dumps({
    "event": "backup_db_done",
    "archiveName": archive_name,
    "sizeBytes": verified_size,
    "archiveSha256": verified_sha,
    "kept": min(len(managed), len(protected)),
    "pruned": pruned,
}, separators=(",", ":")))
PY
)"
PUBLISHED=1
printf '%s\n' "$SUMMARY_JSON"
