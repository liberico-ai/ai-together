"""OQ-72, step 1. Only run in an isolated, non-root, offline PG16 worker."""
import argparse
import contextlib
import datetime as dt
import fcntl
import hashlib
import io
import json
import os
import socket
from pathlib import Path
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import uuid
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[1]
DEPLOY = ROOT / "deploy"
SCOPE = DEPLOY / "offhost-scope.json"
MIGRATIONS = sorted((ROOT / "migrations").glob("[0-9]*.sql"))
RESTORE = [DEPLOY / name for name in ("pre-restore.sql", "restore-plan.py", "post-restore.sql")]
HELD = "analytics.tech_source_notes_held"
ENV = {"PATH": "/usr/lib/postgresql/16/bin:/usr/local/bin:/usr/bin:/bin",
       "LC_ALL": "C.UTF-8", "PGTZ": "UTC", "PGUSER": "postgres", "PGPORT": "5432",
       "PGOPTIONS": "-c client_min_messages=warning -c statement_timeout=60000"}
STAGE = "inputs"


def require(condition):
    if not condition:
        raise ValueError(STAGE)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def file_sha(path):
    with path.open("rb") as src:
        return hashlib.file_digest(src, "sha256").hexdigest()


def tree_hash(files):
    return sha("".join(f"{p.relative_to(ROOT)}\0{file_sha(p)}\n" for p in files).encode())


def check_dir(path):
    require(path.is_absolute() and path.resolve(strict=True) == path)
    st = path.lstat()
    require(stat.S_ISDIR(st.st_mode) and stat.S_IMODE(st.st_mode) == 0o700 and st.st_uid == os.getuid())


def fingerprint(st):
    return (st.st_dev, st.st_ino, st.st_size, st.st_ctime_ns, st.st_mtime_ns)


@contextlib.contextmanager
def pinned(path, maximum, *, lock=False):
    check_dir(path.parent)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as src:
        st = os.fstat(src.fileno())
        require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and st.st_uid == os.getuid()
                and stat.S_IMODE(st.st_mode) == 0o600 and (lock or 0 < st.st_size <= maximum))
        if lock:
            fcntl.flock(src, fcntl.LOCK_SH | fcntl.LOCK_NB)
        yield src
        require(fingerprint(st) == fingerprint(os.fstat(src.fileno())) == fingerprint(path.lstat()))
        check_dir(path.parent)


def snapshot(args, work):
    archive = args.archive
    m = re.fullmatch(r"libetech-ai-os-(\d{8}T\d{6}Z)(?:-(?:0[1-9]|[1-9][0-9]))?\.dump", archive.name)
    require(m and m[1] == args.snapshot_utc)
    dt.datetime.strptime(m[1], "%Y%m%dT%H%M%SZ")
    with pinned(args.recipient_file, 4096) as pub:
        raw = pub.read()
        require(sha(raw) == args.recipient_sha256 and re.fullmatch(
            rb"age1(?:[a-z0-9]{58}|pq1[a-z0-9]{1952})\n", raw))
        # -r accepts exactly one native public key. Never re-open a mutable recipients file.
        recipient = raw[:-1].decode("ascii")
    with pinned(archive.parent / ".backup.lock", 0, lock=True), \
         pinned(archive, 512 << 20) as dump, pinned(Path(str(archive) + ".sha256"), 512) as side:
        target = work / "input.dump"
        with target.open("xb") as dst:
            shutil.copyfileobj(dump, dst, 1024 * 1024)
        checksum = side.read()
    digest = file_sha(target)
    require(checksum == f"{digest}  {archive.name}\n".encode())
    return target, digest, recipient


def run(*args, data=b"", output=subprocess.PIPE, timeout=150):
    result = subprocess.run(args, input=data, stdout=output, stderr=subprocess.DEVNULL,
                            env=ENV, check=True, timeout=timeout)
    return result.stdout


def sql(db, *opts):
    return run("psql", "-XwqAt", "-v", "ON_ERROR_STOP=1", "-d", db, *opts).decode().strip()


@contextlib.contextmanager
def cluster(work):
    data = work / "db"
    ENV.update(PGHOST=str(work), HOME=str(work))
    run("initdb", "-D", data, "--no-locale", "-E", "UTF8", "--auth-local=trust", "--auth-host=reject")
    control = ("pg_ctl", "-D", data, "-w", "-t", "45")
    try:
        run(*control, "-l", work / "local.log", "-o", f"-F -h '' -k {work} -c unix_socket_permissions=0700", "start")
        require(sql("postgres", "-c", "SHOW listen_addresses") == "")
        require(sql("postgres", "-c", "SELECT current_setting('server_version_num')::int / 10000") == "16")
        sql("postgres", "-c", "CREATE DATABASE pristine")
        sql("pristine", *[arg for path in MIGRATIONS for arg in ("-f", path)])
        require(sql("pristine", "-c", "SELECT count(*) FROM public.schema_migrations") == "33")
        yield
    finally:
        if (data / "postmaster.pid").exists():
            run(*control, "-m", "immediate", "stop")
        require(not (data / "postmaster.pid").exists())


def dump(db, path):
    run("pg_dump", "-Fc", "--data-only", "--exclude-table-data=public.schema_migrations",
        "-w", "-d", db, "-f", path)


def plan(*args, data=b""):
    return run(sys.executable, "-IB", DEPLOY / "restore-plan.py", *args, data=data).decode().strip()


class Verified(NamedTuple):
    payload: bytes
    digest: str
    identity: tuple
    omitted: int


def shape(path, policy, payload=None):
    tables = policy["tables"]
    files = (path,) if payload is None else ()
    if payload is None:
        with path.open("rb") as stream:
            require(stream.read(5) == b"PGDMP")
    else:
        require(payload.startswith(b"PGDMP"))
    listing = run("pg_restore", "--list", *files, data=payload or b"")
    require(plan("--tables", "\n".join(tables), data=listing) == "post-023")
    records = [re.fullmatch(r"\d+;\s+\d+\s+\d+\s+(TABLE DATA|SEQUENCE SET) (\w+) (\w+) \S+", line)
               for line in listing.decode().splitlines() if line and not line.startswith(";")]
    require(all(records))
    for kind, names in (("TABLE DATA", tables), ("SEQUENCE SET", policy["sequences"])):
        require(sorted(f"{r[2]}.{r[3]}" for r in records if r[1] == kind) == sorted(names))

    # Compare exact COPY column lists with a fresh V4 dump from the pinned migrations.
    # A successful restore alone would silently default a missing nullable column.
    with tempfile.TemporaryFile(dir=path.parent) as stream:
        run("pg_restore", "--data-only", "--file=-", *files, data=payload or b"", output=stream)
        stream.seek(0)
        headers = sorted(line for line in stream if line.startswith(b"COPY ") and line.endswith(b" FROM stdin;\n"))
    require(len(headers) == len(tables))
    return headers


def restore(db, path, policy, expected, payload=None):
    require(shape(path, policy, payload) == expected)
    sql("postgres", "-c", f"CREATE DATABASE {db} TEMPLATE pristine")
    sql(db, "-f", DEPLOY / "pre-restore.sql")
    files = (path,) if payload is None else ()
    run("pg_restore", *plan("--pg-restore-args").split(), "-w", "-d", db, *files, data=payload or b"")
    answer = json.loads(sql(db, "-c", "SET libetech.archive_kind = 'post-023'",
                            "-f", DEPLOY / "post-restore.sql"))
    require(answer["post_restore"] == "pass" and answer["archive_kind"] == "post-023"
            and answer["thread_order"] == "checked")


def projection(db, policy, tenant):
    require(sql(db, "-v", f"tenant={tenant}", "-f", DEPLOY / "offhost-check.sql") == "scope-checked")
    # Preserve multiplicity and ignore physical ordering. Data and individual row hashes stay local.
    queries = []
    for table in policy["tables"]:
        clause = "WHERE false" if table == HELD else ""
        queries.append(f"""
            SELECT '{table}', count(*),
              encode(sha256(convert_to(coalesce(string_agg(h,'' ORDER BY h COLLATE "C"),''),'UTF8')),'hex')
            FROM (SELECT encode(sha256(convert_to(to_jsonb(t)::text,'UTF8')),'hex') h
                  FROM {table} t {clause}) AS rows""")
    for seq in policy["sequences"]:
        queries.append(f"SELECT '{seq}', last_value, is_called::text FROM {seq}")
    query = 'SELECT * FROM (' + ' UNION ALL '.join(queries) + ') AS checks(object,n,d) ORDER BY object COLLATE "C"'
    return sql(db, "-c", query)


def prepare(work, source, policy, args):
    global STAGE
    STAGE = "schema"
    require(len(policy["tables"]) == 81 and policy["emptyTable"] == HELD and policy["postgres"] == 16)
    require(tree_hash(MIGRATIONS) == policy["migrationsSha256"])
    with cluster(work):
        tables = sql("pristine", "-c", plan("--tables-sql")).splitlines()
        require(sorted(tables) == sorted(policy["tables"] + ["public.schema_migrations"]))
        dump("pristine", work / "baseline.dump")
        expected = shape(work / "baseline.dump", policy)
        STAGE = "source-restore"
        restore("original", source, policy, expected)
        STAGE = "scope"
        before = projection("original", policy, args.tenant)
        STAGE = "review"
        require(sha(before.encode()) == args.review_sha256)
        removed = int(sql("original", "-c", f"SELECT count(*) FROM {HELD}"))
        STAGE = "projection"
        # The only table emptied is in a disposable second database. Never edit the V4 source.
        sql("postgres", "-c", "CREATE DATABASE scoped TEMPLATE original")
        sql("scoped", "-c", f"TRUNCATE TABLE ONLY {HELD}")
        export = work / "liberico.dump"
        dump("scoped", export)
        STAGE = "export-restore"
        # The exact immutable bytes restored here are the only bytes eligible for encryption.
        with pinned(export, 512 << 20) as src:
            identity = fingerprint(os.fstat(src.fileno()))
            payload = src.read()
            require(len(payload) == identity[2])
        checked = Verified(payload, sha(payload), identity, removed)
        restore("reloaded", export, policy, expected, checked.payload)
        require(sql("reloaded", "-c", f"SELECT count(*) FROM {HELD}") == "0")
        require(projection("reloaded", policy, args.tenant) == before)
        require(int(sql("original", "-c", f"SELECT count(*) FROM {HELD}")) == removed)
        STAGE = "cleanup"
    return export, checked


def sync(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def check_export(export, checked):
    with pinned(export, 512 << 20) as src:
        require(fingerprint(os.fstat(src.fileno())) == checked.identity)
        require(hashlib.file_digest(src, "sha256").hexdigest() == checked.digest)


def seal(out, export, checked, recipient, policy, args, reference):
    check_export(export, checked)
    manifest = {
        "id": reference, "snapshotUtc": args.snapshot_utc, "format": "V4/post-023",
        "policy": policy["version"], "policySha256": tree_hash([SCOPE, DEPLOY / "offhost-check.sql"]),
        "tables": len(policy["tables"]), "sha256": checked.digest, "bytes": len(checked.payload),
        "release": json.loads((ROOT / "package.json").read_bytes())["version"],
        "restoreSha256": tree_hash(MIGRATIONS + RESTORE),
    }
    # No pathname hand-off to tar or age. Check the actual archived member before sealing.
    encrypted = out / f"{reference}.age"
    with io.BytesIO() as bundle:
        with tarfile.open(fileobj=bundle, mode="w", format=tarfile.USTAR_FORMAT) as tar:
            for name, data in (("manifest.json", json.dumps(manifest, sort_keys=True).encode()),
                               ("liberico.dump", checked.payload)):
                member = tarfile.TarInfo(name)
                member.mode = 0o600
                member.size = len(data)
                tar.addfile(member, io.BytesIO(data))
        bundle.seek(0)
        with tarfile.open(fileobj=bundle, mode="r:") as tar:
            member = tar.getmember("liberico.dump")
            require(member.size == manifest["bytes"])
            with tar.extractfile(member) as src:
                require(hashlib.file_digest(src, "sha256").hexdigest() == checked.digest)
        run("age", "-r", recipient, "-o", encrypted, data=bundle.getvalue())
    check_export(export, checked)
    with encrypted.open("rb") as f:
        require(f.readline() == b"age-encryption.org/v1\n")
    os.chmod(encrypted, 0o600)
    sync(encrypted)
    digest = file_sha(encrypted)
    sidecar = out / f"{reference}.age.sha256"
    with sidecar.open("x") as f:
        f.write(f"{digest}  {encrypted.name}\n")
    sync(sidecar)
    sync(out)
    require(file_sha(encrypted) == digest)
    return {"id": reference, "bytes": encrypted.stat().st_size, "cipherSha256": digest,
            "snapshotUtc": args.snapshot_utc, "exportSha256": manifest["sha256"],
            "policy": manifest["policy"], "tables": manifest["tables"]}


class Options(argparse.ArgumentParser):
    def error(self, message):
        # Do not echo untrusted CLI values on parse errors.
        raise ValueError(STAGE)


def main():
    global STAGE
    os.umask(0o077)
    require(sys.flags.isolated and os.getuid() == os.geteuid() != 0 and os.environ.get("LIBETECH_OFFHOST_PREPARE") == "1"
            and os.environ.get("LIBETECH_OFFHOST_SEND", "0") == "0")
    parser = Options(allow_abbrev=False, exit_on_error=False)
    for name in ("archive", "recipient-file", "output-dir"):
        parser.add_argument("--" + name, type=Path, required=True)
    for name in ("tenant", "snapshot-utc", "recipient-sha256", "review-sha256"):
        parser.add_argument("--" + name, required=True)
    args = parser.parse_args()
    require(str(uuid.UUID(args.tenant)) == args.tenant)
    require(re.fullmatch(r"[0-9a-f]{64}", args.review_sha256))
    check_dir(args.output_dir)
    require(args.archive.parent != args.recipient_file.parent)
    for parent in (args.archive.parent, args.recipient_file.parent):
        require(not parent.is_relative_to(args.output_dir) and not args.output_dir.is_relative_to(parent))
    STAGE = "isolation"
    # Docker network=none may expose dormant tunnel devices. Reject any UP link except loopback.
    require(not any(name != "lo" and int(Path(f"/sys/class/net/{name}/flags").read_text(), 16) & 1
                    for _, name in socket.if_nameindex()))
    require(any(line.split()[4] == "/tmp" and " - tmpfs " in line
                for line in Path("/proc/self/mountinfo").read_text().splitlines()))
    policy = json.loads(SCOPE.read_bytes())
    reference = secrets.token_hex(16)
    staged = Path(tempfile.mkdtemp(prefix=".preparing-", dir=args.output_dir))
    try:
        with tempfile.TemporaryDirectory(prefix="oq72-", dir="/tmp") as directory:
            work = Path(directory)
            STAGE = "inputs"
            source, digest, recipient = snapshot(args, work)
            export, checked = prepare(work, source, policy, args)
            STAGE = "encryption"
            receipt = seal(staged, export, checked, recipient, policy, args, reference)
            removed = checked.omitted
            del checked
            STAGE = "cleanup"
        require(not work.exists())
        STAGE = "publish-local"
        # A single same-filesystem rename makes the pair visible together after scratch cleanup.
        target = args.output_dir / reference
        require(not os.path.lexists(target))
        staged.rename(target)
        sync(args.output_dir)
        print(json.dumps(dict(receipt, sourceSha256=digest, omitted=removed, ok=True)))
    finally:
        if staged.exists():
            shutil.rmtree(staged)


if __name__ == "__main__":
    try:
        main()
    except (Exception, KeyboardInterrupt):
        # pg_restore, psql, age and OS errors may contain row contents, paths or identities.
        print(json.dumps({"ok": False, "stage": STAGE}), file=sys.stderr)
        sys.exit(1)
