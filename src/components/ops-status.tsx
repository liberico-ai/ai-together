'use client';
import { useState } from 'react';
import { Activity, AlertTriangle, CheckCircle2, Clock3, Database, RefreshCw, ShieldAlert, ShieldCheck } from 'lucide-react';
import type { EffectiveStatus, OpsStatusSnapshot } from '../server/ops-status';
import { api } from './api';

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

export function OpsStatusView({ initial }: { initial: OpsStatusSnapshot }) {
  const [data, setData] = useState<OpsStatusSnapshot>(initial);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  async function refresh() {
    setBusy(true);
    setError('');
    try {
      setData(await api<OpsStatusSnapshot>('/api/ops/status'));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const bannerClass =
    data.overallStatus === 'ok'
      ? 'notice success'
      : data.overallStatus === 'error'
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
            Đọc trực tiếp từ bảng <code>ops.observations</code> (vai ghi chỉ-ghi-một-bảng). Số quá ngưỡng {Math.round(data.thresholds.observationMaxAgeSeconds / 60)} phút luôn hiện «chưa đo», không bao giờ hiện xanh.
          </p>
        </div>
        <button className="secondary" onClick={refresh} disabled={busy}>
          <RefreshCw size={15} className={busy ? 'spin' : ''} />
          {busy ? 'Đang tải…' : 'Tải lại quan sát'}
        </button>
      </div>

      {error && (
        <div className="notice error" role="alert">
          <ShieldAlert size={18} />
          <span>{error}</span>
        </div>
      )}

      <div className={bannerClass} role="status" data-overall-status={data.overallStatus} data-is-green={String(data.isGreen)}>
        {data.overallStatus === 'ok' ? (
          <CheckCircle2 size={20} />
        ) : data.overallStatus === 'error' ? (
          <ShieldAlert size={20} />
        ) : (
          <AlertTriangle size={20} />
        )}
        <div>
          <strong>{data.overallLabel}</strong>
          <div className="ops-meta">Đánh giá lúc {vnTime(data.evaluatedAt)} (giờ Việt Nam)</div>
          {data.alerts.length > 0 && (
            <ul className="ops-alerts">
              {data.alerts.map((msg, i) => (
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
            <StatusTag status={data.gateway.effectiveStatus} label={data.gateway.label} />
          </div>
          <dl>
            <div><dt>Tiến trình</dt><dd>{data.gateway.stale || data.gateway.missing ? 'chưa đo' : data.gateway.processActive === true ? 'Đang chạy' : data.gateway.processActive === false ? 'Đã dừng' : 'chưa đo'} ({data.gateway.unitState ?? '—'})</dd></div>
            <div><dt>Hồ sơ kết nối</dt><dd>{data.gateway.stale || data.gateway.missing || data.gateway.connectedProfiles === null ? 'chưa đo' : `${data.gateway.connectedProfiles}/${data.gateway.expectedProfiles ?? '?'}`}</dd></div>
            <div><dt>Nguồn đo</dt><dd><code>{data.gateway.measurementSource ?? 'chưa đo'}</code></dd></div>
            <div><dt>Lần quan sát</dt><dd>{vnTime(data.gateway.observedAt)} · {ageText(data.gateway.ageSeconds)}</dd></div>
          </dl>
        </article>

        {/* 2. Outbox */}
        <article className="panel ops-card">
          <div className="ops-card-head">
            <h2><Clock3 size={16} /> Outbox Telegram</h2>
            <StatusTag status={data.outbox.effectiveStatus} label={data.outbox.label} />
          </div>
          <dl>
            <div><dt>Timer / Unit</dt><dd>{data.outbox.stale || data.outbox.missing ? 'chưa đo' : data.outbox.timerEnabled ? 'Đang bật' : data.outbox.timerEnabled === false ? 'Đang tắt' : 'chưa đo'} ({data.outbox.unitState ?? '—'})</dd></div>
            <div><dt>Lần chạy gần nhất</dt><dd>{data.outbox.stale || data.outbox.missing ? 'chưa đo' : vnTime(data.outbox.lastRunAt)}</dd></div>
            <div><dt>Mã thoát</dt><dd>{data.outbox.stale || data.outbox.missing || data.outbox.lastExitCode === null ? 'chưa đo' : String(data.outbox.lastExitCode)}</dd></div>
            <div><dt>Lần quan sát</dt><dd>{vnTime(data.outbox.observedAt)} · {ageText(data.outbox.ageSeconds)}</dd></div>
          </dl>
        </article>

        {/* 3. Reminders */}
        <article className="panel ops-card">
          <div className="ops-card-head">
            <h2><Clock3 size={16} /> Lịch nhắc (031)</h2>
            <StatusTag status={data.reminders.effectiveStatus} label={data.reminders.label} />
          </div>
          <dl>
            <div><dt>Trạng thái timer</dt><dd>{data.reminders.stale || data.reminders.missing ? 'chưa đo' : data.reminders.timerEnabled === false ? 'Đang tắt (chủ đích)' : data.reminders.timerEnabled ? 'Đang bật' : 'chưa đo'}</dd></div>
            <div><dt>Lần chạy gần nhất</dt><dd>{data.reminders.stale || data.reminders.missing ? 'chưa đo' : data.reminders.lastRunAt ? vnTime(data.reminders.lastRunAt) : 'Chưa chạy'}</dd></div>
            <div><dt>Đích đang bật</dt><dd>{data.reminders.stale || data.reminders.missing || data.reminders.enabledTargets === null ? 'chưa đo' : String(data.reminders.enabledTargets)}</dd></div>
            <div><dt>Lần quan sát</dt><dd>{vnTime(data.reminders.observedAt)} · {ageText(data.reminders.ageSeconds)}</dd></div>
          </dl>
        </article>

        {/* 4. Backup */}
        <article className="panel ops-card">
          <div className="ops-card-head">
            <h2><Database size={16} /> Sao lưu gần nhất</h2>
            <StatusTag status={data.backup.effectiveStatus} label={data.backup.label} />
          </div>
          <dl>
            <div><dt>Thời điểm sao lưu</dt><dd>{data.backup.stale || data.backup.missing ? 'chưa đo' : vnTime(data.backup.lastBackupAt)}</dd></div>
            <div><dt>Tên tệp</dt><dd><code>{data.backup.stale || data.backup.missing ? 'chưa đo' : (data.backup.archiveName ?? 'chưa đo')}</code></dd></div>
            <div><dt>SHA-256</dt><dd><code className="doc-wrap">{data.backup.stale || data.backup.missing ? 'chưa đo' : (data.backup.archiveSha256 ?? 'chưa có SHA')}</code></dd></div>
            <div><dt>Kích thước / Phục hồi thử</dt><dd>{data.backup.stale || data.backup.missing ? 'chưa đo' : `${sizeText(data.backup.sizeBytes)} · ${data.backup.restoreVerified === true ? `Đã diễn tập (${data.backup.matchedTables ?? '?'} bảng)` : data.backup.restoreVerified === false ? 'Diễn tập lỗi' : 'Chưa có biên nhận'}`}</dd></div>
            <div><dt>Lần quan sát</dt><dd>{vnTime(data.backup.observedAt)} · {ageText(data.backup.ageSeconds)}</dd></div>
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
          <StatusTag status={data.plugins.effectiveStatus} label={data.plugins.label} />
        </div>
        <p className="muted ops-note">
          Chỉ tính xanh khi có bằng chứng runtime của bản đang nạp khớp bản kỳ vọng và còn trong ngưỡng làm mới. Tệp trên đĩa khớp SHA hoặc <code>/api/health</code> không đủ để kết luận xanh.
        </p>
        {data.plugins.profiles.length === 0 ? (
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
                {data.plugins.profiles.map(p => (
                  <tr key={p.targetKey}>
                    <td><strong>{p.profile}</strong></td>
                    <td><code>{p.pluginName}</code></td>
                    <td><code>{p.stale ? 'chưa đo' : (p.loadedVersion ?? 'chưa đo')}</code></td>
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
      {data.selfReportedWebConfig && (
        <section className="panel ops-section">
          <div className="panel-heading">
            <div>
              <div className="eyebrow">TỰ KHAI BÁO CẤU HÌNH WEB (/api/health)</div>
              <h2>Cấu hình tiến trình web hiện tại</h2>
            </div>
            <span className="tag neutral"><ShieldCheck size={12} style={{ marginRight: 4 }} />Không phải bằng chứng runtime</span>
          </div>
          <dl>
            <div><dt>Phiên bản web</dt><dd><code>{data.selfReportedWebConfig.version}</code></dd></div>
            <div><dt>Lưu trữ</dt><dd><code>{data.selfReportedWebConfig.storage}</code></dd></div>
            <div><dt>Cầu nối đọc/duyệt (bot)</dt><dd><code>{data.selfReportedWebConfig.integrations.bot}</code></dd></div>
            <div><dt>Luồng ghi cầu nối (intake/outbox)</dt><dd><code>{data.selfReportedWebConfig.integrations.botWriteFlow}</code></dd></div>
            <div><dt>Lịch nhắc</dt><dd><code>{data.selfReportedWebConfig.integrations.reminders}</code></dd></div>
          </dl>
        </section>
      )}
    </main>
  );
}
