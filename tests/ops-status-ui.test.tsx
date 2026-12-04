import { randomUUID } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, test } from 'vitest';
import {
  createOpsRefreshState,
  deriveClientOpsStatus,
  deriveViewFromRefreshState,
  executeOpsRefresh,
  OPS_REFRESH_TIMEOUT_MS,
  OpsStatusView,
} from '../src/components/ops-status';
import { evaluateOpsStatus, type ObservationRow } from '../src/server/ops-status';

function row(kind: ObservationRow['kind'], targetKey: string, observedAt: string, status: ObservationRow['status'], payload: Record<string, unknown>, summary = '', runId = '00000000-0000-4000-8000-000000000001'): ObservationRow {
  return {
    id: randomUUID(),
    observed_at: observedAt,
    created_at: observedAt,
    collector_host: 'd1-ai1',
    collector_version: '0.9.8',
    run_id: runId,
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
      row('outbox', 'libetech-ai-os-outbox', observedAt, 'ok', { unitState: 'active', timerEnabled: true, lastRunAt: observedAt, lastExitCode: 0, pendingCount: 0, uncertainCount: 0, deadCount: 0, evidenceObservedAt: observedAt }),
      row('reminders', 'libetech-ai-os-reminders', observedAt, 'disabled', { expectedState: 'disabled', loadState: 'loaded', unitState: 'inactive', timerEnabled: false, enabledTargets: 0, lastRunAt: null, lastExitCode: null }),
      row('backup', 'libetech-ai-os-postgres', observedAt, 'ok', { lastBackupAt: observedAt, archiveName: 'libetech.dump', archiveSha256: 'a'.repeat(64), shaVerified: true, sizeBytes: 4096, restoreVerifiedAt: observedAt, restoreVerified: true, matchedTables: 38 }),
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
      row('outbox', 'libetech-ai-os-outbox', observedAt, 'ok', { unitState: 'active', timerEnabled: true, lastRunAt: observedAt, lastExitCode: 0, pendingCount: 0, uncertainCount: 0, deadCount: 0, evidenceObservedAt: observedAt }),
      row('reminders', 'libetech-ai-os-reminders', observedAt, 'disabled', { expectedState: 'disabled', loadState: 'loaded', unitState: 'inactive', timerEnabled: false, enabledTargets: 0, lastRunAt: null, lastExitCode: null }),
      row('backup', 'libetech-ai-os-postgres', observedAt, 'ok', { lastBackupAt: observedAt, archiveName: 'libetech.dump', archiveSha256: 'a'.repeat(64), shaVerified: true, sizeBytes: 4096, restoreVerifiedAt: observedAt, restoreVerified: true, matchedTables: 38 }),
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
      row('outbox', 'libetech-ai-os-outbox', observedAt, 'ok', { unitState: 'active', timerEnabled: true, lastRunAt: observedAt, lastExitCode: 0, pendingCount: 0, uncertainCount: 0, deadCount: 0, evidenceObservedAt: observedAt }),
      row('reminders', 'libetech-ai-os-reminders', observedAt, 'disabled', { expectedState: 'disabled', loadState: 'loaded', unitState: 'inactive', timerEnabled: false, enabledTargets: 0, lastRunAt: null, lastExitCode: null }),
      row('backup', 'libetech-ai-os-postgres', observedAt, 'ok', { lastBackupAt: observedAt, archiveName: 'libetech.dump', archiveSha256: 'a'.repeat(64), shaVerified: true, sizeBytes: 4096, restoreVerifiedAt: observedAt, restoreVerified: true, matchedTables: 38 }),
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
    expect(html).toContain('Đang tắt (đúng cấu hình)');
    expect(html).toContain('Không phải bằng chứng runtime');
    expect(html).toContain('configured-not-runtime-verified');
  });

  test('B6: client-side expiry past threshold (20m) and refresh failure (503) immediately drop green banner to «chưa đo»', async () => {
    const observedAt = '2026-12-03T01:00:00.000Z';
    const evalAt = new Date('2026-12-03T01:02:00.000Z');
    const runId = randomUUID();
    const withRun = (kind: ObservationRow['kind'], targetKey: string, status: ObservationRow['status'], payload: Record<string, unknown>): ObservationRow => ({
      ...row(kind, targetKey, observedAt, status, payload),
      run_id: runId,
    });
    const green = evaluateOpsStatus([
      withRun('gateway', 'hermes-gateway', 'ok', { processActive: true, unitState: 'active', connectedProfiles: 20, expectedProfiles: 20, measurementSource: 'gateway_runtime_status', evidenceObservedAt: observedAt }),
      withRun('plugin_runtime', 'profile:libetech', 'ok', { profile: 'libetech', pluginName: 'libetech-ai-os-bridge', loadedVersion: '0.3.6', expectedVersion: '0.3.6', diskVersion: '0.3.6', verificationMethod: 'runtime_probe', duplicateDetected: false, evidenceObservedAt: observedAt }),
      withRun('outbox', 'libetech-ai-os-outbox', 'ok', { unitState: 'active', timerEnabled: true, lastRunAt: observedAt, lastExitCode: 0, pendingCount: 0, uncertainCount: 0, deadCount: 0, evidenceObservedAt: observedAt }),
      withRun('reminders', 'libetech-ai-os-reminders', 'disabled', { expectedState: 'disabled', loadState: 'loaded', unitState: 'inactive', timerEnabled: false, enabledTargets: 0, lastRunAt: null, lastExitCode: null }),
      withRun('backup', 'libetech-ai-os-postgres', 'ok', { lastBackupAt: observedAt, archiveName: 'libetech.dump', archiveSha256: 'a'.repeat(64), sizeBytes: 4096, shaVerified: true, restoreVerifiedAt: observedAt, restoreVerified: true, matchedTables: 38 }),
    ], evalAt);
    expect(green.isGreen).toBe(true);

    // Pure client state transition: advancing clock 20m drops green to «chưa đo»
    const mod = await import('../src/components/ops-status');
    const deriveClientOpsStatus = (mod as Record<string, unknown>).deriveClientOpsStatus as
      | ((snap: typeof green, nowMs: number, refreshError?: string | null) => typeof green)
      | undefined;
    expect(typeof deriveClientOpsStatus, 'deriveClientOpsStatus pure helper must be exported').toBe('function');

    const after20m = deriveClientOpsStatus!(green, evalAt.getTime() + 20 * 60 * 1000, null);
    expect(after20m.isGreen).toBe(false);
    expect(after20m.overallStatus).toBe('unmeasured');
    const htmlExpired = renderToStaticMarkup(<OpsStatusView initial={after20m} />);
    expect(htmlExpired).toContain('data-overall-status="unmeasured"');
    expect(htmlExpired).toContain('data-is-green="false"');
    expect(htmlExpired).not.toContain('notice success');

    // Refresh failure (e.g. 503) immediately clears green banner even while snapshot is still fresh
    const after503 = deriveClientOpsStatus!(green, evalAt.getTime() + 30_000, 'HTTP 503 Service Unavailable');
    expect(after503.isGreen).toBe(false);
    expect(after503.overallStatus).toBe('unmeasured');
    const html503 = renderToStaticMarkup(<OpsStatusView initial={after503} />);
    expect(html503).toContain('data-overall-status="unmeasured"');
    expect(html503).toContain('data-is-green="false"');
    expect(html503).not.toContain('notice success');
  });

  test('F3: failed refresh keeps snapshot invalidated across pending retry until a new snapshot SUCCEEDS, and API call sets timeoutMs', async () => {
    const observedAt = '2026-12-03T01:00:00.000Z';
    const evalAt = new Date('2026-12-03T01:02:00.000Z');
    const runId = randomUUID();
    const withRun = (kind: ObservationRow['kind'], targetKey: string, status: ObservationRow['status'], payload: Record<string, unknown>): ObservationRow => ({
      ...row(kind, targetKey, observedAt, status, payload),
      run_id: runId,
    });
    const green = evaluateOpsStatus([
      withRun('gateway', 'hermes-gateway', 'ok', { processActive: true, unitState: 'active', connectedProfiles: 20, expectedProfiles: 20, measurementSource: 'gateway_runtime_status', evidenceObservedAt: observedAt }),
      withRun('plugin_runtime', 'profile:libetech', 'ok', { profile: 'libetech', pluginName: 'libetech-ai-os-bridge', loadedVersion: '0.3.6', expectedVersion: '0.3.6', diskVersion: '0.3.6', verificationMethod: 'runtime_probe', duplicateDetected: false, evidenceObservedAt: observedAt }),
      withRun('outbox', 'libetech-ai-os-outbox', 'ok', { unitState: 'active', timerEnabled: true, lastRunAt: observedAt, lastExitCode: 0, pendingCount: 0, uncertainCount: 0, deadCount: 0, evidenceObservedAt: observedAt }),
      withRun('reminders', 'libetech-ai-os-reminders', 'disabled', { expectedState: 'disabled', loadState: 'not-found', unitState: 'not-found', timerEnabled: null, enabledTargets: null, lastRunAt: null, lastExitCode: null }),
      withRun('backup', 'libetech-ai-os-postgres', 'ok', { lastBackupAt: observedAt, archiveName: 'libetech.dump', archiveSha256: 'a'.repeat(64), shaVerified: true, sizeBytes: 4096, restoreVerifiedAt: observedAt, restoreVerified: true, matchedTables: 38 }),
    ], evalAt);
    expect(green.isGreen).toBe(true);

    // 1. Pure deriveClientOpsStatus with invalidated=true stays non-green even if refreshError is null
    const invalidatedOnly = deriveClientOpsStatus(green, evalAt.getTime() + 1000, null, true);
    expect(invalidatedOnly.isGreen).toBe(false);
    expect(invalidatedOnly.overallStatus).toBe('unmeasured');

    // 2. Handler state transitions: green -> 503 failure -> second refresh PENDING (must stay non-green!) -> timeout -> third refresh SUCCEEDS -> green
    let state = createOpsRefreshState(green, evalAt.getTime());
    const update = (fn: (prev: typeof state) => typeof state) => {
      state = fn(state);
    };
    expect(deriveViewFromRefreshState(state).isGreen).toBe(true);

    // First refresh fails with HTTP 503
    await executeOpsRefresh(
      async () => {
        throw new Error('Service unavailable [503]');
      },
      update,
      () => evalAt.getTime() + 1000,
    );
    expect(state.invalidated).toBe(true);
    expect(state.busy).toBe(false);
    const afterFail = deriveViewFromRefreshState(state, evalAt.getTime() + 1000);
    expect(afterFail.isGreen).toBe(false);
    expect(afterFail.overallStatus).toBe('unmeasured');

    // Second refresh starts and stays PENDING: old green banner MUST NOT reappear!
    let rejectRetry!: (e: Error) => void;
    const retryPromise = executeOpsRefresh(
      () => new Promise((_, reject) => {
        rejectRetry = reject;
      }),
      update,
      () => evalAt.getTime() + 2000,
    );
    expect(state.busy).toBe(true);
    expect(state.invalidated).toBe(true);
    const whilePending = deriveViewFromRefreshState(state, evalAt.getTime() + 2000);
    expect(whilePending.isGreen).toBe(false);
    expect(whilePending.overallStatus).toBe('unmeasured');
    const htmlPending = renderToStaticMarkup(<OpsStatusView initial={whilePending} />);
    expect(htmlPending).toContain('data-is-green="false"');
    expect(htmlPending).toContain('data-overall-status="unmeasured"');
    expect(htmlPending).not.toContain('notice success');

    // Pending retry times out -> still invalidated and non-green
    rejectRetry(new Error('Quá 15 giây chưa có phản hồi [CLIENT_TIMEOUT]'));
    await retryPromise;
    expect(state.busy).toBe(false);
    expect(state.invalidated).toBe(true);
    expect(state.error).toContain('CLIENT_TIMEOUT');
    expect(deriveViewFromRefreshState(state, evalAt.getTime() + 3000).isGreen).toBe(false);

    // Third refresh SUCCEEDS with a fresh green snapshot -> only NOW returns to green
    const freshEvalAt = new Date(evalAt.getTime() + 10_000);
    const freshGreen = { ...green, evaluatedAt: freshEvalAt.toISOString() };
    let resolveSuccess!: (snap: typeof green) => void;
    const okPromise = executeOpsRefresh(
      () => new Promise(resolve => {
        resolveSuccess = resolve;
      }),
      update,
      () => freshEvalAt.getTime(),
    );
    // Still non-green while third refresh is in flight
    expect(state.busy).toBe(true);
    expect(deriveViewFromRefreshState(state, freshEvalAt.getTime()).isGreen).toBe(false);

    resolveSuccess(freshGreen);
    await okPromise;
    expect(state.busy).toBe(false);
    expect(state.invalidated).toBe(false);
    expect(state.error).toBe('');
    const recovered = deriveViewFromRefreshState(state, freshEvalAt.getTime() + 1000);
    expect(recovered.isGreen).toBe(true);
    expect(recovered.overallStatus).toBe('ok');

    // 3. API refresh call configures an explicit timeoutMs
    expect(OPS_REFRESH_TIMEOUT_MS).toBeGreaterThan(0);
    expect(OPS_REFRESH_TIMEOUT_MS).toBeLessThanOrEqual(60_000);
    const uiSrc = await readFile(path.join(process.cwd(), 'src/components/ops-status.tsx'), 'utf8');
    expect(uiSrc).toContain("api<OpsStatusSnapshot>('/api/ops/status'");
    expect(uiSrc).toMatch(/timeoutMs:\s*OPS_REFRESH_TIMEOUT_MS/);
  });
});
