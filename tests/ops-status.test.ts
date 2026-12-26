import {takeOffAbove,putBack} from './migration-stack';
import { execFileSync } from 'node:child_process';
import { createHash, randomUUID } from 'node:crypto';
import { chmod, mkdir, mkdtemp, open, readFile, rm, stat, symlink, utimes, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { afterAll, beforeAll, beforeEach, describe, expect, test } from 'vitest';
import { openHarness, native, type Harness } from './slice1-db';
import { ids, otherPrincipal } from '../src/server/identities';
import { assertRestrictedLogin, pooledDatabase } from '../src/server/db';
import type { Principal } from '../src/server/types';
import { bridgeLabels, bridgeStatus } from '../src/server/integration-status';
import { createSession, COOKIE } from '../src/server/auth';

const sqlFile = (rel: string) => readFile(path.join(process.cwd(), 'migrations', rel), 'utf8');
const adminPrincipal: Principal = {
  id: '14000000-0000-4000-8000-000000000091',
  tenantId: ids.tenant,
  projectIds: [ids.sales],
  name: 'Admin Vận Hành',
  role: 'manager',
  accountAdmin: true,
};
const bomPrincipal: Principal = {
  id: '14000000-0000-4000-8000-000000000092',
  tenantId: ids.tenant,
  projectIds: [ids.sales],
  name: 'BoM Tech',
  role: 'manager',
  techBom: true,
};
const regularMember: Principal = {
  id: '14000000-0000-4000-8000-000000000093',
  tenantId: ids.tenant,
  projectIds: [ids.sales],
  name: 'Thành viên Tech',
  role: 'engineer',
  techMember: true,
};
const viewerPrincipal: Principal = {
  id: '14000000-0000-4000-8000-000000000094',
  tenantId: ids.tenant,
  projectIds: [ids.sales],
  name: 'Người xem',
  role: 'viewer',
};
const botPrincipal: Principal = {
  id: '14000000-0000-4000-8000-000000000095',
  tenantId: ids.tenant,
  projectIds: [ids.sales],
  name: 'Bot',
  role: 'bot',
};

const VALID_KEY = 'a'.repeat(48);
const VALID_INTAKE_KEY = 'b'.repeat(48);

function healthyBundle(observedAt: string, overrides: {
  pluginLoadedVersion?: string | null;
  pluginExpectedVersion?: string;
  pluginDiskVersion?: string | null;
  pluginMethod?: 'runtime_probe' | 'runtime_log' | 'runtime_receipt' | 'disk_only' | 'none';
  pluginDuplicate?: boolean;
  pluginEvidenceAt?: string | null;
  gatewayActive?: boolean;
  gatewayConnected?: number | null;
  gatewayExpected?: number;
  gatewayEvidenceAt?: string | null;
  outboxUnitState?: string;
  outboxTimerEnabled?: boolean;
  outboxExitCode?: number | null;
  outboxLastRunAt?: string | null;
  outboxDeadCount?: number;
  outboxEvidenceAt?: string | null;
  remindersExpected?: 'disabled' | 'enabled' | null;
  remindersLoadState?: string;
  remindersTimerEnabled?: boolean;
  remindersUnitState?: string;
  backupLastAt?: string | null;
  backupSha?: string | null;
} = {}) {
  const runId = randomUUID();
  return [
    {
      runId,
      observedAt,
      collectorHost: 'd1-ai1',
      collectorVersion: '0.9.8',
      kind: 'gateway' as const,
      targetKey: 'hermes-gateway',
      status: 'ok' as const,
      summary: 'Gateway active 20/20',
      payload: {
        processActive: overrides.gatewayActive ?? true,
        unitState: (overrides.gatewayActive ?? true) ? 'active' : 'inactive',
        connectedProfiles: overrides.gatewayConnected !== undefined ? overrides.gatewayConnected : 20,
        expectedProfiles: overrides.gatewayExpected ?? 20,
        measurementSource: 'gateway_runtime_status',
        evidenceObservedAt: overrides.gatewayEvidenceAt !== undefined ? overrides.gatewayEvidenceAt : observedAt,
      },
    },
    {
      runId,
      observedAt,
      collectorHost: 'd1-ai1',
      collectorVersion: '0.9.8',
      kind: 'plugin_runtime' as const,
      targetKey: 'profile:libetech',
      status: 'ok' as const,
      summary: 'Plugin runtime observed',
      payload: {
        profile: 'libetech',
        pluginName: 'libetech-ai-os-bridge',
        loadedVersion: overrides.pluginLoadedVersion !== undefined ? overrides.pluginLoadedVersion : '0.3.6',
        expectedVersion: overrides.pluginExpectedVersion ?? '0.3.6',
        diskVersion: overrides.pluginDiskVersion !== undefined ? overrides.pluginDiskVersion : '0.3.6',
        loadedPath: '/home/iptech/.hermes/profiles/libetech/plugins/libetech-ai-os-bridge',
        verificationMethod: overrides.pluginMethod ?? 'runtime_probe',
        duplicateDetected: overrides.pluginDuplicate ?? false,
        evidenceObservedAt: overrides.pluginEvidenceAt !== undefined ? overrides.pluginEvidenceAt : observedAt,
      },
    },
    {
      runId,
      observedAt,
      collectorHost: 'd1-ai1',
      collectorVersion: '0.9.8',
      kind: 'outbox' as const,
      targetKey: 'libetech-ai-os-outbox',
      status: 'ok' as const,
      summary: 'Outbox timer ok',
      payload: {
        unitState: overrides.outboxUnitState ?? 'active',
        timerEnabled: overrides.outboxTimerEnabled ?? true,
        lastRunAt: overrides.outboxLastRunAt !== undefined ? overrides.outboxLastRunAt : observedAt,
        lastExitCode: overrides.outboxExitCode !== undefined ? overrides.outboxExitCode : 0,
        pendingCount: 0,
        uncertainCount: 0,
        deadCount: overrides.outboxDeadCount ?? 0,
        evidenceObservedAt: overrides.outboxEvidenceAt !== undefined ? overrides.outboxEvidenceAt : observedAt,
      },
    },
    {
      runId,
      observedAt,
      collectorHost: 'd1-ai1',
      collectorVersion: '0.9.8',
      kind: 'reminders' as const,
      targetKey: 'libetech-ai-os-reminders',
      status: 'disabled' as const,
      summary: 'Reminders disabled as configured (031)',
      payload: {
        expectedState: overrides.remindersExpected !== undefined ? overrides.remindersExpected : 'disabled',
        loadState: overrides.remindersLoadState ?? 'loaded',
        unitState: overrides.remindersUnitState ?? 'inactive',
        timerEnabled: overrides.remindersTimerEnabled ?? false,
        enabledTargets: 0,
        lastRunAt: null,
        lastExitCode: null,
      },
    },
    {
      runId,
      observedAt,
      collectorHost: 'd1-ai1',
      collectorVersion: '0.9.8',
      kind: 'backup' as const,
      targetKey: 'libetech-ai-os-postgres',
      status: 'ok' as const,
      summary: 'Latest backup verified',
      payload: {
        lastBackupAt: overrides.backupLastAt !== undefined ? overrides.backupLastAt : observedAt,
        archiveName: 'libetech-20261203T000000Z.dump',
        archiveSha256: overrides.backupSha !== undefined ? overrides.backupSha : 'a'.repeat(64),
        shaVerified: true,
        sizeBytes: 102400,
        restoreVerifiedAt: observedAt,
        restoreVerified: true,
        matchedTables: 38,
      },
    },
  ];
}

describe('V2-1: /api/health accurate non-hardcoded labels', () => {
  let tmpDir: string;
  let h: Harness;

  beforeAll(async () => {
    tmpDir = await mkdtemp(path.join(tmpdir(), 'v2-health-'));
    h = await openHarness();
  });

  afterAll(async () => {
    await h.close();
    await rm(tmpDir, { recursive: true, force: true });
  });

  test('src/app/api/health/route.ts no longer hardcodes botWriteFlow: not-connected and delegates to health-status', async () => {
    const routeSrc = await readFile(path.join(process.cwd(), 'src/app/api/health/route.ts'), 'utf8');
    expect(routeSrc).not.toContain("botWriteFlow:'not-connected'");
    expect(routeSrc).not.toContain('botWriteFlow: \'not-connected\'');
    expect(routeSrc).toContain('handleHealth');
  });

  test('health derives botWriteFlow from real intake config instead of hardcoding not-connected', async () => {
    const cfgPath = path.join(tmpDir, 'bridge-with-intake.json');
    await writeFile(cfgPath, JSON.stringify({
      key: VALID_KEY,
      chatScopes: { '-1001234567': [ids.sales] },
      intake: { key: VALID_INTAKE_KEY, principalId: randomUUID(), chats: ['-1001234567'] },
    }), { mode: 0o600 });

    const { readHealthIntegrations } = await import('../src/server/health-status');
    const configured = await readHealthIntegrations({
      demo: false,
      bridgeConfigPath: cfgPath,
      intakeDatabaseConfigured: true,
    });
    expect(configured.bot).toBe('configured-not-runtime-verified');
    expect(configured.botWriteFlow).toBe('configured-not-runtime-verified');
    expect(configured.botWriteFlow).not.toBe('not-connected');

    // Partial config: intake section present, INTAKE_DATABASE_URL missing
    const partial = await readHealthIntegrations({
      demo: false,
      bridgeConfigPath: cfgPath,
      intakeDatabaseConfigured: false,
    });
    expect(partial.bot).toBe('configured-not-runtime-verified');
    expect(partial.botWriteFlow).toBe('partial-config');

    // Demo mode explicitly marks botWriteFlow disabled-in-demo
    const demoMode = await readHealthIntegrations({
      demo: true,
      bridgeConfigPath: cfgPath,
      intakeDatabaseConfigured: true,
    });
    expect(demoMode.botWriteFlow).toBe('disabled-in-demo');

    // Missing/corrupt bridge config fails honestly without leaking path
    const broken = await readHealthIntegrations({
      demo: false,
      bridgeConfigPath: path.join(tmpDir, 'does-not-exist.json'),
      intakeDatabaseConfigured: true,
    });
    expect(broken.bot).toBe('config-error');
    expect(broken.botWriteFlow).toBe('config-error');
  });

  test('handleHealth returns selfReported=true, runtimeObserved=false, observedStatusPath and dynamic botWriteFlow', async () => {
    const { handleHealth } = await import('../src/server/health-status');
    const cfgPath = path.join(tmpDir, 'bridge-live.json');
    await writeFile(cfgPath, JSON.stringify({
      key: VALID_KEY,
      chatScopes: { '-1001234567': [ids.sales] },
      intake: { key: VALID_INTAKE_KEY, principalId: randomUUID(), chats: ['-1001234567'] },
    }), { mode: 0o600 });

    const res = await handleHealth(
      new Request('http://127.0.0.1:3148/api/health', { headers: { host: '127.0.0.1:3148' } }),
      h.operator,
      {
        demo: false,
        databaseConfigured: true,
        bridgeConfigPath: cfgPath,
        intakeDatabaseConfigured: true,
        buildDigest: 'abc123',
        sourceSha: 'a'.repeat(40),
      },
    );
    expect(res.status).toBe(200);
    const json = await res.json();
    expect(json.data.selfReported).toBe(true);
    expect(json.data.runtimeObserved).toBe(false);
    expect(json.data.observedStatusPath).toBe('/ops/status');
    expect(json.data.integrations.bot).toBe('configured-not-runtime-verified');
    expect(json.data.integrations.botWriteFlow).toBe('configured-not-runtime-verified');
  });

  test('bridgeStatus/bridgeLabels reflect configured intake/outbox write flow accurately', () => {
    const st = bridgeStatus({ configured: true, verifiedAt: null, writeFlow: 'configured-not-runtime-verified' } as Parameters<typeof bridgeStatus>[0]);
    expect(st.writeFlow).toBe('configured-not-runtime-verified');
    const labels = bridgeLabels(st);
    expect(labels).toContain('đã cấu hình');
    expect(labels).not.toContain('chưa nối luồng ghi');
  });
});

describe('V2-2 & V2-3: migration 033, immutability, rollback, and single-table observer role', () => {
  let h: Harness;

  beforeAll(async () => {
    h = await openHarness();
  });

  afterAll(async () => {
    await h.close();
  });

  beforeEach(async () => {
    await h.reset();
    if (!h.native && (await h.operator.query<{ t: string | null }>("SELECT to_regclass('ops.observations')::text AS t")).rows[0]?.t) {
      await h.operator.query('TRUNCATE ops.observations');
    }
  });

  const refused = (p: Promise<unknown>) => p.then(() => false, () => true);

  test('migration 033 creates ops.observations with forced RLS, idempotency, and immutability', async () => {
    const { writeOpsObservations } = await import('../src/server/ops-observer');
    const ver = (await h.operator.query("SELECT version FROM schema_migrations WHERE version='033'")).rows;
    expect(ver).toHaveLength(1);

    const rls = (await h.operator.query<{ relrowsecurity: boolean; relforcerowsecurity: boolean }>(
      "SELECT c.relrowsecurity, c.relforcerowsecurity FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='ops' AND c.relname='observations'",
    )).rows[0];
    expect(rls).toEqual({ relrowsecurity: true, relforcerowsecurity: true });

    // Idempotent re-apply
    await h.exec(await sqlFile('033_ops_observations.sql'));

    // Insert one row via observer role, then prove UPDATE and DELETE are rejected even as operator
    const nowIso = '2026-12-03T01:00:00.000Z';
    const [obs] = healthyBundle(nowIso);
    await writeOpsObservations(h.operator, ids.tenant, [obs]);

    await expect(h.operator.query("UPDATE ops.observations SET summary='tampered'")).rejects.toThrow(/append-only|immutable/i);
    await expect(h.operator.query('DELETE FROM ops.observations')).rejects.toThrow(/append-only|immutable/i);
  });

  test('rollback 033 refuses when later migration or rows exist, and cleanly rolls back when empty', async () => {
    const { writeOpsObservations } = await import('../src/server/ops-observer');
    const nowIso = '2026-12-03T01:00:00.000Z';
    await writeOpsObservations(h.operator, ids.tenant, [healthyBundle(nowIso)[0]]);

    // Exercise 033 with the real successor off, then restore it at the end.
    const later=await takeOffAbove(h,34);
        await h.exec(await sqlFile('rollback/034_pm_digest.sql'));
    // Refuses while rows exist
    await expect(h.exec(await sqlFile('rollback/033_ops_observations.sql'))).rejects.toThrow(/ops\.observations|history|rows/i);
    await h.exec('ROLLBACK').catch(() => {});

    // Clear rows (operator test reset)
    await h.operator.query('TRUNCATE ops.observations');

    // Refuses while a later migration exists
    await h.operator.query("INSERT INTO schema_migrations(version) VALUES('034')");
    try {
      await expect(h.exec(await sqlFile('rollback/033_ops_observations.sql'))).rejects.toThrow(/later/i);
      await h.exec('ROLLBACK').catch(() => {});
    } finally {
      await h.operator.query("DELETE FROM schema_migrations WHERE version='034'");
    }

    // Rolls back cleanly and is idempotent when run twice
    await h.exec(await sqlFile('rollback/033_ops_observations.sql'));
    await h.exec(await sqlFile('rollback/033_ops_observations.sql'));
    expect((await h.operator.query<{ r: string | null }>("SELECT to_regclass('ops.observations')::text AS r")).rows[0].r).toBeNull();
    expect((await h.operator.query("SELECT 1 FROM schema_migrations WHERE version='033'")).rows).toHaveLength(0);

    // Re-apply forward twice
    await h.exec(await sqlFile('033_ops_observations.sql'));
    await h.exec(await sqlFile('033_ops_observations.sql'));
    await h.exec(await sqlFile('034_pm_digest.sql'));
        await putBack(h,later);
    expect((await h.operator.query<{ r: string | null }>("SELECT to_regclass('ops.observations')::text AS r")).rows[0].r).toBe('ops.observations');
  });

  test('libetech_ops_observer can ONLY INSERT ops.observations (write-only, single-table, tenant-bound)', async () => {
    const roles = (await h.operator.query<{ rolname: string; rolcanlogin: boolean; rolinherit: boolean; rolsuper: boolean; rolbypassrls: boolean; rolcreatedb: boolean; rolcreaterole: boolean }>(
      "SELECT rolname,rolcanlogin,rolinherit,rolsuper,rolbypassrls,rolcreatedb,rolcreaterole FROM pg_roles WHERE rolname IN ('libetech_ops_observer','libetech_ops_observer_svc') ORDER BY rolname",
    )).rows;
    expect(roles).toEqual([
      { rolname: 'libetech_ops_observer', rolcanlogin: false, rolinherit: true, rolsuper: false, rolbypassrls: false, rolcreatedb: false, rolcreaterole: false },
      { rolname: 'libetech_ops_observer_svc', rolcanlogin: true, rolinherit: false, rolsuper: false, rolbypassrls: false, rolcreatedb: false, rolcreaterole: false },
    ]);

    const asObserver = <T>(tenantId: string | null, fn: (q: (s: string, p?: unknown[]) => Promise<unknown>) => Promise<T>) =>
      h.operator.transaction(async tx => {
        await tx.query('SET LOCAL ROLE libetech_ops_observer');
        if (tenantId !== null) await tx.query("SELECT set_config('app.tenant_id', $1, true)", [tenantId]);
        return fn((s, p) => tx.query(s, p));
      });

    // Valid insert with matching tenant succeeds
    const runId = randomUUID();
    await asObserver(ids.tenant, q => q(
      `INSERT INTO ops.observations(tenant_id,observed_at,collector_host,collector_version,run_id,kind,target_key,status,summary,payload)
       VALUES($1,$2,'d1-ai1','0.9.8',$3,'gateway','hermes-gateway','ok','ok','{"processActive":true}'::jsonb)`,
      [ids.tenant, '2026-12-03T01:00:00Z', runId],
    ));

    // Insert without app.tenant_id is refused by RLS
    expect(await refused(asObserver(null, q => q(
      `INSERT INTO ops.observations(tenant_id,observed_at,collector_host,collector_version,run_id,kind,target_key,status,summary,payload)
       VALUES($1,$2,'d1-ai1','0.9.8',$3,'gateway','hermes-gateway','ok','ok','{}'::jsonb)`,
      [ids.tenant, '2026-12-03T01:00:00Z', randomUUID()],
    )))).toBe(true);

    // Insert for wrong tenant is refused by RLS
    expect(await refused(asObserver(ids.otherTenant, q => q(
      `INSERT INTO ops.observations(tenant_id,observed_at,collector_host,collector_version,run_id,kind,target_key,status,summary,payload)
       VALUES($1,$2,'d1-ai1','0.9.8',$3,'gateway','hermes-gateway','ok','ok','{}'::jsonb)`,
      [ids.tenant, '2026-12-03T01:00:00Z', randomUUID()],
    )))).toBe(true);

    // Write-only: observer CANNOT SELECT, UPDATE, or DELETE ops.observations
    expect(await refused(asObserver(ids.tenant, q => q('SELECT count(*) FROM ops.observations')))).toBe(true);
    expect(await refused(asObserver(ids.tenant, q => q("UPDATE ops.observations SET summary='x'")))).toBe(true);
    expect(await refused(asObserver(ids.tenant, q => q('DELETE FROM ops.observations')))).toBe(true);

    // Single-table: observer CANNOT read or write ANY other application table
    for (const stmt of [
      'SELECT count(*) FROM public.projects',
      'SELECT count(*) FROM public.work_items',
      'SELECT count(*) FROM public.audit_events',
      'SELECT count(*) FROM public.outbox_messages',
      'SELECT count(*) FROM public.reminder_targets',
      'SELECT count(*) FROM public.schema_migrations',
      'SELECT count(*) FROM identity.users',
      'SELECT count(*) FROM analytics.reconciliations',
      'SELECT count(*) FROM intelligence.ai_drafts',
      `INSERT INTO public.projects(id,tenant_id,name,bu) VALUES('${randomUUID()}','${ids.tenant}','hack','x')`,
    ]) {
      expect(await refused(asObserver(ids.tenant, q => q(stmt))), stmt).toBe(true);
    }

    // libetech_runtime can SELECT own tenant only, NEVER INSERT/UPDATE/DELETE ops.observations
    const asRuntime = <T>(tenantId: string, fn: (q: (s: string, p?: unknown[]) => Promise<{ rows: unknown[] }>) => Promise<T>) =>
      h.operator.transaction(async tx => {
        await tx.query('SET LOCAL ROLE libetech_runtime');
        await tx.query("SELECT set_config('app.tenant_id', $1, true)", [tenantId]);
        return fn((s, p) => tx.query(s, p));
      });

    const ownRows = await asRuntime(ids.tenant, q => q('SELECT id FROM ops.observations'));
    expect(ownRows.rows).toHaveLength(1);
    const otherRows = await asRuntime(ids.otherTenant, q => q('SELECT id FROM ops.observations'));
    expect(otherRows.rows).toHaveLength(0);

    expect(await refused(asRuntime(ids.tenant, q => q(
      `INSERT INTO ops.observations(tenant_id,observed_at,collector_host,collector_version,run_id,kind,target_key,status,summary,payload)
       VALUES($1,$2,'d1-ai1','0.9.8',$3,'gateway','hermes-gateway','ok','spoof','{}'::jsonb)`,
      [ids.tenant, '2026-12-03T01:00:00Z', randomUUID()],
    )))).toBe(true);
    expect(await refused(asRuntime(ids.tenant, q => q("UPDATE ops.observations SET summary='x'")))).toBe(true);
    expect(await refused(asRuntime(ids.tenant, q => q('DELETE FROM ops.observations')))).toBe(true);

    // Role separation check in assertRestrictedLogin
    const dualRole = 'v2_dual_' + randomUUID().slice(0, 8);
    await h.operator.query(`CREATE ROLE ${dualRole} LOGIN`);
    try {
      await h.operator.query(`GRANT libetech_ops_observer TO ${dualRole}`);
      await h.operator.query(`GRANT libetech_runtime TO ${dualRole}`);
      await expect(h.operator.transaction(async tx => {
        await tx.query(`SET LOCAL ROLE ${dualRole}`);
        await assertRestrictedLogin(tx);
      })).rejects.toThrow(/Runtime login/);
    } finally {
      await h.operator.query(`REVOKE libetech_runtime FROM ${dualRole}`).catch(() => {});
      await h.operator.query(`REVOKE libetech_ops_observer FROM ${dualRole}`).catch(() => {});
      await h.operator.query(`DROP ROLE ${dualRole}`).catch(() => {});
    }
  });

  describe.skipIf(!native)('native PG16 real login for libetech_ops_observer_svc', () => {
    test('ephemeral login holding only libetech_ops_observer passes pooledDatabase(url,true), writes ops.observations, and cannot touch other tables', async () => {
      const { writeOpsObservations } = await import('../src/server/ops-observer');
      const login = 'v2_obs_' + randomUUID().slice(0, 8);
      const pw = 'Pw_' + randomUUID().replace(/-/g, '');
      const u = new URL(process.env.SLICE1_TEST_DATABASE_URL!);
      u.username = login;
      u.password = pw;
      await h.operator.query(`CREATE ROLE ${login} LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS PASSWORD '${pw}'`);
      await h.operator.query(`GRANT libetech_ops_observer TO ${login}`);
      const obsDb = pooledDatabase(u.toString(), true);
      try {
        const nowIso = '2026-12-03T01:00:00.000Z';
        const batch = healthyBundle(nowIso);
        // Budget includes pool checkout and login validation. No writes on expiry.
        await expect(writeOpsObservations(obsDb, ids.tenant, batch, performance.now()-1))
          .rejects.toThrow('OPS_PASS_TIMEOUT');
        expect((await h.operator.query<{n:number}>('SELECT count(*)::int AS n FROM ops.observations')).rows[0].n).toBe(0);
        const before = (await obsDb.query<{statement_timeout:string}>('SHOW statement_timeout')).rows[0];
        const inserted = await writeOpsObservations(obsDb, ids.tenant, batch, performance.now()+3000);
        expect((await obsDb.query('SHOW statement_timeout')).rows[0]).toEqual(before);
        expect(inserted).toBe(batch.length);
        // Second call with same runId is idempotent (ON CONFLICT DO NOTHING)
        await writeOpsObservations(obsDb, ids.tenant, batch);
        const count = (await h.operator.query<{ n: number }>('SELECT count(*)::int AS n FROM ops.observations')).rows[0].n;
        expect(count).toBe(batch.length);

        // Cannot read work_items or ops.observations over real PG16 session
        await expect(obsDb.transaction(async tx => {
          await tx.query('SET LOCAL ROLE libetech_ops_observer');
          await tx.query('SELECT * FROM ops.observations');
        })).rejects.toThrow(/permission denied/i);
        await expect(obsDb.transaction(async tx => {
          await tx.query('SET LOCAL ROLE libetech_ops_observer');
          await tx.query('SELECT * FROM public.work_items');
        })).rejects.toThrow(/permission denied/i);
      } finally {
        await obsDb.close();
        await h.operator.query(`REVOKE libetech_ops_observer FROM ${login}`).catch(() => {});
        await h.operator.query(`DROP ROLE ${login}`).catch(() => {});
      }
    });
  });
});

describe('V2-4 & V2-5: Staleness («chưa đo»), 0.3.2 mismatch alert, and authorization', () => {
  let h: Harness;

  beforeAll(async () => {
    h = await openHarness();
  });

  afterAll(async () => {
    await h.close();
  });

  beforeEach(async () => {
    await h.reset();
    if (!h.native && (await h.operator.query<{ t: string | null }>("SELECT to_regclass('ops.observations')::text AS t")).rows[0]?.t) {
      await h.operator.query('TRUNCATE ops.observations');
    }
  });

  test('empty ops.observations reports «chưa đo» (unmeasured) and NEVER green', async () => {
    const { OpsStatusService } = await import('../src/server/ops-status');
    const svc = new OpsStatusService(h.db);
    const snap = await svc.snapshot(adminPrincipal, { now: new Date('2026-12-03T01:05:00Z') });
    expect(snap.overallStatus).toBe('unmeasured');
    expect(snap.isGreen).toBe(false);
    expect(snap.gateway.effectiveStatus).toBe('unmeasured');
    expect(snap.gateway.label).toContain('chưa đo');
    expect(snap.plugins.effectiveStatus).toBe('unmeasured');
    expect(snap.outbox.effectiveStatus).toBe('unmeasured');
    expect(snap.reminders.effectiveStatus).toBe('unmeasured');
    expect(snap.backup.effectiveStatus).toBe('unmeasured');
  });

  const dbNowMs = async () => Date.parse((await h.operator.query<{ n: string }>('SELECT now()::text AS n')).rows[0].n);

  test('timer off: fresh healthy observations turn «chưa đo» (NOT green) once age exceeds threshold', async () => {
    const { OpsStatusService, DEFAULT_OPS_THRESHOLDS } = await import('../src/server/ops-status');
    const { writeOpsObservations } = await import('../src/server/ops-observer');
    const t0 = await dbNowMs();
    const observedAt = new Date(t0).toISOString();
    await writeOpsObservations(h.operator, ids.tenant, healthyBundle(observedAt));
    const svc = new OpsStatusService(h.db);

    // Control: 2 minutes later -> GREEN (with reminders honestly disabled)
    const fresh = await svc.snapshot(adminPrincipal, { now: new Date(t0 + 2 * 60 * 1000) });
    expect(fresh.overallStatus).toBe('ok');
    expect(fresh.isGreen).toBe(true);
    expect(fresh.gateway.effectiveStatus).toBe('ok');
    expect(fresh.plugins.effectiveStatus).toBe('ok');
    expect(fresh.outbox.effectiveStatus).toBe('ok');
    expect(fresh.reminders.effectiveStatus).toBe('disabled');
    expect(fresh.backup.effectiveStatus).toBe('ok');

    // Timer stopped: 15m + 5s later -> EVERY check becomes unmeasured («chưa đo»), NOT green!
    const staleNow = new Date(t0 + (DEFAULT_OPS_THRESHOLDS.observationMaxAgeSeconds + 5) * 1000);
    const stale = await svc.snapshot(adminPrincipal, { now: staleNow });
    expect(stale.overallStatus).toBe('unmeasured');
    expect(stale.isGreen).toBe(false);
    expect(stale.gateway.effectiveStatus).toBe('unmeasured');
    expect(stale.gateway.stale).toBe(true);
    expect(stale.gateway.label).toContain('chưa đo');
    expect(stale.plugins.effectiveStatus).toBe('unmeasured');
    expect(stale.outbox.effectiveStatus).toBe('unmeasured');
    expect(stale.reminders.effectiveStatus).toBe('unmeasured');
    expect(stale.backup.effectiveStatus).toBe('unmeasured');
  });

  test('27-28/11 regression: loaded plugin 0.3.2 vs expected 0.3.6 triggers warning (NEVER green) even when disk is 0.3.6 and collector wrote status=ok', async () => {
    const { OpsStatusService } = await import('../src/server/ops-status');
    const { writeOpsObservations } = await import('../src/server/ops-observer');
    const t0 = await dbNowMs();
    const observedAt = new Date(t0).toISOString();
    await writeOpsObservations(h.operator, ids.tenant, healthyBundle(observedAt, {
      pluginLoadedVersion: '0.3.2',
      pluginExpectedVersion: '0.3.6',
      pluginDiskVersion: '0.3.6',
      pluginMethod: 'runtime_probe',
    }));
    const svc = new OpsStatusService(h.db);
    const snap = await svc.snapshot(bomPrincipal, { now: new Date(t0 + 60 * 1000) });
    expect(snap.isGreen).toBe(false);
    expect(snap.overallStatus).toBe('warn');
    expect(snap.plugins.effectiveStatus).toBe('warn');
    expect(snap.plugins.profiles).toHaveLength(1);
    expect(snap.plugins.profiles[0].versionMismatch).toBe(true);
    expect(snap.plugins.profiles[0].loadedVersion).toBe('0.3.2');
    expect(snap.plugins.profiles[0].expectedVersion).toBe('0.3.6');
    expect(snap.plugins.profiles[0].diskVersion).toBe('0.3.6');
    expect(snap.alerts.some(a => a.includes('0.3.2') && a.includes('0.3.6'))).toBe(true);
  });

  test('disk-only plugin check or stale evidenceObservedAt never yields green', async () => {
    const { OpsStatusService } = await import('../src/server/ops-status');
    const { writeOpsObservations } = await import('../src/server/ops-observer');
    const t0 = await dbNowMs();
    const observedAt = new Date(t0).toISOString();
    await writeOpsObservations(h.operator, ids.tenant, healthyBundle(observedAt, {
      pluginLoadedVersion: null,
      pluginDiskVersion: '0.3.6',
      pluginMethod: 'disk_only',
    }));
    const svc = new OpsStatusService(h.db);
    const diskOnly = await svc.snapshot(adminPrincipal, { now: new Date(t0 + 60 * 1000) });
    expect(diskOnly.isGreen).toBe(false);
    expect(diskOnly.plugins.effectiveStatus).toBe('unmeasured');
    expect(diskOnly.overallStatus).toBe('unmeasured');

    // Fresh row observed_at, but stale inner evidenceObservedAt (stale file recopied by timer)
    await h.reset();
    const t1 = await dbNowMs();
    await writeOpsObservations(h.operator, ids.tenant, healthyBundle(new Date(t1).toISOString(), {
      pluginEvidenceAt: new Date(t1 - 50 * 60 * 1000).toISOString(),
    }));
    const staleInner = await svc.snapshot(adminPrincipal, { now: new Date(t1 + 60 * 1000) });
    expect(staleInner.isGreen).toBe(false);
    expect(staleInner.plugins.effectiveStatus).toBe('unmeasured');
  });

  test('gateway degraded (18/20) warns; gateway inactive errors; neither is green', async () => {
    const { OpsStatusService } = await import('../src/server/ops-status');
    const { writeOpsObservations } = await import('../src/server/ops-observer');
    const t0 = await dbNowMs();
    const observedAt = new Date(t0).toISOString();
    await writeOpsObservations(h.operator, ids.tenant, healthyBundle(observedAt, { gatewayConnected: 18, gatewayExpected: 20 }));
    const svc = new OpsStatusService(h.db);
    const deg = await svc.snapshot(adminPrincipal, { now: new Date(t0 + 60 * 1000) });
    expect(deg.isGreen).toBe(false);
    expect(deg.gateway.effectiveStatus).toBe('warn');
    expect(deg.overallStatus).toBe('warn');

    await h.reset();
    const t1 = await dbNowMs();
    await writeOpsObservations(h.operator, ids.tenant, healthyBundle(new Date(t1).toISOString(), { gatewayActive: false, gatewayConnected: 0 }));
    const down = await svc.snapshot(adminPrincipal, { now: new Date(t1 + 60 * 1000) });
    expect(down.isGreen).toBe(false);
    expect(down.gateway.effectiveStatus).toBe('error');
    expect(down.overallStatus).toBe('error');
  });

  test('unauthorized roles are denied (403) and tenants are strictly isolated', async () => {
    const { OpsStatusService } = await import('../src/server/ops-status');
    const { writeOpsObservations } = await import('../src/server/ops-observer');
    const t0 = await dbNowMs();
    await writeOpsObservations(h.operator, ids.tenant, healthyBundle(new Date(t0).toISOString()));
    const svc = new OpsStatusService(h.db);

    for (const p of [regularMember, viewerPrincipal, botPrincipal]) {
      await expect(svc.snapshot(p, { now: new Date(t0 + 60 * 1000) })).rejects.toMatchObject({ status: 403, code: 'FORBIDDEN' });
    }

    // Other tenant's admin sees ZERO rows from tenant 1
    const otherAdmin: Principal = { ...otherPrincipal, accountAdmin: true };
    const otherSnap = await svc.snapshot(otherAdmin, { now: new Date(t0 + 60 * 1000) });
    expect(otherSnap.overallStatus).toBe('unmeasured');
    expect(otherSnap.isGreen).toBe(false);
  });

  test('handleOpsStatus fails closed (401 unauthenticated, 403 non-admin/non-BoM)', async () => {
    const { handleOpsStatus } = await import('../src/server/ops-http');
    const prevDemo = process.env.LIBETECH_DEMO;
    process.env.LIBETECH_DEMO = '1';
    try {
      const unauth = await handleOpsStatus(new Request('http://127.0.0.1:3147/api/ops/status', { headers: { host: '127.0.0.1:3147' } }), h.db);
      expect(unauth.status).toBe(401);

      const { token } = createSession(
        new Request('http://127.0.0.1:3147/api/demo/session', {
          method: 'POST',
          headers: { host: '127.0.0.1:3147', origin: 'http://127.0.0.1:3147' },
        }),
        { profileKey: 'customer' },
      );
      const denied = await handleOpsStatus(new Request('http://127.0.0.1:3147/api/ops/status', {
        headers: { host: '127.0.0.1:3147', cookie: `${COOKIE}=${token}` },
      }), h.db);
      expect(denied.status).toBe(403);
    } finally {
      if (prevDemo === undefined) delete process.env.LIBETECH_DEMO;
      else process.env.LIBETECH_DEMO = prevDemo;
    }
  });
});

describe('V2-6: Observer collector, secret scrubber, symlink guard, and systemd units', () => {
  let tmpDir: string;

  beforeAll(async () => {
    tmpDir = await mkdtemp(path.join(tmpdir(), 'v2-obs-'));
  });

  afterAll(async () => {
    await rm(tmpDir, { recursive: true, force: true });
  });

  test('collects 5 observation kinds with synthetic fixtures and detects 0.3.2 mismatch', async () => {
    const { collectOpsObservations } = await import('../src/server/ops-observer');
    const { evaluateOpsStatus } = await import('../src/server/ops-status');
    const now = new Date('2026-12-03T01:00:00.000Z');
    const gwFile = path.join(tmpDir, 'gw.json');
    const plFile = path.join(tmpDir, 'plugins.json');
    const bkDir = path.join(tmpDir, 'backups');
    const bkFile = path.join(bkDir, 'libetech-20261203T000000Z.dump');
    const bkShaFile = path.join(bkDir, 'libetech-20261203T000000Z.dump.sha256');
    const bkReceipt = path.join(tmpDir, 'restore-receipt.json');
    await mkdir(bkDir, { recursive: true });
    await writeFile(gwFile, JSON.stringify({ connectedProfiles: 20, expectedProfiles: 20, observedAt: now.toISOString() }), { mode: 0o600 });
    await writeFile(plFile, JSON.stringify({
      observedAt: now.toISOString(),
      profiles: [{
        profile: 'libetech',
        pluginName: 'libetech-ai-os-bridge',
        loadedVersion: '0.3.2',
        diskVersion: '0.3.6',
        loadedPath: '/home/iptech/.hermes/profiles/libetech/plugins/zz-bridge-032',
        verificationMethod: 'runtime_probe',
        duplicateDetected: true,
      }],
    }), { mode: 0o600 });
    const bkBytes = Buffer.from('synthetic-archive-placeholder');
    const bkRealSha = createHash('sha256').update(bkBytes).digest('hex');
    await writeFile(bkFile, bkBytes, { mode: 0o600 });
    await utimes(bkFile, now, now);
    await writeFile(bkShaFile, `${bkRealSha}  libetech-20261203T000000Z.dump\n`, { mode: 0o600 });
    await writeFile(bkReceipt, JSON.stringify({
      verifiedAt: now.toISOString(),
      archiveName: 'libetech-20261203T000000Z.dump',
      archiveSha256: bkRealSha,
      passed: true,
      matchedTables: 38,
    }), { mode: 0o600 });

    const obs = await collectOpsObservations({
      gatewayUnit: 'hermes-gateway.service',
      outboxUnit: 'libetech-ai-os-outbox',
      remindersUnit: 'libetech-ai-os-reminders',
      expectedPluginVersion: '0.3.6',
      expectedProfiles: 20,
      remindersExpected: 'disabled',
      gatewayStatusFile: gwFile,
      pluginRuntimeFile: plFile,
      backupDir: bkDir,
      backupVerifyReceiptFile: bkReceipt,
    }, {
      now: () => now,
      hostname: () => 'd1-ai1',
      readSystemdUnit: async (unit) => {
        if (unit === 'hermes-gateway.service') return { activeState: 'active', subState: 'running', unitFileState: 'enabled', result: 'success', execMainStatus: 0, execMainExitTimestampUs: null };
        if (unit === 'libetech-ai-os-outbox.timer') return { activeState: 'active', subState: 'waiting', unitFileState: 'enabled', result: 'success', execMainStatus: null, execMainExitTimestampUs: null };
        if (unit === 'libetech-ai-os-outbox.service') return { activeState: 'inactive', subState: 'dead', unitFileState: 'static', result: 'success', execMainStatus: 0, execMainExitTimestampUs: String(now.getTime() * 1000) };
        if (unit === 'libetech-ai-os-reminders.timer') return { activeState: 'inactive', subState: 'dead', unitFileState: 'disabled', result: 'success', execMainStatus: null, execMainExitTimestampUs: null };
        if (unit === 'libetech-ai-os-reminders.service') return { activeState: 'inactive', subState: 'dead', unitFileState: 'static', result: 'success', execMainStatus: null, execMainExitTimestampUs: null };
        return null;
      },
    });

    expect(obs.map(o => o.kind).sort()).toEqual(['backup', 'gateway', 'outbox', 'plugin_runtime', 'reminders']);
    const pl = obs.find(o => o.kind === 'plugin_runtime')!;
    expect(pl.status).toBe('warn');
    expect(pl.payload.loadedVersion).toBe('0.3.2');
    const rem = obs.find(o => o.kind === 'reminders')!;
    expect(rem.status).toBe('disabled');
    expect(rem.payload.timerEnabled).toBe(false);

    // Evaluate with server logic: must NOT be green because plugin is 0.3.2 != 0.3.6
    const evaluated = evaluateOpsStatus(
      obs.map(o => ({
        id: randomUUID(),
        observed_at: o.observedAt,
        created_at: o.observedAt,
        collector_host: o.collectorHost,
        collector_version: o.collectorVersion,
        run_id: o.runId,
        kind: o.kind,
        target_key: o.targetKey,
        status: o.status,
        summary: o.summary,
        payload: o.payload,
      })),
      now,
    );
    expect(evaluated.isGreen).toBe(false);
    expect(evaluated.overallStatus).toBe('warn');
  });

  test('rejects symlink status files and rejects secret/chat-id leaks', async () => {
    const { collectOpsObservations, assertNoSecretsInObservation } = await import('../src/server/ops-observer');
    const realFile = path.join(tmpDir, 'real-gw.json');
    const linkFile = path.join(tmpDir, 'link-gw.json');
    await writeFile(realFile, JSON.stringify({ connectedProfiles: 20, expectedProfiles: 20, observedAt: '2026-12-03T01:00:00Z' }), { mode: 0o600 });
    await symlink(realFile, linkFile);
    await chmod(realFile, 0o600);

    const obs = await collectOpsObservations({
      gatewayUnit: 'hermes-gateway.service',
      outboxUnit: 'libetech-ai-os-outbox',
      remindersUnit: 'libetech-ai-os-reminders',
      expectedPluginVersion: '0.3.6',
      expectedProfiles: 20,
      gatewayStatusFile: linkFile,
    }, {
      now: () => new Date('2026-12-03T01:00:00Z'),
      hostname: () => 'd1-ai1',
      readSystemdUnit: async () => ({ activeState: 'active', subState: 'running', unitFileState: 'enabled', result: 'success', execMainStatus: 0, execMainExitTimestampUs: null }),
    });
    const gw = obs.find(o => o.kind === 'gateway')!;
    expect(gw.status).toBe('unmeasured');
    expect(gw.payload.connectedProfiles).toBeNull();

    // Secret / chat ID scrubber refuses credentials & negative Telegram chat IDs
    const baseObs = healthyBundle('2026-12-03T01:00:00Z')[0];
    expect(() => assertNoSecretsInObservation({ ...baseObs, summary: 'postgres://user:secret@127.0.0.1/db' })).toThrow(/secret|forbidden/i);
    expect(() => assertNoSecretsInObservation({ ...baseObs, summary: 'chat -5298399184 ok' })).toThrow(/secret|forbidden/i);
    expect(() => assertNoSecretsInObservation({ ...baseObs, payload: { note: '123456789:AAH_abcdefghijklmnopqrstuvwxyz123456' } })).toThrow(/secret|forbidden/i);
  });

  test('deploy systemd user units exist, are hardened, and timer is delivered disabled', async () => {
    const { parseSystemdTimestampToUs } = await import('../src/server/ops-observer');
    expect(parseSystemdTimestampToUs('@1764723600')).toBe('1764723600000000');
    expect(parseSystemdTimestampToUs('n/a')).toBeNull();
    expect(parseSystemdTimestampToUs('0')).toBeNull();

    const svc = await readFile(path.join(process.cwd(), 'deploy/libetech-ai-os-ops-observe.service'), 'utf8');
    const tmr = await readFile(path.join(process.cwd(), 'deploy/libetech-ai-os-ops-observe.timer'), 'utf8');
    expect(svc).toContain('Type=oneshot');
    expect(svc).toContain('NoNewPrivileges=yes');
    expect(svc).toContain('PrivateTmp=yes');
    expect(svc).toContain('ProtectSystem=full');
    expect(svc).toContain('UMask=0077');
    expect(svc).toContain('scripts/observe-ops.ts');
    expect(svc).not.toMatch(/^\s*(User|Group)=/m);
    expect(tmr).toContain('Installed disabled');
    expect(tmr).toContain('Unit=libetech-ai-os-ops-observe.service');
  });
});

describe('V2 Round 2: B1–B8 default-deny green & rollback hardening', () => {
  let tmpDir: string;
  let h: Harness;

  beforeAll(async () => {
    tmpDir = await mkdtemp(path.join(tmpdir(), 'v2-r2-'));
    h = await openHarness();
  });

  afterAll(async () => {
    await h.close();
    await rm(tmpDir, { recursive: true, force: true });
  });

  beforeEach(async () => {
    await h.reset();
    if (!h.native && (await h.operator.query<{ t: string | null }>("SELECT to_regclass('ops.observations')::text AS t")).rows[0]?.t) {
      await h.operator.query('TRUNCATE ops.observations');
    }
  });

  const toRows = (
    obs: {
      runId: string;
      observedAt: string;
      collectorHost: string;
      collectorVersion: string;
      kind: 'gateway' | 'plugin_runtime' | 'outbox' | 'reminders' | 'backup';
      targetKey: string;
      status: 'ok' | 'warn' | 'error' | 'disabled' | 'unmeasured';
      summary: string;
      payload: Record<string, unknown>;
    }[],
    createdAtIso?: string,
  ) =>
    obs.map(o => ({
      id: randomUUID(),
      observed_at: o.observedAt,
      created_at: createdAtIso ?? o.observedAt,
      collector_host: o.collectorHost,
      collector_version: o.collectorVersion,
      run_id: o.runId,
      kind: o.kind,
      target_key: o.targetKey,
      status: o.status,
      summary: o.summary,
      payload: o.payload,
    }));

  test('B1: latest run missing an item (backup) cannot inherit previous run; non-libetech profile cannot substitute missing libetech', async () => {
    const { evaluateOpsStatus, OpsStatusService } = await import('../src/server/ops-status');
    const { writeOpsObservations } = await import('../src/server/ops-observer');

    const t0 = new Date('2026-12-03T03:00:00.000Z');
    const tRun1 = new Date(t0.getTime() - 10 * 60 * 1000).toISOString();
    const tRun2 = new Date(t0.getTime() - 60 * 1000).toISOString();

    // Pure evaluator: Run 1 complete & fresh, Run 2 missing backup -> MUST NOT be green
    const run1 = toRows(healthyBundle(tRun1), tRun1);
    const run2NoBackup = toRows(healthyBundle(tRun2).filter(o => o.kind !== 'backup'), tRun2);
    const evMissingBackup = evaluateOpsStatus([...run1, ...run2NoBackup], t0);
    expect(evMissingBackup.isGreen).toBe(false);
    expect(evMissingBackup.overallStatus).toBe('unmeasured');
    expect(evMissingBackup.backup.missing).toBe(true);
    expect(evMissingBackup.backup.effectiveStatus).toBe('unmeasured');

    // Pure evaluator: latest run has valid profile:other 0.3.6 but lacks required profile:libetech -> MUST NOT be green
    const onlyOtherProfile = toRows(
      healthyBundle(tRun2).map(o =>
        o.kind === 'plugin_runtime'
          ? { ...o, targetKey: 'profile:other', payload: { ...o.payload, profile: 'other' } }
          : o,
      ),
      tRun2,
    );
    const evMissingLibetech = evaluateOpsStatus(onlyOtherProfile, t0);
    expect(evMissingLibetech.isGreen).toBe(false);
    expect(evMissingLibetech.plugins.effectiveStatus).toBe('unmeasured');
    expect(evMissingLibetech.plugins.profiles.some(p => p.profile === 'libetech' && p.missing)).toBe(true);

    // End-to-end DB query in OpsStatusService: older full run + newer run missing backup -> NOT green
    const dbNowMs = Date.parse((await h.operator.query<{ n: string }>('SELECT now()::text AS n')).rows[0].n);
    const r1Iso = new Date(dbNowMs - 60_000).toISOString();
    const r2Iso = new Date(dbNowMs).toISOString();
    await writeOpsObservations(h.operator, ids.tenant, healthyBundle(r1Iso));
    await new Promise(r => setTimeout(r, 25));
    await writeOpsObservations(h.operator, ids.tenant, healthyBundle(r2Iso).filter(o => o.kind !== 'backup'));
    const svcSnap = await new OpsStatusService(h.db).snapshot(adminPrincipal, { now: new Date(dbNowMs + 5_000) });
    expect(svcSnap.isGreen).toBe(false);
    expect(svcSnap.backup.missing).toBe(true);
  });

  test('B2: future-skewed observed_at (> created_at + tolerance) is rejected as unmeasured and does not override or lock later real runs', async () => {
    const { evaluateOpsStatus, OpsStatusService } = await import('../src/server/ops-status');
    const { writeOpsObservations } = await import('../src/server/ops-observer');

    const t0 = new Date('2026-12-03T03:00:00.000Z');
    const tFuture31m = new Date(t0.getTime() + 31 * 60 * 1000).toISOString();
    const tReal30m = new Date(t0.getTime() + 30 * 60 * 1000).toISOString();
    const tEval30m30s = new Date(t0.getTime() + (30 * 60 + 30) * 1000);

    // 1. Skewed run created at T0 with observed_at = T0+31m -> rejected immediately at T0+30s AND at T0+30m30s
    const skewedRows = toRows(healthyBundle(tFuture31m), t0.toISOString());
    const atStart = evaluateOpsStatus(skewedRows, new Date(t0.getTime() + 30_000));
    expect(atStart.isGreen).toBe(false);
    expect(atStart.overallStatus).toBe('unmeasured');

    // 2. Skewed healthy run (created T0, observed T0+31m) + real failed run (created T0+30m) -> real failure wins (error, NOT green)
    const realFailedRows = toRows(healthyBundle(tReal30m, { gatewayActive: false, gatewayConnected: 0 }), tReal30m);
    const evSkewPlusFail = evaluateOpsStatus([...skewedRows, ...realFailedRows], tEval30m30s);
    expect(evSkewPlusFail.isGreen).toBe(false);
    expect(evSkewPlusFail.overallStatus).toBe('error');
    expect(evSkewPlusFail.gateway.effectiveStatus).toBe('error');

    // 3. Skewed run at T0 does NOT lock later healthy run at T0+5m
    const tReal5m = new Date(t0.getTime() + 5 * 60 * 1000).toISOString();
    const realHealthyRows = toRows(healthyBundle(tReal5m), tReal5m);
    const evRecovered = evaluateOpsStatus([...skewedRows, ...realHealthyRows], new Date(t0.getTime() + (5 * 60 + 30) * 1000));
    expect(evRecovered.isGreen).toBe(true);
    expect(evRecovered.overallStatus).toBe('ok');

    // 4. Real PG16 check: write skewed future observed_at run, then real healthy run -> later run by created_at is NOT locked
    const dbNowMs = Date.parse((await h.operator.query<{ n: string }>('SELECT now()::text AS n')).rows[0].n);
    const futureIso = new Date(dbNowMs + 31 * 60 * 1000).toISOString();
    await writeOpsObservations(h.operator, ids.tenant, healthyBundle(futureIso));
    const snapWhileSkewed = await new OpsStatusService(h.db).snapshot(adminPrincipal, { now: new Date(dbNowMs + 10_000) });
    expect(snapWhileSkewed.isGreen).toBe(false);
    expect(snapWhileSkewed.overallStatus).toBe('unmeasured');

    await new Promise(r => setTimeout(r, 25));
    const realIso = new Date(dbNowMs + 1_000).toISOString();
    await writeOpsObservations(h.operator, ids.tenant, healthyBundle(realIso));
    const snapAfterReal = await new OpsStatusService(h.db).snapshot(adminPrincipal, { now: new Date(dbNowMs + 10_000) });
    expect(snapAfterReal.isGreen).toBe(true);
  });

  test('B3: gateway source file reporting 5/5 or 1/1 while config expects 20 warns and NEVER turns green', async () => {
    const { collectOpsObservations } = await import('../src/server/ops-observer');
    const { evaluateOpsStatus } = await import('../src/server/ops-status');

    const now = new Date('2026-12-03T03:00:00.000Z');
    const plFile = path.join(tmpDir, 'b3-plugins.json');
    const bkDir = path.join(tmpDir, 'b3-backups');
    const obFile = path.join(tmpDir, 'b3-outbox.json');
    await mkdir(bkDir, { recursive: true });
    const dumpBytes = Buffer.alloc(4096, 7);
    const dumpSha = createHash('sha256').update(dumpBytes).digest('hex');
    const bkFile = path.join(bkDir, 'libetech-b3.dump');
    await writeFile(bkFile, dumpBytes, { mode: 0o600 });
    await utimes(bkFile, now, now);
    await writeFile(bkFile + '.sha256', `${dumpSha}  libetech-b3.dump\n`, { mode: 0o600 });
    await writeFile(plFile, JSON.stringify({
      observedAt: now.toISOString(),
      profiles: [{ profile: 'libetech', loadedVersion: '0.3.6', diskVersion: '0.3.6', verificationMethod: 'runtime_probe' }],
    }), { mode: 0o600 });
    await writeFile(obFile, JSON.stringify({ observedAt: now.toISOString(), pendingCount: 0, uncertainCount: 0, deadCount: 0 }), { mode: 0o600 });

    const mockUnits = async (unit: string) => {
      if (unit === 'hermes-gateway.service') return { loadState: 'loaded', activeState: 'active', subState: 'running', unitFileState: 'enabled', result: 'success', execMainStatus: 0, execMainExitTimestampUs: null };
      if (unit === 'libetech-ai-os-outbox.timer') return { loadState: 'loaded', activeState: 'active', subState: 'waiting', unitFileState: 'enabled', result: 'success', execMainStatus: null, execMainExitTimestampUs: null };
      if (unit === 'libetech-ai-os-outbox.service') return { loadState: 'loaded', activeState: 'inactive', subState: 'dead', unitFileState: 'static', result: 'success', execMainStatus: 0, execMainExitTimestampUs: String(now.getTime() * 1000) };
      if (unit === 'libetech-ai-os-reminders.timer') return { loadState: 'loaded', activeState: 'inactive', subState: 'dead', unitFileState: 'disabled', result: 'success', execMainStatus: null, execMainExitTimestampUs: null };
      if (unit === 'libetech-ai-os-reminders.service') return { loadState: 'loaded', activeState: 'inactive', subState: 'dead', unitFileState: 'static', result: 'success', execMainStatus: null, execMainExitTimestampUs: null };
      return null;
    };

    for (const reported of [5, 1]) {
      const gwFile = path.join(tmpDir, `b3-gw-${reported}.json`);
      await writeFile(gwFile, JSON.stringify({ connectedProfiles: reported, expectedProfiles: reported, observedAt: now.toISOString() }), { mode: 0o600 });
      const obs = await collectOpsObservations({
        gatewayUnit: 'hermes-gateway.service',
        outboxUnit: 'libetech-ai-os-outbox',
        remindersUnit: 'libetech-ai-os-reminders',
        expectedPluginVersion: '0.3.6',
        expectedProfiles: 20,
        remindersExpected: 'disabled',
        gatewayStatusFile: gwFile,
        pluginRuntimeFile: plFile,
        outboxStatusFile: obFile,
        backupDir: bkDir,
      }, { now: () => now, hostname: () => 'd1-ai1', readSystemdUnit: mockUnits });

      const ev = evaluateOpsStatus(toRows(obs as ReturnType<typeof healthyBundle>, now.toISOString()), new Date(now.getTime() + 10_000));
      expect(ev.isGreen, `reported ${reported}/${reported} with config 20`).toBe(false);
      expect(ev.gateway.effectiveStatus).toBe('warn');
      expect(ev.gateway.expectedProfiles).toBe(20);
      expect(ev.gateway.connectedProfiles).toBe(reported);
      expect(ev.overallStatus).toBe('warn');
    }
  });

  test('B4: missing runtime observedAt (mtime only), outbox null exit/dead/uncertain, and reminders LoadState=not-found NEVER turn green', async () => {
    const { collectOpsObservations } = await import('../src/server/ops-observer');
    const { evaluateOpsStatus } = await import('../src/server/ops-status');

    const now = new Date('2026-12-03T03:00:00.000Z');
    const gwNoTs = path.join(tmpDir, 'b4-gw-nots.json');
    const plNoTs = path.join(tmpDir, 'b4-pl-nots.json');
    await writeFile(gwNoTs, JSON.stringify({ connectedProfiles: 20, expectedProfiles: 20 }), { mode: 0o600 });
    await writeFile(plNoTs, JSON.stringify({
      profiles: [{ profile: 'libetech', loadedVersion: '0.3.6', diskVersion: '0.3.6', verificationMethod: 'runtime_probe' }],
    }), { mode: 0o600 });

    const obsNoTs = await collectOpsObservations({
      gatewayUnit: 'hermes-gateway.service',
      outboxUnit: 'libetech-ai-os-outbox',
      remindersUnit: 'libetech-ai-os-reminders',
      expectedPluginVersion: '0.3.6',
      expectedProfiles: 20,
      gatewayStatusFile: gwNoTs,
      pluginRuntimeFile: plNoTs,
    }, {
      now: () => now,
      hostname: () => 'd1-ai1',
      readSystemdUnit: async (unit: string) => {
        if (unit === 'hermes-gateway.service') return { loadState: 'loaded', activeState: 'active', subState: 'running', unitFileState: 'enabled', result: 'success', execMainStatus: 0, execMainExitTimestampUs: null };
        if (unit === 'libetech-ai-os-outbox.timer') return { loadState: 'loaded', activeState: 'active', subState: 'waiting', unitFileState: 'enabled', result: 'success', execMainStatus: null, execMainExitTimestampUs: null };
        if (unit === 'libetech-ai-os-outbox.service') return { loadState: 'loaded', activeState: 'inactive', subState: 'dead', unitFileState: 'static', result: 'success', execMainStatus: null, execMainExitTimestampUs: String(now.getTime() * 1000) };
        if (unit === 'libetech-ai-os-reminders.timer') return { loadState: 'not-found', activeState: 'inactive', subState: 'dead', unitFileState: '', result: 'success', execMainStatus: null, execMainExitTimestampUs: null };
        if (unit === 'libetech-ai-os-reminders.service') return { loadState: 'not-found', activeState: 'inactive', subState: 'dead', unitFileState: '', result: 'success', execMainStatus: null, execMainExitTimestampUs: null };
        return null;
      },
    });

    const ev = evaluateOpsStatus(toRows(obsNoTs as ReturnType<typeof healthyBundle>, now.toISOString()), new Date(now.getTime() + 10_000));
    expect(ev.isGreen).toBe(false);
    expect(ev.gateway.effectiveStatus).toBe('unmeasured');
    expect(ev.gateway.evidenceObservedAt).toBeNull();
    expect(ev.plugins.effectiveStatus).toBe('unmeasured');
    expect(ev.plugins.profiles[0].evidenceObservedAt).toBeNull();
    expect(ev.outbox.effectiveStatus).toBe('unmeasured');
    expect(ev.reminders.effectiveStatus).toBe('unmeasured');
    expect(ev.reminders.effectiveStatus).not.toBe('disabled');
    expect(ev.reminders.label).not.toContain('tắt chủ đích');

    // Outbox with fresh lastRunAt + lastExitCode=null -> NOT green
    const obNullExit = evaluateOpsStatus(toRows(healthyBundle(now.toISOString(), { outboxExitCode: null }), now.toISOString()), new Date(now.getTime() + 10_000));
    expect(obNullExit.isGreen).toBe(false);
    expect(obNullExit.outbox.effectiveStatus).toBe('unmeasured');

    // Outbox with fresh lastRunAt + lastExitCode=0 + deadCount=null or uncertainCount=null -> NOT green
    const obNullDead = evaluateOpsStatus(
      toRows(healthyBundle(now.toISOString()).map(o => o.kind === 'outbox' ? { ...o, payload: { ...o.payload, deadCount: null } } : o), now.toISOString()),
      new Date(now.getTime() + 10_000),
    );
    expect(obNullDead.isGreen).toBe(false);
    expect(obNullDead.outbox.effectiveStatus).toBe('unmeasured');

    const obNullUncertain = evaluateOpsStatus(
      toRows(healthyBundle(now.toISOString()).map(o => o.kind === 'outbox' ? { ...o, payload: { ...o.payload, uncertainCount: null } } : o), now.toISOString()),
      new Date(now.getTime() + 10_000),
    );
    expect(obNullUncertain.isGreen).toBe(false);
    expect(obNullUncertain.outbox.effectiveStatus).toBe('unmeasured');
  });

  test('B5: backup archive with 0 bytes or mismatched SHA-256 sidecar NEVER turns green', async () => {
    const { collectOpsObservations } = await import('../src/server/ops-observer');
    const { evaluateOpsStatus } = await import('../src/server/ops-status');

    const now = new Date('2026-12-03T03:00:00.000Z');
    const gwFile = path.join(tmpDir, 'b5-gw.json');
    const plFile = path.join(tmpDir, 'b5-pl.json');
    const obFile = path.join(tmpDir, 'b5-ob.json');
    await writeFile(gwFile, JSON.stringify({ connectedProfiles: 20, expectedProfiles: 20, observedAt: now.toISOString() }), { mode: 0o600 });
    await writeFile(plFile, JSON.stringify({ observedAt: now.toISOString(), profiles: [{ profile: 'libetech', loadedVersion: '0.3.6', diskVersion: '0.3.6', verificationMethod: 'runtime_probe' }] }), { mode: 0o600 });
    await writeFile(obFile, JSON.stringify({ observedAt: now.toISOString(), pendingCount: 0, uncertainCount: 0, deadCount: 0 }), { mode: 0o600 });

    const mockUnits = async (unit: string) => {
      if (unit === 'hermes-gateway.service') return { loadState: 'loaded', activeState: 'active', subState: 'running', unitFileState: 'enabled', result: 'success', execMainStatus: 0, execMainExitTimestampUs: null };
      if (unit === 'libetech-ai-os-outbox.timer') return { loadState: 'loaded', activeState: 'active', subState: 'waiting', unitFileState: 'enabled', result: 'success', execMainStatus: null, execMainExitTimestampUs: null };
      if (unit === 'libetech-ai-os-outbox.service') return { loadState: 'loaded', activeState: 'inactive', subState: 'dead', unitFileState: 'static', result: 'success', execMainStatus: 0, execMainExitTimestampUs: String(now.getTime() * 1000) };
      if (unit === 'libetech-ai-os-reminders.timer') return { loadState: 'loaded', activeState: 'inactive', subState: 'dead', unitFileState: 'disabled', result: 'success', execMainStatus: null, execMainExitTimestampUs: null };
      if (unit === 'libetech-ai-os-reminders.service') return { loadState: 'loaded', activeState: 'inactive', subState: 'dead', unitFileState: 'static', result: 'success', execMainStatus: null, execMainExitTimestampUs: null };
      return null;
    };

    // Case 5a: 0-byte archive with SHA-256 of empty bytes
    const bkZeroDir = path.join(tmpDir, 'b5-zero');
    await mkdir(bkZeroDir, { recursive: true });
    const zeroDump = path.join(bkZeroDir, 'libetech-zero.dump');
    await writeFile(zeroDump, Buffer.alloc(0), { mode: 0o600 });
    await utimes(zeroDump, now, now);
    const emptySha = createHash('sha256').update(Buffer.alloc(0)).digest('hex');
    await writeFile(zeroDump + '.sha256', `${emptySha}  libetech-zero.dump\n`, { mode: 0o600 });

    const obsZero = await collectOpsObservations({
      gatewayUnit: 'hermes-gateway.service', outboxUnit: 'libetech-ai-os-outbox', remindersUnit: 'libetech-ai-os-reminders',
      expectedPluginVersion: '0.3.6', expectedProfiles: 20, remindersExpected: 'disabled', gatewayStatusFile: gwFile, pluginRuntimeFile: plFile, outboxStatusFile: obFile, backupDir: bkZeroDir,
    }, { now: () => now, hostname: () => 'd1-ai1', readSystemdUnit: mockUnits });
    const evZero = evaluateOpsStatus(toRows(obsZero as ReturnType<typeof healthyBundle>, now.toISOString()), new Date(now.getTime() + 10_000));
    expect(evZero.isGreen).toBe(false);
    expect(evZero.backup.effectiveStatus).not.toBe('ok');

    // Case 5b: 4096-byte archive with mismatched .sha256 sidecar
    const bkBadShaDir = path.join(tmpDir, 'b5-badsha');
    await mkdir(bkBadShaDir, { recursive: true });
    const badDump = path.join(bkBadShaDir, 'libetech-badsha.dump');
    await writeFile(badDump, Buffer.alloc(4096, 9), { mode: 0o600 });
    await utimes(badDump, now, now);
    await writeFile(badDump + '.sha256', `${'f'.repeat(64)}  libetech-badsha.dump\n`, { mode: 0o600 });

    const obsBadSha = await collectOpsObservations({
      gatewayUnit: 'hermes-gateway.service', outboxUnit: 'libetech-ai-os-outbox', remindersUnit: 'libetech-ai-os-reminders',
      expectedPluginVersion: '0.3.6', expectedProfiles: 20, remindersExpected: 'disabled', gatewayStatusFile: gwFile, pluginRuntimeFile: plFile, outboxStatusFile: obFile, backupDir: bkBadShaDir,
    }, { now: () => now, hostname: () => 'd1-ai1', readSystemdUnit: mockUnits });
    const evBadSha = evaluateOpsStatus(toRows(obsBadSha as ReturnType<typeof healthyBundle>, now.toISOString()), new Date(now.getTime() + 10_000));
    expect(evBadSha.isGreen).toBe(false);
    expect(evBadSha.backup.effectiveStatus).not.toBe('ok');

    // Control 5c: 4096-byte archive with matching real SHA-256 -> GREEN
    const bkGoodDir = path.join(tmpDir, 'b5-good');
    await mkdir(bkGoodDir, { recursive: true });
    const goodBytes = Buffer.alloc(4096, 5);
    const goodSha = createHash('sha256').update(goodBytes).digest('hex');
    const goodDump = path.join(bkGoodDir, 'libetech-good.dump');
    await writeFile(goodDump, goodBytes, { mode: 0o600 });
    await utimes(goodDump, now, now);
    await writeFile(goodDump + '.sha256', `${goodSha}  libetech-good.dump\n`, { mode: 0o600 });

    const obsGood = await collectOpsObservations({
      gatewayUnit: 'hermes-gateway.service', outboxUnit: 'libetech-ai-os-outbox', remindersUnit: 'libetech-ai-os-reminders',
      expectedPluginVersion: '0.3.6', expectedProfiles: 20, remindersExpected: 'disabled', gatewayStatusFile: gwFile, pluginRuntimeFile: plFile, outboxStatusFile: obFile, backupDir: bkGoodDir,
    }, { now: () => now, hostname: () => 'd1-ai1', readSystemdUnit: mockUnits });
    const evGood = evaluateOpsStatus(toRows(obsGood as ReturnType<typeof healthyBundle>, now.toISOString()), new Date(now.getTime() + 10_000));
    expect(evGood.isGreen).toBe(true);
    expect(evGood.backup.effectiveStatus).toBe('ok');
  });

  test('B7: expectedPluginVersion has no hardcoded 0.3.6 default and omitting it marks plugin unmeasured', async () => {
    const scriptSrc = await readFile(path.join(process.cwd(), 'scripts/observe-ops.ts'), 'utf8');
    expect(scriptSrc).not.toContain("'0.3.6'");
    expect(scriptSrc).not.toContain('"0.3.6"');

    const { collectOpsObservations } = await import('../src/server/ops-observer');
    const { evaluateOpsStatus } = await import('../src/server/ops-status');
    const now = new Date('2026-12-03T03:00:00.000Z');
    const plFile = path.join(tmpDir, 'b7-pl.json');
    await writeFile(plFile, JSON.stringify({
      observedAt: now.toISOString(),
      profiles: [{ profile: 'libetech', loadedVersion: '0.3.6', diskVersion: '0.3.6', verificationMethod: 'runtime_probe' }],
    }), { mode: 0o600 });

    const obs = await collectOpsObservations({
      gatewayUnit: 'hermes-gateway.service',
      outboxUnit: 'libetech-ai-os-outbox',
      remindersUnit: 'libetech-ai-os-reminders',
      expectedPluginVersion: undefined as unknown as string,
      expectedProfiles: 20,
      pluginRuntimeFile: plFile,
    }, { now: () => now, hostname: () => 'd1-ai1', readSystemdUnit: async () => null });

    const ev = evaluateOpsStatus(toRows(obs as ReturnType<typeof healthyBundle>, now.toISOString()), new Date(now.getTime() + 10_000));
    expect(ev.isGreen).toBe(false);
    expect(ev.plugins.effectiveStatus).toBe('unmeasured');
    expect(ev.plugins.profiles[0].expectedVersion).toBeNull();
  });

  describe.skipIf(!native)('B8: rollback 033 refuses non-BYPASSRLS table owner when ops.observations holds rows', () => {
    test('B8: NOSUPERUSER NOBYPASSRLS owner running rollback/033_ops_observations.sql is refused and table + rows survive intact', async () => {
      const { writeOpsObservations } = await import('../src/server/ops-observer');
      const nowIso = new Date().toISOString();
      const batch = healthyBundle(nowIso).slice(0, 2);
      await writeOpsObservations(h.operator, ids.tenant, batch);

      const ownerRole = 'v2_r2_owner_' + randomUUID().slice(0, 8);
      const pw = 'Pw_' + randomUUID().replace(/-/g, '');
      const currentSuper = (await h.operator.query<{ u: string }>('SELECT current_user AS u')).rows[0].u;
      const u = new URL(process.env.SLICE1_TEST_DATABASE_URL!);
      u.username = ownerRole;
      u.password = pw;

      await h.operator.query(`CREATE ROLE ${ownerRole} LOGIN NOSUPERUSER NOBYPASSRLS PASSWORD '${pw}'`);
      await h.operator.query(`ALTER SCHEMA ops OWNER TO ${ownerRole}`);
      await h.operator.query(`ALTER TABLE ops.observations OWNER TO ${ownerRole}`);
      await h.operator.query(`GRANT SELECT, DELETE ON public.schema_migrations TO ${ownerRole}`);

      const ownerDb = pooledDatabase(u.toString());
      let later:string[]=[];
      try {
        // Otherwise the later-version guard short-circuits the RLS test.
        later=await takeOffAbove(h,34);
        await h.exec(await sqlFile('rollback/034_pm_digest.sql'));
        const rbSql = await sqlFile('rollback/033_ops_observations.sql');
        await expect(ownerDb.query(rbSql)).rejects.toThrow(/row-level security|history|rows/i);
        // Table and both rows MUST remain completely intact!
        expect((await h.operator.query<{ r: string | null }>("SELECT to_regclass('ops.observations')::text AS r")).rows[0].r).toBe('ops.observations');
        expect((await h.operator.query<{ n: number }>('SELECT count(*)::int AS n FROM ops.observations')).rows[0].n).toBe(2);
      } finally {
        await ownerDb.close();
        const tableExists = (await h.operator.query<{ r: string | null }>("SELECT to_regclass('ops.observations')::text AS r")).rows[0].r !== null;
        if (tableExists) {
          await h.operator.query(`ALTER TABLE ops.observations OWNER TO "${currentSuper}"`);
          await h.operator.query(`ALTER SCHEMA ops OWNER TO "${currentSuper}"`);
        }
        await h.operator.query(`REVOKE SELECT, DELETE ON public.schema_migrations FROM ${ownerRole}`).catch(() => {});
        await h.operator.query(`DROP ROLE ${ownerRole}`).catch(() => {});
        if (!tableExists) {
          await h.exec(await sqlFile('033_ops_observations.sql'));
        }
        await h.exec(await sqlFile('034_pm_digest.sql'));
        await putBack(h,later);
      }
    });
  });
});

describe('V2 Round 3: F1, F2, F4, F5 final hardening', () => {
  let tmpDir: string;
  let h: Harness;

  beforeAll(async () => {
    tmpDir = await mkdtemp(path.join(tmpdir(), 'v2-r3-'));
    h = await openHarness();
  });

  afterAll(async () => {
    try {
      // G1 writes synthetic observations. The next suite can test rollback 033 before its own reset.
      if (h.native) await h.reset();
    } finally {
      await h.close();
      await rm(tmpDir, { recursive: true, force: true });
    }
  });

  beforeEach(async () => {
    await h.reset();
    if (!h.native && (await h.operator.query<{ t: string | null }>("SELECT to_regclass('ops.observations')::text AS t")).rows[0]?.t) {
      await h.operator.query('TRUNCATE ops.observations');
    }
  });

  const toRows = (
    obs: {
      runId: string;
      observedAt: string;
      collectorHost: string;
      collectorVersion: string;
      kind: 'gateway' | 'plugin_runtime' | 'outbox' | 'reminders' | 'backup';
      targetKey: string;
      status: 'ok' | 'warn' | 'error' | 'disabled' | 'unmeasured';
      summary: string;
      payload: Record<string, unknown>;
    }[],
    createdAtIso?: string,
  ) =>
    obs.map(o => ({
      id: randomUUID(),
      observed_at: o.observedAt,
      created_at: createdAtIso ?? o.observedAt,
      collector_host: o.collectorHost,
      collector_version: o.collectorVersion,
      run_id: o.runId,
      kind: o.kind,
      target_key: o.targetKey,
      status: o.status,
      summary: o.summary,
      payload: o.payload,
    }));

  const makeMockUnits = (
    now: Date,
    remMode:
      | 'not-found'
      | 'disabled'
      | 'enabled-ok'
      | 'enabled-stale'
      | 'enabled-exit1'
      | 'enabled-exit-null'
      | 'enabled-no-run'
      | 'enabled-svc-not-found',
  ) => async (unit: string) => {
    if (unit === 'hermes-gateway.service') {
      return { loadState: 'loaded', activeState: 'active', subState: 'running', unitFileState: 'enabled', result: 'success', execMainStatus: 0, execMainExitTimestampUs: null };
    }
    if (unit === 'libetech-ai-os-outbox.timer') {
      return { loadState: 'loaded', activeState: 'active', subState: 'waiting', unitFileState: 'enabled', result: 'success', execMainStatus: null, execMainExitTimestampUs: null };
    }
    if (unit === 'libetech-ai-os-outbox.service') {
      return { loadState: 'loaded', activeState: 'inactive', subState: 'dead', unitFileState: 'static', result: 'success', execMainStatus: 0, execMainExitTimestampUs: String((now.getTime() - 30_000) * 1000) };
    }
    if (remMode === 'not-found') {
      return { loadState: 'not-found', activeState: 'inactive', subState: 'dead', unitFileState: '', result: 'success', execMainStatus: null, execMainExitTimestampUs: null };
    }
    if (remMode === 'disabled') {
      if (unit.endsWith('.timer')) return { loadState: 'loaded', activeState: 'inactive', subState: 'dead', unitFileState: 'disabled', result: 'success', execMainStatus: null, execMainExitTimestampUs: null };
      return { loadState: 'loaded', activeState: 'inactive', subState: 'dead', unitFileState: 'static', result: 'success', execMainStatus: null, execMainExitTimestampUs: null };
    }
    if (unit.endsWith('.timer')) {
      return { loadState: 'loaded', activeState: 'active', subState: 'waiting', unitFileState: 'enabled', result: 'success', execMainStatus: null, execMainExitTimestampUs: null };
    }
    if (remMode === 'enabled-svc-not-found') {
      return { loadState: 'not-found', activeState: 'inactive', subState: 'dead', unitFileState: '', result: 'success', execMainStatus: null, execMainExitTimestampUs: null };
    }
    if (remMode === 'enabled-stale') {
      return { loadState: 'loaded', activeState: 'inactive', subState: 'dead', unitFileState: 'static', result: 'success', execMainStatus: 0, execMainExitTimestampUs: String((now.getTime() - 45 * 60 * 1000) * 1000) };
    }
    if (remMode === 'enabled-exit1') {
      return { loadState: 'loaded', activeState: 'failed', subState: 'failed', unitFileState: 'static', result: 'exit-code', execMainStatus: 1, execMainExitTimestampUs: String((now.getTime() - 60_000) * 1000) };
    }
    if (remMode === 'enabled-exit-null') {
      return { loadState: 'loaded', activeState: 'inactive', subState: 'dead', unitFileState: 'static', result: 'success', execMainStatus: null, execMainExitTimestampUs: String((now.getTime() - 60_000) * 1000) };
    }
    if (remMode === 'enabled-no-run') {
      return { loadState: 'loaded', activeState: 'inactive', subState: 'dead', unitFileState: 'static', result: 'success', execMainStatus: null, execMainExitTimestampUs: null };
    }
    return { loadState: 'loaded', activeState: 'inactive', subState: 'dead', unitFileState: 'static', result: 'success', execMainStatus: 0, execMainExitTimestampUs: String((now.getTime() - 60_000) * 1000) };
  };

  async function writeFixtureFiles(prefix: string, now: Date, archiveBytes = Buffer.alloc(4096, 7)) {
    const dir = path.join(tmpDir, prefix);
    const bkDir = path.join(dir, 'backups');
    await mkdir(bkDir, { recursive: true });
    const gwFile = path.join(dir, 'gw.json');
    const plFile = path.join(dir, 'pl.json');
    const obFile = path.join(dir, 'ob.json');
    const bkFile = path.join(bkDir, 'libetech-20261203.dump');
    const rcFile = path.join(dir, 'receipt.json');
    const at = now.toISOString();
    const sha = createHash('sha256').update(archiveBytes).digest('hex');

    await writeFile(gwFile, JSON.stringify({ connectedProfiles: 20, expectedProfiles: 20, observedAt: at }), { mode: 0o600 });
    await writeFile(plFile, JSON.stringify({
      observedAt: at,
      profiles: [{ profile: 'libetech', loadedVersion: '0.3.6', diskVersion: '0.3.6', verificationMethod: 'runtime_probe' }],
    }), { mode: 0o600 });
    await writeFile(obFile, JSON.stringify({ observedAt: at, pendingCount: 0, uncertainCount: 0, deadCount: 0 }), { mode: 0o600 });
    await writeFile(bkFile, archiveBytes, { mode: 0o600 });
    await utimes(bkFile, now, now);
    await writeFile(bkFile + '.sha256', `${sha}  libetech-20261203.dump\n`, { mode: 0o600 });
    await writeFile(rcFile, JSON.stringify({
      verifiedAt: at,
      archiveName: 'libetech-20261203.dump',
      archiveSha256: sha,
      passed: true,
      matchedTables: 38,
    }), { mode: 0o600 });
    return { dir, bkDir, gwFile, plFile, obFile, bkFile, rcFile, sha };
  }

  test('F1: outbox status file with stale observedAt (60m old) and zero dead/uncertain counts reports «chưa đo», NEVER green', async () => {
    const { collectOpsObservations } = await import('../src/server/ops-observer');
    const { evaluateOpsStatus } = await import('../src/server/ops-status');

    const now = new Date('2026-12-03T06:00:00.000Z');
    const fx = await writeFixtureFiles('f1', now);

    // Control: fresh observedAt -> GREEN
    const freshObs = await collectOpsObservations({
      gatewayUnit: 'hermes-gateway.service',
      outboxUnit: 'libetech-ai-os-outbox',
      remindersUnit: 'libetech-ai-os-reminders',
      expectedPluginVersion: '0.3.6',
      expectedProfiles: 20,
      remindersExpected: 'disabled',
      gatewayStatusFile: fx.gwFile,
      pluginRuntimeFile: fx.plFile,
      outboxStatusFile: fx.obFile,
      backupDir: fx.bkDir,
    }, { now: () => now, hostname: () => 'd1-ai1', readSystemdUnit: makeMockUnits(now, 'disabled') });
    const freshEv = evaluateOpsStatus(toRows(freshObs, now.toISOString()), new Date(now.getTime() + 10_000));
    expect(freshEv.isGreen).toBe(true);
    expect(freshEv.outbox.effectiveStatus).toBe('ok');
    expect(freshEv.outbox.evidenceObservedAt).toBe(now.toISOString());

    // F1: outbox observedAt 60 minutes old, counts still 0 -> collector & evaluator both «chưa đo», NOT green
    const oldAt = new Date(now.getTime() - 60 * 60 * 1000).toISOString();
    await writeFile(fx.obFile, JSON.stringify({ observedAt: oldAt, pendingCount: 0, uncertainCount: 0, deadCount: 0 }), { mode: 0o600 });
    const staleObs = await collectOpsObservations({
      gatewayUnit: 'hermes-gateway.service',
      outboxUnit: 'libetech-ai-os-outbox',
      remindersUnit: 'libetech-ai-os-reminders',
      expectedPluginVersion: '0.3.6',
      expectedProfiles: 20,
      remindersExpected: 'disabled',
      gatewayStatusFile: fx.gwFile,
      pluginRuntimeFile: fx.plFile,
      outboxStatusFile: fx.obFile,
      backupDir: fx.bkDir,
    }, { now: () => now, hostname: () => 'd1-ai1', readSystemdUnit: makeMockUnits(now, 'disabled') });
    expect(staleObs.find(o => o.kind === 'outbox')?.status).toBe('unmeasured');
    const staleEv = evaluateOpsStatus(toRows(staleObs, now.toISOString()), new Date(now.getTime() + 10_000));
    expect(staleEv.isGreen).toBe(false);
    expect(staleEv.overallStatus).toBe('unmeasured');
    expect(staleEv.outbox.effectiveStatus).toBe('unmeasured');
    expect(staleEv.outbox.label).toContain('chưa đo');

    // Evaluator-side guard: even if row status='ok', stale evidenceObservedAt is downgraded to «chưa đo»
    const directEv = evaluateOpsStatus(
      toRows(healthyBundle(now.toISOString(), { outboxEvidenceAt: oldAt }), now.toISOString()),
      new Date(now.getTime() + 10_000),
    );
    expect(directEv.isGreen).toBe(false);
    expect(directEv.outbox.effectiveStatus).toBe('unmeasured');
  });

  test('F2: backup archive over hash cap reports «chưa đo» even with matching .sha256 + receipt and mutated content; raising cap hashes and detects integrity', async () => {
    const { buildOpsCollectorConfigFromEnv, collectOpsObservations } = await import('../src/server/ops-observer');
    const { evaluateOpsStatus } = await import('../src/server/ops-status');

    const now = new Date('2026-12-03T06:00:00.000Z');
    const origBytes = Buffer.alloc(4096, 7);
    const fx = await writeFixtureFiles('f2', now, origBytes);

    // Mutate bytes inside archive AFTER .sha256 and receipt were written
    const fh = await open(fx.bkFile, 'r+');
    try {
      await fh.write(Buffer.from('changed'), 0, 7, 128);
    } finally {
      await fh.close();
    }
    await utimes(fx.bkFile, now, now);

    // Over cap (cap=1024 < 4096) with matching .sha256 + receipt -> MUST be unmeasured, NEVER green!
    const overCapObs = await collectOpsObservations({
      gatewayUnit: 'hermes-gateway.service',
      outboxUnit: 'libetech-ai-os-outbox',
      remindersUnit: 'libetech-ai-os-reminders',
      expectedPluginVersion: '0.3.6',
      expectedProfiles: 20,
      remindersExpected: 'disabled',
      gatewayStatusFile: fx.gwFile,
      pluginRuntimeFile: fx.plFile,
      outboxStatusFile: fx.obFile,
      backupDir: fx.bkDir,
      backupVerifyReceiptFile: fx.rcFile,
      maxBackupHashBytes: 1024,
    }, { now: () => now, hostname: () => 'd1-ai1', readSystemdUnit: makeMockUnits(now, 'disabled') });
    expect(overCapObs.find(o => o.kind === 'backup')?.status).toBe('unmeasured');
    const overCapEv = evaluateOpsStatus(toRows(overCapObs, now.toISOString()), new Date(now.getTime() + 10_000));
    expect(overCapEv.isGreen).toBe(false);
    expect(overCapEv.backup.effectiveStatus).toBe('unmeasured');
    expect(overCapEv.backup.shaVerified).toBeNull();

    // Operator raises cap via collector env config (OPS_BACKUP_MAX_HASH_BYTES=8192):
    // mutated archive is now hashed and caught as warn (NOT green)!
    const raisedCfg = buildOpsCollectorConfigFromEnv({
      OPS_EXPECTED_PLUGIN_VERSION: '0.3.6',
      OPS_EXPECTED_PROFILES: '20',
      OPS_REMINDERS_EXPECTED: 'disabled',
      OPS_GATEWAY_STATUS_FILE: fx.gwFile,
      OPS_PLUGIN_RUNTIME_FILE: fx.plFile,
      OPS_OUTBOX_STATUS_FILE: fx.obFile,
      OPS_BACKUP_DIR: fx.bkDir,
      OPS_BACKUP_VERIFY_RECEIPT: fx.rcFile,
      OPS_BACKUP_MAX_HASH_BYTES: '8192',
    });
    expect(raisedCfg.maxBackupHashBytes).toBe(8192);
    const mutatedHashedObs = await collectOpsObservations(raisedCfg, {
      now: () => now,
      hostname: () => 'd1-ai1',
      readSystemdUnit: makeMockUnits(now, 'disabled'),
    });
    const mutatedHashedEv = evaluateOpsStatus(toRows(mutatedHashedObs, now.toISOString()), new Date(now.getTime() + 10_000));
    expect(mutatedHashedEv.isGreen).toBe(false);
    expect(mutatedHashedEv.backup.effectiveStatus).toBe('warn');

    // Restore original intact bytes -> with raised cap, collector hashes current contents and turns GREEN
    await writeFile(fx.bkFile, origBytes, { mode: 0o600 });
    await utimes(fx.bkFile, now, now);
    const intactHashedObs = await collectOpsObservations(raisedCfg, {
      now: () => now,
      hostname: () => 'd1-ai1',
      readSystemdUnit: makeMockUnits(now, 'disabled'),
    });
    const intactHashedEv = evaluateOpsStatus(toRows(intactHashedObs, now.toISOString()), new Date(now.getTime() + 10_000));
    expect(intactHashedEv.isGreen).toBe(true);
    expect(intactHashedEv.backup.effectiveStatus).toBe('ok');
    expect(intactHashedEv.backup.shaVerified).toBe(true);
  });

  test('F4: single source of expectations in collector config — web OPS_EXPECTED_PROFILES=5 is ignored on 20/20 run; omitted collector expectation reports «chưa đo»', async () => {
    const { buildOpsCollectorConfigFromEnv, collectOpsObservations, writeOpsObservations } = await import('../src/server/ops-observer');
    const { DEFAULT_OPS_THRESHOLDS, evaluateOpsStatus, OpsStatusService, readOpsExpectationsFromEnv } = await import('../src/server/ops-status');

    // scripts/observe-ops.ts must NOT hardcode '20' fallback
    const scriptSrc = await readFile(path.join(process.cwd(), 'scripts/observe-ops.ts'), 'utf8');
    expect(scriptSrc).not.toContain("?? '20'");
    expect(scriptSrc).not.toContain('?? "20"');
    expect(buildOpsCollectorConfigFromEnv({}).expectedProfiles).toBeNull();
    expect(buildOpsCollectorConfigFromEnv({}).expectedPluginVersion).toBeNull();
    expect(buildOpsCollectorConfigFromEnv({}).remindersExpected).toBeNull();

    const dbNowMs = Date.parse((await h.operator.query<{ n: string }>('SELECT now()::text AS n')).rows[0].n);
    const now = new Date(dbNowMs);
    const fx = await writeFixtureFiles('f4', now);

    // Real 20/20 collector run
    const obs20 = await collectOpsObservations({
      gatewayUnit: 'hermes-gateway.service',
      outboxUnit: 'libetech-ai-os-outbox',
      remindersUnit: 'libetech-ai-os-reminders',
      expectedPluginVersion: '0.3.6',
      expectedProfiles: 20,
      remindersExpected: 'disabled',
      gatewayStatusFile: fx.gwFile,
      pluginRuntimeFile: fx.plFile,
      outboxStatusFile: fx.obFile,
      backupDir: fx.bkDir,
    }, { now: () => now, hostname: () => 'd1-ai1', readSystemdUnit: makeMockUnits(now, 'not-found') });

    const prevExpectedProfiles = process.env.OPS_EXPECTED_PROFILES;
    const prevExpectedPlugin = process.env.OPS_EXPECTED_PLUGIN_VERSION;
    process.env.OPS_EXPECTED_PROFILES = '5';
    process.env.OPS_EXPECTED_PLUGIN_VERSION = '9.9.9';
    try {
      // Pure evaluator with readOpsExpectationsFromEnv(): web env MUST be ignored -> GREEN
      const ev = evaluateOpsStatus(toRows(obs20, now.toISOString()), new Date(dbNowMs + 5_000), DEFAULT_OPS_THRESHOLDS, readOpsExpectationsFromEnv());
      expect(ev.overallStatus).toBe('ok');
      expect(ev.isGreen).toBe(true);
      expect(ev.gateway.expectedProfiles).toBe(20);

      // End-to-end DB OpsStatusService.snapshot(): web env MUST be ignored -> GREEN
      await writeOpsObservations(h.operator, ids.tenant, obs20);
      const snap = await new OpsStatusService(h.db).snapshot(adminPrincipal, { now: new Date(dbNowMs + 5_000) });
      expect(snap.overallStatus).toBe('ok');
      expect(snap.isGreen).toBe(true);
      expect(snap.gateway.expectedProfiles).toBe(20);
    } finally {
      if (prevExpectedProfiles === undefined) delete process.env.OPS_EXPECTED_PROFILES;
      else process.env.OPS_EXPECTED_PROFILES = prevExpectedProfiles;
      if (prevExpectedPlugin === undefined) delete process.env.OPS_EXPECTED_PLUGIN_VERSION;
      else process.env.OPS_EXPECTED_PLUGIN_VERSION = prevExpectedPlugin;
    }

    // Collector omitting expectedProfiles (even when gateway-status.json claims 20/20) -> «chưa đo», NEVER green
    const obsNoExp = await collectOpsObservations({
      gatewayUnit: 'hermes-gateway.service',
      outboxUnit: 'libetech-ai-os-outbox',
      remindersUnit: 'libetech-ai-os-reminders',
      expectedPluginVersion: '0.3.6',
      expectedProfiles: null,
      remindersExpected: 'disabled',
      gatewayStatusFile: fx.gwFile,
      pluginRuntimeFile: fx.plFile,
      outboxStatusFile: fx.obFile,
      backupDir: fx.bkDir,
    }, { now: () => now, hostname: () => 'd1-ai1', readSystemdUnit: makeMockUnits(now, 'not-found') });
    const evNoExp = evaluateOpsStatus(toRows(obsNoExp, now.toISOString()), new Date(dbNowMs + 5_000));
    expect(evNoExp.isGreen).toBe(false);
    expect(evNoExp.overallStatus).toBe('unmeasured');
    expect(evNoExp.gateway.effectiveStatus).toBe('unmeasured');
    expect(evNoExp.gateway.expectedProfiles).toBeNull();
  });

  test('F5: OPS_REMINDERS_EXPECTED=disabled|enabled|unset behaves strictly per operator expectation, and healthy run with disabled+not-found is green on DB/PG16', async () => {
    const { buildOpsCollectorConfigFromEnv, collectOpsObservations, writeOpsObservations } = await import('../src/server/ops-observer');
    const { evaluateOpsStatus, OpsStatusService } = await import('../src/server/ops-status');

    const dbNowMs = Date.parse((await h.operator.query<{ n: string }>('SELECT now()::text AS n')).rows[0].n);
    const now = new Date(dbNowMs);
    const fx = await writeFixtureFiles('f5', now);

    const run = async (
      remindersExpected: 'disabled' | 'enabled' | null | undefined,
      remMode: Parameters<typeof makeMockUnits>[1],
    ) => {
      const obs = await collectOpsObservations({
        gatewayUnit: 'hermes-gateway.service',
        outboxUnit: 'libetech-ai-os-outbox',
        remindersUnit: 'libetech-ai-os-reminders',
        expectedPluginVersion: '0.3.6',
        expectedProfiles: 20,
        remindersExpected,
        gatewayStatusFile: fx.gwFile,
        pluginRuntimeFile: fx.plFile,
        outboxStatusFile: fx.obFile,
        backupDir: fx.bkDir,
      }, { now: () => now, hostname: () => 'd1-ai1', readSystemdUnit: makeMockUnits(now, remMode) });
      return {
        obs,
        ev: evaluateOpsStatus(toRows(obs, now.toISOString()), new Date(dbNowMs + 5_000)),
      };
    };

    // Case 1: disabled + LoadState=not-found (real d1-ai1 state) -> «Đang tắt (đúng cấu hình)», GREEN
    const dNotFound = await run('disabled', 'not-found');
    expect(dNotFound.ev.reminders.effectiveStatus).toBe('disabled');
    expect(dNotFound.ev.reminders.label).toBe('Đang tắt (đúng cấu hình)');
    expect(dNotFound.ev.overallStatus).toBe('ok');
    expect(dNotFound.ev.isGreen).toBe(true);

    // Case 1b: disabled + installed timer disabled -> «Đang tắt (đúng cấu hình)», GREEN
    const dOff = await run('disabled', 'disabled');
    expect(dOff.ev.reminders.effectiveStatus).toBe('disabled');
    expect(dOff.ev.reminders.label).toBe('Đang tắt (đúng cấu hình)');
    expect(dOff.ev.overallStatus).toBe('ok');
    expect(dOff.ev.isGreen).toBe(true);

    // Case 1c: disabled + timer unexpectedly enabled -> WARN, NOT green
    const dOn = await run('disabled', 'enabled-ok');
    expect(dOn.ev.reminders.effectiveStatus).toBe('warn');
    expect(dOn.ev.overallStatus).toBe('warn');
    expect(dOn.ev.isGreen).toBe(false);

    // Case 2: enabled + unit installed + timer on + fresh run + exit 0 -> OK, GREEN
    const eOk = await run('enabled', 'enabled-ok');
    expect(eOk.ev.reminders.effectiveStatus).toBe('ok');
    expect(eOk.ev.overallStatus).toBe('ok');
    expect(eOk.ev.isGreen).toBe(true);

    // Case 2b: enabled missing ANY ONE condition -> NOT green
    for (const brokenMode of [
      'not-found',
      'enabled-svc-not-found',
      'disabled',
      'enabled-stale',
      'enabled-no-run',
      'enabled-exit1',
      'enabled-exit-null',
    ] as const) {
      const res = await run('enabled', brokenMode);
      expect(res.ev.isGreen, `enabled + ${brokenMode} must NOT be green`).toBe(false);
      expect(res.ev.reminders.effectiveStatus, `enabled + ${brokenMode} must not be ok`).not.toBe('ok');
    }

    // Case 3: OPS_REMINDERS_EXPECTED unset -> «chưa đo», NEVER green (regardless of unit state)
    for (const mode of ['not-found', 'disabled', 'enabled-ok'] as const) {
      const unset = await run(undefined, mode);
      expect(unset.ev.reminders.effectiveStatus, `unset + ${mode}`).toBe('unmeasured');
      expect(unset.ev.isGreen, `unset + ${mode}`).toBe(false);
    }

    // End-to-end DB/PG16 healthy run through buildOpsCollectorConfigFromEnv -> writeOpsObservations -> OpsStatusService.snapshot
    const envCfg = buildOpsCollectorConfigFromEnv({
      OPS_EXPECTED_PLUGIN_VERSION: '0.3.6',
      OPS_EXPECTED_PROFILES: '20',
      OPS_REMINDERS_EXPECTED: 'disabled',
      OPS_GATEWAY_STATUS_FILE: fx.gwFile,
      OPS_PLUGIN_RUNTIME_FILE: fx.plFile,
      OPS_OUTBOX_STATUS_FILE: fx.obFile,
      OPS_BACKUP_DIR: fx.bkDir,
    });
    const pgObs = await collectOpsObservations(envCfg, {
      now: () => now,
      hostname: () => 'd1-ai1',
      readSystemdUnit: makeMockUnits(now, 'not-found'),
    });
    await writeOpsObservations(h.operator, ids.tenant, pgObs);
    const pgSnap = await new OpsStatusService(h.db).snapshot(adminPrincipal, { now: new Date(dbNowMs + 5_000) });
    expect(pgSnap.overallStatus).toBe('ok');
    expect(pgSnap.isGreen).toBe(true);
    expect(pgSnap.gateway.effectiveStatus).toBe('ok');
    expect(pgSnap.plugins.effectiveStatus).toBe('ok');
    expect(pgSnap.outbox.effectiveStatus).toBe('ok');
    expect(pgSnap.reminders.effectiveStatus).toBe('disabled');
    expect(pgSnap.reminders.label).toBe('Đang tắt (đúng cấu hình)');
    expect(pgSnap.backup.effectiveStatus).toBe('ok');
    expect(pgSnap.backup.shaVerified).toBe(true);
  });

  // ---- GV-11 · Lát V3 «nguồn số đo» (N0–N4) ----

  function buildHermesGatewayState(opts: {
    pid: number;
    startTime?: number | string | null;
    gatewayState?: string;
    updatedAt: string;
    connectedCount?: number;
    includeDefaultBareTelegram?: boolean;
    extraUnservedTelegram?: boolean;
    extraUnknownKey?: boolean;
  }): Record<string, unknown> {
    const connectedCount = opts.connectedCount ?? 20;
    const includeDefaultBare = opts.includeDefaultBareTelegram ?? true;
    const servedProfiles = [
      'default',
      'libetech',
      ...Array.from({ length: 18 }, (_, i) => `p${String(i + 1).padStart(2, '0')}`),
    ];
    const platforms: Record<string, Record<string, unknown>> = {};
    servedProfiles.forEach((prof, idx) => {
      const key = prof === 'default' && includeDefaultBare ? 'telegram' : `${prof}:telegram`;
      platforms[key] = {
        state: idx < connectedCount ? 'connected' : 'retrying',
        error_code: idx < connectedCount ? null : 'NETWORK_ERROR',
        error_message: null,
        needs_attention: idx >= connectedCount,
        retrying_since: idx >= connectedCount ? opts.updatedAt : null,
        updated_at: opts.updatedAt,
        writer_pid: opts.pid,
        writer_start_time: typeof opts.startTime === 'number' ? opts.startTime : null,
      };
    });
    if (opts.extraUnservedTelegram) {
      platforms['unserved_rogue:telegram'] = {
        state: 'connected',
        needs_attention: false,
        updated_at: opts.updatedAt,
        writer_pid: opts.pid,
      };
    }
    const payload: Record<string, unknown> = {
      pid: opts.pid,
      kind: 'hermes-gateway',
      argv: ['/usr/bin/python3', '-m', 'gateway.run'],
      start_time: opts.startTime !== undefined ? opts.startTime : 987654,
      hermes_home: '/home/iptech/.hermes',
      code_sha: 'bf0203a794a07aac3ff764972ab9087baa4e4f4e',
      code_version: '0.22.5',
      gateway_state: opts.gatewayState ?? 'running',
      exit_reason: null,
      restart_requested: false,
      active_agents: 0,
      active_work: null,
      served_profiles: servedProfiles,
      parked_profiles: {},
      multiplex_standalone_reason: null,
      session_store: { status: 'ok' },
      platforms,
      updated_at: opts.updatedAt,
    };
    if (opts.extraUnknownKey) {
      payload.unexpected_field = 'must-fail-closed';
    }
    return payload;
  }

  test('N0: reminders expected=disabled fails closed on activating/deactivating/reloading/unknown/empty UnitFileState, while not-found & inactive+disabled stay green', async () => {
    const { collectOpsObservations } = await import('../src/server/ops-observer');
    const { evaluateOpsStatus } = await import('../src/server/ops-status');

    const dbNowMs = Date.parse((await h.operator.query<{ n: string }>('SELECT now()::text AS n')).rows[0].n);
    const now = new Date(dbNowMs);
    const fx = await writeFixtureFiles('v3-n0', now);

    const runWithTimer = async (timer: {
      loadState: string;
      activeState: string;
      subState: string;
      unitFileState: string;
    }) => {
      const obs = await collectOpsObservations({
        gatewayUnit: 'hermes-gateway.service',
        outboxUnit: 'libetech-ai-os-outbox',
        remindersUnit: 'libetech-ai-os-reminders',
        expectedPluginVersion: '0.3.6',
        expectedProfiles: 20,
        remindersExpected: 'disabled',
        gatewayStatusFile: fx.gwFile,
        pluginRuntimeFile: fx.plFile,
        outboxStatusFile: fx.obFile,
        backupDir: fx.bkDir,
      }, {
        now: () => now,
        hostname: () => 'd1-ai1',
        readSystemdUnit: async unit => {
          if (unit === 'libetech-ai-os-reminders.timer') {
            return { ...timer, result: 'success', execMainStatus: null, execMainExitTimestampUs: null };
          }
          if (unit === 'libetech-ai-os-reminders.service') {
            return { loadState: 'loaded', activeState: 'inactive', subState: 'dead', unitFileState: 'static', result: 'success', execMainStatus: null, execMainExitTimestampUs: null };
          }
          return makeMockUnits(now, 'not-found')(unit);
        },
      });
      return evaluateOpsStatus(toRows(obs, now.toISOString()), new Date(dbNowMs + 5_000));
    };

    // Codex round-3 P1 exact cases: transitional/unknown active states OR empty UnitFileState on loaded unit -> unmeasured, NOT green!
    for (const badTimer of [
      { loadState: 'loaded', activeState: 'activating', subState: 'start', unitFileState: 'disabled' },
      { loadState: 'loaded', activeState: 'deactivating', subState: 'stop', unitFileState: 'disabled' },
      { loadState: 'loaded', activeState: 'reloading', subState: 'reload', unitFileState: 'disabled' },
      { loadState: 'loaded', activeState: 'unknown', subState: 'unknown', unitFileState: 'disabled' },
      { loadState: 'loaded', activeState: 'inactive', subState: 'dead', unitFileState: '' },
      { loadState: 'loaded', activeState: 'inactive', subState: 'dead', unitFileState: 'enabled-runtime' },
    ]) {
      const ev = await runWithTimer(badTimer);
      expect(ev.reminders.effectiveStatus, JSON.stringify(badTimer)).toBe('unmeasured');
      expect(ev.overallStatus, JSON.stringify(badTimer)).toBe('unmeasured');
      expect(ev.isGreen, JSON.stringify(badTimer)).toBe(false);
    }

    // Defense-in-depth in evaluateOpsStatus directly: non-inactive unitState with timerEnabled=false -> unmeasured, NOT green!
    const baseObs = await collectOpsObservations({
      gatewayUnit: 'hermes-gateway.service',
      outboxUnit: 'libetech-ai-os-outbox',
      remindersUnit: 'libetech-ai-os-reminders',
      expectedPluginVersion: '0.3.6',
      expectedProfiles: 20,
      remindersExpected: 'disabled',
      gatewayStatusFile: fx.gwFile,
      pluginRuntimeFile: fx.plFile,
      outboxStatusFile: fx.obFile,
      backupDir: fx.bkDir,
    }, { now: () => now, hostname: () => 'd1-ai1', readSystemdUnit: makeMockUnits(now, 'disabled') });
    const forgedRows = toRows(baseObs, now.toISOString()).map(r =>
      r.kind === 'reminders'
        ? { ...r, status: 'disabled' as const, payload: { ...r.payload, loadState: 'loaded', unitState: 'activating', timerEnabled: false } }
        : r,
    );
    const forgedEv = evaluateOpsStatus(forgedRows, new Date(dbNowMs + 5_000));
    expect(forgedEv.reminders.effectiveStatus).toBe('unmeasured');
    expect(forgedEv.isGreen).toBe(false);

    // Positive controls: true not-found and inactive + disabled/masked/static/indirect stay GREEN
    for (const goodTimer of [
      { loadState: 'not-found', activeState: 'inactive', subState: 'dead', unitFileState: '' },
      { loadState: 'loaded', activeState: 'inactive', subState: 'dead', unitFileState: 'disabled' },
      { loadState: 'loaded', activeState: 'inactive', subState: 'dead', unitFileState: 'masked' },
      { loadState: 'loaded', activeState: 'inactive', subState: 'dead', unitFileState: 'static' },
      { loadState: 'loaded', activeState: 'inactive', subState: 'dead', unitFileState: 'indirect' },
    ]) {
      const ev = await runWithTimer(goodTimer);
      expect(ev.reminders.effectiveStatus, JSON.stringify(goodTimer)).toBe('disabled');
      expect(ev.isGreen, JSON.stringify(goodTimer)).toBe(true);
    }
  });

  test('N1: OPS_HERMES_GATEWAY_STATE_FILE reads Hermes bf0203a7 gateway_state.json read-only (0664 ok, 0666/symlink rejected, bare telegram counted, strict checks)', async () => {
    const { buildOpsCollectorConfigFromEnv, collectOpsObservations } = await import('../src/server/ops-observer');
    const { evaluateOpsStatus } = await import('../src/server/ops-status');

    const dbNowMs = Date.parse((await h.operator.query<{ n: string }>('SELECT now()::text AS n')).rows[0].n);
    const now = new Date(dbNowMs);
    const fx = await writeFixtureFiles('v3-n1', now);
    const hermesFile = path.join(tmpDir, 'v3-n1', 'gateway_state.json');
    const gwPid = 42420;
    const gwStartTime = 1234567;
    const gwStartUs = String((now.getTime() - 3600_000) * 1000);

    const readUnits = async (unit: string) => {
      if (unit === 'hermes-gateway.service') {
        return {
          loadState: 'loaded',
          activeState: 'active',
          subState: 'running',
          unitFileState: 'enabled',
          result: 'success',
          execMainStatus: 0,
          execMainExitTimestampUs: null,
          mainPid: gwPid,
          execMainStartTimestampUs: gwStartUs,
        };
      }
      return makeMockUnits(now, 'not-found')(unit);
    };

    const run = async (filePath = hermesFile) => {
      const cfg = buildOpsCollectorConfigFromEnv({
        OPS_EXPECTED_PLUGIN_VERSION: '0.3.6',
        OPS_EXPECTED_PROFILES: '20',
        OPS_REMINDERS_EXPECTED: 'disabled',
        OPS_HERMES_GATEWAY_STATE_FILE: filePath,
        // Legacy file also set -> OPS_HERMES_GATEWAY_STATE_FILE must take precedence
        OPS_GATEWAY_STATUS_FILE: fx.gwFile,
        OPS_PLUGIN_RUNTIME_FILE: fx.plFile,
        OPS_OUTBOX_STATUS_FILE: fx.obFile,
        OPS_BACKUP_DIR: fx.bkDir,
      });
      const obs = await collectOpsObservations(cfg, { now: () => now, hostname: () => 'd1-ai1', readSystemdUnit: readUnits });
      return evaluateOpsStatus(toRows(obs, now.toISOString()), new Date(dbNowMs + 5_000));
    };

    // 1) Healthy 20/20 (19 profile:telegram + bare telegram for default), extra unserved profile ignored, mode 0664 accepted, file untouched
    const healthyJson = JSON.stringify(buildHermesGatewayState({
      pid: gwPid,
      startTime: gwStartTime,
      updatedAt: new Date(now.getTime() - 15_000).toISOString(),
      connectedCount: 20,
      extraUnservedTelegram: true,
    }));
    await writeFile(hermesFile, healthyJson, 'utf8');
    await chmod(hermesFile, 0o664);
    const beforeStat = await stat(hermesFile);
    const evOk = await run();
    const afterStat = await stat(hermesFile);
    expect(evOk.gateway.effectiveStatus).toBe('ok');
    expect(evOk.gateway.connectedProfiles).toBe(20);
    expect(evOk.gateway.expectedProfiles).toBe(20);
    expect(evOk.gateway.measurementSource).toBe('hermes_gateway_state');
    expect(evOk.isGreen).toBe(true);
    expect(afterStat.mtimeMs).toBe(beforeStat.mtimeMs);
    expect(await readFile(hermesFile, 'utf8')).toBe(healthyJson);

    // 2) 19/20 connected -> WARN, NOT green
    await writeFile(hermesFile, JSON.stringify(buildHermesGatewayState({
      pid: gwPid,
      startTime: gwStartTime,
      updatedAt: now.toISOString(),
      connectedCount: 19,
      extraUnservedTelegram: true, // unserved profile must NOT inflate 19 to 20!
    })), 'utf8');
    await chmod(hermesFile, 0o664);
    const ev19 = await run();
    expect(ev19.gateway.effectiveStatus).toBe('warn');
    expect(ev19.gateway.connectedProfiles).toBe(19);
    expect(ev19.isGreen).toBe(false);

    // 3) gateway_state !== 'running' -> unmeasured, NOT green
    for (const badState of ['starting', 'degraded', 'startup_failed']) {
      await writeFile(hermesFile, JSON.stringify(buildHermesGatewayState({
        pid: gwPid,
        startTime: gwStartTime,
        gatewayState: badState,
        updatedAt: now.toISOString(),
      })), 'utf8');
      await chmod(hermesFile, 0o664);
      const evState = await run();
      expect(evState.gateway.effectiveStatus, badState).toBe('unmeasured');
      expect(evState.isGreen, badState).toBe(false);
    }

    // 4) pid !== MainPID -> unmeasured, NOT green
    await writeFile(hermesFile, JSON.stringify(buildHermesGatewayState({
      pid: gwPid + 999,
      startTime: gwStartTime,
      updatedAt: now.toISOString(),
    })), 'utf8');
    await chmod(hermesFile, 0o664);
    const evPid = await run();
    expect(evPid.gateway.effectiveStatus).toBe('unmeasured');
    expect(evPid.isGreen).toBe(false);

    // 5) Stale updated_at (> 15m) even when file mtime is brand new -> unmeasured, NOT green
    await writeFile(hermesFile, JSON.stringify(buildHermesGatewayState({
      pid: gwPid,
      startTime: gwStartTime,
      updatedAt: new Date(now.getTime() - 20 * 60 * 1000).toISOString(),
    })), 'utf8');
    await chmod(hermesFile, 0o664);
    const evStale = await run();
    expect(evStale.gateway.effectiveStatus).toBe('unmeasured');
    expect(evStale.isGreen).toBe(false);

    // 6) Unknown extra field -> unmeasured, NOT green (strict schema)
    await writeFile(hermesFile, JSON.stringify(buildHermesGatewayState({
      pid: gwPid,
      startTime: gwStartTime,
      updatedAt: now.toISOString(),
      extraUnknownKey: true,
    })), 'utf8');
    await chmod(hermesFile, 0o664);
    const evUnknown = await run();
    expect(evUnknown.gateway.effectiveStatus).toBe('unmeasured');
    expect(evUnknown.isGreen).toBe(false);

    // 7) Mode 0666 (world-writable) -> rejected -> unmeasured
    await writeFile(hermesFile, healthyJson, 'utf8');
    await chmod(hermesFile, 0o666);
    const evWorld = await run();
    expect(evWorld.gateway.effectiveStatus).toBe('unmeasured');
    expect(evWorld.isGreen).toBe(false);
    await chmod(hermesFile, 0o664);

    // 8) Symlink -> rejected -> unmeasured
    const symPath = path.join(tmpDir, 'v3-n1', 'gateway_state_symlink.json');
    await symlink(hermesFile, symPath);
    const evSym = await run(symPath);
    expect(evSym.gateway.effectiveStatus).toBe('unmeasured');
    expect(evSym.isGreen).toBe(false);
  });

  test('N2 + S1: PID-bound runtime_receipt requires matching PID+start_time AND independent single-copy disk scan; catches silent 0.3.2 duplicate on disk', async () => {
    const { collectOpsObservations } = await import('../src/server/ops-observer');
    const { evaluateOpsStatus } = await import('../src/server/ops-status');

    const dbNowMs = Date.parse((await h.operator.query<{ n: string }>('SELECT now()::text AS n')).rows[0].n);
    const now = new Date(dbNowMs);
    const fx = await writeFixtureFiles('v3-n2', now);
    const hermesFile = path.join(tmpDir, 'v3-n2', 'gateway_state.json');
    const plReceiptFile = path.join(tmpDir, 'v3-n2', 'plugin-runtime.json');
    const bundledPluginsDir = path.join(tmpDir, 'v3-n2', 'hermes-agent-plugins');
    const userPluginsDir = path.join(tmpDir, 'v3-n2', 'profile-plugins');
    const bridgeCopyDir = path.join(userPluginsDir, 'libetech-ai-os-bridge');
    await mkdir(bundledPluginsDir, { recursive: true });
    await mkdir(bridgeCopyDir, { recursive: true });
    await writeFile(path.join(bridgeCopyDir, 'plugin.yaml'), 'name: libetech-ai-os-bridge\nversion: "0.3.7"\n', 'utf8');
    await writeFile(path.join(bridgeCopyDir, '__init__.py'), 'VERSION = "0.3.7"\n', 'utf8');

    const gwPid = 55100;
    const gwStartTime = 777888;
    // Gateway booted 2 hours ago, plugin loaded 2 hours ago (well past 15-min TTL!)
    const gwBootMs = now.getTime() - 2 * 3600 * 1000;
    const pluginLoadedAt = new Date(gwBootMs + 2000).toISOString();

    await writeFile(hermesFile, JSON.stringify(buildHermesGatewayState({
      pid: gwPid,
      startTime: gwStartTime,
      updatedAt: new Date(now.getTime() - 10_000).toISOString(),
    })), 'utf8');
    await chmod(hermesFile, 0o664);

    const run = async (opts?: { mainPid?: number; startUs?: string | null; scanDirs?: string[] }) => {
      const obs = await collectOpsObservations({
        gatewayUnit: 'hermes-gateway.service',
        outboxUnit: 'libetech-ai-os-outbox',
        remindersUnit: 'libetech-ai-os-reminders',
        expectedPluginVersion: '0.3.7',
        expectedProfiles: 20,
        remindersExpected: 'disabled',
        hermesGatewayStateFile: hermesFile,
        pluginRuntimeFile: plReceiptFile,
        pluginScanDirs: opts?.scanDirs ?? [bundledPluginsDir, userPluginsDir],
        outboxStatusFile: fx.obFile,
        backupDir: fx.bkDir,
      }, {
        now: () => now,
        hostname: () => 'd1-ai1',
        readSystemdUnit: async unit => {
          if (unit === 'hermes-gateway.service') {
            return {
              loadState: 'loaded',
              activeState: 'active',
              subState: 'running',
              unitFileState: 'enabled',
              result: 'success',
              execMainStatus: 0,
              execMainExitTimestampUs: null,
              mainPid: opts?.mainPid ?? gwPid,
              execMainStartTimestampUs: opts && 'startUs' in opts ? opts.startUs : String(gwBootMs * 1000),
            };
          }
          return makeMockUnits(now, 'not-found')(unit);
        },
      });
      return { obs, ev: evaluateOpsStatus(toRows(obs, now.toISOString()), new Date(dbNowMs + 5_000)) };
    };

    // 1) Receipt 2 hours old with matching PID + start_time + single matching 0.3.7 copy on disk -> STILL GREEN!
    await writeFile(plReceiptFile, JSON.stringify({
      observedAt: pluginLoadedAt,
      profiles: [{
        profile: 'libetech',
        pluginName: 'libetech-ai-os-bridge',
        loadedVersion: '0.3.7',
        loadedPath: bridgeCopyDir,
        verificationMethod: 'runtime_receipt',
        duplicateDetected: false,
        observedAt: pluginLoadedAt,
        gatewayPid: gwPid,
        gatewayStartTime: gwStartTime,
      }],
    }), 'utf8');
    await chmod(plReceiptFile, 0o600);
    const ok2h = await run();
    expect(ok2h.ev.plugins.effectiveStatus).toBe('ok');
    expect(ok2h.ev.isGreen).toBe(true);

    // 1b) S1 (Codex P1-1): Silent old 0.3.2 copy added in scan dirs while receipt ONLY claims 0.3.7 (duplicateDetected=false) -> WARN, NOT green!
    const old032Dir = path.join(bundledPluginsDir, 'libetech-ai-os-bridge-0.3.2');
    await mkdir(old032Dir, { recursive: true });
    await writeFile(path.join(old032Dir, 'plugin.yaml'), 'name: libetech-ai-os-bridge\nversion: "0.3.2"\n', 'utf8');
    await writeFile(path.join(old032Dir, '__init__.py'), 'VERSION = "0.3.2"\n', 'utf8');
    const silentDup = await run();
    expect(silentDup.ev.plugins.effectiveStatus).toBe('warn');
    expect(silentDup.ev.plugins.profiles[0].duplicateDetected).toBe(true);
    expect(silentDup.ev.isGreen).toBe(false);
    await rm(old032Dir, { recursive: true, force: true });

    // 1c) S1: Single copy on disk has version 0.3.2 while receipt claims 0.3.7 -> WARN, NOT green!
    await writeFile(path.join(bridgeCopyDir, 'plugin.yaml'), 'name: libetech-ai-os-bridge\nversion: "0.3.2"\n', 'utf8');
    const diskVerMismatch = await run();
    expect(diskVerMismatch.ev.plugins.effectiveStatus).toBe('warn');
    expect(diskVerMismatch.ev.isGreen).toBe(false);
    await writeFile(path.join(bridgeCopyDir, 'plugin.yaml'), 'name: libetech-ai-os-bridge\nversion: "0.3.7"\n', 'utf8');

    // 1d) S1: Scan dirs contain 0 copies -> unmeasured, NOT green!
    const emptyScanDir = path.join(tmpDir, 'v3-n2', 'empty-scan');
    await mkdir(emptyScanDir, { recursive: true });
    const zeroCopies = await run({ scanDirs: [emptyScanDir] });
    expect(zeroCopies.ev.plugins.effectiveStatus).toBe('unmeasured');
    expect(zeroCopies.ev.isGreen).toBe(false);

    // 1e) S1 evaluator defense-in-depth: runtime_receipt row lacking diskScanVerified/diskCopyCount=1 -> unmeasured, NOT green!
    const strippedRows = toRows(ok2h.obs, now.toISOString()).map(r =>
      r.kind === 'plugin_runtime'
        ? { ...r, payload: { ...r.payload, diskScanVerified: false, diskCopyCount: 0 } }
        : r,
    );
    const strippedEv = evaluateOpsStatus(strippedRows, new Date(dbNowMs + 5_000));
    expect(strippedEv.plugins.effectiveStatus).toBe('unmeasured');
    expect(strippedEv.isGreen).toBe(false);

    // 2) Different PID (gateway restarted without reloading plugin) -> unmeasured, NOT green
    await writeFile(plReceiptFile, JSON.stringify({
      observedAt: pluginLoadedAt,
      profiles: [{
        profile: 'libetech',
        pluginName: 'libetech-ai-os-bridge',
        loadedVersion: '0.3.7',
        loadedPath: bridgeCopyDir,
        verificationMethod: 'runtime_receipt',
        duplicateDetected: false,
        observedAt: pluginLoadedAt,
        gatewayPid: gwPid - 1,
        gatewayStartTime: gwStartTime,
      }],
    }), 'utf8');
    await chmod(plReceiptFile, 0o600);
    const badPid = await run();
    expect(badPid.ev.plugins.effectiveStatus).toBe('unmeasured');
    expect(badPid.ev.isGreen).toBe(false);

    // 3) Same PID but mismatched gatewayStartTime (recycled PID) -> unmeasured, NOT green
    await writeFile(plReceiptFile, JSON.stringify({
      observedAt: pluginLoadedAt,
      profiles: [{
        profile: 'libetech',
        pluginName: 'libetech-ai-os-bridge',
        loadedVersion: '0.3.7',
        loadedPath: bridgeCopyDir,
        verificationMethod: 'runtime_receipt',
        duplicateDetected: false,
        observedAt: pluginLoadedAt,
        gatewayPid: gwPid,
        gatewayStartTime: gwStartTime - 10,
      }],
    }), 'utf8');
    await chmod(plReceiptFile, 0o600);
    const badTick = await run();
    expect(badTick.ev.plugins.effectiveStatus).toBe('unmeasured');
    expect(badTick.ev.isGreen).toBe(false);

    // 4) Receipt observedAt BEFORE gateway boot -> unmeasured, NOT green
    const beforeBoot = new Date(gwBootMs - 60_000).toISOString();
    await writeFile(plReceiptFile, JSON.stringify({
      observedAt: beforeBoot,
      profiles: [{
        profile: 'libetech',
        pluginName: 'libetech-ai-os-bridge',
        loadedVersion: '0.3.7',
        loadedPath: bridgeCopyDir,
        verificationMethod: 'runtime_receipt',
        duplicateDetected: false,
        observedAt: beforeBoot,
        gatewayPid: gwPid,
      }],
    }), 'utf8');
    await chmod(plReceiptFile, 0o600);
    const preBoot = await run();
    expect(preBoot.ev.plugins.effectiveStatus).toBe('unmeasured');
    expect(preBoot.ev.isGreen).toBe(false);

    // 5) No start-time proof at all (receipt omits gatewayStartTime AND systemd has no startUs AND gateway start_time is Linux ticks) -> fail closed!
    await writeFile(plReceiptFile, JSON.stringify({
      observedAt: pluginLoadedAt,
      profiles: [{
        profile: 'libetech',
        pluginName: 'libetech-ai-os-bridge',
        loadedVersion: '0.3.7',
        loadedPath: bridgeCopyDir,
        verificationMethod: 'runtime_receipt',
        duplicateDetected: false,
        observedAt: pluginLoadedAt,
        gatewayPid: gwPid,
      }],
    }), 'utf8');
    await chmod(plReceiptFile, 0o600);
    const noStartProof = await run({ startUs: null });
    expect(noStartProof.ev.plugins.effectiveStatus).toBe('unmeasured');
    expect(noStartProof.ev.isGreen).toBe(false);

    // 6) Two copies loaded in same PID (27/11: 0.3.2 + 0.3.7) -> grouped into ONE row (UNIQUE-safe), duplicateDetected=true, WARN, NOT green
    await writeFile(plReceiptFile, JSON.stringify({
      observedAt: pluginLoadedAt,
      profiles: [
        {
          profile: 'libetech',
          pluginName: 'libetech-ai-os-bridge',
          loadedVersion: '0.3.2',
          loadedPath: '/home/iptech/.hermes/plugins/libetech-ai-os-bridge.bak',
          verificationMethod: 'runtime_receipt',
          duplicateDetected: true,
          observedAt: pluginLoadedAt,
          gatewayPid: gwPid,
          gatewayStartTime: gwStartTime,
        },
        {
          profile: 'libetech',
          pluginName: 'libetech-ai-os-bridge',
          loadedVersion: '0.3.7',
          loadedPath: bridgeCopyDir,
          verificationMethod: 'runtime_receipt',
          duplicateDetected: true,
          observedAt: pluginLoadedAt,
          gatewayPid: gwPid,
          gatewayStartTime: gwStartTime,
        },
      ],
    }), 'utf8');
    await chmod(plReceiptFile, 0o600);
    const dup = await run();
    expect(dup.obs.filter(o => o.kind === 'plugin_runtime')).toHaveLength(1);
    expect(dup.ev.plugins.effectiveStatus).toBe('warn');
    expect(dup.ev.plugins.profiles[0].duplicateDetected).toBe(true);
    expect(dup.ev.isGreen).toBe(false);
  });

  test('V3 fake-server end-to-end on PG16: real bot-plugin 0.3.8 register(ctx) + --once + Hermes gateway_state.json -> GREEN; every failure case (incl. S1/S2) -> NOT green', async () => {
    const { buildOpsCollectorConfigFromEnv, collectOpsObservations, writeOpsObservations } = await import('../src/server/ops-observer');
    const { OpsStatusService } = await import('../src/server/ops-status');

    const py = process.env.PYTHON || 'python3';
    const fakeRoot = path.join(tmpDir, 'v3-fake-server');
    const hermesHome = path.join(fakeRoot, 'hermes');
    const bundledPluginsDir = path.join(hermesHome, 'hermes-agent', 'plugins');
    const profileHome = path.join(hermesHome, 'profiles', 'libetech');
    const userPluginsDir = path.join(profileHome, 'plugins');
    const installedPluginDir = path.join(userPluginsDir, 'libetech-ai-os-bridge');
    const runtimeDir = path.join(profileHome, 'runtime', 'libetech-ai-os');
    const bkDir = path.join(fakeRoot, 'backups');
    await mkdir(bundledPluginsDir, { recursive: true });
    await mkdir(installedPluginDir, { recursive: true });
    await mkdir(runtimeDir, { recursive: true });
    await mkdir(bkDir, { recursive: true });
    await writeFile(path.join(installedPluginDir, 'plugin.yaml'), await readFile(path.join(process.cwd(), 'bot-plugin', 'plugin.yaml'), 'utf8'), 'utf8');
    await writeFile(path.join(installedPluginDir, '__init__.py'), await readFile(path.join(process.cwd(), 'bot-plugin', '__init__.py'), 'utf8'), 'utf8');
    await writeFile(path.join(profileHome, '.env'), 'TELEGRAM_BOT_TOKEN="123456:' + 'a'.repeat(24) + '"\n', 'utf8');
    await chmod(path.join(profileHome, '.env'), 0o600);
    await writeFile(path.join(runtimeDir, 'intake.json'), JSON.stringify({ key: 'synthetic-intake-key-' + 'k'.repeat(40), hookEnabled: false, chats: ['-1001234567890'] }), 'utf8');
    await chmod(path.join(runtimeDir, 'intake.json'), 0o600);

    // Backup fixture with matching SHA-256
    const bkArchive = path.join(bkDir, 'libetech-20261205.dump');
    const bkBytes = Buffer.from('PGDMP-synthetic-v3-fake-server-backup', 'utf8');
    await writeFile(bkArchive, bkBytes);
    const bkSha = createHash('sha256').update(bkBytes).digest('hex');
    await writeFile(bkArchive + '.sha256', `${bkSha}  libetech-20261205.dump\n`, 'utf8');

    const pluginInit = path.join(installedPluginDir, '__init__.py');
    const runPy = (script: string, extraEnv: Record<string, string> = {}) => {
      const stdout = execFileSync(py, ['-c', script], {
        encoding: 'utf8',
        env: { ...process.env, PLUGIN_INIT: pluginInit, FAKE_PROFILE_HOME: profileHome, ...extraEnv },
      });
      return JSON.parse(stdout.trim());
    };

    // 1) Execute real bot-plugin 0.3.8 register(ctx) -> writes atomic 0600 plugin-runtime.json
    const regInfo = runPy(`
import importlib.util, json, os, sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
spec = importlib.util.spec_from_file_location('bridge', os.environ['PLUGIN_INIT'])
bridge = importlib.util.module_from_spec(spec); spec.loader.exec_module(bridge)
home = Path(os.environ['FAKE_PROFILE_HOME']).resolve()
ctx = SimpleNamespace(register_tool=lambda **kw: None, register_command=lambda name, **kw: None)
with patch.object(bridge, 'EXPECTED_HOME', home), patch.object(bridge, '_gateway_main_pid', side_effect=lambda: os.getpid()), patch.dict(sys.modules, {'hermes_constants': SimpleNamespace(get_hermes_home=lambda: home)}):
    bridge.register(ctx)
print(json.dumps({'pid': os.getpid(), 'startTime': bridge._process_start_time(), 'version': bridge.VERSION}))
`) as { pid: number; startTime: number | null; version: string };
    expect(regInfo.version).toBe('0.3.8');
    const pluginRuntimePath = path.join(runtimeDir, 'plugin-runtime.json');
    const pluginReceiptStat = await stat(pluginRuntimePath);
    expect(pluginReceiptStat.mode & 0o777).toBe(0o600);

    // 2) Execute real bot-plugin 0.3.8 outbox_worker_once (--once) -> writes atomic 0600 outbox-status.json, NEVER touches plugin-runtime.json
    const pluginBeforeOnce = await readFile(pluginRuntimePath, 'utf8');
    const onceOk = runPy(`
import importlib.util, json, os
from pathlib import Path
from unittest.mock import patch
spec = importlib.util.spec_from_file_location('bridge', os.environ['PLUGIN_INIT'])
bridge = importlib.util.module_from_spec(spec); spec.loader.exec_module(bridge)
home = Path(os.environ['FAKE_PROFILE_HOME']).resolve()
def fake_backend(_home, _payload, *, path='/api/bridge', key_file='bridge.json'):
    return {'deliveries': [], 'reconcile': [], 'counts': {'pending': 0, 'uncertain': 0, 'dead': 0}}
with patch.object(bridge, 'EXPECTED_HOME', home), patch.dict(os.environ, {'HERMES_HOME': str(home)}), patch.object(bridge, 'call_backend', side_effect=fake_backend):
    summary = bridge.outbox_worker_once(home)
print(json.dumps(summary))
`) as { ok: boolean };
    expect(onceOk.ok).toBe(true);
    expect(await readFile(pluginRuntimePath, 'utf8')).toBe(pluginBeforeOnce);
    const outboxStatusPath = path.join(runtimeDir, 'outbox-status.json');
    expect((await stat(outboxStatusPath)).mode & 0o777).toBe(0o600);

    // 3) Write real-shape Hermes gateway_state.json (mode 0664, 20/20 Telegram connected)
    const dbNowMs = Date.parse((await h.operator.query<{ n: string }>('SELECT now()::text AS n')).rows[0].n);
    const now = new Date(dbNowMs);
    const gwBootMs = dbNowMs - 120_000;
    const hermesStatePath = path.join(hermesHome, 'gateway_state.json');
    const writeGatewayState = async (overrides: Partial<Parameters<typeof buildHermesGatewayState>[0]> = {}) => {
      await writeFile(hermesStatePath, JSON.stringify(buildHermesGatewayState({
        pid: regInfo.pid,
        startTime: regInfo.startTime ?? 123456,
        updatedAt: new Date(dbNowMs - 5_000).toISOString(),
        ...overrides,
      })), 'utf8');
      await chmod(hermesStatePath, 0o664);
    };
    await writeGatewayState();

    const runPipelineOnPg16 = async (opts?: {
      mainPid?: number;
      remTimerState?: { loadState: string; activeState: string; subState: string; unitFileState: string };
    }) => {
      const cfg = buildOpsCollectorConfigFromEnv({
        OPS_EXPECTED_PLUGIN_VERSION: '0.3.8',
        OPS_EXPECTED_PROFILES: '20',
        OPS_REMINDERS_EXPECTED: 'disabled',
        OPS_HERMES_GATEWAY_STATE_FILE: hermesStatePath,
        OPS_PLUGIN_RUNTIME_FILE: pluginRuntimePath,
        OPS_PLUGIN_SCAN_DIRS: `${bundledPluginsDir}:${userPluginsDir}`,
        OPS_OUTBOX_STATUS_FILE: outboxStatusPath,
        OPS_PLUGIN_DISK_MANIFEST: path.join(installedPluginDir, 'plugin.yaml'),
        OPS_BACKUP_DIR: bkDir,
      });
      const obs = await collectOpsObservations(cfg, {
        now: () => now,
        hostname: () => 'd1-ai1',
        readSystemdUnit: async unit => {
          if (unit === 'hermes-gateway.service') {
            return {
              loadState: 'loaded',
              activeState: 'active',
              subState: 'running',
              unitFileState: 'enabled',
              result: 'success',
              execMainStatus: 0,
              execMainExitTimestampUs: null,
              mainPid: opts?.mainPid ?? regInfo.pid,
              execMainStartTimestampUs: String(gwBootMs * 1000),
            };
          }
          if (unit === 'libetech-ai-os-reminders.timer' && opts?.remTimerState) {
            return { ...opts.remTimerState, result: 'success', execMainStatus: null, execMainExitTimestampUs: null };
          }
          return makeMockUnits(now, 'not-found')(unit);
        },
      });
      await writeOpsObservations(h.operator, ids.tenant, obs);
      return new OpsStatusService(h.db).snapshot(adminPrincipal, { now: new Date(dbNowMs + 5_000) });
    };

    // Baseline fake-server run on PG16 -> ALL GREEN!
    const greenSnap = await runPipelineOnPg16();
    expect(greenSnap.overallStatus).toBe('ok');
    expect(greenSnap.isGreen).toBe(true);
    expect(greenSnap.gateway.effectiveStatus).toBe('ok');
    expect(greenSnap.gateway.connectedProfiles).toBe(20);
    expect(greenSnap.plugins.effectiveStatus).toBe('ok');
    expect(greenSnap.plugins.profiles[0].loadedVersion).toBe('0.3.8');
    expect(greenSnap.plugins.profiles[0].verificationMethod).toBe('runtime_receipt');
    expect(greenSnap.outbox.effectiveStatus).toBe('ok');
    expect(greenSnap.reminders.effectiveStatus).toBe('disabled');
    expect(greenSnap.backup.effectiveStatus).toBe('ok');

    // Negative 1: Mismatched gateway PID (gateway restarted to new PID without plugin reloading) -> NOT green
    const newPid = regInfo.pid + 11111;
    await writeGatewayState({ pid: newPid });
    const badPidSnap = await runPipelineOnPg16({ mainPid: newPid });
    expect(badPidSnap.isGreen).toBe(false);
    expect(badPidSnap.plugins.effectiveStatus).toBe('unmeasured');
    await writeGatewayState();

    // Negative 2: gateway_state !== 'running' -> NOT green
    await writeGatewayState({ gatewayState: 'degraded' });
    const degradedSnap = await runPipelineOnPg16();
    expect(degradedSnap.isGreen).toBe(false);
    expect(degradedSnap.gateway.effectiveStatus).toBe('unmeasured');
    await writeGatewayState();

    // Negative 3: Stale gateway updated_at -> NOT green
    await writeGatewayState({ updatedAt: new Date(dbNowMs - 20 * 60 * 1000).toISOString() });
    const staleGwSnap = await runPipelineOnPg16();
    expect(staleGwSnap.isGreen).toBe(false);
    expect(staleGwSnap.gateway.effectiveStatus).toBe('unmeasured');
    await writeGatewayState();

    // Negative 4: Reminders timer in activating state -> NOT green
    const remActSnap = await runPipelineOnPg16({
      remTimerState: { loadState: 'loaded', activeState: 'activating', subState: 'start', unitFileState: 'disabled' },
    });
    expect(remActSnap.isGreen).toBe(false);
    expect(remActSnap.reminders.effectiveStatus).toBe('unmeasured');

    // Negative 5: Outbox --once reports deadCount=1 -> NOT green (warn)
    runPy(`
import importlib.util, json, os
from pathlib import Path
from unittest.mock import patch
spec = importlib.util.spec_from_file_location('bridge', os.environ['PLUGIN_INIT'])
bridge = importlib.util.module_from_spec(spec); spec.loader.exec_module(bridge)
home = Path(os.environ['FAKE_PROFILE_HOME']).resolve()
def fake_backend(_home, _payload, *, path='/api/bridge', key_file='bridge.json'):
    return {'deliveries': [], 'reconcile': [], 'counts': {'pending': 0, 'uncertain': 0, 'dead': 1}}
with patch.object(bridge, 'EXPECTED_HOME', home), patch.dict(os.environ, {'HERMES_HOME': str(home)}), patch.object(bridge, 'call_backend', side_effect=fake_backend):
    print(json.dumps(bridge.outbox_worker_once(home)))
`);
    const deadOutboxSnap = await runPipelineOnPg16();
    expect(deadOutboxSnap.isGreen).toBe(false);
    expect(deadOutboxSnap.outbox.effectiveStatus).toBe('warn');
    expect(deadOutboxSnap.outbox.deadCount).toBe(1);

    // Negative 6: Failed outbox --once does NOT overwrite an old expired outbox-status.json -> NOT green (unmeasured)
    await writeFile(outboxStatusPath, JSON.stringify({
      observedAt: new Date(dbNowMs - 30 * 60 * 1000).toISOString(),
      pendingCount: 0,
      uncertainCount: 0,
      deadCount: 0,
    }), 'utf8');
    await chmod(outboxStatusPath, 0o600);
    const failedOnce = runPy(`
import importlib.util, json, os, urllib.error
from pathlib import Path
from unittest.mock import patch
spec = importlib.util.spec_from_file_location('bridge', os.environ['PLUGIN_INIT'])
bridge = importlib.util.module_from_spec(spec); spec.loader.exec_module(bridge)
home = Path(os.environ['FAKE_PROFILE_HOME']).resolve()
with patch.object(bridge, 'EXPECTED_HOME', home), patch.dict(os.environ, {'HERMES_HOME': str(home)}), patch.object(bridge, 'call_backend', side_effect=urllib.error.URLError('down')):
    print(json.dumps(bridge.outbox_worker_once(home)))
`) as { ok: boolean };
    expect(failedOnce.ok).toBe(false);
    const staleOutboxSnap = await runPipelineOnPg16();
    expect(staleOutboxSnap.isGreen).toBe(false);
    expect(staleOutboxSnap.outbox.effectiveStatus).toBe('unmeasured');

    // Restore fresh outbox-status.json before Negative 7 (duplicate plugin copies in same PID!)
    runPy(`
import importlib.util, json, os
from pathlib import Path
from unittest.mock import patch
spec = importlib.util.spec_from_file_location('bridge', os.environ['PLUGIN_INIT'])
bridge = importlib.util.module_from_spec(spec); spec.loader.exec_module(bridge)
home = Path(os.environ['FAKE_PROFILE_HOME']).resolve()
def fake_backend(_home, _payload, *, path='/api/bridge', key_file='bridge.json'):
    return {'deliveries': [], 'reconcile': [], 'counts': {'pending': 0, 'uncertain': 0, 'dead': 0}}
with patch.object(bridge, 'EXPECTED_HOME', home), patch.dict(os.environ, {'HERMES_HOME': str(home)}), patch.object(bridge, 'call_backend', side_effect=fake_backend):
    print(json.dumps(bridge.outbox_worker_once(home)))
`);

    // Negative 7 (S1 / Codex P1-1): Silent old 0.3.2 copy dropped into bundled scan dir while plugin-runtime.json ONLY claims 0.3.8 (duplicateDetected=false) -> NOT green!
    const stray032Dir = path.join(bundledPluginsDir, 'libetech-ai-os-bridge-0.3.2');
    await mkdir(stray032Dir, { recursive: true });
    await writeFile(path.join(stray032Dir, 'plugin.yaml'), 'name: libetech-ai-os-bridge\nversion: "0.3.2"\n', 'utf8');
    await writeFile(path.join(stray032Dir, '__init__.py'), 'VERSION = "0.3.2"\n', 'utf8');
    const silentDupSnap = await runPipelineOnPg16();
    expect(silentDupSnap.isGreen).toBe(false);
    expect(silentDupSnap.plugins.effectiveStatus).toBe('warn');
    expect(silentDupSnap.plugins.profiles[0].duplicateDetected).toBe(true);
    await rm(stray032Dir, { recursive: true, force: true });

    // Negative 8: Duplicate plugin copy (0.3.2 alongside 0.3.8) in same PID -> NOT green (warn, duplicateDetected: true)
    runPy(`
import importlib.util, json, os
from pathlib import Path
from unittest.mock import patch
spec = importlib.util.spec_from_file_location('bridge', os.environ['PLUGIN_INIT'])
bridge = importlib.util.module_from_spec(spec); spec.loader.exec_module(bridge)
home = Path(os.environ['FAKE_PROFILE_HOME']).resolve()
with patch.object(bridge, 'EXPECTED_HOME', home), patch.object(bridge, '_gateway_main_pid', side_effect=lambda: os.getpid()), patch.object(bridge.os, 'getpid', return_value=int(os.environ['TARGET_PID'])), patch.object(bridge, '_process_start_time', return_value=json.loads(os.environ['TARGET_START'])):
    bridge._record_plugin_runtime_receipt(home, loaded_path='/home/iptech/.hermes/plugins/libetech-ai-os-bridge-0.3.2', version='0.3.2')
print(json.dumps({'ok': True}))
`, { TARGET_PID: String(regInfo.pid), TARGET_START: JSON.stringify(regInfo.startTime) });
    const dupSnap = await runPipelineOnPg16();
    expect(dupSnap.isGreen).toBe(false);
    expect(dupSnap.plugins.effectiveStatus).toBe('warn');
    expect(dupSnap.plugins.profiles[0].duplicateDetected).toBe(true);
  });

  test('G1: OPS_GATEWAYS counts 11+9=20 across two gateways (green), fails closed on inactive/PID-mismatch/duplicate-profile/stale/symlink/FA#1, and preserves legacy single-gateway mode', async () => {
    const {
      assertNoSecretsInObservation,
      buildOpsCollectorConfigFromEnv,
      collectOpsObservations,
      parseOpsGatewaysEnv,
      writeOpsObservations,
    } = await import('../src/server/ops-observer');
    const { evaluateOpsStatus, OpsStatusService } = await import('../src/server/ops-status');

    const dbNowMs = Date.parse((await h.operator.query<{ n: string }>('SELECT now()::text AS n')).rows[0].n);
    const now = new Date(dbNowMs);
    const dir = path.join(tmpDir, 'g1-two-gateways');
    await mkdir(dir, { recursive: true });
    const fx = await writeFixtureFiles('g1-two-gateways-fx', now);

    // Prepare single valid plugin copy on disk + PID-bound runtime receipt for libetech on main gateway
    const bundledPluginsDir = path.join(dir, 'hermes-agent-plugins');
    const userPluginsDir = path.join(dir, 'profile-plugins');
    const bridgeDir = path.join(userPluginsDir, 'libetech-ai-os-bridge');
    await mkdir(bundledPluginsDir, { recursive: true });
    await mkdir(bridgeDir, { recursive: true });
    await writeFile(path.join(bridgeDir, 'plugin.yaml'), 'name: libetech-ai-os-bridge\nversion: "0.3.7"\n', 'utf8');
    await writeFile(path.join(bridgeDir, '__init__.py'), 'VERSION = "0.3.7"\n', 'utf8');

    const mainPid = 2639568;
    const ibsPid = 2641001;
    const mainStartTime = 1765111111;
    const ibsStartTime = 1765222222;
    const gwBootMs = now.getTime() - 2 * 3600 * 1000;
    const pluginLoadedAt = new Date(gwBootMs + 2000).toISOString();
    const plReceiptFile = path.join(dir, 'plugin-runtime.json');
    await writeFile(plReceiptFile, JSON.stringify({
      observedAt: pluginLoadedAt,
      profiles: [{
        profile: 'libetech',
        pluginName: 'libetech-ai-os-bridge',
        loadedVersion: '0.3.7',
        loadedPath: bridgeDir,
        verificationMethod: 'runtime_receipt',
        duplicateDetected: false,
        observedAt: pluginLoadedAt,
        gatewayPid: mainPid,
        gatewayStartTime: mainStartTime,
      }],
    }), { mode: 0o600 });

    const mainProfiles = [
      'default', 'donhang', 'giaovan', 'hcns', 'kho', 'kinhdoanh',
      'libetech', 'marketing', 'tckt', 'thuky', 'xeca',
    ];
    const ibsTelegramProfiles = [
      'ibshi', 'ibshi-hcns', 'ibshi-kt', 'ibshi-sales', 'ibshi-sx',
      'ibshi-tb', 'ibshi-tckt', 'ibshi-tm', 'ibshiqaqc',
    ];

    const buildCustomGatewayJson = (opts: {
      pid: number;
      startTime: number;
      hermesHome: string;
      servedProfiles: string[];
      telegramProfiles: string[];
      disconnectedProfiles?: string[];
      updatedAt: string;
      gatewayState?: string;
    }) => {
      const disconnected = new Set(opts.disconnectedProfiles ?? []);
      const platforms: Record<string, Record<string, unknown>> = {};
      for (const prof of opts.telegramProfiles) {
        const key = prof === 'default' ? 'telegram' : `${prof}:telegram`;
        const isDown = disconnected.has(prof);
        platforms[key] = {
          state: isDown ? 'retrying' : 'connected',
          error_code: isDown ? 'NETWORK_ERROR' : null,
          error_message: null,
          needs_attention: isDown,
          retrying_since: isDown ? opts.updatedAt : null,
          updated_at: opts.updatedAt,
          writer_pid: opts.pid,
          writer_start_time: opts.startTime,
        };
      }
      return JSON.stringify({
        pid: opts.pid,
        kind: 'hermes-gateway',
        argv: ['/usr/bin/python3', '-m', 'gateway.run'],
        start_time: opts.startTime,
        hermes_home: opts.hermesHome,
        code_sha: 'bf0203a794a07aac3ff764972ab9087baa4e4f4e',
        code_version: '0.22.5',
        gateway_state: opts.gatewayState ?? 'running',
        exit_reason: null,
        restart_requested: false,
        active_agents: 0,
        active_work: null,
        served_profiles: opts.servedProfiles,
        parked_profiles: {},
        multiplex_standalone_reason: null,
        session_store: { status: 'ok' },
        platforms,
        updated_at: opts.updatedAt,
      });
    };

    const mainStateFile = path.join(dir, 'main_gateway_state.json');
    const ibsStateFile = path.join(dir, 'ibs_gateway_state.json');
    const writeHealthyTwoGateways = async () => {
      await writeFile(mainStateFile, buildCustomGatewayJson({
        pid: mainPid,
        startTime: mainStartTime,
        hermesHome: '/home/iptech/.hermes',
        servedProfiles: mainProfiles,
        telegramProfiles: mainProfiles,
        updatedAt: new Date(now.getTime() - 12_000).toISOString(),
      }), 'utf8');
      await chmod(mainStateFile, 0o664);

      // IBS gateway has `default` in served_profiles WITHOUT Telegram configured (must NOT be counted or flagged as duplicate!)
      await writeFile(ibsStateFile, buildCustomGatewayJson({
        pid: ibsPid,
        startTime: ibsStartTime,
        hermesHome: '/home/iptech/.hermes-ibs',
        servedProfiles: ['default', ...ibsTelegramProfiles],
        telegramProfiles: ibsTelegramProfiles,
        updatedAt: new Date(now.getTime() - 18_000).toISOString(),
      }), 'utf8');
      await chmod(ibsStateFile, 0o664);
    };
    await writeHealthyTwoGateways();

    const makeTwoGwUnits = (overrides?: {
      mainActive?: string;
      ibsActive?: string;
      mainPid?: number | null;
      ibsPid?: number | null;
    }) => async (unit: string) => {
      if (unit === 'hermes-gateway.service') {
        const st = overrides?.mainActive ?? 'active';
        return {
          loadState: 'loaded',
          activeState: st,
          subState: st === 'active' ? 'running' : 'dead',
          unitFileState: 'enabled',
          result: 'success',
          execMainStatus: 0,
          execMainExitTimestampUs: null,
          mainPid: overrides && 'mainPid' in overrides ? overrides.mainPid : (st === 'active' ? mainPid : 0),
          execMainStartTimestampUs: String(gwBootMs * 1000),
        };
      }
      if (unit === 'hermes-ibs-gateway.service') {
        const st = overrides?.ibsActive ?? 'active';
        return {
          loadState: 'loaded',
          activeState: st,
          subState: st === 'active' ? 'running' : 'dead',
          unitFileState: 'enabled',
          result: 'success',
          execMainStatus: 0,
          execMainExitTimestampUs: null,
          mainPid: overrides && 'ibsPid' in overrides ? overrides.ibsPid : (st === 'active' ? ibsPid : 0),
          execMainStartTimestampUs: String(gwBootMs * 1000),
        };
      }
      return makeMockUnits(now, 'not-found')(unit);
    };

    const runMulti = async (opts?: {
      gatewaysEnv?: string;
      units?: Parameters<typeof makeTwoGwUnits>[0];
      expectedProfiles?: string;
    }) => {
      const cfg = buildOpsCollectorConfigFromEnv({
        OPS_GATEWAY_UNIT: 'hermes-gateway.service',
        OPS_GATEWAYS: opts?.gatewaysEnv ?? `hermes-gateway.service=${mainStateFile}:11,hermes-ibs-gateway.service=${ibsStateFile}:9`,
        OPS_EXPECTED_PLUGIN_VERSION: '0.3.7',
        OPS_EXPECTED_PROFILES: opts?.expectedProfiles ?? '20',
        OPS_REMINDERS_EXPECTED: 'disabled',
        OPS_PLUGIN_RUNTIME_FILE: plReceiptFile,
        OPS_PLUGIN_SCAN_DIRS: `${bundledPluginsDir}:${userPluginsDir}`,
        OPS_OUTBOX_STATUS_FILE: fx.obFile,
        OPS_BACKUP_DIR: fx.bkDir,
      });
      const obs = await collectOpsObservations(cfg, {
        now: () => now,
        hostname: () => 'd1-ai1',
        readSystemdUnit: makeTwoGwUnits(opts?.units),
      });
      for (const o of obs) assertNoSecretsInObservation(o);
      return {
        obs,
        ev: evaluateOpsStatus(toRows(obs, now.toISOString()), new Date(dbNowMs + 5_000)),
      };
    };

    // 1) Two gateways healthy (11/11 + 9/9 = 20/20, comma-separated OPS_GATEWAYS) -> GREEN + exact per-gateway summary + FA #1 isolation
    const healthy = await runMulti();
    const gwObs = healthy.obs.find(o => o.kind === 'gateway')!;
    expect(gwObs.status).toBe('ok');
    expect(gwObs.summary).toBe('hermes-gateway 11/11 · hermes-ibs-gateway 9/9 · tổng 20/20');
    expect(healthy.ev.isGreen).toBe(true);
    expect(healthy.ev.overallStatus).toBe('ok');
    expect(healthy.ev.gateway.effectiveStatus).toBe('ok');
    expect(healthy.ev.gateway.connectedProfiles).toBe(20);
    expect(healthy.ev.gateway.expectedProfiles).toBe(20);
    expect(healthy.ev.gateway.measurementSource).toBe('hermes_gateway_multi_state');
    expect(healthy.ev.gateway.gateways).toHaveLength(2);
    expect(healthy.ev.gateway.gateways?.[0]).toMatchObject({ label: 'hermes-gateway', expectedProfiles: 11, connectedProfiles: 11, configuredProfiles: 11, status: 'ok' });
    expect(healthy.ev.gateway.gateways?.[1]).toMatchObject({ label: 'hermes-ibs-gateway', expectedProfiles: 9, connectedProfiles: 9, configuredProfiles: 9, status: 'ok' });
    expect(healthy.ev.plugins.effectiveStatus).toBe('ok');
    // FA #1: observation payload MUST NOT persist IBS HI profile rosters or hermes_home
    const serializedGwPayload = JSON.stringify(gwObs.payload);
    for (const ibsName of ibsTelegramProfiles) {
      expect(serializedGwPayload).not.toContain(ibsName);
    }
    expect(serializedGwPayload).not.toContain('.hermes-ibs');

    // End-to-end DB write + OpsStatusService.snapshot stays GREEN
    await writeOpsObservations(h.operator, ids.tenant, healthy.obs);
    const snap = await new OpsStatusService(h.db).snapshot(adminPrincipal, { now: new Date(dbNowMs + 5_000) });
    expect(snap.isGreen).toBe(true);
    expect(snap.gateway.summary).toBe('hermes-gateway 11/11 · hermes-ibs-gateway 9/9 · tổng 20/20');
    expect(snap.gateway.gateways?.map(g => `${g.label} ${g.connectedProfiles}/${g.expectedProfiles}`)).toEqual([
      'hermes-gateway 11/11',
      'hermes-ibs-gateway 9/9',
    ]);

    // 1b) Newline-separated OPS_GATEWAYS works identically
    const newlineRes = await runMulti({
      gatewaysEnv: `hermes-gateway.service=${mainStateFile}:11\nhermes-ibs-gateway.service=${ibsStateFile}:9\n`,
    });
    expect(newlineRes.ev.isGreen).toBe(true);
    expect(newlineRes.ev.gateway.connectedProfiles).toBe(20);

    // 2) One gateway inactive -> «chưa đo» (unmeasured), NEVER green (test BOTH gateway 2 inactive AND gateway 1 inactive)
    const gw2Inactive = await runMulti({ units: { ibsActive: 'inactive' } });
    expect(gw2Inactive.obs.find(o => o.kind === 'gateway')?.status).toBe('unmeasured');
    expect(gw2Inactive.ev.isGreen).toBe(false);
    expect(gw2Inactive.ev.gateway.effectiveStatus).toBe('unmeasured');
    expect(gw2Inactive.ev.gateway.label).toContain('chưa đo');
    expect(gw2Inactive.ev.gateway.connectedProfiles).toBeNull();
    expect(gw2Inactive.ev.gateway.summary).toContain('hermes-ibs-gateway chưa đo');
    // Primary gateway is still active -> libetech plugin check remains independently verified
    expect(gw2Inactive.ev.plugins.effectiveStatus).toBe('ok');

    const gw1Inactive = await runMulti({ units: { mainActive: 'inactive' } });
    expect(gw1Inactive.ev.isGreen).toBe(false);
    expect(gw1Inactive.ev.gateway.effectiveStatus).toBe('unmeasured');
    expect(gw1Inactive.ev.gateway.label).toContain('chưa đo');
    expect(gw1Inactive.ev.plugins.effectiveStatus).toBe('unmeasured');

    // 3) PID mismatch on gateway 2 -> «chưa đo» (unmeasured), NEVER green
    const gw2PidMismatch = await runMulti({ units: { ibsPid: ibsPid + 777 } });
    expect(gw2PidMismatch.obs.find(o => o.kind === 'gateway')?.status).toBe('unmeasured');
    expect(gw2PidMismatch.ev.isGreen).toBe(false);
    expect(gw2PidMismatch.ev.gateway.effectiveStatus).toBe('unmeasured');
    expect(gw2PidMismatch.ev.gateway.label).toContain('chưa đo');
    expect(gw2PidMismatch.ev.gateway.connectedProfiles).toBeNull();
    expect(gw2PidMismatch.ev.gateway.summary).toContain('PID tệp');

    // 3b) Same PID reported by both gateways -> «chưa đo» (anti-double-count), NEVER green
    await writeFile(ibsStateFile, buildCustomGatewayJson({
      pid: mainPid,
      startTime: ibsStartTime,
      hermesHome: '/home/iptech/.hermes-ibs',
      servedProfiles: ['default', ...ibsTelegramProfiles],
      telegramProfiles: ibsTelegramProfiles,
      updatedAt: now.toISOString(),
    }), 'utf8');
    await chmod(ibsStateFile, 0o664);
    const samePidRes = await runMulti({ units: { ibsPid: mainPid } });
    expect(samePidRes.ev.isGreen).toBe(false);
    expect(samePidRes.ev.gateway.effectiveStatus).toBe('unmeasured');
    await writeHealthyTwoGateways();

    // 3c) Symlink or stale updated_at on gateway 2 -> «chưa đo», NEVER green
    const ibsSymlink = path.join(dir, 'ibs_symlink.json');
    await symlink(ibsStateFile, ibsSymlink);
    const symRes = await runMulti({
      gatewaysEnv: `hermes-gateway.service=${mainStateFile}:11,hermes-ibs-gateway.service=${ibsSymlink}:9`,
    });
    expect(symRes.ev.isGreen).toBe(false);
    expect(symRes.ev.gateway.effectiveStatus).toBe('unmeasured');

    await writeFile(ibsStateFile, buildCustomGatewayJson({
      pid: ibsPid,
      startTime: ibsStartTime,
      hermesHome: '/home/iptech/.hermes-ibs',
      servedProfiles: ['default', ...ibsTelegramProfiles],
      telegramProfiles: ibsTelegramProfiles,
      updatedAt: new Date(now.getTime() - 20 * 60 * 1000).toISOString(),
    }), 'utf8');
    await chmod(ibsStateFile, 0o664);
    const staleGw2 = await runMulti();
    expect(staleGw2.ev.isGreen).toBe(false);
    expect(staleGw2.ev.gateway.effectiveStatus).toBe('unmeasured');
    await writeHealthyTwoGateways();

    // 4) Duplicate Telegram profile name across the two gateways -> NOT green, FA #1 (H5): count ONLY, NEVER store/emit profile names!
    await writeFile(ibsStateFile, buildCustomGatewayJson({
      pid: ibsPid,
      startTime: ibsStartTime,
      hermesHome: '/home/iptech/.hermes-ibs',
      servedProfiles: ['default', 'libetech', ...ibsTelegramProfiles.slice(1)],
      telegramProfiles: ['libetech', ...ibsTelegramProfiles.slice(1)],
      updatedAt: now.toISOString(),
    }), 'utf8');
    await chmod(ibsStateFile, 0o664);
    const dupProfileRes = await runMulti();
    const dupGwObs = dupProfileRes.obs.find(o => o.kind === 'gateway')!;
    expect(dupProfileRes.ev.isGreen).toBe(false);
    expect(dupProfileRes.ev.gateway.effectiveStatus).toBe('warn');
    expect(dupProfileRes.ev.gateway.duplicateProfilesDetected).toBe(true);
    expect(dupProfileRes.ev.gateway.connectedProfiles).toBeNull();
    expect(dupGwObs.payload.duplicateProfileCount).toBe(1);
    expect(dupProfileRes.ev.gateway.summary).toContain('Trùng 1 tên hồ sơ Telegram');
    // H5: NEVER leak the duplicate profile name into summary or DB payload
    expect(dupProfileRes.ev.gateway.summary).not.toContain('libetech');
    expect(JSON.stringify(dupGwObs.payload)).not.toContain('libetech');
    for (const ibsName of ibsTelegramProfiles) {
      expect(dupProfileRes.ev.gateway.summary).not.toContain(ibsName);
      expect(JSON.stringify(dupGwObs.payload)).not.toContain(ibsName);
    }
    // Evaluator defense-in-depth: even a forged DB row with status='ok' + duplicateProfilesDetected=true stays warn (NOT green)
    const forgedDup = evaluateOpsStatus(
      toRows(
        dupProfileRes.obs.map(o => (o.kind === 'gateway' ? { ...o, status: 'ok' as const, payload: { ...o.payload, connectedProfiles: 20 } } : o)),
        now.toISOString(),
      ),
      new Date(dbNowMs + 5_000),
    );
    expect(forgedDup.isGreen).toBe(false);
    expect(forgedDup.gateway.effectiveStatus).toBe('warn');
    expect(forgedDup.gateway.connectedProfiles).toBeNull();
    await writeHealthyTwoGateways();

    // 4b) H1 regressions: exact per-gateway + total equality (12+8, 11+10=21, 10+9=19, 11/12 configured -> ALL NOT green; 11+9 -> green)
    // Case 12+8 (=20 total, wrong split: main +1, ibs -1) -> warn, NOT green (collector & forged evaluator!)
    await writeFile(mainStateFile, buildCustomGatewayJson({
      pid: mainPid,
      startTime: mainStartTime,
      hermesHome: '/home/iptech/.hermes',
      servedProfiles: [...mainProfiles, 'extra-main'],
      telegramProfiles: [...mainProfiles, 'extra-main'],
      updatedAt: now.toISOString(),
    }), 'utf8');
    await chmod(mainStateFile, 0o664);
    await writeFile(ibsStateFile, buildCustomGatewayJson({
      pid: ibsPid,
      startTime: ibsStartTime,
      hermesHome: '/home/iptech/.hermes-ibs',
      servedProfiles: ['default', ...ibsTelegramProfiles.slice(0, 8)],
      telegramProfiles: ibsTelegramProfiles.slice(0, 8),
      updatedAt: now.toISOString(),
    }), 'utf8');
    await chmod(ibsStateFile, 0o664);
    const split12_8 = await runMulti();
    expect(split12_8.obs.find(o => o.kind === 'gateway')?.status).toBe('warn');
    expect(split12_8.ev.isGreen).toBe(false);
    expect(split12_8.ev.gateway.effectiveStatus).toBe('warn');
    expect(split12_8.ev.gateway.connectedProfiles).toBe(20);
    expect(split12_8.ev.gateway.summary).toContain('hermes-gateway 12/11');
    expect(split12_8.ev.gateway.summary).toContain('hermes-ibs-gateway 8/9');
    // Forged DB row trying to mark 12+8 as status='ok' MUST STILL be downgraded to warn by evaluateGateway!
    const forged12_8 = evaluateOpsStatus(
      toRows(
        split12_8.obs.map(o => (o.kind === 'gateway' ? { ...o, status: 'ok' as const, summary: 'ok' } : o)),
        now.toISOString(),
      ),
      new Date(dbNowMs + 5_000),
    );
    expect(forged12_8.isGreen).toBe(false);
    expect(forged12_8.gateway.effectiveStatus).toBe('warn');
    expect(forged12_8.gateway.reasons.join(' ')).toContain('hermes-gateway 12/11');
    expect(forged12_8.gateway.reasons.join(' ')).toContain('hermes-ibs-gateway 8/9');
    // Forged DB row omitting per-gateway expectedProfiles on 2 scopes MUST fail closed to unmeasured!
    const forgedNoScopeExp = evaluateOpsStatus(
      toRows(
        split12_8.obs.map(o => {
          if (o.kind !== 'gateway') return o;
          const strippedScopes = (o.payload.gatewayScopes as Array<Record<string, unknown>>).map(sc => {
            const copy = { ...sc };
            delete copy.expectedProfiles;
            return copy;
          });
          return { ...o, status: 'ok' as const, payload: { ...o.payload, gatewayScopes: strippedScopes } };
        }),
        now.toISOString(),
      ),
      new Date(dbNowMs + 5_000),
    );
    expect(forgedNoScopeExp.isGreen).toBe(false);
    expect(forgedNoScopeExp.gateway.effectiveStatus).toBe('unmeasured');

    // Case 11+10 (=21 total, over expected!) -> warn, NOT green (collector & forged evaluator!)
    await writeHealthyTwoGateways();
    await writeFile(ibsStateFile, buildCustomGatewayJson({
      pid: ibsPid,
      startTime: ibsStartTime,
      hermesHome: '/home/iptech/.hermes-ibs',
      servedProfiles: ['default', ...ibsTelegramProfiles, 'ibshi-extra'],
      telegramProfiles: [...ibsTelegramProfiles, 'ibshi-extra'],
      updatedAt: now.toISOString(),
    }), 'utf8');
    await chmod(ibsStateFile, 0o664);
    const over11_10 = await runMulti();
    expect(over11_10.obs.find(o => o.kind === 'gateway')?.status).toBe('warn');
    expect(over11_10.ev.isGreen).toBe(false);
    expect(over11_10.ev.gateway.effectiveStatus).toBe('warn');
    expect(over11_10.ev.gateway.connectedProfiles).toBe(21);
    expect(over11_10.ev.gateway.summary).toContain('hermes-ibs-gateway 10/9');
    expect(over11_10.ev.gateway.summary).toContain('tổng 21/20');
    const forged11_10 = evaluateOpsStatus(
      toRows(
        over11_10.obs.map(o => (o.kind === 'gateway' ? { ...o, status: 'ok' as const, summary: 'ok' } : o)),
        now.toISOString(),
      ),
      new Date(dbNowMs + 5_000),
    );
    expect(forged11_10.isGreen).toBe(false);
    expect(forged11_10.gateway.effectiveStatus).toBe('warn');

    // Case 10+9 (=19 total, main missing 1) -> warn, NOT green
    await writeHealthyTwoGateways();
    await writeFile(mainStateFile, buildCustomGatewayJson({
      pid: mainPid,
      startTime: mainStartTime,
      hermesHome: '/home/iptech/.hermes',
      servedProfiles: mainProfiles,
      telegramProfiles: mainProfiles,
      disconnectedProfiles: ['xeca'],
      updatedAt: now.toISOString(),
    }), 'utf8');
    await chmod(mainStateFile, 0o664);
    const under10_9 = await runMulti();
    expect(under10_9.ev.isGreen).toBe(false);
    expect(under10_9.ev.gateway.effectiveStatus).toBe('warn');
    expect(under10_9.ev.gateway.connectedProfiles).toBe(19);
    expect(under10_9.ev.gateway.summary).toContain('hermes-gateway 10/11');
    expect(under10_9.ev.gateway.summary).toContain('tổng 19/20');

    // Restore 11+9 -> GREEN again
    await writeHealthyTwoGateways();
    const backTo11_9 = await runMulti();
    expect(backTo11_9.ev.isGreen).toBe(true);
    expect(backTo11_9.ev.gateway.effectiveStatus).toBe('ok');
    expect(backTo11_9.ev.gateway.summary).toBe('hermes-gateway 11/11 · hermes-ibs-gateway 9/9 · tổng 20/20');

    // 4c) H1 + H2 parser strictness:
    // - OPS_GATEWAYS set-but-empty ("", "   ") MUST return config error (unmeasured), NEVER fall back to legacy!
    // - Relative paths MUST fail closed
    // - >=2 gateways missing :<N> MUST fail closed
    // - Sum of per-gateway expectations != OPS_EXPECTED_PROFILES MUST fail closed
    for (const badEnv of [
      '',
      '   ',
      'hermes-gateway.service=relative/gateway_state.json:20',
      `hermes-gateway.service=./main.json:11,hermes-ibs-gateway.service=${ibsStateFile}:9`,
      `hermes-gateway.service=${mainStateFile},hermes-ibs-gateway.service=${ibsStateFile}`,
      `hermes-gateway.service=${mainStateFile}:11,hermes-ibs-gateway.service=${ibsStateFile}`,
      `hermes-gateway.service=${mainStateFile}:0,hermes-ibs-gateway.service=${ibsStateFile}:20`,
      `hermes-gateway.service=${mainStateFile}:abc,hermes-ibs-gateway.service=${ibsStateFile}:9`,
      'hermes-gateway.service=/tmp/a.json:11,hermes-ibs-gateway.service=<đường_tệp_gateway_state_ibs>:9',
      'bad_no_equals',
      `hermes-gateway.service=${mainStateFile}:11,hermes-gateway=${ibsStateFile}:9`,
      `hermes-gateway.service=${mainStateFile}:11,hermes-ibs-gateway.service=${mainStateFile}:9`,
    ]) {
      expect(parseOpsGatewaysEnv(badEnv).error, JSON.stringify(badEnv)).not.toBeNull();
      const badRes = await runMulti({ gatewaysEnv: badEnv });
      expect(badRes.ev.isGreen, JSON.stringify(badEnv)).toBe(false);
      expect(badRes.ev.gateway.effectiveStatus, JSON.stringify(badEnv)).toBe('unmeasured');
    }

    // H2 explicit non-fallback check: OPS_GATEWAYS="" with valid OPS_HERMES_GATEWAY_STATE_FILE STILL stays unmeasured!
    const emptyNoFallbackCfg = buildOpsCollectorConfigFromEnv({
      OPS_GATEWAYS: '',
      OPS_GATEWAY_UNIT: 'hermes-gateway.service',
      OPS_HERMES_GATEWAY_STATE_FILE: mainStateFile,
      OPS_EXPECTED_PLUGIN_VERSION: '0.3.7',
      OPS_EXPECTED_PROFILES: '11',
      OPS_REMINDERS_EXPECTED: 'disabled',
      OPS_PLUGIN_RUNTIME_FILE: plReceiptFile,
      OPS_PLUGIN_SCAN_DIRS: `${bundledPluginsDir}:${userPluginsDir}`,
      OPS_OUTBOX_STATUS_FILE: fx.obFile,
      OPS_BACKUP_DIR: fx.bkDir,
    });
    expect(emptyNoFallbackCfg.gatewaysConfigError).toContain('rỗng');
    const emptyNoFallbackObs = await collectOpsObservations(emptyNoFallbackCfg, {
      now: () => now,
      hostname: () => 'd1-ai1',
      readSystemdUnit: makeTwoGwUnits(),
    });
    const emptyNoFallbackEv = evaluateOpsStatus(toRows(emptyNoFallbackObs, now.toISOString()), new Date(dbNowMs + 5_000));
    expect(emptyNoFallbackEv.isGreen).toBe(false);
    expect(emptyNoFallbackEv.gateway.effectiveStatus).toBe('unmeasured');

    // H1 sum-mismatch: 11+9 (=20) while OPS_EXPECTED_PROFILES=21 -> unmeasured (NOT green)
    const sumMismatchRes = await runMulti({ expectedProfiles: '21' });
    expect(sumMismatchRes.ev.isGreen).toBe(false);
    expect(sumMismatchRes.ev.gateway.effectiveStatus).toBe('unmeasured');

    // 5) Backward compatibility:
    // 5a) Single-gateway OPS_GATEWAYS without :<N> stays supported (uses OPS_EXPECTED_PROFILES)
    const legacyStateFile = path.join(dir, 'legacy_single_20.json');
    await writeFile(legacyStateFile, JSON.stringify(buildHermesGatewayState({
      pid: mainPid,
      startTime: mainStartTime,
      updatedAt: now.toISOString(),
      connectedCount: 20,
    })), 'utf8');
    await chmod(legacyStateFile, 0o664);
    const singleOpsGatewaysRes = await runMulti({
      gatewaysEnv: `hermes-gateway.service=${legacyStateFile}`,
      expectedProfiles: '20',
    });
    expect(singleOpsGatewaysRes.ev.isGreen).toBe(true);
    expect(singleOpsGatewaysRes.ev.gateway.connectedProfiles).toBe(20);

    // 5b) OPS_GATEWAYS unset (absent from env) falls back cleanly to legacy OPS_GATEWAY_UNIT + OPS_HERMES_GATEWAY_STATE_FILE
    const legacyCfg = buildOpsCollectorConfigFromEnv({
      OPS_GATEWAY_UNIT: 'hermes-gateway.service',
      OPS_HERMES_GATEWAY_STATE_FILE: legacyStateFile,
      OPS_EXPECTED_PLUGIN_VERSION: '0.3.7',
      OPS_EXPECTED_PROFILES: '20',
      OPS_REMINDERS_EXPECTED: 'disabled',
      OPS_PLUGIN_RUNTIME_FILE: plReceiptFile,
      OPS_PLUGIN_SCAN_DIRS: `${bundledPluginsDir}:${userPluginsDir}`,
      OPS_OUTBOX_STATUS_FILE: fx.obFile,
      OPS_BACKUP_DIR: fx.bkDir,
    });
    expect(legacyCfg.gateways).toBeUndefined();
    expect(legacyCfg.gatewaysConfigError).toBeNull();
    const legacyObs = await collectOpsObservations(legacyCfg, {
      now: () => now,
      hostname: () => 'd1-ai1',
      readSystemdUnit: makeTwoGwUnits(),
    });
    const legacyEv = evaluateOpsStatus(toRows(legacyObs, now.toISOString()), new Date(dbNowMs + 5_000));
    expect(legacyEv.isGreen).toBe(true);
    expect(legacyEv.gateway.measurementSource).toBe('hermes_gateway_state');
    expect(legacyEv.gateway.connectedProfiles).toBe(20);

    // 6) Deploy templates document OPS_GATEWAYS with :11 / :9 and preserve sandbox read access under /home/iptech
    const envExample = await readFile(path.join(process.cwd(), 'deploy/ops-observe.env.example'), 'utf8');
    const unitFile = await readFile(path.join(process.cwd(), 'deploy/libetech-ai-os-ops-observe.service'), 'utf8');
    expect(envExample).toContain('OPS_GATEWAYS=');
    expect(envExample).toContain(':11,');
    expect(envExample).toContain(':9');
    expect(envExample).toContain('OPS_EXPECTED_PROFILES=20');
    expect(unitFile).toContain('OPS_GATEWAYS');
    expect(unitFile).not.toMatch(/^\s*ProtectHome\s*=/m);
  });
});

describe('GV-11 V4 B2: evaluateBackup restore-receipt rules (8-day window & exact archive match)', () => {
  let tmpDir: string;

  beforeAll(async () => {
    tmpDir = await mkdtemp(path.join(tmpdir(), 'libetech-v4-b2-'));
  });

  afterAll(async () => {
    if (tmpDir) await rm(tmpDir, { recursive: true, force: true });
  });

  const makeMockUnits = (now: Date) => async (unit: string) => {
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

  function toRows(
    obs: {
      runId: string;
      observedAt: string;
      collectorHost: string;
      collectorVersion: string;
      kind: 'gateway' | 'plugin_runtime' | 'outbox' | 'reminders' | 'backup';
      targetKey: string;
      status: 'ok' | 'warn' | 'error' | 'disabled' | 'unmeasured';
      summary: string;
      payload: Record<string, unknown>;
    }[],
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

  test('passed=false for EXACT latest archive (within 8d) warns; >8d receipt or DIFFERENT archive does NOT downgrade green', async () => {
    const { collectOpsObservations } = await import('../src/server/ops-observer');
    const { evaluateOpsStatus, DEFAULT_OPS_THRESHOLDS } = await import('../src/server/ops-status');

    expect(DEFAULT_OPS_THRESHOLDS.backupVerifyMaxAgeSeconds).toBe(8 * 24 * 3600);

    const now = new Date('2026-12-07T04:00:00.000Z');
    const fxDir = path.join(tmpDir, 'fx');
    const bkDir = path.join(fxDir, 'backups');
    await mkdir(bkDir, { recursive: true, mode: 0o700 });
    const gwFile = path.join(fxDir, 'gw.json');
    const plFile = path.join(fxDir, 'pl.json');
    const obFile = path.join(fxDir, 'ob.json');
    const receiptFile = path.join(bkDir, 'latest-restore-receipt.json');

    await writeFile(gwFile, JSON.stringify({ connectedProfiles: 20, expectedProfiles: 20, observedAt: now.toISOString() }), { mode: 0o600 });
    await writeFile(plFile, JSON.stringify({
      observedAt: now.toISOString(),
      profiles: [{ profile: 'libetech', pluginName: 'libetech-ai-os-bridge', loadedVersion: '0.3.7', verificationMethod: 'runtime_probe', duplicateDetected: false }],
    }), { mode: 0o600 });
    await writeFile(obFile, JSON.stringify({ observedAt: now.toISOString(), pendingCount: 0, uncertainCount: 0, deadCount: 0 }), { mode: 0o600 });

    const latestName = 'libetech-ai-os-20261207T023000Z.dump';
    const archiveBytes = Buffer.alloc(4096, 11);
    const archiveSha = createHash('sha256').update(archiveBytes).digest('hex');
    const latestPath = path.join(bkDir, latestName);
    await writeFile(latestPath, archiveBytes, { mode: 0o600 });
    await utimes(latestPath, now, now);
    await writeFile(latestPath + '.sha256', `${archiveSha}  ${latestName}\n`, { mode: 0o600 });

    const collectAndEval = async () => {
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
        backupDir: bkDir,
        backupVerifyReceiptFile: receiptFile,
      }, { now: () => now, hostname: () => 'd1-ai1', readSystemdUnit: makeMockUnits(now) });
      return {
        obs,
        ev: evaluateOpsStatus(toRows(obs, now.toISOString()), new Date(now.getTime() + 10_000)),
      };
    };

    // 1. Fresh passed=false for EXACT latest archive -> WARN (NOT green)
    await writeFile(receiptFile, JSON.stringify({
      verifiedAt: new Date(now.getTime() - 3600_000).toISOString(),
      archiveName: latestName,
      archiveSha256: archiveSha,
      passed: false,
    }), { mode: 0o600 });
    const failedLatest = await collectAndEval();
    expect(failedLatest.obs.find(o => o.kind === 'backup')?.status).toBe('warn');
    expect(failedLatest.ev.backup.effectiveStatus).toBe('warn');
    expect(failedLatest.ev.isGreen).toBe(false);

    // Pure evaluator also warns on passed=false for exact latest archive even if collector wrote status='ok'
    const forcedOkRows = toRows(
      failedLatest.obs.map(o => (o.kind === 'backup' ? { ...o, status: 'ok' as const } : o)),
      now.toISOString(),
    );
    const evForced = evaluateOpsStatus(forcedOkRows, new Date(now.getTime() + 10_000));
    expect(evForced.backup.effectiveStatus).toBe('warn');
    expect(evForced.isGreen).toBe(false);

    // 2. Receipt older than 8 days (9 days old) -> informational ONLY, does NOT downgrade green
    const nineDaysAgo = new Date(now.getTime() - 9 * 24 * 3600 * 1000).toISOString();
    await writeFile(receiptFile, JSON.stringify({
      verifiedAt: nineDaysAgo,
      archiveName: latestName,
      archiveSha256: archiveSha,
      passed: false,
    }), { mode: 0o600 });
    const staleFailed = await collectAndEval();
    expect(staleFailed.ev.backup.effectiveStatus).toBe('ok');
    expect(staleFailed.ev.backup.restoreReceiptStale).toBe(true);
    expect(staleFailed.ev.isGreen).toBe(true);

    // 3. Receipt for a DIFFERENT archive (e.g. Sunday's dump on Monday, even if passed=false) -> informational ONLY, stays GREEN, restoreVerified=null
    const prevName = 'libetech-ai-os-20261206T023000Z.dump';
    await writeFile(receiptFile, JSON.stringify({
      verifiedAt: new Date(now.getTime() - 24 * 3600 * 1000).toISOString(),
      archiveName: prevName,
      archiveSha256: 'b'.repeat(64),
      passed: false,
    }), { mode: 0o600 });
    const diffArchiveFailed = await collectAndEval();
    expect(diffArchiveFailed.ev.backup.effectiveStatus).toBe('ok');
    expect(diffArchiveFailed.ev.backup.restoreVerified).toBeNull();
    expect(diffArchiveFailed.ev.backup.matchedTables).toBeNull();
    expect(diffArchiveFailed.ev.backup.restoreReceiptArchiveName).toBe(prevName);
    expect(diffArchiveFailed.ev.backup.restoreReceiptPassed).toBe(false);
    expect(diffArchiveFailed.ev.isGreen).toBe(true);

    // 4 (S4): Receipt for a DIFFERENT archive A with passed=true while latest is B ->
    // stays GREEN, restoreVerified === null, matchedTables === null, restoreReceiptArchiveName === A, restoreReceiptPassed === true
    await writeFile(receiptFile, JSON.stringify({
      verifiedAt: new Date(now.getTime() - 24 * 3600 * 1000).toISOString(),
      archiveName: prevName,
      archiveSha256: 'b'.repeat(64),
      passed: true,
      matchedTables: 42,
    }), { mode: 0o600 });
    const diffArchivePassed = await collectAndEval();
    const diffObsBackup = diffArchivePassed.obs.find(o => o.kind === 'backup')!;
    expect(diffObsBackup.payload.restoreVerified).toBeNull();
    expect(diffObsBackup.payload.matchedTables).toBeNull();
    expect(diffObsBackup.payload.restoreReceiptArchiveName).toBe(prevName);
    expect(diffObsBackup.payload.restoreReceiptPassed).toBe(true);
    expect(diffArchivePassed.ev.backup.effectiveStatus).toBe('ok');
    expect(diffArchivePassed.ev.backup.restoreVerified).toBeNull();
    expect(diffArchivePassed.ev.backup.matchedTables).toBeNull();
    expect(diffArchivePassed.ev.backup.restoreReceiptArchiveName).toBe(prevName);
    expect(diffArchivePassed.ev.backup.restoreReceiptPassed).toBe(true);
    expect(diffArchivePassed.ev.isGreen).toBe(true);

    // 4b (T1): Receipt with SAME filename as latest B but DIFFERENT SHA -> ALWAYS WARN (isGreen=false), regardless of age
    await writeFile(receiptFile, JSON.stringify({
      verifiedAt: new Date(now.getTime() - 300_000).toISOString(),
      archiveName: latestName,
      archiveSha256: 'e'.repeat(64),
      passed: true,
      matchedTables: 42,
    }), { mode: 0o600 });
    const wrongShaReceipt = await collectAndEval();
    const wrongShaObs = wrongShaReceipt.obs.find(o => o.kind === 'backup')!;
    expect(wrongShaObs.status).toBe('warn');
    expect(wrongShaObs.summary).toContain('Biên nhận phục hồi thử cùng tên nhưng SHA-256 khác bản đang có');
    expect(wrongShaObs.payload.restoreVerified).toBeNull();
    expect(wrongShaObs.payload.matchedTables).toBeNull();
    expect(wrongShaObs.payload.restoreReceiptShaMismatch).toBe(true);
    expect(wrongShaReceipt.ev.backup.effectiveStatus).toBe('warn');
    expect(wrongShaReceipt.ev.backup.restoreVerified).toBeNull();
    expect(wrongShaReceipt.ev.backup.matchedTables).toBeNull();
    expect(wrongShaReceipt.ev.backup.restoreReceiptShaMismatch).toBe(true);
    expect(wrongShaReceipt.ev.isGreen).toBe(false);

    // 4c (T1): Same-name SHA mismatch STILL warns even when receipt is >8 days old (stale)
    await writeFile(receiptFile, JSON.stringify({
      verifiedAt: nineDaysAgo,
      archiveName: latestName,
      archiveSha256: 'e'.repeat(64),
      passed: true,
      matchedTables: 42,
    }), { mode: 0o600 });
    const staleWrongSha = await collectAndEval();
    expect(staleWrongSha.obs.find(o => o.kind === 'backup')?.status).toBe('warn');
    expect(staleWrongSha.ev.backup.effectiveStatus).toBe('warn');
    expect(staleWrongSha.ev.backup.restoreReceiptShaMismatch).toBe(true);
    expect(staleWrongSha.ev.isGreen).toBe(false);

    // 4d (T1): Pure evaluateOpsStatus defense-in-depth — payload with restoreReceiptArchiveName===archiveName & restoreReceiptMatchesLatest===false (even if status='ok' and restoreReceiptShaMismatch omitted) -> WARN, NEVER green
    const forgedSameNameNoFlag = toRows(
      wrongShaReceipt.obs.map(o => {
        if (o.kind !== 'backup') return o;
        const payload = { ...o.payload };
        delete payload.restoreReceiptShaMismatch;
        return { ...o, status: 'ok' as const, payload };
      }),
      now.toISOString(),
    );
    const evForged = evaluateOpsStatus(forgedSameNameNoFlag, new Date(now.getTime() + 10_000));
    expect(evForged.backup.effectiveStatus).toBe('warn');
    expect(evForged.backup.restoreReceiptShaMismatch).toBe(true);
    expect(evForged.isGreen).toBe(false);

    // 5. Receipt for EXACT latest archive (matching name + SHA) with passed=true -> GREEN & restoreVerified=true
    await writeFile(receiptFile, JSON.stringify({
      verifiedAt: new Date(now.getTime() - 300_000).toISOString(),
      archiveName: latestName,
      archiveSha256: archiveSha,
      passed: true,
      matchedTables: 42,
    }), { mode: 0o600 });
    const passedLatest = await collectAndEval();
    expect(passedLatest.ev.backup.effectiveStatus).toBe('ok');
    expect(passedLatest.ev.backup.restoreVerified).toBe(true);
    expect(passedLatest.ev.backup.matchedTables).toBe(42);
    expect(passedLatest.ev.backup.restoreReceiptStale).toBe(false);
    expect(passedLatest.ev.isGreen).toBe(true);
  });
});
