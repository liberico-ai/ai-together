import {z} from 'zod';
import {scoped,type Database,type Queryable} from './db';
import {invariant} from './errors';
import type {Principal,Work,State} from './types';
import {append,deduplicate,workRow} from './service';
import {projectWorkSummary} from './projector';
import {ibsLabel} from './ibs-label';
import {digest,readPlan,cardCode,sheetRef,type PlanEntry,type ReviewPlan} from './bom-plan';
import {sourceHostProblem} from './source-hosts';

const ref=z.string().trim().min(8).max(500).refine(v=>{
  if(/^sha256:[a-f0-9]{64}$/.test(v))return true;
  try{
    const url=new URL(v);
    return !url.username&&!url.password&&!url.search&&!url.hash&&url.pathname.length>3&&
      (!sourceHostProblem('git',v)||!sourceHostProblem('drive',v));
  }catch{return false;}
},'Dùng liên kết Drive hoặc GitHub không kèm tham số, hoặc sha256: và 64 ký tự hex.');
const step=z.enum(['start','implement','test','deliver','reconcile','wait','stop_proposed']);
const base={workId:z.uuid(),expectedVersion:z.number().int().positive(),snapshot:z.string().regex(/^[a-f0-9]{64}$/),confirmed:z.literal(true)};
const internal={...base,internal:z.literal(true),ownerConfirmed:z.literal(true)};
const decision=z.discriminatedUnion('action',[
  z.object({...base,action:z.literal('link'),card:cardCode}).strict(),
  z.object({...internal,action:z.literal('progress'),state:z.enum(['planned','doing','blocked']),
    next:step,due:z.iso.date().nullable(),reason:z.enum(['dependency','decision','scope','hold']).nullable(),
    proof:ref.nullable()}).strict(),
  z.object({...internal,action:z.literal('handoff'),technical:z.uuid(),business:z.uuid(),mandate:ref,
    criteria:ref,techProof:ref,uatProof:ref,artifact:z.discriminatedUnion('type',[
      z.object({type:z.literal('code'),sha:z.string().regex(/^[a-f0-9]{40}$/)}).strict(),
      z.object({type:z.literal('document'),sha:z.string().regex(/^[a-f0-9]{64}$/)}).strict()
    ])}).strict(),
  z.object({...base,action:z.literal('accept'),stage:z.enum(['technical','business']),handoff:z.uuid()}).strict(),
  z.object({...base,action:z.literal('return'),reason:z.enum(['scope','evidence','version','authority','assignment']),handoff:z.uuid()}).strict(),
]);
export type ReviewCommand=z.infer<typeof decision>;
type Handoff=Extract<ReviewCommand,{action:'handoff'}>;
type Assignment={lead_id:string|null;parts:{owner_id:string}[]};
type Candidate=Work&{stt:string;bu_label:string;project_bu:string;source_row:number;source_ref:string;seat_ids:string[];domain:string|null};
type RecordRow={transfer_version:number|null;id:string;work_id:string;actor_id:string;kind:string;created_at:string;payload:{
  reviewId?:string;revision?:number;card?:string;before?:Assignment;after?:Assignment;
  snapshot?:string;command?:ReviewCommand;version?:number;oldDue?:string|null;from?:State;to?:State;
}};
type Receipt={id:string;kind:string;actor:string;at:string;version:number;command:ReviewCommand;oldDue?:string|null};
export type ProgressItem={
  id:string;code:string;project:string;bu:string;stt:number;title:string;assignee:string|null;state:State;version:number;
  due:string|null;sourceDue:string|null;sourceUrl:string;observedAt:string;snapshot:string;reported:string;
  card:string|null;external:boolean;priority:boolean;ownerCheck:boolean;reviewers:string[];
  handoff:(Handoff&{id:string;techOK:boolean;businessOK:boolean})|null;
  transfer?:{from:string|null;to:string|null;version:number};
  history:Receipt[];receiptCount:number;
  projectBu:string;updatedAt:string;route:PlanEntry['route'];domain:string|null;
};
const deny=()=>invariant(false,'SCOPE_DENIED','Không tìm thấy việc trong phạm vi BoM được cấp.',404);
const day=(value:string|Date)=>new Date(new Date(value).getTime()+7*3600_000).toISOString().slice(0,10);
const actions=['bom_progress','bom_lbros_link','bom_handoff','bom_return','technical_accept','business_accept','bom_allocation_applied'];
const selectRows=`SELECT w.*, i.stt,i.source_row,i.source_ref,i.bu_label,p.bu AS project_bu,s.seat_ids,
  (SELECT domain_code FROM project_domain_mappings m WHERE m.project_id=w.project_id AND m.tenant_id=w.tenant_id
   ORDER BY m.mapping_version DESC LIMIT 1) domain
 FROM work_items w
 JOIN work_requests r ON r.tenant_id=w.tenant_id AND r.project_id=w.project_id AND r.work_id=w.id
 JOIN work_import_rows i ON i.tenant_id=r.tenant_id AND i.project_id=r.project_id AND i.request_id=r.id
 JOIN projects p ON p.tenant_id=w.tenant_id AND p.id=w.project_id
 JOIN bom_scopes s ON s.tenant_id=w.tenant_id AND s.project_id=w.project_id AND s.enabled
 WHERE i.source_id=$1 AND i.sheet=$2 AND i.stt=ANY($3::text[]) AND r.origin='import' AND r.state='approved'
 AND public.work_request_project_seat(w.project_id) AND $4::uuid=ANY(s.seat_ids)
 AND EXISTS (SELECT 1 FROM public.bom_eligible_members(w.project_id,ARRAY[$4]::uuid[],false) b WHERE b.linked)
 AND ($5::uuid IS NULL OR w.id=$5)`;

async function currentRows(tx:Queryable,p:Principal,plan:ReviewPlan,id?:string){
  await tx.query("SELECT set_config('app.person_id',$1,true)",[p.id]);
  const rows=(await tx.query<Candidate>(selectRows+(id?' FOR SHARE OF s':''),[
    plan.sourceId,plan.sheet,plan.rows.map(x=>String(x.stt)),p.id,id??null])).rows;
  const entries=new Map(plan.rows.map(x=>[String(x.stt),x]));
  const items:{w:Candidate;entry:PlanEntry;masked:boolean}[]=[];
  for(const w of rows){
    const entry=entries.get(w.stt)!;
    invariant(entry.code===w.code&&entry.titleHash===digest(w.title.trim())&&w.bu_label===entry.bu&&
      w.source_row===entry.stt+1&&w.source_ref===sheetRef(plan,entry),
      'SOURCE_CHANGED','Mã, tên, BU hoặc dòng nhập không còn khớp. Đối chiếu lại trước khi ghi.',409);
    items.push({w,entry,masked:ibsLabel(w.bu_label)||ibsLabel(w.project_bu)||w.domain==='IBS_HI'});
  }
  return items;
}

export async function progressInScope(tx:Queryable,p:Principal,plan:ReviewPlan,id?:string):Promise<ProgressItem[]>{
  const entries=await currentRows(tx,p,plan,id);
  if(!entries.length)return [];
  const records=(await tx.query<RecordRow>(`SELECT id,work_id,actor_id,kind,payload,created_at,
    CASE WHEN kind='bom_allocation_applied' THEN (
      SELECT r.work_version FROM bom_receipts r
      JOIN bom_proposals b ON (b.id,b.tenant_id,b.project_id,b.work_id)=(r.proposal_id,r.tenant_id,r.project_id,r.work_id)
      WHERE (r.tenant_id,r.project_id,r.work_id)=(e.tenant_id,e.project_id,e.work_id)
        AND b.id::text=e.payload->>'proposalId' AND b.state='applied'
        AND b.before_assignment=e.payload->'before' AND b.proposed_assignment=e.payload->'after'
        AND (SELECT count(DISTINCT v.voter_id) FROM bom_votes v WHERE v.proposal_id=b.id
          AND v.choice='agree' AND v.voter_id=ANY(b.seat_ids))>=1
    ) END AS transfer_version FROM audit_events e
    WHERE work_id=ANY($1::uuid[]) AND kind=ANY($2::text[]) ORDER BY created_at DESC,id DESC`,
    [entries.map(x=>x.w.id),actions])).rows;
  const eligible=new Map<string,string[]>();
  const fingerprint=digest(JSON.stringify(plan));
  const result:ProgressItem[]=[];
  for(const {w,entry,masked} of entries){
    if(!eligible.has(w.project_id)){
      const seats=await tx.query<{user_id:string}>('SELECT user_id FROM bom_eligible_members($1,$2,$3) WHERE linked',[w.project_id,w.seat_ids,!!id]);
      eligible.set(w.project_id,seats.rows.map(s=>s.user_id));
    }
    if(!eligible.get(w.project_id)!.includes(p.id))continue;
    const people=new Set([w.assignee_id]);
    const hist=records.filter(r=>r.work_id===w.id);
    for(const a of hist.filter(r=>r.kind==='bom_allocation_applied')){
      for(const person of [a.payload.before,a.payload.after]){
        if(person){people.add(person.lead_id);for(const part of person.parts)people.add(part.owner_id);}
      }
    }
    const receipt=hist.find(e=>e.kind==='bom_allocation_applied');
    const transfer=receipt?.payload;
    const receipts=hist.flatMap(r=>r.payload.command&&r.payload.version?[{
      id:r.id,kind:r.kind,actor:r.actor_id,at:new Date(r.created_at).toISOString(),version:r.payload.version,
      command:r.payload.command,oldDue:r.payload.oldDue
    }]:[]).sort((a,b)=>b.version-a.version);
    const h=hist.find(r=>r.kind==='bom_handoff'&&r.payload.revision===w.revision);
    const accepted=(stage:string)=>hist.some(a=>a.kind===stage+'_accept'&&a.payload.revision===w.revision&&a.payload.reviewId===h?.id);
    // A receipt on a previous assignment cannot confirm the current owner.
    const ownerMarker=hist.find(r=>['bom_allocation_applied','bom_progress','bom_handoff'].includes(r.kind));
    const linked=hist.find(r=>r.kind==='bom_lbros_link')?.payload.card;
    const card=linked??entry.card,external=!!card||entry.route==='lbros';
    result.push({
      id:w.id,project:w.project_id,code:w.code,stt:entry.stt,bu:entry.bu,version:w.version,
      title:masked?'Việc Tech · '+entry.stt:w.title,assignee:w.assignee_id,state:w.state,
      due:w.due_at?day(w.due_at):null,sourceDue:entry.sourceDue,priority:entry.priority,
      sourceUrl:`https://docs.google.com/spreadsheets/d/${plan.sourceId}/edit#gid=${plan.gid}&range=A${w.source_row}:H${w.source_row}`,
      observedAt:plan.observedAt,snapshot:fingerprint,reported:entry.reported,card,external,
      ownerCheck:ownerMarker?ownerMarker.kind==='bom_allocation_applied':entry.checkOwner,
      reviewers:eligible.get(w.project_id)!.filter(x=>!people.has(x)),
      handoff:h?.payload.command?.action==='handoff'?{...h.payload.command,id:h.id,techOK:accepted('technical'),businessOK:accepted('business')}:null,
      projectBu:w.project_bu,updatedAt:new Date(w.updated_at).toISOString(),route:entry.route,domain:w.domain,
      ...(receipt?.transfer_version&&transfer?.before&&transfer.after?{transfer:{version:receipt.transfer_version,from:transfer.before.lead_id,to:transfer.after.lead_id}}:{}),
      history:receipts.slice(0,20),receiptCount:receipts.length
    });
  }
  return result;
}

export function rankItem(r:ProgressItem){
  if(r.card||r.state==='done')return 6;
  if(r.priority&&r.ownerCheck)return 0;
  if(r.external)return 1;
  if(r.handoff)return 2;
  if(!r.due&&!r.sourceDue&&r.reported!=='Hoàn thành')return 3;
  return r.history.length?5:4;
}
export class ProgressService {
  constructor(private db:Database,private load=readPlan){}
  private async plan(p:Principal){
    if(p.role==='bot')deny();
    const plan=await this.load(p.tenantId);
    invariant(plan,'PLAN_UNAVAILABLE','Chưa cấu hình danh sách đối chiếu.',503);
    return plan;
  }
  async list(p:Principal){
    const plan=await this.plan(p);
    return scoped(this.db,p,async tx=>{
      const rows=await progressInScope(tx,p,plan);
      return rows.sort((a,b)=>rankItem(a)-rankItem(b)||a.stt-b.stt);
    });
  }
  async command(p:Principal,input:unknown,key:string){
    const plan=await this.plan(p);
    const cmd=decision.parse(input);
    return scoped(this.db,p,async tx=>{
      const work=await workRow(tx,cmd.workId,true);
      const item=(await progressInScope(tx,p,plan,work.id))[0];
      if(!item)deny();
      return deduplicate(tx,p,work.project_id,key,{progress:cmd},async()=>{
        invariant(work.version===cmd.expectedVersion&&cmd.snapshot===item.snapshot,'VERSION_CONFLICT','Dữ liệu đã thay đổi. Tải lại trước khi xác nhận.',409);
        invariant(work.state!=='done','ALREADY_DONE','Đã nghiệm thu, chỉ được xem biên nhận.',409);
        invariant(!item.card&&(!item.external||cmd.action==='link'),'LBROS_ONLY','Chỉ cập nhật trên thẻ LBROS.',409);
        let state:State=work.state,rev=work.revision,sha=work.source_sha,due=work.due_at;
        let tech=work.technical_id,business=work.business_id,criteria=work.criteria,spec=work.spec_url;
        let kind:string,extra:Record<string,unknown>={};
        if(cmd.action==='link'){
          invariant(work.state!=='review'&&!item.receiptCount,'ROUTE_LOCKED','Đã có tiến độ nội bộ hoặc hồ sơ chờ duyệt. Cần đối soát trước khi đổi sổ chủ.',409);
          // No arbitrary URLs, status, report or acceptance fields. The person checks the card on LBROS.
          await tx.query('SELECT pg_advisory_xact_lock(hashtext($1),hashtext($2))',[p.tenantId,cmd.card]);
          const used=plan.rows.some(r=>r.card===cmd.card)||(await tx.query(
            "SELECT 1 FROM audit_events WHERE tenant_id=$1 AND kind='bom_lbros_link' AND payload->>'card'=$2 LIMIT 1",[p.tenantId,cmd.card])).rows.length;
          invariant(!used,'CARD_IN_USE','Mã thẻ đã gắn với việc khác. Kiểm tra lại mã.',409);
          kind='bom_lbros_link';extra={card:cmd.card};
        }else if(cmd.action==='progress'){
          invariant(work.assignee_id&&work.state!=='review'&&(cmd.state!=='planned'||work.state!=='doing'),'INVALID_PROGRESS','Kiểm tra người nhận hoặc trả lại hồ sơ trước.',409);
          invariant((cmd.due!==null)!==(cmd.reason!==null),'SCHEDULE_REQUIRED','Chọn hạn mới hoặc lý do chưa có hạn.',422);
          if(cmd.due){
            invariant(cmd.due>=day(new Date()),'PAST_DUE','Mốc kế tiếp không được ở quá khứ.',422);
            due=cmd.due+'T23:59:59+07:00';
          }
          if(item.priority||item.ownerCheck)invariant(cmd.proof,'OWNER_PROOF_REQUIRED','Cần dẫn nguồn xác nhận người thực hiện.',422);
          kind='bom_progress';state=cmd.state;
        }else if(cmd.action==='handoff'){
          invariant(work.state!=='review'&&work.assignee_id,'INVALID_HANDOFF','Việc đang chờ duyệt hoặc chưa có người thực hiện.',409);
          invariant(!item.priority||!item.ownerCheck,'OWNER_CHECK','Chốt trách nhiệm và mốc trước khi trình nghiệm thu.',409);
          invariant(new Set([cmd.technical,cmd.business,p.id]).size===3&&[cmd.technical,cmd.business].every(id=>item.reviewers.includes(id)),
            'INDEPENDENT_REVIEW','Chọn hai ghế khác người trình, người làm và người từng tham gia.',403);
          invariant(cmd.techProof!==cmd.uatProof,'SAME_PROOF','Tách bằng chứng kỹ thuật và kết quả thử đầu ra.',422);
          tech=cmd.technical;business=cmd.business;criteria=cmd.criteria;spec=cmd.criteria.startsWith('https://')?cmd.criteria:null;
          rev++;state='review';sha=cmd.artifact.type==='code'?cmd.artifact.sha:null;
          kind='bom_handoff';
          // A non-code artifact retains its full SHA-256 in the immutable handoff, never a made-up git SHA.
          if(sha){
            for(const [k,source] of [['checks',cmd.techProof],['uat',cmd.uatProof]]){
              await tx.query(`INSERT INTO evidence(tenant_id,project_id,work_id,kind,source_id,source_type,source_sha,revision,quality_score,note,actor_id)
                VALUES($1,$2,$3,$4,$5,'manual',$6,$7,0,$8,$9)`,[p.tenantId,work.project_id,work.id,k,source,sha,rev,'BoM dẫn nguồn, chưa tự kiểm chứng',p.id]);
            }
          }
        }else{
          const h=item.handoff;
          invariant(work.state==='review'&&h&&h.id===cmd.handoff,'HANDOFF_CHANGED','Phiên bản trình duyệt đã thay đổi.',409);
          extra={reviewId:h.id};
          if(cmd.action==='return'){
            kind='bom_return';state='doing';rev++;tech=null;business=null;
          }else{
            const isTech=cmd.stage==='technical';
            invariant([h.technical,h.business].every(x=>item.reviewers.includes(x)),
              'REVIEWER_CHANGED','Ghế nghiệm thu hoặc phạm vi đã đổi. Trả lại để chỉ định lại.',409);
            invariant(item.reviewers.includes(p.id)&&p.id===(isTech?tech:business)&&p.id===(isTech?h.technical:h.business),
              'WRONG_ACCEPTOR','Bạn không được giao nghiệm thu bước này.',403);
            invariant((isTech?!h.techOK:h.techOK&&!h.businessOK)&&(h.artifact.type==='code'?sha===h.artifact.sha:sha===null),
              'REVIEW_ORDER','Kiểm tra đúng phiên bản và xác nhận kỹ thuật trước.',409);
            const proof=isTech?h.techProof:h.uatProof;
            if(h.artifact.type==='code'){
              const ev=(await tx.query<{id:string}>(`SELECT id FROM evidence WHERE work_id=$1 AND revision=$2 AND source_sha=$3
                AND source_id=$4 AND kind=$5`,[work.id,rev,sha,proof,isTech?'checks':'uat'])).rows[0];
              invariant(ev,'PROOF_MISSING','Chưa có bằng chứng khớp phiên bản.',409);
              extra.evidenceId=ev.id;
            }
            kind=cmd.stage+'_accept';
            extra={...extra,humanDeclared:true,acceptanceType:cmd.stage,artifact:h.artifact,proof};
            if(!isTech)state='done';
          }
        }
        const updated=(await tx.query<Work>(`UPDATE work_items SET state=$1,version=version+1,revision=$2,due_at=CASE WHEN $11 THEN $3::timestamptz ELSE due_at END,source_sha=$4,
          technical_id=$5,business_id=$6,criteria=$7,spec_url=$8,updated_at=clock_timestamp()
          WHERE id=$9 AND version=$10 RETURNING *`,[state,rev,due,sha,tech,business,criteria,spec,work.id,work.version,cmd.action==='progress'&&!!cmd.due])).rows[0];
        invariant(updated,'VERSION_CONFLICT','Việc đã thay đổi.',409);
        const receiptId=await append(tx,p,updated,kind,{...extra,command:cmd,version:updated.version,revision:rev,
          sourceSha:sha,oldDue:work.due_at,from:work.state,to:state,stt:item.stt});
        if(cmd.action!=='link')await projectWorkSummary(tx,p.tenantId,work.project_id);
        return {receiptId,version:updated.version};
      });
    });
  }
}
