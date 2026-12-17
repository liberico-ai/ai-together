"""Option A only. Encrypt the entire V4 dump. No cloud, database or SSH client."""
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
import subprocess
import sys
import tempfile
import time

BASE = Path.home() / ".local/share/libetech-ai-os"
CONFIG = BASE / "config"
BACKUPS = BASE / "backups"
OUT = BASE / "backups-offhost"
NAME = re.compile(r"libetech-ai-os-([0-9]{8}T[0-9]{6}Z)(?:-(0[1-9]|[1-9][0-9]))?\.dump\.age")
PART = re.compile(rf"({NAME.pattern})(?:\.sha256|\.meta\.json)?")
SHA = re.compile("[0-9a-f]{64}")
LIMIT = 540 * 1024**2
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


def digest(data):
    return hashlib.sha256(data).hexdigest()


def directory(folder):
    info = folder.lstat()
    require(folder.is_absolute() and folder.resolve() == folder and stat.S_ISDIR(info.st_mode)
            and info.st_uid == os.getuid() and stat.S_IMODE(info.st_mode) == 0o700)


def opened(path, cap, executable=False, empty=False):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and
                (0 if empty else 1) <= info.st_size <= cap)
        if executable:
            require(info.st_uid in (0, os.getuid()) and not info.st_mode & 0o022 and info.st_mode & 0o111)
        else:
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
    # Do not source the backup file or inherit database settings in age.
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
    return settings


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


def encrypted(stack, name):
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
            if not NAME.fullmatch(path.name + ".age"):
                continue
            try:
                eligible.append((stamp(path.name + ".age"), path.name))
            except ValueError:
                sys.stderr.write("OFFHOST_V4_TIMESTAMP_SKIPPED\n")
        require(eligible)
        latest = max(eligible)[1]
        require(time.time() - stamp(latest + ".age")[0] <= TTL)
        dump = stack.enter_context(opened(BACKUPS / latest, 512 * CHUNK))
        side = stack.enter_context(opened(BACKUPS / (latest + ".sha256"), 256))
    return latest, dump, side


def seal(latest, dump, side, tool, exe, recipient, output):
    stage("V4_PAIR")
    require(dump.read(5) == b"PGDMP")
    dump.seek(0)
    expected = side.read(257)
    stage("AGE_STREAM")
    with os.fdopen(os.memfd_create("recipient"), "w+b") as pub:
        pub.write(recipient)
        pub.seek(0)
        args = [exe, "-R", "/proc/self/fd/" + str(pub.fileno())]
        proc = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=output, stderr=subprocess.DEVNULL,
                                pass_fds=(tool.fileno(), pub.fileno()), env={})
        try:
            with proc.stdin:
                sha = stream_hash(dump, 512 * CHUNK, proc.stdin)
            require(proc.wait(timeout=600) == 0)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
    stage("V4_DIGEST")
    require(expected == f"{sha}  {latest}\n".encode())
    stage("CIPHER_VERIFY")
    size = os.fstat(output.fileno()).st_size
    require(os.fstat(dump.fileno()).st_size < size <= LIMIT)
    os.fsync(output.fileno())
    output.seek(0)
    require(output.read(22) == b"age-encryption.org/v1\n")
    output.seek(0)
    return stream_hash(output, LIMIT)


def verify_existing(stack, name):
    # Only the publisher can re-pin a moved copy. A different digest, a
    # bad sidecar or an unsafe file must never authorize re-encryption.
    try:
        encrypted(stack, name)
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
                meta["name"] == name and meta["sha256"] == sha and meta["bytes"] == info.st_size)
        require(read(OUT / (name + ".sha256"), 256) == f"{sha}  {name}\n".encode())
        archive = OUT / (name + ".ack.json")
        if part_exists(archive):
            ack = transfer_receipt(archive)
            require(ack["name"] == name and ack["sha256"] == sha)
        require(identity(path.lstat()) == identity(info))
        save(meta_path, dict(meta, identity=identity(info)))
    encrypted(stack, name)
    sys.stderr.write("OFFHOST_CIPHER_REVERIFIED\n")


def publish(settings):
    directory(BACKUPS)
    with ExitStack() as stack:
        latest, dump, side = pin_v4(stack)
        name = latest + ".age"
        dest = OUT / name
        stage("RECIPIENT")
        recipient = read(CONFIG / "recipient.pub", 4096)
        require(re.fullmatch(rb"age1(?:[a-z0-9]{58}|pq1[a-z0-9]{1952})\n", recipient))
        require(digest(recipient) == settings["LIBETECH_OFFHOST_RECIPIENT_SHA256"])
        stage("AGE_PIN")
        binary = Path.home() / ".local/libexec/libetech/age/1.4.0/age"
        require(binary.resolve() == binary)
        tool = stack.enter_context(opened(binary, 64 * CHUNK, executable=True))
        require(stream_hash(tool, 64 * CHUNK) == settings["LIBETECH_OFFHOST_AGE_SHA256"])
        exe = "/proc/self/fd/" + str(tool.fileno())
        version = subprocess.run([exe, "--version"], pass_fds=(tool.fileno(),), env={},
                                 capture_output=True, timeout=10, check=True).stdout.strip()
        require(version in (b"v1.4.0", b"1.4.0"))
        stage("CIPHER_VERIFY")
        with locked():
            if part_exists(dest):
                verify_existing(stack, name)
                return
        stage("DISK_SPACE")
        require(shutil.disk_usage(OUT).free >= os.fstat(dump.fileno()).st_size * 2 + 512 * CHUNK)
        fd, tmp = tempfile.mkstemp(prefix=".offhost-", dir=OUT)
        try:
            with os.fdopen(fd, "w+b") as output:
                sha = seal(latest, dump, side, tool, exe, recipient, output)
                stage("PUBLISH")
                with locked():
                    require(not part_exists(dest))
                    write_atomic(OUT / (name + ".sha256"), f"{sha}  {name}\n".encode())
                    os.replace(tmp, dest)
                    info = os.fstat(output.fileno())
                    save(OUT / (name + ".meta.json"),
                         dict(name=name, sha256=sha, bytes=info.st_size, identity=identity(info)))
                    encrypted(stack, name)
        finally:
            Path(tmp).unlink(missing_ok=True)


def encrypt(settings):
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
        publish(settings)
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
    for path in OUT.glob("*.dump.age.ack.json"):
        name = path.name.removesuffix(".ack.json")
        if not NAME.fullmatch(name):
            continue
        try:
            if stamp(name) <= stamp(best["name"]) or time.time() - stamp(name)[0] > TTL:
                continue
            row = transfer_receipt(path)
            require(row["name"] == name)
            with ExitStack() as stack:
                require(encrypted(stack, name)[1] == row["sha256"])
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
                # A missing newer ciphertext is a storage fault. Keep the
                # receipt visible to the observer, never report an older one.
                if not part_exists(OUT / prior["name"]):
                    sys.stderr.write("OFFHOST_CIPHER_MISSING\n")
                    return
                with ExitStack() as stack:
                    require(encrypted(stack, prior["name"])[1] == prior["sha256"])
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
        require(SHA.fullmatch(expected) and encrypted(stack, name)[1] == expected)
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
    received = dt.datetime.strptime(row["drillReceivedAt"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
    require(received.strftime("%Y-%m-%dT%H:%M:%SZ") == row["drillReceivedAt"] and
            int(run[:16]) <= (received.timestamp() + 61) * 1e6 and received.timestamp() <= time.time() + 60)
    require(row == dict(result, drillReceivedAt=row["drillReceivedAt"]))
    return row


def drill(name, checksum, tables, passed, run):
    result = drill_result(name, checksum, tables, passed, run)
    archive = OUT / ("drill-" + run + ".json")
    created = not part_exists(archive)
    # Order by exercise time, including failed runs. An ambiguous time must
    # be rejected before writing a second archive, regardless of list order.
    runs = {run}
    for filename in os.listdir(OUT):
        candidate = filename[6:-5]
        if filename.startswith("drill-") and filename.endswith(".json") and RUN.fullmatch(candidate):
            runs.add(candidate)
    latest = max(runs)
    for candidate in runs:
        if candidate[:16] == run[:16]:
            require(candidate == run)
        if candidate[:16] == latest[:16]:
            require(candidate == latest)
    if created:
        save(archive, dict(result, drillReceivedAt=iso()))
    record = verified_run(run)
    require(record == dict(result, drillReceivedAt=record["drillReceivedAt"]))
    # An interrupted write can leave a valid but stale summary. Never skip
    # a damaged latest run to make a failed exercise appear successful.
    winner = record if latest == run else verified_run(latest)
    target = OUT / "offhost-drill.json"
    info = summary_info(target)
    if info is not None:
        try:
            require(stat.S_ISREG(info.st_mode))
            prior = receipt(target)
            require(RUN.fullmatch(prior["runId"]) and prior == verified_run(prior["runId"]))
        except TimeoutError:
            raise
        except (FileNotFoundError,) + BAD_ACK:
            preserve_summary(target, info, "drill")
        else:
            if prior != winner:
                save(target, winner)
            return
    save(target, winner)
    if info is not None or not created or latest != run:
        sys.stderr.write("OFFHOST_DRILL_RECOVERED\n")


def serve(command):
    tokens = command.split(" ")
    if len(tokens) == 2 and tokens[0] == "get":
        with ExitStack() as stack:
            with locked():
                stream, sha, _ = encrypted(stack, tokens[1])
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
                        _, sha, size = encrypted(stack, name)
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
            # list stdout and the four forced commands byte-compatible.
            sys.stderr.write(f"OFFHOST_UTC {int(time.time())}\n")
            response = "".join(lines)
        elif len(tokens) == 3 and tokens[0] == "ack":
            stage("ACK")
            acknowledge(*tokens[1:])
            response = "OK\n"
        elif len(tokens) == 6 and tokens[0] == "ack-drill":
            stage("DRILL_RECEIPT")
            drill(*tokens[1:])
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
    settings = configuration()
    require(sys.argv[1:] in (["encrypt"], ["serve"]))
    if sys.argv[1] == "encrypt":
        OUT.mkdir(mode=0o700, exist_ok=True)
    directory(OUT)
    signal.signal(signal.SIGALRM, timeout)
    signal.alarm(600 if sys.argv[1] == "serve" else 1440)
    try:
        if sys.argv[1] == "serve":
            stage("DENIED")
            serve(os.environ.get("SSH_ORIGINAL_COMMAND", ""))
        else:
            encrypt(settings)
    finally:
        signal.alarm(0)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        os.write(2, ERROR)
        os._exit(1)
