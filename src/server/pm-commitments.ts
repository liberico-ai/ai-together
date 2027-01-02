import {z} from 'zod';
import {scoped,type Database,type Queryable} from './db';
import {digest,readPlan,type ReviewPlan} from './bom-plan';
import {progressInScope,type ProgressItem} from './bom-progress';
import {invariant} from './errors';
import {vnParts} from './meeting-times';
import {deduplicate} from './service';
import {sourceHostProblem} from './source-hosts';
import type {Principal} from './types';
import type {IdentityService} from './identity';

const person=z.string().trim().min(1).max(80).regex(/^[\p{L}\p{M} .'-]+$/u)
  .transform(s=>s.normalize('NFC').replace(/ +/g,' '));
const tracking=z.enum(['open','closed','cancelled']);
const item=z.object({
  source:z.string().regex(/^[A-Z][A-Z0-9]{1,9}$/),
  code:z.string().regex(/^[A-Z]{2,8}-[0-9]{1,6}$/),
  worker:person,
  holder:z.object({side:z.enum(['worker','requester']),name:person}).strict(),
  status:tracking.optional(),closedOn:z.iso.date().nullable().default(null),
  due:z.iso.date(),changedOn:z.iso.date(),moves:z.number().int().min(0).max(9999).default(0),
  sourceUrl:z.string().url().max(400).refine(v=>{
    try{
      const u=new URL(v);
      return !u.username&&!u.password&&!u.search&&!u.hash&&u.pathname.length>3&&
        !/[\s\\]/.test(v)&&(!sourceHostProblem('drive',v)||!sourceHostProblem('git',v));
    }catch{return false;}
  }),
  stt:z.number().int().positive().max(9999).nullable().default(null)
}).strict();
// Earlier events predate tracking status. Read them as open without rewriting history.
const revision=item.extend({status:tracking.default('open'),version:z.number().int().positive()})
  .refine(r=>r.status==='open'?r.closedOn===null:r.closedOn!==null&&r.closedOn<=r.changedOn);
export type Commitment=z.infer<typeof revision>;
type Input=z.infer<typeof item>;
const keyOf=(x:Input)=>x.source+'/'+x.code;
const norm=(s:string)=>s.normalize('NFC').trim().replace(/ +/g,' ').toLowerCase();
const batch=z.array(item).min(1).max(24).refine(a=>new Set(a.map(keyOf)).size===a.length);
const request=z.object({project:z.uuid(),rows:batch,expected:z.string().regex(/^[a-f0-9]{64}$/).optional(),
  confirmLinks:z.boolean().default(false)}).strict();

export function idleThreshold(raw=process.env.LIBETECH_PM_IDLE_DAYS??'3'){
  invariant(/^[1-9]\d{0,2}$/.test(raw),'PM_IDLE_CONFIG','Ngưỡng ngày không hợp lệ.');
  return Number(raw);
}
export function daysSince(date:string,today:string){
  return Math.max(0,Math.floor((Date.parse(today)-Date.parse(date))/86400000));
}
export function idleWork(rows:ProgressItem[],today:string,limit:number){
  const idleCard:string[]=[],idleReported:string[]=[],idleDays:string[]=[];
  for(const r of rows){
    if(r.state==='done'||r.card)continue;
    const days=daysSince(vnParts(new Date(r.updatedAt)).date,today);
    if(days<=limit)continue;
    const entry=r.stt+'='+days;
    if(r.external||r.route==='lbros')idleCard.push(entry);
    else if(r.reported==='Hoàn thành')idleReported.push(entry);
    else idleDays.push(entry);
  }
  return {idleCard:idleCard.join(','),idleReported:idleReported.join(','),idleDays:idleDays.join(',')};
}

// The project is the stable root of its profile metadata, even before a profile is filled in.
// 013 provides append-only project events and forced RLS. No shadow work item or ACL is created.
const kind='pm_commitment_revision';
async function latest(tx:Queryable,project:string){
  const records=await tx.query<{payload:unknown}>(`SELECT DISTINCT ON (payload->>'source',payload->>'code') payload
    FROM registry_events WHERE project_id=$1 AND entity_type='project_profile' AND kind=$2
    ORDER BY payload->>'source',payload->>'code',(payload->>'version')::int DESC`,[project,kind]);
  return records.rows.map(r=>revision.parse(r.payload));
}

export function nextRevision(current:Commitment|undefined,x:Input){
  invariant(!current||x.changedOn>=current.changedOn,'STALE_EXTRACT','Ngày thay đổi lùi so với lịch sử.',409);
  // A legacy extract must never silently reopen a closed or cancelled commitment.
  invariant(!current||current.status==='open'||x.status!==undefined,'STATUS_REQUIRED','Cần ghi rõ trạng thái theo dõi.',422);
  const moves=current?Math.max(x.moves,current.moves+Number(x.due>current.due)):x.moves;
  const updated=revision.parse({...x,moves,version:current?.version??1});
  if(!current)return updated;
  if(digest(JSON.stringify(updated))===digest(JSON.stringify(current)))return current;
  return {...updated,version:current.version+1};
}

export class Commitments {
  constructor(private db:Database,private load=readPlan,private clock=()=>new Date()){}
  private async scope<T>(p:Principal,project:string,fn:(tx:Queryable,rows:ProgressItem[])=>Promise<T>,write=false){
    invariant(p.role!=='bot'&&p.projectIds.includes(project),'SCOPE_DENIED','Không có quyền dự án.',403);
    const plan=await this.load(p.tenantId);
    invariant(plan,'PLAN_UNAVAILABLE','Chưa có bảng đối chiếu.',409);
    return scoped(this.db,{...p,projectIds:[project]},async tx=>{
      if(write)await tx.query('SELECT pg_advisory_xact_lock(hashtextextended($1,0))',['pm:'+project]);
      const rows=await progressInScope(tx,p,plan);
      invariant(rows.length&&rows.every(r=>r.project===project&&r.bu===r.projectBu&&r.domain===domainFor(r.bu)),
        'SCOPE_DENIED','Cần ghế BoM, liên kết và miền báo cáo đúng dự án.',403);
      return fn(tx,rows);
    });
  }
  async list(p:Principal,project:string){
    return this.scope(p,project,tx=>latest(tx,project));
  }
  async import(p:Principal,raw:unknown,key:string,routes:Record<string,{lead:string;projects:string[]}>){
    const input=request.parse(raw),{project,rows,expected}=input;
    return this.scope(p,project,async(tx,work)=>{
      const target=routes[work[0].bu];
      invariant(target?.lead===p.id&&target.projects.includes(project),'SCOPE_DENIED','Sai người điều phối hoặc miền báo cáo.',403);
      const projectRows=new Map(work.map(r=>[r.stt,r]));
      const run=async()=>{
        const previous=await latest(tx,project);
        const lookup=new Map(previous.map(r=>[keyOf(r),r]));
        const changes:Commitment[]=[],preview:Commitment[]=[],links=new Set<number>();
        const today=vnParts(this.clock()).date;
        for(const x of rows){
          invariant(x.changedOn<=today&&(!x.stt||projectRows.has(x.stt))&&
            (x.holder.side!=='worker'||norm(x.holder.name)===norm(x.worker)),
            'INVALID_EXTRACT','Kiểm ngày, STT, người làm và người giữ bước tiếp theo.',422);
          const old=lookup.get(keyOf(x));
          const next=nextRevision(old,x);
          preview.push(next);
          if(old!==next){
            changes.push(next);
            if(old?.stt)links.add(old.stt);
            if(next.stt)links.add(next.stt);
          }
        }
        const snapshot=digest(JSON.stringify([project,previous,rows,work.map(r=>[r.stt,r.version,r.assignee]).sort()]));
        const result={snapshot,changes:changes.length,unchanged:rows.length-changes.length,
          links:[...links],applied:!!expected,preview:expected?[]:preview};
        if(!expected)return result;
        invariant(expected===snapshot,'REVISION_CONFLICT','Dữ liệu đã thay đổi. Xem trước lại.',409);
        invariant(!result.links.length||input.confirmLinks,'LINK_CONFIRM','Cần xác nhận liên kết STT.',409);
        for(const x of changes)await tx.query(`INSERT INTO registry_events
          (tenant_id,project_id,entity_type,entity_id,actor_id,kind,command_key,payload)
          VALUES($1,$2,'project_profile',$2,$3,$4,$5,$6)`,
          [p.tenantId,project,p.id,kind,key,JSON.stringify(x)]);
        return result;
      };
      return expected?deduplicate(tx,p,project,key,{op:kind,input},run):run();
    },!!expected);
  }
}

const domains:Record<string,string>={LBRC:'LIBERICO_BU',XECA:'XECA','IBS HI':'IBS_HI'};
const domainFor=(bu:string)=>domains[bu];

type Member={id:string;name:string;linked:string|null;eligible:boolean};
async function members(identity:IdentityService,project:string){
  return identity.scope(async tx=>(await tx.query<Member>(`SELECT u.id,u.name,l.telegram_id linked,
      (u.active AND u.password_hash IS NOT NULL AND m.project_role='engineer') eligible
    FROM identity.memberships m JOIN identity.users u ON (m.tenant_id,m.user_id)=(u.tenant_id,u.id)
    LEFT JOIN identity.telegram_links l ON (l.tenant_id,l.user_id)=(m.tenant_id,m.user_id)
    WHERE m.tenant_id=$1 AND m.project_id=$2`,[identity.tenantId,project])).rows);
}
export function classify(x:Commitment,work:ProgressItem[],people:Member[],today:string,limit:number){
  const age=daysSince(x.changedOn,today);
  const match=people.filter(u=>norm(u.name)===norm(x.worker));
  const worker=match.length===1?match[0]:undefined;
  const assigned=x.stt?work.find(r=>r.stt===x.stt):undefined;
  const mismatch=!worker||!!x.stt&&(!assigned||assigned.assignee!==worker.id||assigned.ownerCheck);
  const requester=x.holder.side==='requester';
  const route=!requester&&!mismatch&&worker?.eligible&&worker.linked?worker:null;
  const due=x.due<today?'L':x.due===today?'T':'F';
  const idle=age>limit?age:0;
  const alert=due!=='F'||!!idle;
  const reason=mismatch?'M':requester?'R':!route?'A':'W';
  return {route,due,idle,alert,reason,requester,mismatch};
}

export async function watchProject(db:Database,p:Principal,identity:IdentityService,project:string,work:ProgressItem[],
  today:string,limit:number){
  invariant(p.tenantId===identity.tenantId&&p.projectIds.includes(project)&&work.every(r=>r.project===project),
    'SCOPE_DENIED','Ngoài phạm vi dự án.',403);
  const records=await scoped(db,{...p,projectIds:[project]},tx=>latest(tx,project));
  const commitments=records.filter(x=>x.status==='open');
  if(!commitments.length)return [];
  const people=await members(identity,project);
  return commitments.map(x=>({x,...classify(x,work,people,today,limit)}));
}
