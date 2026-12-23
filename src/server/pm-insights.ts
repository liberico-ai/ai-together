// One projection for the web and the private bot. No titles, free text, external queries or writes.
import type {ProgressItem} from './bom-progress';
import {addDays, vnParts, weekdayOf} from './meeting-times';

export const recommendations = {
  owner: 'Chốt người nhận, nơi nghiệm thu và mốc tiếp theo. Đổi người cần phiếu 3/3.',
  blocked: 'Gỡ vướng hoặc chọn đầu mối hỗ trợ. Chốt mốc xem lại.',
  card: 'Tìm đúng thẻ LBROS và gắn mã một lần. Không nhập lại tiến độ.',
  technical: 'Kiểm bằng chứng kỹ thuật trên phiên bản đã trình.',
  output: 'Kiểm đầu ra trên cùng phiên bản đã đạt kỹ thuật.',
  authority: 'Rà lại thẩm quyền và người kiểm độc lập trước khi trình tiếp.',
  evidence: 'Đối chiếu kết quả và bằng chứng bàn giao trước khi công nhận hoàn thành.',
  classify: 'Chốt nơi nghiệm thu. Nếu BU nhận, tìm thẻ LBROS. Nếu nội bộ, ghi một lần tại đây.',
  late: 'Chốt phương án bù tiến độ và mốc mới. Nếu cần đổi người, đề xuất BoM 3/3.',
  today: 'Kiểm kết quả đến hạn hôm nay và báo vướng mắc nếu có.',
  missing: 'Chốt mốc tiếp theo hoặc lý do chưa có hạn với BoM.',
  follow: 'Xem lại lý do chưa có hạn cùng BoM và chốt bước tiếp theo.',
  stale: 'Đối chiếu mốc gần nhất và trở ngại với người thực hiện.',
  returned: 'Bổ sung phần bị trả lại trước khi trình phiên bản mới.',
  access: 'Kiểm tra quyền dự án và liên kết Telegram của người cần xử lý.'
} as const;
export type Advice = keyof typeof recommendations;
export type Flag = 'late'|'today'|'missing'|'stale'|'blocked'|'owner'|'evidence'|'review'|'card'|'linked'|'done';
export type PmRow = Pick<ProgressItem,'id'|'bu'|'stt'|'project'|'version'|'state'|'reported'|'priority'|'assignee'|'ownerCheck'|
  'transfer'|'sourceDue'|'due'|'handoff'|'external'|'card'|'history'|'reviewers'|'observedAt'|'updatedAt'|'route'>;

function idle(from:string, today:string) {
  // Five completed weekdays without an update. Never count the current day or a weekend.
  const start=vnParts(new Date(from)).date;
  let n=0;
  for(let d=addDays(today,-1); d>=start && n<5; d=addDays(d,-1)) if(weekdayOf(d)<=5)n++;
  return n>=5;
}
export function assess<T extends PmRow>(row:T,today:string){
  const flags=new Set<Flag>();
  const due=row.due??row.sourceDue;
  const last=row.history[0];
  const finish=(action:Advice|null,recipient:string|null=null,rank=10)=>({row,flags,due,action,recipient,rank});
  // A link is a pointer, not a claim that the BU has accepted or missed a deadline.
  if(row.card){ flags.add('linked');return finish(null); }
  if(row.external){
    flags.add('card');
    if(!due&&row.reported!=='Hoàn thành')flags.add('missing');
    return finish('card',null,4);
  }
  if(row.state==='done'){
    if(row.handoff?.techOK&&row.handoff.businessOK){flags.add('done');return finish(null);}
    flags.add('evidence');return finish('authority',null,2);
  }
  if(row.state==='review'){
    flags.add('review');
    const h=row.handoff;
    if(!h||h.businessOK||!row.reviewers.includes(h.technical)||!row.reviewers.includes(h.business))
      return finish('authority',null,2);
    return h.techOK?finish('output',h.business,2):finish('technical',h.technical,2);
  }
  if(row.ownerCheck||!row.assignee)flags.add('owner');
  // The snapshot is a baseline. Never let a stale "done" erase a subsequent blocker or return.
  if(row.reported==='Hoàn thành'&&(row.version===1||!!row.transfer&&row.state==='planned')&&!last&&row.state!=='blocked'){
    flags.add('evidence');return finish('evidence',null,7);
  }
  if(!due)flags.add('missing');
  else if(due<today)flags.add('late');
  else if(due===today)flags.add('today');
  if(row.state==='blocked')flags.add('blocked');
  const anchor=[row.updatedAt,row.observedAt,last?.at].filter((v):v is string=>!!v).sort().at(-1)!;
  if(idle(anchor,today))flags.add('stale');
  if(flags.has('owner'))return finish('owner',null,row.priority?0:flags.has('late')?1:5);
  if(flags.has('blocked'))return finish('blocked',null,1);
  if(last?.command.action==='return')return finish('returned',row.assignee,3);
  if(row.route==='classify'&&!last)return finish('classify',null,flags.has('late')?1:5);
  if(flags.has('late'))return finish('late',row.assignee,1);
  if(flags.has('today'))return finish('today',row.assignee,3);
  if(flags.has('missing')){
    if(last?.command.action==='progress'&&last.command.reason)
      return flags.has('stale')?finish('follow',null,6):finish(null);
    return finish('missing',row.assignee,5);
  }
  return flags.has('stale')?finish('stale',row.assignee,6):finish(null);
}
export type Insight = ReturnType<typeof assess>;
export function summarize<T extends PmRow>(rows:T[],today:string){
  if(new Set(rows.map(r=>r.bu)).size>1||new Set(rows.map(r=>r.id)).size!==rows.length||
     new Set(rows.map(r=>r.stt)).size!==rows.length) throw Error('PM_SCOPE_INVALID');
  const items=rows.map(row=>assess(row,today)).sort((a,b)=>a.rank-b.rank||
    (a.due??'9999').localeCompare(b.due??'9999')||a.row.stt-b.row.stt);
  const count=(flag:Flag)=>items.filter(i=>i.flags.has(flag)).length;
  const actions=items.filter(i=>i.action!==null);
  const loads=new Map<string,number>();
  for(const {recipient,action} of actions) if(recipient&&action==='late')loads.set(recipient,(loads.get(recipient)??0)+1);
  const pressure=[...loads].filter(([,n])=>n>=2).sort((a,b)=>b[1]-a[1]);
  return {items,actions,count,pressure,total:items.length};
}
