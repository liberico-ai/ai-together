"""Prove the named sandbox disappears after a timeout and a caught cancellation."""
import importlib.util
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import threading
from unittest.mock import patch

path = Path(__file__).resolve().parents[1] / "deploy/macos/offhost_mac.py"
spec = importlib.util.spec_from_file_location("client", path)
client = importlib.util.module_from_spec(spec)
spec.loader.exec_module(client)
cli = client.engine() if sys.platform == "darwin" else ["docker", "--host", "unix:///var/run/docker.sock"]
image = client.bounded(cli + ["image", "inspect", os.environ["OQ72_TEST_IMAGE"], "--format", "{{.Id}}"]).strip().decode()
args = ["--pull=never", "--network=none", "--user=postgres", "--read-only", "--cap-drop=ALL",
        "--memory=256m", "--memory-swap=256m", "--pids-limit=32", "--log-driver=none",
        "--tmpfs", "/tmp:rw,noexec,nosuid,mode=1777,size=4m", "-i", "--entrypoint", "/bin/bash", image, "-c",
        'cat >/tmp/clear && test "$(cat /tmp/clear)" = PGDMPsynthetic && touch /tmp/loaded && sleep 90']


def exercise(cancel):
    token = os.urandom(16).hex()
    name = "oq72-drill-" + token
    ready = threading.Event()
    done = threading.Event()

    def watch():
        while not done.wait(0.15):
            try:
                client.bounded(cli + ["exec", name, "test", "-f", "/tmp/loaded"], seconds=3)
            except (OSError, ValueError, subprocess.SubprocessError):
                continue
            ready.set()
            if cancel and not done.is_set():
                subprocess.run(["/bin/kill","-TERM",str(os.getpid())],check=True)
            break

    worker = threading.Thread(target=watch,daemon=True)
    worker.start()
    try:
        with patch.object(client.secrets,"token_hex",return_value=token):
            with tempfile.TemporaryFile() as dump:
                dump.write(b"PGDMPsynthetic")
                dump.seek(0)
                client.sandbox(cli,args,dump,b"unreachable",timeout=20 if cancel else 6)
    except (TimeoutError, client.DrillCancelled) as exc:
        assert ready.is_set(), "missing loaded marker"
        assert isinstance(exc, client.DrillCancelled if cancel else TimeoutError)
    else:
        raise AssertionError("interruption was not observed")
    finally:
        done.set()
        worker.join(5)
    assert ready.is_set()
    assert client.bounded(cli+["ps","-a","--format","{{.Names}}","--filter","name=^/"+name+"$"]) == b""


exercise(False)
exercise(True)
print("LOADED_TIMEOUT_REMOVED LOADED_SIGTERM_REMOVED")
