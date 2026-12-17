import {evaluateOffhost,type OffhostView} from './offhost-status';
import type { Database } from './db';
import { AppError } from './errors';
import type { HealthIntegrations } from './health-status';
import type { Principal } from './types';

export type ObservationKind = 'gateway' | 'plugin_runtime' | 'outbox' | 'reminders' | 'backup';
export type RawObservationStatus = 'ok' | 'warn' | 'error' | 'disabled' | 'unmeasured';
export type EffectiveStatus = 'ok' | 'warn' | 'error' | 'disabled' | 'unmeasured';
export type OverallOpsStatus = 'ok' | 'warn' | 'error' | 'unmeasured';
export type RemindersExpectedState = 'disabled' | 'enabled';

export type ObservationRow = {
  id: string;
  observed_at: string | Date;
  created_at: string | Date;
  collector_host: string;
  collector_version: string;
  run_id: string;
  kind: ObservationKind;
  target_key: string;
  status: RawObservationStatus;
  summary: string;
  payload: Record<string, unknown>;
};

export type OpsThresholds = {
  /** Max age of any observation row before it turns «chưa đo» (default 900s = 15m, 3x the 5m timer). */
  observationMaxAgeSeconds: number;
  /** Max age of outbox's own lastRunAt when timer is active (default 900s = 15m). */
  outboxRunMaxAgeSeconds: number;
  /** Max age of reminders' own lastRunAt when reminders timer is enabled (default 1800s = 30m). */
  remindersRunMaxAgeSeconds: number;
  /** Max age of latest PostgreSQL backup archive before warning (default 93600s = 26h). */
  backupMaxAgeSeconds: number;
  /** Informational max age of weekly restore-verification receipt (default 691200s = 8d; older receipts never downgrade backup color). */
  backupVerifyMaxAgeSeconds?: number;
  /** Max allowed clock skew into the future for observed_at vs DB created_at / now (default 60s). */
  futureSkewToleranceSeconds: number;
};

export const DEFAULT_OPS_THRESHOLDS: OpsThresholds = {
  observationMaxAgeSeconds: 900,
  outboxRunMaxAgeSeconds: 900,
  remindersRunMaxAgeSeconds: 1800,
  backupMaxAgeSeconds: 26 * 3600,
  backupVerifyMaxAgeSeconds: 8 * 24 * 3600,
  futureSkewToleranceSeconds: 60,
};

export type OpsExpectations = {
  /** Required plugin profile names that must be present & verified in the latest run (default: ['libetech']). */
  requiredPluginProfiles: string[];
};

export const DEFAULT_OPS_EXPECTATIONS: OpsExpectations = {
  requiredPluginProfiles: ['libetech'],
};

/**
 * Single source of truth (F4): expectations live exclusively in the collector config (`ops-observe.env`)
 * and are written into each observation row by the collector. The web evaluator intentionally ignores
 * web-process expectation env vars (such as `OPS_EXPECTED_PROFILES` or `OPS_EXPECTED_PLUGIN_VERSION`)
 * so web and collector cannot drift.
 */
export function readOpsExpectationsFromEnv(): OpsExpectations {
  return {
    requiredPluginProfiles: [...DEFAULT_OPS_EXPECTATIONS.requiredPluginProfiles],
  };
}

export type BaseCheckView = {
  effectiveStatus: EffectiveStatus;
  label: string;
  observedAt: string | null;
  ageSeconds: number | null;
  maxAgeSeconds: number;
  stale: boolean;
  missing: boolean;
  collectorHost: string | null;
  summary: string;
  reasons: string[];
};

export type GatewayScopeView = {
  unit: string;
  label: string;
  expectedProfiles: number | null;
  processActive: boolean | null;
  unitState: string | null;
  connectedProfiles: number | null;
  configuredProfiles: number | null;
  status: EffectiveStatus;
  evidenceObservedAt: string | null;
};

export type GatewayCheckView = BaseCheckView & {
  processActive: boolean | null;
  unitState: string | null;
  connectedProfiles: number | null;
  expectedProfiles: number | null;
  reportedExpectedProfiles?: number | null;
  measurementSource: string | null;
  evidenceObservedAt: string | null;
  duplicateProfilesDetected?: boolean;
  gateways?: GatewayScopeView[];
};

export type PluginProfileView = BaseCheckView & {
  targetKey: string;
  profile: string;
  pluginName: string;
  loadedVersion: string | null;
  expectedVersion: string | null;
  diskVersion: string | null;
  loadedPath: string | null;
  verificationMethod: string | null;
  duplicateDetected: boolean;
  versionMismatch: boolean;
  evidenceObservedAt: string | null;
};

export type PluginsCheckView = {
  effectiveStatus: EffectiveStatus;
  label: string;
  profiles: PluginProfileView[];
  reasons: string[];
};

export type OutboxCheckView = BaseCheckView & {
  unitState: string | null;
  timerEnabled: boolean | null;
  lastRunAt: string | null;
  lastExitCode: number | null;
  pendingCount: number | null;
  uncertainCount: number | null;
  deadCount: number | null;
  evidenceObservedAt: string | null;
};

export type RemindersCheckView = BaseCheckView & {
  expectedState?: RemindersExpectedState | null;
  unitState: string | null;
  loadState?: string | null;
  timerEnabled: boolean | null;
  enabledTargets: number | null;
  lastRunAt: string | null;
  lastExitCode: number | null;
};

export type BackupCheckView = BaseCheckView & {
  offhost?: OffhostView;
  lastBackupAt: string | null;
  archiveName: string | null;
  archiveSha256: string | null;
  shaVerified?: boolean | null;
  sizeBytes: number | null;
  restoreVerifiedAt: string | null;
  restoreVerified: boolean | null;
  matchedTables: number | null;
  restoreReceiptArchiveName?: string | null;
  restoreReceiptPassed?: boolean | null;
  restoreReceiptMatchesLatest?: boolean;
  restoreReceiptShaMismatch?: boolean;
  restoreReceiptStale?: boolean;
};

export type OpsStatusEvaluation = {
  evaluatedAt: string;
  runId?: string | null;
  overallStatus: OverallOpsStatus;
  overallLabel: string;
  isGreen: boolean;
  thresholds: OpsThresholds;
  alerts: string[];
  gateway: GatewayCheckView;
  plugins: PluginsCheckView;
  outbox: OutboxCheckView;
  reminders: RemindersCheckView;
  backup: BackupCheckView;
};

export type OpsStatusSnapshot = OpsStatusEvaluation & {
  selfReportedWebConfig?: {
    version: string;
    storage: string;
    synthetic: boolean;
    integrations: HealthIntegrations;
  };
};

const VERIFIED_RUNTIME_METHODS = new Set(['runtime_probe', 'runtime_log', 'runtime_receipt']);
const SHA256_RE = /^[a-f0-9]{64}$/;

/** Fail-closed RBAC (OQ-66): operational telemetry is restricted to accountAdmin and BoM Tech. */
export function canViewOpsStatus(principal: Principal | null | undefined): boolean {
  if (!principal?.id || !principal.tenantId || principal.role === 'bot') return false;
  return Boolean(principal.accountAdmin || principal.techBom);
}

function asIso(value: unknown): string | null {
  if (value instanceof Date) return Number.isNaN(value.getTime()) ? null : value.toISOString();
  if (typeof value !== 'string' || !value.trim()) return null;
  const ms = Date.parse(value);
  return Number.isNaN(ms) ? null : new Date(ms).toISOString();
}

function asString(value: unknown): string | null {
  return typeof value === 'string' && value.trim() ? value.trim() : null;
}

function asBoolean(value: unknown): boolean | null {
  return typeof value === 'boolean' ? value : null;
}

function asInt(value: unknown): number | null {
  return typeof value === 'number' && Number.isInteger(value) ? value : null;
}

function asNonNegInt(value: unknown): number | null {
  return typeof value === 'number' && Number.isInteger(value) && value >= 0 ? value : null;
}

function asPosInt(value: unknown): number | null {
  return typeof value === 'number' && Number.isInteger(value) && value > 0 ? value : null;
}

type LiveGatewayIdentity = {
  pid: number;
  startTime: number | string | null;
  startedAt: string | null;
};

function freshnessOf(iso: string | null, nowMs: number, maxAgeSeconds: number, futureSkewSeconds: number): {
  ageSeconds: number | null;
  stale: boolean;
  futureSkew: boolean;
} {
  if (!iso) return { ageSeconds: null, stale: true, futureSkew: false };
  const diffSec = Math.floor((nowMs - Date.parse(iso)) / 1000);
  if (diffSec < -futureSkewSeconds) return { ageSeconds: diffSec, stale: true, futureSkew: true };
  const clamped = Math.max(0, diffSec);
  return { ageSeconds: clamped, stale: clamped > maxAgeSeconds, futureSkew: false };
}

type RowClockCheck = {
  ok: boolean;
  createdAt: string | null;
  observedAt: string | null;
  ageSeconds: number | null;
  stale: boolean;
  skewed: boolean;
  label: string;
  reason: string | null;
};

/**
 * Default-deny row clock validation:
 * 1. Freshness is anchored on DB `created_at` (never collector's self-reported clock alone).
 * 2. Any row with `observed_at > created_at + futureSkewToleranceSeconds` is rejected immediately.
 * 3. Any row whose `created_at` or `observed_at` is stale/future relative to `nowMs` is rejected.
 */
function checkRowClock(row: ObservationRow, nowMs: number, t: OpsThresholds, itemLabel: string): RowClockCheck {
  const createdAt = asIso(row.created_at);
  const observedAt = asIso(row.observed_at);
  if (!createdAt || !observedAt) {
    return {
      ok: false,
      createdAt,
      observedAt,
      ageSeconds: null,
      stale: true,
      skewed: false,
      label: 'chưa đo',
      reason: `Quan sát ${itemLabel} thiếu mốc thời gian hợp lệ — chưa đo.`,
    };
  }
  const createdMs = Date.parse(createdAt);
  const observedMs = Date.parse(observedAt);
  const skewVsDbSec = Math.floor((observedMs - createdMs) / 1000);
  const ageFromDb = Math.max(0, Math.floor((nowMs - createdMs) / 1000));
  if (skewVsDbSec > t.futureSkewToleranceSeconds) {
    return {
      ok: false,
      createdAt,
      observedAt,
      ageSeconds: ageFromDb,
      stale: true,
      skewed: true,
      label: 'chưa đo (lệch giờ)',
      reason: `Quan sát ${itemLabel} có mốc observed_at lệch về tương lai so với giờ CSDL (+${skewVsDbSec}s > ${t.futureSkewToleranceSeconds}s) — bị loại, chưa đo.`,
    };
  }
  const cf = freshnessOf(createdAt, nowMs, t.observationMaxAgeSeconds, t.futureSkewToleranceSeconds);
  if (cf.stale) {
    return {
      ok: false,
      createdAt,
      observedAt,
      ageSeconds: cf.ageSeconds,
      stale: true,
      skewed: cf.futureSkew,
      label: cf.futureSkew ? 'chưa đo (lệch giờ)' : 'chưa đo (quá hạn)',
      reason: cf.futureSkew
        ? `Mốc thời gian CSDL của ${itemLabel} lệch về tương lai — chưa đo.`
        : `Quan sát ${itemLabel} đã quá ngưỡng ${t.observationMaxAgeSeconds}s (theo giờ CSDL) — chưa đo.`,
    };
  }
  const of = freshnessOf(observedAt, nowMs, t.observationMaxAgeSeconds, t.futureSkewToleranceSeconds);
  if (of.stale) {
    return {
      ok: false,
      createdAt,
      observedAt,
      ageSeconds: cf.ageSeconds,
      stale: true,
      skewed: of.futureSkew,
      label: of.futureSkew ? 'chưa đo (lệch giờ)' : 'chưa đo (quá hạn)',
      reason: of.futureSkew
        ? `Mốc observed_at của ${itemLabel} lệch về tương lai — chưa đo.`
        : `Mốc observed_at của ${itemLabel} đã quá ngưỡng ${t.observationMaxAgeSeconds}s — chưa đo.`,
    };
  }
  return {
    ok: true,
    createdAt,
    observedAt,
    ageSeconds: cf.ageSeconds,
    stale: false,
    skewed: false,
    label: '',
    reason: null,
  };
}

function checkEvidenceClock(
  evidenceIso: string | null,
  createdAtIso: string,
  nowMs: number,
  maxAgeSeconds: number,
  futureSkewSeconds: number,
): { ok: boolean; missing: boolean; skewed: boolean; stale: boolean } {
  if (!evidenceIso) return { ok: false, missing: true, skewed: false, stale: true };
  const evMs = Date.parse(evidenceIso);
  const createdMs = Date.parse(createdAtIso);
  if (Math.floor((evMs - createdMs) / 1000) > futureSkewSeconds) {
    return { ok: false, missing: false, skewed: true, stale: true };
  }
  const f = freshnessOf(evidenceIso, nowMs, maxAgeSeconds, futureSkewSeconds);
  return { ok: !f.stale, missing: false, skewed: f.futureSkew, stale: f.stale };
}

function statusLabel(status: EffectiveStatus): string {
  switch (status) {
    case 'ok':
      return 'Đạt ngưỡng quan sát';
    case 'warn':
      return 'Cảnh báo';
    case 'error':
      return 'Lỗi cần xử lý';
    case 'disabled':
      return 'Đang tắt (đúng cấu hình)';
    default:
      return 'chưa đo';
  }
}

function baseMissing(maxAgeSeconds: number, message: string): BaseCheckView {
  return {
    effectiveStatus: 'unmeasured',
    label: 'chưa đo',
    observedAt: null,
    ageSeconds: null,
    maxAgeSeconds,
    stale: false,
    missing: true,
    collectorHost: null,
    summary: message,
    reasons: [message],
  };
}

function normalizeUnitKey(unit: string): string {
  const trimmed = unit.trim();
  return trimmed.endsWith('.service') ? trimmed : `${trimmed}.service`;
}

function evaluateGateway(
  row: ObservationRow | undefined,
  nowMs: number,
  t: OpsThresholds,
): GatewayCheckView {
  if (!row) {
    return {
      ...baseMissing(t.observationMaxAgeSeconds, 'Thiếu quan sát gateway trong lần đo mới nhất.'),
      processActive: null,
      unitState: null,
      connectedProfiles: null,
      expectedProfiles: null,
      reportedExpectedProfiles: null,
      measurementSource: null,
      evidenceObservedAt: null,
    };
  }
  const clk = checkRowClock(row, nowMs, t, 'gateway');
  const p = row.payload ?? {};
  const processActive = asBoolean(p.processActive);
  const unitState = asString(p.unitState);
  const loadState = asString(p.loadState);
  const connectedProfiles = asNonNegInt(p.connectedProfiles);
  const expectedProfiles = asNonNegInt(p.expectedProfiles);
  const reportedExpectedProfiles = asNonNegInt(p.reportedExpectedProfiles);
  const measurementSource = asString(p.measurementSource);
  const evidenceObservedAt = asIso(p.evidenceObservedAt);
  const gatewayPid = asPosInt(p.gatewayPid);
  const gatewayState = asString(p.gatewayState);
  const isMulti = measurementSource === 'hermes_gateway_multi_state';
  const duplicateProfilesDetected = p.duplicateProfilesDetected === true;
  const reasons: string[] = [];

  if (!clk.ok) {
    reasons.push(clk.reason!);
    return {
      effectiveStatus: 'unmeasured',
      label: clk.label,
      observedAt: clk.createdAt ?? clk.observedAt,
      ageSeconds: clk.ageSeconds,
      maxAgeSeconds: t.observationMaxAgeSeconds,
      stale: true,
      missing: false,
      collectorHost: row.collector_host,
      summary: row.summary,
      reasons,
      processActive,
      unitState,
      connectedProfiles,
      expectedProfiles,
      reportedExpectedProfiles,
      measurementSource,
      evidenceObservedAt,
    };
  }

  let effectiveStatus: EffectiveStatus = 'unmeasured';
  let multiScopes: GatewayScopeView[] | undefined;
  let multiValid = false;
  let multiConfigConsistent = false;

  if (isMulti) {
    const rawScopes = Array.isArray(p.gatewayScopes) ? p.gatewayScopes : [];
    const parsedViews: GatewayScopeView[] = [];
    const seenUnits = new Set<string>();
    const seenPids = new Set<number>();
    const scopeEvEpochs: number[] = [];
    let allEntriesStructured = rawScopes.length >= 1 && rawScopes.length <= 20;
    let allScopesLiveValid = allEntriesStructured;
    let allScopesHaveExpected = allEntriesStructured;
    let scopeConnectedSum = 0;
    let scopeExpectedSum = 0;

    for (const rawEntry of rawScopes) {
      if (!rawEntry || typeof rawEntry !== 'object' || Array.isArray(rawEntry)) {
        allEntriesStructured = false;
        allScopesLiveValid = false;
        allScopesHaveExpected = false;
        continue;
      }
      const entry = rawEntry as Record<string, unknown>;
      const sUnit = asString(entry.unit);
      const sLabel = asString(entry.label) ?? (sUnit ? sUnit.replace(/\.service$/, '') : null);
      const sExpectedRaw = asPosInt(entry.expectedProfiles);
      const sExpected = sExpectedRaw ?? (rawScopes.length === 1 ? expectedProfiles : null);
      const sActive = asBoolean(entry.processActive);
      const sUnitState = asString(entry.unitState);
      const sGwState = asString(entry.gatewayState);
      const sPid = asPosInt(entry.pid);
      const sConnected = asNonNegInt(entry.connectedProfiles);
      const sConfigured = asNonNegInt(entry.configuredProfiles);
      const sEvAt = asIso(entry.evidenceObservedAt);
      const sEvClock = sEvAt
        ? checkEvidenceClock(sEvAt, clk.createdAt!, nowMs, t.observationMaxAgeSeconds, t.futureSkewToleranceSeconds)
        : { ok: false, missing: true, skewed: false, stale: true };

      if (!sUnit || !sLabel) {
        allEntriesStructured = false;
        allScopesLiveValid = false;
        allScopesHaveExpected = false;
        continue;
      }
      if (sExpected === null || sExpected > 1000) {
        allScopesHaveExpected = false;
      } else {
        scopeExpectedSum += sExpected;
      }

      const normUnit = normalizeUnitKey(sUnit);
      const dupUnit = seenUnits.has(normUnit);
      seenUnits.add(normUnit);
      const dupPid = sPid !== null && seenPids.has(sPid);
      if (sPid !== null) seenPids.add(sPid);

      const scopeLiveOk =
        !dupUnit &&
        !dupPid &&
        sActive === true &&
        sUnitState === 'active' &&
        sGwState === 'running' &&
        sPid !== null &&
        sConnected !== null &&
        sConfigured !== null &&
        sConnected <= sConfigured &&
        sEvAt !== null &&
        sEvClock.ok;

      if (!scopeLiveOk) {
        allScopesLiveValid = false;
      } else {
        scopeConnectedSum += sConnected;
        scopeEvEpochs.push(Date.parse(sEvAt));
      }

      const scopeExactMatch =
        scopeLiveOk &&
        sExpected !== null &&
        sConnected === sExpected &&
        sConfigured === sExpected;

      parsedViews.push({
        unit: sUnit,
        label: sLabel,
        expectedProfiles: sExpected,
        processActive: sActive,
        unitState: sUnitState,
        connectedProfiles: scopeLiveOk ? sConnected : null,
        configuredProfiles: scopeLiveOk ? sConfigured : null,
        status: !scopeLiveOk || sExpected === null ? 'unmeasured' : scopeExactMatch ? 'ok' : 'warn',
        evidenceObservedAt: scopeLiveOk ? sEvAt : null,
      });
    }

    if (parsedViews.length > 0) {
      multiScopes = parsedViews;
    }

    const oldestEpoch = scopeEvEpochs.length ? Math.min(...scopeEvEpochs) : null;
    const evMatchesOldest =
      oldestEpoch !== null &&
      evidenceObservedAt !== null &&
      Date.parse(evidenceObservedAt) === oldestEpoch;
    const sumMatches = duplicateProfilesDetected || (connectedProfiles !== null && scopeConnectedSum === connectedProfiles);

    multiValid =
      allEntriesStructured &&
      allScopesLiveValid &&
      processActive === true &&
      unitState === 'active' &&
      evMatchesOldest &&
      sumMatches;

    const mismatchedScopes: string[] = [];
    if (multiValid && allScopesHaveExpected) {
      for (const s of parsedViews) {
        const exp = s.expectedProfiles!;
        if (s.connectedProfiles !== exp) {
          mismatchedScopes.push(`${s.label} ${s.connectedProfiles}/${exp}`);
        } else if (s.configuredProfiles !== exp) {
          mismatchedScopes.push(`${s.label} cấu hình ${s.configuredProfiles}/${exp}`);
        }
      }
    }

    multiConfigConsistent =
      allScopesHaveExpected &&
      expectedProfiles !== null &&
      expectedProfiles > 0 &&
      scopeExpectedSum === expectedProfiles;

    if (row.status === 'error') {
      effectiveStatus = 'error';
      reasons.push(row.summary || 'Gateway gặp lỗi vận hành.');
    } else if (duplicateProfilesDetected) {
      effectiveStatus = 'warn';
      reasons.push(row.summary || 'Phát hiện trùng tên hồ sơ Telegram giữa các gateway — không đạt ngưỡng xanh.');
    } else if (!multiValid) {
      effectiveStatus = 'unmeasured';
      reasons.push(row.summary || 'Một hoặc nhiều gateway chưa đo đủ (inactive, lệch PID hoặc bằng chứng không hợp lệ) — chưa đo.');
    } else if (connectedProfiles === null || expectedProfiles === null || expectedProfiles <= 0 || !allScopesHaveExpected) {
      effectiveStatus = 'unmeasured';
      reasons.push('Thiếu kỳ vọng riêng từng gateway hoặc tổng mẫu số kỳ vọng (OPS_GATEWAYS / OPS_EXPECTED_PROFILES) — chưa đo.');
    } else if (!multiConfigConsistent) {
      effectiveStatus = 'unmeasured';
      reasons.push(`Tổng kỳ vọng từng gateway (${scopeExpectedSum}) không khớp mẫu số kỳ vọng (${expectedProfiles}) — chưa đo.`);
    } else if (mismatchedScopes.length > 0 || connectedProfiles !== expectedProfiles) {
      effectiveStatus = 'warn';
      const detail = mismatchedScopes.length
        ? `Gateway lệch kỳ vọng (${mismatchedScopes.join(', ')}; tổng ${connectedProfiles}/${expectedProfiles}).`
        : `Tổng số hồ sơ gateway kết nối lệch kỳ vọng (${connectedProfiles}/${expectedProfiles}).`;
      reasons.push(row.summary && row.summary.includes('lệch') ? row.summary : detail);
    } else if (row.status === 'warn') {
      effectiveStatus = 'warn';
      reasons.push(row.summary || 'Gateway có cảnh báo.');
    } else if (row.status === 'unmeasured') {
      effectiveStatus = 'unmeasured';
      reasons.push(row.summary || 'Chưa đo đủ trạng thái gateway.');
    } else if (row.status === 'ok') {
      effectiveStatus = 'ok';
    } else {
      effectiveStatus = 'unmeasured';
      reasons.push('Trạng thái gateway không xác định — chưa đo.');
    }
  } else if (processActive === false || unitState === 'failed' || unitState === 'inactive' || row.status === 'error') {
    effectiveStatus = 'error';
    reasons.push(`Tiến trình gateway không hoạt động (${unitState ?? 'không rõ'}).`);
  } else if (loadState === 'not-found' || unitState === 'not-found') {
    effectiveStatus = 'unmeasured';
    reasons.push('Unit gateway chưa được cài đặt (LoadState=not-found) — chưa đo.');
  } else if (processActive !== true) {
    effectiveStatus = 'unmeasured';
    reasons.push('Chưa đo được trạng thái tiến trình gateway.');
  } else {
    const ev = checkEvidenceClock(evidenceObservedAt, clk.createdAt!, nowMs, t.observationMaxAgeSeconds, t.futureSkewToleranceSeconds);
    if (measurementSource === 'hermes_gateway_state' && gatewayState !== 'running') {
      effectiveStatus = 'unmeasured';
      reasons.push(`Gateway Hermes đang ở trạng thái ${gatewayState ?? 'không rõ'} (khác running) — chưa đo.`);
    } else if (measurementSource === 'hermes_gateway_state' && gatewayPid === null) {
      effectiveStatus = 'unmeasured';
      reasons.push('Thiếu PID đã xác minh của gateway Hermes trong quan sát — chưa đo.');
    } else if (connectedProfiles === null || expectedProfiles === null || expectedProfiles <= 0) {
      effectiveStatus = 'unmeasured';
      reasons.push('Chưa đo được số hồ sơ kết nối thực tế trên gateway hoặc thiếu mẫu số kỳ vọng.');
    } else if (ev.missing) {
      effectiveStatus = 'unmeasured';
      reasons.push('Bằng chứng gateway thiếu mốc thời gian observedAt do runtime sinh — chưa đo.');
    } else if (!ev.ok) {
      effectiveStatus = 'unmeasured';
      reasons.push(ev.skewed ? 'Mốc thời gian bằng chứng gateway lệch tương lai — chưa đo.' : 'Dữ liệu số hồ sơ kết nối từ nguồn gateway đã cũ — chưa đo.');
    } else if (connectedProfiles !== expectedProfiles) {
      effectiveStatus = 'warn';
      reasons.push(`Số hồ sơ gateway kết nối lệch kỳ vọng (${connectedProfiles}/${expectedProfiles}).`);
    } else if (reportedExpectedProfiles !== null && reportedExpectedProfiles !== expectedProfiles) {
      effectiveStatus = 'warn';
      reasons.push(`Tệp nguồn gateway khai mẫu số ${reportedExpectedProfiles}, lệch cấu hình kỳ vọng ${expectedProfiles}.`);
    } else if (row.status === 'warn') {
      effectiveStatus = 'warn';
      reasons.push(row.summary || 'Gateway có cảnh báo.');
    } else if (row.status === 'unmeasured') {
      effectiveStatus = 'unmeasured';
      reasons.push(row.summary || 'Chưa đo đủ trạng thái gateway.');
    } else if (row.status === 'ok') {
      effectiveStatus = 'ok';
    } else {
      effectiveStatus = 'unmeasured';
      reasons.push('Trạng thái gateway không xác định — chưa đo.');
    }
  }

  const exposedConnected = isMulti && (!multiValid || !multiConfigConsistent || duplicateProfilesDetected) ? null : connectedProfiles;

  return {
    effectiveStatus,
    label: effectiveStatus === 'ok' ? `Đang chạy (${exposedConnected}/${expectedProfiles})` : statusLabel(effectiveStatus),
    observedAt: clk.createdAt,
    ageSeconds: clk.ageSeconds,
    maxAgeSeconds: t.observationMaxAgeSeconds,
    stale: false,
    missing: false,
    collectorHost: row.collector_host,
    summary: row.summary,
    reasons,
    processActive,
    unitState,
    connectedProfiles: exposedConnected,
    expectedProfiles,
    reportedExpectedProfiles,
    measurementSource,
    evidenceObservedAt,
    ...(duplicateProfilesDetected ? { duplicateProfilesDetected: true } : {}),
    ...(multiScopes ? { gateways: multiScopes } : {}),
  };
}

function extractLiveGatewayIdentity(
  row: ObservationRow | undefined,
  nowMs: number,
  t: OpsThresholds,
): LiveGatewayIdentity | null {
  if (!row) return null;
  const clk = checkRowClock(row, nowMs, t, 'gateway');
  if (!clk.ok || !clk.createdAt) return null;
  const p = row.payload ?? {};
  const source = asString(p.measurementSource);
  if (source !== 'hermes_gateway_state' && source !== 'hermes_gateway_multi_state') return null;
  if (asString(p.gatewayState) !== 'running') return null;
  const pid = asPosInt(p.gatewayPid);
  if (pid === null) return null;

  let identityEvIso: string | null = null;
  if (source === 'hermes_gateway_multi_state') {
    const primaryUnit = normalizeUnitKey(asString(p.primaryGatewayUnit) ?? 'hermes-gateway.service');
    const rawScopes = Array.isArray(p.gatewayScopes) ? p.gatewayScopes : [];
    let matchedPrimary: Record<string, unknown> | null = null;
    let matchingPidCount = 0;
    for (const rawEntry of rawScopes) {
      if (!rawEntry || typeof rawEntry !== 'object' || Array.isArray(rawEntry)) continue;
      const entry = rawEntry as Record<string, unknown>;
      const entryPid = asPosInt(entry.pid);
      if (entryPid === pid) matchingPidCount += 1;
      const entryUnit = asString(entry.unit);
      if (entryUnit && normalizeUnitKey(entryUnit) === primaryUnit) {
        matchedPrimary = entry;
      }
    }
    if (!matchedPrimary || matchingPidCount !== 1) return null;
    if (
      asBoolean(matchedPrimary.processActive) !== true ||
      asString(matchedPrimary.unitState) !== 'active' ||
      asString(matchedPrimary.gatewayState) !== 'running' ||
      asPosInt(matchedPrimary.pid) !== pid
    ) {
      return null;
    }
    const scopeEv = asIso(matchedPrimary.evidenceObservedAt);
    const payloadIdentityEv = asIso(p.gatewayIdentityObservedAt);
    if (!scopeEv) return null;
    if (payloadIdentityEv && Date.parse(payloadIdentityEv) !== Date.parse(scopeEv)) return null;
    identityEvIso = scopeEv;
  } else {
    if (asBoolean(p.processActive) !== true) return null;
    identityEvIso = asIso(p.evidenceObservedAt);
  }

  const ev = checkEvidenceClock(
    identityEvIso,
    clk.createdAt,
    nowMs,
    t.observationMaxAgeSeconds,
    t.futureSkewToleranceSeconds,
  );
  if (!ev.ok) return null;
  const startTime =
    asNonNegInt(p.gatewayStartTime) ??
    asIso(p.gatewayStartTime);
  const startedAt =
    asIso(p.gatewayStartedAt) ??
    (typeof startTime === 'string' ? startTime : null);
  return { pid, startTime, startedAt };
}

function evaluatePluginProfile(
  row: ObservationRow,
  nowMs: number,
  t: OpsThresholds,
  liveGateway: LiveGatewayIdentity | null,
): PluginProfileView {
  const clk = checkRowClock(row, nowMs, t, `plugin ${row.target_key}`);
  const p = row.payload ?? {};
  const profile = asString(p.profile) ?? row.target_key.replace(/^profile:/, '');
  const pluginName = asString(p.pluginName) ?? 'libetech-ai-os-bridge';
  const loadedVersion = asString(p.loadedVersion);
  const expectedVersion = asString(p.expectedVersion);
  const diskVersion = asString(p.diskVersion);
  const loadedPath = asString(p.loadedPath);
  const verificationMethod = asString(p.verificationMethod);
  const duplicateDetected = p.duplicateDetected === true;
  const evidenceObservedAt = asIso(p.evidenceObservedAt);
  const receiptGatewayPid = asPosInt(p.gatewayPid);
  const receiptGatewayStartTime = asNonNegInt(p.gatewayStartTime);
  const diskScanVerified = p.diskScanVerified === true;
  const diskCopyCount = asNonNegInt(p.diskCopyCount);
  const versionMismatch = Boolean(loadedVersion && expectedVersion && loadedVersion !== expectedVersion);
  const reasons: string[] = [];

  if (!clk.ok) {
    reasons.push(clk.reason!);
    return {
      targetKey: row.target_key,
      profile,
      pluginName,
      loadedVersion,
      expectedVersion,
      diskVersion,
      loadedPath,
      verificationMethod,
      duplicateDetected,
      versionMismatch,
      evidenceObservedAt,
      effectiveStatus: 'unmeasured',
      label: clk.label,
      observedAt: clk.createdAt ?? clk.observedAt,
      ageSeconds: clk.ageSeconds,
      maxAgeSeconds: t.observationMaxAgeSeconds,
      stale: true,
      missing: false,
      collectorHost: row.collector_host,
      summary: row.summary,
      reasons,
    };
  }

  let effectiveStatus: EffectiveStatus = 'unmeasured';
  const runtimeVerified = Boolean(verificationMethod && VERIFIED_RUNTIME_METHODS.has(verificationMethod));
  const isPidBoundReceipt = verificationMethod === 'runtime_receipt' && receiptGatewayPid !== null;

  // N2: PID-bound runtime receipts are written once when the plugin loads into the gateway process.
  // They do NOT expire just because the gateway runs >15m, provided gatewayPid + start-time match the live gateway.
  let pidReceiptFailure: string | null = null;
  if (isPidBoundReceipt) {
    if (!evidenceObservedAt) {
      pidReceiptFailure = `Hồ sơ ${profile}: biên nhận plugin runtime thiếu mốc observedAt — chưa đo.`;
    } else {
      const evMs = Date.parse(evidenceObservedAt);
      const createdMs = Date.parse(clk.createdAt!);
      if (
        Math.floor((evMs - createdMs) / 1000) > t.futureSkewToleranceSeconds ||
        Math.floor((evMs - nowMs) / 1000) > t.futureSkewToleranceSeconds
      ) {
        pidReceiptFailure = `Hồ sơ ${profile}: mốc thời gian biên nhận plugin lệch tương lai — chưa đo.`;
      } else if (!liveGateway) {
        pidReceiptFailure = `Hồ sơ ${profile}: chưa xác minh được gateway Hermes đang chạy để đối chiếu PID biên nhận plugin — chưa đo.`;
      } else if (receiptGatewayPid !== liveGateway.pid) {
        pidReceiptFailure = `Hồ sơ ${profile}: biên nhận plugin gắn PID ${receiptGatewayPid}, khác PID gateway đang chạy (${liveGateway.pid}) — chưa đo.`;
      } else {
        let verifiedStart = false;
        if (receiptGatewayStartTime !== null && typeof liveGateway.startTime === 'number') {
          if (receiptGatewayStartTime !== liveGateway.startTime) {
            pidReceiptFailure = `Hồ sơ ${profile}: mốc start_time tiến trình trong biên nhận plugin không khớp gateway hiện tại — chưa đo.`;
          } else {
            verifiedStart = true;
          }
        }
        if (!pidReceiptFailure && liveGateway.startedAt !== null) {
          if (evMs < Date.parse(liveGateway.startedAt)) {
            pidReceiptFailure = `Hồ sơ ${profile}: biên nhận plugin cũ hơn thời điểm khởi động gateway hiện tại — chưa đo.`;
          } else {
            verifiedStart = true;
          }
        }
        if (!pidReceiptFailure && !verifiedStart) {
          pidReceiptFailure = `Hồ sơ ${profile}: thiếu căn cứ start_time hợp lệ để xác minh biên nhận plugin thuộc đúng phiên gateway hiện tại — chưa đo.`;
        }
      }
    }
  }

  // Independently verify loaded runtime version (27-28/11 lesson: never trust collector's 'ok' or disk SHA alone!)
  if (pidReceiptFailure) {
    effectiveStatus = 'unmeasured';
    reasons.push(pidReceiptFailure);
  } else {
    const ev = isPidBoundReceipt
      ? { ok: true, missing: false, skewed: false, stale: false }
      : checkEvidenceClock(evidenceObservedAt, clk.createdAt!, nowMs, t.observationMaxAgeSeconds, t.futureSkewToleranceSeconds);

    const diskMultiCopy = diskCopyCount !== null && diskCopyCount >= 2;
    const diskReceiptMismatch =
      verificationMethod === 'runtime_receipt' &&
      Boolean(diskVersion && loadedVersion && diskVersion !== loadedVersion);

    if (versionMismatch) {
      effectiveStatus = 'warn';
      const splitNote = diskVersion && diskVersion === expectedVersion ? ` (trên đĩa vẫn là ${diskVersion})` : '';
      reasons.push(`Hồ sơ ${profile}: plugin ${pluginName} đang nạp bản ${loadedVersion}, lệch bản kỳ vọng ${expectedVersion}${splitNote}.`);
    }
    if (duplicateDetected || diskMultiCopy) {
      effectiveStatus = 'warn';
      reasons.push(
        diskMultiCopy
          ? `Hồ sơ ${profile}: phát hiện ${diskCopyCount} bản ${pluginName} trong vùng quét plugin trên đĩa.`
          : `Hồ sơ ${profile}: phát hiện bản sao trùng tên của ${pluginName} trong vùng quét runtime.`,
      );
    }
    if (diskReceiptMismatch) {
      effectiveStatus = 'warn';
      reasons.push(`Hồ sơ ${profile}: phiên bản ${pluginName} trên đĩa (${diskVersion}) khác biên nhận runtime (${loadedVersion}).`);
    }
    if (!versionMismatch && !duplicateDetected && !diskMultiCopy && !diskReceiptMismatch) {
      if (!expectedVersion) {
        effectiveStatus = 'unmeasured';
        reasons.push(`Hồ sơ ${profile}: thiếu cấu hình phiên bản plugin kỳ vọng (OPS_EXPECTED_PLUGIN_VERSION) — chưa đo.`);
      } else if (!runtimeVerified || !loadedVersion) {
        effectiveStatus = 'unmeasured';
        reasons.push(`Hồ sơ ${profile}: chưa đo được phiên bản đang nạp thực tế trong runtime (${verificationMethod ?? 'none'}; SHA đĩa và /api/health không đủ).`);
      } else if (verificationMethod === 'runtime_receipt' && (!diskScanVerified || diskCopyCount !== 1 || diskVersion !== loadedVersion)) {
        effectiveStatus = 'unmeasured';
        reasons.push(`Hồ sơ ${profile}: biên nhận runtime thiếu bằng chứng quét đĩa độc lập xác nhận duy nhất 1 bản ${pluginName} khớp phiên bản — chưa đo.`);
      } else if (ev.missing) {
        effectiveStatus = 'unmeasured';
        reasons.push(`Hồ sơ ${profile}: bằng chứng plugin runtime thiếu mốc observedAt do runtime sinh — chưa đo.`);
      } else if (!ev.ok) {
        effectiveStatus = 'unmeasured';
        reasons.push(ev.skewed ? `Hồ sơ ${profile}: mốc thời gian bằng chứng plugin lệch tương lai — chưa đo.` : `Hồ sơ ${profile}: bằng chứng bản plugin đang nạp đã cũ — chưa đo.`);
      } else if (row.status === 'error') {
        effectiveStatus = 'error';
        reasons.push(row.summary || `Hồ sơ ${profile}: lỗi kiểm tra plugin runtime.`);
      } else if (row.status === 'warn') {
        effectiveStatus = 'warn';
        reasons.push(row.summary || `Hồ sơ ${profile}: cảnh báo plugin runtime.`);
      } else if (row.status === 'unmeasured') {
        effectiveStatus = 'unmeasured';
        reasons.push(row.summary || `Hồ sơ ${profile}: chưa đo plugin runtime.`);
      } else if (row.status === 'ok') {
        effectiveStatus = 'ok';
      } else {
        effectiveStatus = 'unmeasured';
        reasons.push(`Hồ sơ ${profile}: trạng thái plugin không xác định — chưa đo.`);
      }
    }
  }

  const label =
    effectiveStatus === 'ok'
      ? `Đang nạp ${loadedVersion}`
      : !pidReceiptFailure && versionMismatch
        ? `Cảnh báo lệch bản (${loadedVersion} ≠ ${expectedVersion})`
        : statusLabel(effectiveStatus);

  return {
    targetKey: row.target_key,
    profile,
    pluginName,
    loadedVersion,
    expectedVersion,
    diskVersion,
    loadedPath,
    verificationMethod,
    duplicateDetected,
    versionMismatch,
    evidenceObservedAt,
    effectiveStatus,
    label,
    observedAt: clk.createdAt,
    ageSeconds: clk.ageSeconds,
    maxAgeSeconds: t.observationMaxAgeSeconds,
    stale: false,
    missing: false,
    collectorHost: row.collector_host,
    summary: row.summary,
    reasons,
  };
}

function evaluatePlugins(
  rows: ObservationRow[],
  nowMs: number,
  t: OpsThresholds,
  requiredProfiles: string[],
  liveGateway: LiveGatewayIdentity | null,
): PluginsCheckView {
  const required = requiredProfiles.length ? requiredProfiles : ['libetech'];
  const profiles = rows.map(r => evaluatePluginProfile(r, nowMs, t, liveGateway));
  const seen = new Set(profiles.map(p => p.profile));

  for (const reqProf of required) {
    if (!seen.has(reqProf)) {
      const msg = `Thiếu quan sát plugin runtime cho hồ sơ bắt buộc ${reqProf} trong lần đo mới nhất.`;
      profiles.push({
        targetKey: `profile:${reqProf}`,
        profile: reqProf,
        pluginName: 'libetech-ai-os-bridge',
        loadedVersion: null,
        expectedVersion: null,
        diskVersion: null,
        loadedPath: null,
        verificationMethod: null,
        duplicateDetected: false,
        versionMismatch: false,
        evidenceObservedAt: null,
        effectiveStatus: 'unmeasured',
        label: 'chưa đo (thiếu hồ sơ)',
        observedAt: null,
        ageSeconds: null,
        maxAgeSeconds: t.observationMaxAgeSeconds,
        stale: false,
        missing: true,
        collectorHost: null,
        summary: msg,
        reasons: [msg],
      });
    }
  }

  profiles.sort((a, b) => a.profile.localeCompare(b.profile));
  const reasons = profiles.flatMap(p => p.reasons);
  let effectiveStatus: EffectiveStatus = 'unmeasured';
  if (profiles.some(p => p.effectiveStatus === 'error')) effectiveStatus = 'error';
  else if (profiles.some(p => p.effectiveStatus === 'warn')) effectiveStatus = 'warn';
  else if (profiles.some(p => p.effectiveStatus === 'unmeasured')) effectiveStatus = 'unmeasured';
  else if (profiles.length > 0 && profiles.every(p => p.effectiveStatus === 'ok')) effectiveStatus = 'ok';

  return {
    effectiveStatus,
    label: effectiveStatus === 'ok' ? `Khớp bản đang nạp (${profiles.length} hồ sơ)` : statusLabel(effectiveStatus),
    profiles,
    reasons,
  };
}

function evaluateOutbox(row: ObservationRow | undefined, nowMs: number, t: OpsThresholds): OutboxCheckView {
  if (!row) {
    return {
      ...baseMissing(t.observationMaxAgeSeconds, 'Thiếu quan sát outbox trong lần đo mới nhất.'),
      unitState: null,
      timerEnabled: null,
      lastRunAt: null,
      lastExitCode: null,
      pendingCount: null,
      uncertainCount: null,
      deadCount: null,
      evidenceObservedAt: null,
    };
  }
  const clk = checkRowClock(row, nowMs, t, 'outbox');
  const p = row.payload ?? {};
  const unitState = asString(p.unitState);
  const loadState = asString(p.loadState);
  const timerEnabled = asBoolean(p.timerEnabled);
  const lastRunAt = asIso(p.lastRunAt);
  const lastExitCode = asInt(p.lastExitCode);
  const pendingCount = asNonNegInt(p.pendingCount);
  const uncertainCount = asNonNegInt(p.uncertainCount);
  const deadCount = asNonNegInt(p.deadCount);
  const evidenceObservedAt = asIso(p.evidenceObservedAt);
  const reasons: string[] = [];

  if (!clk.ok) {
    reasons.push(clk.reason!);
    return {
      effectiveStatus: 'unmeasured',
      label: clk.label,
      observedAt: clk.createdAt ?? clk.observedAt,
      ageSeconds: clk.ageSeconds,
      maxAgeSeconds: t.observationMaxAgeSeconds,
      stale: true,
      missing: false,
      collectorHost: row.collector_host,
      summary: row.summary,
      reasons,
      unitState,
      timerEnabled,
      lastRunAt,
      lastExitCode,
      pendingCount,
      uncertainCount,
      deadCount,
      evidenceObservedAt,
    };
  }

  let effectiveStatus: EffectiveStatus = 'unmeasured';
  const runFresh = freshnessOf(lastRunAt, nowMs, t.outboxRunMaxAgeSeconds, t.futureSkewToleranceSeconds);
  const ev = checkEvidenceClock(evidenceObservedAt, clk.createdAt!, nowMs, t.observationMaxAgeSeconds, t.futureSkewToleranceSeconds);
  if (unitState === 'failed' || (lastExitCode !== null && lastExitCode !== 0) || row.status === 'error') {
    effectiveStatus = 'error';
    reasons.push(`Outbox chạy lỗi (unit=${unitState ?? 'không rõ'}, exit=${lastExitCode ?? 'không rõ'}).`);
  } else if (loadState === 'not-found' || unitState === 'not-found') {
    effectiveStatus = 'unmeasured';
    reasons.push('Unit outbox chưa được cài đặt (LoadState=not-found) — chưa đo.');
  } else if (timerEnabled === false) {
    effectiveStatus = 'warn';
    reasons.push('Timer outbox đang tắt.');
  } else if (timerEnabled !== true) {
    effectiveStatus = 'unmeasured';
    reasons.push('Chưa đo được trạng thái bật/tắt của timer outbox.');
  } else if (!lastRunAt || runFresh.stale) {
    effectiveStatus = 'warn';
    reasons.push('Lần chạy gần nhất của outbox không có hoặc đã quá ngưỡng làm mới.');
  } else if (lastExitCode !== 0) {
    // Explicit positive exit code (0) is mandatory; null exit code NEVER passes as green.
    effectiveStatus = 'unmeasured';
    reasons.push('Outbox có mốc chạy mới nhưng thiếu mã thoát xác định (lastExitCode=null) — chưa đo.');
  } else if (deadCount === null || uncertainCount === null) {
    effectiveStatus = 'unmeasured';
    reasons.push('Chưa đo được số thư chết/bất định (deadCount/uncertainCount=null) của outbox — chưa đo.');
  } else if (ev.missing) {
    effectiveStatus = 'unmeasured';
    reasons.push('Bằng chứng số đếm outbox thiếu mốc thời gian observedAt — chưa đo.');
  } else if (!ev.ok) {
    effectiveStatus = 'unmeasured';
    reasons.push(ev.skewed ? 'Mốc thời gian bằng chứng số đếm outbox lệch tương lai — chưa đo.' : 'Dữ liệu số đếm outbox đã cũ quá ngưỡng — chưa đo.');
  } else if (deadCount > 0 || uncertainCount > 0) {
    effectiveStatus = 'warn';
    reasons.push(`Outbox còn tin lỗi/chưa xác nhận (dead=${deadCount}, uncertain=${uncertainCount}).`);
  } else if (row.status === 'warn') {
    effectiveStatus = 'warn';
    reasons.push(row.summary || 'Outbox có cảnh báo.');
  } else if (row.status === 'unmeasured') {
    effectiveStatus = 'unmeasured';
    reasons.push(row.summary || 'Chưa đo được outbox.');
  } else if (row.status === 'ok') {
    effectiveStatus = 'ok';
  } else {
    effectiveStatus = 'unmeasured';
    reasons.push('Trạng thái outbox không xác định — chưa đo.');
  }

  return {
    effectiveStatus,
    label: loadState === 'not-found' || unitState === 'not-found' ? 'chưa cài / chưa đo' : statusLabel(effectiveStatus),
    observedAt: clk.createdAt,
    ageSeconds: clk.ageSeconds,
    maxAgeSeconds: t.observationMaxAgeSeconds,
    stale: false,
    missing: false,
    collectorHost: row.collector_host,
    summary: row.summary,
    reasons,
    unitState,
    timerEnabled,
    lastRunAt,
    lastExitCode,
    pendingCount,
    uncertainCount,
    deadCount,
    evidenceObservedAt,
  };
}

function evaluateReminders(row: ObservationRow | undefined, nowMs: number, t: OpsThresholds): RemindersCheckView {
  if (!row) {
    return {
      ...baseMissing(t.observationMaxAgeSeconds, 'Thiếu quan sát lịch nhắc (031) trong lần đo mới nhất.'),
      expectedState: null,
      unitState: null,
      loadState: null,
      timerEnabled: null,
      enabledTargets: null,
      lastRunAt: null,
      lastExitCode: null,
    };
  }
  const clk = checkRowClock(row, nowMs, t, 'lịch nhắc');
  const p = row.payload ?? {};
  const rawExpected = asString(p.expectedState);
  const expectedState: RemindersExpectedState | null =
    rawExpected === 'disabled' || rawExpected === 'enabled' ? rawExpected : null;
  const unitState = asString(p.unitState);
  const loadState = asString(p.loadState);
  const serviceLoadState = asString(p.serviceLoadState);
  const timerEnabled = asBoolean(p.timerEnabled);
  const enabledTargets = asNonNegInt(p.enabledTargets);
  const lastRunAt = asIso(p.lastRunAt);
  const lastExitCode = asInt(p.lastExitCode);
  const reasons: string[] = [];

  if (!clk.ok) {
    reasons.push(clk.reason!);
    return {
      effectiveStatus: 'unmeasured',
      label: clk.label,
      observedAt: clk.createdAt ?? clk.observedAt,
      ageSeconds: clk.ageSeconds,
      maxAgeSeconds: t.observationMaxAgeSeconds,
      stale: true,
      missing: false,
      collectorHost: row.collector_host,
      summary: row.summary,
      reasons,
      expectedState,
      unitState,
      loadState,
      timerEnabled,
      enabledTargets,
      lastRunAt,
      lastExitCode,
    };
  }

  let effectiveStatus: EffectiveStatus = 'unmeasured';
  const unitNotFound = loadState === 'not-found' || (loadState === null && unitState === 'not-found');
  const serviceNotFound = serviceLoadState === 'not-found';
  if (unitState === 'failed' || row.status === 'error') {
    effectiveStatus = 'error';
    reasons.push(`Unit lịch nhắc đang lỗi (${unitState ?? 'failed'}).`);
  } else if (!expectedState) {
    effectiveStatus = 'unmeasured';
    reasons.push('Thiếu cấu hình kỳ vọng lịch nhắc (OPS_REMINDERS_EXPECTED=disabled|enabled) — chưa đo.');
  } else if (expectedState === 'disabled') {
    if (timerEnabled === true) {
      effectiveStatus = 'warn';
      reasons.push('Timer lịch nhắc (031) đang bật, lệch cấu hình kỳ vọng đang tắt (OPS_REMINDERS_EXPECTED=disabled).');
    } else if (unitNotFound || (timerEnabled === false && unitState === 'inactive')) {
      if (row.status === 'warn') {
        effectiveStatus = 'warn';
        reasons.push(row.summary || 'Lịch nhắc có cảnh báo.');
      } else if (row.status === 'unmeasured') {
        effectiveStatus = 'unmeasured';
        reasons.push(row.summary || 'Chưa đo được lịch nhắc.');
      } else if (row.status === 'disabled' || row.status === 'ok') {
        effectiveStatus = 'disabled';
      } else {
        effectiveStatus = 'unmeasured';
        reasons.push('Trạng thái lịch nhắc không xác định — chưa đo.');
      }
    } else {
      effectiveStatus = 'unmeasured';
      reasons.push('Chưa đo được trạng thái unit lịch nhắc (031).');
    }
  } else {
    // expectedState === 'enabled': unit must exist, timer enabled, recent run fresh and exit 0.
    if (unitNotFound || serviceNotFound) {
      effectiveStatus = 'warn';
      reasons.push('Cấu hình kỳ vọng bật lịch nhắc (OPS_REMINDERS_EXPECTED=enabled) nhưng unit chưa được cài đặt (LoadState=not-found).');
    } else if (timerEnabled === false) {
      effectiveStatus = 'warn';
      reasons.push('Cấu hình kỳ vọng bật lịch nhắc (OPS_REMINDERS_EXPECTED=enabled) nhưng timer đang tắt.');
    } else if (timerEnabled !== true) {
      effectiveStatus = 'unmeasured';
      reasons.push('Chưa đo được trạng thái bật/tắt của timer lịch nhắc.');
    } else {
      const runFresh = freshnessOf(lastRunAt, nowMs, t.remindersRunMaxAgeSeconds, t.futureSkewToleranceSeconds);
      if (lastExitCode !== null && lastExitCode !== 0) {
        effectiveStatus = 'error';
        reasons.push(`Lịch nhắc thoát mã lỗi ${lastExitCode}.`);
      } else if (!lastRunAt || runFresh.stale) {
        effectiveStatus = 'warn';
        reasons.push('Lịch nhắc đang bật nhưng chưa thấy lần chạy mới trong ngưỡng.');
      } else if (lastExitCode !== 0) {
        effectiveStatus = 'unmeasured';
        reasons.push('Lịch nhắc đang bật nhưng thiếu mã thoát xác định (lastExitCode=null) — chưa đo.');
      } else if (row.status === 'warn') {
        effectiveStatus = 'warn';
        reasons.push(row.summary || 'Lịch nhắc có cảnh báo.');
      } else if (row.status === 'unmeasured') {
        effectiveStatus = 'unmeasured';
        reasons.push(row.summary || 'Chưa đo được lịch nhắc.');
      } else if (row.status === 'ok') {
        effectiveStatus = 'ok';
      } else {
        effectiveStatus = 'unmeasured';
        reasons.push('Trạng thái lịch nhắc không xác định — chưa đo.');
      }
    }
  }

  const label =
    effectiveStatus === 'disabled'
      ? 'Đang tắt (đúng cấu hình)'
      : unitNotFound && effectiveStatus === 'unmeasured'
        ? 'chưa cài / chưa đo'
        : statusLabel(effectiveStatus);

  return {
    effectiveStatus,
    label,
    observedAt: clk.createdAt,
    ageSeconds: clk.ageSeconds,
    maxAgeSeconds: t.observationMaxAgeSeconds,
    stale: false,
    missing: false,
    collectorHost: row.collector_host,
    summary: row.summary,
    reasons,
    expectedState,
    unitState,
    loadState,
    timerEnabled,
    enabledTargets,
    lastRunAt,
    lastExitCode,
  };
}

function evaluateBackup(row: ObservationRow | undefined, nowMs: number, t: OpsThresholds): BackupCheckView {
  if (!row) {
    return {
      ...baseMissing(t.observationMaxAgeSeconds, 'Thiếu quan sát bản sao lưu gần nhất trong lần đo mới nhất.'),
      lastBackupAt: null,
      archiveName: null,
      archiveSha256: null,
      shaVerified: null,
      sizeBytes: null,
      restoreVerifiedAt: null,
      restoreVerified: null,
      matchedTables: null,
    };
  }
  const clk = checkRowClock(row, nowMs, t, 'sao lưu');
  const p = row.payload ?? {};
  const lastBackupAt = asIso(p.lastBackupAt);
  const archiveName = asString(p.archiveName);
  const rawSha = asString(p.archiveSha256);
  const archiveSha256 = rawSha && SHA256_RE.test(rawSha) ? rawSha : null;
  const shaVerified = asBoolean(p.shaVerified);
  const sizeBytes = asNonNegInt(p.sizeBytes);
  const restoreVerifiedAt = asIso(p.restoreVerifiedAt);
  const rawRestoreVerified = asBoolean(p.restoreVerified);
  const rawMatchedTables = asNonNegInt(p.matchedTables);
  const restoreReceiptArchiveName = asString(p.restoreReceiptArchiveName);
  const restoreReceiptShaMismatch =
    p.restoreReceiptShaMismatch === true ||
    (restoreReceiptArchiveName !== null &&
      archiveName !== null &&
      restoreReceiptArchiveName === archiveName &&
      p.restoreReceiptMatchesLatest === false);
  const restoreReceiptMatchesLatest =
    restoreReceiptShaMismatch || p.restoreReceiptMatchesLatest === false
      ? false
      : !restoreReceiptArchiveName || !archiveName || restoreReceiptArchiveName === archiveName;
  const restoreReceiptPassed =
    asBoolean(p.restoreReceiptPassed) ?? (restoreReceiptArchiveName !== null ? rawRestoreVerified : null);
  // S4 + T1: Only attribute restoreVerified/matchedTables to the latest archive when receipt matches both name and SHA.
  const restoreVerified = restoreReceiptMatchesLatest ? rawRestoreVerified : null;
  const matchedTables = restoreReceiptMatchesLatest ? rawMatchedTables : null;
  const verifyMaxAge = t.backupVerifyMaxAgeSeconds ?? DEFAULT_OPS_THRESHOLDS.backupVerifyMaxAgeSeconds ?? 8 * 24 * 3600;
  const restoreReceiptStale = Boolean(
    restoreVerifiedAt && freshnessOf(restoreVerifiedAt, nowMs, verifyMaxAge, t.futureSkewToleranceSeconds).stale,
  );
  const reasons: string[] = [];

  if (!clk.ok) {
    reasons.push(clk.reason!);
    return {
      effectiveStatus: 'unmeasured',
      label: clk.label,
      observedAt: clk.createdAt ?? clk.observedAt,
      ageSeconds: clk.ageSeconds,
      maxAgeSeconds: t.observationMaxAgeSeconds,
      stale: true,
      missing: false,
      collectorHost: row.collector_host,
      summary: row.summary,
      reasons,
      lastBackupAt,
      archiveName,
      archiveSha256,
      shaVerified,
      sizeBytes,
      restoreVerifiedAt,
      restoreVerified,
      matchedTables,
    };
  }

  let effectiveStatus: EffectiveStatus = 'unmeasured';
  const backupFresh = freshnessOf(lastBackupAt, nowMs, t.backupMaxAgeSeconds, t.futureSkewToleranceSeconds);
  if (row.status === 'error') {
    effectiveStatus = 'error';
    reasons.push(row.summary || 'Kiểm tra sao lưu gặp lỗi.');
  } else if (!lastBackupAt || !archiveName) {
    effectiveStatus = 'unmeasured';
    reasons.push('Chưa thấy bản sao lưu CSDL gần nhất.');
  } else if (sizeBytes === null || sizeBytes <= 0) {
    effectiveStatus = 'warn';
    reasons.push('Bản sao lưu rỗng (0 byte) hoặc thiếu kích thước hợp lệ.');
  } else if (backupFresh.stale) {
    effectiveStatus = 'warn';
    reasons.push('Bản sao lưu gần nhất đã quá ngưỡng 26 giờ.');
  } else if (shaVerified === false) {
    effectiveStatus = 'warn';
    reasons.push('SHA-256 thực tế của bản sao lưu không khớp tệp .sha256 đi kèm.');
  } else if (restoreReceiptShaMismatch) {
    effectiveStatus = 'warn';
    reasons.push('Biên nhận phục hồi thử cùng tên nhưng SHA-256 khác bản đang có — bản sao lưu đã thay đổi sau khi phục hồi thử.');
  } else if (!archiveSha256) {
    effectiveStatus = 'warn';
    reasons.push('Bản sao lưu thiếu SHA-256 hợp lệ.');
  } else if (
    restoreVerified === false &&
    restoreReceiptMatchesLatest &&
    !restoreReceiptStale
  ) {
    effectiveStatus = 'warn';
    reasons.push('Biên nhận phục hồi thử gần nhất không đạt.');
  } else if (shaVerified !== true) {
    effectiveStatus = 'unmeasured';
    reasons.push('Bản sao lưu chưa được bộ thu thập tự băm SHA-256 khớp nội dung hiện tại (vượt trần băm hoặc chưa đo) — chưa đo.');
  } else if (row.status === 'warn') {
    effectiveStatus = 'warn';
    reasons.push(row.summary || 'Sao lưu có cảnh báo.');
  } else if (row.status === 'unmeasured') {
    effectiveStatus = 'unmeasured';
    reasons.push(row.summary || 'Chưa đo đủ thông tin sao lưu.');
  } else if (row.status === 'ok') {
    effectiveStatus = 'ok';
  } else {
    effectiveStatus = 'unmeasured';
    reasons.push('Trạng thái sao lưu không xác định — chưa đo.');
  }

  const offhost = evaluateOffhost(p.offhost, nowMs);
  if (offhost.status === 'error' || (offhost.status === 'unmeasured' && effectiveStatus === 'ok')) {
    effectiveStatus = offhost.status;
    reasons.push('Bản sao ngoài máy · ' + offhost.label);
  }

  return {
    offhost,
    effectiveStatus,
    label: statusLabel(effectiveStatus),
    observedAt: clk.createdAt,
    ageSeconds: clk.ageSeconds,
    maxAgeSeconds: t.observationMaxAgeSeconds,
    stale: false,
    missing: false,
    collectorHost: row.collector_host,
    summary: row.summary,
    reasons,
    lastBackupAt,
    archiveName,
    archiveSha256,
    shaVerified,
    sizeBytes,
    restoreVerifiedAt,
    restoreVerified,
    matchedTables,
    ...(restoreReceiptArchiveName !== null
      ? { restoreReceiptArchiveName, restoreReceiptPassed, restoreReceiptMatchesLatest }
      : {}),
    ...(restoreReceiptShaMismatch ? { restoreReceiptShaMismatch: true } : {}),
    ...(restoreVerifiedAt !== null ? { restoreReceiptStale } : {}),
  };
}

/**
 * Pure server-side default-deny evaluation of the SINGLE LATEST observation run (chosen by DB `created_at`).
 * Green (`isGreen = true`) requires every mandatory item present in that latest run, fresh by DB clock,
 * non-skewed, with positive runtime evidence matching operator configuration.
 */
export function evaluateOpsStatus(
  rows: ObservationRow[],
  now: Date = new Date(),
  thresholds: OpsThresholds = DEFAULT_OPS_THRESHOLDS,
  expectations: OpsExpectations = DEFAULT_OPS_EXPECTATIONS,
): OpsStatusEvaluation {
  const nowMs = now.getTime();
  // Select the single latest run_id strictly by DB created_at DESC, id DESC (never collector observed_at!)
  const sortedByDbClock = [...rows].sort((a, b) => {
    const ca = Date.parse(asIso(a.created_at) ?? '') || 0;
    const cb = Date.parse(asIso(b.created_at) ?? '') || 0;
    if (cb !== ca) return cb - ca;
    return b.id.localeCompare(a.id);
  });

  const latestRunId = sortedByDbClock[0]?.run_id ?? null;
  const runRows = latestRunId ? sortedByDbClock.filter(r => r.run_id === latestRunId) : [];

  const latest = new Map<string, ObservationRow>();
  for (const r of runRows) {
    const k = `${r.kind}::${r.target_key}`;
    if (!latest.has(k)) latest.set(k, r);
  }

  const pickSingle = (kind: ObservationKind) => {
    const matches = [...latest.values()].filter(r => r.kind === kind);
    return matches[0];
  };
  const pluginRows = [...latest.values()].filter(r => r.kind === 'plugin_runtime');

  const gatewayRow = pickSingle('gateway');
  const gateway = evaluateGateway(gatewayRow, nowMs, thresholds);
  const liveGateway = extractLiveGatewayIdentity(gatewayRow, nowMs, thresholds);
  const plugins = evaluatePlugins(pluginRows, nowMs, thresholds, expectations.requiredPluginProfiles, liveGateway);
  const outbox = evaluateOutbox(pickSingle('outbox'), nowMs, thresholds);
  const reminders = evaluateReminders(pickSingle('reminders'), nowMs, thresholds);
  const backup = evaluateBackup(pickSingle('backup'), nowMs, thresholds);

  const statuses: EffectiveStatus[] = [
    gateway.effectiveStatus,
    plugins.effectiveStatus,
    outbox.effectiveStatus,
    reminders.effectiveStatus,
    backup.effectiveStatus,
  ];
  let overallStatus: OverallOpsStatus = 'unmeasured';
  if (statuses.includes('error')) overallStatus = 'error';
  else if (statuses.includes('warn')) overallStatus = 'warn';
  else if (statuses.includes('unmeasured')) overallStatus = 'unmeasured';
  else if (
    gateway.effectiveStatus === 'ok' &&
    plugins.effectiveStatus === 'ok' &&
    outbox.effectiveStatus === 'ok' &&
    (reminders.effectiveStatus === 'ok' || reminders.effectiveStatus === 'disabled') &&
    backup.effectiveStatus === 'ok'
  ) {
    overallStatus = 'ok';
  }

  const alerts = [
    ...gateway.reasons,
    ...plugins.reasons,
    ...outbox.reasons,
    ...reminders.reasons,
    ...backup.reasons,
  ];

  const overallLabel =
    overallStatus === 'ok'
      ? 'Đạt ngưỡng quan sát'
      : overallStatus === 'error'
        ? 'Có lỗi vận hành cần xử lý'
        : overallStatus === 'warn'
          ? 'Có cảnh báo vận hành'
          : 'Chưa đo đủ (chưa có hoặc quá hạn quan sát)';

  return {
    evaluatedAt: now.toISOString(),
    runId: latestRunId,
    overallStatus,
    overallLabel,
    isGreen: overallStatus === 'ok',
    thresholds,
    alerts,
    gateway,
    plugins,
    outbox,
    reminders,
    backup,
  };
}

export class OpsStatusService {
  constructor(private db: Database) {}

  async snapshot(
    principal: Principal,
    opts: { now?: Date; thresholds?: OpsThresholds; expectations?: OpsExpectations } = {},
  ): Promise<OpsStatusEvaluation> {
    if (!principal?.id || !principal.tenantId) {
      throw new AppError('UNAUTHENTICATED', 'Cần đăng nhập để xem trạng thái vận hành.', 401);
    }
    if (!canViewOpsStatus(principal)) {
      throw new AppError('FORBIDDEN', 'Cần quyền quản trị tài khoản hoặc BoM Tech để xem trạng thái vận hành.', 403);
    }

    const { dbNow, rows } = await this.db.transaction(async tx => {
      await tx.query('SET LOCAL ROLE libetech_runtime');
      await tx.query("SELECT set_config('app.tenant_id', $1, true)", [principal.tenantId]);
      const nowRes = await tx.query<{ db_now: Date | string }>('SELECT now() AS db_now');
      const result = await tx.query<ObservationRow>(
        `WITH latest_run AS (
           SELECT run_id
           FROM ops.observations
           WHERE tenant_id = $1
           ORDER BY created_at DESC, id DESC
           LIMIT 1
         )
         SELECT o.id, o.observed_at, o.created_at, o.collector_host, o.collector_version,
                o.run_id, o.kind, o.target_key, o.status, o.summary, o.payload
         FROM ops.observations o
         JOIN latest_run lr ON lr.run_id = o.run_id
         WHERE o.tenant_id = $1
         ORDER BY o.kind, o.target_key, o.created_at DESC, o.id DESC`,
        [principal.tenantId],
      );
      return {
        dbNow: new Date(nowRes.rows[0].db_now),
        rows: result.rows,
      };
    });

    return evaluateOpsStatus(
      rows,
      opts.now ?? dbNow,
      opts.thresholds ?? DEFAULT_OPS_THRESHOLDS,
      opts.expectations ?? DEFAULT_OPS_EXPECTATIONS,
    );
  }
}
