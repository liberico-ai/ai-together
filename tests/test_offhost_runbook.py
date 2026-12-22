"""§11.4 black-box tests. Only temporary files, the real receipt writer and local stubs."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
DRILL = """\
umask 077
exec python3 -IB - "$1" <<'PY'
import os, runpy, sys
from pathlib import Path
home = Path.home()
m = runpy.run_path(str(home/'.libetech-pull/release/deploy/macos/offhost_mac.py'))
m['record_drill'](sys.argv[1], os.environ['EXPECTED'], True)
print('DRILL_OK')
PY
"""
DOCKER = """\
#!/bin/bash
set -eu
test "$1" = --host && test "$2" = "unix://$HOME/.docker/run/docker.sock" && test "$3" = ps || exit 2
case "$SCENARIO" in
    hold)
        echo ready > "$HOME/ready"
        for ((i=0; i<500; i++)); do
            if [ -f "$HOME/release" ]; then exit 0; fi
            /bin/sleep 0.02
        done
        exit 3 ;;
    leftover) echo oq72-drill-fixture ;;
    unavailable) exit 4 ;;
esac
"""


class SenderLog(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        root = self.home/'.libetech-pull'
        root.mkdir(mode=0o700)
        (root/'logs').mkdir(mode=0o700)
        self.log = root/'logs/drill-sender.jsonl'
        self.drills = root/'drills'
        mac = root/'release/deploy/macos'
        mac.mkdir(parents=True)
        self.module = mac/'offhost_mac.py'
        shutil.copy(ROOT/'deploy/macos/offhost_mac.py', self.module)
        shutil.copy(ROOT/'deploy/offhost-policy.json', mac.parent)
        (mac/'offhost-drill.sh').write_text(DRILL)
        (self.home/'python3').symlink_to(sys.executable)
        docker = self.home/'docker'
        docker.write_text(DOCKER)
        docker.chmod(0o700)
        doc = (ROOT/'docs/RUNBOOK-BACKUP.md').read_text()
        section = doc.split('**Nhật ký bên gửi.**', 1)[1]
        self.block = section.split('```bash\n', 1)[1].split('\n```', 1)[0]
        self.env = dict(HOME=str(self.home), PATH=str(self.home), R=str(root),
                        NAME='libetech-ai-os-20261201T023000Z.dump', EXPECTED='a'*64)

    def start(self, scenario):
        return subprocess.Popen(['/bin/bash', '-euc', self.block], text=True, cwd=self.home,
                                env=dict(self.env, SCENARIO=scenario), stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def finish(self, proc, error=None):
        try:
            out, err = proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            raise
        self.assertNotIn('Traceback', err)
        if error:
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn(error, err.splitlines())
            self.assertNotIn('DRILL_OK', out.splitlines())
            if error.startswith('DRILL_LOG_'):
                self.assertNotIn('DRILL_LOGGED', out)
        else:
            self.assertEqual(proc.returncode, 0, err)
            self.assertIn('DRILL_OK', out.splitlines())

    def test_container_check_controls_final_result(self):
        for scenario, expected in [('leftover', 'LEFTOVER'), ('unavailable', 'DOCKER_ERROR')]:
            with self.subTest(scenario=scenario):
                self.finish(self.start(scenario), 'DRILL_STOP')
                row = json.loads(self.log.read_bytes().splitlines()[-1])
                self.assertTrue(row['passed'])
                self.assertEqual((row['containerCheck'], row['outcome']), (expected, 'STOP'))

    def test_bad_log_preserved_before_drill(self):
        for suffix, mode, error in [(b'{"partial":', 0o600, 'DRILL_LOG_DAMAGED'),
                                    (b'{bad}\n', 0o600, 'DRILL_LOG_DAMAGED'),
                                    (b'', 0o644, 'DRILL_LOG_UNSAFE')]:
            with self.subTest(suffix=suffix, mode=mode):
                self.log.write_bytes(suffix)
                self.log.chmod(mode)
                self.finish(self.start('clear'), error)
                self.assertEqual(self.log.read_bytes(), suffix)
                self.assertFalse(self.drills.exists())

    def test_log_sync_error_cannot_confirm_success(self):
        # Only the fixture's log directory fails to sync, after the append.
        with self.module.open('a') as stream:
            stream.write("""
_sync = sync
def sync(folder):
    if folder == ROOT/'logs':
        raise OSError('fixture')
    _sync(folder)
""")
        self.finish(self.start('clear'), 'DRILL_LOG_IO')
        self.assertEqual(len(self.log.read_bytes().splitlines()), 1)

    def test_preserve_existing_records_without_container_status(self):
        self.finish(self.start('clear'))
        legacy = json.loads(self.log.read_text())
        del legacy['outcome'], legacy['containerCheck']
        original = (json.dumps(legacy)+'\n').encode()
        self.log.write_bytes(original)
        self.finish(self.start('clear'))
        self.assertTrue(self.log.read_bytes().startswith(original))
        self.assertEqual(len(self.log.read_bytes().splitlines()), 2)

    def test_lock_covers_docker_and_append(self):
        self.finish(self.start('clear'))
        old = self.log.read_bytes()
        first = self.start('hold')
        try:
            deadline = time.monotonic() + 8
            while not (self.home/'ready').exists():
                self.assertIsNone(first.poll(), 'first run exited before the Docker check')
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.02)
            self.finish(self.start('clear'), 'DRILL_LOG_BUSY')
            self.assertEqual(self.log.read_bytes(), old)
            self.assertEqual(len(list(self.drills.iterdir())), 2)
        finally:
            (self.home/'release').touch()
            self.finish(first)
        self.assertTrue(self.log.read_bytes().startswith(old))
        self.finish(self.start('clear'))  # Lock released after the first run.
        rows = [json.loads(line) for line in self.log.read_bytes().splitlines()]
        self.assertEqual(len(rows), 3)
        self.assertEqual(len({row['runId'] for row in rows}), 3)
        self.assertTrue(all(row['outcome'] == 'READY_FOR_STEP_5' for row in rows))


if __name__ == '__main__':
    unittest.main()
