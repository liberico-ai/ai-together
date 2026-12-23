"""Inserted only into the test's private copy of the worker. No SSH or real Docker."""
SSH = "/nonexistent-fixture-only"


def operator_config():
    return {}


def exercise(config, name, checksum):
    if os.environ["MODE"] == "failed":
        raise ValueError()


def request(config, command):
    action = command.split()[0]
    assert action in ("begin-drill", "ack-drill", "confirm-drill")
    if action == "confirm-drill":
        *_, run, attempt, journal_sha, container_check = command.split()
        journal = (ROOT/"logs/drill-sender.jsonl").read_bytes()
        assert hashlib.sha256(journal).hexdigest() == journal_sha and container_check == "CLEAR"
        row = json.loads(journal.splitlines()[-1])
        assert row["attempt"] == attempt and row["runId"] == run
        assert row["outcome"] == "CHECK_COMMIT" and row["containerCheck"] == "CLEAR"
        assert not (ROOT/"drill-sender.pending").exists()
        assert hashlib.sha256((ROOT/f"drill-sender.{attempt}.committed").read_bytes()).hexdigest() == attempt
    with (ROOT/"trace").open("a") as trace:
        print(command, file=trace)
    mode = os.environ["MODE"]
    if mode == "offline-" + action:
        raise OSError()
    result = subprocess.run([sys.executable, "-IB", os.environ["RECEIVER"], "serve"],
                            capture_output=True, timeout=5, check=True,
                            env={"HOME": str(Path.home()), "PATH": "/usr/bin:/bin",
                                 "SSH_ORIGINAL_COMMAND": command})
    if mode == "lost-" + action:
        raise OSError()
    return result.stdout


_real_sync = sync


def sync(folder):
    if os.environ["MODE"] == "journal-io" and folder == ROOT / "logs":
        raise OSError()
    _real_sync(folder)
