import { describe, it, expect, vi, afterEach } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import { Fragment, isValidElement, type ReactElement, type ReactNode } from 'react';
import { statusLabel, variantOf, inboxState, commandErrorMessage, initialDraft, templateLabel, formatTime, reloadInbox, loadDetail, CONFLICT_COPY, NOT_MANAGER_COPY, HIDDEN_COPY, POINTER_ONLY_COPY, type CardDraft } from '../src/components/inbox-view';
import { Inbox, InboxBody, IntakeCard, CardView, CardDetailView, SourceList, FailureList, GatewayHash } from '../src/components/inbox';
import { api, ApiError } from '../src/components/api';
import { ApprovalItem } from '../src/components/approvals';
import { PoolItemContent, PoolItemView, PoolList, POOL_NOTE } from '../src/components/inbox-pool';
import { WorkRequests } from '../src/components/work-requests';
import type { PoolCard } from '../src/server/intake-pool';
import { AccessActions, expandsAccess } from '../src/components/team-accounts';
import type { CandidateCard, IntakeStatus, SourceAvailabilityRow, FailureRow } from '../src/server/inbox';

// Every id, chat id and text below is synthetic.
const status = (over: Partial<IntakeStatus> = {}): IntakeStatus => ({ receivedAt: '2026-11-13T01:00:00.000Z', persistedAt: '2026-11-13T01:00:01.000Z', projectedAt: null, deliveredAt: null, acknowledgedAt: null, outboxState: null, ...over });
const pid = '22222222-2222-4222-8222-222222222222';
const card = (over: Partial<CandidateCard> = {}): CandidateCard => ({ candidateId: '11111111-1111-4111-8111-111111111111', ref: 'IN-1111', projectId: pid,
  projectLabel: 'Dự án Thử', sourceRef: 'telegram:-1000000000001:42', receivedAt: '2026-11-13T01:00:00.000Z', classification: null, state: 'new', missingFields: [], duplicateCandidates: [],
  contentMode: 'excerpt', excerpt: 'Cổng thanh toán lỗi từ 9 giờ', forwarded: false, attachments: [], ticketRef: null, status: status(), version: 1,
  trail: { label: 'Đã nhận — chưa thấy yêu cầu hay việc nào trong phạm vi của bạn', waitingOn: 'điều phối dự án', steps: [] }, links: [], ...over });
// Only the (state, classification) pairs InboxService produces: ingest → new/null; need_info → needs_info/null (classification
// unchanged); confirm → confirmed/type; dismiss and mark_duplicate from an open card keep null; reopen → new/null.
const fresh = (over: Partial<CandidateCard> = {}) => card(over);
const asked = (missingFields: string[], over: Partial<CandidateCard> = {}) => card({ state: 'needs_info', missingFields, version: 2, ...over });
const confirmed = (classification: 'incident' | 'request' | 'document') => card({ state: 'confirmed', classification, version: 2 });
const reachable = (c: CandidateCard) => (c.state === 'confirmed') === (c.classification !== null);
const noop = async () => {};
const render = (c: CandidateCard, canAct = true) => renderToStaticMarkup(<IntakeCard card={c} canAct={canAct} onCommand={noop} />);
const body = (state: Parameters<typeof InboxBody>[0]['state']) => renderToStaticMarkup(
  <InboxBody state={state} items={[]} total={0} error="Lỗi mạng" projectLabel="Dự án Bí Mật" canAct onRetry={noop as never} onCommand={noop} />);

// Drives the hook-free card body like a browser would: render, find a control, call its handler, render again.
type Host = { type: string; props: Record<string, unknown> & { children?: ReactNode } };
function hosts(node: ReactNode, out: Host[] = []): Host[] {
  if (node == null || typeof node === 'boolean' || typeof node === 'string' || typeof node === 'number') return out;
  if (Array.isArray(node)) { for (const n of node) hosts(n, out); return out; }
  if (!isValidElement(node)) return out;
  const el = node as ReactElement<Host['props']>;
  if (typeof el.type === 'string') { out.push({ type: el.type, props: el.props }); hosts(el.props.children, out); }
  else if (el.type === Fragment) hosts(el.props.children, out);
  else if (typeof el.type === 'function') {
    // a component with hooks (CardDetail) cannot run outside React; it holds no card action, so it is skipped
    let rendered: ReactNode;
    try { rendered = (el.type as (p: unknown) => ReactNode)(el.props); } catch { return out; }
    hosts(rendered, out);
  }
  return out;
}
const textOf = (n: ReactNode): string => n == null || typeof n === 'boolean' ? '' : typeof n === 'string' || typeof n === 'number' ? String(n)
  : Array.isArray(n) ? n.map(textOf).join('') : isValidElement(n) ? textOf((n.props as { children?: ReactNode }).children) : '';
function drive(c: CandidateCard, canAct = true) {
  let draft: CardDraft = initialDraft(c);
  const sent: Record<string, unknown>[] = [], errors: string[] = [];
  const view = () => <CardView card={c} canAct={canAct} draft={draft} busy={false} error=""
    onDraft={p => { draft = { ...draft, ...p }; }} onSubmit={cmd => { sent.push(cmd); }} onInvalid={m => { errors.push(m); }} />;
  const all = () => hosts(view());
  const buttons = () => all().filter(h => h.type === 'button').map(h => textOf(h.props.children));
  const control = (name: string) => all().find(h => h.props.name === name);
  return {
    html: () => renderToStaticMarkup(view()), buttons, sent, errors, draft: () => draft,
    fields: () => all().filter(h => ['textarea', 'input', 'select'].includes(h.type)).map(h => h.props.name),
    value: (name: string) => control(name)?.props.value,
    click: (label: string) => {
      const b = all().find(h => h.type === 'button' && textOf(h.props.children) === label);
      if (!b) throw new Error(`no button «${label}»; have ${JSON.stringify(buttons())}`);
      (b.props.onClick as () => void)();
    },
    type: (name: string, value: string) => {
      const f = control(name);
      if (!f) throw new Error('no field ' + name);
      (f.props.onChange as (e: unknown) => void)({ target: { value }, currentTarget: { value } });
    },
  };
}

describe('inbox UI', () => {
  it('renders the four states: empty, error, loading and denied, with different wording for empty and denied', () => {
    expect(body('loading')).toContain('aria-busy="true"');
    expect(body('loading')).not.toContain('>0<');
    expect(body('empty')).toContain('Chưa có tin nào được tiếp nhận cho dự án này');
    expect(body('error')).toContain('role="alert"');
    expect(body('error')).toContain('Thử lại');
    expect(body('denied')).toContain('Anh/chị chưa có quyền xem Inbox của dự án này');
    expect(body('denied')).not.toContain('Dự án Bí Mật');
    expect(body('empty')).not.toContain('chưa có quyền');
    expect(body('denied')).not.toContain('Chưa có tin nào được tiếp nhận');
    expect(inboxState({ loading: true, error: 'x', denied: true, count: 0 })).toBe('loading');
    expect(inboxState({ loading: false, error: 'x', denied: true, count: 0 })).toBe('denied');
    expect(inboxState({ loading: false, error: 'x', denied: false, count: 0 })).toBe('error');
    expect(inboxState({ loading: false, error: null, denied: false, count: 0 })).toBe('empty');
    expect(inboxState({ loading: false, error: null, denied: false, count: 3 })).toBe('ready');
  });

  it('fixtures use only card states the server produces', () => {
    for (const c of [fresh(), asked(['Mã đơn']), confirmed('incident'), confirmed('request'), confirmed('document'), card({ state: 'dismissed', version: 2 }), card({ state: 'duplicate', version: 2 })])
      expect(reachable(c), c.state + '/' + c.classification).toBe(true);
    expect(variantOf(fresh())).toBe('unclassified');
    expect(variantOf(confirmed('document'))).toBe('document');
  });

  it('a new card offers the three human choices first; picking a type writes nothing and only then shows its inputs', () => {
    const d = drive(fresh());
    expect(d.buttons()).toEqual(expect.arrayContaining(['Sự cố', 'Yêu cầu', 'Tài liệu']));
    expect(d.html()).toContain('Chưa phân loại');
    expect(d.html()).not.toMatch(/gợi ý|đề xuất loại|tự động/i);
    for (const b of ['Xác nhận sự cố', 'Xác nhận tài liệu', 'Bổ sung thông tin', 'Xác nhận đủ thông tin', 'Xác nhận yêu cầu']) expect(d.buttons()).not.toContain(b);
    expect(d.fields()).not.toContain('note');
    expect(d.fields()).not.toContain('missing');
    d.click('Sự cố');
    expect(d.sent).toEqual([]);
    expect(d.html()).toContain('Ảnh hưởng / khôi phục');
    expect(d.fields()).toContain('note');
    expect(d.buttons()).toContain('Xác nhận sự cố');
    expect(d.buttons()).not.toContain('Sự cố');
    d.click('Đổi loại');
    expect(d.sent).toEqual([]);
    expect(d.buttons()).toEqual(expect.arrayContaining(['Sự cố', 'Yêu cầu', 'Tài liệu']));
    expect(d.fields()).not.toContain('note');
  });

  it('incident: the optional impact/recovery note goes with confirm', () => {
    const d = drive(fresh());
    d.click('Sự cố');
    d.type('note', '  Mất kết nối 15 phút; đã khởi động lại cổng  ');
    d.click('Xác nhận sự cố');
    expect(d.sent).toEqual([{ expectedVersion: 1, kind: 'confirm', classification: 'incident', note: 'Mất kết nối 15 phút; đã khởi động lại cổng' }]);
    const plain = drive(fresh());
    plain.click('Sự cố');
    plain.click('Xác nhận sự cố');
    expect(plain.sent).toEqual([{ expectedVersion: 1, kind: 'confirm', classification: 'incident' }]);
  });

  it('request: missing fields go to need_info, and «Xác nhận đủ thông tin» confirms the request', () => {
    const d = drive(fresh());
    d.click('Yêu cầu');
    expect(d.html()).toContain('Cần làm rõ');
    expect(d.fields()).toContain('missing');
    d.click('Bổ sung thông tin');
    expect(d.sent).toEqual([]);
    expect(d.errors).toEqual(['Nhập ít nhất một thông tin còn thiếu, mỗi dòng một mục.']);
    d.type('missing', 'Môi trường\n\n  Mã đơn  ');
    d.click('Bổ sung thông tin');
    expect(d.sent).toEqual([{ expectedVersion: 1, kind: 'need_info', missingFields: ['Môi trường', 'Mã đơn'] }]);
    const ok = drive(fresh());
    ok.click('Yêu cầu');
    ok.click('Xác nhận đủ thông tin');
    expect(ok.sent).toEqual([{ expectedVersion: 1, kind: 'confirm', classification: 'request' }]);
    // the server takes 1..10 fields of at most 100 characters: the screen says so instead of sending
    const many = drive(fresh());
    many.click('Yêu cầu');
    many.type('missing', Array.from({ length: 11 }, (_, i) => 'Mục ' + i).join('\n'));
    many.click('Bổ sung thông tin');
    many.type('missing', 'x'.repeat(101));
    many.click('Bổ sung thông tin');
    expect(many.sent).toEqual([]);
    expect(many.errors).toEqual(['Tối đa 10 mục còn thiếu.', 'Mỗi mục còn thiếu tối đa 100 ký tự.']);
  });

  it('document: «Xác nhận tài liệu» confirms and the source registration link stays', () => {
    const d = drive(fresh());
    d.click('Tài liệu');
    expect(d.html()).toContain('Mở Tài liệu dự án để đăng ký nguồn');
    expect(d.html()).toContain('href="/documents?projectId=' + pid + '"');
    d.click('Xác nhận tài liệu');
    expect(d.sent).toEqual([{ expectedVersion: 1, kind: 'confirm', classification: 'document' }]);
  });

  it('a needs_info card always shows what was asked, whatever the type, and can be confirmed or asked again', () => {
    const fields = ['Môi trường', 'Mã đơn'];
    const d = drive(asked(fields));
    for (const step of [null, 'Sự cố', 'Đổi loại', 'Tài liệu', 'Đổi loại', 'Yêu cầu'] as const) {
      if (step) d.click(step);
      for (const f of fields) expect(d.html(), String(step)).toContain('>' + f + '<');
    }
    // asking again starts from the list already asked
    expect(d.value('missing')).toBe('Môi trường\nMã đơn');
    d.type('missing', 'Môi trường\nMã đơn\nẢnh chụp lỗi');
    d.click('Bổ sung thông tin');
    expect(d.sent).toEqual([{ expectedVersion: 2, kind: 'need_info', missingFields: ['Môi trường', 'Mã đơn', 'Ảnh chụp lỗi'] }]);
    const inc = drive(asked(fields));
    inc.click('Sự cố');
    inc.click('Xác nhận sự cố');
    expect(inc.sent).toEqual([{ expectedVersion: 2, kind: 'confirm', classification: 'incident' }]);
    // a reader without the manager role still sees what was asked
    const ro = renderToStaticMarkup(<IntakeCard card={asked(fields)} canAct={false} onCommand={noop} />);
    for (const f of fields) expect(ro).toContain('>' + f + '<');
    expect(ro).not.toContain('<button');
  });

  it('a confirmed card shows its type read-only and only offers reopen with a reason', () => {
    const inc = drive(confirmed('incident'));
    expect(inc.html()).toContain('Ảnh hưởng / khôi phục');
    expect(inc.html()).toContain('Xem chi tiết');
    expect(inc.fields()).not.toContain('note');
    expect(inc.buttons()).toEqual(['Mở lại']);
    inc.click('Mở lại');
    expect(inc.errors).toEqual(['Nhập căn cứ trước khi thực hiện thao tác này.']);
    inc.type('reason', ' xem lại ');
    inc.click('Mở lại');
    expect(inc.sent).toEqual([{ expectedVersion: 2, kind: 'reopen', reason: 'xem lại' }]);
    expect(drive(confirmed('document')).html()).toContain('href="/documents?projectId=' + pid + '"');
    const dup = drive(fresh({ duplicateCandidates: [{ candidateId: '33333333-3333-4333-8333-333333333333', ref: 'IN-3333', reason: 'Cùng mã đơn và cùng nhóm trong 10 phút' }] }));
    expect(dup.html()).toContain('IN-3333');
    expect(dup.html()).toContain('Cùng mã đơn và cùng nhóm trong 10 phút');
    dup.type('dupOf', '33333333-3333-4333-8333-333333333333');
    dup.type('reason', 'trùng tin trước');
    dup.click('Đánh dấu trùng');
    expect(dup.sent).toEqual([{ expectedVersion: 1, kind: 'mark_duplicate', duplicateOf: '33333333-3333-4333-8333-333333333333', reason: 'trùng tin trước' }]);
  });

  it('the project picker lists only permitted projects and the denied view leaks no name or count', () => {
    const picker = renderToStaticMarkup(<Inbox projects={[{ id: 'p1', name: 'Dự án Được Phép' }, { id: 'p2', name: 'Dự án Thứ Hai' }]} projectId={null} initial={null} sources={[]} failures={[]} denied={false} canAct={false} />);
    expect(picker).toContain('Dự án Được Phép');
    expect(picker).toContain('href="/inbox?projectId=p2"');
    expect(picker).not.toContain('Dự án Ngoài Quyền');
    const denied = renderToStaticMarkup(<Inbox projects={[{ id: 'p9', name: 'Dự án Ngoài Quyền' }]} projectId="p9" initial={{ items: [card({ projectLabel: 'Dự án Ngoài Quyền' })], total: 7 }}
      sources={[{ chatId: '-1000000000001', topicId: '', state: 'not-configured', coverageStart: null, coverageGaps: [], label: 'Chưa xác minh khả năng nhận tin' }]} failures={[]} denied canAct={false} />);
    expect(denied).toContain('Anh/chị chưa có quyền xem Inbox của dự án này');
    for (const leak of ['Dự án Ngoài Quyền', 'IN-1111', '>7<', '7 /', '-1000000000001', 'Cổng thanh toán']) expect(denied).not.toContain(leak);
  });

  it('a new group shows Chưa xác minh khả năng nhận tin and never Đã kết nối đầy đủ; the first receipt time is formatted, not raw ISO', () => {
    const rows: SourceAvailabilityRow[] = [{ chatId: '-1000000000001', topicId: '', state: 'not-configured', coverageStart: null, coverageGaps: [], label: 'Chưa xác minh khả năng nhận tin' },
      { chatId: '-1000000000002', topicId: '7', state: 'partially-received', coverageStart: '2026-11-13T01:00:00.000Z', coverageGaps: [{ from: '2026-11-13T02:00:00.000Z', to: '2026-11-13T03:00:00.000Z' }], label: 'Nhận từ mốc ghi đầu tiên; không có lịch sử trước mốc này' }];
    const m = renderToStaticMarkup(<SourceList sources={rows} />);
    expect(m).toContain('Chưa xác minh khả năng nhận tin');
    expect(m).toContain('Nhận từ ' + formatTime('2026-11-13T01:00:00.000Z') + '; không có lịch sử trước mốc này');
    expect(m).not.toMatch(/\d{4}-\d{2}-\d{2}T\d{2}:/);
    expect(m).not.toContain('Đã kết nối đầy đủ');
    expect(m).not.toContain('-1000000000001');
    expect(renderToStaticMarkup(<SourceList sources={[]} />)).toContain('Chưa có nhóm Telegram nào được đề xuất cho dự án này');
  });

  it('PM-07 a persisted but undelivered receipt reads Đã ghi, chưa gửi', () => {
    expect(statusLabel(status())).toBe('Đã ghi, chưa gửi');
    expect(statusLabel(status({ outboxState: 'pending' }))).toBe('Đã ghi, chưa gửi');
    expect(statusLabel(status({ outboxState: 'leased' }))).toBe('Đang gửi');
    expect(statusLabel(status({ outboxState: 'delivered', deliveredAt: '2026-11-13T01:05:00.000Z' }))).toBe('Đã gửi tới nhóm');
    expect(statusLabel(status({ outboxState: 'delivered', deliveredAt: '2026-11-13T01:05:00.000Z', acknowledgedAt: '2026-11-13T01:06:00.000Z' }))).toBe('Đã gửi tới nhóm · người nhận đã xác nhận');
    expect(statusLabel(status({ outboxState: 'uncertain' }))).toBe('Chưa rõ đã gửi hay chưa — đang đối soát');
    expect(statusLabel(status({ outboxState: 'dead' }))).toBe('Không gửi được');
    expect(statusLabel(status({ outboxState: 'abandoned' }))).toBe('Không gửi được');
    // six outbox states plus none: no label says Đã gửi without deliveredAt, even if the state or the acknowledgement claims otherwise
    for (const s of ['pending', 'leased', 'delivered', 'uncertain', 'dead', 'abandoned', null] as const) {
      const label = statusLabel(status({ outboxState: s, deliveredAt: null, acknowledgedAt: '2026-11-13T01:06:00.000Z' }));
      expect(label).not.toMatch(/Đã gửi/);
      expect(label).not.toContain('người nhận đã xác nhận');
    }
    const m = render(card({ status: status() }));
    expect(m).toContain('Đã ghi, chưa gửi');
    expect(m).toContain('Chưa chiếu');
    expect(m).not.toMatch(/Đã gửi/);
  });

  it('failure rows keep uncertain and dead apart, never say delivered, and name the message in Vietnamese with its card', () => {
    const row = (over: Partial<FailureRow>): FailureRow => ({ outboxId: 'a', state: 'uncertain', template: 'intake.received', candidateRef: null, lastErrorCode: null, ownerId: null, overdue: false, version: 1, ...over });
    const rows: FailureRow[] = [row({ outboxId: 'a', candidateRef: 'IN-AAAA1111' }),
      row({ outboxId: 'b', state: 'dead', template: 'intake.attachment_failed', candidateRef: 'IN-BBBB2222', lastErrorCode: 'FORBIDDEN', ownerId: 'u', overdue: true, version: 2 }),
      row({ outboxId: 'c', state: 'pending', template: 'intake.recovered', overdue: true }),
      row({ outboxId: 'd', state: 'leased', candidateRef: 'IN-DDDD4444', overdue: true })];
    const m = renderToStaticMarkup(<FailureList failures={rows} />);
    expect(m).toContain('Chưa rõ đã gửi hay chưa — đang đối soát');
    expect(m).toContain('Không gửi được');
    expect(m).toContain('Đã ghi, chưa gửi');
    expect(m).toContain('Đang gửi — quá hạn, chưa có biên nhận');
    expect(m).not.toMatch(/Đã gửi/);
    for (const label of ['Biên nhận đã nhận tin', 'Báo tệp lỗi', 'Biên nhận nhận bù', 'IN-AAAA1111', 'IN-BBBB2222', 'IN-DDDD4444', 'FORBIDDEN']) expect(m).toContain(label);
    expect(m).not.toContain('intake.');
    expect(templateLabel('account_approval.pending')).toBe('DM phiếu duyệt');
    expect(templateLabel('intake.unknown_kind')).toBe('intake.unknown_kind');
    expect(renderToStaticMarkup(<FailureList failures={[]} />)).toContain('Không có tin gửi nào cần xử lý');
  });

  it('pointer-only cards show no message text', () => {
    const m = render(card({ contentMode: 'pointer_only', excerpt: 'NỘI DUNG KHÔNG ĐƯỢC HIỆN', sourceRef: 'telegram:-1000000000001:99' }));
    expect(m).toContain('Chỉ giữ con trỏ và hash. Mở tin gốc trong Telegram');
    expect(m).toContain('telegram:-1000000000001:99');
    expect(m).not.toContain('NỘI DUNG KHÔNG ĐƯỢC HIỆN');
    const ex = render(card());
    expect(ex).toContain('Cổng thanh toán lỗi từ 9 giờ');
    expect(ex).not.toContain('Chỉ giữ con trỏ');
  });

  // OQ-30 decided 14/11/2026: text is shown only for 'excerpt'; 'hidden' (config tightened since) has its own copy, like pointer-only.
  it('OQ-30 hidden cards show the hidden copy and no text; text renders only for excerpt', () => {
    const m = render(card({ contentMode: 'hidden', excerpt: 'NỘI DUNG ĐANG ẨN', sourceRef: 'telegram:-1000000000001:77' }));
    expect(m).toContain(HIDDEN_COPY);
    expect(HIDDEN_COPY).toBe('Nội dung đang ẩn theo cấu hình hiện tại. Mở tin gốc trong Telegram');
    expect(m).toContain('telegram:-1000000000001:77');
    expect(m).not.toContain('NỘI DUNG ĐANG ẨN');
    expect(m).not.toContain(POINTER_ONLY_COPY);
    expect(render(card({ contentMode: 'pointer_only', excerpt: null }))).not.toContain(HIDDEN_COPY);
    expect(render(card())).not.toContain(HIDDEN_COPY);
  });

  it('OQ-30 the detail view shows text per revision only when that revision is excerpt', () => {
    const rev = (revisionNo: number, contentMode: 'excerpt' | 'hidden' | 'pointer_only', excerpt: string | null) =>
      ({ revisionNo, editedAt: null, contentMode, contentHash: contentMode === 'excerpt' ? 'c'.repeat(64) : null, excerpt, textTruncated: false, recordedAt: '2026-11-13T01:00:01.000Z' });
    const detail = { card: card({ contentMode: 'excerpt', excerpt: 'BẢN BA HIỆN' }), events: [], deliveries: [],
      revisions: [rev(3, 'excerpt', 'BẢN BA HIỆN'), rev(2, 'hidden', 'BẢN HAI KHÔNG HIỆN'), rev(1, 'pointer_only', 'BẢN MỘT KHÔNG HIỆN')] };
    const m = renderToStaticMarkup(<CardDetailView state={{ detail, error: '', loading: false }} onOpen={noop} onRetry={noop} />);
    expect(m).toContain('BẢN BA HIỆN');
    expect(m).not.toContain('BẢN HAI KHÔNG HIỆN');
    expect(m).not.toContain('BẢN MỘT KHÔNG HIỆN');
    expect(m).toContain(HIDDEN_COPY);
    expect(m).toContain(POINTER_ONLY_COPY);
  });

  it('gateway-declared hashes are never shown as verified', () => {
    const h = 'a'.repeat(64);
    const m = renderToStaticMarkup(<GatewayHash hash={h} />);
    expect(m).toContain(h);
    expect(m).toContain('do gateway khai');
    expect(m).not.toMatch(/đã kiểm|đã xác minh|verified|✓|✔/i);
    expect(m).toContain('doc-wrap');
    expect(renderToStaticMarkup(<GatewayHash hash={null} />)).toContain('Không có hash');
  });

  it('a viewer of the card without manager role sees no action button, with the reason', () => {
    for (const c of [fresh(), asked(['Mã đơn']), confirmed('incident')]) {
      const m = render(c, false);
      expect(m).not.toContain('<button');
      expect(m).toContain(NOT_MANAGER_COPY);
      expect(render(c, true)).toContain('<button');
      expect(render(c, true)).not.toContain(NOT_MANAGER_COPY);
    }
  });

  it('I-1 InboxBody needs no command handler for loading and read-only use', () => {
    const loading = renderToStaticMarkup(<InboxBody state="loading" items={[]} total={0} error={null} projectLabel="" canAct={false} />);
    expect(loading).toContain('aria-busy="true"');
    const ready = renderToStaticMarkup(<InboxBody state="ready" items={[fresh()]} total={1} error={null} projectLabel="Dự án Thử" canAct />);
    // without a handler nothing can be sent, so no action is offered even to a manager
    expect(ready).not.toContain('<button');
    expect(ready).toContain('IN-1111');
  });

  it('m-3 after a command the page, the sources and the failures are read again together', async () => {
    const asked: string[] = [];
    const src: SourceAvailabilityRow[] = [{ chatId: '-1000000000002', topicId: '', state: 'partially-received', coverageStart: '2026-11-13T01:00:00.000Z', coverageGaps: [], label: 'x' }];
    const get = async <T,>(path: string): Promise<T> => {
      asked.push(path);
      return (path.startsWith('/api/inbox/sources') ? src : path.startsWith('/api/inbox/failures') ? [] : { items: [fresh()], total: 1 }) as T;
    };
    const r = await reloadInbox(pid, get);
    expect([...asked].sort()).toEqual(['/api/inbox/failures?projectId=' + pid, '/api/inbox/sources?projectId=' + pid, '/api/inbox?projectId=' + pid].sort());
    expect(r).toEqual({ page: { items: [fresh()], total: 1 }, sources: src, failures: [] });
    const { readFile } = await import('node:fs/promises');
    const screen = await readFile('src/components/inbox.tsx', 'utf8');
    expect(screen).toMatch(/reloadInbox\(projectId/);
  });

  it('a stale version shows the conflict sentence and keeps the choice', () => {
    expect(CONFLICT_COPY).toBe('Mục này vừa được người khác cập nhật. Tải lại để xem bản mới.');
    // UI-6: only an error api() built from a server answer (ApiError) keeps its message; a bare Error is not the server speaking
    expect(commandErrorMessage(new ApiError('Tin đã thay đổi. [REVISION_CONFLICT]', 'REVISION_CONFLICT', 409))).toBe(CONFLICT_COPY);
    expect(commandErrorMessage(new ApiError('Lỗi khác [INVALID_INPUT]', 'INVALID_INPUT', 422))).toBe('Lỗi khác [INVALID_INPUT]');
    expect(commandErrorMessage(new Error('Lỗi khác [INVALID_INPUT]'))).toBe('Không kết nối được máy chủ. Kiểm tra mạng rồi thử lại.');
  });

  it('approvals show the ballot kind and current → proposed grants', () => {
    const base = { id: 'b1', name: 'Thành viên Thử', username: 'thu', reason: 'Cần mở rộng phạm vi', expires_at: '2026-11-20T00:00:00Z', project_interest: '' };
    const change = renderToStaticMarkup(<ApprovalItem busy={false} onVote={noop} item={{ ...base, kind: 'access_change',
      previous_grant_details: [{ name: 'Dự án A', role: 'viewer', reportPermissions: [] }],
      grant_details: [{ name: 'Dự án A', role: 'engineer', reportPermissions: ['people_read'] }, { name: 'Dự án B', role: 'manager', reportPermissions: [] }] }} />);
    expect(change).toContain('Phiếu đổi quyền');
    expect(change).not.toContain('Người đăng ký đề nghị');
    expect(change).toContain('Quyền hiện tại: Dự án A (Chỉ đọc)');
    expect(change).toContain('→');
    expect(change).toContain('Quyền đề nghị: Dự án A (Thực hiện, quyền báo cáo: Xem điểm nhân sự); Dự án B (Điều phối)');
    expect(change).not.toContain('people_read');
    expect(change).toContain('Thành viên Thử');
    const noPrev = renderToStaticMarkup(<ApprovalItem busy={false} onVote={noop} item={{ ...base, kind: 'access_change', previous_grant_details: [], grant_details: [{ name: 'Dự án B', role: 'manager', reportPermissions: [] }] }} />);
    expect(noPrev).toContain('Quyền hiện tại: chưa có quyền nào');
    const reg = renderToStaticMarkup(<ApprovalItem busy={false} onVote={noop} item={{ ...base, kind: 'registration', project_interest: 'Dự án A', previous_grant_details: null, grant_details: [{ name: 'Dự án A', role: 'viewer', reportPermissions: [] }] }} />);
    expect(reg).toContain('Phiếu đăng ký thành viên');
    expect(reg).toContain('Người đăng ký đề nghị: Dự án A');
    expect(reg).not.toContain('Quyền hiện tại');
  });

  it('one shared predicate decides whether a grant change widens access, for the team screen and the server', async () => {
    const { widensAccess } = await import('../src/server/access-grants');
    const { readFile } = await import('node:fs/promises');
    type G = { projectId: string; role: 'viewer' | 'engineer' | 'manager' | 'technical' | 'business'; reportPermissions: ('people_read' | 'quality_review' | 'report_approve')[] };
    const g = (projectId: string, role: G['role'], reportPermissions: G['reportPermissions'] = []): G => ({ projectId, role, reportPermissions });
    const table: [G[], G[], boolean][] = [
      [[g('a', 'viewer')], [g('a', 'engineer')], true],
      [[g('a', 'viewer')], [g('a', 'viewer'), g('b', 'viewer')], true],
      [[g('a', 'viewer')], [g('a', 'viewer', ['people_read'])], true],
      [[g('a', 'manager')], [g('a', 'technical')], true],
      [[g('a', 'viewer')], [], false],
      [[g('a', 'viewer')], [g('a', 'viewer')], false],
      [[g('a', 'manager')], [g('a', 'viewer')], false],
      [[g('a', 'engineer', ['people_read', 'quality_review'])], [g('a', 'engineer', ['quality_review'])], false],
      [[g('a', 'engineer'), g('b', 'viewer')], [g('b', 'viewer')], false],
    ];
    for (const [before, after, widens] of table) {
      expect(widensAccess(before, after), JSON.stringify([before, after])).toBe(widens);
      expect(expandsAccess(before, after), JSON.stringify([before, after])).toBe(widens);
    }
    // neither side keeps its own copy of the rule
    const server = await readFile('src/server/accounts.ts', 'utf8'), screen = await readFile('src/components/team-accounts.tsx', 'utf8');
    for (const src of [server, screen]) expect(src).toMatch(/from ['"](?:\.\/|\.\.\/server\/|@\/server\/)access-grants['"]/);
    expect(server).not.toMatch(/function reducesAccess/);
    expect(screen).not.toMatch(/prior\.reportPermissions\.includes/);
  });

  it('team accounts offer Duyệt và áp quyền only when access expands', () => {
    const before = [{ projectId: 'a', role: 'viewer' as const, reportPermissions: [] as never[] }];
    expect(expandsAccess(before, [{ projectId: 'a', role: 'engineer', reportPermissions: [] }])).toBe(true);
    expect(expandsAccess(before, [...before, { projectId: 'b', role: 'viewer', reportPermissions: [] }])).toBe(true);
    expect(expandsAccess(before, [{ projectId: 'a', role: 'viewer', reportPermissions: ['people_read'] }])).toBe(true);
    expect(expandsAccess(before, [])).toBe(false);
    expect(expandsAccess(before, before)).toBe(false);
    expect(expandsAccess([{ projectId: 'a', role: 'manager', reportPermissions: [] }], [{ projectId: 'a', role: 'viewer', reportPermissions: [] }])).toBe(false);
    const widen = renderToStaticMarkup(<AccessActions expands busy={false} />);
    expect(widen).toContain('Duyệt và áp quyền');
    expect(widen).toContain('value="propose_access_change"');
    expect(widen).not.toContain('>Lưu quyền<');
    const narrow = renderToStaticMarkup(<AccessActions expands={false} busy={false} />);
    expect(narrow).toContain('>Lưu quyền<');
    expect(narrow).toContain('value="access"');
    expect(narrow).not.toContain('Duyệt và áp quyền');
  });
});

// ---- UI-6 (manual UI check): a failed request never shows raw English, and a card detail that failed can be loaded again ----
describe('UI-6 request failures', () => {
  const NETWORK = 'Không kết nối được máy chủ. Kiểm tra mạng rồi thử lại.';
  afterEach(() => { vi.unstubAllGlobals(); });
  const json = (status: number, payload: unknown) => new Response(JSON.stringify(payload), { status, headers: { 'Content-Type': 'application/json' } });
  const caught = (p: Promise<unknown>) => p.then(() => null, (e: unknown) => e);
  const cardWith = (error: string) => renderToStaticMarkup(<CardView card={fresh()} canAct draft={initialDraft(fresh())} busy={false} error={error}
    onDraft={() => {}} onSubmit={() => {}} onInvalid={() => {}} />);

  it('a command whose fetch rejects with TypeError shows the Vietnamese copy and never «Failed to fetch»', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => { throw new TypeError('Failed to fetch'); }));
    const error = await caught(api('/api/inbox/' + fresh().candidateId + '/commands', { kind: 'dismiss', reason: 'Tin thử', expectedVersion: 1 }));
    expect(error).toBeInstanceOf(TypeError);
    expect(commandErrorMessage(error)).toBe(NETWORK);
    const html = cardWith(commandErrorMessage(error));
    expect(html).toContain(NETWORK);
    expect(html).toContain('role="alert"');
    expect(html).not.toContain('Failed to fetch');
    // a body that is not JSON (a proxy error page) and anything unknown read the same, never their own text
    vi.stubGlobal('fetch', vi.fn(async () => new Response('<html>Bad Gateway</html>', { status: 502 })));
    expect(commandErrorMessage(await caught(api('/api/inbox')))).toBe(NETWORK);
    for (const odd of [new Error('Network request failed'), 'boom', null]) expect(commandErrorMessage(odd)).toBe(NETWORK);
  });

  it('an error the server answered (AppError through api()) is shown as is; a version conflict keeps the conflict copy', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => json(422, { data: null, error: { code: 'INVALID_INPUT', message: 'Dữ liệu không hợp lệ.' } })));
    const invalid = await caught(api('/api/inbox/x/commands', { kind: 'dismiss' }));
    expect(commandErrorMessage(invalid)).toBe('Dữ liệu không hợp lệ. [INVALID_INPUT]');
    expect(cardWith(commandErrorMessage(invalid))).toContain('Dữ liệu không hợp lệ. [INVALID_INPUT]');
    vi.stubGlobal('fetch', vi.fn(async () => json(404, { data: null, error: { code: 'SCOPE_DENIED', message: 'Không tìm thấy mục trong phạm vi của anh/chị.' } })));
    expect(commandErrorMessage(await caught(api('/api/inbox/x')))).toBe('Không tìm thấy mục trong phạm vi của anh/chị. [SCOPE_DENIED]');
    vi.stubGlobal('fetch', vi.fn(async () => json(409, { data: null, error: { code: 'REVISION_CONFLICT', message: 'Tin đã thay đổi; tải lại rồi thao tác lại.' } })));
    expect(commandErrorMessage(await caught(api('/api/inbox/x/commands', {})))).toBe(CONFLICT_COPY);
  });

  it('a card detail that fails to load shows the copy and «Thử lại»; pressing it loads again and shows the detail', async () => {
    const detail = { card: fresh(), events: [], deliveries: [],
      revisions: [{ revisionNo: 1, editedAt: null, contentMode: 'excerpt' as const, contentHash: 'b'.repeat(64), excerpt: 'Cổng thanh toán lỗi từ 9 giờ', textTruncated: false, recordedAt: '2026-11-13T01:00:01.000Z' }] };
    const fetch = vi.fn().mockRejectedValueOnce(new TypeError('Failed to fetch')).mockResolvedValueOnce(json(200, { data: detail, error: null }));
    vi.stubGlobal('fetch', fetch);
    let state: { detail: typeof detail | null; error: string; loading: boolean } = { detail: null, error: '', loading: false };
    let pending: Promise<void> = Promise.resolve();
    const load = () => { pending = loadDetail(state, '/api/inbox/' + detail.card.candidateId, api, next => { state = next; }); };
    const view = () => <CardDetailView state={state} onOpen={load} onRetry={load} />;
    // opening «Xem chi tiết» loads it; the network is down
    (hosts(view()).find(h => h.type === 'details')!.props.onToggle as (e: unknown) => void)({ currentTarget: { open: true } });
    await pending;
    const failed = renderToStaticMarkup(view());
    expect(failed).toContain(NETWORK);
    expect(failed).toContain('role="alert"');
    expect(failed).not.toContain('Failed to fetch');
    const retry = hosts(view()).find(h => h.type === 'button' && textOf(h.props.children) === 'Thử lại');
    expect(retry, 'a «Thử lại» button').toBeTruthy();
    expect(String(retry!.props.className)).toMatch(/\bdoc-action\b/); // the shared 44px control
    (retry!.props.onClick as () => void)();
    await pending;
    expect(fetch).toHaveBeenCalledTimes(2);
    const shown = renderToStaticMarkup(view());
    expect(shown).toContain('Các bản của tin');
    expect(shown).toContain('Cổng thanh toán lỗi từ 9 giờ');
    expect(shown).not.toContain(NETWORK);
    expect(shown).not.toContain('Thử lại');
    // a loaded detail is not fetched again when the panel is opened again
    load(); await pending;
    expect(fetch).toHaveBeenCalledTimes(2);
    // the card's own detail panel is this view, retrying with the same loader
    const { readFile } = await import('node:fs/promises');
    expect(await readFile('src/components/inbox.tsx', 'utf8')).toMatch(/<CardDetailView state=\{state\} onOpen=\{load\} onRetry=\{load\} \/>/);
  });
});

// GIAO VIỆC 5 B: the trail strip, the pool item and the origin line of a request.
describe('trail, pool and request origin (GIAO VIỆC 5 B)', () => {
  const hiddenWords = /đã tạo|đã giao/i;
  const poolCard = (over: Partial<PoolCard> = {}): PoolCard => ({ itemId: '33333333-3333-4333-8333-333333333333', ref: 'IN-33333333', state: 'unassigned', classification: null, dismissCode: null,
    projectId: null, projectLabel: null, receivedAt: '2026-11-25T01:00:00.000Z', editedAt: null, revisionCount: 0, senderName: 'Thành viên Tech thử', forwarded: false, attachment: null,
    receipt: { state: 'delivered', deliveredAt: '2026-11-25T01:00:05.000Z' }, version: 1,
    trail: { label: 'Đã nhận — chưa gán dự án', waitingOn: 'người phân loại (Team Tech)', steps: [] }, links: [], ...over });
  const projects = [{ id: pid, name: 'Dự án Thử', bu: 'BU Thử' }];

  it('(24) a candidate card shows its trail; with only the receipt it says nothing was made', () => {
    const html = render(card());
    expect(html).toContain('Đã nhận — chưa thấy yêu cầu hay việc nào trong phạm vi của bạn');
    expect(html).toContain('Đang chờ: <span class="inbox-wait">điều phối dự án</span>');
    expect(html).not.toMatch(hiddenWords);
  });
  it('(26) an unassigned pool item says «chưa gán dự án», waits for the triager and shows no message text, file name or sender label', () => {
    const html = renderToStaticMarkup(<PoolItemView card={poolCard()} projects={projects} onCommand={noop} />);
    expect(html).toContain('Chưa gán dự án');
    expect(html).toContain('người phân loại (Team Tech)');
    expect(html).toContain(POOL_NOTE);
    expect(html).toContain('Đã gửi biên nhận');
    expect(html).not.toMatch(hiddenWords);
    expect(html).not.toContain('excerpt');
  });
  it('(26) a Team Tech member without a right in the project sees the project name and the fact, never the title of the request', () => {
    const html = renderToStaticMarkup(<PoolItemView card={poolCard({ state: 'assigned', projectId: pid, projectLabel: 'Dự án Thử', classification: 'request', version: 2,
      trail: { label: 'Đã gán dự án Dự án Thử', waitingOn: '', steps: [] }, links: [] })} projects={projects} />);
    expect(html).toContain('Dự án Thử');
    expect(html).toContain('Đã gán dự án Dự án Thử');
    expect(html).not.toContain('Tiêu đề bí mật');
  });
  it('a request filed from a message shows «Từ tin IN-…»; a form request does not', () => {
    const item = (over: Record<string, unknown>) => ({ id: 'r', title: 'Việc từ tin nhóm', state: 'pending', project_name: 'Dự án Thử', priority: 'normal', requester_name: 'Người lập', created_at: '2026-11-25T01:00:00.000Z',
      criteria: '', assignee_id: null, decided_by: null, can_decide: false, seat_open: true, origin: 'form', source_ref: null, ...over });
    const html = (over: Record<string, unknown>) => renderToStaticMarkup(<WorkRequests initial={{ items: [item(over)] as never, total: 1 }} services={[]} />);
    expect(html({ origin: 'intake', source_ref: 'IN-1A2B3C4D · 11111111-1111-4111-8111-111111111111' })).toContain('Từ tin IN-1A2B3C4D');
    expect(html({})).not.toContain('Từ tin');
  });
  it('(17) the pool note sends the triager to the IN code of the receipt, shows no locator and no chat id; the page counts only what has no project, never a sum across projects', () => {
    expect(POOL_NOTE).toContain('mã IN');
    const one = (over: Partial<PoolCard>) => poolCard(over);
    const html = renderToStaticMarkup(<PoolList projects={projects} initial={{ unassigned: 1, items: [
      one({ itemId: 'a1111111-1111-4111-8111-111111111111', ref: 'IN-A1111111', state: 'assigned', projectId: pid, projectLabel: 'Dự án Thử', classification: 'request' }),
      one({ itemId: 'b2222222-2222-4222-8222-222222222222', ref: 'IN-B2222222', state: 'assigned', projectId: pid, projectLabel: 'Dự án Khác', classification: 'request' }),
      one({})] }} />);
    expect(html).toContain('1 tin chưa gán dự án');
    expect(html).not.toMatch(/\d+ \/ \d+|t\.me|https?:/);
    expect(renderToStaticMarkup(<PoolItemView card={poolCard()} projects={projects} />)).not.toMatch(/t\.me|-100\d|href=/);
  });
  it('a direct inbox action offers a service and an assignee for the selected project', () => {
    const direct = [{...projects[0], direct:true, services:[{id:'service',name:'Sample service'}], performers:[{id:'person',name:'Sample performer'}]}];
    const out = renderToStaticMarkup(<PoolItemView card={poolCard()} projects={direct} onCommand={noop} />);
    expect(out).toContain('Sample service');
    expect(out).toContain('Sample performer');
    expect(out).toContain('>Tạo việc<');
    expect(out).not.toContain('Tạo yêu cầu chờ BoM duyệt');
  });
  it('(28) the button pressed decides the command: «Liên kết việc đã có» sends link_work with the work id, «Tạo yêu cầu…» sends file_request', () => {
    const sent: Record<string, unknown>[] = [];
    const values: Record<string, string> = { projectId: pid, classification: 'request', title: 'Việc thử từ tin nhóm', criteria: '', priority: 'normal', workId: ' 44444444-4444-4444-8444-444444444444 ' };
    // a browser leaves the submit button out of new FormData(form); the stub does the same, so the handler has to take the button from the submit event (Codex, PR B)
    vi.stubGlobal('FormData', class { get(k: string) { return k in values ? values[k] : null; } });
    try {
      const form = hosts(<PoolItemContent selected={pid} setSelected={noop} card={poolCard()} projects={projects} onCommand={c => { sent.push(c); }} />).find(h => h.type === 'form')!;
      const submit = (value: string) => (form.props.onSubmit as (e: unknown) => void)({ preventDefault() {}, currentTarget: {}, nativeEvent: { submitter: { name: 'mode', value } } });
      submit('link');
      submit('file');
    } finally { vi.unstubAllGlobals(); }
    expect(sent.map(c => c.kind)).toEqual(['link_work', 'file_request']);
    expect(sent[0]).toMatchObject({ projectId: pid, workId: '44444444-4444-4444-8444-444444444444' });
    expect(sent[1]).toMatchObject({ projectId: pid, title: 'Việc thử từ tin nhóm' });
  });
  it('(27) the reports read no intake, pool or link table, so nothing adds a received count to a count of work or across domains', async () => {
    const { readFile } = await import('node:fs/promises');
    const reports = await readFile('src/server/reports.ts', 'utf8');
    expect(reports).not.toMatch(/intake_|source_events|outbox_|work_requests/);
    for (const f of ['src/components/inbox-pool.tsx', 'src/components/inbox-trail.tsx', 'src/server/intake-trail.ts']) expect(await readFile(f, 'utf8'), f).not.toMatch(/\.reduce\(|sum\(/i);
  });
});
