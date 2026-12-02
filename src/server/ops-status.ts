import type { Database } from './db';
import { AppError } from './errors';
import type { HealthIntegrations } from './health-status';
import type { Principal } from './types';

export type ObservationKind = 'gateway' | 'plugin_runtime' | 'outbox' | 'reminders' | 'backup';
export type RawObservationStatus = 'ok' | 'warn' | 'error' | 'disabled' | 'unmeasured';
export type EffectiveStatus = 'ok' | 'warn' | 'error' | 'disabled' | 'unmeasured';
export type OverallOpsStatus = 'ok' | 'warn' | 'error' | 'unmeasured';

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
  /** Max allowed clock skew into the future for observed_at (default 60s). */
  futureSkewToleranceSeconds: number;
};

export const DEFAULT_OPS_THRESHOLDS: OpsThresholds = {
  observationMaxAgeSeconds: 900,
  outboxRunMaxAgeSeconds: 900,
  remindersRunMaxAgeSeconds: 1800,
  backupMaxAgeSeconds: 26 * 3600,
  futureSkewToleranceSeconds: 60,
};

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

export type GatewayCheckView = BaseCheckView & {
  processActive: boolean | null;
  unitState: string | null;
  connectedProfiles: number | null;
  expectedProfiles: number | null;
  measurementSource: string | null;
  evidenceObservedAt: string | null;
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
};

export type RemindersCheckView = BaseCheckView & {
  unitState: string | null;
  timerEnabled: boolean | null;
  enabledTargets: number | null;
  lastRunAt: string | null;
  lastExitCode: number | null;
};

export type BackupCheckView = BaseCheckView & {
  lastBackupAt: string | null;
  archiveName: string | null;
  archiveSha256: string | null;
  sizeBytes: number | null;
  restoreVerifiedAt: string | null;
  restoreVerified: boolean | null;
  matchedTables: number | null;
};

export type OpsStatusEvaluation = {
  evaluatedAt: string;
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

function statusLabel(status: EffectiveStatus): string {
  switch (status) {
    case 'ok':
      return 'Đạt ngưỡng quan sát';
    case 'warn':
      return 'Cảnh báo';
    case 'error':
      return 'Lỗi cần xử lý';
    case 'disabled':
      return 'Đang tắt (chủ đích)';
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

function evaluateGateway(row: ObservationRow | undefined, nowMs: number, t: OpsThresholds): GatewayCheckView {
  if (!row) {
    return {
      ...baseMissing(t.observationMaxAgeSeconds, 'Chưa có quan sát gateway trong ops.observations.'),
      processActive: null,
      unitState: null,
      connectedProfiles: null,
      expectedProfiles: null,
      measurementSource: null,
      evidenceObservedAt: null,
    };
  }
  const observedAt = asIso(row.observed_at);
  const f = freshnessOf(observedAt, nowMs, t.observationMaxAgeSeconds, t.futureSkewToleranceSeconds);
  const p = row.payload ?? {};
  const processActive = asBoolean(p.processActive);
  const unitState = asString(p.unitState);
  const connectedProfiles = asNonNegInt(p.connectedProfiles);
  const expectedProfiles = asNonNegInt(p.expectedProfiles);
  const measurementSource = asString(p.measurementSource);
  const evidenceObservedAt = asIso(p.evidenceObservedAt);
  const reasons: string[] = [];

  if (f.stale) {
    reasons.push(f.futureSkew ? 'Mốc thời gian quan sát lệch về tương lai — chưa đo.' : `Quan sát gateway đã quá ngưỡng ${t.observationMaxAgeSeconds}s — chưa đo.`);
    return {
      effectiveStatus: 'unmeasured',
      label: 'chưa đo (quá hạn)',
      observedAt,
      ageSeconds: f.ageSeconds,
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
      measurementSource,
      evidenceObservedAt,
    };
  }

  let effectiveStatus: EffectiveStatus = 'ok';
  if (processActive === false || unitState === 'failed' || unitState === 'inactive' || row.status === 'error') {
    effectiveStatus = 'error';
    reasons.push(`Tiến trình gateway không hoạt động (${unitState ?? 'không rõ'}).`);
  } else if (processActive !== true) {
    effectiveStatus = 'unmeasured';
    reasons.push('Chưa đo được trạng thái tiến trình gateway.');
  } else {
    const inner = freshnessOf(evidenceObservedAt, nowMs, t.observationMaxAgeSeconds, t.futureSkewToleranceSeconds);
    if (connectedProfiles === null || expectedProfiles === null || expectedProfiles <= 0) {
      effectiveStatus = 'unmeasured';
      reasons.push('Chưa đo được số hồ sơ kết nối thực tế trên gateway.');
    } else if (inner.stale) {
      effectiveStatus = 'unmeasured';
      reasons.push('Dữ liệu số hồ sơ kết nối từ nguồn gateway đã cũ — chưa đo.');
    } else if (connectedProfiles < expectedProfiles) {
      effectiveStatus = 'warn';
      reasons.push(`Số hồ sơ gateway kết nối thấp hơn kỳ vọng (${connectedProfiles}/${expectedProfiles}).`);
    } else if (row.status === 'warn') {
      effectiveStatus = 'warn';
      reasons.push(row.summary || 'Gateway có cảnh báo.');
    } else if (row.status === 'unmeasured') {
      effectiveStatus = 'unmeasured';
      reasons.push(row.summary || 'Chưa đo đủ trạng thái gateway.');
    }
  }

  return {
    effectiveStatus,
    label: effectiveStatus === 'ok' ? `Đang chạy (${connectedProfiles}/${expectedProfiles})` : statusLabel(effectiveStatus),
    observedAt,
    ageSeconds: f.ageSeconds,
    maxAgeSeconds: t.observationMaxAgeSeconds,
    stale: false,
    missing: false,
    collectorHost: row.collector_host,
    summary: row.summary,
    reasons,
    processActive,
    unitState,
    connectedProfiles,
    expectedProfiles,
    measurementSource,
    evidenceObservedAt,
  };
}

function evaluatePluginProfile(row: ObservationRow, nowMs: number, t: OpsThresholds): PluginProfileView {
  const observedAt = asIso(row.observed_at);
  const f = freshnessOf(observedAt, nowMs, t.observationMaxAgeSeconds, t.futureSkewToleranceSeconds);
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
  const versionMismatch = Boolean(loadedVersion && expectedVersion && loadedVersion !== expectedVersion);
  const reasons: string[] = [];

  if (f.stale) {
    reasons.push(`Quan sát plugin hồ sơ ${profile} đã quá ngưỡng ${t.observationMaxAgeSeconds}s — chưa đo.`);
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
      label: 'chưa đo (quá hạn)',
      observedAt,
      ageSeconds: f.ageSeconds,
      maxAgeSeconds: t.observationMaxAgeSeconds,
      stale: true,
      missing: false,
      collectorHost: row.collector_host,
      summary: row.summary,
      reasons,
    };
  }

  let effectiveStatus: EffectiveStatus = 'ok';
  const runtimeVerified = Boolean(verificationMethod && VERIFIED_RUNTIME_METHODS.has(verificationMethod));
  const inner = freshnessOf(evidenceObservedAt, nowMs, t.observationMaxAgeSeconds, t.futureSkewToleranceSeconds);

  // Independently verify loaded runtime version (27-28/11 lesson: never trust collector's 'ok' or disk SHA alone!)
  if (versionMismatch) {
    effectiveStatus = 'warn';
    const splitNote = diskVersion && diskVersion === expectedVersion ? ` (trên đĩa vẫn là ${diskVersion})` : '';
    reasons.push(`Hồ sơ ${profile}: plugin ${pluginName} đang nạp bản ${loadedVersion}, lệch bản kỳ vọng ${expectedVersion}${splitNote}.`);
  }
  if (duplicateDetected) {
    if (effectiveStatus === 'ok') effectiveStatus = 'warn';
    reasons.push(`Hồ sơ ${profile}: phát hiện bản sao trùng tên của ${pluginName} trong vùng quét runtime.`);
  }
  if (!versionMismatch && !duplicateDetected) {
    if (!runtimeVerified || !loadedVersion || !expectedVersion) {
      effectiveStatus = 'unmeasured';
      reasons.push(`Hồ sơ ${profile}: chưa đo được phiên bản đang nạp thực tế trong runtime (${verificationMethod ?? 'none'}; SHA đĩa và /api/health không đủ).`);
    } else if (inner.stale) {
      effectiveStatus = 'unmeasured';
      reasons.push(`Hồ sơ ${profile}: bằng chứng bản plugin đang nạp đã cũ — chưa đo.`);
    } else if (row.status === 'error') {
      effectiveStatus = 'error';
      reasons.push(row.summary || `Hồ sơ ${profile}: lỗi kiểm tra plugin runtime.`);
    } else if (row.status === 'warn') {
      effectiveStatus = 'warn';
      reasons.push(row.summary || `Hồ sơ ${profile}: cảnh báo plugin runtime.`);
    } else if (row.status === 'unmeasured') {
      effectiveStatus = 'unmeasured';
      reasons.push(row.summary || `Hồ sơ ${profile}: chưa đo plugin runtime.`);
    }
  }

  const label =
    effectiveStatus === 'ok'
      ? `Đang nạp ${loadedVersion}`
      : versionMismatch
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
    observedAt,
    ageSeconds: f.ageSeconds,
    maxAgeSeconds: t.observationMaxAgeSeconds,
    stale: false,
    missing: false,
    collectorHost: row.collector_host,
    summary: row.summary,
    reasons,
  };
}

function evaluatePlugins(rows: ObservationRow[], nowMs: number, t: OpsThresholds): PluginsCheckView {
  if (!rows.length) {
    return {
      effectiveStatus: 'unmeasured',
      label: 'chưa đo',
      profiles: [],
      reasons: ['Chưa có quan sát phiên bản plugin đang nạp theo hồ sơ.'],
    };
  }
  const profiles = rows.map(r => evaluatePluginProfile(r, nowMs, t)).sort((a, b) => a.profile.localeCompare(b.profile));
  const reasons = profiles.flatMap(p => p.reasons);
  let effectiveStatus: EffectiveStatus = 'ok';
  if (profiles.some(p => p.effectiveStatus === 'error')) effectiveStatus = 'error';
  else if (profiles.some(p => p.effectiveStatus === 'warn')) effectiveStatus = 'warn';
  else if (profiles.some(p => p.effectiveStatus === 'unmeasured')) effectiveStatus = 'unmeasured';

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
      ...baseMissing(t.observationMaxAgeSeconds, 'Chưa có quan sát outbox trong ops.observations.'),
      unitState: null,
      timerEnabled: null,
      lastRunAt: null,
      lastExitCode: null,
      pendingCount: null,
      uncertainCount: null,
      deadCount: null,
    };
  }
  const observedAt = asIso(row.observed_at);
  const f = freshnessOf(observedAt, nowMs, t.observationMaxAgeSeconds, t.futureSkewToleranceSeconds);
  const p = row.payload ?? {};
  const unitState = asString(p.unitState);
  const timerEnabled = asBoolean(p.timerEnabled);
  const lastRunAt = asIso(p.lastRunAt);
  const lastExitCode = asInt(p.lastExitCode);
  const pendingCount = asNonNegInt(p.pendingCount);
  const uncertainCount = asNonNegInt(p.uncertainCount);
  const deadCount = asNonNegInt(p.deadCount);
  const reasons: string[] = [];

  if (f.stale) {
    reasons.push(`Quan sát outbox đã quá ngưỡng ${t.observationMaxAgeSeconds}s — chưa đo.`);
    return {
      effectiveStatus: 'unmeasured',
      label: 'chưa đo (quá hạn)',
      observedAt,
      ageSeconds: f.ageSeconds,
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
    };
  }

  let effectiveStatus: EffectiveStatus = 'ok';
  const runFresh = freshnessOf(lastRunAt, nowMs, t.outboxRunMaxAgeSeconds, t.futureSkewToleranceSeconds);
  if (unitState === 'failed' || (lastExitCode !== null && lastExitCode !== 0) || row.status === 'error') {
    effectiveStatus = 'error';
    reasons.push(`Outbox chạy lỗi (unit=${unitState ?? 'không rõ'}, exit=${lastExitCode ?? 'không rõ'}).`);
  } else if (timerEnabled === false) {
    effectiveStatus = 'warn';
    reasons.push('Timer outbox đang tắt.');
  } else if (!lastRunAt || runFresh.stale) {
    effectiveStatus = 'warn';
    reasons.push('Lần chạy gần nhất của outbox không có hoặc đã quá ngưỡng làm mới.');
  } else if ((deadCount ?? 0) > 0 || (uncertainCount ?? 0) > 0) {
    effectiveStatus = 'warn';
    reasons.push(`Outbox còn tin lỗi/chưa xác nhận (dead=${deadCount ?? 0}, uncertain=${uncertainCount ?? 0}).`);
  } else if (row.status === 'warn') {
    effectiveStatus = 'warn';
    reasons.push(row.summary || 'Outbox có cảnh báo.');
  } else if (row.status === 'unmeasured') {
    effectiveStatus = 'unmeasured';
    reasons.push(row.summary || 'Chưa đo được outbox.');
  }

  return {
    effectiveStatus,
    label: statusLabel(effectiveStatus),
    observedAt,
    ageSeconds: f.ageSeconds,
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
  };
}

function evaluateReminders(row: ObservationRow | undefined, nowMs: number, t: OpsThresholds): RemindersCheckView {
  if (!row) {
    return {
      ...baseMissing(t.observationMaxAgeSeconds, 'Chưa có quan sát lịch nhắc (031) trong ops.observations.'),
      unitState: null,
      timerEnabled: null,
      enabledTargets: null,
      lastRunAt: null,
      lastExitCode: null,
    };
  }
  const observedAt = asIso(row.observed_at);
  const f = freshnessOf(observedAt, nowMs, t.observationMaxAgeSeconds, t.futureSkewToleranceSeconds);
  const p = row.payload ?? {};
  const unitState = asString(p.unitState);
  const timerEnabled = asBoolean(p.timerEnabled);
  const enabledTargets = asNonNegInt(p.enabledTargets);
  const lastRunAt = asIso(p.lastRunAt);
  const lastExitCode = asInt(p.lastExitCode);
  const reasons: string[] = [];

  if (f.stale) {
    reasons.push(`Quan sát lịch nhắc đã quá ngưỡng ${t.observationMaxAgeSeconds}s — chưa đo.`);
    return {
      effectiveStatus: 'unmeasured',
      label: 'chưa đo (quá hạn)',
      observedAt,
      ageSeconds: f.ageSeconds,
      maxAgeSeconds: t.observationMaxAgeSeconds,
      stale: true,
      missing: false,
      collectorHost: row.collector_host,
      summary: row.summary,
      reasons,
      unitState,
      timerEnabled,
      enabledTargets,
      lastRunAt,
      lastExitCode,
    };
  }

  let effectiveStatus: EffectiveStatus = 'disabled';
  if (unitState === 'failed' || row.status === 'error') {
    effectiveStatus = 'error';
    reasons.push(`Unit lịch nhắc đang lỗi (${unitState ?? 'failed'}).`);
  } else if (timerEnabled === false) {
    effectiveStatus = 'disabled';
  } else if (timerEnabled === true) {
    const runFresh = freshnessOf(lastRunAt, nowMs, t.remindersRunMaxAgeSeconds, t.futureSkewToleranceSeconds);
    if (lastExitCode !== null && lastExitCode !== 0) {
      effectiveStatus = 'error';
      reasons.push(`Lịch nhắc thoát mã lỗi ${lastExitCode}.`);
    } else if (!lastRunAt || runFresh.stale) {
      effectiveStatus = 'warn';
      reasons.push('Lịch nhắc đang bật nhưng chưa thấy lần chạy mới trong ngưỡng.');
    } else if (row.status === 'warn') {
      effectiveStatus = 'warn';
      reasons.push(row.summary || 'Lịch nhắc có cảnh báo.');
    } else {
      effectiveStatus = 'ok';
    }
  } else {
    effectiveStatus = 'unmeasured';
    reasons.push('Chưa đo được trạng thái bật/tắt của timer lịch nhắc.');
  }

  return {
    effectiveStatus,
    label: statusLabel(effectiveStatus),
    observedAt,
    ageSeconds: f.ageSeconds,
    maxAgeSeconds: t.observationMaxAgeSeconds,
    stale: false,
    missing: false,
    collectorHost: row.collector_host,
    summary: row.summary,
    reasons,
    unitState,
    timerEnabled,
    enabledTargets,
    lastRunAt,
    lastExitCode,
  };
}

function evaluateBackup(row: ObservationRow | undefined, nowMs: number, t: OpsThresholds): BackupCheckView {
  if (!row) {
    return {
      ...baseMissing(t.observationMaxAgeSeconds, 'Chưa có quan sát bản sao lưu gần nhất trong ops.observations.'),
      lastBackupAt: null,
      archiveName: null,
      archiveSha256: null,
      sizeBytes: null,
      restoreVerifiedAt: null,
      restoreVerified: null,
      matchedTables: null,
    };
  }
  const observedAt = asIso(row.observed_at);
  const f = freshnessOf(observedAt, nowMs, t.observationMaxAgeSeconds, t.futureSkewToleranceSeconds);
  const p = row.payload ?? {};
  const lastBackupAt = asIso(p.lastBackupAt);
  const archiveName = asString(p.archiveName);
  const rawSha = asString(p.archiveSha256);
  const archiveSha256 = rawSha && SHA256_RE.test(rawSha) ? rawSha : null;
  const sizeBytes = asNonNegInt(p.sizeBytes);
  const restoreVerifiedAt = asIso(p.restoreVerifiedAt);
  const restoreVerified = asBoolean(p.restoreVerified);
  const matchedTables = asNonNegInt(p.matchedTables);
  const reasons: string[] = [];

  if (f.stale) {
    reasons.push(`Quan sát sao lưu đã quá ngưỡng ${t.observationMaxAgeSeconds}s — chưa đo.`);
    return {
      effectiveStatus: 'unmeasured',
      label: 'chưa đo (quá hạn)',
      observedAt,
      ageSeconds: f.ageSeconds,
      maxAgeSeconds: t.observationMaxAgeSeconds,
      stale: true,
      missing: false,
      collectorHost: row.collector_host,
      summary: row.summary,
      reasons,
      lastBackupAt,
      archiveName,
      archiveSha256,
      sizeBytes,
      restoreVerifiedAt,
      restoreVerified,
      matchedTables,
    };
  }

  let effectiveStatus: EffectiveStatus = 'ok';
  const backupFresh = freshnessOf(lastBackupAt, nowMs, t.backupMaxAgeSeconds, t.futureSkewToleranceSeconds);
  if (row.status === 'error') {
    effectiveStatus = 'error';
    reasons.push(row.summary || 'Kiểm tra sao lưu gặp lỗi.');
  } else if (!lastBackupAt || !archiveName) {
    effectiveStatus = 'unmeasured';
    reasons.push('Chưa thấy bản sao lưu CSDL gần nhất.');
  } else if (backupFresh.stale) {
    effectiveStatus = 'warn';
    reasons.push('Bản sao lưu gần nhất đã quá ngưỡng 26 giờ.');
  } else if (!archiveSha256) {
    effectiveStatus = 'warn';
    reasons.push('Bản sao lưu thiếu SHA-256 hợp lệ.');
  } else if (restoreVerified === false && restoreVerifiedAt !== null) {
    effectiveStatus = 'warn';
    reasons.push('Biên nhận phục hồi thử gần nhất không đạt.');
  } else if (row.status === 'warn') {
    effectiveStatus = 'warn';
    reasons.push(row.summary || 'Sao lưu có cảnh báo.');
  } else if (row.status === 'unmeasured') {
    effectiveStatus = 'unmeasured';
    reasons.push(row.summary || 'Chưa đo đủ thông tin sao lưu.');
  }

  return {
    effectiveStatus,
    label: statusLabel(effectiveStatus),
    observedAt,
    ageSeconds: f.ageSeconds,
    maxAgeSeconds: t.observationMaxAgeSeconds,
    stale: false,
    missing: false,
    collectorHost: row.collector_host,
    summary: row.summary,
    reasons,
    lastBackupAt,
    archiveName,
    archiveSha256,
    sizeBytes,
    restoreVerifiedAt,
    restoreVerified,
    matchedTables,
  };
}

/**
 * Pure server-side evaluation of latest observation rows.
 * Never trusts collector status blindly: enforces staleness («chưa đo»),
 * loaded plugin version verification (27-28/11 lesson), and fail-closed overall status.
 */
export function evaluateOpsStatus(
  rows: ObservationRow[],
  now: Date = new Date(),
  thresholds: OpsThresholds = DEFAULT_OPS_THRESHOLDS,
): OpsStatusEvaluation {
  const nowMs = now.getTime();
  // Deduplicate to latest row per (kind, target_key) by observed_at DESC, created_at DESC, id DESC
  const latest = new Map<string, ObservationRow>();
  const sorted = [...rows].sort((a, b) => {
    const oa = Date.parse(asIso(a.observed_at) ?? '') || 0;
    const ob = Date.parse(asIso(b.observed_at) ?? '') || 0;
    if (ob !== oa) return ob - oa;
    const ca = Date.parse(asIso(a.created_at) ?? '') || 0;
    const cb = Date.parse(asIso(b.created_at) ?? '') || 0;
    if (cb !== ca) return cb - ca;
    return b.id.localeCompare(a.id);
  });
  for (const r of sorted) {
    const k = `${r.kind}::${r.target_key}`;
    if (!latest.has(k)) latest.set(k, r);
  }

  const pickSingle = (kind: ObservationKind) => {
    for (const r of latest.values()) if (r.kind === kind) return r;
    return undefined;
  };
  const pluginRows = [...latest.values()].filter(r => r.kind === 'plugin_runtime');

  const gateway = evaluateGateway(pickSingle('gateway'), nowMs, thresholds);
  const plugins = evaluatePlugins(pluginRows, nowMs, thresholds);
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
  let overallStatus: OverallOpsStatus = 'ok';
  if (statuses.includes('error')) overallStatus = 'error';
  else if (statuses.includes('warn')) overallStatus = 'warn';
  else if (statuses.includes('unmeasured')) overallStatus = 'unmeasured';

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
    opts: { now?: Date; thresholds?: OpsThresholds } = {},
  ): Promise<OpsStatusEvaluation> {
    if (!principal?.id || !principal.tenantId) {
      throw new AppError('UNAUTHENTICATED', 'Cần đăng nhập để xem trạng thái vận hành.', 401);
    }
    if (!canViewOpsStatus(principal)) {
      throw new AppError('FORBIDDEN', 'Cần quyền quản trị tài khoản hoặc BoM Tech để xem trạng thái vận hành.', 403);
    }

    const rows = await this.db.transaction(async tx => {
      await tx.query('SET LOCAL ROLE libetech_runtime');
      await tx.query("SELECT set_config('app.tenant_id', $1, true)", [principal.tenantId]);
      const result = await tx.query<ObservationRow>(
        `SELECT DISTINCT ON (kind, target_key)
           id, observed_at, created_at, collector_host, collector_version, run_id, kind, target_key, status, summary, payload
         FROM ops.observations
         WHERE tenant_id = $1
         ORDER BY kind, target_key, observed_at DESC, created_at DESC, id DESC`,
        [principal.tenantId],
      );
      return result.rows;
    });

    return evaluateOpsStatus(rows, opts.now ?? new Date(), opts.thresholds ?? DEFAULT_OPS_THRESHOLDS);
  }
}
