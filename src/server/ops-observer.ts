import {observeOffhost} from './offhost-observer';
import { execFile } from 'node:child_process';
import { createHash, randomUUID } from 'node:crypto';
import { createReadStream } from 'node:fs';
import { lstat, readdir, readFile, realpath, stat } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import { z } from 'zod';
import type { Database } from './db';
import {
  DEFAULT_OPS_THRESHOLDS,
  type ObservationKind,
  type RawObservationStatus,
  type RemindersExpectedState,
} from './ops-status';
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
  mainPid?: number | null;
  execMainStartTimestampUs?: string | null;
};

export type GatewaySourceConfig = {
  unit: string;
  stateFile: string;
  /** Expected connected Telegram profile count for this gateway (mandatory when >= 2 gateways in OPS_GATEWAYS). */
  expectedProfiles?: number | null;
};

export type OpsCollectorConfig = {
  gatewayUnit: string;
  outboxUnit: string;
  remindersUnit: string;
  /** Mandatory expected bridge plugin version from collector config; null/missing forces plugin check to «chưa đo». */
  expectedPluginVersion?: string | null;
  /** Mandatory expected gateway connected profile count from collector config; null/missing forces gateway check to «chưa đo». */
  expectedProfiles?: number | null;
  /** Mandatory expected state for migration 031 reminders ('disabled' | 'enabled'); null/missing forces reminders check to «chưa đo». */
  remindersExpected?: RemindersExpectedState | null;
  /** Required plugin profile names that must appear in every observation run (default: ['libetech']). */
  requiredPluginProfiles?: string[];
  /** Multi-gateway Hermes sources (`OPS_GATEWAYS`, list of `unit=path`). Takes precedence over single-gateway `gatewayUnit` + `hermesGatewayStateFile` when set. */
  gateways?: GatewaySourceConfig[];
  /** Non-null if `OPS_GATEWAYS` was provided in env but invalid (forces fail-closed «chưa đo»). */
  gatewaysConfigError?: string | null;
  /** Direct read-only path to Hermes `gateway_state.json` (N1; takes precedence over `gatewayStatusFile` when set). */
  hermesGatewayStateFile?: string;
  gatewayStatusFile?: string;
  pluginRuntimeFile?: string;
  outboxStatusFile?: string;
  backupDir?: string;
  backupVerifyReceiptFile?: string;
  pluginDiskManifestPath?: string;
  /** Directories scanned independently on disk for duplicate/mismatched plugin copies (S1; defaults to the two measured d1-ai1 Hermes plugin dirs when verifying runtime_receipt). */
  pluginScanDirs?: string[];
  /** Cap (bytes) for streaming SHA-256 verification of latest backup archive (default: 512 MiB; operator-configurable via OPS_BACKUP_MAX_HASH_BYTES). */
  maxBackupHashBytes?: number;
};

export type OpsCollectorDeps = {
  /** Monotonic cutoff for optional evidence, excluding the PostgreSQL write reserve. */
  collectionDeadlineMs?: number;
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
export const DEFAULT_MAX_BACKUP_HASH_BYTES = 512 * 1024 * 1024;
const MAX_ALLOWED_BACKUP_HASH_BYTES = 64 * 1024 * 1024 * 1024;
export const DEFAULT_PLUGIN_SCAN_DIRS = [
  '/home/iptech/.hermes/hermes-agent/plugins',
  '/home/iptech/.hermes/profiles/libetech/plugins',
] as const;
const PLUGIN_MANIFEST_FILENAMES = ['plugin.yaml', 'plugin.yml', 'plugin.json'] as const;
const SKIPPED_PLUGIN_DIRS = new Set([
  '.claude-plugin',
  '.codex-plugin',
  '.cursor-plugin',
  '.devin-plugin',
  '.kimi-plugin',
]);
const YAML_LEADING_INDICATORS = new Set(['>', '&', '*', '!', '[', ']', '{', '}', ',', '#', '%', '@', '`', '|']);
const YAML_NULL_LITERALS = new Set(['~', 'null']);
const YAML_BOOL_LITERALS = new Set(['true', 'false']);
const PLUGIN_INIT_VERSION_RE = /^VERSION\s*=\s*(['"])([^'"]+)\1\s*(?:#.*)?$/;
const MAX_PLUGIN_SCAN_DEPTH = 2;
const MAX_CONFIGURED_GATEWAYS = 20;

function normalizeSystemdUnitName(unit: string): string {
  const trimmed = unit.trim();
  return trimmed.endsWith('.service') ? trimmed : `${trimmed}.service`;
}

function shortGatewayLabel(unit: string): string {
  return unit.trim().replace(/\.service$/, '');
}

function validateGatewaySources(
  sources: GatewaySourceConfig[],
): { ok: true; sources: GatewaySourceConfig[] } | { ok: false; error: string } {
  if (!Array.isArray(sources) || sources.length === 0) {
    return { ok: false, error: 'Cấu hình OPS_GATEWAYS trống — chưa đo.' };
  }
  if (sources.length > MAX_CONFIGURED_GATEWAYS) {
    return { ok: false, error: `Cấu hình OPS_GATEWAYS vượt quá ${MAX_CONFIGURED_GATEWAYS} gateway — chưa đo.` };
  }
  const requirePerGatewayExpected = sources.length >= 2;
  const seenUnits = new Set<string>();
  const seenPaths = new Set<string>();
  const clean: GatewaySourceConfig[] = [];
  for (const item of sources) {
    const unit = typeof item?.unit === 'string' ? item.unit.trim() : '';
    const stateFile = typeof item?.stateFile === 'string' ? item.stateFile.trim() : '';
    if (!unit || !SAFE_UNIT_RE.test(unit)) {
      return { ok: false, error: 'Tên unit trong OPS_GATEWAYS không hợp lệ — chưa đo.' };
    }
    if (
      !stateFile ||
      stateFile.length > 512 ||
      hasControlChars(stateFile) ||
      stateFile.includes('<') ||
      stateFile.includes('>') ||
      stateFile.includes(':') ||
      !path.isAbsolute(stateFile) ||
      !stateFile.startsWith('/')
    ) {
      return {
        ok: false,
        error: `Đường tệp gateway_state.json của ${shortGatewayLabel(unit)} phải là đường dẫn tuyệt đối hợp lệ (không placeholder) — chưa đo.`,
      };
    }
    let scopeExpected: number | null = null;
    if (item?.expectedProfiles !== undefined && item?.expectedProfiles !== null) {
      if (
        typeof item.expectedProfiles !== 'number' ||
        !Number.isInteger(item.expectedProfiles) ||
        item.expectedProfiles < 1 ||
        item.expectedProfiles > 1000
      ) {
        return {
          ok: false,
          error: `Số kỳ vọng của ${shortGatewayLabel(unit)} trong OPS_GATEWAYS phải là số nguyên 1..1000 — chưa đo.`,
        };
      }
      scopeExpected = item.expectedProfiles;
    } else if (requirePerGatewayExpected) {
      return {
        ok: false,
        error: `Cấu hình OPS_GATEWAYS từ 2 gateway trở lên bắt buộc khai kỳ vọng riêng dạng unit=đường_tệp:<số> (thiếu ở ${shortGatewayLabel(unit)}) — chưa đo.`,
      };
    }
    const normUnit = normalizeSystemdUnitName(unit);
    if (seenUnits.has(normUnit)) {
      return { ok: false, error: `Cấu hình OPS_GATEWAYS bị trùng unit (${shortGatewayLabel(unit)}) — chưa đo.` };
    }
    seenUnits.add(normUnit);
    const normPath = path.resolve(stateFile);
    if (seenPaths.has(normPath)) {
      return { ok: false, error: 'Cấu hình OPS_GATEWAYS bị trùng đường tệp gateway_state.json — chưa đo.' };
    }
    seenPaths.add(normPath);
    clean.push({ unit, stateFile, expectedProfiles: scopeExpected });
  }
  return { ok: true, sources: clean };
}

/**
 * Parses `OPS_GATEWAYS` (comma- or newline-separated `unit=absolute_path[:expected]` entries).
 * Returns `{ gateways: undefined, error: null }` ONLY when the variable is unset (`undefined`).
 * When set to an empty/whitespace string, returns a fail-closed config error (no fallback).
 */
export function parseOpsGatewaysEnv(
  raw: string | undefined,
): { gateways?: GatewaySourceConfig[]; error: string | null } {
  if (raw === undefined) {
    return { gateways: undefined, error: null };
  }
  if (raw.trim() === '') {
    return { gateways: undefined, error: 'Biến OPS_GATEWAYS được đặt nhưng rỗng — chưa đo.' };
  }
  const parts = raw
    .split(/[\r\n,]+/)
    .map(part => part.trim())
    .filter(Boolean);
  if (parts.length === 0) {
    return { gateways: undefined, error: 'Cấu hình OPS_GATEWAYS không có cặp unit=đường_tệp hợp lệ — chưa đo.' };
  }
  const parsed: GatewaySourceConfig[] = [];
  for (const part of parts) {
    const eq = part.indexOf('=');
    if (eq <= 0) {
      return { gateways: undefined, error: 'Cấu hình OPS_GATEWAYS sai cú pháp (phải là unit=đường_tệp[:số]) — chưa đo.' };
    }
    const unit = part.slice(0, eq).trim();
    const rhs = part.slice(eq + 1).trim();
    let stateFile = rhs;
    let scopeExpected: number | null = null;
    if (rhs.includes(':')) {
      const colonIdx = rhs.lastIndexOf(':');
      const candidatePath = rhs.slice(0, colonIdx).trim();
      const candidateExp = rhs.slice(colonIdx + 1).trim();
      if (!candidatePath || candidatePath.includes(':') || !/^\d+$/.test(candidateExp)) {
        return {
          gateways: undefined,
          error: 'Số kỳ vọng sau dấu ":" trong OPS_GATEWAYS không hợp lệ (dùng unit=đường_tệp:<số>) — chưa đo.',
        };
      }
      stateFile = candidatePath;
      scopeExpected = Number(candidateExp);
    }
    parsed.push({
      unit,
      stateFile,
      expectedProfiles: scopeExpected,
    });
  }
  const validated = validateGatewaySources(parsed);
  if (!validated.ok) {
    return { gateways: undefined, error: validated.error };
  }
  return { gateways: validated.sources, error: null };
}

/**
 * Single authoritative source of collector expectations & paths (`ops-observe.env`).
 * Missing expectations (OPS_EXPECTED_PROFILES, OPS_EXPECTED_PLUGIN_VERSION, OPS_REMINDERS_EXPECTED)
 * stay `null` (fail-closed -> «chưa đo»), never hardcoded defaults.
 */
export function buildOpsCollectorConfigFromEnv(env: Record<string, string | undefined> = process.env): OpsCollectorConfig {
  const rawExpectedProfiles = env.OPS_EXPECTED_PROFILES?.trim();
  const parsedExpectedProfiles = rawExpectedProfiles && /^\d+$/.test(rawExpectedProfiles)
    ? Number(rawExpectedProfiles)
    : NaN;
  const expectedProfiles =
    Number.isInteger(parsedExpectedProfiles) && parsedExpectedProfiles >= 1 && parsedExpectedProfiles <= 1000
      ? parsedExpectedProfiles
      : null;

  const rawRemindersExpected = env.OPS_REMINDERS_EXPECTED?.trim().toLowerCase();
  const remindersExpected: RemindersExpectedState | null =
    rawRemindersExpected === 'disabled' || rawRemindersExpected === 'enabled'
      ? rawRemindersExpected
      : null;

  const requiredPluginProfiles = (env.OPS_REQUIRED_PLUGIN_PROFILES ?? 'libetech')
    .split(',')
    .map(s => s.trim())
    .filter(Boolean);

  const rawMaxHash = env.OPS_BACKUP_MAX_HASH_BYTES?.trim();
  const parsedMaxHash = rawMaxHash && /^\d+$/.test(rawMaxHash) ? Number(rawMaxHash) : NaN;
  const maxBackupHashBytes =
    Number.isSafeInteger(parsedMaxHash) && parsedMaxHash >= 1 && parsedMaxHash <= MAX_ALLOWED_BACKUP_HASH_BYTES
      ? parsedMaxHash
      : DEFAULT_MAX_BACKUP_HASH_BYTES;

  const rawScanDirs = env.OPS_PLUGIN_SCAN_DIRS?.trim();
  const pluginScanDirs = rawScanDirs
    ? rawScanDirs.split(/[:,]/).map(s => s.trim()).filter(Boolean)
    : undefined;

  const parsedGateways = parseOpsGatewaysEnv(env.OPS_GATEWAYS);

  return {
    gatewayUnit: env.OPS_GATEWAY_UNIT?.trim() || 'hermes-gateway.service',
    outboxUnit: env.OPS_OUTBOX_UNIT?.trim() || 'libetech-ai-os-outbox',
    remindersUnit: env.OPS_REMINDERS_UNIT?.trim() || 'libetech-ai-os-reminders',
    expectedPluginVersion: env.OPS_EXPECTED_PLUGIN_VERSION?.trim() || null,
    expectedProfiles,
    remindersExpected,
    requiredPluginProfiles: requiredPluginProfiles.length ? requiredPluginProfiles : ['libetech'],
    gateways: parsedGateways.gateways,
    gatewaysConfigError: parsedGateways.error,
    hermesGatewayStateFile: env.OPS_HERMES_GATEWAY_STATE_FILE?.trim() || undefined,
    gatewayStatusFile: env.OPS_GATEWAY_STATUS_FILE?.trim() || undefined,
    pluginRuntimeFile: env.OPS_PLUGIN_RUNTIME_FILE?.trim() || undefined,
    outboxStatusFile: env.OPS_OUTBOX_STATUS_FILE?.trim() || undefined,
    backupDir: env.OPS_BACKUP_DIR?.trim() || undefined,
    backupVerifyReceiptFile: env.OPS_BACKUP_VERIFY_RECEIPT?.trim() || undefined,
    pluginDiskManifestPath: env.OPS_PLUGIN_DISK_MANIFEST?.trim() || undefined,
    pluginScanDirs: pluginScanDirs?.length ? pluginScanDirs : undefined,
    maxBackupHashBytes,
  };
}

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
async function readSafeJsonFile(filePath: string): Promise<{ data: unknown; fileIdentity: string } | null> {
  try {
    const st = await lstat(filePath);
    if (st.isSymbolicLink() || !st.isFile()) return null;
    if ((st.mode & 0o002) !== 0) return null;
    if (st.size > MAX_JSON_FILE_BYTES) return null;
    const raw = await readFile(filePath, 'utf8');
    return { data: JSON.parse(raw), fileIdentity: `${st.dev}:${st.ino}` };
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

const YAML_INVALID = Symbol('YAML_INVALID');

function hasControlChars(text: string): boolean {
  for (let i = 0; i < text.length; i += 1) {
    const code = text.charCodeAt(i);
    if (code < 32 || code === 127) return true;
  }
  return false;
}

function unquoteStrictYamlScalar(raw: string, strictKey: 'name' | 'version'): string | null | typeof YAML_INVALID {
  if (!raw) return YAML_INVALID;
  if (raw[0] === '"') {
    let out = '';
    for (let i = 1; i < raw.length; i += 1) {
      const ch = raw[i];
      if (ch === '\\') return YAML_INVALID; // reject escape sequences in strict name/version (matches preflight.py)
      if (ch === '"') {
        const trailing = raw.slice(i + 1).trim();
        if (trailing && !trailing.startsWith('#')) return YAML_INVALID;
        if (hasControlChars(out)) return YAML_INVALID;
        if (strictKey === 'version') return out === '' ? null : out;
        return out.trim() ? out : YAML_INVALID;
      }
      out += ch;
    }
    return YAML_INVALID;
  }
  if (raw[0] === "'") {
    let out = '';
    for (let i = 1; i < raw.length; i += 1) {
      const ch = raw[i];
      if (ch === "'") {
        if (raw[i + 1] === "'") {
          out += "'";
          i += 1;
          continue;
        }
        const trailing = raw.slice(i + 1).trim();
        if (trailing && !trailing.startsWith('#')) return YAML_INVALID;
        if (hasControlChars(out)) return YAML_INVALID;
        if (strictKey === 'version') return out === '' ? null : out;
        return out.trim() ? out : YAML_INVALID;
      }
      out += ch;
    }
    return YAML_INVALID;
  }
  const commentIdx = raw.search(/\s+#/);
  const val = (commentIdx >= 0 ? raw.slice(0, commentIdx) : raw).trimEnd();
  if (!val || YAML_LEADING_INDICATORS.has(val[0])) return YAML_INVALID;
  if (val === '-' || val === '?' || val === ':' || /^[-?:][ \t]/.test(val)) return YAML_INVALID;
  if (val.includes(': ') || val.includes(':\t') || val.endsWith(':')) return YAML_INVALID;
  if (hasControlChars(val)) return YAML_INVALID;
  const low = val.toLowerCase();
  if (YAML_NULL_LITERALS.has(low)) return strictKey === 'version' ? null : YAML_INVALID;
  if (YAML_BOOL_LITERALS.has(low)) return strictKey === 'version' ? val : YAML_INVALID;
  return val;
}

/** Fail-closed top-level plain-scalar YAML parser matching deploy/preflight.py for plugin `name` & `version`. */
function parseSimpleYamlManifest(text: string): { ok: true; name: string; version: string | null } | { ok: false; reason: string } {
  const clean = text.startsWith('\ufeff') ? text.slice(1) : text;
  const values: { name?: string; version?: string | null } = {};
  const seenStrict = new Set<string>();
  let prevStrict: 'name' | 'version' | null = null;
  const lines = clean.split(/\r?\n/);
  for (let i = 0; i < lines.length; i += 1) {
    const raw = lines[i];
    const stripped = raw.trim();
    if (!stripped || stripped.startsWith('#')) continue;
    if (stripped === '---' || stripped === '...') {
      prevStrict = null;
      continue;
    }
    if (raw[0] === ' ' || raw[0] === '\t') {
      if (prevStrict !== null) return { ok: false, reason: `unexpected indented continuation after '${prevStrict}'` };
      continue;
    }
    if (raw[0] === '-') {
      prevStrict = null;
      continue;
    }
    prevStrict = null;
    if (raw.startsWith('<<:') || raw.startsWith('<< ') || raw.startsWith('? ') || raw === '?' || /^[&!*{\[]/.test(raw)) {
      return { ok: false, reason: 'unsupported top-level YAML syntax' };
    }
    if (/^"[^"]*\\[^"]*"\s*:/.test(raw)) {
      return { ok: false, reason: 'escaped double-quoted top-level key not allowed' };
    }
    if (/^(?:"(?:name|version)"|'(?:name|version)')\s*:[^ \t]/.test(raw)) {
      return { ok: false, reason: 'quoted key must be followed by whitespace' };
    }
    let key: string | null = null;
    let rest = '';
    const quotedKey = raw.match(/^(?:"(name|version)"|'(name|version)')\s*:(?:[ \t]+(.*)|\s*)$/);
    if (quotedKey) {
      key = quotedKey[1] || quotedKey[2];
      rest = quotedKey[3] ?? '';
    } else {
      const colon = raw.indexOf(':');
      if (colon < 0) continue;
      const cand = raw.slice(0, colon).trim();
      if (!/^[A-Za-z_][A-Za-z0-9_-]*$/.test(cand)) continue;
      key = cand;
      rest = raw.slice(colon + 1);
    }
    if (key !== 'name' && key !== 'version') continue;
    prevStrict = key;
    if (seenStrict.has(key)) return { ok: false, reason: `duplicate top-level key '${key}'` };
    seenStrict.add(key);
    const val = rest.trim();
    if (!val || val.startsWith('#')) {
      if (key === 'version') {
        values.version = null;
        continue;
      }
      return { ok: false, reason: `missing scalar for '${key}'` };
    }
    const parsed = unquoteStrictYamlScalar(val, key);
    if (parsed === YAML_INVALID) return { ok: false, reason: `invalid scalar for '${key}'` };
    if (key === 'name') {
      if (typeof parsed !== 'string' || !parsed.trim()) return { ok: false, reason: 'missing plugin name' };
      values.name = parsed;
    } else {
      values.version = parsed;
    }
  }
  if (!values.name) return { ok: false, reason: 'missing top-level name' };
  return { ok: true, name: values.name, version: values.version ?? null };
}

async function parsePluginManifestFile(
  filePath: string,
): Promise<{ ok: true; name: string; version: string | null } | { ok: false; reason: string }> {
  try {
    const st = await stat(filePath);
    if (!st.isFile() || st.size > 65536) return { ok: false, reason: 'manifest unreadable or oversized' };
    const text = await readFile(filePath, 'utf8');
    if (filePath.endsWith('.json')) {
      const parsed = JSON.parse(text) as unknown;
      if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
        return { ok: false, reason: 'plugin.json must be a JSON object' };
      }
      const obj = parsed as Record<string, unknown>;
      const name = typeof obj.name === 'string' && obj.name.trim() && !hasControlChars(obj.name) ? obj.name.trim() : null;
      if (!name) return { ok: false, reason: 'plugin.json missing plain name' };
      const version =
        obj.version === undefined || obj.version === null || obj.version === ''
          ? null
          : typeof obj.version === 'string' && !hasControlChars(obj.version)
            ? obj.version.trim()
            : null;
      if (obj.version !== undefined && obj.version !== null && obj.version !== '' && version === null) {
        return { ok: false, reason: 'plugin.json has non-string version' };
      }
      return { ok: true, name, version };
    }
    return parseSimpleYamlManifest(text);
  } catch {
    return { ok: false, reason: 'cannot read plugin manifest' };
  }
}

async function readPluginInitVersion(dirPath: string): Promise<string | null> {
  const initPath = path.join(dirPath, '__init__.py');
  try {
    const st = await stat(initPath);
    if (!st.isFile() || st.size > 256 * 1024) return null;
    const text = await readFile(initPath, 'utf8');
    for (const line of text.split(/\r?\n/)) {
      const m = line.trim().match(PLUGIN_INIT_VERSION_RE);
      if (m) return m[2];
    }
    return null;
  } catch {
    return null;
  }
}

function isSkippedPluginDir(name: string): boolean {
  return (name.startsWith('__') && name.endsWith('__')) || SKIPPED_PLUGIN_DIRS.has(name);
}

export type DiskPluginCopy = {
  dir: string;
  realpath: string;
  version: string | null;
  initVersion: string | null;
};

export type PluginDiskScanResult = {
  ok: boolean;
  copies: DiskPluginCopy[];
  errors: string[];
};

/**
 * Independent fail-closed disk scan matching Hermes discovery (`hermes_cli/plugins_discovery.py` + `deploy/preflight.py`):
 * scans depth 1–2 under each configured plugin directory, inspects `plugin.yaml`/`plugin.yml`/`plugin.json`,
 * never descends into a directory that already holds a manifest, and deduplicates copies by canonical realpath.
 */
export async function scanPluginDirsForBridge(
  scanDirs: readonly string[],
  pluginName: string,
): Promise<PluginDiskScanResult> {
  const errors: string[] = [];
  const copiesByRealpath = new Map<string, DiskPluginCopy>();

  const walk = async (current: string, depth: number, ancestors: Set<string>): Promise<void> => {
    if (depth >= MAX_PLUGIN_SCAN_DEPTH) return;
    let names: string[];
    try {
      names = (await readdir(current)).sort();
    } catch {
      errors.push(`cannot list plugin scan directory: ${path.basename(current)}`);
      return;
    }
    for (const name of names) {
      if (isSkippedPluginDir(name)) continue;
      const child = path.join(current, name);
      let st;
      try {
        st = await stat(child);
      } catch (err: unknown) {
        const code = (err as NodeJS.ErrnoException)?.code;
        if (code === 'EACCES' || code === 'EPERM') {
          errors.push(`cannot access plugin directory entry: ${name}`);
        }
        continue;
      }
      if (!st.isDirectory()) continue;
      const nodeId = `${st.dev}:${st.ino}`;
      if (ancestors.has(nodeId)) continue;

      let childEntries: string[];
      try {
        childEntries = await readdir(child);
      } catch {
        errors.push(`cannot list plugin directory: ${name}`);
        continue;
      }
      const manifests = PLUGIN_MANIFEST_FILENAMES.filter(mf => childEntries.includes(mf)).map(mf => path.join(child, mf));
      if (manifests.length > 0) {
        let matched = false;
        let matchedVersion: string | null = null;
        for (const mfPath of manifests) {
          const parsed = await parsePluginManifestFile(mfPath);
          if (!parsed.ok) {
            errors.push(`invalid plugin manifest in ${name}: ${parsed.reason}`);
            continue;
          }
          if (parsed.name === pluginName) {
            matched = true;
            if (matchedVersion === null) matchedVersion = parsed.version;
          }
        }
        if (matched) {
          const canon = await realpath(child).catch(() => path.resolve(child));
          const initVersion = await readPluginInitVersion(child);
          copiesByRealpath.set(canon, {
            dir: child,
            realpath: canon,
            version: matchedVersion,
            initVersion,
          });
        }
        continue;
      }
      if (depth + 1 < MAX_PLUGIN_SCAN_DEPTH) {
        const nextAncestors = new Set(ancestors);
        nextAncestors.add(nodeId);
        await walk(child, depth + 1, nextAncestors);
      }
    }
  };

  for (const rawDir of scanDirs) {
    const dir = rawDir.trim();
    if (!dir) continue;
    let rootStat;
    try {
      rootStat = await stat(dir);
    } catch (err: unknown) {
      const code = (err as NodeJS.ErrnoException)?.code;
      if (code === 'ENOENT') continue;
      errors.push(`cannot access plugin scan root: ${path.basename(dir)}`);
      continue;
    }
    if (!rootStat.isDirectory()) {
      errors.push(`plugin scan root is not a directory: ${path.basename(dir)}`);
      continue;
    }
    await walk(dir, 0, new Set([`${rootStat.dev}:${rootStat.ino}`]));
  }

  return {
    ok: errors.length === 0,
    copies: [...copiesByRealpath.values()],
    errors,
  };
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
          '--property=LoadState,ActiveState,SubState,UnitFileState,Result,ExecMainStatus,ExecMainExitTimestamp,MainPID,ExecMainStartTimestamp',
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
          const rawMainPid = map.MainPID;
          const mainPid = rawMainPid !== undefined && /^[1-9]\d*$/.test(rawMainPid) ? Number(rawMainPid) : null;
          resolve({
            loadState: map.LoadState || 'unknown',
            activeState: map.ActiveState || 'unknown',
            subState: map.SubState || 'unknown',
            unitFileState: map.UnitFileState ?? '',
            result: map.Result || 'unknown',
            execMainStatus,
            execMainExitTimestampUs: parseSystemdTimestampToUs(map.ExecMainExitTimestamp),
            mainPid,
            execMainStartTimestampUs: parseSystemdTimestampToUs(map.ExecMainStartTimestamp),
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
  return unit.loadState === 'not-found';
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

function checkCollectorEvidenceAge(
  iso: string | null,
  nowMs: number,
  maxAgeSeconds: number = DEFAULT_OPS_THRESHOLDS.observationMaxAgeSeconds,
  futureSkewSeconds: number = DEFAULT_OPS_THRESHOLDS.futureSkewToleranceSeconds,
): { ok: boolean; missing: boolean; skewed: boolean; stale: boolean } {
  if (!iso) return { ok: false, missing: true, skewed: false, stale: true };
  const diffSec = Math.floor((nowMs - Date.parse(iso)) / 1000);
  if (diffSec < -futureSkewSeconds) return { ok: false, missing: false, skewed: true, stale: true };
  const stale = Math.max(0, diffSec) > maxAgeSeconds;
  return { ok: !stale, missing: false, skewed: false, stale };
}

const CENTISEC_EPOCH_MIN = 94_668_480_000; // 2000-01-01T00:00:00Z in centiseconds
const CENTISEC_EPOCH_MAX = 410_244_480_000; // 2100-01-01T00:00:00Z in centiseconds

function resolveGatewayStartedAtIso(
  hermesStartTime: number | string | null,
  gwUnit: SystemdUnitInfo | null,
): string | null {
  if (typeof hermesStartTime === 'string') {
    return cleanIso(hermesStartTime);
  }
  const fromSystemd = gwUnit ? usToIso(gwUnit.execMainStartTimestampUs ?? null) : null;
  if (fromSystemd) return fromSystemd;
  if (
    typeof hermesStartTime === 'number' &&
    Number.isInteger(hermesStartTime) &&
    hermesStartTime >= CENTISEC_EPOCH_MIN &&
    hermesStartTime <= CENTISEC_EPOCH_MAX
  ) {
    return new Date(hermesStartTime * 10).toISOString();
  }
  return null;
}

/**
 * Extracts Telegram-configured and connected profile names strictly within Hermes's `served_profiles`.
 * Per NousResearch/hermes-agent@bf0203a7 (`gateway/status.py:1359-1376`, `gateway/platforms/base.py:2151-2154`),
 * secondary profiles use `<profile>:telegram` while the `default` profile uses bare `telegram` (or `default:telegram`).
 * Profiles in `served_profiles` without a Telegram adapter entry (e.g., `default` on IBS HI gateway) are excluded.
 */
export function inspectHermesTelegramProfiles(
  servedProfiles: string[],
  platforms: Record<string, { state: string }>,
): { configuredProfiles: string[]; connectedProfiles: string[] } {
  const configuredProfiles: string[] = [];
  const connectedProfiles: string[] = [];
  const seen = new Set<string>();
  for (const rawName of servedProfiles) {
    const name = rawName.trim();
    if (!name || seen.has(name)) continue;
    seen.add(name);
    const entry = platforms[`${name}:telegram`] ?? (name === 'default' ? platforms.telegram : undefined);
    if (entry) {
      configuredProfiles.push(name);
      if (entry.state === 'connected') {
        connectedProfiles.push(name);
      }
    }
  }
  return { configuredProfiles, connectedProfiles };
}

/**
 * Counts Telegram adapters in `state === 'connected'` strictly within Hermes's `served_profiles`.
 */
export function countHermesConnectedTelegramProfiles(
  servedProfiles: string[],
  platforms: Record<string, { state: string }>,
): number {
  return inspectHermesTelegramProfiles(servedProfiles, platforms).connectedProfiles.length;
}

/**
 * Exact shape written by NousResearch/hermes-agent@bf0203a7 (`gateway/status.py:40-41,789-832,1089-1158`).
 * Unknown top-level or platform keys fail closed (`.strict()` -> «chưa đo»).
 */
const hermesPlatformEntrySchema = z.object({
  state: z.string().min(1).max(64),
  error_code: z.string().max(128).nullable().optional(),
  error_message: z.string().max(4096).nullable().optional(),
  needs_attention: z.boolean().optional(),
  retrying_since: z.string().nullable().optional(),
  metrics: z.unknown().optional(),
  ingress_url: z.string().max(1024).nullable().optional(),
  listener_base: z.string().max(1024).nullable().optional(),
  updated_at: z.string().optional(),
  writer_pid: z.number().int().positive().optional(),
  writer_start_time: z.number().int().nonnegative().nullable().optional(),
  mirrored_from: z.string().max(64).optional(),
}).strict();

const hermesGatewayStateSchema = z.object({
  pid: z.number().int().positive(),
  kind: z.literal('hermes-gateway').optional(),
  argv: z.array(z.string()).optional(),
  start_time: z.union([z.number().int().nonnegative(), z.string().datetime({ offset: true })]).nullable(),
  hermes_home: z.string().min(1).optional(),
  code_sha: z.string().nullable().optional(),
  code_version: z.string().nullable().optional(),
  gateway_state: z.string().min(1).max(64),
  exit_reason: z.string().nullable().optional(),
  restart_requested: z.boolean().optional(),
  active_agents: z.number().int().min(0).optional(),
  active_work: z.array(z.unknown()).nullable().optional(),
  served_profiles: z.array(z.string().min(1).max(64)),
  parked_profiles: z.record(z.string(), z.string()).optional(),
  multiplex_standalone_reason: z.string().nullable().optional(),
  session_store: z.object({ status: z.string().min(1).max(64) }).strict().optional(),
  platforms: z.record(z.string(), hermesPlatformEntrySchema),
  updated_at: z.string().datetime({ offset: true }),
}).strict();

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
  gatewayPid: z.number().int().positive().nullable().optional(),
  gatewayStartTime: z.number().int().nonnegative().nullable().optional(),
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
  nowMs: number = Date.now(),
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
      if (!latest || st.mtimeMs > latest.mtimeMs || (st.mtimeMs === latest.mtimeMs && name > latest.name)) {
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

    // Stream-hash actual archive contents bounded by maxBackupHashBytes (B5 + F2: never green without hashing current bytes)
    const safeCap = Number.isSafeInteger(maxBackupHashBytes) && maxBackupHashBytes >= 1
      ? maxBackupHashBytes
      : DEFAULT_MAX_BACKUP_HASH_BYTES;
    const overHashCap = latest.size > safeCap;
    const computedSha256 = !overHashCap
      ? await sha256RegularFileCapped(latest.fullPath, safeCap)
      : null;

    let archiveSha256: string | null = computedSha256 ?? sidecarSha256;
    let shaVerified: boolean | null = null;
    let shaMismatch = false;
    if (computedSha256) {
      if (sidecarSha256) {
        if (computedSha256 === sidecarSha256) {
          shaVerified = true;
        } else {
          shaVerified = false;
          shaMismatch = true;
        }
      } else {
        shaVerified = false;
      }
    }

    let restoreVerifiedAt: string | null = null;
    let restoreVerified: boolean | null = null;
    let matchedTables: number | null = null;
    let restoreReceiptArchiveName: string | null = null;
    let restoreReceiptPassed: boolean | null = null;
    let restoreReceiptMatchesLatest = false;
    let restoreReceiptShaMismatch = false;
    let restoreReceiptStale = false;
    if (receiptFile) {
      const parsedReceipt = await readSafeJsonFile(receiptFile);
      if (parsedReceipt) {
        const res = backupReceiptSchema.safeParse(parsedReceipt.data);
        if (res.success) {
          restoreReceiptArchiveName = res.data.archiveName;
          restoreReceiptPassed = res.data.passed;
          restoreVerifiedAt = res.data.verifiedAt;
          const verifyMaxAge = DEFAULT_OPS_THRESHOLDS.backupVerifyMaxAgeSeconds ?? 8 * 24 * 3600;
          const evAge = checkCollectorEvidenceAge(
            restoreVerifiedAt,
            nowMs,
            verifyMaxAge,
            DEFAULT_OPS_THRESHOLDS.futureSkewToleranceSeconds,
          );
          restoreReceiptStale = evAge.stale;
          const expectedSha = computedSha256 ?? sidecarSha256;
          if (res.data.archiveName !== latest.name) {
            // Case 1 (S4): Different archive name -> informational only, never attribute to latest or downgrade color.
            restoreReceiptMatchesLatest = false;
            restoreReceiptShaMismatch = false;
            restoreVerified = null;
            matchedTables = null;
          } else if (expectedSha !== null && res.data.archiveSha256 === expectedSha) {
            // Case 2: Same archive name AND matching SHA-256 -> receipt applies to exact latest archive.
            restoreReceiptMatchesLatest = true;
            restoreReceiptShaMismatch = false;
            restoreVerified = res.data.passed;
            matchedTables = res.data.matchedTables ?? null;
          } else {
            // Case 3 (T1): Same archive name BUT mismatched SHA (or expectedSha is null) -> ALWAYS warn regardless of receipt age.
            restoreReceiptMatchesLatest = false;
            restoreReceiptShaMismatch = true;
            restoreVerified = null;
            matchedTables = null;
          }
        }
      }
    }

    const latestReceiptFailed = restoreReceiptMatchesLatest && !restoreReceiptStale && restoreVerified === false;

    let status: RawObservationStatus = 'unmeasured';
    let summary = `Chưa xác minh được SHA-256 cho bản sao lưu ${latest.name}`;
    if (shaMismatch) {
      status = 'warn';
      summary = `SHA-256 thực tế của ${latest.name} không khớp tệp .sha256 đi kèm.`;
    } else if (restoreReceiptShaMismatch) {
      // T1: Same archive name with different SHA (or missing expected SHA) is ALWAYS warn, regardless of receipt age.
      status = 'warn';
      summary = 'Biên nhận phục hồi thử cùng tên nhưng SHA-256 khác bản đang có — bản sao lưu đã thay đổi sau khi phục hồi thử.';
    } else if (!computedSha256) {
      // F2: Any archive whose current contents the collector could not stream-hash NEVER turns green,
      // even when .sha256 and a prior restore receipt match.
      if (latestReceiptFailed) {
        status = 'warn';
        summary = `Phục hồi thử gần nhất không đạt hoặc lệch SHA cho ${latest.name}.`;
      } else {
        status = 'unmeasured';
        summary = overHashCap
          ? `Bản sao lưu ${latest.name} vượt trần tự băm (${safeCap} byte) — chưa đo nội dung hiện tại (nâng OPS_BACKUP_MAX_HASH_BYTES nếu cần).`
          : `Không tự băm được SHA-256 nội dung hiện tại cho bản sao lưu ${latest.name} — chưa đo.`;
      }
    } else if (!sidecarSha256) {
      status = 'warn';
      summary = `Thiếu tệp .sha256 hợp lệ cho bản sao lưu ${latest.name}.`;
    } else if (latestReceiptFailed) {
      status = 'warn';
      summary = `Phục hồi thử gần nhất không đạt hoặc lệch SHA cho ${latest.name}.`;
    } else if (shaVerified === true) {
      status = 'ok';
      summary = `Bản sao lưu gần nhất đã xác minh SHA: ${latest.name}`;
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
        ...(restoreReceiptArchiveName !== null
          ? {
              restoreReceiptArchiveName,
              restoreReceiptPassed,
              restoreReceiptMatchesLatest,
              ...(restoreReceiptShaMismatch ? { restoreReceiptShaMismatch: true } : {}),
            }
          : {}),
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
  // Start alongside the existing checks. A slow off-host read costs at most the
  // unused part of its budget, never another 1.5s after a slow V4 hash.
  const deadline = deps.collectionDeadlineMs ?? performance.now() + 40_000;
  const offhost = observeOffhost(config.backupDir, deadline);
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

  // 1. Gateway (single legacy source OR multi-gateway OPS_GATEWAYS; expectedProfiles from operator config ONLY)
  const expectedProfiles =
    typeof config.expectedProfiles === 'number' &&
    Number.isInteger(config.expectedProfiles) &&
    config.expectedProfiles >= 1 &&
    config.expectedProfiles <= 1000
      ? config.expectedProfiles
      : null;
  let connectedProfiles: number | null = null;
  let reportedExpectedProfiles: number | null = null;
  let measurementSource = 'systemd_only_profiles_unmeasured';
  let gwEvidenceAt: string | null = null;
  let hermesLiveVerified = false;
  let hermesPid: number | null = null;
  let hermesStartTime: number | string | null = null;
  let hermesStartedAtIso: string | null = null;
  let hermesGatewayState: string | null = null;
  let gwStatus: RawObservationStatus = 'unmeasured';
  let gwSummary = 'Chưa đo được trạng thái gateway.';
  let gwPayload: Record<string, unknown>;

  const useMultiGateways = Boolean(config.gatewaysConfigError) || config.gateways !== undefined;

  if (useMultiGateways) {
    measurementSource = 'hermes_gateway_multi_state';
    const validated = config.gatewaysConfigError
      ? { ok: false as const, error: config.gatewaysConfigError }
      : validateGatewaySources(config.gateways ?? []);

    if (!validated.ok) {
      gwStatus = 'unmeasured';
      gwSummary = validated.error.slice(0, 300);
      gwPayload = {
        processActive: null,
        loadState: 'unknown',
        unitState: 'unknown',
        connectedProfiles: null,
        expectedProfiles,
        reportedExpectedProfiles: null,
        measurementSource,
        evidenceObservedAt: null,
        gatewayPid: null,
        gatewayStartTime: null,
        gatewayStartedAt: null,
        gatewayState: null,
        gatewayIdentityObservedAt: null,
        primaryGatewayUnit: config.gatewayUnit,
        duplicateProfilesDetected: false,
        duplicateProfileCount: 0,
        gatewayScopes: [],
      };
    } else {
      type MultiGatewayMeasurement = {
        unit: string;
        label: string;
        expectedProfiles: number | null;
        notFound: boolean;
        processActive: boolean | null;
        loadState: string;
        unitState: string;
        liveVerified: boolean;
        pid: number | null;
        startTime: number | string | null;
        startedAtIso: string | null;
        gatewayState: string | null;
        evidenceObservedAt: string | null;
        fileIdentity: string | null;
        configuredProfiles: string[];
        connectedCount: number | null;
        configuredCount: number | null;
        scopeStatus: 'ok' | 'warn' | 'unmeasured';
        shortReason: string | null;
      };

      const scopes: MultiGatewayMeasurement[] = [];
      for (const source of validated.sources) {
        const label = shortGatewayLabel(source.unit);
        const scopeExpected = source.expectedProfiles ?? (validated.sources.length === 1 ? expectedProfiles : null);
        const unitInfo = await readUnit(source.unit);
        const notFound = isUnitNotFound(unitInfo);
        const processActive = unitInfo && !notFound ? unitInfo.activeState === 'active' : null;
        const loadState = unitInfo?.loadState ?? 'unknown';
        const unitState = notFound ? 'not-found' : (unitInfo?.activeState ?? 'unknown');

        const scope: MultiGatewayMeasurement = {
          unit: source.unit,
          label,
          expectedProfiles: scopeExpected,
          notFound,
          processActive,
          loadState,
          unitState,
          liveVerified: false,
          pid: null,
          startTime: null,
          startedAtIso: null,
          gatewayState: null,
          evidenceObservedAt: null,
          fileIdentity: null,
          configuredProfiles: [],
          connectedCount: null,
          configuredCount: null,
          scopeStatus: 'unmeasured',
          shortReason: null,
        };

        if (notFound) {
          scope.shortReason = 'unit not-found';
        } else if (processActive !== true) {
          scope.shortReason = `unit ${unitState}`;
        } else {
          const safeFile = await readSafeJsonFile(source.stateFile);
          if (!safeFile) {
            scope.shortReason = 'không đọc được tệp trạng thái';
          } else {
            const parsed = hermesGatewayStateSchema.safeParse(safeFile.data);
            if (!parsed.success) {
              scope.shortReason = 'tệp trạng thái sai lược đồ';
            } else {
              const evIso = cleanIso(parsed.data.updated_at);
              const mainPid = unitInfo?.mainPid ?? null;
              const evAge = checkCollectorEvidenceAge(evIso, now.getTime());
              scope.gatewayState = parsed.data.gateway_state;
              scope.evidenceObservedAt = evIso;
              if (parsed.data.gateway_state !== 'running') {
                scope.shortReason = `state=${parsed.data.gateway_state}`;
              } else if (mainPid === null || parsed.data.pid !== mainPid) {
                scope.shortReason = `PID tệp ${parsed.data.pid} lệch MainPID ${mainPid ?? 'không rõ'}`;
              } else if (!evAge.ok) {
                scope.shortReason = evAge.skewed ? 'updated_at lệch tương lai' : 'updated_at quá hạn';
              } else {
                const inspected = inspectHermesTelegramProfiles(parsed.data.served_profiles, parsed.data.platforms);
                scope.liveVerified = true;
                scope.pid = parsed.data.pid;
                scope.startTime = parsed.data.start_time;
                scope.startedAtIso = resolveGatewayStartedAtIso(parsed.data.start_time, unitInfo);
                scope.fileIdentity = safeFile.fileIdentity;
                scope.configuredProfiles = inspected.configuredProfiles;
                scope.connectedCount = inspected.connectedProfiles.length;
                scope.configuredCount = inspected.configuredProfiles.length;
                scope.scopeStatus =
                  scopeExpected === null
                    ? 'unmeasured'
                    : scope.connectedCount === scopeExpected && scope.configuredCount === scopeExpected
                      ? 'ok'
                      : 'warn';
              }
            }
          }
        }
        scopes.push(scope);
      }

      // Cross-gateway anti-double-count: reject shared file inode or shared PID across live scopes.
      let crossCollisionReason: string | null = null;
      const seenFileIds = new Set<string>();
      const seenPids = new Set<number>();
      for (const s of scopes) {
        if (!s.liveVerified) continue;
        if (s.fileIdentity && seenFileIds.has(s.fileIdentity)) {
          crossCollisionReason = 'Hai gateway đọc cùng một tệp trạng thái (inode trùng) — chưa đo.';
          break;
        }
        if (s.fileIdentity) seenFileIds.add(s.fileIdentity);
        if (s.pid !== null && seenPids.has(s.pid)) {
          crossCollisionReason = `Phát hiện hai gateway dùng cùng PID (${s.pid}) — chưa đo.`;
          break;
        }
        if (s.pid !== null) seenPids.add(s.pid);
      }

      // Cross-gateway duplicate Telegram profile detection (reads profile names in memory only; never stores IBS HI roster).
      const profileOwners = new Map<string, string[]>();
      for (const s of scopes) {
        if (!s.liveVerified) continue;
        for (const profName of s.configuredProfiles) {
          const owners = profileOwners.get(profName) ?? [];
          owners.push(s.label);
          profileOwners.set(profName, owners);
        }
      }
      const duplicateProfiles = [...profileOwners.entries()]
        .filter(([, owners]) => owners.length > 1)
        .map(([name]) => name)
        .sort();
      const hasDuplicateProfiles = duplicateProfiles.length > 0;

      // Primary gateway identity (used strictly for libetech plugin-runtime.json PID+start_time verification).
      const primaryNorm = normalizeSystemdUnitName(config.gatewayUnit);
      const primaryScope = scopes.find(s => normalizeSystemdUnitName(s.unit) === primaryNorm);
      let primaryEvidenceAt: string | null = null;
      if (primaryScope && primaryScope.liveVerified && !crossCollisionReason) {
        hermesLiveVerified = true;
        hermesPid = primaryScope.pid;
        hermesStartTime = primaryScope.startTime;
        hermesStartedAtIso = primaryScope.startedAtIso;
        hermesGatewayState = primaryScope.gatewayState;
        primaryEvidenceAt = primaryScope.evidenceObservedAt;
      } else if (primaryScope) {
        hermesGatewayState = primaryScope.gatewayState;
      }

      const allActive = scopes.every(s => s.processActive === true);
      const allNotFound = scopes.every(s => s.notFound);
      const anyNotFound = scopes.some(s => s.notFound);
      const allMeasured = scopes.every(s => s.liveVerified && s.connectedCount !== null && s.evidenceObservedAt !== null);
      const oldestEvidenceAt = allMeasured
        ? scopes
            .map(s => s.evidenceObservedAt!)
            .sort((a, b) => Date.parse(a) - Date.parse(b))[0]
        : null;
      const totalConnected = allMeasured
        ? scopes.reduce((sum, s) => sum + (s.connectedCount ?? 0), 0)
        : null;
      const allHaveScopeExpected = scopes.every(s => s.expectedProfiles !== null);
      const sumScopeExpected = allHaveScopeExpected
        ? scopes.reduce((sum, s) => sum + s.expectedProfiles!, 0)
        : null;
      const partsSummary = scopes
        .map(s => {
          const denom = s.expectedProfiles ?? s.configuredCount;
          return s.liveVerified && s.connectedCount !== null && denom !== null
            ? `${s.label} ${s.connectedCount}/${denom}`
            : `${s.label} chưa đo (${s.shortReason ?? 'lỗi đo'})`;
        })
        .join(' · ');

      if (crossCollisionReason) {
        gwStatus = 'unmeasured';
        gwSummary = crossCollisionReason;
        connectedProfiles = null;
        gwEvidenceAt = null;
      } else if (!allMeasured) {
        gwStatus = 'unmeasured';
        gwSummary = `${partsSummary} · tổng chưa đo`.slice(0, 300);
        connectedProfiles = null;
        gwEvidenceAt = null;
      } else if (hasDuplicateProfiles) {
        // H5 (FA #1): record ONLY the duplicate count — never store or emit profile names.
        gwStatus = 'warn';
        gwSummary = `Trùng ${duplicateProfiles.length} tên hồ sơ Telegram giữa các gateway: ${partsSummary} — không xanh.`.slice(0, 300);
        connectedProfiles = null;
        gwEvidenceAt = oldestEvidenceAt;
      } else if (expectedProfiles === null || !allHaveScopeExpected) {
        gwStatus = 'unmeasured';
        gwSummary = `Thiếu cấu hình số hồ sơ gateway kỳ vọng (OPS_EXPECTED_PROFILES / OPS_GATEWAYS) — chưa đo (${partsSummary}).`.slice(0, 300);
        connectedProfiles = totalConnected;
        gwEvidenceAt = oldestEvidenceAt;
      } else if (sumScopeExpected !== expectedProfiles) {
        gwStatus = 'unmeasured';
        gwSummary = `Tổng kỳ vọng từng gateway (${sumScopeExpected}) không khớp OPS_EXPECTED_PROFILES (${expectedProfiles}) — chưa đo.`.slice(0, 300);
        connectedProfiles = null;
        gwEvidenceAt = oldestEvidenceAt;
      } else {
        const mismatchedScopes: string[] = [];
        for (const s of scopes) {
          const exp = s.expectedProfiles!;
          if (s.connectedCount !== exp) {
            mismatchedScopes.push(`${s.label} ${s.connectedCount}/${exp}`);
          } else if (s.configuredCount !== exp) {
            mismatchedScopes.push(`${s.label} cấu hình ${s.configuredCount}/${exp}`);
          }
        }
        if (totalConnected !== expectedProfiles || mismatchedScopes.length > 0) {
          gwStatus = 'warn';
          const detail = mismatchedScopes.length
            ? ` (lệch: ${mismatchedScopes.join(', ')})`
            : ` (tổng lệch kỳ vọng ${totalConnected}/${expectedProfiles})`;
          gwSummary = `${partsSummary} · tổng ${totalConnected}/${expectedProfiles}${detail}`.slice(0, 300);
          connectedProfiles = totalConnected;
          gwEvidenceAt = oldestEvidenceAt;
        } else {
          gwStatus = 'ok';
          gwSummary = `${partsSummary} · tổng ${totalConnected}/${expectedProfiles}`.slice(0, 300);
          connectedProfiles = totalConnected;
          gwEvidenceAt = oldestEvidenceAt;
        }
      }

      // FA #1: store ONLY unit labels, counts, expectations, PIDs and timestamps — never store IBS HI profile rosters or message/config data.
      gwPayload = {
        processActive: allActive ? true : null,
        loadState: allNotFound ? 'not-found' : anyNotFound ? 'partial' : 'loaded',
        unitState: allActive ? 'active' : allNotFound ? 'not-found' : 'partial',
        connectedProfiles,
        expectedProfiles,
        reportedExpectedProfiles: null,
        measurementSource,
        evidenceObservedAt: gwEvidenceAt,
        gatewayPid: hermesLiveVerified ? hermesPid : null,
        gatewayStartTime: hermesLiveVerified ? hermesStartTime : null,
        gatewayStartedAt: hermesLiveVerified ? hermesStartedAtIso : null,
        gatewayState: hermesGatewayState,
        gatewayIdentityObservedAt: hermesLiveVerified ? primaryEvidenceAt : null,
        primaryGatewayUnit: config.gatewayUnit,
        duplicateProfilesDetected: hasDuplicateProfiles,
        duplicateProfileCount: duplicateProfiles.length,
        gatewayScopes: scopes.map(s => ({
          unit: s.unit,
          label: s.label,
          expectedProfiles: s.expectedProfiles,
          processActive: s.processActive,
          unitState: s.unitState,
          gatewayState: s.gatewayState,
          pid: s.liveVerified && !crossCollisionReason ? s.pid : null,
          connectedProfiles: s.liveVerified && !crossCollisionReason ? s.connectedCount : null,
          configuredProfiles: s.liveVerified && !crossCollisionReason ? s.configuredCount : null,
          evidenceObservedAt: s.liveVerified && !crossCollisionReason ? s.evidenceObservedAt : null,
          status: s.liveVerified && !crossCollisionReason ? s.scopeStatus : 'unmeasured',
        })),
      };
    }
  } else {
    const gwUnit = await readUnit(config.gatewayUnit);
    const gwNotFound = isUnitNotFound(gwUnit);
    const gwActive = gwUnit && !gwNotFound ? gwUnit.activeState === 'active' : null;
    let hermesUnmeasuredReason: string | null = null;

    if (config.hermesGatewayStateFile) {
      measurementSource = 'hermes_gateway_state';
      const safeFile = await readSafeJsonFile(config.hermesGatewayStateFile);
      if (!safeFile) {
        hermesUnmeasuredReason = 'Không đọc được tệp gateway_state.json của Hermes (thiếu, symlink, quyền world-writable hoặc JSON hỏng) — chưa đo.';
      } else {
        const parsed = hermesGatewayStateSchema.safeParse(safeFile.data);
        if (!parsed.success) {
          hermesUnmeasuredReason = 'Tệp gateway_state.json của Hermes thiếu trường bắt buộc hoặc có trường lạ — chưa đo.';
        } else {
          hermesPid = parsed.data.pid;
          hermesStartTime = parsed.data.start_time;
          hermesGatewayState = parsed.data.gateway_state;
          gwEvidenceAt = cleanIso(parsed.data.updated_at);
          hermesStartedAtIso = resolveGatewayStartedAtIso(hermesStartTime, gwUnit);
          const gwMainPid = gwUnit && !gwNotFound ? (gwUnit.mainPid ?? null) : null;
          const gwEvAge = checkCollectorEvidenceAge(gwEvidenceAt, now.getTime());

          if (gwActive !== true) {
            hermesUnmeasuredReason = `Unit ${config.gatewayUnit} chưa ở trạng thái active (${gwUnit?.activeState ?? 'unknown'}) — chưa đo.`;
          } else if (hermesGatewayState !== 'running') {
            hermesUnmeasuredReason = `Gateway Hermes đang ở trạng thái ${hermesGatewayState} (khác running) — chưa đo.`;
          } else if (gwMainPid === null || hermesPid !== gwMainPid) {
            hermesUnmeasuredReason = `PID trong gateway_state.json (${hermesPid}) không khớp MainPID của ${config.gatewayUnit} (${gwMainPid ?? 'không rõ'}) — chưa đo.`;
          } else if (!gwEvAge.ok) {
            hermesUnmeasuredReason = gwEvAge.skewed
              ? 'Mốc updated_at trong gateway_state.json lệch về tương lai — chưa đo.'
              : 'Mốc updated_at trong gateway_state.json đã quá ngưỡng làm mới — chưa đo.';
          } else {
            hermesLiveVerified = true;
            connectedProfiles = countHermesConnectedTelegramProfiles(parsed.data.served_profiles, parsed.data.platforms);
          }
        }
      }
    } else if (config.gatewayStatusFile) {
      const safeFile = await readSafeJsonFile(config.gatewayStatusFile);
      if (safeFile) {
        const parsed = gatewayStatusFileSchema.safeParse(safeFile.data);
        if (parsed.success) {
          connectedProfiles = parsed.data.connectedProfiles;
          // B3 + F4: NEVER let the status file override operator-configured expectedProfiles; keep it only for cross-check!
          reportedExpectedProfiles = parsed.data.expectedProfiles ?? null;
          // B4: NEVER fall back to file mtime when runtime observedAt is absent!
          gwEvidenceAt = cleanIso(parsed.data.observedAt);
          measurementSource = 'gateway_runtime_status';
        }
      }
    }

    if (gwNotFound) {
      gwStatus = 'unmeasured';
      gwSummary = 'Unit gateway chưa được cài đặt (LoadState=not-found) — chưa đo.';
    } else if (gwActive === false || gwUnit?.activeState === 'failed') {
      gwStatus = 'error';
      gwSummary = `Gateway không chạy (${gwUnit?.activeState ?? 'inactive'}).`;
    } else if (gwActive === true && hermesUnmeasuredReason) {
      gwStatus = 'unmeasured';
      gwSummary = hermesUnmeasuredReason;
    } else if (gwActive === true && expectedProfiles === null) {
      gwStatus = 'unmeasured';
      gwSummary = 'Thiếu cấu hình số hồ sơ gateway kỳ vọng (OPS_EXPECTED_PROFILES) — chưa đo.';
    } else if (gwActive === true && connectedProfiles !== null && expectedProfiles !== null && gwEvidenceAt !== null) {
      if (connectedProfiles !== expectedProfiles) {
        gwStatus = 'warn';
        gwSummary = `Gateway đang chạy nhưng số hồ sơ kết nối lệch kỳ vọng (${connectedProfiles}/${expectedProfiles}).`;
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

    gwPayload = {
      processActive: gwActive,
      loadState: gwUnit?.loadState ?? 'unknown',
      unitState: gwNotFound ? 'not-found' : (gwUnit?.activeState ?? 'unknown'),
      connectedProfiles,
      expectedProfiles,
      reportedExpectedProfiles,
      measurementSource,
      evidenceObservedAt: gwEvidenceAt,
    };
    if (config.hermesGatewayStateFile) {
      gwPayload.gatewayPid = hermesLiveVerified ? hermesPid : null;
      gwPayload.gatewayStartTime = hermesLiveVerified ? hermesStartTime : null;
      gwPayload.gatewayStartedAt = hermesLiveVerified ? hermesStartedAtIso : null;
      gwPayload.gatewayState = hermesGatewayState;
    }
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
    payload: gwPayload,
  });

  // 2. Loaded plugin version per profile (27-28/11 lesson: runtime evidence, NEVER disk SHA or file mtime alone!)
  const diskVersion = await readDiskPluginVersion(config.pluginDiskManifestPath);
  const seenProfiles = new Set<string>();
  if (config.pluginRuntimeFile) {
    const safeFile = await readSafeJsonFile(config.pluginRuntimeFile);
    if (safeFile) {
      const parsed = pluginRuntimeFileSchema.safeParse(safeFile.data);
      if (parsed.success) {
        // Group by profile so duplicate copies loaded in the same gateway (e.g. 0.3.2 + 0.3.7) never collide on UNIQUE(run_id, kind, target_key).
        const byProfile = new Map<string, z.infer<typeof pluginProfileEntrySchema>[]>();
        for (const prof of parsed.data.profiles) {
          const list = byProfile.get(prof.profile) ?? [];
          list.push(prof);
          byProfile.set(prof.profile, list);
        }
        for (const [profileName, entries] of byProfile.entries()) {
          seenProfiles.add(profileName);
          const allPidBound = entries.every(e => e.verificationMethod === 'runtime_receipt' && e.gatewayPid != null);
          const relevantEntries = allPidBound && hermesLiveVerified && hermesPid !== null
            ? entries.filter(e =>
                e.gatewayPid === hermesPid &&
                (typeof e.gatewayStartTime !== 'number' || typeof hermesStartTime !== 'number' || e.gatewayStartTime === hermesStartTime),
              )
            : entries;
          const activeEntries = relevantEntries.length ? relevantEntries : entries;
          const distinctVersions = new Set(activeEntries.map(e => e.loadedVersion).filter(Boolean));
          const distinctPaths = new Set(activeEntries.map(e => e.loadedPath).filter(Boolean));
          const duplicate =
            activeEntries.length > 1 ||
            activeEntries.some(e => e.duplicateDetected === true) ||
            distinctVersions.size > 1 ||
            distinctPaths.size > 1;
          const prof =
            activeEntries.find(e => Boolean(expectedPluginVersion && e.loadedVersion && e.loadedVersion !== expectedPluginVersion)) ??
            activeEntries[activeEntries.length - 1];

          // B4: NEVER fall back to file mtime!
          const evAt = cleanIso(prof.observedAt ?? parsed.data.observedAt);
          const isPidReceipt = prof.verificationMethod === 'runtime_receipt' && prof.gatewayPid != null;
          let receiptBindingFailure: string | null = null;
          if (isPidReceipt) {
            if (!evAt) {
              receiptBindingFailure = `Hồ sơ ${profileName}: biên nhận plugin runtime thiếu mốc observedAt — chưa đo.`;
            } else if (Date.parse(evAt) > now.getTime() + DEFAULT_OPS_THRESHOLDS.futureSkewToleranceSeconds * 1000) {
              receiptBindingFailure = `Hồ sơ ${profileName}: mốc observedAt của biên nhận plugin lệch tương lai — chưa đo.`;
            } else if (!hermesLiveVerified || hermesPid === null) {
              receiptBindingFailure = `Hồ sơ ${profileName}: không có trạng thái gateway Hermes hợp lệ để đối chiếu PID biên nhận plugin — chưa đo.`;
            } else if (prof.gatewayPid !== hermesPid) {
              receiptBindingFailure = `Hồ sơ ${profileName}: biên nhận plugin thuộc PID ${prof.gatewayPid}, khác PID gateway hiện tại ${hermesPid} — chưa đo.`;
            } else {
              let verifiedStartCheck = false;
              if (typeof prof.gatewayStartTime === 'number' && typeof hermesStartTime === 'number') {
                if (prof.gatewayStartTime !== hermesStartTime) {
                  receiptBindingFailure = `Hồ sơ ${profileName}: mốc start_time tiến trình trong biên nhận plugin không khớp gateway hiện tại — chưa đo.`;
                } else {
                  verifiedStartCheck = true;
                }
              }
              if (!receiptBindingFailure && hermesStartedAtIso !== null) {
                if (Date.parse(evAt) < Date.parse(hermesStartedAtIso)) {
                  receiptBindingFailure = `Hồ sơ ${profileName}: biên nhận plugin (${evAt}) cũ hơn thời điểm khởi động gateway (${hermesStartedAtIso}) — chưa đo.`;
                } else {
                  verifiedStartCheck = true;
                }
              }
              if (!receiptBindingFailure && !verifiedStartCheck) {
                receiptBindingFailure = `Hồ sơ ${profileName}: thiếu căn cứ start_time hợp lệ để xác minh biên nhận plugin thuộc đúng phiên gateway hiện tại — chưa đo.`;
              }
            }
          }

          // S1: Independent disk verification across Hermes plugin scan directories (mandatory for runtime_receipt,
          // and also applied whenever OPS_PLUGIN_SCAN_DIRS is explicitly configured).
          const mustDiskScan = prof.verificationMethod === 'runtime_receipt' || Boolean(config.pluginScanDirs?.length);
          let diskScanVerified: boolean | undefined;
          let diskCopyCount: number | null | undefined;
          let diskScanFailure: string | null = null;
          let diskDuplicateReason: string | null = null;
          let diskVersionMismatchReason: string | null = null;
          let scannedDiskVersion: string | null = null;
          if (mustDiskScan) {
            const scanDirs = config.pluginScanDirs?.length ? config.pluginScanDirs : DEFAULT_PLUGIN_SCAN_DIRS;
            const scan = await scanPluginDirsForBridge(scanDirs, prof.pluginName);
            diskScanVerified = false;
            diskCopyCount = scan.ok ? scan.copies.length : null;
            if (!scan.ok) {
              diskScanFailure = `Hồ sơ ${profileName}: lỗi quét thư mục plugin độc lập (${scan.errors[0] ?? 'không đọc được'}) — chưa đo.`;
            } else if (scan.copies.length >= 2) {
              const mismatchCopy = scan.copies.find(c => c.version && c.version !== prof.loadedVersion);
              scannedDiskVersion = mismatchCopy?.version ?? scan.copies[0].version ?? null;
              diskDuplicateReason = `Hồ sơ ${profileName}: phát hiện ${scan.copies.length} bản ${prof.pluginName} trong các thư mục quét plugin trên đĩa.`;
            } else if (scan.copies.length === 0) {
              diskScanFailure = `Hồ sơ ${profileName}: không tìm thấy bản ${prof.pluginName} nào trong các thư mục quét plugin trên đĩa — chưa đo.`;
            } else {
              const only = scan.copies[0];
              scannedDiskVersion = only.version ?? only.initVersion ?? null;
              if (!only.version || only.version !== prof.loadedVersion) {
                diskVersionMismatchReason = `Hồ sơ ${profileName}: phiên bản trên đĩa (${only.version ?? 'thiếu'}) khác biên nhận runtime (${prof.loadedVersion ?? 'thiếu'}).`;
              } else if (only.initVersion && only.initVersion !== prof.loadedVersion) {
                diskVersionMismatchReason = `Hồ sơ ${profileName}: VERSION trong __init__.py (${only.initVersion}) lệch biên nhận runtime (${prof.loadedVersion}).`;
              } else if (prof.loadedPath) {
                const loadedReal = await realpath(prof.loadedPath).catch(() => path.resolve(prof.loadedPath!));
                if (loadedReal !== only.realpath) {
                  diskDuplicateReason = `Hồ sơ ${profileName}: đường dẫn nạp trong biên nhận khác với bản ${prof.pluginName} duy nhất trên đĩa.`;
                } else {
                  diskScanVerified = true;
                }
              } else {
                diskScanVerified = true;
              }
            }
          }

          const effectiveDuplicate = duplicate || Boolean(diskDuplicateReason);
          const mismatch = Boolean(expectedPluginVersion && prof.loadedVersion && prof.loadedVersion !== expectedPluginVersion);
          const verifiedMethod = ['runtime_probe', 'runtime_log', 'runtime_receipt'].includes(prof.verificationMethod);
          let st: RawObservationStatus = 'unmeasured';
          let sum = `Hồ sơ ${profileName}: chưa đo được phiên bản đang nạp thực tế trong runtime.`;
          if (receiptBindingFailure) {
            st = 'unmeasured';
            sum = receiptBindingFailure;
          } else if (mismatch) {
            st = 'warn';
            sum = `Hồ sơ ${profileName}: đang nạp ${prof.loadedVersion}, lệch bản kỳ vọng ${expectedPluginVersion}.`;
          } else if (effectiveDuplicate) {
            st = 'warn';
            sum = diskDuplicateReason ?? `Hồ sơ ${profileName}: phát hiện bản sao plugin trùng tên/khác phiên bản cùng nạp.`;
          } else if (diskVersionMismatchReason) {
            st = 'warn';
            sum = diskVersionMismatchReason;
          } else if (diskScanFailure) {
            st = 'unmeasured';
            sum = diskScanFailure;
          } else if (!expectedPluginVersion) {
            st = 'unmeasured';
            sum = `Hồ sơ ${profileName}: thiếu cấu hình phiên bản plugin kỳ vọng (OPS_EXPECTED_PLUGIN_VERSION) — chưa đo.`;
          } else if (!verifiedMethod || !prof.loadedVersion) {
            st = 'unmeasured';
            sum = `Hồ sơ ${profileName}: chưa đo được phiên bản đang nạp thực tế trong runtime.`;
          } else if (!evAt) {
            st = 'unmeasured';
            sum = `Hồ sơ ${profileName}: bằng chứng plugin runtime thiếu mốc observedAt do runtime sinh — chưa đo.`;
          } else {
            st = 'ok';
            sum = `Hồ sơ ${profileName}: đang nạp ${prof.loadedVersion}.`;
          }

          const plPayload: Record<string, unknown> = {
            profile: profileName,
            pluginName: prof.pluginName,
            loadedVersion: prof.loadedVersion,
            expectedVersion: expectedPluginVersion,
            diskVersion: scannedDiskVersion ?? prof.diskVersion ?? (profileName === 'libetech' ? diskVersion : null),
            loadedPath: prof.loadedPath ?? null,
            verificationMethod: prof.verificationMethod,
            duplicateDetected: effectiveDuplicate,
            evidenceObservedAt: evAt,
          };
          if (prof.gatewayPid !== undefined) plPayload.gatewayPid = prof.gatewayPid;
          if (prof.gatewayStartTime !== undefined) plPayload.gatewayStartTime = prof.gatewayStartTime;
          if (mustDiskScan) {
            plPayload.diskScanVerified = diskScanVerified === true;
            plPayload.diskCopyCount = diskCopyCount ?? null;
          }

          out.push({
            runId,
            observedAt,
            collectorHost: rawHost,
            collectorVersion: APP_VERSION,
            kind: 'plugin_runtime',
            targetKey: `profile:${profileName}`,
            status: st,
            summary: sum,
            payload: plPayload,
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
  let outboxEvidenceAt: string | null = null;
  if (config.outboxStatusFile) {
    const safeOutbox = await readSafeJsonFile(config.outboxStatusFile);
    if (safeOutbox) {
      const parsed = outboxStatusFileSchema.safeParse(safeOutbox.data);
      if (parsed.success) {
        pendingCount = parsed.data.pendingCount;
        uncertainCount = parsed.data.uncertainCount;
        deadCount = parsed.data.deadCount;
        outboxEvidenceAt = cleanIso(parsed.data.observedAt);
      }
    }
  }

  const outboxEv = checkCollectorEvidenceAge(outboxEvidenceAt, now.getTime());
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
  } else if (outboxEnabled === true && (deadCount === null || uncertainCount === null)) {
    outboxStatus = 'unmeasured';
    outboxSummary = 'Timer outbox đang chạy nhưng chưa đo được số thư chết/bất định — chưa đo.';
  } else if (outboxEnabled === true && outboxEv.missing) {
    outboxStatus = 'unmeasured';
    outboxSummary = 'Tệp trạng thái outbox thiếu mốc thời gian observedAt — chưa đo.';
  } else if (outboxEnabled === true && !outboxEv.ok) {
    outboxStatus = 'unmeasured';
    outboxSummary = outboxEv.skewed
      ? 'Mốc thời gian tệp trạng thái outbox lệch về tương lai — chưa đo.'
      : 'Số đếm outbox trong tệp trạng thái đã quá ngưỡng làm mới — chưa đo.';
  } else if (outboxEnabled === true && ((deadCount ?? 0) > 0 || (uncertainCount ?? 0) > 0)) {
    outboxStatus = 'warn';
    outboxSummary = `Outbox còn tin lỗi/chưa xác nhận (dead=${deadCount ?? 'chưa đo'}, uncertain=${uncertainCount ?? 'chưa đo'}).`;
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
      evidenceObservedAt: outboxEvidenceAt,
    },
  });

  // 4. Reminders latest run (read-only; NEVER enables migration 031 reminders; F5: evaluated against OPS_REMINDERS_EXPECTED)
  const remindersExpected: RemindersExpectedState | null =
    config.remindersExpected === 'disabled' || config.remindersExpected === 'enabled'
      ? config.remindersExpected
      : null;
  const remTimer = await readUnit(`${config.remindersUnit}.timer`);
  const remSvc = await readUnit(`${config.remindersUnit}.service`);
  const remTimerNotFound = isUnitNotFound(remTimer);
  const remSvcNotFound = isUnitNotFound(remSvc);
  const remExplicitlyDisabled = Boolean(
    remTimer &&
    !remTimerNotFound &&
    remTimer.activeState === 'inactive' &&
    ['disabled', 'masked', 'static', 'indirect'].includes(remTimer.unitFileState),
  );
  const remEnabled = remTimer && !remTimerNotFound
    ? (remTimer.unitFileState === 'enabled' || remTimer.activeState === 'active'
      ? true
      : remExplicitlyDisabled
        ? false
        : null)
    : null;
  const remTimerFailed = Boolean(remTimer && !remTimerNotFound && remTimer.activeState === 'failed');
  const remSvcFailed = Boolean(remSvc && !remSvcNotFound && remSvc.activeState === 'failed');
  const remLastRunAt = remSvc && !remSvcNotFound ? usToIso(remSvc.execMainExitTimestampUs) : null;
  const remExit = remSvc && !remSvcNotFound ? remSvc.execMainStatus : null;

  let remStatus: RawObservationStatus = 'unmeasured';
  let remSummary = 'Chưa đo được unit lịch nhắc (031).';
  if (remSvcFailed || remTimerFailed) {
    remStatus = 'error';
    remSummary = `Unit lịch nhắc lỗi (exit=${remExit ?? 'unknown'}).`;
  } else if (!remindersExpected) {
    remStatus = 'unmeasured';
    remSummary = 'Thiếu cấu hình kỳ vọng lịch nhắc (OPS_REMINDERS_EXPECTED=disabled|enabled) — chưa đo.';
  } else if (remindersExpected === 'disabled') {
    if (!remTimer) {
      remStatus = 'unmeasured';
      remSummary = 'Chưa đo được unit lịch nhắc (031).';
    } else if (remEnabled === true) {
      remStatus = 'warn';
      remSummary = 'Lịch nhắc (031) đang bật nhưng cấu hình kỳ vọng đang tắt (OPS_REMINDERS_EXPECTED=disabled).';
    } else if (remTimerNotFound) {
      remStatus = 'disabled';
      remSummary = 'Unit lịch nhắc (031) chưa cài — đang tắt (đúng cấu hình).';
    } else if (remEnabled === false) {
      remStatus = 'disabled';
      remSummary = 'Timer lịch nhắc (031) đang tắt — đang tắt (đúng cấu hình).';
    } else {
      remStatus = 'unmeasured';
      remSummary = 'Chưa xác định được trạng thái bật/tắt của unit lịch nhắc (031).';
    }
  } else {
    // remindersExpected === 'enabled'
    const remRunFresh = checkCollectorEvidenceAge(
      remLastRunAt,
      now.getTime(),
      DEFAULT_OPS_THRESHOLDS.remindersRunMaxAgeSeconds,
      DEFAULT_OPS_THRESHOLDS.futureSkewToleranceSeconds,
    );
    if (!remTimer || !remSvc) {
      remStatus = 'unmeasured';
      remSummary = 'Chưa đo được unit lịch nhắc (031).';
    } else if (remTimerNotFound || remSvcNotFound) {
      remStatus = 'warn';
      remSummary = 'Kỳ vọng bật lịch nhắc (OPS_REMINDERS_EXPECTED=enabled) nhưng unit chưa được cài đặt (LoadState=not-found).';
    } else if (remEnabled === false) {
      remStatus = 'warn';
      remSummary = 'Kỳ vọng bật lịch nhắc (OPS_REMINDERS_EXPECTED=enabled) nhưng timer đang tắt.';
    } else if (remEnabled !== true) {
      remStatus = 'unmeasured';
      remSummary = 'Chưa đo được trạng thái bật/tắt của timer lịch nhắc (031).';
    } else if (remExit !== null && remExit !== 0) {
      remStatus = 'error';
      remSummary = `Unit lịch nhắc lỗi (exit=${remExit}).`;
    } else if (!remLastRunAt || !remRunFresh.ok) {
      remStatus = 'warn';
      remSummary = 'Timer lịch nhắc đang bật nhưng chưa ghi nhận lần chạy mới trong ngưỡng.';
    } else if (remExit === null) {
      remStatus = 'unmeasured';
      remSummary = 'Lịch nhắc đang bật nhưng thiếu mã thoát xác định — chưa đo.';
    } else if (remExit === 0) {
      remStatus = 'ok';
      remSummary = 'Lịch nhắc đang bật đúng cấu hình (exit=0).';
    }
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
      expectedState: remindersExpected,
      loadState: remTimerNotFound ? 'not-found' : (remTimer?.loadState ?? 'unknown'),
      serviceLoadState: remSvcNotFound ? 'not-found' : (remSvc?.loadState ?? 'unknown'),
      unitState: remTimerFailed || remSvcFailed
        ? 'failed'
        : remTimerNotFound
          ? 'not-found'
          : (remTimer?.activeState ?? 'unknown'),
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
    now.getTime(),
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
    payload: {...bk.payload, offhost: await offhost},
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
  deadlineMs?: number,
): Promise<number> {
  if (!/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(tenantId)) {
    throw new Error('LIBETECH_TENANT_ID must be a valid UUID.');
  }
  for (const obs of observations) assertNoSecretsInObservation(obs);
  if (!observations.length) return 0;

  await db.transaction(async tx => {
    // Pool checkout, login checks and BEGIN consume the same time budget.
    if (deadlineMs !== undefined) {
      const remaining = Math.min(10_000, timeLeft(deadlineMs, 'record'));
      await tx.query("SELECT set_config('statement_timeout', $1, true)", [String(remaining)]);
    }
    await tx.query('SET LOCAL ROLE libetech_ops_observer');
    await tx.query("SELECT set_config('app.tenant_id', $1, true)", [tenantId]);
    for (const obs of observations) {
      if (deadlineMs !== undefined) timeLeft(deadlineMs, 'record');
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
    // Throw before COMMIT if the event loop resumed after the cutoff.
    if (deadlineMs !== undefined) timeLeft(deadlineMs, 'record');
  });
  return observations.length;
}

/** Absolute cutoffs use the Node startup clock, including module loading.
 * Only the one-shot CLI uses this wrapper. It terminates on a timeout so
 * dangling I/O cannot keep a transaction or the observer process alive. */
export class OpsPassTimeout extends Error {
  constructor(readonly phase: 'collect' | 'record') {
    super('OPS_PASS_TIMEOUT');
    this.name = 'OpsPassTimeout';
  }
}

function timeLeft(end: number, phase: 'collect' | 'record'): number {
  const left = Math.floor(end - performance.now());
  if (left < 1) throw new OpsPassTimeout(phase);
  return left;
}

async function boundedPhase<T>(phase: 'collect' | 'record', end: number,
  work: () => Promise<T>): Promise<T> {
  let timer: ReturnType<typeof setTimeout> | undefined;
  const left = timeLeft(end, phase);
  try {
    const timeout = new Promise<never>((_, reject) => {
      timer = setTimeout(() => reject(new OpsPassTimeout(phase)), left);
    });
    const result = await Promise.race([work(), timeout]);
    timeLeft(end, phase); // also catches synchronous work that delayed the timer
    return result;
  } finally {
    clearTimeout(timer);
  }
}

export async function runOpsPass(
  collect: (end: number) => Promise<ObservationInput[]>,
  target?: { open: () => Database; tenantId: string },
) {
  const collectEnd = 40_000;
  const recordEnd = 43_000;
  const observations = await boundedPhase('collect', collectEnd, () => collect(collectEnd));
  if (!target) return { observations, recorded: undefined };
  const recorded = await boundedPhase('record', recordEnd, async () => {
    const db = target.open();
    try {
      return await writeOpsObservations(db, target.tenantId, observations, recordEnd);
    } finally {
      await db.close();
    }
  });
  return { observations, recorded };
}
