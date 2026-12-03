import { execFile } from 'node:child_process';
import { createHash, randomUUID } from 'node:crypto';
import { createReadStream } from 'node:fs';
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
  loadState?: string;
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
  /** Mandatory expected bridge plugin version from release config; null/missing forces plugin check to «chưa đo». */
  expectedPluginVersion?: string | null;
  expectedProfiles: number;
  /** Required plugin profile names that must appear in every observation run (default: ['libetech']). */
  requiredPluginProfiles?: string[];
  gatewayStatusFile?: string;
  pluginRuntimeFile?: string;
  outboxStatusFile?: string;
  backupDir?: string;
  backupVerifyReceiptFile?: string;
  pluginDiskManifestPath?: string;
  /** Cap (bytes) for streaming SHA-256 verification of latest backup archive (default: 512 MiB). */
  maxBackupHashBytes?: number;
};

export type OpsCollectorDeps = {
  now?: () => Date;
  hostname?: () => string;
  readSystemdUnit?: (unitName: string) => Promise<SystemdUnitInfo | null>;
};

const SAFE_UNIT_RE = /^[A-Za-z0-9@._-]{1,128}$/;
const SAFE_HOST_RE = /^[A-Za-z0-9._-]{1,128}$/;
const SAFE_ARCHIVE_RE = /^[A-Za-z0-9._-]+\.(?:dump|sql\.gz|tar\.gz)$/;
const SAFE_VERSION_RE = /^[0-9A-Za-z._-]{1,32}$/;
const SHA256_RE = /^[a-f0-9]{64}$/;
const MAX_JSON_FILE_BYTES = 256 * 1024;
const DEFAULT_MAX_BACKUP_HASH_BYTES = 512 * 1024 * 1024;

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
async function readSafeJsonFile(filePath: string): Promise<{ data: unknown } | null> {
  try {
    const st = await lstat(filePath);
    if (st.isSymbolicLink() || !st.isFile()) return null;
    if ((st.mode & 0o002) !== 0) return null;
    if (st.size > MAX_JSON_FILE_BYTES) return null;
    const raw = await readFile(filePath, 'utf8');
    return { data: JSON.parse(raw) };
  } catch {
    return null;
  }
}

/** Streams SHA-256 of a regular non-symlink file bounded by maxBytes; returns null if missing/oversized/empty/error. */
async function sha256RegularFileCapped(filePath: string, maxBytes: number): Promise<string | null> {
  try {
    const st = await lstat(filePath);
    if (st.isSymbolicLink() || !st.isFile() || st.size <= 0 || st.size > maxBytes) return null;
    return await new Promise<string | null>((resolve) => {
      const hash = createHash('sha256');
      let seen = 0;
      const stream = createReadStream(filePath);
      stream.on('data', (chunk: Buffer | string) => {
        const buf = typeof chunk === 'string' ? Buffer.from(chunk) : chunk;
        seen += buf.length;
        if (seen > maxBytes) {
          stream.destroy();
          resolve(null);
          return;
        }
        hash.update(buf);
      });
      stream.on('end', () => resolve(seen > 0 ? hash.digest('hex') : null));
      stream.on('error', () => resolve(null));
    });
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
          '--property=LoadState,ActiveState,SubState,UnitFileState,Result,ExecMainStatus,ExecMainExitTimestamp',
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
            loadState: map.LoadState || 'unknown',
            activeState: map.ActiveState || 'unknown',
            subState: map.SubState || 'unknown',
            unitFileState: map.UnitFileState ?? '',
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

function isUnitNotFound(unit: SystemdUnitInfo | null): boolean {
  if (!unit) return false;
  if (unit.loadState === 'not-found') return true;
  if (unit.unitFileState === 'not-found') return true;
  if (unit.unitFileState === '' && unit.activeState === 'inactive') return true;
  return false;
}

function usToIso(us: string | null): string | null {
  if (!us || !/^\d+$/.test(us)) return null;
  const ms = Math.floor(Number(us) / 1000);
  if (!Number.isFinite(ms) || ms <= 0) return null;
  return new Date(ms).toISOString();
}

function cleanIso(value: unknown): string | null {
  if (typeof value !== 'string' || !value.trim()) return null;
  const ms = Date.parse(value);
  return Number.isNaN(ms) ? null : new Date(ms).toISOString();
}

const gatewayStatusFileSchema = z.object({
  connectedProfiles: z.number().int().min(0).max(1000),
  expectedProfiles: z.number().int().min(1).max(1000).optional(),
  observedAt: z.string().datetime({ offset: true }).optional(),
}).strict();

const pluginProfileEntrySchema = z.object({
  profile: z.string().regex(/^[A-Za-z0-9._-]{1,64}$/),
  pluginName: z.string().regex(/^[A-Za-z0-9._-]{1,64}$/).default('libetech-ai-os-bridge'),
  loadedVersion: z.string().regex(SAFE_VERSION_RE).nullable(),
  diskVersion: z.string().regex(SAFE_VERSION_RE).nullable().optional(),
  loadedPath: z.string().max(240).nullable().optional(),
  verificationMethod: z.enum(['runtime_probe', 'runtime_log', 'runtime_receipt', 'disk_only', 'none']),
  duplicateDetected: z.boolean().optional(),
  observedAt: z.string().datetime({ offset: true }).optional(),
}).strict();

const pluginRuntimeFileSchema = z.object({
  observedAt: z.string().datetime({ offset: true }).optional(),
  profiles: z.array(pluginProfileEntrySchema).max(50),
}).strict();

const outboxStatusFileSchema = z.object({
  observedAt: z.string().datetime({ offset: true }),
  pendingCount: z.number().int().min(0).max(1_000_000),
  uncertainCount: z.number().int().min(0).max(1_000_000),
  deadCount: z.number().int().min(0).max(1_000_000),
}).strict();

const backupReceiptSchema = z.object({
  verifiedAt: z.string().datetime({ offset: true }),
  archiveName: z.string().regex(SAFE_ARCHIVE_RE),
  archiveSha256: z.string().regex(SHA256_RE),
  passed: z.boolean(),
  matchedTables: z.number().int().min(0).max(10000).optional(),
}).strict();

async function inspectBackupDir(
  backupDir?: string,
  receiptFile?: string,
  maxBackupHashBytes: number = DEFAULT_MAX_BACKUP_HASH_BYTES,
): Promise<{
  status: RawObservationStatus;
  summary: string;
  payload: Record<string, unknown>;
}> {
  const emptyPayload = {
    lastBackupAt: null,
    archiveName: null,
    archiveSha256: null,
    shaVerified: null,
    sizeBytes: null,
    restoreVerifiedAt: null,
    restoreVerified: null,
    matchedTables: null,
  };
  if (!backupDir) {
    return {
      status: 'unmeasured',
      summary: 'Chưa cấu hình thư mục sao lưu (OPS_BACKUP_DIR).',
      payload: emptyPayload,
    };
  }
  try {
    const dirStat = await lstat(backupDir);
    if (dirStat.isSymbolicLink() || !dirStat.isDirectory()) {
      return {
        status: 'unmeasured',
        summary: 'Thư mục sao lưu không hợp lệ hoặc là symlink.',
        payload: emptyPayload,
      };
    }
    const entries = await readdir(backupDir);
    let latest: { name: string; fullPath: string; mtimeMs: number; size: number } | null = null;
    for (const name of entries) {
      if (!SAFE_ARCHIVE_RE.test(name)) continue;
      const full = path.join(backupDir, name);
      const st = await lstat(full).catch(() => null);
      if (!st || st.isSymbolicLink() || !st.isFile()) continue;
      if (!latest || st.mtimeMs > latest.mtimeMs) {
        latest = { name, fullPath: full, mtimeMs: st.mtimeMs, size: st.size };
      }
    }
    if (!latest) {
      return {
        status: 'unmeasured',
        summary: 'Không tìm thấy tệp sao lưu nào trong thư mục sao lưu.',
        payload: emptyPayload,
      };
    }

    // Reject 0-byte archive immediately (B5: never green even if .sha256 matches empty SHA)
    if (latest.size <= 0) {
      return {
        status: 'warn',
        summary: `Bản sao lưu rỗng (0 byte): ${latest.name}`,
        payload: {
          lastBackupAt: new Date(latest.mtimeMs).toISOString(),
          archiveName: latest.name,
          archiveSha256: null,
          shaVerified: false,
          sizeBytes: 0,
          restoreVerifiedAt: null,
          restoreVerified: null,
          matchedTables: null,
        },
      };
    }

    let sidecarSha256: string | null = null;
    const shaFile = path.join(backupDir, latest.name + '.sha256');
    const shaStat = await lstat(shaFile).catch(() => null);
    if (shaStat && !shaStat.isSymbolicLink() && shaStat.isFile() && shaStat.size <= 1024) {
      const content = await readFile(shaFile, 'utf8').catch(() => '');
      const m = content.trim().match(/^([a-f0-9]{64})(?:\s|$)/);
      if (m) sidecarSha256 = m[1];
    }

    // Stream-hash actual archive contents bounded by maxBackupHashBytes (B5)
    const computedSha256 = latest.size <= maxBackupHashBytes
      ? await sha256RegularFileCapped(latest.fullPath, maxBackupHashBytes)
      : null;

    let archiveSha256: string | null = computedSha256 ?? sidecarSha256;
    let shaVerified: boolean | null = null;
    let shaMismatch = false;
    if (computedSha256 && sidecarSha256) {
      if (computedSha256 === sidecarSha256) {
        shaVerified = true;
      } else {
        shaVerified = false;
        shaMismatch = true;
      }
    } else if (!sidecarSha256) {
      shaVerified = false;
    }

    let restoreVerifiedAt: string | null = null;
    let restoreVerified: boolean | null = null;
    let matchedTables: number | null = null;
    if (receiptFile) {
      const parsedReceipt = await readSafeJsonFile(receiptFile);
      if (parsedReceipt) {
        const res = backupReceiptSchema.safeParse(parsedReceipt.data);
        if (res.success && res.data.archiveName === latest.name) {
          const expectedSha = computedSha256 ?? sidecarSha256;
          if (!expectedSha || res.data.archiveSha256 === expectedSha) {
            restoreVerifiedAt = res.data.verifiedAt;
            restoreVerified = res.data.passed;
            matchedTables = res.data.matchedTables ?? null;
            if (!archiveSha256) archiveSha256 = res.data.archiveSha256;
          } else {
            restoreVerifiedAt = res.data.verifiedAt;
            restoreVerified = false;
          }
        }
      }
    }

    let status: RawObservationStatus = 'unmeasured';
    let summary = `Chưa xác minh được SHA-256 cho bản sao lưu ${latest.name}`;
    if (shaMismatch) {
      status = 'warn';
      summary = `SHA-256 thực tế của ${latest.name} không khớp tệp .sha256 đi kèm.`;
    } else if (!sidecarSha256 && restoreVerified !== true) {
      status = 'warn';
      summary = `Thiếu tệp .sha256 hợp lệ cho bản sao lưu ${latest.name}.`;
    } else if (restoreVerified === false) {
      status = 'warn';
      summary = `Phục hồi thử gần nhất không đạt hoặc lệch SHA cho ${latest.name}.`;
    } else if (shaVerified === true || restoreVerified === true) {
      status = 'ok';
      summary = `Bản sao lưu gần nhất đã xác minh SHA: ${latest.name}`;
    } else {
      status = 'unmeasured';
      summary = `Bản sao lưu ${latest.name} vượt trần tự băm và chưa có biên nhận phục hồi thử khớp SHA.`;
    }

    return {
      status,
      summary,
      payload: {
        lastBackupAt: new Date(latest.mtimeMs).toISOString(),
        archiveName: latest.name,
        archiveSha256,
        shaVerified,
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
      payload: emptyPayload,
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

  const expectedPluginVersion =
    typeof config.expectedPluginVersion === 'string' && SAFE_VERSION_RE.test(config.expectedPluginVersion.trim())
      ? config.expectedPluginVersion.trim()
      : null;
  const requiredPluginProfiles = config.requiredPluginProfiles?.length ? config.requiredPluginProfiles : ['libetech'];

  // 1. Gateway (process + connected profiles n/expected from operator config ONLY)
  const gwUnit = await readUnit(config.gatewayUnit);
  const gwNotFound = isUnitNotFound(gwUnit);
  const gwActive = gwUnit && !gwNotFound ? gwUnit.activeState === 'active' : null;
  const expectedProfiles =
    Number.isInteger(config.expectedProfiles) && config.expectedProfiles >= 1 && config.expectedProfiles <= 1000
      ? config.expectedProfiles
      : null;
  let connectedProfiles: number | null = null;
  let reportedExpectedProfiles: number | null = null;
  let measurementSource = 'systemd_only_profiles_unmeasured';
  let gwEvidenceAt: string | null = null;

  if (config.gatewayStatusFile) {
    const safeFile = await readSafeJsonFile(config.gatewayStatusFile);
    if (safeFile) {
      const parsed = gatewayStatusFileSchema.safeParse(safeFile.data);
      if (parsed.success) {
        connectedProfiles = parsed.data.connectedProfiles;
        // B3: NEVER let the status file override operator-configured expectedProfiles; keep it only for cross-check!
        reportedExpectedProfiles = parsed.data.expectedProfiles ?? null;
        // B4: NEVER fall back to file mtime when runtime observedAt is absent!
        gwEvidenceAt = cleanIso(parsed.data.observedAt);
        measurementSource = 'gateway_runtime_status';
      }
    }
  }

  let gwStatus: RawObservationStatus = 'unmeasured';
  let gwSummary = 'Chưa đo được trạng thái gateway.';
  if (gwNotFound) {
    gwStatus = 'unmeasured';
    gwSummary = 'Unit gateway chưa được cài đặt (LoadState=not-found) — chưa đo.';
  } else if (gwActive === false || gwUnit?.activeState === 'failed') {
    gwStatus = 'error';
    gwSummary = `Gateway không chạy (${gwUnit?.activeState ?? 'inactive'}).`;
  } else if (gwActive === true && connectedProfiles !== null && expectedProfiles !== null && gwEvidenceAt !== null) {
    if (connectedProfiles < expectedProfiles) {
      gwStatus = 'warn';
      gwSummary = `Gateway đang chạy nhưng chỉ kết nối ${connectedProfiles}/${expectedProfiles} hồ sơ.`;
    } else if (reportedExpectedProfiles !== null && reportedExpectedProfiles !== expectedProfiles) {
      gwStatus = 'warn';
      gwSummary = `Tệp trạng thái gateway khai mẫu số ${reportedExpectedProfiles}, lệch cấu hình kỳ vọng ${expectedProfiles}.`;
    } else {
      gwStatus = 'ok';
      gwSummary = `Gateway đang chạy (${connectedProfiles}/${expectedProfiles} hồ sơ).`;
    }
  } else if (gwActive === true && connectedProfiles !== null && gwEvidenceAt === null) {
    gwStatus = 'unmeasured';
    gwSummary = 'Tệp trạng thái gateway thiếu mốc thời gian observedAt do runtime sinh — chưa đo.';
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
      loadState: gwUnit?.loadState ?? 'unknown',
      unitState: gwNotFound ? 'not-found' : (gwUnit?.activeState ?? 'unknown'),
      connectedProfiles,
      expectedProfiles,
      reportedExpectedProfiles,
      measurementSource,
      evidenceObservedAt: gwEvidenceAt,
    },
  });

  // 2. Loaded plugin version per profile (27-28/11 lesson: runtime evidence, NEVER disk SHA or file mtime alone!)
  const diskVersion = await readDiskPluginVersion(config.pluginDiskManifestPath);
  const seenProfiles = new Set<string>();
  if (config.pluginRuntimeFile) {
    const safeFile = await readSafeJsonFile(config.pluginRuntimeFile);
    if (safeFile) {
      const parsed = pluginRuntimeFileSchema.safeParse(safeFile.data);
      if (parsed.success) {
        for (const prof of parsed.data.profiles) {
          seenProfiles.add(prof.profile);
          // B4: NEVER fall back to file mtime!
          const evAt = cleanIso(prof.observedAt ?? parsed.data.observedAt);
          const mismatch = Boolean(expectedPluginVersion && prof.loadedVersion && prof.loadedVersion !== expectedPluginVersion);
          const duplicate = prof.duplicateDetected === true;
          const verifiedMethod = ['runtime_probe', 'runtime_log', 'runtime_receipt'].includes(prof.verificationMethod);
          let st: RawObservationStatus = 'unmeasured';
          let sum = `Hồ sơ ${prof.profile}: chưa đo được phiên bản đang nạp thực tế trong runtime.`;
          if (mismatch) {
            st = 'warn';
            sum = `Hồ sơ ${prof.profile}: đang nạp ${prof.loadedVersion}, lệch bản kỳ vọng ${expectedPluginVersion}.`;
          } else if (duplicate) {
            st = 'warn';
            sum = `Hồ sơ ${prof.profile}: phát hiện bản sao plugin trùng tên.`;
          } else if (!expectedPluginVersion) {
            st = 'unmeasured';
            sum = `Hồ sơ ${prof.profile}: thiếu cấu hình phiên bản plugin kỳ vọng (OPS_EXPECTED_PLUGIN_VERSION) — chưa đo.`;
          } else if (!verifiedMethod || !prof.loadedVersion) {
            st = 'unmeasured';
            sum = `Hồ sơ ${prof.profile}: chưa đo được phiên bản đang nạp thực tế trong runtime.`;
          } else if (!evAt) {
            st = 'unmeasured';
            sum = `Hồ sơ ${prof.profile}: bằng chứng plugin runtime thiếu mốc observedAt do runtime sinh — chưa đo.`;
          } else {
            st = 'ok';
            sum = `Hồ sơ ${prof.profile}: đang nạp ${prof.loadedVersion}.`;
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
              expectedVersion: expectedPluginVersion,
              diskVersion: prof.diskVersion ?? (prof.profile === 'libetech' ? diskVersion : null),
              loadedPath: prof.loadedPath ?? null,
              verificationMethod: prof.verificationMethod,
              duplicateDetected: duplicate,
              evidenceObservedAt: evAt,
            },
          });
        }
      }
    }
  }
  // B1: Every required profile absent from runtime file MUST emit an explicit unmeasured observation!
  for (const reqProf of requiredPluginProfiles) {
    if (!seenProfiles.has(reqProf)) {
      out.push({
        runId,
        observedAt,
        collectorHost: rawHost,
        collectorVersion: APP_VERSION,
        kind: 'plugin_runtime',
        targetKey: `profile:${reqProf}`,
        status: 'unmeasured',
        summary: `Chưa có bằng chứng runtime của bản plugin đang nạp cho hồ sơ ${reqProf}.`,
        payload: {
          profile: reqProf,
          pluginName: 'libetech-ai-os-bridge',
          loadedVersion: null,
          expectedVersion: expectedPluginVersion,
          diskVersion: reqProf === 'libetech' ? diskVersion : null,
          loadedPath: null,
          verificationMethod: reqProf === 'libetech' && diskVersion ? 'disk_only' : 'none',
          duplicateDetected: false,
          evidenceObservedAt: null,
        },
      });
    }
  }

  // 3. Outbox latest run + queue counts (B4: null exit code or null dead/uncertain counts NEVER turn green!)
  const outboxTimer = await readUnit(`${config.outboxUnit}.timer`);
  const outboxSvc = await readUnit(`${config.outboxUnit}.service`);
  const outboxNotFound = isUnitNotFound(outboxTimer) || isUnitNotFound(outboxSvc);
  const outboxEnabled = outboxTimer && !outboxNotFound
    ? outboxTimer.unitFileState === 'enabled' || outboxTimer.activeState === 'active'
    : null;
  const outboxLastRunAt = outboxSvc && !outboxNotFound ? usToIso(outboxSvc.execMainExitTimestampUs) : null;
  const outboxExit = outboxSvc && !outboxNotFound ? outboxSvc.execMainStatus : null;

  let pendingCount: number | null = null;
  let uncertainCount: number | null = null;
  let deadCount: number | null = null;
  if (config.outboxStatusFile) {
    const safeOutbox = await readSafeJsonFile(config.outboxStatusFile);
    if (safeOutbox) {
      const parsed = outboxStatusFileSchema.safeParse(safeOutbox.data);
      if (parsed.success) {
        pendingCount = parsed.data.pendingCount;
        uncertainCount = parsed.data.uncertainCount;
        deadCount = parsed.data.deadCount;
      }
    }
  }

  let outboxStatus: RawObservationStatus = 'unmeasured';
  let outboxSummary = 'Chưa đo được unit outbox.';
  if (outboxNotFound) {
    outboxStatus = 'unmeasured';
    outboxSummary = 'Unit outbox chưa được cài đặt (LoadState=not-found) — chưa đo.';
  } else if (outboxSvc?.activeState === 'failed' || (outboxExit !== null && outboxExit !== 0)) {
    outboxStatus = 'error';
    outboxSummary = `Outbox lỗi (state=${outboxSvc?.activeState ?? 'unknown'}, exit=${outboxExit ?? 'unknown'}).`;
  } else if (outboxEnabled === false) {
    outboxStatus = 'warn';
    outboxSummary = 'Timer outbox đang tắt.';
  } else if (outboxEnabled === true && !outboxLastRunAt) {
    outboxStatus = 'warn';
    outboxSummary = 'Timer outbox đang bật nhưng chưa ghi nhận lần chạy.';
  } else if (outboxEnabled === true && outboxExit !== 0) {
    outboxStatus = 'unmeasured';
    outboxSummary = 'Outbox có mốc chạy gần nhất nhưng thiếu mã thoát xác định — chưa đo.';
  } else if (outboxEnabled === true && ((deadCount ?? 0) > 0 || (uncertainCount ?? 0) > 0)) {
    outboxStatus = 'warn';
    outboxSummary = `Outbox còn tin lỗi/chưa xác nhận (dead=${deadCount ?? 'chưa đo'}, uncertain=${uncertainCount ?? 'chưa đo'}).`;
  } else if (outboxEnabled === true && (deadCount === null || uncertainCount === null)) {
    outboxStatus = 'unmeasured';
    outboxSummary = 'Timer outbox đang chạy nhưng chưa đo được số thư chết/bất định — chưa đo.';
  } else if (outboxEnabled === true && outboxLastRunAt && outboxExit === 0 && deadCount === 0 && uncertainCount === 0) {
    outboxStatus = 'ok';
    outboxSummary = 'Outbox hoạt động (exit=0, dead=0, uncertain=0).';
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
      loadState: outboxNotFound ? 'not-found' : (outboxTimer?.loadState ?? 'unknown'),
      unitState: outboxNotFound ? 'not-found' : (outboxSvc?.activeState === 'failed' ? 'failed' : (outboxTimer?.activeState ?? 'unknown')),
      timerEnabled: outboxEnabled,
      lastRunAt: outboxLastRunAt,
      lastExitCode: outboxExit,
      pendingCount,
      uncertainCount,
      deadCount,
    },
  });

  // 4. Reminders latest run (read-only; NEVER enables migration 031 reminders; B4: LoadState=not-found -> unmeasured, NOT disabled!)
  const remTimer = await readUnit(`${config.remindersUnit}.timer`);
  const remSvc = await readUnit(`${config.remindersUnit}.service`);
  const remNotFound = isUnitNotFound(remTimer);
  const remExplicitlyDisabled = Boolean(
    remTimer &&
    !remNotFound &&
    remTimer.activeState !== 'active' &&
    remTimer.activeState !== 'failed' &&
    ['disabled', 'masked', 'static', 'indirect'].includes(remTimer.unitFileState),
  );
  const remEnabled = remTimer && !remNotFound
    ? (remTimer.unitFileState === 'enabled' || remTimer.activeState === 'active'
      ? true
      : remExplicitlyDisabled
        ? false
        : null)
    : null;
  const remLastRunAt = remSvc && !isUnitNotFound(remSvc) ? usToIso(remSvc.execMainExitTimestampUs) : null;
  const remExit = remSvc && !isUnitNotFound(remSvc) ? remSvc.execMainStatus : null;

  let remStatus: RawObservationStatus = 'unmeasured';
  let remSummary = 'Chưa đo được unit lịch nhắc (031).';
  if (remNotFound) {
    remStatus = 'unmeasured';
    remSummary = 'Unit lịch nhắc (031) chưa được cài đặt (LoadState=not-found) — chưa đo.';
  } else if (remSvc?.activeState === 'failed' || (remEnabled === true && remExit !== null && remExit !== 0)) {
    remStatus = 'error';
    remSummary = `Unit lịch nhắc lỗi (exit=${remExit ?? 'unknown'}).`;
  } else if (remEnabled === false) {
    remStatus = 'disabled';
    remSummary = 'Lịch nhắc (031) đang tắt chủ đích.';
  } else if (remEnabled === true && remLastRunAt && remExit === 0) {
    remStatus = 'ok';
    remSummary = 'Lịch nhắc đang bật (exit=0).';
  } else if (remEnabled === true && remLastRunAt && remExit === null) {
    remStatus = 'unmeasured';
    remSummary = 'Lịch nhắc đang bật nhưng thiếu mã thoát xác định — chưa đo.';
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
      loadState: remNotFound ? 'not-found' : (remTimer?.loadState ?? 'unknown'),
      unitState: remNotFound ? 'not-found' : (remSvc?.activeState === 'failed' ? 'failed' : (remTimer?.activeState ?? 'unknown')),
      timerEnabled: remEnabled,
      enabledTargets: null,
      lastRunAt: remLastRunAt,
      lastExitCode: remExit,
    },
  });

  // 5. Latest backup metadata (pointers & verified SHA-256 hash only; FA #1 compliant; B5 streaming SHA + >0 bytes)
  const bk = await inspectBackupDir(
    config.backupDir,
    config.backupVerifyReceiptFile,
    config.maxBackupHashBytes ?? DEFAULT_MAX_BACKUP_HASH_BYTES,
  );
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
