import { execFile } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { lstat, readdir, readFile } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { z } from 'zod';
import type { Database } from './db';
import type { ObservationKind, RawObservationStatus } from './ops-status';
import { APP_VERSION } from './version';

export type ObservationInput = {
  runId: string;
  observedAt: string;
  collectorHost: string;
  collectorVersion: string;
  kind: ObservationKind;
  targetKey: string;
  status: RawObservationStatus;
  summary: string;
  payload: Record<string, unknown>;
};

export type SystemdUnitInfo = {
  activeState: string;
  subState: string;
  unitFileState: string;
  result: string;
  execMainStatus: number | null;
  execMainExitTimestampUs: string | null;
};

export type OpsCollectorConfig = {
  gatewayUnit: string;
  outboxUnit: string;
  remindersUnit: string;
  expectedPluginVersion: string;
  expectedProfiles: number;
  gatewayStatusFile?: string;
  pluginRuntimeFile?: string;
  backupDir?: string;
  backupVerifyReceiptFile?: string;
  pluginDiskManifestPath?: string;
};

export type OpsCollectorDeps = {
  now?: () => Date;
  hostname?: () => string;
  readSystemdUnit?: (unitName: string) => Promise<SystemdUnitInfo | null>;
};

const SAFE_UNIT_RE = /^[A-Za-z0-9@._-]{1,128}$/;
const SAFE_HOST_RE = /^[A-Za-z0-9._-]{1,128}$/;
const SAFE_ARCHIVE_RE = /^[A-Za-z0-9._-]+\.(?:dump|sql\.gz|tar\.gz)$/;
const SHA256_RE = /^[a-f0-9]{64}$/;
const MAX_JSON_FILE_BYTES = 256 * 1024;

// Defense-in-depth patterns blocking secrets, connection strings, bot tokens, private keys, and Telegram group chat IDs
const FORBIDDEN_PATTERNS: { name: string; re: RegExp }[] = [
  { name: 'db_url', re: /postgres(?:ql)?:\/\//i },
  { name: 'bearer_token', re: /\bBearer\s+[A-Za-z0-9._~+/=-]{8,}/i },
  { name: 'secret_kv', re: /\b(?:password|passwd|secret|api[_-]?key|token)\s*[:=]\s*\S+/i },
  { name: 'telegram_bot_token', re: /\b[0-9]{8,10}:[A-Za-z0-9_-]{30,}\b/ },
  { name: 'private_key', re: /-----BEGIN [A-Z ]*PRIVATE KEY-----/ },
  { name: 'telegram_group_chat_id', re: /(?:^|[\s,:;"'(\[{=])-(?:100)?[1-9][0-9]{6,}(?:$|[\s,;:"')\]}])/ },
];

const observationSchema = z.object({
  runId: z.string().uuid(),
  observedAt: z.string().datetime({ offset: true }),
  collectorHost: z.string().regex(SAFE_HOST_RE),
  collectorVersion: z.string().min(1).max(64),
  kind: z.enum(['gateway', 'plugin_runtime', 'outbox', 'reminders', 'backup']),
  targetKey: z.string().regex(/^[A-Za-z0-9._:/-]{1,128}$/),
  status: z.enum(['ok', 'warn', 'error', 'disabled', 'unmeasured']),
  summary: z.string().max(300),
  payload: z.record(z.string(), z.unknown()),
}).strict();

function scanStrings(value: unknown, visitor: (s: string) => void): void {
  if (typeof value === 'string') {
    visitor(value);
  } else if (Array.isArray(value)) {
    for (const item of value) scanStrings(item, visitor);
  } else if (value && typeof value === 'object') {
    for (const [k, v] of Object.entries(value)) {
      visitor(k);
      scanStrings(v, visitor);
    }
  }
}

export function assertNoSecretsInObservation(obs: ObservationInput): void {
  const parsed = observationSchema.parse(obs);
  const serialized = JSON.stringify(parsed.payload);
  if (Buffer.byteLength(serialized, 'utf8') > 8192) {
    throw new Error('Observation payload exceeds 8192 bytes.');
  }
  const check = (text: string) => {
    for (const p of FORBIDDEN_PATTERNS) {
      if (p.re.test(text)) {
        throw new Error(`Forbidden secret or sensitive identifier detected in observation (${p.name}).`);
      }
    }
  };
  check(parsed.collectorHost);
  check(parsed.collectorVersion);
  check(parsed.targetKey);
  check(parsed.summary);
  scanStrings(parsed.payload, check);
}

/** Reads an operator-managed JSON status file fail-closed: rejects symlinks, world-writable files, and oversized files. */
async function readSafeJsonFile(filePath: string): Promise<{ data: unknown; mtimeIso: string } | null> {
  try {
    const st = await lstat(filePath);
    if (st.isSymbolicLink() || !st.isFile()) return null;
    if ((st.mode & 0o002) !== 0) return null;
    if (st.size > MAX_JSON_FILE_BYTES) return null;
    const raw = await readFile(filePath, 'utf8');
    return { data: JSON.parse(raw), mtimeIso: st.mtime.toISOString() };
  } catch {
    return null;
  }
}

/** Reads disk version from a plugin.yaml without trusting it as runtime proof (for split-brain visibility only). */
async function readDiskPluginVersion(manifestPath?: string): Promise<string | null> {
  if (!manifestPath) return null;
  try {
    const st = await lstat(manifestPath);
    if (st.isSymbolicLink() || !st.isFile() || st.size > 16384) return null;
    const text = await readFile(manifestPath, 'utf8');
    const m = text.match(/^\s*version\s*:\s*["']?([0-9A-Za-z._-]+)["']?\s*$/m);
    return m ? m[1] : null;
  } catch {
    return null;
  }
}

export function parseSystemdTimestampToUs(raw: string | undefined): string | null {
  if (!raw || raw === 'n/a' || raw === '0') return null;
  const trimmed = raw.trim();
  // systemctl --timestamp=unix prints @<epoch_seconds> (or @<seconds>.<subsec>), timezone-independent
  const unixMatch = trimmed.match(/^@(\d+)(?:\.(\d{1,6}))?$/);
  if (unixMatch) {
    const secs = Number(unixMatch[1]);
    if (!Number.isFinite(secs) || secs <= 0) return null;
    const sub = (unixMatch[2] ?? '').padEnd(6, '0');
    return String(secs * 1_000_000 + Number(sub));
  }
  const parsed = Date.parse(trimmed);
  if (!Number.isNaN(parsed) && parsed > 0) return String(parsed * 1000);
  return null;
}

export function defaultReadSystemdUnit(unitName: string): Promise<SystemdUnitInfo | null> {
  if (!SAFE_UNIT_RE.test(unitName)) return Promise.resolve(null);
  return new Promise(resolve => {
    try {
      execFile(
        'systemctl',
        [
          '--user',
          'show',
          '--timestamp=unix',
          unitName,
          '--property=ActiveState,SubState,UnitFileState,Result,ExecMainStatus,ExecMainExitTimestamp',
        ],
        { encoding: 'utf8', timeout: 5000 },
        (error, stdout) => {
          if (error || !stdout.trim()) return resolve(null);
          const map: Record<string, string> = {};
          for (const line of stdout.split('\n')) {
            const idx = line.indexOf('=');
            if (idx > 0) map[line.slice(0, idx).trim()] = line.slice(idx + 1).trim();
          }
          const rawStatus = map.ExecMainStatus;
          const execMainStatus = rawStatus !== undefined && /^\d+$/.test(rawStatus) ? Number(rawStatus) : null;
          resolve({
            activeState: map.ActiveState || 'unknown',
            subState: map.SubState || 'unknown',
            unitFileState: map.UnitFileState || 'unknown',
            result: map.Result || 'unknown',
            execMainStatus,
            execMainExitTimestampUs: parseSystemdTimestampToUs(map.ExecMainExitTimestamp),
          });
        },
      );
    } catch {
      resolve(null);
    }
  });
}

function usToIso(us: string | null): string | null {
  if (!us || !/^\d+$/.test(us)) return null;
  const ms = Math.floor(Number(us) / 1000);
  if (!Number.isFinite(ms) || ms <= 0) return null;
  return new Date(ms).toISOString();
}

function cleanIso(value: unknown, fallback: string | null = null): string | null {
  if (typeof value !== 'string' || !value.trim()) return fallback;
  const ms = Date.parse(value);
  return Number.isNaN(ms) ? fallback : new Date(ms).toISOString();
}

const gatewayStatusFileSchema = z.object({
  connectedProfiles: z.number().int().min(0).max(1000),
  expectedProfiles: z.number().int().min(1).max(1000).optional(),
  observedAt: z.string().datetime({ offset: true }).optional(),
}).strict();

const pluginProfileEntrySchema = z.object({
  profile: z.string().regex(/^[A-Za-z0-9._-]{1,64}$/),
  pluginName: z.string().regex(/^[A-Za-z0-9._-]{1,64}$/).default('libetech-ai-os-bridge'),
  loadedVersion: z.string().regex(/^[0-9A-Za-z._-]{1,32}$/).nullable(),
  diskVersion: z.string().regex(/^[0-9A-Za-z._-]{1,32}$/).nullable().optional(),
  loadedPath: z.string().max(240).nullable().optional(),
  verificationMethod: z.enum(['runtime_probe', 'runtime_log', 'runtime_receipt', 'disk_only', 'none']),
  duplicateDetected: z.boolean().optional(),
  observedAt: z.string().datetime({ offset: true }).optional(),
}).strict();

const pluginRuntimeFileSchema = z.object({
  observedAt: z.string().datetime({ offset: true }).optional(),
  profiles: z.array(pluginProfileEntrySchema).max(50),
}).strict();

const backupReceiptSchema = z.object({
  verifiedAt: z.string().datetime({ offset: true }),
  archiveName: z.string().regex(SAFE_ARCHIVE_RE),
  archiveSha256: z.string().regex(SHA256_RE),
  passed: z.boolean(),
  matchedTables: z.number().int().min(0).max(10000).optional(),
}).strict();

async function inspectBackupDir(backupDir?: string, receiptFile?: string): Promise<{
  status: RawObservationStatus;
  summary: string;
  payload: Record<string, unknown>;
}> {
  if (!backupDir) {
    return {
      status: 'unmeasured',
      summary: 'Chưa cấu hình thư mục sao lưu (OPS_BACKUP_DIR).',
      payload: {
        lastBackupAt: null,
        archiveName: null,
        archiveSha256: null,
        sizeBytes: null,
        restoreVerifiedAt: null,
        restoreVerified: null,
        matchedTables: null,
      },
    };
  }
  try {
    const dirStat = await lstat(backupDir);
    if (dirStat.isSymbolicLink() || !dirStat.isDirectory()) {
      return {
        status: 'unmeasured',
        summary: 'Thư mục sao lưu không hợp lệ hoặc là symlink.',
        payload: {
          lastBackupAt: null,
          archiveName: null,
          archiveSha256: null,
          sizeBytes: null,
          restoreVerifiedAt: null,
          restoreVerified: null,
          matchedTables: null,
        },
      };
    }
    const entries = await readdir(backupDir);
    let latest: { name: string; mtimeMs: number; size: number } | null = null;
    for (const name of entries) {
      if (!SAFE_ARCHIVE_RE.test(name)) continue;
      const full = path.join(backupDir, name);
      const st = await lstat(full).catch(() => null);
      if (!st || st.isSymbolicLink() || !st.isFile()) continue;
      if (!latest || st.mtimeMs > latest.mtimeMs) {
        latest = { name, mtimeMs: st.mtimeMs, size: st.size };
      }
    }
    if (!latest) {
      return {
        status: 'unmeasured',
        summary: 'Không tìm thấy tệp sao lưu nào trong thư mục sao lưu.',
        payload: {
          lastBackupAt: null,
          archiveName: null,
          archiveSha256: null,
          sizeBytes: null,
          restoreVerifiedAt: null,
          restoreVerified: null,
          matchedTables: null,
        },
      };
    }

    let archiveSha256: string | null = null;
    const shaFile = path.join(backupDir, latest.name + '.sha256');
    const shaStat = await lstat(shaFile).catch(() => null);
    if (shaStat && !shaStat.isSymbolicLink() && shaStat.isFile() && shaStat.size <= 1024) {
      const content = await readFile(shaFile, 'utf8').catch(() => '');
      const m = content.trim().match(/^([a-f0-9]{64})(?:\s|$)/);
      if (m) archiveSha256 = m[1];
    }

    let restoreVerifiedAt: string | null = null;
    let restoreVerified: boolean | null = null;
    let matchedTables: number | null = null;
    if (receiptFile) {
      const parsedReceipt = await readSafeJsonFile(receiptFile);
      if (parsedReceipt) {
        const res = backupReceiptSchema.safeParse(parsedReceipt.data);
        if (res.success && res.data.archiveName === latest.name && (!archiveSha256 || res.data.archiveSha256 === archiveSha256)) {
          restoreVerifiedAt = res.data.verifiedAt;
          restoreVerified = res.data.passed;
          matchedTables = res.data.matchedTables ?? null;
          if (!archiveSha256) archiveSha256 = res.data.archiveSha256;
        }
      }
    }

    const status: RawObservationStatus = !archiveSha256 || restoreVerified === false ? 'warn' : 'ok';
    return {
      status,
      summary: status === 'ok'
        ? `Bản sao lưu gần nhất: ${latest.name}`
        : !archiveSha256
          ? `Thiếu SHA-256 cho bản sao lưu ${latest.name}`
          : `Phục hồi thử gần nhất không đạt cho ${latest.name}`,
      payload: {
        lastBackupAt: new Date(latest.mtimeMs).toISOString(),
        archiveName: latest.name,
        archiveSha256,
        sizeBytes: latest.size,
        restoreVerifiedAt,
        restoreVerified,
        matchedTables,
      },
    };
  } catch {
    return {
      status: 'error',
      summary: 'Không đọc được thư mục sao lưu.',
      payload: {
        lastBackupAt: null,
        archiveName: null,
        archiveSha256: null,
        sizeBytes: null,
        restoreVerifiedAt: null,
        restoreVerified: null,
        matchedTables: null,
      },
    };
  }
}

export async function collectOpsObservations(
  config: OpsCollectorConfig,
  deps: OpsCollectorDeps = {},
): Promise<ObservationInput[]> {
  const now = (deps.now ?? (() => new Date()))();
  const observedAt = now.toISOString();
  const rawHost = (deps.hostname ?? (() => os.hostname()))().replace(/[^A-Za-z0-9._-]/g, '-').slice(0, 128) || 'unknown-host';
  const readUnit = deps.readSystemdUnit ?? defaultReadSystemdUnit;
  const runId = randomUUID();
  const out: ObservationInput[] = [];

  // 1. Gateway (process + connected profiles n/20)
  const gwUnit = await readUnit(config.gatewayUnit);
  const gwActive = gwUnit ? gwUnit.activeState === 'active' : null;
  let connectedProfiles: number | null = null;
  let expectedProfiles = config.expectedProfiles;
  let measurementSource = 'systemd_only_profiles_unmeasured';
  let gwEvidenceAt: string | null = null;

  if (config.gatewayStatusFile) {
    const safeFile = await readSafeJsonFile(config.gatewayStatusFile);
    if (safeFile) {
      const parsed = gatewayStatusFileSchema.safeParse(safeFile.data);
      if (parsed.success) {
        connectedProfiles = parsed.data.connectedProfiles;
        expectedProfiles = parsed.data.expectedProfiles ?? config.expectedProfiles;
        gwEvidenceAt = cleanIso(parsed.data.observedAt, safeFile.mtimeIso);
        measurementSource = 'gateway_runtime_status';
      }
    }
  }

  let gwStatus: RawObservationStatus = 'unmeasured';
  let gwSummary = 'Chưa đo được trạng thái gateway.';
  if (gwActive === false || gwUnit?.activeState === 'failed') {
    gwStatus = 'error';
    gwSummary = `Gateway không chạy (${gwUnit?.activeState ?? 'inactive'}).`;
  } else if (gwActive === true && connectedProfiles !== null) {
    if (connectedProfiles < expectedProfiles) {
      gwStatus = 'warn';
      gwSummary = `Gateway đang chạy nhưng chỉ kết nối ${connectedProfiles}/${expectedProfiles} hồ sơ.`;
    } else {
      gwStatus = 'ok';
      gwSummary = `Gateway đang chạy (${connectedProfiles}/${expectedProfiles} hồ sơ).`;
    }
  } else if (gwActive === true) {
    gwStatus = 'unmeasured';
    gwSummary = 'Tiến trình gateway đang chạy nhưng chưa đo được số hồ sơ kết nối thực tế.';
  }

  out.push({
    runId,
    observedAt,
    collectorHost: rawHost,
    collectorVersion: APP_VERSION,
    kind: 'gateway',
    targetKey: 'hermes-gateway',
    status: gwStatus,
    summary: gwSummary,
    payload: {
      processActive: gwActive,
      unitState: gwUnit?.activeState ?? 'unknown',
      connectedProfiles,
      expectedProfiles,
      measurementSource,
      evidenceObservedAt: gwEvidenceAt,
    },
  });

  // 2. Loaded plugin version per profile (27-28/11 lesson: runtime evidence, NEVER disk SHA alone!)
  const diskVersion = await readDiskPluginVersion(config.pluginDiskManifestPath);
  let recordedProfiles = 0;
  if (config.pluginRuntimeFile) {
    const safeFile = await readSafeJsonFile(config.pluginRuntimeFile);
    if (safeFile) {
      const parsed = pluginRuntimeFileSchema.safeParse(safeFile.data);
      if (parsed.success) {
        for (const prof of parsed.data.profiles) {
          const evAt = cleanIso(prof.observedAt ?? parsed.data.observedAt, safeFile.mtimeIso);
          const mismatch = Boolean(prof.loadedVersion && prof.loadedVersion !== config.expectedPluginVersion);
          const duplicate = prof.duplicateDetected === true;
          const verifiedMethod = ['runtime_probe', 'runtime_log', 'runtime_receipt'].includes(prof.verificationMethod);
          let st: RawObservationStatus = 'ok';
          let sum = `Hồ sơ ${prof.profile}: đang nạp ${prof.loadedVersion ?? 'không rõ'}.`;
          if (mismatch) {
            st = 'warn';
            sum = `Hồ sơ ${prof.profile}: đang nạp ${prof.loadedVersion}, lệch bản kỳ vọng ${config.expectedPluginVersion}.`;
          } else if (duplicate) {
            st = 'warn';
            sum = `Hồ sơ ${prof.profile}: phát hiện bản sao plugin trùng tên.`;
          } else if (!verifiedMethod || !prof.loadedVersion) {
            st = 'unmeasured';
            sum = `Hồ sơ ${prof.profile}: chưa đo được phiên bản đang nạp thực tế trong runtime.`;
          }
          out.push({
            runId,
            observedAt,
            collectorHost: rawHost,
            collectorVersion: APP_VERSION,
            kind: 'plugin_runtime',
            targetKey: `profile:${prof.profile}`,
            status: st,
            summary: sum,
            payload: {
              profile: prof.profile,
              pluginName: prof.pluginName,
              loadedVersion: prof.loadedVersion,
              expectedVersion: config.expectedPluginVersion,
              diskVersion: prof.diskVersion ?? (prof.profile === 'libetech' ? diskVersion : null),
              loadedPath: prof.loadedPath ?? null,
              verificationMethod: prof.verificationMethod,
              duplicateDetected: duplicate,
              evidenceObservedAt: evAt,
            },
          });
          recordedProfiles++;
        }
      }
    }
  }
  if (recordedProfiles === 0) {
    out.push({
      runId,
      observedAt,
      collectorHost: rawHost,
      collectorVersion: APP_VERSION,
      kind: 'plugin_runtime',
      targetKey: 'profile:libetech',
      status: 'unmeasured',
      summary: 'Chưa có bằng chứng runtime của bản plugin đang nạp (không dùng SHA đĩa làm bằng chứng xanh).',
      payload: {
        profile: 'libetech',
        pluginName: 'libetech-ai-os-bridge',
        loadedVersion: null,
        expectedVersion: config.expectedPluginVersion,
        diskVersion,
        loadedPath: null,
        verificationMethod: diskVersion ? 'disk_only' : 'none',
        duplicateDetected: false,
        evidenceObservedAt: null,
      },
    });
  }

  // 3. Outbox latest run
  const outboxTimer = await readUnit(`${config.outboxUnit}.timer`);
  const outboxSvc = await readUnit(`${config.outboxUnit}.service`);
  const outboxEnabled = outboxTimer ? outboxTimer.unitFileState === 'enabled' || outboxTimer.activeState === 'active' : null;
  const outboxLastRunAt = outboxSvc ? usToIso(outboxSvc.execMainExitTimestampUs) : null;
  const outboxExit = outboxSvc?.execMainStatus ?? null;
  let outboxStatus: RawObservationStatus = 'unmeasured';
  let outboxSummary = 'Chưa đo được unit outbox.';
  if (outboxSvc?.activeState === 'failed' || (outboxExit !== null && outboxExit !== 0)) {
    outboxStatus = 'error';
    outboxSummary = `Outbox lỗi (state=${outboxSvc?.activeState ?? 'unknown'}, exit=${outboxExit ?? 'unknown'}).`;
  } else if (outboxEnabled === false) {
    outboxStatus = 'warn';
    outboxSummary = 'Timer outbox đang tắt.';
  } else if (outboxEnabled === true && outboxLastRunAt) {
    outboxStatus = 'ok';
    outboxSummary = `Outbox hoạt động (exit=${outboxExit ?? 0}).`;
  } else if (outboxEnabled === true) {
    outboxStatus = 'warn';
    outboxSummary = 'Timer outbox đang bật nhưng chưa ghi nhận lần chạy.';
  }

  out.push({
    runId,
    observedAt,
    collectorHost: rawHost,
    collectorVersion: APP_VERSION,
    kind: 'outbox',
    targetKey: config.outboxUnit,
    status: outboxStatus,
    summary: outboxSummary,
    payload: {
      unitState: outboxSvc?.activeState === 'failed' ? 'failed' : (outboxTimer?.activeState ?? 'unknown'),
      timerEnabled: outboxEnabled,
      lastRunAt: outboxLastRunAt,
      lastExitCode: outboxExit,
      pendingCount: null,
      uncertainCount: null,
      deadCount: null,
    },
  });

  // 4. Reminders latest run (read-only; NEVER enables migration 031 reminders)
  const remTimer = await readUnit(`${config.remindersUnit}.timer`);
  const remSvc = await readUnit(`${config.remindersUnit}.service`);
  const remEnabled = remTimer ? remTimer.unitFileState === 'enabled' || remTimer.activeState === 'active' : null;
  const remLastRunAt = remSvc ? usToIso(remSvc.execMainExitTimestampUs) : null;
  const remExit = remSvc?.execMainStatus ?? null;
  let remStatus: RawObservationStatus = 'unmeasured';
  let remSummary = 'Chưa đo được unit lịch nhắc (031).';
  if (remSvc?.activeState === 'failed' || (remEnabled === true && remExit !== null && remExit !== 0)) {
    remStatus = 'error';
    remSummary = `Unit lịch nhắc lỗi (exit=${remExit ?? 'unknown'}).`;
  } else if (remEnabled === false) {
    remStatus = 'disabled';
    remSummary = 'Lịch nhắc (031) đang tắt chủ đích.';
  } else if (remEnabled === true && remLastRunAt) {
    remStatus = 'ok';
    remSummary = `Lịch nhắc đang bật (exit=${remExit ?? 0}).`;
  } else if (remEnabled === true) {
    remStatus = 'warn';
    remSummary = 'Timer lịch nhắc đang bật nhưng chưa ghi nhận lần chạy.';
  }

  out.push({
    runId,
    observedAt,
    collectorHost: rawHost,
    collectorVersion: APP_VERSION,
    kind: 'reminders',
    targetKey: config.remindersUnit,
    status: remStatus,
    summary: remSummary,
    payload: {
      unitState: remSvc?.activeState === 'failed' ? 'failed' : (remTimer?.activeState ?? 'unknown'),
      timerEnabled: remEnabled,
      enabledTargets: null,
      lastRunAt: remLastRunAt,
      lastExitCode: remExit,
    },
  });

  // 5. Latest backup metadata (pointers & SHA-256 hash only; FA #1 compliant)
  const bk = await inspectBackupDir(config.backupDir, config.backupVerifyReceiptFile);
  out.push({
    runId,
    observedAt,
    collectorHost: rawHost,
    collectorVersion: APP_VERSION,
    kind: 'backup',
    targetKey: 'libetech-ai-os-postgres',
    status: bk.status,
    summary: bk.summary,
    payload: bk.payload,
  });

  for (const item of out) assertNoSecretsInObservation(item);
  return out;
}

/**
 * Inserts collected observations into ops.observations using ONLY the single-table write-only role libetech_ops_observer.
 * Uses no RETURNING clause (works with strictly INSERT-only privileges, zero SELECT privilege).
 */
export async function writeOpsObservations(
  db: Database,
  tenantId: string,
  observations: ObservationInput[],
): Promise<number> {
  if (!/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(tenantId)) {
    throw new Error('LIBETECH_TENANT_ID must be a valid UUID.');
  }
  for (const obs of observations) assertNoSecretsInObservation(obs);
  if (!observations.length) return 0;

  await db.transaction(async tx => {
    await tx.query('SET LOCAL ROLE libetech_ops_observer');
    await tx.query("SELECT set_config('app.tenant_id', $1, true)", [tenantId]);
    for (const obs of observations) {
      await tx.query(
        `INSERT INTO ops.observations(
           tenant_id, observed_at, collector_host, collector_version, run_id, kind, target_key, status, summary, payload
         ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10::jsonb)
         ON CONFLICT DO NOTHING`,
        [
          tenantId,
          obs.observedAt,
          obs.collectorHost,
          obs.collectorVersion,
          obs.runId,
          obs.kind,
          obs.targetKey,
          obs.status,
          obs.summary,
          JSON.stringify(obs.payload),
        ],
      );
    }
  });
  return observations.length;
}
