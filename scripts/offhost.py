"""Publish a byte-for-byte V4 dump for private SSH pull. No cloud, database or SSH client."""
from contextlib import contextmanager, ExitStack
import signal
import datetime as dt
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile
import time

BASE = Path.home() / ".local/share/libetech-ai-os"
CONFIG = BASE / "config"
BACKUPS = BASE / "backups"
OUT = BASE / "backups-offhost"
NAME = re.compile(r"libetech-ai-os-([0-9]{8}T[0-9]{6}Z)(?:-(0[1-9]|[1-9][0-9]))?\.dump")
PART = re.compile(rf"({NAME.pattern})(?:\.sha256|\.meta\.json)?")
SHA = re.compile("[0-9a-f]{64}")
LIMIT = 512 * 1024**2
TTL = 72 * 3600
DEVICE = "pull-01"
ERROR = b"OFFHOST_DENIED\n"


def require(ok):
    if not ok:
        raise ValueError()


def stamp(name):
    match = NAME.fullmatch(name)
    require(match)
    captured = dt.datetime.strptime(match[1], "%Y%m%dT%H%M%SZ").replace(tzinfo=dt.timezone.utc)
    require(captured.timestamp() <= time.time() + 60)
    return int(captured.timestamp()), int(match[2] or 0)


def iso():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def directory(folder):
    info = folder.lstat()
    require(folder.is_absolute() and folder.resolve() == folder and stat.S_ISDIR(info.st_mode)
            and info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o700)


def opened(path, cap, empty=False):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and
                (0 if empty else 1) <= info.st_size <= cap)
        require(info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o600)
        return os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise


def read(path, cap):
    with opened(path, cap) as stream:
        data = stream.read(cap + 1)
        require(0 < len(data) <= cap and len(data) == os.fstat(stream.fileno()).st_size)
        return data


def configuration():
    # Parse the switch without sourcing database settings.
    directory(CONFIG)
    settings = {}
    for line in read(CONFIG / "backup.env", 65536).decode().splitlines():
        if line.startswith("LIBETECH_OFFHOST_"):
            key, value = line.split("=", 1)
            require(key not in settings)
            settings[key] = value.strip()
            if re.fullmatch(r"""(["'])[01]\1""", settings[key]):
                settings[key] = settings[key][1]
    require(settings.get("LIBETECH_OFFHOST_ENABLED") == "1")


def syncdir():
    fd = os.open(OUT, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_atomic(target, data):
    fd, tmp = tempfile.mkstemp(prefix=".offhost-", dir=OUT)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, target)
        syncdir()
    finally:
        Path(tmp).unlink(missing_ok=True)



CHUNK = 1024**2
RUN = re.compile(r"([1-9][0-9]{15})-[0-9a-f]{16}")
SESSION = OUT / "offhost-session.json"


def stage(code):
    global ERROR
    ERROR = ("OFFHOST_" + code + "\n").encode()


@contextmanager
def locked():
    # Serialize only opens and metadata changes. In-flight reads own a pinned fd.
    fd = os.open(OUT, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def save(file, value):
    write_atomic(file, (json.dumps(value, separators=(",", ":")) + "\n").encode())


def stream_hash(stream, limit, sink=None):
    hasher = hashlib.sha256()
    size = 0
    for block in iter(lambda: stream.read(CHUNK), b""):
        size += len(block)
        require(size <= limit)
        hasher.update(block)
        if sink:
            sink.write(block)
    require(size == os.fstat(stream.fileno()).st_size)
    return hasher.hexdigest()


def identity(st):
    return ":".join(map(str, (st.st_dev, st.st_ino, st.st_mtime_ns, st.st_ctime_ns)))


def published(stack, name):
    require(time.time() - stamp(name)[0] <= TTL)
    stream = stack.enter_context(opened(OUT / name, LIMIT))
    info = os.fstat(stream.fileno())
    meta = json.loads(read(OUT / (name + ".meta.json"), 1024))
    sha = meta["sha256"]
    require(SHA.fullmatch(sha) and meta == dict(name=name, bytes=info.st_size, sha256=sha, identity=identity(info)))
    require(read(OUT / (name + ".sha256"), 256) == f"{sha}  {name}\n".encode())
    return stream, sha, info.st_size


def part_exists(path):
    # lexists() also catches TimeoutError, which would consume SIGALRM.
    try:
        path.lstat()
    except FileNotFoundError:
        return False
    return True


def prune():
    # A failed cleanup is observable, but is never a veto on a fresh V4 pair.
    failed = False
    names = set()
    for path in OUT.iterdir():
        try:
            if path.name.startswith(".offhost-") or re.fullmatch(r"tmp[a-z0-9_]{8}", path.name):
                with opened(path, LIMIT, empty=True):
                    path.unlink()
                continue
            if match := PART.fullmatch(path.name):
                names.add(match[1])
        except TimeoutError:
            raise
        except (OSError, ValueError):
            failed = True
    for name in names:
        try:
            parts = [OUT / (name + suffix) for suffix in ("", ".sha256", ".meta.json")]
            expired = time.time() - stamp(name)[0] > TTL
            if not expired and all(part_exists(p) for p in parts):
                continue
            if not expired:
                failed = True
            for path in parts:
                if part_exists(path):
                    with opened(path, LIMIT, empty=True):
                        path.unlink()
        except TimeoutError:
            raise
        except (OSError, ValueError):
            failed = True
    syncdir()
    return failed


def pin_v4(stack):
    stage("V4_LOCK")
    with opened(BACKUPS / ".backup.lock", 4096, empty=True) as lock:
        for attempt in range(3):
            try:
                fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if attempt == 2:
                    raise
                time.sleep(300)
        stage("V4_PAIR")
        eligible = []
        for path in BACKUPS.iterdir():
            if not NAME.fullmatch(path.name):
                continue
            try:
                eligible.append((stamp(path.name), path.name))
            except ValueError:
                sys.stderr.write("OFFHOST_V4_TIMESTAMP_SKIPPED\n")
        require(eligible)
        latest = max(eligible)[1]
        require(time.time() - stamp(latest)[0] <= TTL)
        dump = stack.enter_context(opened(BACKUPS / latest, 512 * CHUNK))
        side = stack.enter_context(opened(BACKUPS / (latest + ".sha256"), 256))
    return latest, dump, side


def read_v4(name, dump, side, output=None):
    stage("V4_PAIR")
    require(dump.read(5) == b"PGDMP")
    dump.seek(0)
    stage("V4_DIGEST")
    checksum = stream_hash(dump, LIMIT, output)
    require(side.read(257) == f"{checksum}  {name}\n".encode())
    return checksum


def verify_existing(stack, name, expected):
    # Only the publisher can re-pin a moved copy. A different digest, a
    # bad sidecar or an unsafe file must never authorize a replacement.
    try:
        stream, sha, _ = published(stack, name)
        require(sha == expected == stream_hash(stream, LIMIT))
        return
    except ValueError:
        pass
    path = OUT / name
    meta_path = OUT / (name + ".meta.json")
    meta = json.loads(read(meta_path, 1024))
    with opened(path, LIMIT) as stream:
        info = os.fstat(stream.fileno())
        sha = stream_hash(stream, LIMIT)
        require(isinstance(meta, dict) and set(meta) == {"name", "sha256", "bytes", "identity"} and
                meta["name"] == name and meta["sha256"] == sha == expected and meta["bytes"] == info.st_size)
        require(read(OUT / (name + ".sha256"), 256) == f"{sha}  {name}\n".encode())
        archive = OUT / (name + ".ack.json")
        if part_exists(archive):
            ack = transfer_receipt(archive)
            require(ack["name"] == name and ack["sha256"] == sha)
        require(identity(path.lstat()) == identity(info))
        save(meta_path, dict(meta, identity=identity(info)))
    published(stack, name)
    sys.stderr.write("OFFHOST_DUMP_REVERIFIED\n")


def publish():
    directory(BACKUPS)
    with ExitStack() as stack:
        name, dump, side = pin_v4(stack)
        dest = OUT / name
        if part_exists(dest):
            checksum = read_v4(name, dump, side)
            stage("DUMP_VERIFY")
            with locked():
                verify_existing(stack, name, checksum)
            return
        stage("DISK_SPACE")
        require(shutil.disk_usage(OUT).free >= os.fstat(dump.fileno()).st_size * 2 + 512 * CHUNK)
        fd, tmp = tempfile.mkstemp(prefix=".offhost-", dir=OUT)
        try:
            with os.fdopen(fd, "w+b") as output:
                sha = read_v4(name, dump, side, output)
                stage("DUMP_VERIFY")
                output.flush()
                os.fsync(output.fileno())
                output.seek(0)
                require(stream_hash(output, LIMIT) == sha)
                stage("PUBLISH")
                with locked():
                    require(not part_exists(dest))
                    proof = OUT / (name + ".ack.json")
                    if part_exists(proof):
                        prior = transfer_receipt(proof)
                        require(prior["name"] == name and prior["sha256"] == sha)
                    write_atomic(OUT / (name + ".sha256"), f"{sha}  {name}\n".encode())
                    os.replace(tmp, dest)
                    info = os.fstat(output.fileno())
                    save(OUT / (name + ".meta.json"),
                         dict(name=name, sha256=sha, bytes=info.st_size, identity=identity(info)))
                    published(stack, name)
        finally:
            Path(tmp).unlink(missing_ok=True)


def export_v4():
    stage("PUBLISHER_LOCK")
    fd = os.open(OUT / ".publisher.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            with locked():
                failed = prune()
        except TimeoutError:
            raise
        except OSError:
            failed = True
        if failed:
            sys.stderr.write("OFFHOST_PRUNE_INCOMPLETE\n")
        publish()
    finally:
        os.close(fd)


def receipt(file):
    if not part_exists(file):
        return None
    row = json.loads(read(file, 2048))
    stamp(row["name"])
    require(SHA.fullmatch(row["sha256"]) and row["device"] == DEVICE)
    return row


def transfer_receipt(path):
    row = receipt(path)
    require(row is not None and set(row) == {"name", "sha256", "receivedAt", "device"})
    received = dt.datetime.strptime(row["receivedAt"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
    require(received.strftime("%Y-%m-%dT%H:%M:%SZ") == row["receivedAt"])
    captured = stamp(row["name"])[0]
    require(captured-60 <= received.timestamp() <= min(time.time()+60, captured+TTL+1))
    return row


BAD_ACK = (ValueError, KeyError, TypeError, OverflowError, RecursionError)


def newest_verified_ack(fallback):
    # Caller already holds locked() and has verified the incoming archive.
    # A recovery may only promote an independently valid, still available pair.
    best = fallback
    # glob can suppress OSError, including a timeout raised by SIGALRM.
    with os.scandir(OUT) as entries:
        names = [entry.name for entry in entries if entry.name.endswith(".dump.ack.json")]
    for filename in names:
        path = OUT / filename
        name = path.name.removesuffix(".ack.json")
        if not NAME.fullmatch(name):
            continue
        try:
            if stamp(name) <= stamp(best["name"]) or time.time() - stamp(name)[0] > TTL:
                continue
            row = transfer_receipt(path)
            require(row["name"] == name)
            with ExitStack() as stack:
                require(published(stack, name)[1] == row["sha256"])
            best = row
        except TimeoutError:
            raise
        except (OSError,) + BAD_ACK:
            continue
    return best


def preserve_summary(path, info, kind):
    # Called under locked(). Never read or chmod a link target. Only
    # summaries are repairable, and immutable receipts are never changed.
    require(info.st_uid == os.getuid() and info.st_nlink == 1)
    prefix = f"invalid-{kind}-"
    if stat.S_ISLNK(info.st_mode):
        link = os.readlink(os.fsencode(path))
        fd, _ = tempfile.mkstemp(prefix=prefix + "link-", suffix=".bin", dir=OUT)
        with os.fdopen(fd, "wb") as evidence:
            evidence.write(link)
            evidence.flush()
            os.fsync(evidence.fileno())
    else:
        require(stat.S_ISREG(info.st_mode))
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            actual = os.fstat(fd)
            require(identity(actual) == identity(info) and actual.st_nlink == 1 and
                    stat.S_IMODE(actual.st_mode) in (0o600, 0o604, 0o640, 0o644))
            if stat.S_IMODE(actual.st_mode) != 0o600:
                os.fchmod(fd, 0o600)  # Tighten permissions only on this pinned inode.
                os.fsync(fd)
            tmp, evidence = tempfile.mkstemp(prefix=prefix, suffix=".bin", dir=OUT)
            os.close(tmp)
            os.replace(path, evidence)
        finally:
            os.close(fd)
    syncdir()


def summary_info(path):
    try:
        return path.lstat()
    except FileNotFoundError:
        return None


def update_pointer(record, created):
    current = OUT / "offhost-receipt.json"
    info = summary_info(current)
    if info is not None:
        try:
            require(stat.S_ISREG(info.st_mode))
            prior = transfer_receipt(current)
            require(transfer_receipt(OUT / (prior["name"] + ".ack.json")) == prior)
            if stamp(prior["name"]) > stamp(record["name"]):
                # A missing newer dump is a storage fault. Keep the
                # receipt visible to the observer, never report an older one.
                if not part_exists(OUT / prior["name"]):
                    sys.stderr.write("OFFHOST_DUMP_MISSING\n")
                    return
                with ExitStack() as stack:
                    require(published(stack, prior["name"])[1] == prior["sha256"])
        except TimeoutError:
            raise
        except (FileNotFoundError,) + BAD_ACK:
            preserve_summary(current, info, "ack")
        else:
            if stamp(prior["name"]) < stamp(record["name"]):
                save(current, record)
            return

    newest = newest_verified_ack(record)
    save(current, newest)
    if info is not None or not created or newest != record:
        sys.stderr.write("OFFHOST_ACK_RECOVERED\n")


def acknowledge(name, expected):
    with ExitStack() as stack:
        stream, sha, _ = published(stack, name)
        require(SHA.fullmatch(expected) and sha == expected and stream_hash(stream, LIMIT) == expected)
    archive = OUT / (name + ".ack.json")
    created = not part_exists(archive)
    if created:
        save(archive, dict(name=name, sha256=expected, receivedAt=iso(), device=DEVICE))
    record = transfer_receipt(archive)
    require(record["name"] == name and record["sha256"] == expected)
    update_pointer(record, created)


def drill_result(name, checksum, tables, passed, run):
    stamp(name)
    match = RUN.fullmatch(run)
    require(match and re.fullmatch(r"0|[1-9][0-9]{0,2}", tables) and passed in ("true", "false"))
    policy = Path(__file__).resolve().parents[1] / "deploy/offhost-policy.json"
    require(passed != "true" or int(tables) == json.loads(policy.read_text())["matchedTables"])
    proof = transfer_receipt(OUT / (name + ".ack.json"))
    # A run attests to the bytes on the Mac, even after the 72h transfer window.
    require(SHA.fullmatch(checksum) and proof and proof["name"] == name and proof["sha256"] == checksum)
    micros = int(match[1])
    when = dt.datetime.fromtimestamp(micros / 1e6, dt.timezone.utc)
    require(dt.datetime.fromisoformat(proof["receivedAt"].replace("Z", "+00:00")) <= when)
    require(micros <= time.time_ns() // 1000 + 60000000)
    verified = when.isoformat(timespec="milliseconds").replace("+00:00", "Z")
    return dict(proof, drillSha256=checksum, runId=run, verifiedAt=verified,
                matchedTables=int(tables), passed=passed == "true")


def verified_run(run):
    row = receipt(OUT / ("drill-" + run + ".json"))
    require(row and type(row["passed"]) is bool and type(row["matchedTables"]) is int)
    result = drill_result(row["name"], row["drillSha256"], str(row["matchedTables"]),
                          "true" if row["passed"] else "false", run)
    if "attempt" in row:
        require(SHA.fullmatch(row["attempt"]))
        result["attempt"] = row["attempt"]
    received = dt.datetime.strptime(row["drillReceivedAt"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
    require(received.strftime("%Y-%m-%dT%H:%M:%SZ") == row["drillReceivedAt"] and
            int(run[:16]) <= (received.timestamp() + 61) * 1e6 and received.timestamp() <= time.time() + 60)
    require(row == dict(result, drillReceivedAt=row["drillReceivedAt"]))
    return row


def verified_pointer(path, info):
    # Only ENOENT permits reconstruction. An unreadable pointer may be
    # the last evidence of a newer failure, even if no ID survives.
    if info is None:
        return None
    require(stat.S_ISREG(info.st_mode))
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        actual = os.fstat(fd)
        require(identity(actual) == identity(info) and actual.st_nlink == 1 and
                actual.st_uid == os.getuid() and actual.st_size <= 2048 and
                stat.S_IMODE(actual.st_mode) in (0o600, 0o604, 0o640, 0o644))
        data = stream.read(2049)
        require(len(data) == actual.st_size)
    # A raw ID is never proof. Require exactly one and cross-check its
    # field and the full independent receipt before making any change.
    raw = data.decode("utf-8")
    ids = [match[0] for match in RUN.finditer(raw)]
    require(len(ids) == 1)
    row = json.loads(raw)
    require(isinstance(row, dict) and row.get("runId") == ids[0] and
            type(row.get("passed")) is bool and type(row.get("matchedTables")) is int)
    require(row == verified_run(ids[0]))
    return row


def drill_ids():
    runs = set()
    for filename in os.listdir(OUT):
        # Older releases could quarantine a pointer and promote an older run.
        require(not filename.startswith("invalid-drill-"))
        candidate = filename[6:-5]
        if filename.startswith("drill-") and filename.endswith(".json"):
            require(RUN.fullmatch(candidate))
            runs.add(candidate)
    return runs


def session():
    marker = json.loads(read(SESSION, 2048))
    require(SHA.fullmatch(marker["attempt"]) and SHA.fullmatch(marker["sha256"]) and
            NAME.fullmatch(marker["name"]) and type(marker["startedUs"]) is int and
            10**15 <= marker["startedUs"] < 10**16)
    expected = {"name", "sha256", "startedUs", "attempt"}
    if "runId" in marker:
        require(RUN.fullmatch(marker["runId"]))
        expected.add("runId")
        if "matchedTables" in marker:
            require(type(marker["matchedTables"]) is int and SHA.fullmatch(marker["journalSha256"]) and
                    marker["containerCheck"] == "CLEAR")
            expected.update(("matchedTables", "journalSha256", "containerCheck"))
    require(set(marker) == expected)
    return marker


def begin_drill(name, checksum, started, attempt):
    # Under locked(): publish a durable veto BEFORE the operator can start.
    require(SHA.fullmatch(attempt) and re.fullmatch("[1-9][0-9]{15}", started))
    stamp(name)
    proof = transfer_receipt(OUT / (name + ".ack.json"))
    require(proof["name"] == name and proof["sha256"] == checksum)
    marker = dict(name=name, sha256=checksum, startedUs=int(started), attempt=attempt)
    if part_exists(SESSION):
        old = session()
        if marker == old:
            syncdir()
            return
        require(old["attempt"] != attempt and old["startedUs"] < int(started))
    require(int(started) <= time.time_ns() // 1000 + 60000000)
    require(all(int(r[:16]) < int(started) for r in drill_ids()))
    save(SESSION, marker)


def for_attempt(name, checksum, run, attempt):
    marker = session()
    require(marker["name"] == name and marker["sha256"] == checksum and
            marker["attempt"] == attempt and int(run[:16]) >= marker["startedUs"] and
            marker.get("runId", run) == run)
    return marker


def confirm_drill(name, checksum, tables, run, attempt, journal_sha, container_check):
    # No repair or promotion of an older receipt on the confirmation path.
    result = drill_result(name, checksum, tables, "true", run)
    require(SHA.fullmatch(journal_sha) and container_check == "CLEAR")
    marker = for_attempt(name, checksum, run, attempt)
    require(marker.get("runId") == run)
    ids = drill_ids()
    require(run in ids and all(r == run or r[:16] < run[:16] for r in ids))
    current = OUT / "offhost-drill.json"
    info = current.lstat()
    require(stat.S_IMODE(info.st_mode) == 0o600)
    row = verified_pointer(current, info)
    require(row == dict(result, attempt=attempt, drillReceivedAt=row["drillReceivedAt"]))
    confirmed = dict(marker, matchedTables=int(tables), journalSha256=journal_sha, containerCheck=container_check)
    if "matchedTables" in marker:
        require(marker == confirmed)
        syncdir()
        return
    save(SESSION, confirmed)


def drill(name, checksum, tables, passed, run, attempt=None):
    result = drill_result(name, checksum, tables, passed, run)
    archive = OUT / ("drill-" + run + ".json")
    created = not part_exists(archive)
    if attempt is not None:
        marker = for_attempt(name, checksum, run, attempt)
        result["attempt"] = attempt
    elif not created:
        # Legacy retry may restore the pointer but never confirms the journal.
        existing = verified_run(run)
        if "attempt" in existing:
            result["attempt"] = existing["attempt"]
    runs = drill_ids() | {run}
    latest = max(runs)
    target = OUT / "offhost-drill.json"
    info = summary_info(target)
    prior = verified_pointer(target, info)
    if prior is not None:
        require(prior["runId"] in runs and (prior["runId"] != run or not created))
    for candidate in runs:
        if candidate[:16] == run[:16]:
            require(candidate == run)
        if candidate[:16] == latest[:16]:
            require(candidate == latest)
    if attempt is not None and "runId" not in marker:
        require(created and latest == run)
        save(SESSION, dict(marker, runId=run))
    if created:
        save(archive, dict(result, drillReceivedAt=iso()))
    record = verified_run(run)
    require(record == dict(result, drillReceivedAt=record["drillReceivedAt"]))
    # An interrupted write can leave a valid but stale summary. Never skip
    # a damaged latest run to make a failed exercise appear successful.
    winner = record if latest == run else verified_run(latest)
    repair_mode = info is not None and stat.S_IMODE(info.st_mode) != 0o600
    if prior == winner and not repair_mode:
        return
    save(target, winner)
    if repair_mode or (info is None and (not created or latest != run)):
        sys.stderr.write("OFFHOST_DRILL_RECOVERED\n")


def serve(command):
    tokens = command.split(" ")
    if len(tokens) == 2 and tokens[0] == "get":
        with ExitStack() as stack:
            with locked():
                stream, sha, _ = published(stack, tokens[1])
            require(stream_hash(stream, LIMIT) == sha)
            stream.seek(0)
            shutil.copyfileobj(stream, sys.stdout.buffer, CHUNK)
            sys.stdout.buffer.flush()
        return
    with locked():
        if command == "list":
            lines = []
            incomplete = False
            # A crash can leave just a sidecar. Count each publication once.
            names = {m[1] for part in os.listdir(OUT) if (m := PART.fullmatch(part))}
            for name in sorted(names):
                try:
                    if time.time() - stamp(name)[0] > TTL:
                        continue
                    with ExitStack() as stack:
                        _, sha, size = published(stack, name)
                except TimeoutError:
                    raise  # Never swallow the command-wide alarm.
                except (OSError, ValueError, KeyError, TypeError, OverflowError, RecursionError):
                    incomplete = True
                    continue
                require(len(lines) < 32)
                lines.append(f"{name} {size} {sha}\n")
            if incomplete:
                stage("LIST_INCOMPLETE")
                require(lines)
                sys.stderr.write("OFFHOST_LIST_INCOMPLETE\n")
            # An authenticated time sample for the Mac deletion guard. Keep
            # list stdout byte-compatible.
            sys.stderr.write(f"OFFHOST_UTC {int(time.time())}\n")
            response = "".join(lines)
        elif len(tokens) == 3 and tokens[0] == "ack":
            stage("ACK")
            acknowledge(*tokens[1:])
            response = "OK\n"
        elif len(tokens) == 5 and tokens[0] == "begin-drill":
            stage("DRILL_BEGIN")
            begin_drill(*tokens[1:])
            response = "OK\n"
        elif len(tokens) in (6, 7) and tokens[0] == "ack-drill":
            stage("DRILL_RECEIPT")
            drill(*tokens[1:])
            response = "OK\n"
        elif len(tokens) == 8 and tokens[0] == "confirm-drill":
            stage("DRILL_CONFIRM")
            confirm_drill(*tokens[1:])
            response = "OK\n"
        else:
            raise ValueError()
    sys.stdout.write(response)
    sys.stdout.flush()


def timeout(*_):
    stage("TIMEOUT")
    raise TimeoutError()


def main():
    os.umask(0o077)
    stage("CONFIG")
    configuration()
    require(sys.argv[1:] in (["publish"], ["serve"]))
    if sys.argv[1] == "publish":
        OUT.mkdir(mode=0o700, exist_ok=True)
    directory(OUT)
    signal.signal(signal.SIGALRM, timeout)
    signal.alarm(600 if sys.argv[1] == "serve" else 1440)
    try:
        if sys.argv[1] == "serve":
            stage("DENIED")
            serve(os.environ.get("SSH_ORIGINAL_COMMAND", ""))
        else:
            export_v4()
    finally:
        signal.alarm(0)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        os.write(2, ERROR)
        os._exit(1)
