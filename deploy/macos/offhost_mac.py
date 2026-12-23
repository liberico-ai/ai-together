"""Private Mac pull. Fixed SSH grammar, bounded writes, local-only retention and operator drill."""
import ctypes
import secrets
import signal
import selectors
import time
import datetime as dt
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import resource
import shutil
import stat
import subprocess
import sys
import tempfile

ROOT = Path.home() / ".libetech-pull"
STORE = ROOT / "archives"
SSH = "/usr/bin/ssh"
ANCILLARY = Path(__file__).resolve().parent
NAME = re.compile(r"libetech-ai-os-([0-9]{8}T[0-9]{6}Z)(?:-(0[1-9]|[1-9][0-9]))?\.dump")
SHA = re.compile("[a-f0-9]{64}")
MAX_BYTES = 512 * 1024**2
TRANSFER_LIMIT = 4 * MAX_BYTES
ICT = dt.timezone(dt.timedelta(hours=7))
CLEAN = {"PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin", "HOME": str(Path.home()), "LC_ALL": "C"}


ERROR = "CONFIG"
GIB = 1024**3
POLICY = ANCILLARY.parent / "offhost-policy.json"


def stage(code):
    global ERROR
    ERROR = code


def require(ok):
    if not ok:
        raise ValueError()


def private(folder):
    st = folder.lstat()
    require(folder.resolve() == folder and stat.S_ISDIR(st.st_mode) and
            stat.S_IMODE(st.st_mode) == 0o700 and st.st_uid == os.getuid())


def checked(file, cap):
    fd = os.open(file, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        st = os.fstat(fd)
        require(stat.S_ISREG(st.st_mode) and st.st_uid == os.getuid() and
                st.st_nlink == 1 and stat.S_IMODE(st.st_mode) == 0o600 and 0 < st.st_size <= cap)
        return os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise


def read(file, cap):
    with checked(file, cap) as stream:
        value = stream.read(cap + 1)
        require(0 < len(value) == os.fstat(stream.fileno()).st_size <= cap)
        return value


def sync(folder):
    fd = os.open(folder, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write(file, data):
    with file.open("xb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def instant(name):
    match = NAME.fullmatch(name)
    require(match)
    utc = dt.datetime.strptime(match[1], "%Y%m%dT%H%M%SZ").replace(tzinfo=dt.timezone.utc)
    return utc.astimezone(ICT), int(match[2] or 0)


def require_filevault():
    # An encrypted startup volume does not cover an external archive mount.
    stage("FILEVAULT")
    data_device = Path("/System/Volumes/Data").stat().st_dev
    require(ROOT.stat().st_dev == STORE.stat().st_dev == data_device)
    require(bounded(["/usr/bin/fdesetup", "status"], seconds=10, cap=256) == b"FileVault is On.\n")


def require_local_storage(config):
    # FileVault does not protect copies made by a different backup service.
    # A custom sync job can target any path: require explicit operator review
    # bound to this exact private store as well as checking known cloud roots.
    stage("SYNC_SCOPE")
    require(ROOT == Path.home() / ".libetech-pull" and STORE == ROOT / "archives")
    require(STORE.resolve(strict=True) == STORE)
    prefixes = ("mobile documents", "cloudstorage", "icloud", "dropbox",
                "onedrive", "google drive", "googledrive", "box sync", "box drive")
    require(not any(part.casefold().startswith(prefixes) for part in STORE.parts))
    require(config.get("localOnlyStore") == f"{STORE}:{STORE.stat().st_ino}")
    stage("TIME_MACHINE")
    # Sticky exclusion of the parent covers newly created staging directories
    # and quarantine moves. Check existing quarantines explicitly as well.
    paths = [ROOT, STORE]
    for folder in STORE.iterdir():
        if folder.name.startswith(".quarantine-"):
            private(folder)
            paths.append(folder)
    for folder in paths:
        status = bounded(["/usr/bin/tmutil", "isexcluded", str(folder)], seconds=10, cap=4096)
        require(re.fullmatch(rb"\[Excluded\][ \t]+" + re.escape(os.fsencode(folder)) + rb"\n?", status))


def sidecar(name, checksum):
    return f"{checksum}  {name}\n".encode()


def check_dump(file, checksum, size=None):
    h = hashlib.sha256()
    with checked(file, MAX_BYTES) as stream:
        total = 0
        while True:
            block = stream.read(1024 * 1024)
            if not block:
                break
            if not total:
                require(block.startswith(b"PGDMP"))
            h.update(block)
            total += len(block)
            require(total <= MAX_BYTES)
    require(h.hexdigest() == checksum and (size is None or size == total))


def pair(name, expected=None, size=None):
    instant(name)
    directory = STORE / name
    private(directory)
    require(set(os.listdir(directory)) == {name, name + ".sha256"})
    saved = read(directory / (name + ".sha256"), 256)
    checksum = saved[:64].decode("ascii")
    require(SHA.fullmatch(checksum) and saved == sidecar(name, checksum) and
            (expected is None or expected == checksum))
    check_dump(directory / name, checksum, size)
    return checksum


class IncompleteListing(Exception):
    """The server omitted damaged entries. Only complete rows may be processed."""

    def __init__(self, rows):
        super().__init__("LIST_INCOMPLETE")
        self.rows = rows


def ssh_diagnostics(argv, stream, limit, seconds):
    # Drain stderr even when a banner exceeds stdout's file-size limit.
    # Only retain exact, LF-terminated protocol lines. Ignore a long line
    # until its delimiter, including fragments that straddle read boundaries.
    deadline = time.monotonic() + seconds
    child = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=stream,
                             stderr=subprocess.PIPE, env=CLEAN, preexec_fn=limit)
    flags = set()
    clock = None
    line = b""
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(child.stderr, selectors.EVENT_READ)
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not selector.select(remaining):
                    raise TimeoutError()
                block = os.read(child.stderr.fileno(), 8192)
                if not block:
                    break
                chunks = block.split(b"\n")
                for i, part in enumerate(chunks):
                    line += part[:65-len(line)]
                    if i == len(chunks)-1:
                        break
                    if line in (b"OFFHOST_LIST_INCOMPLETE", b"OFFHOST_ACK_RECOVERED",
                                b"OFFHOST_DRILL_RECOVERED", b"OFFHOST_DUMP_MISSING"):
                        flags.add(line)
                    elif line.startswith(b"OFFHOST_UTC"):
                        clock = (int(line[12:]) if clock is None and
                                 re.fullmatch(rb"OFFHOST_UTC [1-9][0-9]{9}", line) else False)
                    line = b""
        rc = child.wait(timeout=max(0, deadline-time.monotonic()))
        if rc:
            raise subprocess.CalledProcessError(rc, argv)
        return flags, None if line.startswith(b"OFFHOST_UTC") else clock
    finally:
        if child.poll() is None:
            child.kill()
            child.wait()
        child.stderr.close()


def request(config, command, cap=1024, output=None, *, clock=False):
    host, port, user = config["host"], config["port"], config["user"]
    require(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.-]{0,252}", host) and
            re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}", user) and type(port) is int and 0 < port < 65536)
    known, key = ROOT / "known_hosts", ROOT / "pull_identity"
    require(re.fullmatch(r"/[a-zA-Z0-9._/-]+", str(ROOT)))
    with checked(key, 65536), checked(known, 65536):
        pass
    argv = [SSH, "-F", "/dev/null", "-T", "-n", "-a", "-x", "-p", str(port), "-i", str(key)]
    for option in ("BatchMode=yes", "StrictHostKeyChecking=yes", "IdentitiesOnly=yes",
                   "IdentityAgent=none", "ForwardAgent=no", "ClearAllForwardings=yes",
                   "PasswordAuthentication=no", "KbdInteractiveAuthentication=no", "UpdateHostKeys=no",
                   "GlobalKnownHostsFile=/dev/null", "UserKnownHostsFile=" + str(known),
                   "HostKeyAlias=oq72-v4", "ConnectTimeout=10", "ServerAliveInterval=20",
                   "ServerAliveCountMax=2"):
        argv += ["-o", option]
    argv += [user + "@" + host, command]

    def limit():
        resource.setrlimit(resource.RLIMIT_FSIZE, (cap, cap))

    # No shell evaluation. A hostile response cannot exhaust RAM or fill the destination disk.
    stream = output if output is not None else tempfile.TemporaryFile(dir=ROOT)
    try:
        if output is not None:
            subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.DEVNULL,
                           env=CLEAN, check=True, preexec_fn=limit, timeout=600)
            require(stream.tell() <= cap)
            stream.flush()
            os.fsync(stream.fileno())
            return
        flags, sample = ssh_diagnostics(argv, stream, limit, 30 if clock else 600)
        stream.seek(0)
        data = stream.read(cap+1)
        require(len(data) <= cap)
        if command == "list":
            if b"OFFHOST_LIST_INCOMPLETE" in flags:
                raise IncompleteListing(data)
            if clock:
                require(type(sample) is int)
                return sample
        elif data == b"OK\n":
            if command.startswith("ack "):
                if b"OFFHOST_ACK_RECOVERED" in flags:
                    sys.stderr.write("OFFHOST_ACK_RECOVERED\n")
                if b"OFFHOST_DUMP_MISSING" in flags:
                    sys.stderr.write("OFFHOST_DUMP_MISSING\n")
            elif command.startswith("ack-drill ") and b"OFFHOST_DRILL_RECOVERED" in flags:
                sys.stderr.write("OFFHOST_DRILL_RECOVERED\n")
        return data
    finally:
        if output is None:
            stream.close()


def listing(data, now):
    require(len(data) <= 8192 and (not data or data.endswith(b"\n")))
    entries = {}
    for line in data.decode("ascii").split("\n")[:-1]:
        name, count, checksum = line.split(" ")
        stamp, _ = instant(name)
        require(-60 <= (now-stamp).total_seconds() <= 72*3600+60)
        require(re.fullmatch("[1-9][0-9]{0,8}", count) and int(count) <= MAX_BYTES and SHA.fullmatch(checksum))
        require(name not in entries and len(entries) < 32)
        entries[name] = int(count), checksum
    return entries



def local_name(name):
    stamp, seq = instant(name)
    base = stamp.astimezone(dt.timezone.utc).strftime("libetech-ai-os-%Y%m%dT%H%M%SZ")
    result = base + (f"-{seq:02d}" if seq else "") + ".dump"
    require(name == result)
    return result


def exclusive_move(source, target):
    # POSIX rename alone can replace an empty directory. Never emulate with check-then-rename.
    libc = ctypes.CDLL(None, use_errno=True)
    src, dest = os.fsencode(source), os.fsencode(target)
    if sys.platform == "darwin":
        status = libc.renamex_np(src, dest, 4)  # RENAME_EXCL
    else:
        status = libc.renameat2(-100, src, -100, dest, 1)  # AT_FDCWD, RENAME_NOREPLACE
    if status:
        raise OSError(ctypes.get_errno(), "exclusive move failed")
    sync(target.parent)


def used(path):
    info = path.lstat()
    if stat.S_ISDIR(info.st_mode):
        require(info.st_dev == STORE.stat().st_dev)
        return info.st_size + sum(used(p) for p in path.iterdir())
    return max(info.st_size, info.st_blocks * 512)


def quota(config, entries):
    stage("CAPACITY")
    limit = config.get("maxStoreBytes", 64 * GIB)
    reserve = config.get("minFreeBytes", 20 * GIB)
    require(all(type(n) is int and n > 0 for n in (limit, reserve)))
    daily = {}
    for entry in STORE.iterdir():
        name = entry.name
        if name.startswith(".quarantine-"):
            name = re.sub(r"-[0-9a-f]{16}$", "", name.removeprefix(".quarantine-"))
        if NAME.fullmatch(name):
            try:
                day = instant(name)[0].date()
            except ValueError:
                continue
            daily[day] = daily.get(day, 0) + 1
    extra = 0
    for name, (size, _) in entries.items():
        if os.path.lexists(STORE / name):
            continue
        day = instant(name)[0].date()
        daily[day] = daily.get(day, 0) + 1
        require(daily[day] <= 2)
        extra += size + 65536  # directory, sidecar, block rounding
    require(used(STORE) + extra <= limit and shutil.disk_usage(STORE).free >= reserve + extra)


def isolate(name):
    target = STORE / name
    if os.path.lexists(target):
        evidence = STORE / (".quarantine-" + name)
        # Keep the first name stable. Never replace a previous failed copy.
        try:
            exclusive_move(target, evidence)
        except FileExistsError:
            exclusive_move(target, STORE / (evidence.name + "-" + secrets.token_hex(8)))


def receive(config, name, size, checksum):
    incoming = Path(tempfile.mkdtemp(prefix=".incoming-", dir=STORE))
    try:
        stage("GET")
        with (incoming / name).open("xb") as dest:
            request(config, "get " + name, size, dest)
        stage("CHECKSUM")
        check_dump(incoming / name, checksum, size)
        write(incoming / (name + ".sha256"), sidecar(name, checksum))
        sync(incoming)
        stage("PUBLISH")
        exclusive_move(incoming, STORE / name)
    finally:
        if incoming.exists():
            shutil.rmtree(incoming)


def pull_one(config, name, size, checksum, reserve):
    stage("LOCAL_PAIR")
    # A second copy is a new admission, including the daily limit.
    # A pre-existing quarantine is never removed or used as a source.
    evidence = STORE / (".quarantine-" + name)
    if os.path.lexists(evidence):
        private(evidence)
    if not os.path.lexists(STORE / name):
        quota(config, {name: (size, checksum)})
        if not reserve(size):
            return False
        receive(config, name, size, checksum)
    stage("LOCAL_PAIR")
    try:
        actual = pair(name)
    except (ValueError, OSError):
        isolate(name)
        raise
    # Remote metadata cannot authorize replacing a good local copy.
    require(actual == checksum and (STORE / name / name).stat().st_size == size)
    stage("ACK")
    require(request(config, "ack " + name + " " + checksum) == b"OK\n")
    return True


def transfer_order(entries, cursor):
    ordered = sorted(entries, key=instant)
    if sum(size for size, _ in entries.values()) <= TRANSFER_LIMIT:
        return ordered
    # Serve the newest first. Rotate the rest so even repeated failures cannot
    # consume the entire allowance in front of the same deferred file forever.
    newest = ordered.pop()
    if os.path.lexists(cursor):
        try:
            start = ordered.index(read(cursor, 128).decode("ascii"))
            ordered = ordered[start:] + ordered[:start]
        except (ValueError, OSError):
            pass  # Scheduling hint only. Never use it to construct a path.
    return [newest] + ordered


def pull(config, now):
    stage("LIST")
    first_error = None
    # launchd can coalesce missed wake events before networking is ready.
    for attempt in range(3):
        try:
            response = request(config, "list", 8192)
            break
        except IncompleteListing as exc:
            response = exc.rows
            first_error = "LIST_INCOMPLETE"
            break
        except subprocess.CalledProcessError as exc:
            if exc.returncode != 255 or attempt == 2:
                raise
            time.sleep(30)
    entries = listing(response, max(now, dt.datetime.now(ICT)))
    # Check store-wide invariants up front and charge individual arrivals only.
    # A failed download consumes no slot. A lost ACK leaves a verified copy for retry.
    quota(config, {})
    remaining = TRANSFER_LIMIT

    def reserve(size):
        nonlocal remaining
        if size > remaining:
            return False
        remaining -= size  # Charge even failed GETs, but never a local recheck.
        return True

    cursor = ROOT / "transfer-next"
    pending = []
    for remote in transfer_order(entries, cursor):
        try:
            if not pull_one(config, local_name(remote), *entries[remote], reserve):
                pending.append(remote)
        except (OSError, ValueError, subprocess.SubprocessError):
            first_error = first_error or ERROR
    if pending:
        stage("TRANSFER_PENDING")
        print("PULL_PENDING", len(pending))
        with tempfile.TemporaryDirectory(dir=ROOT) as scratch:
            tmp = Path(scratch) / "cursor"
            write(tmp, pending[0].encode("ascii"))
            os.replace(tmp, cursor)
            sync(ROOT)
        first_error = first_error or ERROR
    if first_error:
        stage(first_error)
        raise ValueError()
    return len(entries)


def protected(day, today):
    distance = (today-day).days
    months = 12*(today.year-day.year) + today.month-day.month
    return (distance < 30 or (day.weekday() == 6 and distance < 56)
            or (day.day == 1 and months < 12))


def sweep():
    # Only interrupted private staging areas, under run.lock. Never follow a symlink.
    failed = False
    for path in STORE.iterdir():
        if not re.fullmatch(r"\.(?:incoming|deleting)-[a-zA-Z0-9_-]{1,96}", path.name):
            continue
        try:
            private(path)
            shutil.rmtree(path)
            sync(STORE)
        except (OSError, ValueError):
            failed = True
    return failed


def verified_monthlies(valid):
    directory = ROOT / "drills"
    try:
        directory.lstat()
    except FileNotFoundError:
        return set()
    private(directory)
    # A partial directory read must never shrink the protected set. glob
    # suppresses access and I/O errors, including failures after one result.
    with os.scandir(directory) as entries:
        paths = [directory / item.name for item in entries if item.name.endswith(".json")]
    verified = set()
    for path in paths:
        row = json.loads(read(path, 2048))
        name = row["name"]
        require(row["runId"] + ".json" == path.name and type(row["passed"]) is bool)
        if row["passed"] and name in valid:
            require(row["sha256"] == valid[name] and row["matchedTables"] > 0)
            if instant(name)[0].day == 1:
                verified.add(name)
    return verified


def checked_day(today, config):
    # A jump before process startup is invisible to a local monotonic timer.
    # Use an authenticated, fresh server sample only as a veto, never as a
    # deletion instruction. A missing pin, old server or slow reply fails closed.
    stage("CLOCK")
    started = time.monotonic()
    before = dt.datetime.now(ICT)
    remote = request(config, "list", 8192, clock=True)
    after = dt.datetime.now(ICT)
    elapsed = time.monotonic() - started
    require(type(remote) is int and 0 <= elapsed <= 30)
    require(abs((after-before).total_seconds() - elapsed) <= 1)
    require(abs(after.timestamp() - remote) <= 60 and today == after.date())
    # Across local midnight use the earlier day, never accelerate expiry.
    return min(today, dt.datetime.fromtimestamp(remote, ICT).date())


def retention(today, config):
    stage("RETENTION")
    valid, damaged = {}, []
    for name in os.listdir(STORE):
        if not NAME.fullmatch(name):
            continue
        try:
            valid[name] = pair(name)
        except (ValueError, OSError):
            damaged.append(name)
    # Finish the evidence scan before moving any archive, even a damaged one.
    verified = verified_monthlies(valid)
    for name in damaged:
        isolate(name)
    # Never use a missing, corrupt or future replacement to expire a known good restore point.
    require(not damaged)
    stage("CLOCK")
    require(all(instant(n)[0].date() <= today for n in valid))
    if not valid:
        return
    keep = {max(valid, key=instant)}
    if verified:
        keep.add(max(verified, key=instant))
    expired = [n for n in valid if n not in keep and not protected(instant(n)[0].date(), today)]
    if not expired:
        return
    safe_day = checked_day(today, config)
    expired = [n for n in expired if not protected(instant(n)[0].date(), safe_day)]
    # A long offline period is not evidence of a bad clock. Make bounded
    # progress under run.lock and recompute the protected set each time.
    stage("RETENTION")
    for name in sorted(expired, key=instant)[:8]:
        tomb = STORE / (".deleting-" + secrets.token_hex(12))
        exclusive_move(STORE / name, tomb)
        shutil.rmtree(tomb)
        sync(STORE)


def bounded(argv, seconds=30, stdin=subprocess.DEVNULL, cap=4096):
    # Keep the pipe and the CLI bounded even if a restore prints without limit.
    deadline = time.monotonic() + seconds
    child = subprocess.Popen(argv, stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             env=CLEAN, start_new_session=True)
    try:
        data = bytearray()
        with selectors.DefaultSelector() as selector:
            selector.register(child.stdout, selectors.EVENT_READ)
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError()
                if not selector.select(min(remaining, 0.25)):
                    continue
                chunk = os.read(child.stdout.fileno(), cap + 1 - len(data))
                if not chunk:
                    break
                data.extend(chunk)
                require(len(data) <= cap)
        require(child.wait(timeout=max(0, deadline-time.monotonic())) == 0)
        return bytes(data)
    finally:
        if child.poll() is None:
            child.kill()
            child.wait()
        child.stdout.close()


def engine():
    stage("DOCKER_ENDPOINT")
    require(not any(k.startswith("DOCKER_") for k in os.environ))
    sock = Path.home() / ".docker/run/docker.sock"
    info = sock.lstat()
    require(sock.resolve() == sock and stat.S_ISSOCK(info.st_mode) and info.st_uid == os.getuid())
    endpoint = "unix://" + str(sock)
    context = bounded(["docker", "context", "inspect", "--format", "{{.Name}} {{.Endpoints.docker.Host}}"])
    require(context == ("desktop-linux " + endpoint + "\n").encode())
    return ["docker", "--host", endpoint]


def remove_container(cli, name):
    # The daemon, not local CLI termination, determines whether tmpfs is gone.
    prior = ERROR
    stage("CLEANUP_UNVERIFIED")
    for _ in range(2):
        try:
            bounded(cli + ["rm", "-f", "-v", name])
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
        try:
            rows = bounded(cli + ["ps", "-a", "--filter", "name=^/" + name + "$", "--format", "{{.Names}}"])
            if rows == b"":
                stage(prior)
                return
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    raise RuntimeError()


class DrillCancelled(Exception):
    """Distinct from EINTR, which selectors may consume and retry."""


def cancelled(*_):
    stage("CANCELLED")
    raise DrillCancelled()


def sandbox(cli, create_args, dump, expected, timeout=1200):
    name = "oq72-drill-" + secrets.token_hex(16)
    old = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)}
    for s in old:
        signal.signal(s, cancelled)
    try:
        stage("DOCKER_CREATE")
        created = bounded(cli + ["create", "--name", name] + create_args, seconds=60)
        require(re.fullmatch(rb"[a-f0-9]{64}\n", created))
        stage("RESTORE")
        output = bounded(cli + ["start", "-a", "-i", name], timeout, stdin=dump, cap=128)
        stage("RESTORE_RECEIPT")
        require(output == expected)
    finally:
        for s in old:
            signal.signal(s, signal.SIG_IGN)
        try:
            remove_container(cli, name)
        finally:
            for s, handler in old.items():
                signal.signal(s, handler)


def table_count():
    count = json.loads(POLICY.read_text())["matchedTables"]
    require(type(count) is int and 0 < count < 1000)
    return count


def exercise(config, name, checksum):
    cli = engine()
    stage("IMAGE_PIN")
    image = config["image"]
    require(re.fullmatch("sha256:[a-f0-9]{64}", image))
    repo = ANCILLARY.parents[1]
    args = ["--pull=never", "--network=none", "--user=postgres", "--log-driver=none",
            "--memory=5g", "--memory-swap=5g", "--pids-limit=128", "--read-only",
            "--cap-drop=ALL", "--security-opt=no-new-privileges",
            "--tmpfs", "/tmp:rw,noexec,nosuid,mode=1777,size=4096m", "-i"]
    for entry in ("migrations", "deploy/pre-restore.sql", "deploy/post-restore.sql", "deploy/restore-plan.py",
                  "scripts/verify-backup.sh", "deploy/macos/offhost-sandbox.sh", "deploy/offhost-policy.json"):
        args.extend(["-v", str(repo / entry) + ":/app/" + entry + ":ro"])
    args.extend(["--entrypoint", "/bin/bash", image, "/app/deploy/macos/offhost-sandbox.sh", name, checksum])
    # The container checks the received bytes against the original ACK digest.
    with checked(STORE / name / name, MAX_BYTES) as dump:
        sandbox(cli, args, dump, f"V4_OK {table_count()} 0\n".encode())


def record_drill(name, checksum, passed):
    stage("DRILL_RECORD")
    micros = time.time_ns() // 1000
    run = f"{micros}-{secrets.token_hex(8)}"
    finished = dt.datetime.fromtimestamp(micros / 1e6, dt.timezone.utc)
    row = dict(name=name, sha256=checksum, matchedTables=table_count() if passed else 0, passed=passed,
               runId=run, verifiedAt=finished.isoformat(timespec="milliseconds").replace("+00:00", "Z"))
    directory = ROOT / "drills"
    directory.mkdir(mode=0o700, exist_ok=True)
    private(directory)
    with tempfile.TemporaryDirectory(dir=ROOT) as scratch:
        for target in (directory / (run + ".json"), ROOT / "offhost-drill.json"):
            tmp = Path(scratch) / "receipt"
            write(tmp, json.dumps(row).encode())
            if target.parent == directory:
                exclusive_move(tmp, target)
            else:
                os.replace(tmp, target)
                sync(ROOT)
    return row


def report(config, row, attempt=None):
    stage("DRILL_ACK")
    require(re.fullmatch(r"[1-9][0-9]{15}-[a-f0-9]{16}", row["runId"]) and type(row["passed"]) is bool)
    name = local_name(row["name"])
    require(row["matchedTables"] == (table_count() if row["passed"] else 0))
    checksum = row["sha256"]
    require(isinstance(checksum, str) and SHA.fullmatch(checksum))
    ack = f'ack-drill {name} {checksum} {row["matchedTables"]} {str(row["passed"]).lower()} {row["runId"]}'
    if attempt is not None:
        ack += " " + attempt
    require(request(config, ack) == b"OK\n")


def drill(config, name, attempt=None):
    stage("LOCAL_PAIR")
    checksum = pair(name)
    try:
        exercise(config, name, checksum)
    except Exception:
        failure = ERROR
        try:
            report(config, record_drill(name, checksum, False), attempt)
        except Exception:
            print("OFFHOST_" + ERROR, file=sys.stderr)
        stage(failure)
        raise
    report(config, record_drill(name, checksum, True), attempt)


def check_journal_gate():
    # An unresolved sender transaction blocks both direct drills and retries.
    # Only its worker inherits the already-open intent as standard input.
    if sys.argv[1:2] not in (["drill"], ["retry"]):
        return
    marker = ROOT / "drill-sender.pending"
    try:
        current = marker.lstat()
    except FileNotFoundError:
        return
    stage("DRILL_LOG_PENDING")
    require(sys.argv[1] == "drill" and len(sys.argv) == 3 and
            os.path.samestat(current, os.fstat(0)))
    raw = read(marker, 2048)
    intent = json.loads(raw)
    require(intent["name"] == sys.argv[2] and intent["parentPid"] == os.getppid())
    return hashlib.sha256(raw).hexdigest()


def operator_config():
    private(STORE)
    config = json.loads(read(ROOT / "config.json", 8192))
    require(config.get("enabled") is True)
    require_filevault()
    require_local_storage(config)
    return config


def main():
    os.umask(0o077)
    private(ROOT)
    check_journal_gate()
    config = operator_config()
    stage("LOCK")
    fd = os.open(ROOT / "run.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        require(stat.S_ISREG(os.fstat(fd).st_mode) and os.fstat(fd).st_nlink == 1)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        attempt = check_journal_gate()
        started = time.monotonic()
        now = dt.datetime.now(ICT)
        if sys.argv[1:] in (["pull"], ["retention"]):
            incomplete = sweep()
            if sys.argv[1:] == ["pull"]:
                count = pull(config, now)
            stage("CLOCK")
            current = dt.datetime.now(ICT)
            drift = (current-now).total_seconds() - (time.monotonic()-started)
            # A suspended Mac may stop its monotonic clock. Keep the same
            # deletion veto and distinguish an ambiguous wake from bad UTC.
            if drift > 60:
                stage("WAKE_OR_CLOCK")
            require(abs(drift) <= 60)
            retention(current.date(), config)
            stage("STAGING_CLEANUP")
            require(not incomplete)
            if sys.argv[1:] == ["pull"]:
                print("PULL_OK", count)
        elif sys.argv[1:2] == ["drill"] and len(sys.argv) == 3:
            drill(config, sys.argv[2], attempt)
            print("DRILL_OK")
        elif sys.argv[1:2] == ["retry"] and len(sys.argv) == 3:
            stage("DRILL_RECORD")
            require(re.fullmatch(r"[1-9][0-9]{15}-[a-f0-9]{16}", sys.argv[2]))
            private(ROOT / "drills")
            row = json.loads(read(ROOT / "drills" / (sys.argv[2] + ".json"), 2048))
            require(row["runId"] == sys.argv[2])
            report(config, row)
            print("RETRY_OK")
        else:
            raise ValueError()
    finally:
        os.close(fd)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        print("OFFHOST_" + ERROR, file=sys.stderr)
        sys.exit(1)
