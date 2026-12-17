"""Option A only. Encrypt the entire V4 dump. No cloud, database or SSH client."""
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
            settings[key] = value
    require(settings.get("LIBETECH_OFFHOST_ENABLED") == "1")
    return settings


def syncdir():
    fd = os.open(OUT, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_atomic(target, data):
    fd, tmp = tempfile.mkstemp(dir=OUT)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, target)
        syncdir()
    finally:
        Path(tmp).unlink(missing_ok=True)


def checked_pair(root, name):
    raw = read(root / name, LIMIT)
    sha = digest(raw)
    require(read(root / (name + ".sha256"), 256) == f"{sha}  {name}\n".encode())
    return raw, sha


def encrypted(name):
    captured, _ = stamp(name)
    require(time.time() - captured <= TTL)
    raw, sha = checked_pair(OUT, name)
    require(raw.startswith(b"age-encryption.org/v1\n"))
    return raw, sha


def prune():
    for item in OUT.iterdir():
        if NAME.fullmatch(item.name) and time.time() - stamp(item.name)[0] > TTL:
            side = OUT / (item.name + ".sha256")
            with opened(item, LIMIT), opened(side, 256):
                item.unlink()
                side.unlink()
    syncdir()


def encrypt(settings):
    directory(BACKUPS)
    prune()
    with opened(BACKUPS / ".backup.lock", 4096, empty=True) as lock:
        fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
        names = [p.name for p in BACKUPS.iterdir() if NAME.fullmatch(p.name + ".age")]
        latest = max(names, key=lambda n: stamp(n + ".age"))
        name = latest + ".age"
        require(time.time() - stamp(name)[0] <= TTL)
        # The same immutable bytes are checked and passed to age. Never reopen the dump.
        data, _ = checked_pair(BACKUPS, latest)
        require(data.startswith(b"PGDMP") and len(data) <= 512 * 1024**2)
    binary = Path.home() / ".local/libexec/libetech/age/1.4.0/age"
    require(binary.resolve() == binary)
    recipient = read(CONFIG / "recipient.pub", 4096)
    require(re.fullmatch(rb"age1(?:[a-z0-9]{58}|pq1[a-z0-9]{1952})\n", recipient))
    require(digest(recipient) == settings["LIBETECH_OFFHOST_RECIPIENT_SHA256"])
    dest = OUT / name
    with opened(binary, 64 * 1024**2, executable=True) as tool:
        require(digest(tool.read()) == settings["LIBETECH_OFFHOST_AGE_SHA256"])
        exe = "/proc/self/fd/" + str(tool.fileno())
        version = subprocess.run([exe, "--version"], pass_fds=(tool.fileno(),), env={},
                                 capture_output=True, timeout=10, check=True).stdout.strip()
        require(version in (b"v1.4.0", b"1.4.0"))
        if os.path.lexists(dest):
            encrypted(name)
            return
        require(shutil.disk_usage(OUT).free >= len(data) * 2 + 512 * 1024**2)
        # Only the pinned public recipient goes to this anonymous descriptor.
        with os.fdopen(os.memfd_create("recipient"), "w+b") as pub:
            pub.write(recipient)
            pub.seek(0)
            args = [exe, "-R", "/proc/self/fd/" + str(pub.fileno())]
            raw = subprocess.run(args, input=data, pass_fds=(tool.fileno(), pub.fileno()), env={},
                                 capture_output=True, timeout=600, check=True).stdout
    require(raw.startswith(b"age-encryption.org/v1\n") and len(data) < len(raw) <= LIMIT)
    write_atomic(OUT / (name + ".sha256"), f"{digest(raw)}  {name}\n".encode())
    write_atomic(dest, raw)
    encrypted(name)


def receipt(file):
    if not os.path.lexists(file):
        return None
    row = json.loads(read(file, 2048))
    stamp(row["name"])
    require(SHA.fullmatch(row["sha256"]) and row["device"] == DEVICE)
    return row


def save(file, value):
    write_atomic(file, (json.dumps(value, separators=(",", ":")) + "\n").encode())


def acknowledge(name, expected):
    require(SHA.fullmatch(expected) and encrypted(name)[1] == expected)
    archive = OUT / (name + ".ack.json")
    record = receipt(archive)
    if record is None:
        record = dict(name=name, sha256=expected, receivedAt=iso(), device=DEVICE)
        save(archive, record)
    require(record["sha256"] == expected)
    current = OUT / "offhost-receipt.json"
    prior = receipt(current)
    if prior is None or stamp(prior["name"]) < stamp(name):
        save(current, record)
    elif prior["name"] == name:
        require(record == prior)


def drill(name, tables, passed):
    stamp(name)
    require(re.fullmatch(r"0|[1-9][0-9]{0,2}", tables) and passed in ("true", "false"))
    require(passed != "true" or tables == "81")
    proof = receipt(OUT / (name + ".ack.json"))
    require(proof and proof["name"] == name)
    target = OUT / "offhost-drill.json"
    prior = receipt(target)
    if prior and prior["name"] == name and prior["passed"] == (passed == "true") and prior["matchedTables"] == int(tables):
        return
    save(target, dict(proof, verifiedAt=iso(), matchedTables=int(tables), passed=passed == "true"))


def serve(command):
    tokens = command.split(" ")
    if command == "list":
        lines = []
        for name in sorted(os.listdir(OUT)):
            if NAME.fullmatch(name) and time.time() - stamp(name)[0] <= TTL:
                require(len(lines) < 32)
                raw, sha = encrypted(name)
                lines.append(f"{name} {len(raw)} {sha}\n")
        sys.stdout.write("".join(lines))
    elif len(tokens) == 2 and tokens[0] == "get":
        sys.stdout.buffer.write(encrypted(tokens[1])[0])
    elif len(tokens) == 3 and tokens[0] == "ack":
        acknowledge(*tokens[1:])
        print("OK")
    elif len(tokens) == 4 and tokens[0] == "ack-drill":
        drill(*tokens[1:])
        print("OK")
    else:
        raise ValueError()


def main():
    os.umask(0o077)
    settings = configuration()
    require(sys.argv[1:] in (["encrypt"], ["serve"]))
    if sys.argv[1] == "encrypt":
        OUT.mkdir(mode=0o700, exist_ok=True)
    directory(OUT)
    fd = os.open(OUT, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if sys.argv[1] == "serve":
            serve(os.environ.get("SSH_ORIGINAL_COMMAND", ""))
        else:
            encrypt(settings)
    finally:
        os.close(fd)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        sys.stderr.buffer.write(ERROR)
        sys.exit(1)
