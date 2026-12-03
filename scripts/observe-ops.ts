import { pooledDatabase } from '../src/server/db';
import { collectOpsObservations, writeOpsObservations, type OpsCollectorConfig } from '../src/server/ops-observer';

// Operational status observer pass (GIAO VIỆC 11 · V2).
// Login: libetech_ops_observer_svc (OPS_OBSERVER_DATABASE_URL), which holds INSERT-only privilege on ops.observations.
// Never enables reminders (031), never prints connection strings, tokens, passwords, or chat IDs.
// Pass --dry-run to print sanitized observation counts & statuses without writing to PostgreSQL.
const dryRun = process.argv.includes('--dry-run');
const url = process.env.OPS_OBSERVER_DATABASE_URL;
const tenantId = process.env.LIBETECH_TENANT_ID;

const expectedProfilesRaw = Number(process.env.OPS_EXPECTED_PROFILES ?? '20');
const expectedProfiles = Number.isInteger(expectedProfilesRaw) && expectedProfilesRaw >= 1 && expectedProfilesRaw <= 1000
  ? expectedProfilesRaw
  : 20;

const requiredPluginProfiles = (process.env.OPS_REQUIRED_PLUGIN_PROFILES ?? 'libetech')
  .split(',')
  .map(s => s.trim())
  .filter(Boolean);

const config: OpsCollectorConfig = {
  gatewayUnit: process.env.OPS_GATEWAY_UNIT ?? 'hermes-gateway.service',
  outboxUnit: process.env.OPS_OUTBOX_UNIT ?? 'libetech-ai-os-outbox',
  remindersUnit: process.env.OPS_REMINDERS_UNIT ?? 'libetech-ai-os-reminders',
  expectedPluginVersion: process.env.OPS_EXPECTED_PLUGIN_VERSION?.trim() || null,
  expectedProfiles,
  requiredPluginProfiles: requiredPluginProfiles.length ? requiredPluginProfiles : ['libetech'],
  gatewayStatusFile: process.env.OPS_GATEWAY_STATUS_FILE || undefined,
  pluginRuntimeFile: process.env.OPS_PLUGIN_RUNTIME_FILE || undefined,
  outboxStatusFile: process.env.OPS_OUTBOX_STATUS_FILE || undefined,
  backupDir: process.env.OPS_BACKUP_DIR || undefined,
  backupVerifyReceiptFile: process.env.OPS_BACKUP_VERIFY_RECEIPT || undefined,
  pluginDiskManifestPath: process.env.OPS_PLUGIN_DISK_MANIFEST || undefined,
};

async function main(): Promise<void> {
  if (!dryRun && process.env.LIBETECH_DEMO === '1') {
    throw new Error('OPS observer refuses to run with LIBETECH_DEMO=1.');
  }
  const observations = await collectOpsObservations(config);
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
