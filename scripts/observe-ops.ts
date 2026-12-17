import { pooledDatabase } from '../src/server/db';
import {
  buildOpsCollectorConfigFromEnv,
  collectOpsObservations,
  writeOpsObservations,
} from '../src/server/ops-observer';

// Operational status observer pass (GIAO VIỆC 11 · V2).
// Login: libetech_ops_observer_svc (OPS_OBSERVER_DATABASE_URL), which holds INSERT-only privilege on ops.observations.
// Never enables reminders (031), never prints connection strings, tokens, passwords, or chat IDs.
// Pass --dry-run to print sanitized observation counts & statuses without writing to PostgreSQL.
const dryRun = process.argv.includes('--dry-run');
const url = process.env.OPS_OBSERVER_DATABASE_URL;
const tenantId = process.env.LIBETECH_TENANT_ID;
const config = buildOpsCollectorConfigFromEnv(process.env);

async function main(): Promise<void> {
  if (!dryRun && process.env.LIBETECH_DEMO === '1') {
    throw new Error('OPS observer refuses to run with LIBETECH_DEMO=1.');
  }
  // performance.now() counts from Node startup, including module loading.
  // Keep the last 5s of TimeoutStartSec=45 free of optional collection.
  const observations = await collectOpsObservations(config, { collectionDeadlineMs: 45_000 - 5_000 });
  const statuses = Object.fromEntries(observations.map(o => [`${o.kind}:${o.targetKey}`, o.status]));

  if (dryRun) {
    console.log(JSON.stringify({
      event: 'ops_observe_dry_run',
      runId: observations[0]?.runId ?? null,
      host: observations[0]?.collectorHost ?? null,
      count: observations.length,
      statuses,
    }));
    return;
  }

  if (!url || !tenantId) {
    throw new Error('OPS_OBSERVER_DATABASE_URL and LIBETECH_TENANT_ID are required; use the single-table libetech_ops_observer_svc login, never web or migration.');
  }

  const db = pooledDatabase(url, true);
  try {
    const written = await writeOpsObservations(db, tenantId, observations);
    console.log(JSON.stringify({
      event: 'ops_observe_done',
      runId: observations[0]?.runId ?? null,
      host: observations[0]?.collectorHost ?? null,
      recorded: written,
      statuses,
    }));
  } finally {
    await db.close();
  }
}

main().catch(error => {
  console.error(JSON.stringify({
    level: 'error',
    event: 'ops_observe_failed',
    errorType: error instanceof Error ? error.name : 'unknown',
  }));
  process.exitCode = 1;
});
