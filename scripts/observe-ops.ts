import { writeSync } from 'node:fs';
import { pooledDatabase } from '../src/server/db';
import {
  buildOpsCollectorConfigFromEnv,
  collectOpsObservations,
  runOpsPass,
  OpsPassTimeout,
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
  if (!dryRun && (!url || !tenantId)) {
    throw new Error('OPS_OBSERVER_DATABASE_URL and LIBETECH_TENANT_ID are required');
  }
  const {observations, recorded} = await runOpsPass(
    collectionDeadlineMs => collectOpsObservations(config, {collectionDeadlineMs}),
    dryRun ? undefined : {open: () => pooledDatabase(url!, true), tenantId: tenantId!},
  );
  const statuses = Object.fromEntries(observations.map(o => [`${o.kind}:${o.targetKey}`, o.status]));
  console.log(JSON.stringify({
    event: dryRun ? 'ops_observe_dry_run' : 'ops_observe_done',
    runId: observations[0]?.runId ?? null,
    host: observations[0]?.collectorHost ?? null,
    ...(dryRun ? {count: observations.length} : {recorded}),
    statuses,
  }));
}

main().catch(error => {
  // Kill this one-shot process on deadline. A rejected promise by itself
  // leaves pg sockets, outstanding file reads and child handles alive.
  const detail = error instanceof OpsPassTimeout ? {phase: error.phase} : {};
  writeSync(2, JSON.stringify({
    level: 'error',
    event: 'ops_observe_failed',
    errorType: error instanceof Error ? error.name : 'unknown',
    ...detail,
  }) + '\n');
  process.exit(1);
});
