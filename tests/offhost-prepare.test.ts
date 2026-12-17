import {createHash} from 'node:crypto';
import {spawnSync} from 'node:child_process';
import {readFileSync, readdirSync} from 'node:fs';
import {join, resolve} from 'node:path';
import {expect, test} from 'vitest';

const script = resolve('scripts/offhost-prepare.sh');
const bins = process.env.OQ72_TEST_AGE_BIN;

test('offhost preparation defaults to off and refuses transfer mode', () => {
  for (const enable of [false, true]) {
    const env: NodeJS.ProcessEnv = {PATH: '/usr/bin:/bin', NODE_ENV: 'test'};
    if (enable) Object.assign(env, {LIBETECH_OFFHOST_PREPARE: '1', LIBETECH_OFFHOST_SEND: '1'});
    const result = spawnSync('sh', [script], {env, encoding:'utf8'});
    expect(result.status).toBe(1);
    expect(result.stdout).toBe('');
    expect(JSON.parse(result.stderr)).toEqual({ok:false,stage:'disabled'});
  }
});

test('the reviewed scope pins the migrations, 81 distinct tables and three sequences', () => {
  const scope = JSON.parse(readFileSync('deploy/offhost-scope.json', 'utf8'));
  const hash = createHash('sha256');
  for (const name of readdirSync('migrations').filter(n => /^\d+.*\.sql$/.test(n)).sort()) {
    const path = 'migrations/' + name;
    const digest = createHash('sha256').update(readFileSync(path)).digest('hex');
    hash.update(path + '\0' + digest + '\n');
  }
  expect(scope.migrationsSha256).toBe(hash.digest('hex'));
  expect(scope.tables).toHaveLength(81);
  expect(new Set(scope.tables).size).toBe(81);
  expect(scope.emptyTable).toBe('analytics.tech_source_notes_held');
  expect(scope.tables).toContain(scope.emptyTable);
  expect(scope.tables).not.toContain('public.schema_migrations');
  expect(scope.sequences).toHaveLength(3);
  expect(new Set(scope.sequences).size).toBe(3);
});

// Explicit opt-in so a machine without Docker or age never reports a live round-trip as passing.
test.skipIf(!bins)('V4 -> approved scope -> age -> independent PG16 restore, including refusal cases', () => {
  const args = ['run', '--rm', '--network', 'none', '--user', 'postgres', '--read-only',
    '--cap-drop', 'ALL', '--security-opt', 'no-new-privileges',
    '--tmpfs', '/tmp:rw,noexec,nosuid,mode=1777,size=900m', '--entrypoint', 'python3'];
  for (const file of ['scripts', 'deploy', 'tests', 'migrations', 'package.json']) {
    args.push('-v', resolve(file) + ':/repo/' + file + ':ro');
  }
  for (const bin of ['age', 'age-keygen']) {
    args.push('-v', join(resolve(bins!), bin) + ':/usr/local/bin/' + bin + ':ro');
  }
  const result = spawnSync('docker', [...args, 'libetech-oq72-pr1:isolated', '-IB',
    '/repo/tests/offhost-integration.py'], {encoding:'utf8', timeout:240000});
  expect(result.status, result.stderr).toBe(0);
  expect(result.stdout).toContain('PG16+age PASS tables=81 sequences=3 held=9->0 pointers=9 source=unchanged projection=equal');
}, 260000);
