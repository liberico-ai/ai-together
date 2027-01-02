import {idleThreshold,idleWork,watchProject} from './pm-commitments';
import {handoverStatus,type HandoverView} from './pm-handover';
import type {ProgressItem} from './bom-progress';
import {createHash,randomUUID} from 'node:crypto';
import {readFile} from 'node:fs/promises';
import {isDeepStrictEqual} from 'node:util';
import {z} from 'zod';
import type {Database} from './db';
import type {IdentityService} from './identity';
import {readPlan,type ReviewPlan,digest} from './bom-plan';
import {ProgressService} from './bom-progress';
import {vnParts,addDays} from './meeting-times';
import {summarize,type Advice} from './pm-insights';

const domains={LBRC:'LIBERICO_BU',XECA:'XECA','IBS HI':'IBS_HI'} as const;
const sizes={LBRC:21,XECA:8,'IBS HI':19} as const;
type Bu=keyof typeof domains;
const route=z.object({lead:z.uuid(),cards:z.uuid(),projects:z.array(z.uuid()).min(1)}).strict();
// BoM seats and operational roles are independent. The optional pilot extends no project grant.
const transition=z.object({
  previous:z.uuid(),support:z.uuid(),worker:z.uuid(),
  pilot:z.string().regex(/^[A-Z0-9-]{3,40}$/),
  next:z.array(z.string().regex(/^[A-Z0-9-]{3,40}$/)).max(18)
}).strict();
const transitionRoute=route.extend({handover:transition.optional(),workerDmProjects:z.array(z.uuid()).optional()}).refine(r=>{
  if(r.workerDmProjects?.some(project=>!r.projects.includes(project)))return false;
  const h=r.handover;
  return !h||(r.projects.length===1&&r.cards===r.lead&&
    new Set([r.lead,h.previous,h.support,h.worker]).size===4&&
    new Set([h.pilot,...h.next]).size===1+h.next.length);
});
export const routesSchema=z.object({LBRC:route,XECA:route,'IBS HI':transitionRoute}).strict().refine(routes=>{
  const ids=Object.values(routes).flatMap(r=>r.projects);
  return ids.length===new Set(ids).size;
});
type Routes=z.infer<typeof routesSchema>;
type Contact={user_id:string;telegram_id:string;projects:string[];seats:string[]};
type Note={recipient:string;telegram:string;bu:Bu;params:Record<string,string>;revision:string;day:string};
type Hold='SCOPE'|'SEAT'|'COHORT'|'DOMAIN_UNCONFIRMED'|'READ_FAILED';
export type PmRun={notes:Note[];held:Bu[];reasons:Partial<Record<Bu,Hold>>;unreachable:number};
export type PmDelivery={recipient_user_id:string|null;target_chat_id:string;payload:unknown};
const buses=Object.keys(domains) as Bu[];
const hash=(v:unknown)=>createHash('sha256').update(JSON.stringify(v)).digest('hex');
export const pmWindow=(now:Date)=>{
  const t=vnParts(now);
  return t.weekday<=5&&t.minutes>=510&&t.minutes<570;
};

export async function configuration(tenant:string) {
  const path=process.env.LIBETECH_PM_ROUTES_FILE;
  if(!path?.startsWith('/')||tenant!==process.env.LIBETECH_TENANT_ID)throw Error('PM_CONFIG');
  const text=await readFile(path,'utf8');
  if(text.length>8192||digest(text)!==process.env.LIBETECH_PM_ROUTES_SHA256)throw Error('PM_CONFIG');
  const plan=await readPlan(tenant);
  if(!plan)throw Error('PM_PLAN');
  return {plan,routes:routesSchema.parse(JSON.parse(text))};
}

// A single project worker can receive only their own actionable rows, never the BoM digest.
// Keep this contact out of the tenant-wide directory even when they have a second membership.
async function projectWorker(identity:IdentityService,project:string,user:string){
  return identity.scope(async tx=>(await tx.query<Contact>(`
    SELECT u.id user_id,l.telegram_id,ARRAY[m.project_id] projects,ARRAY[]::uuid[] seats
    FROM identity.users u JOIN identity.telegram_links l ON (l.tenant_id,l.user_id)=(u.tenant_id,u.id)
    JOIN identity.memberships m ON (m.tenant_id,m.user_id)=(u.tenant_id,u.id)
    WHERE u.tenant_id=$1 AND u.id=$2 AND m.project_id=$3 AND m.project_role='engineer'
      AND u.active AND u.password_hash IS NOT NULL`,[identity.tenantId,user,project])).rows[0]);
}

// Only current roster members and BoM with verified Telegram. Extra membership derived from
// an assignment is checked below via telegramPrincipal, which resolves live grants just like login.
async function directory(identity:IdentityService){
  const rows=await identity.scope(async tx=>(await tx.query<Contact>(`
    SELECT u.id user_id,l.telegram_id,
      ARRAY(SELECT m.project_id FROM identity.memberships m
        WHERE m.user_id=u.id AND m.tenant_id=u.tenant_id) projects,
      ARRAY(SELECT b.project_id FROM public.bom_scopes b
        JOIN identity.memberships m ON m.project_id=b.project_id AND m.tenant_id=b.tenant_id
        WHERE b.tenant_id=u.tenant_id AND b.enabled AND u.id=ANY(b.seat_ids) AND m.user_id=u.id) seats
    FROM identity.users u JOIN identity.telegram_links l ON l.tenant_id=u.tenant_id AND l.user_id=u.id
    WHERE u.active AND u.password_hash IS NOT NULL AND u.tenant_id=$1 AND
     (EXISTS (SELECT 1 FROM identity.tech_roster r WHERE r.user_id=u.id AND r.tenant_id=u.tenant_id)
      OR EXISTS (SELECT 1 FROM identity.tech_bom b WHERE b.user_id=u.id AND b.tenant_id=u.tenant_id))`,[identity.tenantId])).rows);
  return new Map(rows.map(r=>[r.user_id,r]));
}

// Project labels are resolved for seats only. Do not serialize private routes or link IDs.
export async function handoverView(identity:IdentityService,rows:ProgressItem[]):Promise<HandoverView|undefined>{
  if(!process.env.LIBETECH_PM_ROUTES_FILE||!rows.some(r=>r.bu==='IBS HI'))return;
  const rt=(await configuration(identity.tenantId)).routes['IBS HI'];
  const h=rt.handover,project=rt.projects[0];
  if(!h||!rows.some(r=>r.project===project&&r.domain==='IBS_HI'))return;
  const {assigned,confirmed,remaining}=handoverStatus(rows,project,h);
  const user=await identity.scope(async tx=>(await tx.query<{id:string;name:string;eligible:boolean;linked:boolean}>(`
    SELECT u.id,u.name,m.project_role='engineer' AND u.password_hash IS NOT NULL AS eligible,
      EXISTS(SELECT 1 FROM identity.telegram_links l WHERE l.tenant_id=u.tenant_id AND l.user_id=u.id) linked
    FROM identity.memberships m JOIN identity.users u ON (m.user_id,m.tenant_id)=(u.id,u.tenant_id)
    WHERE u.active AND u.tenant_id=$1 AND m.project_id=$2 AND u.id=ANY($3::uuid[])`,
    [identity.tenantId,project,[rt.lead,h.support,h.worker]])).rows);
  const label=(id:string)=>user.find(u=>u.id===id)?.name??'Cần kiểm tra quyền';
  const worker=user.find(u=>u.id===h.worker);
  return {project,pilot:h.pilot,lead:label(rt.lead),support:label(h.support),worker:label(h.worker),
    eligible:!!worker?.eligible,linked:!!worker?.linked,assigned,confirmed,remaining};
}

export async function planDigests(db:Database,identity:IdentityService,now:Date,config:{plan:ReviewPlan;routes:Routes}):Promise<PmRun>{
  const {plan,routes}=config;
  const day=vnParts(now).date;
  if(Date.parse(plan.observedAt)>now.getTime())throw Error('PM_FUTURE_SNAPSHOT');
  const people=await directory(identity);
  const result:PmRun={notes:[],held:[],reasons:{},unreachable:0};
  const principal=async(person:Contact)=>{
    const p=await identity.telegramPrincipal(person.telegram_id);
    if(p.id!==person.user_id||p.tenantId!==identity.tenantId)throw Error('PM_IDENTITY');
    return p;
  };
  for(const bu of buses){
    try{
      const {lead,cards,projects}=routes[bu];
      const coordinator=people.get(lead);
      if(!coordinator||!projects.every(id=>coordinator.seats.includes(id)))throw Error('PM_SEAT');
      // Render the coordinator's own view only. No web session, role escalation or human command.
      const p=await principal(coordinator);
      const expected=plan.rows.filter(r=>r.bu===bu);
      if(expected.length!==sizes[bu]||expected.some(r=>r.stt>9999))throw Error('PM_COHORT');
      const view=new ProgressService(db,async()=>({...plan,rows:expected}));
      const rows=await view.list({...p,projectIds:p.projectIds.filter(id=>projects.includes(id))});
      if(rows.some(r=>!r.domain))throw Error('PM_DOMAIN_UNCONFIRMED');
      if(rows.length!==expected.length||rows.some(r=>r.bu!==bu||r.projectBu!==bu||!projects.includes(r.project)||
         r.domain!==domains[bu]))throw Error('PM_SCOPE');
      const handover=bu==='IBS HI'?routes[bu].handover:undefined;
      const allowDm=(project:string)=>bu!=='IBS HI'||routes['IBS HI'].workerDmProjects?.includes(project)===true;
      const contacts=new Map(people);
      let allowed=new Set<string>();
      if(handover){
        const {worker,support}=handover;
        if(!people.get(support)?.seats.includes(projects[0]))throw Error('PM_SCOPE');
        allowed=handoverStatus(rows,projects[0],handover).allowed;
        contacts.delete(worker);
        if(allowed.size){
          const person=await projectWorker(identity,projects[0],worker);
          if(person&&(await principal(person)).projectIds.includes(projects[0]))contacts.set(worker,person);
        }
      }
      const insights=summarize(rows,day);
      const targets=new Map<string,Map<Advice,number[]>>([[lead,new Map()]]);
      for(const {action,recipient,row} of insights.actions){
        const wanted=action==='card'?cards:(recipient??lead);
        const prior=handover&&wanted===handover.previous;
        const contact=contacts.get(wanted);
        const seatRequired=action==='card'||action==='technical'||action==='output'||!recipient;
        let eligible=!!contact&&(!seatRequired||contact.seats.includes(row.project));
        // A12 changes delivery only. Still check actual membership and Telegram linkage.
        const policyHold=!seatRequired&&wanted!==lead&&!allowDm(row.project);
        if(handover&&wanted===handover.worker)
          eligible=eligible&&!seatRequired&&row.assignee===wanted&&allowed.has(row.code);
        if(eligible&&!contact!.projects.includes(row.project))
          eligible=(await principal(contact!)).projectIds.includes(row.project);
        if(!eligible&&!prior)result.unreachable++;
        const target=eligible&&!prior&&!policyHold?wanted:lead;
        const reason=prior?(seatRequired?'authority':'owner'):eligible?action!:'access';
        const tasks=targets.get(target)??new Map<Advice,number[]>();
        tasks.set(reason,[...(tasks.get(reason)??[]),row.stt]);
        targets.set(target,tasks);
      }
      // Aggregate metadata only. A work assignment never changes through this channel.
      const limit=idleThreshold(),idle=idleWork(rows,day,limit);
      const watch=new Map<string,string[]>(),versions=new Map<string,string[]>();
      function add(user:string,line:string,version:string){
        const entries=watch.get(user)??[],receipts=versions.get(user)??[];
        entries.push(line);receipts.push(version);
        watch.set(user,entries);versions.set(user,receipts);
      }
      for(const [index,project] of projects.entries()){
        const current=rows.filter(r=>r.project===project);
        if(!current.length)continue;
        const entries=await watchProject(db,p,identity,project,current,day,limit);
        for(const {x,route:candidate,due,idle:days,reason,requester,alert} of entries){
          const route=allowDm(project)&&candidate?.id!==handover?.previous&&
            !(handover&&candidate?.id===handover.worker&&!allowed.size)?candidate:null;
          const delivery=reason==='W'&&!route?'A':reason;
          const tag=[index+1,x.source,x.code,requester?'R':'W',due,days,delivery].join(':');
          const version=hash([project,x.source,x.code,x.version,route?.id,day]);
          add(lead,tag,version);
          if(!alert||!route?.linked||route.id===lead)continue;
          const contact={user_id:route.id,telegram_id:route.linked,projects:[project],seats:[]};
          if(!(await principal(contact)).projectIds.includes(project))continue;
          contacts.set(route.id,contact);
          if(!targets.has(route.id))targets.set(route.id,new Map());
          add(route.id,tag,version);
        }
      }
      const notes:Note[]=[];
      for(const [recipient,tasks] of targets){
        const params:Record<string,string>={bu,date:day};
        if(recipient===lead){
          if(idle.idleDays)params.idleDays=idle.idleDays;
          if(idle.idleCard)params.idleCard=idle.idleCard;
          if(idle.idleReported)params.idleReported=idle.idleReported;
          const n=insights.count;
          params.stats=[insights.total,n('done'),n('late'),n('today'),n('missing'),n('card'),n('blocked'),n('evidence'),n('review'),n('linked'),n('stale')].join(',');
        }
        for(const [reason,stts] of tasks)params[reason]=stts.join(',');
        const alerts=watch.get(recipient);
        if(alerts?.length){
          // Bound the Telegram envelope. Keep all records visible in the scoped web view.
          alerts.sort((a,b)=>priority(a)-priority(b)||a.localeCompare(b));
          params.watch=alerts.slice(0,24).join(',');
          if(alerts.length>24)params.more=String(alerts.length-24);
        }
        const relevant=recipient===lead?rows:rows.filter(r=>Array.from(tasks.values()).some(x=>x.includes(r.stt)));
        // No source text, URLs, internal ids or evidence in Telegram. The version vector stays in the outbox only as a hash.
        const vector=relevant.map(r=>[r.id,r.version,r.project,r.domain,r.due,r.sourceDue]).sort();
        const revision=params.idleDays||params.idleCard||params.idleReported||params.watch
          ?hash([vector,params,versions.get(recipient)])
          :hash([vector,{...params,date:''}]);
        notes.push({recipient,telegram:contacts.get(recipient)!.telegram_id,bu,params,revision,day});
      }
      result.notes.push(...notes);
    }catch(error){
      result.held.push(bu);
      const known:Hold[]=['SCOPE','SEAT','COHORT','DOMAIN_UNCONFIRMED'];
      result.reasons[bu]=known.find(c=>error instanceof Error&&error.message==='PM_'+c)??'READ_FAILED';
    }
  }
  return result;
}

function priority(tag:string){
  const [, , , ,due,idle,reason]=tag.split(':');
  return reason==='M'?0:due==='L'?1:due==='T'?2:idle!=='0'?3:4;
}

const body=(n:Note)=>({params:n.params,pmRevision:n.revision});
const key=(n:Note)=>'pm.digest:'+n.bu+':'+n.recipient+':'+n.day;
export async function queueDigests(identity:IdentityService,run:PmRun,now:Date){
  if(!pmWindow(now))throw Error('PM_WINDOW');
  const day=vnParts(now).date;
  return identity.scope(async tx=>{
    let queued=0;
    for(const n of run.notes){
      if(n.day!==day)throw Error('PM_DAY');
      // One digest per user/BU/day. Silence unchanged digests for seven days. An unresolved send
      // remains visible to operators and is never repeated automatically.
      const sent=await tx.query(`INSERT INTO outbox_messages
        (tenant_id,event_id,event_type,trace_id,correlation_id,audience,target_chat_id,recipient_user_id,template,payload,dedupe_key)
        SELECT $1,$2,'pm.digest',$3,$4,'dm',$5,$6,'pm.digest',$7,$8
        WHERE NOT EXISTS(SELECT 1 FROM outbox_messages WHERE tenant_id=$1 AND template='pm.digest'
          AND recipient_user_id=$6 AND payload->'params'->>'bu'=$9 AND (state IN ('pending','leased','uncertain')
            OR (state='delivered' AND payload->>'pmRevision'=$10 AND payload->'params'->>'date'>$11)))
        ON CONFLICT(tenant_id,dedupe_key) DO NOTHING RETURNING id`,
        [identity.tenantId,randomUUID(),randomUUID(),randomUUID(),n.telegram,n.recipient,JSON.stringify(body(n)),key(n),
         n.bu,n.revision,addDays(day,-7)]);
      queued+=sent.rows.length;
    }
    return {queued,suppressed:run.notes.length-queued};
  });
}

// Reproject once per pull after the lease, before returning any delivery to the gateway.
// Old days, moved tasks, a changed seat/Telegram link, a stopped schedule or altered params never go out.
export function confirmPm(run:PmRun,delivery:PmDelivery,now:Date){
  return pmWindow(now)&&run.notes.some(n=>n.day===vnParts(now).date&&n.recipient===delivery.recipient_user_id&&
    n.telegram===delivery.target_chat_id&&isDeepStrictEqual(body(n),delivery.payload));
}
export async function currentPm(db:Database,identity:IdentityService,now:Date) {
  if(process.env.LIBETECH_PM_SEND!=='1'||!pmWindow(now))return null;
  return planDigests(db,identity,now,await configuration(identity.tenantId));
}
