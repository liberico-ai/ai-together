"""Private Mac pull. Fixed SSH grammar, bounded writes, local-only retention and operator drill."""
import ctypes
import secrets
import signal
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
NAME = re.compile(r"libetech-ai-os-([0-9]{8}T[0-9]{6}Z)(?:-(0[1-9]|[1-9][0-9]))?\.dump\.age")
SHA = re.compile("[a-f0-9]{64}")
MAX_BYTES = 540 * 1024**2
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


def sha(data):
    return hashlib.sha256(data).hexdigest()


def sidecar(name, checksum):
    return f"{checksum}  {name}\n".encode()


def check_cipher(file, checksum, size=None):
    h = hashlib.sha256()
    with checked(file, MAX_BYTES) as stream:
        total = 0
        while True:
            block = stream.read(1024 * 1024)
            if not block:
                break
            if not total:
                require(block.startswith(b"age-encryption.org/v1\n"))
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
    check_cipher(directory / name, checksum, size)
    return checksum


def request(config, command, cap=1024, output=None):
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
        subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=stream, stderr=subprocess.DEVNULL,
                       env=CLEAN, check=True, preexec_fn=limit, timeout=600)
        require(stream.tell() <= cap)
        if output is not None:
            stream.flush()
            os.fsync(stream.fileno())
            return
        stream.seek(0)
        return stream.read(cap+1)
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
    require(sum(size for size, _ in entries.values()) <= 4 * MAX_BYTES)
    return entries



def local_name(name):
    stamp, seq = instant(name)
    base = stamp.astimezone(dt.timezone.utc).strftime("libetech-ai-os-%Y%m%dT%H%M%SZ")
    result = base + (f"-{seq:02d}" if seq else "") + ".dump.age"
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
        name = entry.name.removeprefix(".quarantine-")
        if NAME.fullmatch(name):
            try:
                day = instant(name)[0].date()
            except ValueError:
                continue
            daily[day] = daily.get(day, 0) + 1
    extra = 0
    for name, (size, _) in entries.items():
        if os.path.lexists(STORE / name) or os.path.lexists(STORE / (".quarantine-" + name)):
            continue
        day = instant(name)[0].date()
        daily[day] = daily.get(day, 0) + 1
        require(daily[day] <= 2)
        extra += size + 65536  # directory, sidecar, block rounding
    require(used(STORE) + extra <= limit and shutil.disk_usage(STORE).free >= reserve + extra)


def isolate(name):
    target = STORE / name
    if os.path.lexists(target):
        exclusive_move(target, STORE / (".quarantine-" + name))


def receive(config, remote, name, size, checksum):
    incoming = Path(tempfile.mkdtemp(prefix=".incoming-", dir=STORE))
    try:
        stage("GET")
        with (incoming / name).open("xb") as dest:
            request(config, "get " + remote, size, dest)
        stage("CHECKSUM")
        check_cipher(incoming / name, checksum, size)
        write(incoming / (name + ".sha256"), sidecar(name, checksum))
        sync(incoming)
        stage("PUBLISH")
        exclusive_move(incoming, STORE / name)
    finally:
        if incoming.exists():
            shutil.rmtree(incoming)


def pull(config, now):
    stage("LIST")
    # launchd can coalesce missed wake events before networking is ready.
    for attempt in range(3):
        try:
            response = request(config, "list", 8192)
            break
        except subprocess.CalledProcessError as exc:
            if exc.returncode != 255 or attempt == 2:
                raise
            time.sleep(30)
    entries = listing(response, max(now, dt.datetime.now(ICT)))
    quota(config, entries)
    bad = False
    for remote in sorted(entries, key=instant):
        name = local_name(remote)
        size, checksum = entries[remote]
        if os.path.lexists(STORE / (".quarantine-" + name)):
            bad = True
            continue
        if not os.path.lexists(STORE / name):
            quota(config, {name: (size, checksum)})
            receive(config, remote, name, size, checksum)
        stage("LOCAL_PAIR")
        try:
            actual = pair(name)
        except (ValueError, OSError):
            bad = True
            try:
                isolate(name)
            except OSError:
                pass
            continue
        # A changed remote listing is never a reason to quarantine a valid local copy.
        if actual != checksum or (STORE / name / name).stat().st_size != size:
            bad = True
            continue
        stage("ACK")
        require(request(config, "ack " + remote + " " + checksum) == b"OK\n")
    stage("LOCAL_PAIR")
    require(not bad)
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
    if not os.path.lexists(directory):
        return set()
    private(directory)
    verified = set()
    for path in directory.glob("*.json"):
        row = json.loads(read(path, 2048))
        name = row["name"]
        require(row["runId"] + ".json" == path.name and type(row["passed"]) is bool)
        if row["passed"] and name in valid:
            require(row["sha256"] == valid[name] and row["matchedTables"] > 0)
            if instant(name)[0].day == 1:
                verified.add(name)
    return verified


def retention(today):
    stage("RETENTION")
    valid, failed = {}, False
    for name in os.listdir(STORE):
        if not NAME.fullmatch(name):
            continue
        try:
            valid[name] = pair(name)
        except (ValueError, OSError):
            failed = True
            try:
                isolate(name)
            except OSError:
                pass
    # Never use a missing, corrupt or future replacement to expire a known good restore point.
    require(not failed and all(instant(n)[0].date() <= today for n in valid))
    if not valid:
        return
    keep = {max(valid, key=instant)}
    verified = verified_monthlies(valid)
    if verified:
        keep.add(max(verified, key=instant))
    expired = [n for n in valid if n not in keep and not protected(instant(n)[0].date(), today)]
    stage("CLOCK_OR_BACKLOG")
    require(len(expired) <= 8)
    stage("RETENTION")
    for name in expired:
        tomb = STORE / (".deleting-" + secrets.token_hex(12))
        exclusive_move(STORE / name, tomb)
        shutil.rmtree(tomb)
        sync(STORE)


def bounded(argv, seconds=30, stdin=subprocess.DEVNULL, cap=4096):
    # Keep the pipe and the CLI bounded even if a restore prints without limit.
    import selectors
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


def sandbox(cli, create_args, decoder, cipher, expected, timeout=1200):
    name = "oq72-drill-" + secrets.token_hex(16)
    old = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP)}
    for s in old:
        signal.signal(s, cancelled)
    try:
        stage("DOCKER_CREATE")
        created = bounded(cli + ["create", "--name", name] + create_args, seconds=60)
        require(re.fullmatch(rb"[a-f0-9]{64}\n", created))
        stage("DECRYPT")
        # A direct pipe keeps decrypted bytes out of the filesystem and Python heap.
        child = subprocess.Popen(decoder, stdin=cipher, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                 env=CLEAN, start_new_session=True)
        try:
            stage("RESTORE")
            output = bounded(cli + ["start", "-a", "-i", name], timeout, stdin=child.stdout, cap=128)
            child.stdout.close()
            stage("DECRYPT")
            require(child.wait(timeout=10) == 0)
            stage("RESTORE_RECEIPT")
            require(output == expected)
        finally:
            if child.poll() is None:
                child.kill()
                child.wait()
            child.stdout.close()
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


def exercise(config, name, identity):
    stage("AGE_PIN")
    age = ROOT / "age"
    st = age.lstat()
    require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and st.st_uid == os.getuid()
            and stat.S_IMODE(st.st_mode) == 0o700 and st.st_size < 64*1024**2)
    require(sha(age.read_bytes()) == config["ageSha256"])
    require(bounded([str(age), "--version"], 10).strip() in (b"v1.4.0", b"1.4.0"))
    cli = engine()
    stage("IDENTITY")
    require(identity.is_absolute() and identity.resolve() == identity and
            str(identity).startswith("/Volumes/") and not str(identity).startswith(str(ROOT) + "/"))
    with checked(identity, 65536):
        pass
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
    args.extend(["--entrypoint", "/bin/bash", image, "/app/deploy/macos/offhost-sandbox.sh", name[:-4]])
    with checked(STORE / name / name, MAX_BYTES) as cipher:
        sandbox(cli, args, [str(age), "-d", "-i", str(identity)], cipher, f"V4_OK {table_count()} 0\n".encode())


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


def report(config, row):
    stage("DRILL_ACK")
    require(re.fullmatch(r"[1-9][0-9]{15}-[a-f0-9]{16}", row["runId"]) and type(row["passed"]) is bool)
    name = local_name(row["name"])
    require(row["matchedTables"] == (table_count() if row["passed"] else 0))
    ack = f'ack-drill {name} {row["matchedTables"]} {str(row["passed"]).lower()} {row["runId"]}'
    require(request(config, ack) == b"OK\n")


def drill(config, name, identity):
    stage("LOCAL_PAIR")
    checksum = pair(name)
    try:
        exercise(config, name, identity)
    except Exception:
        failure = ERROR
        try:
            report(config, record_drill(name, checksum, False))
        except Exception:
            print("OFFHOST_" + ERROR, file=sys.stderr)
        stage(failure)
        raise
    report(config, record_drill(name, checksum, True))


def main():
    os.umask(0o077)
    private(ROOT)
    private(STORE)
    config = json.loads(read(ROOT / "config.json", 8192))
    require(config.get("enabled") is True)
    stage("LOCK")
    fd = os.open(ROOT / "run.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        require(stat.S_ISREG(os.fstat(fd).st_mode) and os.fstat(fd).st_nlink == 1)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        now = dt.datetime.now(ICT)
        if sys.argv[1:] in (["pull"], ["retention"]):
            incomplete = sweep()
            if sys.argv[1:] == ["pull"]:
                count = pull(config, now)
            retention(now.date())
            stage("STAGING_CLEANUP")
            require(not incomplete)
            if sys.argv[1:] == ["pull"]:
                print("PULL_OK", count)
        elif sys.argv[1:2] == ["drill"] and len(sys.argv) == 4:
            drill(config, sys.argv[2], Path(sys.argv[3]))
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
