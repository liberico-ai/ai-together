"""§11.4 black-box tests. Only temporary files, the real receipt writer and local stubs."""
import hashlib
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
scenario = os.environ['SCENARIO']
if scenario == 'early':
    sys.exit(1)
m['record_drill'](sys.argv[1], os.environ['EXPECTED'], scenario != 'failed')
if scenario in ('failed','lost'):
    sys.exit(1)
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

CONTROL = r"""
# Test copy only. Record every call and require disk evidence before final ACK.
def operator_config():
    return {}
def request(config, command):
    fields = command.split()
    action = fields[0]
    with (ROOT/'calls').open('a') as calls:
        print(command, file=calls)
    if action == 'begin-drill':
        assert (ROOT/'drill-sender.pending').is_file()
        if os.environ['SCENARIO'] == 'begin-lost':
            raise OSError()
    else:
        assert action == 'confirm-drill'
        row = json.loads((ROOT/'logs/drill-sender.jsonl').read_bytes().splitlines()[-1])
        assert row['containerCheck']=='CLEAR' and row['outcome']=='CHECK_COMMIT'
        assert not (ROOT/'drill-sender.pending').exists()
        assert (ROOT/('drill-sender.'+row['attempt']+'.committed')).is_file()
        journal = (ROOT/'logs/drill-sender.jsonl').read_bytes()
        assert fields[1:]==[row['name'],row['sha256'],str(row['matchedTables']),row['runId'],row['attempt'],
                            hashlib.sha256(journal).hexdigest(),'CLEAR']
        if os.environ['SCENARIO'] == 'confirm-lost':
            return b''
    return b'OK\n'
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
        self.pending = root/'drill-sender.pending'
        self.root = root
        self.drills = root/'drills'
        mac = root/'release/deploy/macos'
        mac.mkdir(parents=True)
        self.module = mac/'offhost_mac.py'
        self.module.write_text((ROOT/'deploy/macos/offhost_mac.py').read_text()+CONTROL)
        self.sender = mac/'offhost_sender.py'
        shutil.copy(ROOT/'deploy/macos/offhost_sender.py', self.sender)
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
            self.assertNotIn('READY_FOR_STEP_5', out)
            if error.startswith('DRILL_LOG_'):
                self.assertNotIn('DRILL_LOGGED', out)
        else:
            self.assertEqual(proc.returncode, 0, err)
            self.assertIn('DRILL_OK', out.splitlines())
            last = json.loads(self.log.read_bytes().splitlines()[-1])
            self.assertIn('READY_FOR_STEP_5 '+last['attempt'], out.splitlines())
            self.assertEqual(last['outcome'], 'CHECK_COMMIT')
            self.assertFalse(self.pending.exists())
            proof = self.root/('drill-sender.'+last['attempt']+'.committed')
            self.assertEqual(hashlib.sha256(proof.read_bytes()).hexdigest(), last['attempt'])

    def snapshot(self):
        return {p: p.read_bytes() for p in (self.log, self.pending, self.root/'calls', self.root/'offhost-drill.json',
                                            *self.drills.glob('*')) if p.exists()}

    def assert_blocked(self):
        self.assertTrue(self.pending.is_file())
        old = self.snapshot()
        self.finish(self.start('clear'), 'DRILL_LOG_PENDING')  # Fresh interpreter, fault removed.
        for action in ('drill', 'retry'):
            proc = subprocess.run([sys.executable, '-IB', self.module, action, self.env['NAME']],
                                  env=self.env, capture_output=True, text=True, timeout=10,
                                  stdin=subprocess.DEVNULL)
            self.assertNotEqual(proc.returncode, 0)
            self.assertEqual(proc.stderr.strip(), 'OFFHOST_DRILL_LOG_PENDING')
        self.assertEqual(self.snapshot(), old)

    def reconcile(self, error=None, pending_sha=None, log_sha=None):
        old = self.snapshot()
        attempt = pending_sha or hashlib.sha256(old[self.pending]).hexdigest()
        log_hash = log_sha or hashlib.sha256(old[self.log]).hexdigest()
        proc = subprocess.run([sys.executable, '-IB', self.sender, 'reconcile', attempt, log_hash],
                              env=self.env, capture_output=True, text=True, timeout=10)
        if error:
            self.assertNotEqual(proc.returncode, 0)
            self.assertEqual(proc.stderr.strip(), error)
            self.assertFalse(proc.stdout)
        else:
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(proc.stdout.strip(), f'DRILL_LOG_RECONCILED {attempt} {log_hash}')
            self.assertFalse((self.root/f'drill-sender.{attempt}.committed').exists())
            proof = self.root/f'drill-sender.{attempt}.reconciled'
            self.assertEqual(proof.read_bytes(), old.pop(self.pending))
        self.assertEqual(self.snapshot(), old)

    def fault(self, code, exit_code=None):
        # Inject into the temporary copy only. No switches in the shipped CLI.
        clean = self.sender.read_text()
        main = 'if __name__ == "__main__":'
        self.assertEqual(clean.count(main), 1)
        self.sender.write_text(clean.replace(main, code+'\n'+main))
        try:
            proc = self.start('clear')
            if exit_code is None:
                self.finish(proc, 'DRILL_LOG_IO')
            else:
                self.assertEqual(proc.communicate(timeout=10), ('', ''))
                self.assertEqual(proc.returncode, exit_code)
        finally:
            self.sender.write_text(clean)

    def test_container_check_controls_final_result(self):
        for scenario, expected in [('leftover', 'LEFTOVER'), ('unavailable', 'DOCKER_ERROR')]:
            with self.subTest(scenario=scenario):
                self.finish(self.start(scenario), 'DRILL_STOP')
                row = json.loads(self.log.read_bytes().splitlines()[-1])
                self.assertTrue(row['passed'])
                self.assertEqual((row['containerCheck'], row['outcome']), (expected, 'STOP'))
        self.assertNotIn('confirm-drill', (self.root/'calls').read_text())

    def test_disconnected_begin_or_final_never_announces_success(self):
        self.finish(self.start('begin-lost'), 'DRILL_BEGIN_UNVERIFIED')
        self.assertFalse(self.drills.exists())
        self.assert_blocked()
        self.reconcile()
        self.finish(self.start('confirm-lost'), 'DRILL_CONFIRM_UNVERIFIED')
        self.assertFalse(self.pending.exists())
        self.finish(self.start('clear'))
        rows = [json.loads(line) for line in self.log.read_bytes().splitlines()]
        self.assertNotEqual(rows[0]['attempt'], rows[1]['attempt'])
        self.assertNotEqual(rows[0]['runId'], rows[1]['runId'])
        calls = (self.root/'calls').read_text().splitlines()
        self.assertEqual([c.split()[0] for c in calls], ['begin-drill']*2+['confirm-drill','begin-drill','confirm-drill'])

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

    def test_stops_on_failed_restore_lost_ack_and_absent_receipt(self):
        self.finish(self.start('clear'))
        for mode, passed in [('failed', False), ('lost', True), ('early', None)]:
            with self.subTest(mode=mode):
                self.finish(self.start(mode), 'DRILL_STOP')
                row = json.loads(self.log.read_bytes().splitlines()[-1])
                self.assertIs(row['passed'], passed)
                self.assertEqual(row['outcome'], 'STOP')
                self.assertNotEqual(row['exitCode'], 0)
                if passed is None:
                    self.assertIsNone(row['runId'])

    def test_log_sync_error_cannot_confirm_success(self):
        self.fault("""
_sync = client['sync']
def sync(folder):
    if folder == LOGS:
        raise OSError('fixture directory sync')
    _sync(folder)
client['sync'] = sync
""")
        self.assertEqual(len(self.log.read_bytes().splitlines()), 1)
        self.assertNotIn(b'READY_FOR_STEP_5', self.log.read_bytes())
        self.assert_blocked()
        self.reconcile('DRILL_LOG_MISMATCH', pending_sha='0'*64)
        self.reconcile('DRILL_LOG_MISMATCH', log_sha='0'*64)
        self.reconcile()
        self.finish(self.start('clear'))
        rows = [json.loads(line) for line in self.log.read_bytes().splitlines()]
        self.assertEqual(len(rows), 2)
        self.assertNotEqual(rows[0]['runId'], rows[1]['runId'])
        self.assertNotEqual(rows[0]['attempt'], rows[1]['attempt'])

    def test_file_sync_fails_and_disk_cannot_record_the_error(self):
        self.finish(self.start('clear'))
        old = self.log.read_bytes()
        self.fault("""
_fsync = os.fsync
def fail(*args, **kwargs):
    raise OSError('fixture disk error')
def fsync(fd):
    if os.path.samestat(os.fstat(fd), LOG.lstat()):
        os.write = os.open = os.rename = os.fsync = fail
        fail()
    _fsync(fd)
os.fsync = fsync
""")
        failed = self.log.read_bytes()
        self.assertTrue(failed.startswith(old))
        self.assertEqual(failed[len(old):].count(b'\n'), 1)
        self.assertNotIn(b'READY_FOR_STEP_5', failed)
        self.assert_blocked()
        self.log.write_bytes(failed.replace(b'"CLEAR"', b'"OTHER"', 1))
        self.reconcile('DRILL_LOG_MISMATCH')  # Even with the new log's hash.
        self.log.write_bytes(failed)
        self.reconcile()
        self.finish(self.start('clear'))
        self.assertTrue(self.log.read_bytes().startswith(failed))
        self.assertEqual(self.log.read_bytes()[len(failed):].count(b'\n'), 1)

    def test_short_write_preserves_original_and_blocks_until_repaired(self):
        self.finish(self.start('clear'))
        old = self.log.read_bytes()
        self.fault("""
_write = os.write
os.write = lambda fd, line: _write(fd, line[:12])
""")
        damaged = self.log.read_bytes()
        self.assertEqual(damaged[:-12], old)
        self.assert_blocked()
        self.reconcile('DRILL_LOG_DAMAGED')
        archived = self.home/'original'
        archived.write_bytes(damaged)
        repaired = self.log.with_suffix('.new')
        repaired.write_bytes(old)
        repaired.chmod(0o600)
        repaired.replace(self.log)
        self.assert_blocked()
        self.reconcile()
        self.finish(self.start('clear'))
        self.assertEqual(archived.read_bytes(), damaged)
        self.assertTrue(self.log.read_bytes().startswith(old))
        self.assertEqual(len(self.log.read_bytes().splitlines()), 2)

    def test_proof_sync_failure_keeps_veto_and_prevents_final_ack(self):
        clean = self.module.read_text()
        with self.module.open('a') as stream:
            stream.write("""
_real_sync = sync
def sync(folder):
    if folder == ROOT and any(ROOT.glob('*.committed')):
        raise OSError('fixture proof sync')
    _real_sync(folder)
""")
        self.finish(self.start('clear'), 'DRILL_LOG_IO')
        self.module.write_text(clean)
        self.assert_blocked()
        self.reconcile()
        self.assertEqual(len(list(self.root.glob('*.interrupted'))), 1)
        self.assertNotIn('confirm-drill', (self.root/'calls').read_text())
        self.finish(self.start('clear'))

    def test_process_exit_after_sync_before_commit(self):
        self.fault("Path.unlink = lambda *args: os._exit(73)", exit_code=73)
        self.assertEqual(len(self.log.read_bytes().splitlines()), 1)
        self.assert_blocked()
        self.reconcile()
        self.assertNotIn('confirm-drill', (self.root/'calls').read_text())
        self.finish(self.start('clear'))

    def test_intent_sync_failure_prevents_worker_and_recovery_io_keeps_gate(self):
        # Fail the first directory sync after the marker is published.
        with self.module.open('a') as stream:
            stream.write("""
def sync(folder):
    raise OSError('fixture')
""")
        self.finish(self.start('clear'), 'DRILL_LOG_IO')
        self.assertEqual(self.log.read_bytes(), b'')
        self.assertFalse(self.drills.exists())
        self.reconcile('DRILL_LOG_IO')
        self.module.write_text((ROOT/'deploy/macos/offhost_mac.py').read_text()+CONTROL)
        self.assert_blocked()
        self.reconcile()
        self.finish(self.start('clear'))

    def test_failed_write_without_new_bytes(self):
        self.fault("""
def fail(*args):
    raise OSError('fixture full')
os.write = fail
""")
        self.assertEqual(self.log.read_bytes(), b'')
        self.assert_blocked()
        self.reconcile()
        self.finish(self.start('clear'))
        self.assertEqual(len(self.log.read_bytes().splitlines()), 1)

    def test_missing_proof_does_not_allow_automatic_retry(self):
        self.finish(self.start('clear'))
        old = self.snapshot()
        proof, = self.root.glob('*.committed')
        proof.rename(self.home/'saved')
        self.finish(self.start('clear'), 'DRILL_LOG_MISMATCH')
        self.assertEqual(self.snapshot(), old)

    def test_preserve_existing_records_without_container_status(self):
        self.finish(self.start('clear'))
        legacy = json.loads(self.log.read_text())
        del legacy['outcome'], legacy['containerCheck'], legacy['attempt']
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
            self.reconcile('DRILL_LOG_BUSY')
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
        self.assertTrue(all(row['outcome'] == 'CHECK_COMMIT' for row in rows))


if __name__ == '__main__':
    unittest.main()
