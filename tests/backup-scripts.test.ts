import { afterAll, beforeAll, describe, expect, test } from 'vitest';
import { execFile, execFileSync, spawn } from 'node:child_process';
import { createHash, randomUUID } from 'node:crypto';
import { chmod, lstat, mkdir, mkdtemp, open as fsOpen, readdir, readFile, rm, statfs, symlink, utimes, writeFile } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { native, assertIsolated } from './slice1-db';
import { pm, seedSlice1 } from './slice1-fixtures';
import { pooledDatabase, scoped, type Database, type Queryable } from '../src/server/db';
import { ids } from '../src/server/identities';
import { IntakeService } from '../src/server/intake';
import { bridgeConfig, intakePrincipalId, messageEvent } from './slice2-fixtures';
import { collectOpsObservations } from '../src/server/ops-observer';
import { evaluateOpsStatus } from '../src/server/ops-status';

const REPO_ROOT = process.cwd();
const BACKUP_SCRIPT = path.join(REPO_ROOT, 'scripts/backup-db.sh');
const VERIFY_SCRIPT = path.join(REPO_ROOT, 'scripts/verify-backup.sh');
const SAFE_ARCHIVE_RE = /^[A-Za-z0-9._-]+\.(?:dump|sql\.gz|tar\.gz)$/;
const SHA256_RE = /^[a-f0-9]{64}$/;
const CONTAINER = process.env.SLICE1_PG_CONTAINER;
const pg16Enabled = native && Boolean(CONTAINER);

type ExecResult = { code: number; stdout: string; stderr: string };

let sharedFlockBin: string | undefined;

async function ensureFlockBin(dir: string): Promise<string | undefined> {
  try {
    const found = execFileSync('/usr/bin/which', ['flock'], { encoding: 'utf8' }).trim();
    if (found) return found;
  } catch {
    // macOS lacks util-linux flock; provide a real OS kernel flock(2) wrapper via Python fcntl.flock.
  }
  const wrapper = path.join(dir, 'flock-kernel');
  await writeFile(
    wrapper,
    `#!/usr/bin/env python3
import fcntl, sys
fd = int(sys.argv[-1])
try:
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
except BlockingIOError:
    raise SystemExit(1)
`,
    { mode: 0o700 },
  );
  await chmod(wrapper, 0o700);
  return wrapper;
}

/** Hold a real OS kernel exclusive flock(2) on lockFile in an isolated background process until kill9() is called. */
async function holdKernelFlock(lockFile: string): Promise<{ kill9: () => Promise<void> }> {
  const proc = spawn(
    'python3',
    [
      '-c',
      `import fcntl, os, sys, time
fd = os.open(sys.argv[1], os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
print("LOCKED", flush=True)
time.sleep(60)`,
      lockFile,
    ],
    { stdio: ['ignore', 'pipe', 'pipe'] },
  );
  await new Promise<void>((resolve, reject) => {
    let buf = '';
    proc.stdout.on('data', chunk => {
      buf += chunk.toString('utf8');
      if (buf.includes('LOCKED')) resolve();
    });
    proc.on('exit', code => reject(new Error(`flock holder exited early with code ${code}`)));
  });
  return {
    kill9: () =>
      new Promise<void>(resolve => {
        proc.once('exit', () => resolve());
        proc.kill('SIGKILL');
      }),
  };
}

function runScript(scriptPath: string, env: Record<string, string | undefined>): Promise<ExecResult> {
  const merged: NodeJS.ProcessEnv = { ...process.env };
  for (const key of [
    'PGHOST', 'PGPORT', 'PGUSER', 'PGDATABASE', 'PGPASSWORD', 'PGPASSFILE', 'PGSSLMODE',
    'LIBETECH_BACKUP_DATABASE_URL', 'LIBETECH_BACKUP_DATABASE_URL_FILE',
    'LIBETECH_VERIFY_ADMIN_DATABASE_URL', 'LIBETECH_VERIFY_ADMIN_DATABASE_URL_FILE',
    'LIBETECH_BACKUP_DIR', 'LIBETECH_BACKUP_VERIFY_RECEIPT', 'LIBETECH_BACKUP_KEEP',
    'LIBETECH_BACKUP_PREFIX', 'LIBETECH_BACKUP_MIN_FREE_BYTES', 'LIBETECH_HERMES_SCAN_DIRS',
    'LIBETECH_VERIFY_DB_PREFIX', 'LIBETECH_VERIFY_MAINT_DB', 'LIBETECH_VERIFY_TMP_DIR',
    'LIBETECH_PG_BIN_DIR', 'LIBETECH_PG_LIB_DIR', 'LIBETECH_FLOCK_BIN', 'HERMES_HOME',
  ]) {
    delete merged[key];
  }
  if (sharedFlockBin) merged.LIBETECH_FLOCK_BIN = sharedFlockBin;
  for (const [k, v] of Object.entries(env)) {
    if (v === undefined) delete merged[k];
    else merged[k] = v;
  }
  return new Promise(resolve => {
    execFile('/bin/bash', [scriptPath], { env: merged, encoding: 'utf8', maxBuffer: 16 * 1024 * 1024 }, (err, stdout, stderr) => {
      resolve({
        code: err ? (typeof err.code === 'number' ? err.code : 1) : 0,
        stdout: stdout ?? '',
        stderr: stderr ?? '',
      });
    });
  });
}

async function makeMockUnits(now: Date) {
  return async (unit: string) => {
    if (unit === 'hermes-gateway.service') {
      return {
        loadState: 'loaded',
        activeState: 'active',
        subState: 'running',
        unitFileState: 'enabled',
        result: 'success',
        execMainPid: 4242,
        execMainStatus: 0,
        execMainStartTimestampUs: String((now.getTime() - 3600_000) * 1000),
        execMainExitTimestampUs: null,
      };
    }
    if (unit === 'libetech-ai-os-outbox.timer') {
      return { loadState: 'loaded', activeState: 'active', subState: 'waiting', unitFileState: 'enabled', result: 'success', execMainStatus: null, execMainExitTimestampUs: null };
    }
    if (unit === 'libetech-ai-os-outbox.service') {
      return { loadState: 'loaded', activeState: 'inactive', subState: 'dead', unitFileState: 'static', result: 'success', execMainStatus: 0, execMainExitTimestampUs: String((now.getTime() - 30_000) * 1000) };
    }
    if (unit === 'libetech-ai-os-reminders.timer') {
      return { loadState: 'loaded', activeState: 'inactive', subState: 'dead', unitFileState: 'disabled', result: 'success', execMainStatus: null, execMainExitTimestampUs: null };
    }
    return { loadState: 'loaded', activeState: 'inactive', subState: 'dead', unitFileState: 'static', result: 'success', execMainStatus: null, execMainExitTimestampUs: null };
  };
}

function toObservationRows(
  obs: Awaited<ReturnType<typeof collectOpsObservations>>,
  createdAt: string,
) {
  return obs.map(o => ({
    id: randomUUID(),
    observed_at: o.observedAt,
    created_at: createdAt,
    collector_host: o.collectorHost,
    collector_version: o.collectorVersion,
    run_id: o.runId,
    kind: o.kind,
    target_key: o.targetKey,
    status: o.status,
    summary: o.summary,
    payload: o.payload,
  }));
}

/**
 * Create tiny executable shims (`pg_dump`, `pg_restore`, `psql`) inside `binDir`
 * that forward real PostgreSQL commands into `docker exec -i <SLICE1_PG_CONTAINER>`
 * while honoring PGHOST/PGPORT/PGUSER/PGDATABASE/PGPASSFILE and `-f <file>` / archive path.
 * Used exclusively by PG16 tests; production scripts contain zero Docker references.
 */
async function createDockerPgShims(binDir: string, container: string, hostPort: string): Promise<void> {
  await mkdir(binDir, { recursive: true, mode: 0o700 });
  const shimSource = `#!/usr/bin/env python3
import os, re, subprocess, sys

TOOL = os.path.basename(sys.argv[0])
CONTAINER = ${JSON.stringify(container)}
HOST_PORT = ${JSON.stringify(hostPort)}

def resolve_pgpass(pgpass_path, host, port, db, user):
    if not pgpass_path or not os.path.isfile(pgpass_path):
        return None
    with open(pgpass_path, "r", encoding="utf-8") as fh:
        for raw in fh:
            line = raw.rstrip("\\r\\n")
            if not line or line.startswith("#"):
                continue
            parts = []
            cur = []
            esc = False
            for ch in line:
                if esc:
                    cur.append(ch)
                    esc = False
                elif ch == "\\\\":
                    esc = True
                elif ch == ":":
                    parts.append("".join(cur))
                    cur = []
                else:
                    cur.append(ch)
            parts.append("".join(cur))
            if len(parts) < 5:
                continue
            ph, pp, pd, pu, pw = parts[0], parts[1], parts[2], parts[3], ":".join(parts[4:])
            if (ph in ("*", host)) and (pp in ("*", port)) and (pd in ("*", db)) and (pu in ("*", user)):
                return pw
    return None

args = sys.argv[1:]
pghost = os.environ.get("PGHOST", "127.0.0.1")
pgport = os.environ.get("PGPORT", HOST_PORT)
pguser = os.environ.get("PGUSER", "postgres")
pgdb = os.environ.get("PGDATABASE", "postgres")
pgpassfile = os.environ.get("PGPASSFILE", "")

# Extract -d <db> from args if present so pgpass matching uses target DB
effective_db = pgdb
for i, a in enumerate(args):
    if a == "-d" and i + 1 < len(args):
        effective_db = args[i + 1]
    elif a.startswith("--dbname="):
        effective_db = a.split("=", 1)[1]

if pghost in ("127.0.0.1", "localhost") and pgport == HOST_PORT:
    c_host = "127.0.0.1"
    c_port = "5432"
else:
    c_host = pghost
    c_port = pgport

pw = resolve_pgpass(pgpassfile, pghost, pgport, effective_db, pguser)

docker_cmd = [
    "docker", "exec", "-i",
    "-e", f"PGHOST={c_host}",
    "-e", f"PGPORT={c_port}",
    "-e", f"PGUSER={pguser}",
    "-e", f"PGDATABASE={pgdb}",
]
if pw is not None:
    docker_cmd += ["-e", f"PGPASSWORD={pw}"]

if TOOL == "pg_dump":
    out_file = None
    fwd = []
    i = 0
    while i < len(args):
        if args[i] == "-f" and i + 1 < len(args):
            out_file = args[i + 1]
            i += 2
        else:
            fwd.append(args[i])
            i += 1
    cmd = docker_cmd + [CONTAINER, "pg_dump"] + fwd
    if out_file:
        fd = os.open(out_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as out_fh:
            proc = subprocess.run(cmd, stdout=out_fh, stderr=sys.stderr)
        raise SystemExit(proc.returncode)
    proc = subprocess.run(cmd)
    raise SystemExit(proc.returncode)

if TOOL == "psql":
    in_file = None
    fwd = []
    i = 0
    while i < len(args):
        if args[i] == "-f" and i + 1 < len(args):
            target = args[i + 1]
            if target != "-":
                in_file = target
            fwd += ["-f", "-"]
            i += 2
        else:
            fwd.append(args[i])
            i += 1
    cmd = docker_cmd + [CONTAINER, "psql"] + fwd
    if in_file is not None:
        with open(in_file, "rb") as in_fh:
            proc = subprocess.run(cmd, stdin=in_fh)
        raise SystemExit(proc.returncode)
    proc = subprocess.run(cmd, stdin=sys.stdin)
    raise SystemExit(proc.returncode)

if TOOL == "pg_restore":
    archive_file = None
    fwd = list(args)
    if fwd and not fwd[-1].startswith("-") and os.path.isfile(fwd[-1]):
        archive_file = fwd.pop()
    cmd = docker_cmd + [CONTAINER, "pg_restore"] + fwd
    if archive_file is not None:
        with open(archive_file, "rb") as in_fh:
            proc = subprocess.run(cmd, stdin=in_fh)
        raise SystemExit(proc.returncode)
    proc = subprocess.run(cmd, stdin=sys.stdin)
    raise SystemExit(proc.returncode)

raise SystemExit(2)
`;
  for (const name of ['pg_dump', 'pg_restore', 'psql']) {
    const p = path.join(binDir, name);
    await writeFile(p, shimSource, { mode: 0o700 });
    await chmod(p, 0o700);
  }
}

describe('GV-11 V4 B1–B4: artifacts, systemd user units, and safety guards', () => {
  let tmpDir: string;
  let fakeBinDir: string;

  beforeAll(async () => {
    tmpDir = await mkdtemp(path.join(os.tmpdir(), 'libetech-v4-safety-'));
    sharedFlockBin = await ensureFlockBin(tmpDir);
    fakeBinDir = path.join(tmpDir, 'fake-bin');
    await mkdir(fakeBinDir, { recursive: true, mode: 0o700 });
    // Dummy executables for safety checks that should fail BEFORE invoking PostgreSQL binaries
    for (const tool of ['pg_dump', 'pg_restore', 'psql']) {
      const p = path.join(fakeBinDir, tool);
      await writeFile(p, '#!/usr/bin/env bash\necho "SHOULD_NOT_RUN" >&2\nexit 99\n', { mode: 0o700 });
      await chmod(p, 0o700);
    }
  });

  afterAll(async () => {
    await rm(tmpDir, { recursive: true, force: true });
  });

  test('B1–B4 files exist with required systemd user unit schedule, UMask=0077, no passwords, and OQ-72', async () => {
    const backupSvc = await readFile(path.join(REPO_ROOT, 'deploy/libetech-ai-os-backup.service'), 'utf8');
    const backupTimer = await readFile(path.join(REPO_ROOT, 'deploy/libetech-ai-os-backup.timer'), 'utf8');
    const verifySvc = await readFile(path.join(REPO_ROOT, 'deploy/libetech-ai-os-backup-verify.service'), 'utf8');
    const verifyTimer = await readFile(path.join(REPO_ROOT, 'deploy/libetech-ai-os-backup-verify.timer'), 'utf8');
    const envExample = await readFile(path.join(REPO_ROOT, 'deploy/backup.env.example'), 'utf8');
    const runbook = await readFile(path.join(REPO_ROOT, 'docs/RUNBOOK-BACKUP.md'), 'utf8');
    const oq = await readFile(path.join(REPO_ROOT, 'docs/OPEN-QUESTIONS.md'), 'utf8');

    // User units must never declare User=/Group= (preflight rule d) and never embed passwords
    for (const svc of [backupSvc, verifySvc]) {
      expect(svc).not.toMatch(/^\s*(?:User|Group)=/m);
      expect(svc).not.toMatch(/PGPASSWORD|postgresql:\/\/[^<\s]+:[^<\s]+@/i);
      expect(svc).toContain('UMask=0077');
      expect(svc).toContain('EnvironmentFile=/home/iptech/.local/share/libetech-ai-os/config/backup.env');
    }

    expect(backupTimer).toContain('OnCalendar=*-*-* 02:30:00');
    expect(backupTimer).toContain('Persistent=true');
    expect(verifyTimer).toContain('OnCalendar=Sun *-*-* 03:30:00');
    expect(verifyTimer).toContain('Persistent=true');

    expect(envExample).toContain('PGPASSFILE');
    expect(envExample).toContain('LIBETECH_BACKUP_DATABASE_URL_FILE');
    expect(envExample).toContain('LIBETECH_BACKUP_DIR=/home/iptech/.local/share/libetech-ai-os/backups');
    expect(envExample).toContain('LIBETECH_BACKUP_KEEP=7');

    expect(runbook).toContain('RUNBOOK-RESTORE-AFTER-023.md');
    expect(runbook).toContain('OQ-72');
    expect(runbook).toContain('df -h');
    expect(runbook).toContain('pg_database_size');
    expect(runbook).toContain('sha256sum');

    expect(oq).toContain('OQ-72');
    expect(oq).toContain('off-host');
  });

  test('B1 & B2 refuse Hermes scan paths and symlink backup directories without writing anything', async () => {
    const customHermes = path.join(tmpDir, 'hermes-scan');
    const insideHermes = path.join(customHermes, 'backups');
    await mkdir(customHermes, { recursive: true, mode: 0o700 });

    // Built-in /home/iptech/.hermes path
    const resDefaultHermes = await runScript(BACKUP_SCRIPT, {
      LIBETECH_PG_BIN_DIR: fakeBinDir,
      LIBETECH_BACKUP_DIR: '/home/iptech/.hermes/profiles/libetech/plugins/backups',
      PGDATABASE: 'libetech_ai_os',
    });
    expect(resDefaultHermes.code).not.toBe(0);
    expect(resDefaultHermes.stderr).toContain('BACKUP-ERR-HERMES-PATH');

    // Custom Hermes scan path via LIBETECH_HERMES_SCAN_DIRS
    const resCustomHermes = await runScript(BACKUP_SCRIPT, {
      LIBETECH_PG_BIN_DIR: fakeBinDir,
      LIBETECH_BACKUP_DIR: insideHermes,
      LIBETECH_HERMES_SCAN_DIRS: customHermes,
      PGDATABASE: 'libetech_ai_os',
    });
    expect(resCustomHermes.code).not.toBe(0);
    expect(resCustomHermes.stderr).toContain('BACKUP-ERR-HERMES-PATH');
    expect(await readdir(customHermes)).toEqual([]);

    // verify-backup.sh also refuses Hermes scan path
    await mkdir(insideHermes, { recursive: true, mode: 0o700 });
    const resVerifyHermes = await runScript(VERIFY_SCRIPT, {
      LIBETECH_PG_BIN_DIR: fakeBinDir,
      LIBETECH_BACKUP_DIR: insideHermes,
      LIBETECH_HERMES_SCAN_DIRS: customHermes,
    });
    expect(resVerifyHermes.code).not.toBe(0);
    expect(resVerifyHermes.stderr).toContain('VERIFY-ERR-HERMES-PATH');

    // Symlink backup directory (both bare and with trailing slash)
    const realTarget = path.join(tmpDir, 'real-backup-dir');
    const linkDir = path.join(tmpDir, 'symlink-backup-dir');
    await mkdir(realTarget, { recursive: true, mode: 0o700 });
    await symlink(realTarget, linkDir);

    for (const candidate of [linkDir, `${linkDir}/`]) {
      const r1 = await runScript(BACKUP_SCRIPT, {
        LIBETECH_PG_BIN_DIR: fakeBinDir,
        LIBETECH_BACKUP_DIR: candidate,
        PGDATABASE: 'libetech_ai_os',
      });
      expect(r1.code).not.toBe(0);
      expect(r1.stderr).toContain('BACKUP-ERR-DIR-SYMLINK');

      const r2 = await runScript(VERIFY_SCRIPT, {
        LIBETECH_PG_BIN_DIR: fakeBinDir,
        LIBETECH_BACKUP_DIR: candidate,
      });
      expect(r2.code).not.toBe(0);
      expect(r2.stderr).toContain('VERIFY-ERR-DIR');
    }
  });

  test('B1 refuses keep < 2, loose 0644 secret files, insufficient disk space, and cleans up partial dump without leaking secrets', async () => {
    const bkDir = path.join(tmpDir, 'guard-bk');
    await mkdir(bkDir, { recursive: true, mode: 0o700 });
    const existingDump = path.join(bkDir, 'libetech-ai-os-20261206T023000Z.dump');
    const existingSha = createHash('sha256').update('existing-ok').digest('hex');
    await writeFile(existingDump, 'existing-ok', { mode: 0o600 });
    await writeFile(existingDump + '.sha256', `${existingSha}  libetech-ai-os-20261206T023000Z.dump\n`, { mode: 0o600 });

    // keep = 1 rejected (minimum is 2)
    const rKeep = await runScript(BACKUP_SCRIPT, {
      LIBETECH_PG_BIN_DIR: fakeBinDir,
      LIBETECH_BACKUP_DIR: bkDir,
      LIBETECH_BACKUP_KEEP: '1',
      PGDATABASE: 'libetech_ai_os',
    });
    expect(rKeep.code).not.toBe(0);
    expect(rKeep.stderr).toContain('BACKUP-ERR-INVALID-KEEP');

    // Loose 0644 URL file rejected
    const looseUrl = path.join(tmpDir, 'loose.url');
    await writeFile(looseUrl, 'postgresql://u:secret-pw-999@127.0.0.1:5547/libetech_ai_os\n', { mode: 0o644 });
    await chmod(looseUrl, 0o644);
    const rLoose = await runScript(BACKUP_SCRIPT, {
      LIBETECH_PG_BIN_DIR: fakeBinDir,
      LIBETECH_BACKUP_DIR: bkDir,
      LIBETECH_BACKUP_DATABASE_URL_FILE: looseUrl,
    });
    expect(rLoose.code).not.toBe(0);
    expect(rLoose.stderr).toContain('BACKUP-ERR-DB-PERMS');
    expect(rLoose.stdout + rLoose.stderr).not.toContain('secret-pw-999');

    // Insufficient free space rejected BEFORE calling pg_dump
    const rLowSpace = await runScript(BACKUP_SCRIPT, {
      LIBETECH_PG_BIN_DIR: fakeBinDir,
      LIBETECH_BACKUP_DIR: bkDir,
      LIBETECH_BACKUP_MIN_FREE_BYTES: '999999999999999999',
      PGDATABASE: 'libetech_ai_os',
    });
    expect(rLowSpace.code).not.toBe(0);
    expect(rLowSpace.stderr).toContain('BACKUP-ERR-LOW-SPACE');
    expect(rLowSpace.stderr).not.toContain('SHOULD_NOT_RUN');

    // Failing pg_dump that writes partial temp bytes & noisy stderr with a secret -> cleaned up, zero secret leakage, existing backup untouched
    const failBinDir = path.join(tmpDir, 'fail-bin');
    await mkdir(failBinDir, { recursive: true, mode: 0o700 });
    const failingDump = path.join(failBinDir, 'pg_dump');
    await writeFile(
      failingDump,
      `#!/usr/bin/env bash
out=""
while [[ $# -gt 0 ]]; do
  if [[ "$1" == "-f" ]]; then out="$2"; shift 2; else shift; fi
done
printf 'PARTIAL-GARBAGE' > "$out"
echo "pg_dump: error: DETAIL: secret_row_value=TOP_SECRET_ROW password=SUPER_SECRET_PASS" >&2
exit 1
`,
      { mode: 0o700 },
    );
    await chmod(failingDump, 0o700);

    const rFail = await runScript(BACKUP_SCRIPT, {
      LIBETECH_PG_BIN_DIR: failBinDir,
      LIBETECH_BACKUP_DIR: bkDir,
      LIBETECH_BACKUP_MIN_FREE_BYTES: '1024',
      LIBETECH_BACKUP_DATABASE_URL: 'postgresql://iptech:SUPER_SECRET_PASS@127.0.0.1:5547/libetech_ai_os',
    });
    expect(rFail.code).toBe(1);
    expect(rFail.stderr).toContain('BACKUP-ERR-PGDUMP');
    expect(rFail.stdout + rFail.stderr).not.toContain('SUPER_SECRET_PASS');
    expect(rFail.stdout + rFail.stderr).not.toContain('TOP_SECRET_ROW');
    // Only the original backup pair (plus fixed 0600 .backup.lock file) remains; NO partial .dump or .tmp.* files
    const entriesAfterFail = (await readdir(bkDir)).sort();
    expect(entriesAfterFail).toEqual([
      '.backup.lock',
      'libetech-ai-os-20261206T023000Z.dump',
      'libetech-ai-os-20261206T023000Z.dump.sha256',
    ]);

    // 2x latest archive size check (WITHOUT setting LIBETECH_BACKUP_MIN_FREE_BYTES): sparse archive larger than half of free bytes -> refused
    const sparseDir = path.join(tmpDir, 'sparse-bk');
    await mkdir(sparseDir, { recursive: true, mode: 0o700 });
    const fsInfo = await statfs(sparseDir);
    const freeBytes = Number(fsInfo.bavail) * Number(fsInfo.bsize);
    const sparseDump = path.join(sparseDir, 'libetech-ai-os-20261206T023000Z.dump');
    const fh = await fsOpen(sparseDump, 'w', 0o600);
    try {
      // Sparse size = floor(freeBytes * 0.6), so 2 * latest_size > freeBytes with zero real blocks allocated
      await fh.truncate(Math.max(1024, Math.floor(freeBytes * 0.6)));
    } finally {
      await fh.close();
    }
    const rLow2x = await runScript(BACKUP_SCRIPT, {
      LIBETECH_PG_BIN_DIR: fakeBinDir,
      LIBETECH_BACKUP_DIR: sparseDir,
      PGDATABASE: 'libetech_ai_os',
    });
    expect(rLow2x.code).not.toBe(0);
    expect(rLow2x.stderr).toContain('BACKUP-ERR-LOW-SPACE');
    expect(rLow2x.stderr).not.toContain('SHOULD_NOT_RUN');

    // B2 verify-backup.sh error hygiene: when post-restore.sql raises POST-RESTORE-09 with noisy psql DETAIL,
    // stderr logs ONLY 'POST-RESTORE-09' (zero raw psql output), receipt has passed=false (strict schema, mode 0600), and DROP DATABASE runs.
    const postErrDir = path.join(tmpDir, 'post-err-bk');
    await mkdir(postErrDir, { recursive: true, mode: 0o700 });
    const sampleName = 'libetech-ai-os-20261207T023000Z.dump';
    const sampleBytes = Buffer.from('fake-valid-sha-archive');
    const sampleSha = createHash('sha256').update(sampleBytes).digest('hex');
    await writeFile(path.join(postErrDir, sampleName), sampleBytes, { mode: 0o600 });
    await writeFile(path.join(postErrDir, sampleName + '.sha256'), `${sampleSha}  ${sampleName}\n`, { mode: 0o600 });
    const postErrReceipt = path.join(postErrDir, 'latest-restore-receipt.json');
    const dropMarker = path.join(tmpDir, 'drop-ran.marker');

    const postErrBin = path.join(tmpDir, 'post-err-bin');
    await mkdir(postErrBin, { recursive: true, mode: 0o700 });
    await writeFile(
      path.join(postErrBin, 'pg_restore'),
      `#!/usr/bin/env bash
if [[ "$1" == "--list" ]]; then
  printf '1; 0 0 TABLE DATA public projects postgres\\n'
  printf '2; 0 0 TABLE DATA public source_revision_positions postgres\\n'
  printf '3; 0 0 TABLE DATA public intake_thread_heads postgres\\n'
  exit 0
fi
exit 0
`,
      { mode: 0o700 },
    );
    await chmod(path.join(postErrBin, 'pg_restore'), 0o700);
    await writeFile(
      path.join(postErrBin, 'psql'),
      `#!/usr/bin/env bash
args="$*"
if [[ "$args" == *"DROP DATABASE"* ]]; then
  printf 'dropped\\n' > ${JSON.stringify(dropMarker)}
  exit 0
fi
if [[ "$args" == *"pg_class"* ]]; then
  printf 'public.projects\\npublic.source_revision_positions\\npublic.intake_thread_heads\\n'
  exit 0
fi
if [[ "$args" == *"SET libetech.archive_kind"* ]]; then
  printf 'ERROR:  POST-RESTORE-09 broken foreign key constraint fk_secret\\nDETAIL:  Key (id)=(SENSITIVE_ROW_ID_999) is not present in table "secret".\\n' >&2
  exit 3
fi
exit 0
`,
      { mode: 0o700 },
    );
    await chmod(path.join(postErrBin, 'psql'), 0o700);

    const rPostErr = await runScript(VERIFY_SCRIPT, {
      LIBETECH_PG_BIN_DIR: postErrBin,
      LIBETECH_BACKUP_DIR: postErrDir,
      LIBETECH_BACKUP_VERIFY_RECEIPT: postErrReceipt,
      LIBETECH_VERIFY_DB_PREFIX: 'slice1_verify_fake_',
    });
    expect(rPostErr.code).not.toBe(0);
    expect(rPostErr.stderr.trim()).toBe('POST-RESTORE-09');
    expect(rPostErr.stdout + rPostErr.stderr).not.toContain('SENSITIVE_ROW_ID_999');
    expect(rPostErr.stdout + rPostErr.stderr).not.toContain('DETAIL:');
    expect((await lstat(postErrReceipt)).mode & 0o777).toBe(0o600);
    const parsedErrReceipt = JSON.parse(await readFile(postErrReceipt, 'utf8')) as Record<string, unknown>;
    expect(parsedErrReceipt.passed).toBe(false);
    expect(parsedErrReceipt.archiveName).toBe(sampleName);
    expect(parsedErrReceipt.archiveSha256).toBe(sampleSha);
    expect(Object.keys(parsedErrReceipt).sort()).toEqual(['archiveName', 'archiveSha256', 'passed', 'verifiedAt']);
    expect((await readFile(dropMarker, 'utf8')).trim()).toBe('dropped');
  });

  test('S1: verify-backup.sh sets DB_CREATED=1 only AFTER CREATE DATABASE succeeds (no terminate/drop when CREATE fails)', async () => {
    const s1Dir = path.join(tmpDir, 's1-create-fail');
    await mkdir(s1Dir, { recursive: true, mode: 0o700 });
    const name = 'libetech-ai-os-20261207T023000Z.dump';
    const bytes = Buffer.from('s1-sample-archive');
    const sha = createHash('sha256').update(bytes).digest('hex');
    await writeFile(path.join(s1Dir, name), bytes, { mode: 0o600 });
    await writeFile(path.join(s1Dir, name + '.sha256'), `${sha}  ${name}\n`, { mode: 0o600 });
    const receiptPath = path.join(s1Dir, 'latest-restore-receipt.json');
    const cmdLog = path.join(tmpDir, 's1-psql-cmds.log');

    const s1Bin = path.join(tmpDir, 's1-bin');
    await mkdir(s1Bin, { recursive: true, mode: 0o700 });
    await writeFile(path.join(s1Bin, 'pg_restore'), '#!/usr/bin/env bash\nexit 0\n', { mode: 0o700 });
    await chmod(path.join(s1Bin, 'pg_restore'), 0o700);
    await writeFile(
      path.join(s1Bin, 'psql'),
      `#!/usr/bin/env bash
printf '%s\\n' "$*" >> ${JSON.stringify(cmdLog)}
if [[ "$*" == *"CREATE DATABASE"* ]]; then
  echo "ERROR: database already exists" >&2
  exit 1
fi
exit 0
`,
      { mode: 0o700 },
    );
    await chmod(path.join(s1Bin, 'psql'), 0o700);

    const res = await runScript(VERIFY_SCRIPT, {
      LIBETECH_PG_BIN_DIR: s1Bin,
      LIBETECH_BACKUP_DIR: s1Dir,
      LIBETECH_BACKUP_VERIFY_RECEIPT: receiptPath,
      LIBETECH_VERIFY_DB_PREFIX: 'slice1_verify_s1_',
    });
    expect(res.code).not.toBe(0);
    expect(res.stderr).toContain('VERIFY-ERR-CREATE-DB');
    const logged = await readFile(cmdLog, 'utf8');
    expect(logged).toContain('CREATE DATABASE');
    expect(logged).not.toContain('pg_terminate_backend');
    expect(logged).not.toContain('DROP DATABASE');
    const receipt = JSON.parse(await readFile(receiptPath, 'utf8')) as { passed: boolean; archiveName: string; archiveSha256: string };
    expect(receipt.passed).toBe(false);
    expect(receipt.archiveName).toBe(name);
    expect(receipt.archiveSha256).toBe(sha);
  });

  test('S2: verify-backup.sh fails with VERIFY-ERR-DROP-TEMP-DB and passed=false when DROP DATABASE fails or temp DB persists', async () => {
    const s2Dir = path.join(tmpDir, 's2-drop-fail');
    await mkdir(s2Dir, { recursive: true, mode: 0o700 });
    const name = 'libetech-ai-os-20261207T023000Z.dump';
    const bytes = Buffer.from('s2-sample-archive');
    const sha = createHash('sha256').update(bytes).digest('hex');
    await writeFile(path.join(s2Dir, name), bytes, { mode: 0o600 });
    await writeFile(path.join(s2Dir, name + '.sha256'), `${sha}  ${name}\n`, { mode: 0o600 });
    const receiptPath = path.join(s2Dir, 'latest-restore-receipt.json');

    const makeS2Bin = async (sub: string, dropBehavior: string) => {
      const bin = path.join(tmpDir, sub);
      await mkdir(bin, { recursive: true, mode: 0o700 });
      await writeFile(
        path.join(bin, 'pg_restore'),
        `#!/usr/bin/env bash
if [[ "$1" == "--list" ]]; then
  printf '1; 0 0 TABLE DATA public projects postgres\\n'
  printf '2; 0 0 TABLE DATA public source_revision_positions postgres\\n'
  printf '3; 0 0 TABLE DATA public intake_thread_heads postgres\\n'
fi
exit 0
`,
        { mode: 0o700 },
      );
      await chmod(path.join(bin, 'pg_restore'), 0o700);
      await writeFile(
        path.join(bin, 'psql'),
        `#!/usr/bin/env bash
args="$*"
if [[ "$args" == *"pg_class"* ]]; then
  printf 'public.projects\\npublic.source_revision_positions\\npublic.intake_thread_heads\\n'
  exit 0
fi
if [[ "$args" == *"SET libetech.archive_kind"* ]]; then
  printf '{"post_restore":"pass","archive_kind":"post-023","held_by_project":[]}\\n'
  exit 0
fi
${dropBehavior}
exit 0
`,
        { mode: 0o700 },
      );
      await chmod(path.join(bin, 'psql'), 0o700);
      return bin;
    };

    // Case 2a: DROP DATABASE fails with exit 1
    const binDropErr = await makeS2Bin('s2-bin-err', `
if [[ "$args" == *"DROP DATABASE"* ]]; then
  echo "ERROR: database is being accessed by other users" >&2
  exit 1
fi`);
    const rDropErr = await runScript(VERIFY_SCRIPT, {
      LIBETECH_PG_BIN_DIR: binDropErr,
      LIBETECH_BACKUP_DIR: s2Dir,
      LIBETECH_BACKUP_VERIFY_RECEIPT: receiptPath,
      LIBETECH_VERIFY_DB_PREFIX: 'slice1_verify_s2_',
    });
    expect(rDropErr.code).not.toBe(0);
    expect(rDropErr.stderr).toContain('VERIFY-ERR-DROP-TEMP-DB');
    const rcptErr = JSON.parse(await readFile(receiptPath, 'utf8')) as { passed: boolean };
    expect(rcptErr.passed).toBe(false);

    // Case 2b: DROP exits 0 but verification SELECT 1 FROM pg_database still sees temp DB
    const binStillExists = await makeS2Bin('s2-bin-exists', `
if [[ "$args" == *"SELECT 1 FROM pg_database"* ]]; then
  printf '1\\n'
  exit 0
fi`);
    const rStill = await runScript(VERIFY_SCRIPT, {
      LIBETECH_PG_BIN_DIR: binStillExists,
      LIBETECH_BACKUP_DIR: s2Dir,
      LIBETECH_BACKUP_VERIFY_RECEIPT: receiptPath,
      LIBETECH_VERIFY_DB_PREFIX: 'slice1_verify_s2_',
    });
    expect(rStill.code).not.toBe(0);
    expect(rStill.stderr).toContain('VERIFY-ERR-DROP-TEMP-DB');
    const rcptStill = JSON.parse(await readFile(receiptPath, 'utf8')) as { passed: boolean };
    expect(rcptStill.passed).toBe(false);
  });

  test('S3: malformed URLs (password containing "/" or "#", or missing DB path) never leak password or Traceback in backup-db.sh or verify-backup.sh', async () => {
    const s3Dir = path.join(tmpDir, 's3-url-bk');
    await mkdir(s3Dir, { recursive: true, mode: 0o700 });
    const name = 'libetech-ai-os-20261207T023000Z.dump';
    const bytes = Buffer.from('s3-archive');
    const sha = createHash('sha256').update(bytes).digest('hex');
    await writeFile(path.join(s3Dir, name), bytes, { mode: 0o600 });
    await writeFile(path.join(s3Dir, name + '.sha256'), `${sha}  ${name}\n`, { mode: 0o600 });
    const receiptPath = path.join(s3Dir, 'latest-restore-receipt.json');

    const badUrls = [
      'postgresql://iptech:Zm9vYmFy/Secret@127.0.0.1:5547/libetech_ai_os',
      'postgresql://iptech:LongSecretValue#123@127.0.0.1:5547/libetech_ai_os',
      'postgresql://iptech:1234#LongSecretValue@127.0.0.1:5547/libetech_ai_os',
      'postgresql://iptech:LongSecretValue@127.0.0.1:5547/',
    ];

    for (const badUrl of badUrls) {
      const rBackup = await runScript(BACKUP_SCRIPT, {
        LIBETECH_PG_BIN_DIR: fakeBinDir,
        LIBETECH_BACKUP_DIR: s3Dir,
        LIBETECH_BACKUP_DATABASE_URL: badUrl,
      });
      expect(rBackup.code).not.toBe(0);
      expect(rBackup.stderr).toContain('BACKUP-ERR-DB-URL');
      const outB = rBackup.stdout + rBackup.stderr;
      expect(outB).not.toContain('Zm9vYmFy');
      expect(outB).not.toContain('Secret');
      expect(outB).not.toContain('LongSecretValue');
      expect(outB).not.toContain('Traceback');

      // Seed passed=true receipt before verify-backup.sh to also confirm S5 (URL error overwrites with passed=false)
      await writeFile(
        receiptPath,
        JSON.stringify({ verifiedAt: new Date().toISOString(), archiveName: name, archiveSha256: sha, passed: true, matchedTables: 38 }),
        { mode: 0o600 },
      );
      const rVerify = await runScript(VERIFY_SCRIPT, {
        LIBETECH_PG_BIN_DIR: fakeBinDir,
        LIBETECH_BACKUP_DIR: s3Dir,
        LIBETECH_BACKUP_VERIFY_RECEIPT: receiptPath,
        LIBETECH_VERIFY_ADMIN_DATABASE_URL: badUrl,
      });
      expect(rVerify.code).not.toBe(0);
      expect(rVerify.stderr).toContain('VERIFY-ERR-DB-URL');
      const outV = rVerify.stdout + rVerify.stderr;
      expect(outV).not.toContain('Zm9vYmFy');
      expect(outV).not.toContain('Secret');
      expect(outV).not.toContain('LongSecretValue');
      expect(outV).not.toContain('Traceback');
      const rcptAfter = JSON.parse(await readFile(receiptPath, 'utf8')) as { passed: boolean };
      expect(rcptAfter.passed).toBe(false);
    }

    // backup.env.example documents percent-encoding for URL passwords
    const envExample = await readFile(path.join(REPO_ROOT, 'deploy/backup.env.example'), 'utf8');
    expect(envExample).toContain('%2F');
    expect(envExample).toContain('%23');
    expect(envExample).toContain('%40');
  });

  test('S5: early tmpdir/space failure and SIGTERM timeout leave passed=false receipt; live VERIFY-ERR-LOCKED preserves existing receipt', async () => {
    const s5Dir = path.join(tmpDir, 's5-early-fail');
    await mkdir(s5Dir, { recursive: true, mode: 0o700 });
    const name = 'libetech-ai-os-20261207T023000Z.dump';
    const bytes = Buffer.from('s5-sample-archive');
    const sha = createHash('sha256').update(bytes).digest('hex');
    await writeFile(path.join(s5Dir, name), bytes, { mode: 0o600 });
    await writeFile(path.join(s5Dir, name + '.sha256'), `${sha}  ${name}\n`, { mode: 0o600 });
    const receiptPath = path.join(s5Dir, 'latest-restore-receipt.json');

    const seedPassedReceipt = async () => {
      await writeFile(
        receiptPath,
        JSON.stringify({ verifiedAt: '2026-12-07T03:00:00.000Z', archiveName: name, archiveSha256: sha, passed: true, matchedTables: 40 }),
        { mode: 0o600 },
      );
    };

    // Case 5a: unwritable/out-of-space scratch tmp dir -> overwrites prior passed=true with passed=false
    await seedPassedReceipt();
    const roTmp = path.join(tmpDir, 's5-ro-tmp');
    await mkdir(roTmp, { recursive: true, mode: 0o500 });
    await chmod(roTmp, 0o500);
    try {
      const rTmp = await runScript(VERIFY_SCRIPT, {
        LIBETECH_PG_BIN_DIR: fakeBinDir,
        LIBETECH_BACKUP_DIR: s5Dir,
        LIBETECH_BACKUP_VERIFY_RECEIPT: receiptPath,
        LIBETECH_VERIFY_TMP_DIR: roTmp,
      });
      expect(rTmp.code).not.toBe(0);
      expect(rTmp.stderr).toContain('VERIFY-ERR-TMPDIR');
      const rcptTmp = JSON.parse(await readFile(receiptPath, 'utf8')) as { passed: boolean; archiveName: string; archiveSha256: string };
      expect(rcptTmp.passed).toBe(false);
      expect(rcptTmp.archiveName).toBe(name);
      expect(rcptTmp.archiveSha256).toBe(sha);
    } finally {
      await chmod(roTmp, 0o700);
    }

    // Case 5b: simulated timeout (SIGTERM while verify-backup.sh is in flight) -> writes passed=false receipt and releases lock
    await seedPassedReceipt();
    const slowBin = path.join(tmpDir, 's5-slow-bin');
    await mkdir(slowBin, { recursive: true, mode: 0o700 });
    await writeFile(path.join(slowBin, 'pg_restore'), '#!/usr/bin/env bash\nexit 0\n', { mode: 0o700 });
    await chmod(path.join(slowBin, 'pg_restore'), 0o700);
    const readyMarker = path.join(tmpDir, 's5-slow-ready');
    await writeFile(
      path.join(slowBin, 'psql'),
      `#!/usr/bin/env bash
touch ${JSON.stringify(readyMarker)}
sleep 0.4
exit 0
`,
      { mode: 0o700 },
    );
    await chmod(path.join(slowBin, 'psql'), 0o700);

    const termResult = await new Promise<ExecResult>(resolve => {
      const child = spawn('/bin/bash', [VERIFY_SCRIPT], {
        env: {
          ...process.env,
          ...(sharedFlockBin ? { LIBETECH_FLOCK_BIN: sharedFlockBin } : {}),
          LIBETECH_PG_BIN_DIR: slowBin,
          LIBETECH_BACKUP_DIR: s5Dir,
          LIBETECH_BACKUP_VERIFY_RECEIPT: receiptPath,
          LIBETECH_VERIFY_DB_PREFIX: 'slice1_verify_s5_',
        },
        stdio: ['ignore', 'pipe', 'pipe'],
      });
      let stdout = '';
      let stderr = '';
      child.stdout.on('data', d => { stdout += d.toString('utf8'); });
      child.stderr.on('data', d => { stderr += d.toString('utf8'); });
      const timer = setInterval(async () => {
        try {
          await lstat(readyMarker);
          clearInterval(timer);
          child.kill('SIGTERM');
        } catch {
          // still starting
        }
      }, 40);
      child.on('close', (code, signal) => {
        clearInterval(timer);
        resolve({ code: code ?? (signal ? 143 : 1), stdout, stderr });
      });
    });
    expect(termResult.code).not.toBe(0);
    expect(termResult.stderr).toContain('VERIFY-ERR-INTERRUPTED');
    const rcptTerm = JSON.parse(await readFile(receiptPath, 'utf8')) as { passed: boolean };
    expect(rcptTerm.passed).toBe(false);

    // Case 5c: live kernel flock (VERIFY-ERR-LOCKED) MUST NOT overwrite existing passed=true receipt
    await seedPassedReceipt();
    const lockHolder = await holdKernelFlock(path.join(s5Dir, '.verify.lock'));
    try {
      const rLocked = await runScript(VERIFY_SCRIPT, {
        LIBETECH_PG_BIN_DIR: fakeBinDir,
        LIBETECH_BACKUP_DIR: s5Dir,
        LIBETECH_BACKUP_VERIFY_RECEIPT: receiptPath,
      });
      expect(rLocked.code).not.toBe(0);
      expect(rLocked.stderr).toContain('VERIFY-ERR-LOCKED');
      const rcptLocked = JSON.parse(await readFile(receiptPath, 'utf8')) as { passed: boolean; matchedTables?: number };
      expect(rcptLocked.passed).toBe(true);
      expect(rcptLocked.matchedTables).toBe(40);
    } finally {
      await lockHolder.kill9();
    }
  });

  test('T2: kernel flock blocks concurrent runs without invoking pg_dump/psql, auto-releases on SIGKILL, cleans legacy .lock.d, and updates RUNBOOK §8', async () => {
    const t2Dir = path.join(tmpDir, 't2-flock');
    await mkdir(t2Dir, { recursive: true, mode: 0o700 });
    const receiptPath = path.join(t2Dir, 'latest-restore-receipt.json');
    const calledMarker = path.join(tmpDir, 't2-tool-called.marker');

    const okBin = path.join(tmpDir, 't2-ok-bin');
    await mkdir(okBin, { recursive: true, mode: 0o700 });
    await writeFile(
      path.join(okBin, 'pg_dump'),
      `#!/usr/bin/env bash
printf 'pg_dump\\n' >> ${JSON.stringify(calledMarker)}
out=""
while [[ $# -gt 0 ]]; do
  if [[ "$1" == "-f" ]]; then out="$2"; shift 2; else shift; fi
done
printf 'T2-SYNTHETIC-DUMP' > "$out"
`,
      { mode: 0o700 },
    );
    await writeFile(
      path.join(okBin, 'pg_restore'),
      `#!/usr/bin/env bash
if [[ "$1" == "--list" ]]; then
  printf '1; 0 0 TABLE DATA public projects postgres\\n'
  printf '2; 0 0 TABLE DATA public source_revision_positions postgres\\n'
  printf '3; 0 0 TABLE DATA public intake_thread_heads postgres\\n'
fi
exit 0
`,
      { mode: 0o700 },
    );
    await writeFile(
      path.join(okBin, 'psql'),
      `#!/usr/bin/env bash
printf 'psql\\n' >> ${JSON.stringify(calledMarker)}
args="$*"
if [[ "$args" == *"pg_class"* ]]; then
  printf 'public.projects\\npublic.source_revision_positions\\npublic.intake_thread_heads\\n'
  exit 0
fi
if [[ "$args" == *"SET libetech.archive_kind"* ]]; then
  printf '{"post_restore":"pass","archive_kind":"post-023","held_by_project":[]}\\n'
  exit 0
fi
exit 0
`,
      { mode: 0o700 },
    );
    for (const t of ['pg_dump', 'pg_restore', 'psql']) await chmod(path.join(okBin, t), 0o700);

    // Seed legacy directory locks left over from pre-flock version
    await mkdir(path.join(t2Dir, '.backup.lock.d'), { mode: 0o700 });
    await mkdir(path.join(t2Dir, '.verify.lock.d'), { mode: 0o700 });

    // 1. backup-db.sh: while background process holds flock on .backup.lock -> BACKUP-ERR-LOCKED, pg_dump NOT invoked
    const bkHolder = await holdKernelFlock(path.join(t2Dir, '.backup.lock'));
    try {
      const rBkBlocked = await runScript(BACKUP_SCRIPT, {
        LIBETECH_PG_BIN_DIR: okBin,
        LIBETECH_BACKUP_DIR: t2Dir,
        LIBETECH_BACKUP_MIN_FREE_BYTES: '1024',
        PGDATABASE: 'libetech_ai_os',
      });
      expect(rBkBlocked.code).not.toBe(0);
      expect(rBkBlocked.stderr).toContain('BACKUP-ERR-LOCKED');
      await expect(lstat(calledMarker)).rejects.toThrow();
    } finally {
      await bkHolder.kill9();
    }

    // Immediately after SIGKILL on holder -> backup-db.sh acquires flock, runs, cleans legacy .backup.lock.d, keeps 0600 .backup.lock
    const rBkAfterKill = await runScript(BACKUP_SCRIPT, {
      LIBETECH_PG_BIN_DIR: okBin,
      LIBETECH_BACKUP_DIR: t2Dir,
      LIBETECH_BACKUP_MIN_FREE_BYTES: '1024',
      PGDATABASE: 'libetech_ai_os',
    });
    expect(rBkAfterKill.code, rBkAfterKill.stderr).toBe(0);
    expect(rBkAfterKill.stderr).not.toContain('WARN-STALE-LOCK');
    expect((await lstat(path.join(t2Dir, '.backup.lock'))).mode & 0o777).toBe(0o600);
    expect(await readdir(t2Dir)).not.toContain('.backup.lock.d');
    await rm(calledMarker, { force: true });

    // 2. verify-backup.sh: while background process holds flock on .verify.lock -> VERIFY-ERR-LOCKED, psql NOT invoked
    const vfHolder = await holdKernelFlock(path.join(t2Dir, '.verify.lock'));
    try {
      const rVfBlocked = await runScript(VERIFY_SCRIPT, {
        LIBETECH_PG_BIN_DIR: okBin,
        LIBETECH_BACKUP_DIR: t2Dir,
        LIBETECH_BACKUP_VERIFY_RECEIPT: receiptPath,
        LIBETECH_VERIFY_DB_PREFIX: 'slice1_verify_t2_',
      });
      expect(rVfBlocked.code).not.toBe(0);
      expect(rVfBlocked.stderr).toContain('VERIFY-ERR-LOCKED');
      await expect(lstat(calledMarker)).rejects.toThrow();
    } finally {
      await vfHolder.kill9();
    }

    // Immediately after SIGKILL on holder -> verify-backup.sh acquires flock, passes, cleans legacy .verify.lock.d
    const rVfAfterKill = await runScript(VERIFY_SCRIPT, {
      LIBETECH_PG_BIN_DIR: okBin,
      LIBETECH_BACKUP_DIR: t2Dir,
      LIBETECH_BACKUP_VERIFY_RECEIPT: receiptPath,
      LIBETECH_VERIFY_DB_PREFIX: 'slice1_verify_t2_',
    });
    expect(rVfAfterKill.code, rVfAfterKill.stderr).toBe(0);
    expect(rVfAfterKill.stderr).not.toContain('WARN-STALE-LOCK');
    expect((await lstat(path.join(t2Dir, '.verify.lock'))).mode & 0o777).toBe(0o600);
    expect(await readdir(t2Dir)).not.toContain('.verify.lock.d');
    const rcptOk = JSON.parse(await readFile(receiptPath, 'utf8')) as { passed: boolean };
    expect(rcptOk.passed).toBe(true);

    // Runbook §8 describes flock auto-release and temp DB cleanup without stale-lock directory instructions
    const runbook = await readFile(path.join(REPO_ROOT, 'docs/RUNBOOK-BACKUP.md'), 'utf8');
    expect(runbook).toContain('BACKUP-ERR-LOCKED');
    expect(runbook).toContain('VERIFY-ERR-LOCKED');
    expect(runbook).toContain('VERIFY-ERR-DROP-TEMP-DB');
    expect(runbook).toContain('khoá tự nhả khi tiến trình và các tiến trình con đã thoát');
    expect(runbook).not.toContain('WARN-STALE-LOCK');
    expect(runbook).toContain("SELECT datname FROM pg_database WHERE datname LIKE 'libetech_verify_%'");
  });

  test('T3: stray percent escape (x%@) and non-UTF-8 byte (\\xff) in URL file return *-ERR-DB-URL with zero Traceback', async () => {
    const t3Dir = path.join(tmpDir, 't3-url');
    await mkdir(t3Dir, { recursive: true, mode: 0o700 });
    const name = 'libetech-ai-os-20261207T023000Z.dump';
    const bytes = Buffer.from('t3-archive');
    const sha = createHash('sha256').update(bytes).digest('hex');
    await writeFile(path.join(t3Dir, name), bytes, { mode: 0o600 });
    await writeFile(path.join(t3Dir, name + '.sha256'), `${sha}  ${name}\n`, { mode: 0o600 });
    const receiptPath = path.join(t3Dir, 'latest-restore-receipt.json');

    // 1. Stray '%' in password (x%@), bad hex (x%2G@), stray '%' in user or dbname
    for (const badUrl of [
      'postgresql://iptech:x%@127.0.0.1:5547/libetech_ai_os',
      'postgresql://iptech:x%2G@127.0.0.1:5547/libetech_ai_os',
      'postgresql://user%:pw@127.0.0.1:5547/libetech_ai_os',
      'postgresql://iptech:pw@127.0.0.1:5547/db%',
    ]) {
      const rB = await runScript(BACKUP_SCRIPT, {
        LIBETECH_PG_BIN_DIR: fakeBinDir,
        LIBETECH_BACKUP_DIR: t3Dir,
        LIBETECH_BACKUP_DATABASE_URL: badUrl,
      });
      expect(rB.code).not.toBe(0);
      expect(rB.stderr).toContain('BACKUP-ERR-DB-URL');
      expect(rB.stdout + rB.stderr).not.toContain('Traceback');

      const rV = await runScript(VERIFY_SCRIPT, {
        LIBETECH_PG_BIN_DIR: fakeBinDir,
        LIBETECH_BACKUP_DIR: t3Dir,
        LIBETECH_BACKUP_VERIFY_RECEIPT: receiptPath,
        LIBETECH_VERIFY_ADMIN_DATABASE_URL: badUrl,
      });
      expect(rV.code).not.toBe(0);
      expect(rV.stderr).toContain('VERIFY-ERR-DB-URL');
      expect(rV.stdout + rV.stderr).not.toContain('Traceback');
    }

    // 2. Non-UTF-8 byte 0xff inside 0600 URL file -> *-ERR-DB-URL, zero Traceback
    const badUtf8File = path.join(tmpDir, 'bad-utf8.url');
    await writeFile(
      badUtf8File,
      Buffer.concat([Buffer.from('postgresql://iptech:secret'), Buffer.from([0xff]), Buffer.from('@127.0.0.1:5547/libetech_ai_os\n')]),
      { mode: 0o600 },
    );
    await chmod(badUtf8File, 0o600);

    const rBUtf8 = await runScript(BACKUP_SCRIPT, {
      LIBETECH_PG_BIN_DIR: fakeBinDir,
      LIBETECH_BACKUP_DIR: t3Dir,
      LIBETECH_BACKUP_DATABASE_URL_FILE: badUtf8File,
    });
    expect(rBUtf8.code).not.toBe(0);
    expect(rBUtf8.stderr).toContain('BACKUP-ERR-DB-URL');
    expect(rBUtf8.stdout + rBUtf8.stderr).not.toContain('Traceback');
    expect(rBUtf8.stdout + rBUtf8.stderr).not.toContain('UnicodeDecodeError');

    const rVUtf8 = await runScript(VERIFY_SCRIPT, {
      LIBETECH_PG_BIN_DIR: fakeBinDir,
      LIBETECH_BACKUP_DIR: t3Dir,
      LIBETECH_BACKUP_VERIFY_RECEIPT: receiptPath,
      LIBETECH_VERIFY_ADMIN_DATABASE_URL_FILE: badUtf8File,
    });
    expect(rVUtf8.code).not.toBe(0);
    expect(rVUtf8.stderr).toContain('VERIFY-ERR-DB-URL');
    expect(rVUtf8.stdout + rVUtf8.stderr).not.toContain('Traceback');
    expect(rVUtf8.stdout + rVUtf8.stderr).not.toContain('UnicodeDecodeError');
  });

  test('T4: verify-backup.sh cleanup emits VERIFY-ERR-DROP-TEMP-DB when DROP fails on an error path without altering original exit code', async () => {
    const t4Dir = path.join(tmpDir, 't4-err-drop');
    await mkdir(t4Dir, { recursive: true, mode: 0o700 });
    const name = 'libetech-ai-os-20261207T023000Z.dump';
    const bytes = Buffer.from('t4-sample-archive');
    const sha = createHash('sha256').update(bytes).digest('hex');
    await writeFile(path.join(t4Dir, name), bytes, { mode: 0o600 });
    await writeFile(path.join(t4Dir, name + '.sha256'), `${sha}  ${name}\n`, { mode: 0o600 });
    const receiptPath = path.join(t4Dir, 'latest-restore-receipt.json');

    const t4Bin = path.join(tmpDir, 't4-bin');
    await mkdir(t4Bin, { recursive: true, mode: 0o700 });
    await writeFile(
      path.join(t4Bin, 'pg_restore'),
      `#!/usr/bin/env bash
if [[ "$1" == "--list" ]]; then
  printf '1; 0 0 TABLE DATA public projects postgres\\n'
  printf '2; 0 0 TABLE DATA public source_revision_positions postgres\\n'
  printf '3; 0 0 TABLE DATA public intake_thread_heads postgres\\n'
fi
exit 0
`,
      { mode: 0o700 },
    );
    await writeFile(
      path.join(t4Bin, 'psql'),
      `#!/usr/bin/env bash
args="$*"
if [[ "$args" == *"pg_class"* ]]; then
  printf 'public.projects\\npublic.source_revision_positions\\npublic.intake_thread_heads\\n'
  exit 0
fi
if [[ "$args" == *"SET libetech.archive_kind"* ]]; then
  printf 'ERROR:  POST-RESTORE-09 broken FK\\n' >&2
  exit 3
fi
if [[ "$args" == *"DROP DATABASE"* ]]; then
  printf 'ERROR:  cannot drop temp db\\n' >&2
  exit 1
fi
exit 0
`,
      { mode: 0o700 },
    );
    for (const t of ['pg_restore', 'psql']) await chmod(path.join(t4Bin, t), 0o700);

    const res = await runScript(VERIFY_SCRIPT, {
      LIBETECH_PG_BIN_DIR: t4Bin,
      LIBETECH_BACKUP_DIR: t4Dir,
      LIBETECH_BACKUP_VERIFY_RECEIPT: receiptPath,
      LIBETECH_VERIFY_DB_PREFIX: 'slice1_verify_t4_',
      LIBETECH_VERIFY_ADMIN_DATABASE_URL: 'postgresql://iptech:T4SecretPass@127.0.0.1:5547/postgres',
    });
    expect(res.code).toBe(1);
    expect(res.stderr).toContain('POST-RESTORE-09');
    expect(res.stderr).toContain('VERIFY-ERR-DROP-TEMP-DB');
    expect(res.stdout + res.stderr).not.toContain('T4SecretPass');
    expect(res.stdout + res.stderr).not.toContain('iptech');
    const rcpt = JSON.parse(await readFile(receiptPath, 'utf8')) as { passed: boolean };
    expect(rcpt.passed).toBe(false);
  });
});

describe.skipIf(!pg16Enabled)('GV-11 V4 B1–B2: real PostgreSQL 16 end-to-end backup, retention, verify, and failure paths', () => {
  let tmpDir: string;
  let shimBinDir: string;
  let baseUrl: URL;
  let admin: Database;
  let sourceDbName: string;
  let sourceDb: Database;
  const createdDbs: string[] = [];

  const urlOf = (db: string) => {
    const u = new URL(baseUrl.toString());
    u.pathname = '/' + db;
    return u.toString();
  };

  beforeAll(async () => {
    tmpDir = await mkdtemp(path.join(os.tmpdir(), 'libetech-v4-pg16-'));
    sharedFlockBin = await ensureFlockBin(tmpDir);
    baseUrl = new URL(process.env.SLICE1_TEST_DATABASE_URL!);
    admin = pooledDatabase(urlOf('postgres'));
    shimBinDir = path.join(tmpDir, 'pg-shims');
    await createDockerPgShims(shimBinDir, CONTAINER!, baseUrl.port || '5432');

    // Create isolated source DB `slice1_verify_<digits>` and apply ALL migrations 001..033
    sourceDbName = `slice1_verify_${Date.now()}01`;
    assertIsolated(urlOf(sourceDbName));
    await admin.query(`CREATE DATABASE "${sourceDbName}"`);
    createdDbs.push(sourceDbName);
    sourceDb = pooledDatabase(urlOf(sourceDbName));

    const migFiles = (await readdir(path.join(REPO_ROOT, 'migrations')))
      .filter(f => /^\d+.*\.sql$/.test(f))
      .sort();
    for (const f of migFiles) {
      await sourceDb.query(await readFile(path.join(REPO_ROOT, 'migrations', f), 'utf8'));
    }

    // Seed realistic domain data (projects, intake threads + revisions + 023 numbering, circular document FKs)
    await seedSlice1({ operator: sourceDb, db: sourceDb, native: true } as unknown as Parameters<typeof seedSlice1>[0]);
    const intake = new IntakeService(sourceDb, ids.tenant, intakePrincipalId, bridgeConfig.chatScopes, bridgeConfig.intake!);
    const root = messageEvent({});
    await intake.ingest(root);
    await intake.ingest(messageEvent({ context: { replyToMessageId: root.context.messageId } }));
    const docId = randomUUID();
    const revId = randomUUID();
    await sourceDb.query(
      `INSERT INTO document_records(id,tenant_id,project_id,doc_type,title,source_type,canonical_uri,registered_by)
       VALUES($1,$2,$3,'spec','V4 Backup Spec','git','https://example.test/v4',$4)`,
      [docId, ids.tenant, ids.sales, pm.id],
    );
    await sourceDb.query(
      `INSERT INTO document_revisions(id,tenant_id,project_id,document_id,revision_no,source_id,source_type,proposed_by)
       VALUES($1,$2,$3,$4,1,'https://example.test/v4','git',$5)`,
      [revId, ids.tenant, ids.sales, docId, pm.id],
    );
    await sourceDb.query('UPDATE document_records SET latest_revision_id=$1 WHERE id=$2', [revId, docId]);

    // Confirm a candidate draft via runtime role so 023 post-restore decision checks exercise real rows
    const cand = (await sourceDb.query<{ id: string }>('SELECT id FROM intake_candidates LIMIT 1')).rows[0];
    const head = (await sourceDb.query<{ s: number }>('SELECT last_seq::int AS s FROM intake_thread_heads LIMIT 1')).rows[0];
    const draft = (await sourceDb.query<{ id: string }>(
      `INSERT INTO intelligence.ai_drafts(tenant_id,project_id,entity_type,entity_id,signal_type,skill_version,manifest_hash,model_version,value,value_hash,sources,confidence,input_hash,ai_principal_id,trace_id,dedupe_key)
       VALUES($1,$2,'intake_candidate',$3,'intake_analyst','1',$4,'m','{}',$4,'[{"ref":"v4"}]'::jsonb,1,$4,$3,$3,$5) RETURNING id`,
      [ids.tenant, ids.sales, cand.id, 'c'.repeat(64), 'v4-' + randomUUID()],
    )).rows[0];
    await scoped(sourceDb, { ...pm, projectIds: [ids.sales] }, async (tx: Queryable) => {
      await tx.query("SELECT set_config('app.person_id', $1, true)", [pm.id]);
      await tx.query(
        `INSERT INTO draft_decisions(tenant_id,project_id,draft_id,draft_value_hash,result,reason,decided_by,command_key,request_id,trace_id,subject_thread_seq)
         VALUES($1,$2,$3,$4,'confirmed','',$5,$6,$7,$8,$9)`,
        [ids.tenant, ids.sales, draft.id, 'c'.repeat(64), pm.id, 'v4-dec-' + randomUUID(), randomUUID(), randomUUID(), head.s],
      );
    });
  }, 60_000);

  afterAll(async () => {
    await sourceDb?.close().catch(() => {});
    for (const db of createdDbs) {
      assertIsolated(urlOf(db));
      await admin.query('SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = $1 AND pid <> pg_backend_pid()', [db]).catch(() => {});
      await admin.query(`DROP DATABASE IF EXISTS "${db}" WITH (FORCE)`).catch(() => {});
    }
    await admin?.close().catch(() => {});
    await rm(tmpDir, { recursive: true, force: true });
  }, 30_000);

  test('E2E green + red paths: backup -> 0600 .dump/.sha256 -> observer ok -> verify passed=true & temp DB dropped -> bad URL / tampered / corrupted / 8th retention', async () => {
    const bkDir = path.join(tmpDir, 'backups');
    const receiptFile = path.join(bkDir, 'latest-restore-receipt.json');
    const urlFile = path.join(tmpDir, 'backup.url');
    await writeFile(urlFile, urlOf(sourceDbName) + '\n', { mode: 0o600 });
    await chmod(urlFile, 0o600);

    const adminUrlFile = path.join(tmpDir, 'verify-admin.url');
    await writeFile(adminUrlFile, urlOf('postgres') + '\n', { mode: 0o600 });
    await chmod(adminUrlFile, 0o600);

    // Prepare healthy non-backup fixtures so overall isGreen reflects backup status directly
    const obsFxDir = path.join(tmpDir, 'obs-fx');
    await mkdir(obsFxDir, { recursive: true, mode: 0o700 });
    const gwFile = path.join(obsFxDir, 'gw.json');
    const plFile = path.join(obsFxDir, 'pl.json');
    const obFile = path.join(obsFxDir, 'ob.json');

    const evalBackupWithCollector = async (dir: string, receipt?: string) => {
      const now = new Date();
      await writeFile(gwFile, JSON.stringify({ connectedProfiles: 20, expectedProfiles: 20, observedAt: now.toISOString() }), { mode: 0o600 });
      await writeFile(plFile, JSON.stringify({
        observedAt: now.toISOString(),
        profiles: [{ profile: 'libetech', pluginName: 'libetech-ai-os-bridge', loadedVersion: '0.3.7', verificationMethod: 'runtime_probe', duplicateDetected: false }],
      }), { mode: 0o600 });
      await writeFile(obFile, JSON.stringify({ observedAt: now.toISOString(), pendingCount: 0, uncertainCount: 0, deadCount: 0 }), { mode: 0o600 });
      const obs = await collectOpsObservations({
        gatewayUnit: 'hermes-gateway.service',
        outboxUnit: 'libetech-ai-os-outbox',
        remindersUnit: 'libetech-ai-os-reminders',
        expectedPluginVersion: '0.3.7',
        expectedProfiles: 20,
        remindersExpected: 'disabled',
        gatewayStatusFile: gwFile,
        pluginRuntimeFile: plFile,
        outboxStatusFile: obFile,
        backupDir: dir,
        backupVerifyReceiptFile: receipt,
      }, { now: () => now, hostname: () => 'd1-ai1', readSystemdUnit: await makeMockUnits(now) });
      return evaluateOpsStatus(toObservationRows(obs, now.toISOString()), new Date(now.getTime() + 5_000));
    };

    // 1. Run real backup-db.sh against PG16
    const run1 = await runScript(BACKUP_SCRIPT, {
      LIBETECH_PG_BIN_DIR: shimBinDir,
      LIBETECH_BACKUP_DIR: bkDir,
      LIBETECH_BACKUP_DATABASE_URL_FILE: urlFile,
      LIBETECH_BACKUP_MIN_FREE_BYTES: '1024',
      LIBETECH_BACKUP_KEEP: '7',
    });
    expect(run1.code, run1.stderr).toBe(0);
    expect(run1.stdout + run1.stderr).not.toContain(baseUrl.password || 'NEVER_EMPTY_SECRET');
    const summary1 = JSON.parse(run1.stdout.trim()) as { event: string; archiveName: string; sizeBytes: number; archiveSha256: string; kept: number; pruned: number };
    expect(summary1.event).toBe('backup_db_done');
    expect(SAFE_ARCHIVE_RE.test(summary1.archiveName)).toBe(true);
    expect(SHA256_RE.test(summary1.archiveSha256)).toBe(true);
    expect(summary1.sizeBytes).toBeGreaterThan(0);

    // Check 0700 dir and 0600 files + matching SHA-256
    expect((await lstat(bkDir)).mode & 0o777).toBe(0o700);
    const dumpPath = path.join(bkDir, summary1.archiveName);
    const shaPath = dumpPath + '.sha256';
    expect((await lstat(dumpPath)).mode & 0o777).toBe(0o600);
    expect((await lstat(shaPath)).mode & 0o777).toBe(0o600);
    const actualSha = createHash('sha256').update(await readFile(dumpPath)).digest('hex');
    expect(actualSha).toBe(summary1.archiveSha256);
    expect((await readFile(shaPath, 'utf8')).trim()).toBe(`${actualSha}  ${summary1.archiveName}`);

    // 2. Collector + evaluator turns backup item GREEN (`ok`)
    const evAfterBackup = await evalBackupWithCollector(bkDir, receiptFile);
    expect(evAfterBackup.backup.effectiveStatus).toBe('ok');
    expect(evAfterBackup.backup.archiveName).toBe(summary1.archiveName);
    expect(evAfterBackup.backup.shaVerified).toBe(true);
    expect(evAfterBackup.isGreen).toBe(true);

    // 3. Run real verify-backup.sh (ephemeral slice1_verify_run_* DB -> migrate -> §3 -> drop temp DB -> receipt)
    const verifyPrefix = 'slice1_verify_run_';
    const vRun1 = await runScript(VERIFY_SCRIPT, {
      LIBETECH_PG_BIN_DIR: shimBinDir,
      LIBETECH_BACKUP_DIR: bkDir,
      LIBETECH_BACKUP_VERIFY_RECEIPT: receiptFile,
      LIBETECH_VERIFY_ADMIN_DATABASE_URL_FILE: adminUrlFile,
      LIBETECH_VERIFY_DB_PREFIX: verifyPrefix,
      LIBETECH_VERIFY_MAINT_DB: 'postgres',
    });
    expect(vRun1.code, vRun1.stderr).toBe(0);
    expect(vRun1.stdout + vRun1.stderr).not.toContain(baseUrl.password || 'NEVER_EMPTY_SECRET');
    expect((await lstat(receiptFile)).mode & 0o777).toBe(0o600);
    const receipt1 = JSON.parse(await readFile(receiptFile, 'utf8')) as {
      verifiedAt: string; archiveName: string; archiveSha256: string; passed: boolean; matchedTables?: number;
    };
    expect(receipt1.passed).toBe(true);
    expect(receipt1.archiveName).toBe(summary1.archiveName);
    expect(receipt1.archiveSha256).toBe(actualSha);
    expect(receipt1.matchedTables).toBeGreaterThan(30);
    expect(Object.keys(receipt1).sort()).toEqual(['archiveName', 'archiveSha256', 'matchedTables', 'passed', 'verifiedAt']);

    // Assert temporary verification DB was DROPPED from PG16
    const leftoverAfterOk = (await admin.query<{ datname: string }>(
      "SELECT datname FROM pg_database WHERE datname LIKE 'slice1_verify_run_%'",
    )).rows;
    expect(leftoverAfterOk).toEqual([]);

    // Collector + evaluator stays GREEN with restoreVerified=true
    const evAfterVerify = await evalBackupWithCollector(bkDir, receiptFile);
    expect(evAfterVerify.backup.effectiveStatus).toBe('ok');
    expect(evAfterVerify.backup.restoreVerified).toBe(true);
    expect(evAfterVerify.backup.matchedTables).toBe(receipt1.matchedTables);
    expect(evAfterVerify.isGreen).toBe(true);

    // 4. Negative: bad DB URL (pg_dump fails) -> exit != 0, NO new .dump, existing backup untouched, no secret leaked
    const badUrl = new URL(urlOf('slice1_nonexistent_db_xyz'));
    badUrl.password = 'WRONG_SECRET_PW_777';
    const badRun = await runScript(BACKUP_SCRIPT, {
      LIBETECH_PG_BIN_DIR: shimBinDir,
      LIBETECH_BACKUP_DIR: bkDir,
      LIBETECH_BACKUP_DATABASE_URL: badUrl.toString(),
      LIBETECH_BACKUP_MIN_FREE_BYTES: '1024',
    });
    expect(badRun.code).not.toBe(0);
    expect(badRun.stderr).toContain('BACKUP-ERR-PGDUMP');
    expect(badRun.stdout + badRun.stderr).not.toContain('WRONG_SECRET_PW_777');
    expect(badRun.stdout + badRun.stderr).not.toContain('slice1_nonexistent_db_xyz');
    const filesAfterBad = (await readdir(bkDir)).filter(f => f.endsWith('.dump'));
    expect(filesAfterBad).toEqual([summary1.archiveName]);

    // 5. Negative: tampered archive after dump -> observer + evaluator NOT green
    const tamperDir = path.join(tmpDir, 'tampered-bk');
    await mkdir(tamperDir, { recursive: true, mode: 0o700 });
    const tamperedBytes = Buffer.from(await readFile(dumpPath));
    tamperedBytes[tamperedBytes.length - 1] ^= 0xff;
    await writeFile(path.join(tamperDir, summary1.archiveName), tamperedBytes, { mode: 0o600 });
    await writeFile(path.join(tamperDir, summary1.archiveName + '.sha256'), await readFile(shaPath), { mode: 0o600 });
    const evTampered = await evalBackupWithCollector(tamperDir);
    expect(evTampered.backup.effectiveStatus).toBe('warn');
    expect(evTampered.backup.shaVerified).toBe(false);
    expect(evTampered.isGreen).toBe(false);

    // 6. Negative: verify-backup.sh on corrupted archive (valid .sha256 matching garbage bytes so pg_restore fails) -> passed=false, temp DB dropped, evaluator NOT green
    const corruptDir = path.join(tmpDir, 'corrupt-bk');
    await mkdir(corruptDir, { recursive: true, mode: 0o700 });
    const corruptName = 'libetech-ai-os-20261207T023500Z.dump';
    const corruptBytes = Buffer.from('NOT-A-VALID-PG-CUSTOM-ARCHIVE-HEADER-CORRUPTED');
    const corruptSha = createHash('sha256').update(corruptBytes).digest('hex');
    await writeFile(path.join(corruptDir, corruptName), corruptBytes, { mode: 0o600 });
    await writeFile(path.join(corruptDir, corruptName + '.sha256'), `${corruptSha}  ${corruptName}\n`, { mode: 0o600 });
    const corruptReceiptPath = path.join(corruptDir, 'latest-restore-receipt.json');

    const vCorrupt = await runScript(VERIFY_SCRIPT, {
      LIBETECH_PG_BIN_DIR: shimBinDir,
      LIBETECH_BACKUP_DIR: corruptDir,
      LIBETECH_BACKUP_VERIFY_RECEIPT: corruptReceiptPath,
      LIBETECH_VERIFY_ADMIN_DATABASE_URL_FILE: adminUrlFile,
      LIBETECH_VERIFY_DB_PREFIX: verifyPrefix,
      LIBETECH_VERIFY_MAINT_DB: 'postgres',
    });
    expect(vCorrupt.code).not.toBe(0);
    expect(vCorrupt.stderr).toMatch(/VERIFY-ERR-|PRE-RESTORE-|POST-RESTORE-/);
    expect(vCorrupt.stdout + vCorrupt.stderr).not.toContain('DETAIL:');
    const corruptReceipt = JSON.parse(await readFile(corruptReceiptPath, 'utf8')) as {
      archiveName: string; archiveSha256: string; passed: boolean;
    };
    expect(corruptReceipt.passed).toBe(false);
    expect(corruptReceipt.archiveName).toBe(corruptName);
    expect(corruptReceipt.archiveSha256).toBe(corruptSha);

    // Temp verification DB MUST STILL be dropped on failure
    const leftoverAfterFail = (await admin.query<{ datname: string }>(
      "SELECT datname FROM pg_database WHERE datname LIKE 'slice1_verify_run_%'",
    )).rows;
    expect(leftoverAfterFail).toEqual([]);

    const evCorrupt = await evalBackupWithCollector(corruptDir, corruptReceiptPath);
    expect(evCorrupt.backup.effectiveStatus).toBe('warn');
    expect(evCorrupt.backup.restoreVerified).toBe(false);
    expect(evCorrupt.isGreen).toBe(false);

    // 7. Retention on 8th backup (default keep=7): oldest managed pair deleted, newest kept, unmanaged file untouched
    const retDir = path.join(tmpDir, 'retention-bk');
    await mkdir(retDir, { recursive: true, mode: 0o700 });
    const baseSec = Math.floor(Date.now() / 1000) - 86400 * 10;
    const oldNames: string[] = [];
    for (let i = 1; i <= 7; i++) {
      const name = `libetech-ai-os-2026120${i}T023000Z.dump`;
      oldNames.push(name);
      const p = path.join(retDir, name);
      const payload = Buffer.from(`synthetic-old-${i}`);
      const sha = createHash('sha256').update(payload).digest('hex');
      await writeFile(p, payload, { mode: 0o600 });
      await writeFile(p + '.sha256', `${sha}  ${name}\n`, { mode: 0o600 });
      const ts = new Date((baseSec + i * 3600) * 1000);
      await utimes(p, ts, ts);
      await utimes(p + '.sha256', ts, ts);
    }
    // Unmanaged archive (does not match managed prefix+UTC pattern) must NEVER be deleted
    const unmanagedName = 'manual-before-upgrade.dump';
    await writeFile(path.join(retDir, unmanagedName), 'manual-keep', { mode: 0o600 });

    const run8 = await runScript(BACKUP_SCRIPT, {
      LIBETECH_PG_BIN_DIR: shimBinDir,
      LIBETECH_BACKUP_DIR: retDir,
      LIBETECH_BACKUP_DATABASE_URL_FILE: urlFile,
      LIBETECH_BACKUP_MIN_FREE_BYTES: '1024',
      LIBETECH_BACKUP_KEEP: '7',
    });
    expect(run8.code, run8.stderr).toBe(0);
    const summary8 = JSON.parse(run8.stdout.trim()) as { archiveName: string; kept: number; pruned: number };
    expect(summary8.pruned).toBe(1);
    expect(summary8.kept).toBe(7);

    const remaining = await readdir(retDir);
    // Oldest managed pair (20261201) deleted completely (.dump AND .dump.sha256)
    expect(remaining).not.toContain(oldNames[0]);
    expect(remaining).not.toContain(oldNames[0] + '.sha256');
    // Newest (8th) kept, plus 2nd..7th kept, plus unmanaged file untouched
    expect(remaining).toContain(summary8.archiveName);
    expect(remaining).toContain(summary8.archiveName + '.sha256');
    for (const keptOld of oldNames.slice(1)) {
      expect(remaining).toContain(keptOld);
      expect(remaining).toContain(keptOld + '.sha256');
    }
    expect(remaining).toContain(unmanagedName);
  }, 120_000);
});
