'use client';
import { useEffect, useRef, useState } from 'react';
import { Activity, AlertTriangle, CheckCircle2, Clock3, Database, RefreshCw, ShieldAlert, ShieldCheck } from 'lucide-react';
import type { BaseCheckView, EffectiveStatus, OpsStatusSnapshot, OverallOpsStatus, PluginProfileView } from '../server/ops-status';
import { expireOffhost } from '../server/offhost-status';
import { api } from './api';

export const OPS_REFRESH_TIMEOUT_MS = 15_000;

const vnTime = (iso: string | null) =>
  iso
    ? new Intl.DateTimeFormat('vi-VN', {
        hour: '2-digit',
        minute: '2-digit',
        second: '2-digit',
        day: '2-digit',
        month: '2-digit',
        year: 'numeric',
        timeZone: 'Asia/Ho_Chi_Minh',
      }).format(new Date(iso))
    : 'chưa đo';

const ageText = (seconds: number | null) => {
  if (seconds === null) return 'chưa đo';
  if (seconds < 60) return `${seconds} giây trước`;
  const mins = Math.floor(seconds / 60);
  if (mins < 60) return `${mins} phút trước`;
  const hrs = Math.floor(mins / 60);
  return `${hrs} giờ ${mins % 60} phút trước`;
};

const sizeText = (bytes: number | null) => {
  if (bytes === null) return 'chưa đo';
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
};

function expireCheck<T extends BaseCheckView>(
  check: T,
  elapsedSec: number,
  forceReason: string | null,
  forceLabel: string,
): T {
  const effectiveAge = check.ageSeconds !== null ? check.ageSeconds + Math.max(0, elapsedSec) : null;
  const expired = Boolean(forceReason) || (effectiveAge !== null && effectiveAge > check.maxAgeSeconds);
  if (!expired) {
    return effectiveAge !== check.ageSeconds ? { ...check, ageSeconds: effectiveAge } : check;
  }
  const reason = forceReason ?? `Dữ liệu trên trình duyệt đã quá ngưỡng ${check.maxAgeSeconds}s — chưa đo.`;
  return {
    ...check,
    effectiveStatus: 'unmeasured',
    label: forceLabel,
    stale: true,
    ageSeconds: effectiveAge,
    reasons: check.reasons.includes(reason) ? check.reasons : [reason, ...check.reasons],
  };
}

/**
 * Pure client-side default-deny view derivation (B6 + F3):
 * - Any refresh failure (e.g. HTTP 503 or timeout) immediately clears stale green state -> «chưa đo» (isGreen=false).
 * - `invalidated=true` keeps the old snapshot invalidated across subsequent pending retries until a NEW snapshot SUCCEEDS.
 * - A tab left open past `observationMaxAgeSeconds` (or individual check maxAgeSeconds) automatically
 *   downgrades to «chưa đo» (isGreen=false) without waiting for a manual refresh.
 */
export function deriveClientOpsStatus(
  snapshot: OpsStatusSnapshot,
  nowMs: number,
  refreshError: string | null = null,
  invalidated: boolean = false,
): OpsStatusSnapshot {
  const evalMs = Date.parse(snapshot.evaluatedAt);
  const maxAge = snapshot.thresholds.observationMaxAgeSeconds;
  const skewTol = snapshot.thresholds.futureSkewToleranceSeconds;
  const elapsedSec = Number.isNaN(evalMs) ? maxAge + 1 : Math.floor((nowMs - evalMs) / 1000);
  const snapshotExpired = Number.isNaN(evalMs) || elapsedSec > maxAge || elapsedSec < -skewTol;

  const hasRefreshError = Boolean(refreshError && refreshError.trim());
  const isInvalidated = invalidated || hasRefreshError;
  const forceReason = hasRefreshError
    ? `Tải lại quan sát thất bại (${refreshError!.trim()}) — trạng thái xanh trước đó không còn hiệu lực.`
    : invalidated
      ? 'Lần tải lại trước đó thất bại — trạng thái xanh cũ vẫn mất hiệu lực cho tới khi nhận ảnh chụp mới thành công.'
      : snapshotExpired
        ? `Dữ liệu trên trang đã quá ngưỡng ${maxAge}s — cần tải lại quan sát mới.`
        : null;
  const forceLabel = hasRefreshError
    ? 'chưa đo (tải lại lỗi)'
    : invalidated
      ? 'chưa đo (mất hiệu lực)'
      : 'chưa đo (quá hạn)';

  if (!isInvalidated && !snapshotExpired && elapsedSec <= 0 && !snapshot.backup.offhost?.expiresAt) {
    return snapshot;
  }

  const gateway = expireCheck(snapshot.gateway, elapsedSec, forceReason, forceLabel);
  const outbox = expireCheck(snapshot.outbox, elapsedSec, forceReason, forceLabel);
  const reminders = expireCheck(snapshot.reminders, elapsedSec, forceReason, forceLabel);
  let backup = expireCheck(snapshot.backup, elapsedSec, forceReason, forceLabel);
  if (!backup.stale && backup.offhost) {
    const offhost = expireOffhost(backup.offhost, nowMs);
    if (offhost.status === 'error' && backup.effectiveStatus !== 'error') {
      backup = {...backup, offhost, effectiveStatus:'error', label:'Lỗi',
        reasons:[...backup.reasons, 'Bản sao ngoài máy · ' + offhost.label]};
    } else backup = {...backup,offhost};
  }
  const profiles: PluginProfileView[] = snapshot.plugins.profiles.map(p =>
    expireCheck(p, elapsedSec, forceReason, forceLabel),
  );

  let pluginsStatus: EffectiveStatus = 'unmeasured';
  if (isInvalidated || snapshotExpired) {
    pluginsStatus = 'unmeasured';
  } else if (profiles.some(p => p.effectiveStatus === 'error')) {
    pluginsStatus = 'error';
  } else if (profiles.some(p => p.effectiveStatus === 'warn')) {
    pluginsStatus = 'warn';
  } else if (profiles.some(p => p.effectiveStatus === 'unmeasured')) {
    pluginsStatus = 'unmeasured';
  } else if (profiles.length > 0 && profiles.every(p => p.effectiveStatus === 'ok')) {
    pluginsStatus = 'ok';
  }

  const plugins = {
    ...snapshot.plugins,
    effectiveStatus: pluginsStatus,
    label:
      pluginsStatus === 'ok'
        ? `Khớp bản đang nạp (${profiles.length} hồ sơ)`
        : isInvalidated || snapshotExpired
          ? forceLabel
          : snapshot.plugins.label,
    profiles,
    reasons: profiles.flatMap(p => p.reasons),
  };

  const statuses: EffectiveStatus[] = [
    gateway.effectiveStatus,
    plugins.effectiveStatus,
    outbox.effectiveStatus,
    reminders.effectiveStatus,
    backup.effectiveStatus,
  ];

  let overallStatus: OverallOpsStatus = 'unmeasured';
  if (isInvalidated || snapshotExpired) {
    overallStatus = 'unmeasured';
  } else if (statuses.includes('error')) {
    overallStatus = 'error';
  } else if (statuses.includes('warn')) {
    overallStatus = 'warn';
  } else if (statuses.includes('unmeasured')) {
    overallStatus = 'unmeasured';
  } else if (
    gateway.effectiveStatus === 'ok' &&
    plugins.effectiveStatus === 'ok' &&
    outbox.effectiveStatus === 'ok' &&
    (reminders.effectiveStatus === 'ok' || reminders.effectiveStatus === 'disabled') &&
    backup.effectiveStatus === 'ok'
  ) {
    overallStatus = 'ok';
  }

  const overallLabel = hasRefreshError
    ? 'Chưa đo (tải lại quan sát thất bại — không giữ trạng thái xanh cũ)'
    : invalidated
      ? 'Chưa đo (trạng thái cũ đã mất hiệu lực — đang chờ ảnh chụp mới thành công)'
      : snapshotExpired
        ? 'Chưa đo đủ (dữ liệu trên trang đã quá ngưỡng làm mới)'
        : overallStatus === 'ok'
          ? 'Đạt ngưỡng quan sát'
          : overallStatus === 'error'
            ? 'Có lỗi vận hành cần xử lý'
            : overallStatus === 'warn'
              ? 'Có cảnh báo vận hành'
              : 'Chưa đo đủ (chưa có hoặc quá hạn quan sát)';

  const alerts = isInvalidated
    ? [forceReason!]
    : snapshotExpired
      ? [forceReason!]
      : [...gateway.reasons, ...plugins.reasons, ...outbox.reasons, ...reminders.reasons, ...backup.reasons];

  return {
    ...snapshot,
    overallStatus,
    overallLabel,
    isGreen: overallStatus === 'ok',
    alerts,
    gateway,
    plugins,
    outbox,
    reminders,
    backup,
  };
}

export type OpsRefreshState = {
  data: OpsStatusSnapshot;
  clientNowMs: number;
  busy: boolean;
  error: string;
  /** F3: stays true after any refresh error until a subsequent refresh SUCCEEDS with a new snapshot. */
  invalidated: boolean;
};

export function createOpsRefreshState(initial: OpsStatusSnapshot, nowMs?: number): OpsRefreshState {
  const initialEvalMs = Date.parse(initial.evaluatedAt);
  return {
    data: initial,
    clientNowMs: nowMs ?? (Number.isNaN(initialEvalMs) ? Date.now() : initialEvalMs),
    busy: false,
    error: '',
    invalidated: false,
  };
}

/** Starts a refresh while preserving `invalidated` and `error` so an invalidated green banner never flashes back while pending. */
export function beginOpsRefresh(prev: OpsRefreshState): OpsRefreshState {
  return {
    ...prev,
    busy: true,
  };
}

export function completeOpsRefreshSuccess(
  prev: OpsRefreshState,
  fresh: OpsStatusSnapshot,
  fallbackNowMs: number = Date.now(),
): OpsRefreshState {
  const parsed = Date.parse(fresh.evaluatedAt);
  return {
    ...prev,
    data: fresh,
    clientNowMs: Number.isNaN(parsed) ? fallbackNowMs : parsed,
    busy: false,
    error: '',
    invalidated: false,
  };
}

export function completeOpsRefreshFailure(
  prev: OpsRefreshState,
  err: unknown,
  nowMs: number = Date.now(),
): OpsRefreshState {
  const message =
    err instanceof Error && err.message.trim()
      ? err.message.trim()
      : 'Không tải lại được quan sát vận hành.';
  return {
    ...prev,
    clientNowMs: nowMs,
    busy: false,
    error: message,
    invalidated: true,
  };
}

export function deriveViewFromRefreshState(state: OpsRefreshState, overrideNowMs?: number): OpsStatusSnapshot {
  return deriveClientOpsStatus(
    state.data,
    overrideNowMs ?? state.clientNowMs,
    state.error || null,
    state.invalidated,
  );
}

export async function executeOpsRefresh(
  fetcher: () => Promise<OpsStatusSnapshot>,
  update: (updater: (prev: OpsRefreshState) => OpsRefreshState) => void,
  now: () => number = () => Date.now(),
): Promise<void> {
  update(beginOpsRefresh);
  try {
    const fresh = await fetcher();
    update(prev => completeOpsRefreshSuccess(prev, fresh, now()));
  } catch (e) {
    update(prev => completeOpsRefreshFailure(prev, e, now()));
  }
}

function StatusTag({ status, label }: { status: EffectiveStatus; label: string }) {
  const tone =
    status === 'ok'
      ? 'teal'
      : status === 'error'
        ? 'danger'
        : status === 'warn'
          ? 'amber'
          : 'neutral';
  return <span className={`tag ${tone}`}>{label}</span>;
}

export function OpsStatusView({ initial, nowMs }: { initial: OpsStatusSnapshot; nowMs?: number }) {
  const [state, setState] = useState<OpsRefreshState>(() => createOpsRefreshState(initial, nowMs));
  const busyRef = useRef(false);

  useEffect(() => {
    if (nowMs !== undefined) return;
    setState(prev => ({ ...prev, clientNowMs: Date.now() }));
    const timer = window.setInterval(() => {
      setState(prev => ({ ...prev, clientNowMs: Date.now() }));
    }, 15_000);
    return () => window.clearInterval(timer);
  }, [nowMs]);

  async function refresh() {
    if (busyRef.current) return;
    busyRef.current = true;
    try {
      await executeOpsRefresh(
        () => api<OpsStatusSnapshot>('/api/ops/status', undefined, 'GET', { timeoutMs: OPS_REFRESH_TIMEOUT_MS }),
        setState,
      );
    } finally {
      busyRef.current = false;
    }
  }

  const view = deriveViewFromRefreshState(state, nowMs);

  const bannerClass =
    view.overallStatus === 'ok'
      ? 'notice success'
      : view.overallStatus === 'error'
        ? 'notice error'
        : 'notice warning';

  return (
    <main className="team-page ops-page">
      <div className="ops-head">
        <div>
          <a href="/">← Không gian LibeTech</a>
          <div className="eyebrow" style={{ marginTop: 12 }}>VẬN HÀNH › TRẠNG THÁI</div>
          <h1>Trạng thái vận hành</h1>
          <p className="muted">
            Đọc trực tiếp từ bảng <code>ops.observations</code> (vai ghi chỉ-ghi-một-bảng). Số quá ngưỡng {Math.round(view.thresholds.observationMaxAgeSeconds / 60)} phút luôn hiện «chưa đo», không bao giờ hiện xanh.
          </p>
        </div>
        <button className="secondary" onClick={refresh} disabled={state.busy}>
          <RefreshCw size={15} className={state.busy ? 'spin' : ''} />
          {state.busy ? 'Đang tải…' : 'Tải lại quan sát'}
        </button>
      </div>

      {state.error && (
        <div className="notice error" role="alert">
          <ShieldAlert size={18} />
          <span>{state.error}</span>
        </div>
      )}

      <div className={bannerClass} role="status" data-overall-status={view.overallStatus} data-is-green={String(view.isGreen)}>
        {view.overallStatus === 'ok' ? (
          <CheckCircle2 size={20} />
        ) : view.overallStatus === 'error' ? (
          <ShieldAlert size={20} />
        ) : (
          <AlertTriangle size={20} />
        )}
        <div>
          <strong>{view.overallLabel}</strong>
          <div className="ops-meta">Đánh giá lúc {vnTime(view.evaluatedAt)} (giờ Việt Nam)</div>
          {view.alerts.length > 0 && (
            <ul className="ops-alerts">
              {view.alerts.map((msg, i) => (
                <li key={i}>{msg}</li>
              ))}
            </ul>
          )}
        </div>
      </div>

      <section className="ops-grid">
        {/* 1. Gateway */}
        <article className="panel ops-card">
          <div className="ops-card-head">
            <h2><Activity size={16} /> Gateway Hermes</h2>
            <StatusTag status={view.gateway.effectiveStatus} label={view.gateway.label} />
          </div>
          <dl>
            <div><dt>Tiến trình</dt><dd>{view.gateway.stale || view.gateway.missing ? 'chưa đo' : view.gateway.processActive === true ? 'Đang chạy' : view.gateway.processActive === false ? 'Đã dừng' : 'chưa đo'} ({view.gateway.unitState ?? '—'})</dd></div>
            <div><dt>Hồ sơ kết nối</dt><dd>{view.gateway.stale || view.gateway.missing || view.gateway.connectedProfiles === null ? 'chưa đo' : `${view.gateway.connectedProfiles}/${view.gateway.expectedProfiles ?? '?'}`}</dd></div>
            {!view.gateway.stale && !view.gateway.missing && view.gateway.gateways && view.gateway.gateways.length > 0 && (
              <div><dt>Tóm tắt gateway</dt><dd>{`${view.gateway.gateways.map(g => { const denom = g.expectedProfiles ?? g.configuredProfiles; return `${g.label} ${g.connectedProfiles !== null && denom !== null ? `${g.connectedProfiles}/${denom}` : 'chưa đo'}`; }).join(' · ')} · tổng ${view.gateway.connectedProfiles !== null ? `${view.gateway.connectedProfiles}/${view.gateway.expectedProfiles ?? '?'}` : 'chưa đo'}`}</dd></div>
            )}
            <div><dt>Nguồn đo</dt><dd><code>{view.gateway.measurementSource ?? 'chưa đo'}</code></dd></div>
            <div><dt>Lần quan sát</dt><dd>{vnTime(view.gateway.observedAt)} · {ageText(view.gateway.ageSeconds)}</dd></div>
          </dl>
        </article>

        {/* 2. Outbox */}
        <article className="panel ops-card">
          <div className="ops-card-head">
            <h2><Clock3 size={16} /> Outbox Telegram</h2>
            <StatusTag status={view.outbox.effectiveStatus} label={view.outbox.label} />
          </div>
          <dl>
            <div><dt>Timer / Unit</dt><dd>{view.outbox.stale || view.outbox.missing ? 'chưa đo' : view.outbox.timerEnabled ? 'Đang bật' : view.outbox.timerEnabled === false ? 'Đang tắt' : 'chưa đo'} ({view.outbox.unitState ?? '—'})</dd></div>
            <div><dt>Lần chạy gần nhất</dt><dd>{view.outbox.stale || view.outbox.missing ? 'chưa đo' : vnTime(view.outbox.lastRunAt)}</dd></div>
            <div><dt>Mã thoát / Thư lỗi</dt><dd>{view.outbox.stale || view.outbox.missing ? 'chưa đo' : `exit=${view.outbox.lastExitCode === null ? 'chưa đo' : view.outbox.lastExitCode} · dead=${view.outbox.deadCount === null ? 'chưa đo' : view.outbox.deadCount} · uncertain=${view.outbox.uncertainCount === null ? 'chưa đo' : view.outbox.uncertainCount}`}</dd></div>
            <div><dt>Lần quan sát</dt><dd>{vnTime(view.outbox.observedAt)} · {ageText(view.outbox.ageSeconds)}</dd></div>
          </dl>
        </article>

        {/* 3. Reminders */}
        <article className="panel ops-card">
          <div className="ops-card-head">
            <h2><Clock3 size={16} /> Lịch nhắc (031)</h2>
            <StatusTag status={view.reminders.effectiveStatus} label={view.reminders.label} />
          </div>
          <dl>
            <div><dt>Trạng thái timer</dt><dd>{view.reminders.stale || view.reminders.missing ? 'chưa đo' : view.reminders.effectiveStatus === 'disabled' ? 'Đang tắt (đúng cấu hình)' : view.reminders.timerEnabled === true ? 'Đang bật' : view.reminders.timerEnabled === false ? 'Đang tắt' : 'chưa cài / chưa đo'}</dd></div>
            <div><dt>Lần chạy gần nhất</dt><dd>{view.reminders.stale || view.reminders.missing ? 'chưa đo' : view.reminders.lastRunAt ? vnTime(view.reminders.lastRunAt) : 'Chưa chạy'}</dd></div>
            <div><dt>Đích đang bật</dt><dd>{view.reminders.stale || view.reminders.missing || view.reminders.enabledTargets === null ? 'chưa đo' : String(view.reminders.enabledTargets)}</dd></div>
            <div><dt>Lần quan sát</dt><dd>{vnTime(view.reminders.observedAt)} · {ageText(view.reminders.ageSeconds)}</dd></div>
          </dl>
        </article>

        {/* 4. Backup */}
        <article className="panel ops-card">
          <div className="ops-card-head">
            <h2><Database size={16} /> Sao lưu gần nhất</h2>
            <StatusTag status={view.backup.effectiveStatus} label={view.backup.label} />
          </div>
          <dl>
            <div><dt>Bản sao ngoài máy</dt><dd>
              {view.backup.stale || view.backup.missing ? 'Chưa đo' : <>
                <StatusTag status={view.backup.offhost?.status ?? 'disabled'} label={view.backup.offhost?.label ?? 'Chưa bật'} />
                {view.backup.offhost?.dumpAt && <> · Bản gốc {vnTime(view.backup.offhost.dumpAt)}</>}
                {view.backup.offhost?.drillAt && <> · Diễn tập {vnTime(view.backup.offhost.drillAt)}</>}
              </>}
            </dd></div>
            <div><dt>Thời điểm sao lưu</dt><dd>{view.backup.stale || view.backup.missing ? 'chưa đo' : vnTime(view.backup.lastBackupAt)}</dd></div>
            <div><dt>Tên tệp</dt><dd><code>{view.backup.stale || view.backup.missing ? 'chưa đo' : (view.backup.archiveName ?? 'chưa đo')}</code></dd></div>
            <div><dt>SHA-256</dt><dd><code className="doc-wrap">{view.backup.stale || view.backup.missing ? 'chưa đo' : (view.backup.archiveSha256 ?? 'chưa có SHA')}</code></dd></div>
            <div><dt>Kích thước / Phục hồi thử</dt><dd>{view.backup.stale || view.backup.missing ? 'chưa đo' : `${sizeText(view.backup.sizeBytes)} · ${view.backup.shaVerified === true ? (view.backup.restoreVerified === true ? `Đã khớp SHA · Diễn tập (${view.backup.matchedTables ?? '?'} bảng)` : view.backup.restoreVerified === false ? 'Đã khớp SHA · Diễn tập lỗi' : 'Đã khớp SHA nội dung') : view.backup.shaVerified === false ? 'Lệch hoặc thiếu SHA' : 'Chưa tự băm xác minh (vượt trần / chưa đo)'}`}</dd></div>
            {!view.backup.stale && !view.backup.missing && view.backup.restoreReceiptShaMismatch ? (
              <div>
                <dt>Phục hồi thử</dt>
                <dd>Phục hồi thử: biên nhận lệch SHA</dd>
              </div>
            ) : !view.backup.stale && !view.backup.missing && (view.backup.restoreReceiptArchiveName || view.backup.restoreReceiptStale) && (view.backup.restoreReceiptMatchesLatest === false || view.backup.restoreReceiptStale || (Boolean(view.backup.restoreReceiptArchiveName) && view.backup.restoreReceiptArchiveName !== view.backup.archiveName)) && (
              <div>
                <dt>Phục hồi thử gần nhất</dt>
                <dd>
                  <code>{view.backup.restoreReceiptArchiveName ?? view.backup.archiveName ?? 'chưa rõ'}</code>
                  {' · '}
                  {vnTime(view.backup.restoreVerifiedAt)}
                  {' · '}
                  {(view.backup.restoreReceiptPassed ?? view.backup.restoreVerified) === true
                    ? 'đạt'
                    : (view.backup.restoreReceiptPassed ?? view.backup.restoreVerified) === false
                      ? 'lỗi'
                      : 'chưa rõ'}
                  {view.backup.restoreReceiptStale ? ' · quá 8 ngày' : ''}
                </dd>
              </div>
            )}
            <div><dt>Lần quan sát</dt><dd>{vnTime(view.backup.observedAt)} · {ageText(view.backup.ageSeconds)}</dd></div>
          </dl>
        </article>
      </section>

      {/* 5. Plugin runtime versions per profile */}
      <section className="panel ops-section">
        <div className="panel-heading">
          <div>
            <div className="eyebrow">CHỐNG LẶP SỰ CỐ 27–28/11</div>
            <h2>Phiên bản plugin ĐANG NẠP theo hồ sơ</h2>
          </div>
          <StatusTag status={view.plugins.effectiveStatus} label={view.plugins.label} />
        </div>
        <p className="muted ops-note">
          Chỉ tính xanh khi có bằng chứng runtime của bản đang nạp khớp bản kỳ vọng và còn trong ngưỡng làm mới. Tệp trên đĩa khớp SHA hoặc <code>/api/health</code> không đủ để kết luận xanh.
        </p>
        {view.plugins.profiles.length === 0 ? (
          <div className="empty"><p>Chưa có quan sát plugin đang nạp — trạng thái: <strong>chưa đo</strong>.</p></div>
        ) : (
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  <th>Hồ sơ</th>
                  <th>Plugin</th>
                  <th>Đang nạp (runtime)</th>
                  <th>Kỳ vọng</th>
                  <th>Trên đĩa</th>
                  <th>Cách đo</th>
                  <th>Trạng thái</th>
                  <th>Quan sát lúc</th>
                </tr>
              </thead>
              <tbody>
                {view.plugins.profiles.map(p => (
                  <tr key={p.targetKey}>
                    <td><strong>{p.profile}</strong></td>
                    <td><code>{p.pluginName}</code></td>
                    <td><code>{p.stale || p.missing ? 'chưa đo' : (p.loadedVersion ?? 'chưa đo')}</code></td>
                    <td><code>{p.expectedVersion ?? '—'}</code></td>
                    <td><code>{p.diskVersion ?? '—'}</code></td>
                    <td><code>{p.verificationMethod ?? 'none'}</code></td>
                    <td><StatusTag status={p.effectiveStatus} label={p.label} /></td>
                    <td>{vnTime(p.observedAt)}<small className="cell-note">{ageText(p.ageSeconds)}</small></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* Self-reported web config (explicitly separated from observed runtime state) */}
      {view.selfReportedWebConfig && (
        <section className="panel ops-section">
          <div className="panel-heading">
            <div>
              <div className="eyebrow">TỰ KHAI BÁO CẤU HÌNH WEB (/api/health)</div>
              <h2>Cấu hình tiến trình web hiện tại</h2>
            </div>
            <span className="tag neutral"><ShieldCheck size={12} style={{ marginRight: 4 }} />Không phải bằng chứng runtime</span>
          </div>
          <dl>
            <div><dt>Phiên bản web</dt><dd><code>{view.selfReportedWebConfig.version}</code></dd></div>
            <div><dt>Lưu trữ</dt><dd><code>{view.selfReportedWebConfig.storage}</code></dd></div>
            <div><dt>Cầu nối đọc/duyệt (bot)</dt><dd><code>{view.selfReportedWebConfig.integrations.bot}</code></dd></div>
            <div><dt>Luồng ghi cầu nối (intake/outbox)</dt><dd><code>{view.selfReportedWebConfig.integrations.botWriteFlow}</code></dd></div>
            <div><dt>Lịch nhắc</dt><dd><code>{view.selfReportedWebConfig.integrations.reminders}</code></dd></div>
          </dl>
        </section>
      )}
    </main>
  );
}
