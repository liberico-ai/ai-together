"""Operator drill journal. A durable intent precedes the worker and survives failed writes."""
import datetime as dt
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import secrets
import stat
import subprocess
import sys
import tempfile
import time

MAC = Path(__file__).resolve().parent
client = runpy.run_path(str(MAC / "offhost_mac.py"))
ROOT = client["ROOT"]
LOGS = ROOT / "logs"
LOG = LOGS / "drill-sender.jsonl"
PENDING = ROOT / "drill-sender.pending"
FIELDS = {"startedUs", "name", "expectedSha256", "exitCode", "runId", "verifiedAt",
          "passed", "matchedTables", "sha256", "evidence"}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def exists(path):
    try:
        path.lstat()  # Even a dangling link must block the operation.
        return True
    except FileNotFoundError:
        return False


def lock_log():
    try:
        client["private"](ROOT)
        client["private"](LOGS)
        flags = os.O_RDWR | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK
        if not exists(PENDING):
            flags |= os.O_CREAT
        fd = os.open(LOG, flags, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        s = os.fstat(fd)
        if (not stat.S_ISREG(s.st_mode) or s.st_uid != os.getuid() or
                s.st_nlink != 1 or stat.S_IMODE(s.st_mode) != 0o600):
            sys.exit("DRILL_LOG_UNSAFE")
        return fd
    except BlockingIOError:
        sys.exit("DRILL_LOG_BUSY")
    except (OSError, ValueError):
        sys.exit("DRILL_LOG_UNSAFE")


def history(fd):
    with os.fdopen(fd, "rb", closefd=False) as stream:
        stream.seek(0)
        data = stream.read()
    try:
        for line in data.splitlines(keepends=True):
            row = json.loads(line)
            if not line.endswith(b"\n") or not isinstance(row, dict) or not FIELDS <= row.keys():
                sys.exit("DRILL_LOG_DAMAGED")
    except (ValueError, RecursionError):
        sys.exit("DRILL_LOG_DAMAGED")
    return data


def receipts():
    folder = ROOT / "drills"
    if not exists(folder):
        return set()
    client["private"](folder)
    return set(folder.iterdir())


def observe(entry, before, end):
    try:
        path, = receipts() - before
        raw = client["read"](path, 2048)
        row = json.loads(raw)
        run = row["runId"]
        if not re.fullmatch(r"[1-9][0-9]{15}-[a-f0-9]{16}", run) or path.name != run + ".json":
            return
        us = int(run[:16])
        when = dt.datetime.fromtimestamp(us / 1e6, dt.timezone.utc)
        if (not entry["startedUs"] <= us <= end or row["name"] != entry["name"] or
                row["sha256"] != entry["expectedSha256"] or
                row["verifiedAt"] != when.isoformat(timespec="milliseconds").replace("+00:00", "Z") or
                type(row["passed"]) is not bool or type(row["matchedTables"]) is not int or
                row["matchedTables"] != (client["table_count"]() if row["passed"] else 0)):
            return
        entry.update({k: row[k] for k in ("runId", "verifiedAt", "passed", "matchedTables", "sha256")})
        if client["read"](ROOT / "offhost-drill.json", 2048) == raw:
            entry["evidence"] = "MATCH"
    except (KeyError, OSError, TypeError, ValueError, RecursionError):
        return  # Preserve the incomplete attempt, never fall back to an older receipt.


def check_containers():
    try:
        check = subprocess.run(["docker", "--host", "unix://" + str(Path.home()/".docker/run/docker.sock"),
                                "ps", "-a", "--filter", "name=oq72-drill-", "--format", "{{.Names}}"],
                               check=True, capture_output=True, timeout=30)
        return "LEFTOVER" if check.stdout else "CLEAR"
    except (OSError, subprocess.SubprocessError):
        return "DOCKER_ERROR"


def finish(fd, intent, state, expected):
    # No success marker until both the append and the directory are durable.
    os.fsync(fd)
    client["sync"](LOGS)
    if (not os.path.samestat(os.fstat(fd), LOG.lstat()) or
            os.pread(fd, len(expected) + 1, 0) != expected or
            client["read"](PENDING, 2048) != intent):
        sys.exit("DRILL_LOG_IO")
    target = ROOT / ("drill-sender." + digest(intent) + "." + state)
    if exists(target):
        sys.exit("DRILL_LOG_UNSAFE")
    if state == "reconciled":
        # A crash during publication can leave both files. Preserve both,
        # but never keep an interrupted proof eligible for confirmation.
        proof = target.with_suffix(".committed")
        if exists(proof):
            if client["read"](proof, 2048) != intent:
                sys.exit("DRILL_LOG_MISMATCH")
            client["exclusive_move"](proof, target.with_suffix(".interrupted"))
        os.rename(PENDING, target)
        return
    # Keep the durable veto until the proof itself has reached disk.
    with tempfile.TemporaryDirectory(dir=ROOT) as scratch:
        staged = Path(scratch) / "proof"
        client["write"](staged, intent)
        client["exclusive_move"](staged, target)
    if client["read"](target, 2048) != intent:
        sys.exit("DRILL_LOG_MISMATCH")
    PENDING.unlink()


def reconcile(fd, intent_sha, log_sha):
    # No worker, append, truncation or promotion of a failed attempt here.
    data = history(fd)
    raw = client["read"](PENDING, 2048)
    if digest(raw) != intent_sha or digest(data) != log_sha:
        sys.exit("DRILL_LOG_MISMATCH")
    meta = json.loads(raw)
    offset = meta["priorBytes"]
    if (type(offset) is not int or not 0 <= offset <= len(data) or
            digest(data[:offset]) != meta["priorSha256"]):
        sys.exit("DRILL_LOG_MISMATCH")
    tail = data[offset:]
    if tail and (tail.count(b"\n") != 1 or json.loads(tail).get("attempt") != intent_sha):
        sys.exit("DRILL_LOG_MISMATCH")
    finish(fd, raw, "reconciled", data)
    print("DRILL_LOG_RECONCILED", intent_sha, log_sha)


def require_previous_proof(prior):
    if not prior:
        return
    last = json.loads(prior.splitlines()[-1])
    if "attempt" not in last:  # Records from before the journal protocol.
        return
    key = last["attempt"]
    if not isinstance(key, str) or not client["SHA"].fullmatch(key):
        sys.exit("DRILL_LOG_DAMAGED")
    proofs = [ROOT / f"drill-sender.{key}.{s}" for s in ("committed", "reconciled")]
    found = [p for p in proofs if exists(p)]
    if len(found) != 1 or digest(client["read"](found[0], 2048)) != key:
        sys.exit("DRILL_LOG_MISMATCH")


def notify(config, command, error):
    try:
        if client["request"](config, command) == b"OK\n":
            return
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        pass
    sys.exit(error)


def run(fd, name, sha):
    if exists(PENDING):
        sys.exit("DRILL_LOG_PENDING")
    client["local_name"](name)
    if not client["SHA"].fullmatch(sha):
        sys.exit("DRILL_LOG_INPUT")
    prior = history(fd)
    require_previous_proof(prior)
    before = receipts()
    config = client["operator_config"]()
    start = time.time_ns() // 1000
    intent = json.dumps(dict(nonce=secrets.token_hex(16), startedUs=start,
                             parentPid=os.getpid(), priorBytes=len(prior),
                             priorSha256=digest(prior), name=name, expectedSha256=sha)).encode()
    # Persist the veto first. Never depend on another write to record an I/O error.
    with tempfile.TemporaryDirectory(dir=ROOT) as scratch:
        staged = Path(scratch) / "intent"
        client["write"](staged, intent)
        client["exclusive_move"](staged, PENDING)  # No replace, then fsync(ROOT).
    with client["checked"](PENDING, 2048) as marker:
        if marker.read() != intent:
            sys.exit("DRILL_LOG_IO")
        notify(config, f"begin-drill {name} {sha} {start} {digest(intent)}", "DRILL_BEGIN_UNVERIFIED")
        # Keep the lock until the worker exits even if the parent is interrupted.
        result = subprocess.run(["/bin/bash", MAC / "offhost-drill.sh", name],
                                stdin=marker, stdout=subprocess.PIPE, pass_fds=(fd,))
    entry = dict(attempt=digest(intent), startedUs=start, name=name, expectedSha256=sha,
                 exitCode=result.returncode, runId=None, verifiedAt=None, passed=None,
                 matchedTables=None, sha256=None, evidence="INCOMPLETE")
    observe(entry, before, time.time_ns() // 1000)
    containers = check_containers()
    ready = (result.returncode == 0 and result.stdout == b"DRILL_OK\n" and
             entry["passed"] is True and entry["evidence"] == "MATCH" and containers == "CLEAR")
    entry.update(containerCheck=containers, outcome="CHECK_COMMIT" if ready else "STOP")
    line = (json.dumps(entry) + "\n").encode()
    if os.write(fd, line) != len(line):
        sys.exit("DRILL_LOG_IO")
    finish(fd, intent, "committed", prior + line)
    print("DRILL_LOGGED", line.decode().strip())
    if not ready:
        sys.exit("DRILL_STOP")
    # The worker's ACK is provisional. Only this path can confirm a journaled run.
    # Do not let a pending name reappear after a power loss following confirmation.
    try:
        client["sync"](ROOT)
    except OSError:
        sys.exit("DRILL_CONFIRM_UNVERIFIED")
    journal_sha = digest(prior + line)
    notify(config, f"confirm-drill {name} {sha} {entry['matchedTables']} {entry['runId']} "
                   f"{entry['attempt']} {journal_sha} CLEAR",
           "DRILL_CONFIRM_UNVERIFIED")
    print("DRILL_CONFIRMED", entry["runId"], journal_sha)
    print("READY_FOR_STEP_5", entry["attempt"])
    print("DRILL_OK")


def main():
    os.umask(0o077)
    if len(sys.argv) != 4 or sys.argv[1] not in ("drill", "reconcile"):
        sys.exit("DRILL_LOG_INPUT")
    if sys.argv[1] == "reconcile" and not exists(PENDING):
        sys.exit("DRILL_LOG_MISMATCH")
    fd = lock_log()
    try:
        if sys.argv[1] == "reconcile":
            reconcile(fd, *sys.argv[2:])
        else:
            run(fd, *sys.argv[2:])
    finally:
        os.close(fd)


if __name__ == "__main__":
    try:
        main()
    except (OSError, subprocess.SubprocessError):
        sys.exit("DRILL_LOG_IO")
    except (ValueError, KeyError, TypeError, RecursionError):
        sys.exit("DRILL_LOG_DAMAGED")
