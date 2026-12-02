import { randomUUID } from 'node:crypto';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, test } from 'vitest';
import { OpsStatusView } from '../src/components/ops-status';
import { evaluateOpsStatus, type ObservationRow } from '../src/server/ops-status';

function row(kind: ObservationRow['kind'], targetKey: string, observedAt: string, status: ObservationRow['status'], payload: Record<string, unknown>, summary = ''): ObservationRow {
  return {
    id: randomUUID(),
    observed_at: observedAt,
    created_at: observedAt,
    collector_host: 'd1-ai1',
    collector_version: '0.9.8',
    run_id: randomUUID(),
    kind,
    target_key: targetKey,
    status,
    summary,
    payload,
  };
}

describe('V2 UI: «Vận hành › Trạng thái» (OpsStatusView)', () => {
  test('renders «chưa đo» and NEVER green when timer is off / stale', () => {
    const observedAt = '2026-12-03T01:00:00.000Z';
    const staleNow = new Date('2026-12-03T01:20:00.000Z');
    const evaluated = evaluateOpsStatus([
      row('gateway', 'hermes-gateway', observedAt, 'ok', { processActive: true, unitState: 'active', connectedProfiles: 20, expectedProfiles: 20, measurementSource: 'gateway_runtime_status', evidenceObservedAt: observedAt }),
      row('plugin_runtime', 'profile:libetech', observedAt, 'ok', { profile: 'libetech', pluginName: 'libetech-ai-os-bridge', loadedVersion: '0.3.6', expectedVersion: '0.3.6', diskVersion: '0.3.6', verificationMethod: 'runtime_probe', duplicateDetected: false, evidenceObservedAt: observedAt }),
      row('outbox', 'libetech-ai-os-outbox', observedAt, 'ok', { unitState: 'active', timerEnabled: true, lastRunAt: observedAt, lastExitCode: 0 }),
      row('reminders', 'libetech-ai-os-reminders', observedAt, 'disabled', { unitState: 'inactive', timerEnabled: false, enabledTargets: 0, lastRunAt: null, lastExitCode: null }),
      row('backup', 'libetech-ai-os-postgres', observedAt, 'ok', { lastBackupAt: observedAt, archiveName: 'libetech.dump', archiveSha256: 'a'.repeat(64), sizeBytes: 4096, restoreVerifiedAt: observedAt, restoreVerified: true, matchedTables: 38 }),
    ], staleNow);

    const html = renderToStaticMarkup(<OpsStatusView initial={evaluated} />);
    expect(html).toContain('data-overall-status="unmeasured"');
    expect(html).toContain('data-is-green="false"');
    expect(html).toContain('chưa đo');
    expect(html).not.toContain('notice success');
  });

  test('renders mismatch warning (NEVER green) when plugin 0.3.2 is loaded instead of 0.3.6', () => {
    const observedAt = '2026-12-03T01:00:00.000Z';
    const now = new Date('2026-12-03T01:02:00.000Z');
    const evaluated = evaluateOpsStatus([
      row('gateway', 'hermes-gateway', observedAt, 'ok', { processActive: true, unitState: 'active', connectedProfiles: 20, expectedProfiles: 20, measurementSource: 'gateway_runtime_status', evidenceObservedAt: observedAt }),
      row('plugin_runtime', 'profile:libetech', observedAt, 'ok', { profile: 'libetech', pluginName: 'libetech-ai-os-bridge', loadedVersion: '0.3.2', expectedVersion: '0.3.6', diskVersion: '0.3.6', verificationMethod: 'runtime_probe', duplicateDetected: true, evidenceObservedAt: observedAt }),
      row('outbox', 'libetech-ai-os-outbox', observedAt, 'ok', { unitState: 'active', timerEnabled: true, lastRunAt: observedAt, lastExitCode: 0 }),
      row('reminders', 'libetech-ai-os-reminders', observedAt, 'disabled', { unitState: 'inactive', timerEnabled: false, enabledTargets: 0, lastRunAt: null, lastExitCode: null }),
      row('backup', 'libetech-ai-os-postgres', observedAt, 'ok', { lastBackupAt: observedAt, archiveName: 'libetech.dump', archiveSha256: 'a'.repeat(64), sizeBytes: 4096, restoreVerifiedAt: observedAt, restoreVerified: true, matchedTables: 38 }),
    ], now);

    const html = renderToStaticMarkup(<OpsStatusView initial={evaluated} />);
    expect(html).toContain('data-overall-status="warn"');
    expect(html).toContain('data-is-green="false"');
    expect(html).toContain('0.3.2');
    expect(html).toContain('0.3.6');
    expect(html).toContain('Cảnh báo lệch bản');
    expect(html).not.toContain('notice success');
  });

  test('renders green banner and separates self-reported web config when all runtime observations are fresh and matching', () => {
    const observedAt = '2026-12-03T01:00:00.000Z';
    const now = new Date('2026-12-03T01:02:00.000Z');
    const evaluated = evaluateOpsStatus([
      row('gateway', 'hermes-gateway', observedAt, 'ok', { processActive: true, unitState: 'active', connectedProfiles: 20, expectedProfiles: 20, measurementSource: 'gateway_runtime_status', evidenceObservedAt: observedAt }),
      row('plugin_runtime', 'profile:libetech', observedAt, 'ok', { profile: 'libetech', pluginName: 'libetech-ai-os-bridge', loadedVersion: '0.3.6', expectedVersion: '0.3.6', diskVersion: '0.3.6', verificationMethod: 'runtime_probe', duplicateDetected: false, evidenceObservedAt: observedAt }),
      row('outbox', 'libetech-ai-os-outbox', observedAt, 'ok', { unitState: 'active', timerEnabled: true, lastRunAt: observedAt, lastExitCode: 0 }),
      row('reminders', 'libetech-ai-os-reminders', observedAt, 'disabled', { unitState: 'inactive', timerEnabled: false, enabledTargets: 0, lastRunAt: null, lastExitCode: null }),
      row('backup', 'libetech-ai-os-postgres', observedAt, 'ok', { lastBackupAt: observedAt, archiveName: 'libetech.dump', archiveSha256: 'a'.repeat(64), sizeBytes: 4096, restoreVerifiedAt: observedAt, restoreVerified: true, matchedTables: 38 }),
    ], now);

    const html = renderToStaticMarkup(
      <OpsStatusView
        initial={{
          ...evaluated,
          selfReportedWebConfig: {
            version: '0.9.7',
            storage: 'postgresql-server',
            synthetic: false,
            integrations: {
              bot: 'configured-not-runtime-verified',
              botWriteFlow: 'configured-not-runtime-verified',
              reminders: 'external-timer-see-ops-status',
              github: 'read-only-snapshot',
              factory: 'not-connected',
            },
          },
        }}
      />,
    );
    expect(html).toContain('data-overall-status="ok"');
    expect(html).toContain('data-is-green="true"');
    expect(html).toContain('notice success');
    expect(html).toContain('20/20');
    expect(html).toContain('Đang tắt (chủ đích)');
    expect(html).toContain('Không phải bằng chứng runtime');
    expect(html).toContain('configured-not-runtime-verified');
  });
});
