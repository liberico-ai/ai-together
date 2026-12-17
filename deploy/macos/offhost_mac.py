"""Private Mac pull. Fixed SSH grammar, bounded writes, local-only retention and operator drill."""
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


def pull(config, now):
    entries = listing(request(config, "list", 8192), now)
    for name in sorted(entries, key=instant):
        size, checksum = entries[name]
        target = STORE / name
        if not os.path.lexists(target):
            require(shutil.disk_usage(STORE).free >= size + 512*1024**2)
            stage = Path(tempfile.mkdtemp(prefix=".incoming-", dir=STORE))
            try:
                with (stage / name).open("xb") as dest:
                    request(config, "get " + name, size, dest)
                check_cipher(stage / name, checksum, size)
                write(stage / (name + ".sha256"), sidecar(name, checksum))
                sync(stage)
                require(not os.path.lexists(target))
                stage.rename(target)
            finally:
                if stage.exists():
                    shutil.rmtree(stage)
        sync(STORE)
        pair(name, checksum, size)
        require(request(config, "ack " + name + " " + checksum) == b"OK\n")
    return len(entries)


def protected(day, today):
    distance = (today-day).days
    months = 12*(today.year-day.year) + today.month-day.month
    return (distance < 30 or (day.weekday() == 6 and distance < 56)
            or (day.day == 1 and months < 12))


def retention(today):
    # No SSH, remote file list or remote clock is consulted for deletion.
    names = [name for name in os.listdir(STORE) if NAME.fullmatch(name)]
    if not names:
        return
    newest = max(names, key=instant)
    pair(newest)
    expired = []
    for name in names:
        day = instant(name)[0].date()
        require(day <= today)
        if name != newest and not protected(day, today):
            pair(name)
            expired.append(name)
    for name in expired:
        directory = STORE / name
        (directory / name).unlink()
        (directory / (name + ".sha256")).unlink()
        directory.rmdir()
    sync(STORE)


def exercise(config, name, identity):
    checksum = pair(name)
    age = ROOT / "age"
    st = age.lstat()
    require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and st.st_uid == os.getuid()
            and stat.S_IMODE(st.st_mode) == 0o700 and st.st_size < 64*1024**2)
    require(sha(age.read_bytes()) == config["ageSha256"])
    version = subprocess.run([str(age), "--version"], env=CLEAN, capture_output=True,
                             timeout=10, check=True).stdout.strip()
    require(version in (b"v1.4.0", b"1.4.0"))
    require(identity.is_absolute() and identity.resolve() == identity and
            str(identity).startswith("/Volumes/") and not str(identity).startswith(str(ROOT) + "/"))
    image = config["image"]
    require(re.fullmatch("sha256:[a-f0-9]{64}", image))
    with checked(identity, 65536):
        pass
    cipher = read(STORE / name / name, MAX_BYTES)
    require(sha(cipher) == checksum)
    # Operator-attended only. Neither the offline identity nor SSH state is mounted in Docker.
    data = subprocess.run([str(age), "-d", "-i", str(identity)], input=cipher, env=CLEAN,
                          capture_output=True, timeout=600, check=True).stdout
    require(data.startswith(b"PGDMP") and len(data) <= 512*1024**2)
    repo = ANCILLARY.parents[1]
    args = ["docker", "run", "--rm", "--pull=never", "--network=none", "--user=postgres",
            "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges",
            "--tmpfs", "/tmp:rw,noexec,nosuid,mode=1777,size=4096m", "-i"]
    for entry in ("migrations", "deploy/pre-restore.sql", "deploy/post-restore.sql", "deploy/restore-plan.py",
                  "scripts/verify-backup.sh", "deploy/macos/offhost-sandbox.sh"):
        args.extend(["-v", str(repo / entry) + ":/app/" + entry + ":ro"])
    args.extend(["--entrypoint", "/bin/bash", image, "/app/deploy/macos/offhost-sandbox.sh", name[:-4]])
    run = subprocess.run(args, input=data, capture_output=True, timeout=1200, env=CLEAN, check=True)
    require(run.stdout == b"V4_OK 81 0\n")


def drill(config, name, identity):
    instant(name)
    passed = False
    try:
        exercise(config, name, identity)
        passed = True
    finally:
        tables = 81 if passed else 0
        receipt = dict(name=name, matchedTables=tables, passed=passed,
                       verifiedAt=dt.datetime.now(dt.timezone.utc).isoformat())
        with tempfile.TemporaryDirectory(dir=ROOT) as scratch:
            tmp = Path(scratch) / "drill.json"
            write(tmp, json.dumps(receipt).encode())
            os.replace(tmp, ROOT / "offhost-drill.json")
            sync(ROOT)
        ack = f"ack-drill {name} {tables} " + str(passed).lower()
        require(request(config, ack) == b"OK\n")


def main():
    os.umask(0o077)
    private(ROOT)
    private(STORE)
    config = json.loads(read(ROOT / "config.json", 8192))
    require(config.get("enabled") is True)
    fd = os.open(ROOT / "run.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        require(stat.S_ISREG(os.fstat(fd).st_mode) and os.fstat(fd).st_nlink == 1)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        now = dt.datetime.now(ICT)
        if sys.argv[1:] == ["pull"]:
            retention(now.date())
            print("PULL_OK", pull(config, now))
        elif sys.argv[1:] == ["retention"]:
            retention(now.date())
        elif sys.argv[1:2] == ["drill"] and len(sys.argv) == 4:
            drill(config, sys.argv[2], Path(sys.argv[3]))
            print("DRILL_OK")
        else:
            raise ValueError()
    finally:
        os.close(fd)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        print("OFFHOST_FAILED", file=sys.stderr)
        sys.exit(1)
