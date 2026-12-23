import {spawnSync} from 'node:child_process';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {mkdtemp,readFile,rm,writeFile} from 'node:fs/promises';
import {mapDomain} from './slice3-fixtures';
import {IdentityService} from '../src/server/identity';
import {OutboxService} from '../src/server/outbox';
import {intakePrincipalId} from './slice2-fixtures';
import {planDigests,queueDigests,routesSchema,confirmPm} from '../src/server/pm-digest';
import {expect,test,vi} from 'vitest';
import {randomUUID} from 'node:crypto';
import {ids} from '../src/server/identities';
import {assertIsolated,type Harness,native,openHarness} from './slice1-db';
import {pm,seedSlice1} from './slice1-fixtures';
import {approver,reviewer,seedMembers} from './slice3-fixtures';
import {envelope,projectIds,row8,seedImport,SHEET,SOURCE_KEY,tech} from './sheet-import-fixtures';
import {SheetImportService} from '../src/server/sheet-import';
import {WorkRequestService} from '../src/server/work-requests';
import type {ProgressItem} from '../src/server/bom-progress';
import {digest,planSchema} from '../src/server/bom-plan';
import {Commitments,idleWork,idleThreshold} from '../src/server/pm-commitments';

test('idle age uses local calendar, excludes done/linked, resets and only fires strictly after N',()=>{
  const row={state:'doing',stt:7,updatedAt:'2026-12-16T17:30:00Z'} as ProgressItem;
  expect(idleThreshold('3')).toBe(3);
  expect(()=>idleThreshold('0')).toThrow();
  expect(idleWork([row],'2026-12-20',3)).toBe('');
  expect(idleWork([row],'2026-12-21',3)).toBe('7=4');
  expect(idleWork([{...row,reported:'Hoàn thành'},{...row,route:'lbros'},{...row,external:true}],'2026-12-21',1)).toBe('');
  expect(idleWork([{...row,state:'done'},{...row,card:'ref'},{...row,updatedAt:'2026-12-21T00:30:00Z'}],'2026-12-21',1)).toBe('');
});

async function seedCohort(h:Harness){
    await h.reset();await seedSlice1(h);await seedMembers(h);await seedImport(h);
    const seats=[pm,reviewer,approver];
    const projects=Object.entries({LBRC:projectIds.lbrc,XECA:projectIds.xeca,'IBS HI':projectIds.ibs}).map(([buLabel,projectId])=>({buLabel,projectId}));
    const actor={...pm,projectIds:projects.map(p=>p.projectId),grants:projects.map(p=>({projectId:p.projectId,role:'manager' as const,reportPermissions:[]}))};
    const sv=new Map<string,string>();
    for(const [i,p] of seats.entries()){
      await h.operator.query('INSERT INTO identity.telegram_links(tenant_id,user_id,telegram_id) VALUES($1,$2,$3)',[ids.tenant,p.id,String(9110000000+i)]);
    }
    for(const {projectId:pid} of projects){
      for(const p of seats)await h.operator.query('INSERT INTO identity.memberships(tenant_id,user_id,project_id,project_role) VALUES($1,$2,$3,$4)',[ids.tenant,p.id,pid,p.role]);
      await h.operator.query('INSERT INTO bom_scopes(tenant_id,project_id,seat_ids,enabled) VALUES($1,$2,$3,true)',[ids.tenant,pid,seats.map(x=>x.id)]);
      const id=randomUUID();sv.set(pid,id);
      await h.operator.query(`INSERT INTO services(id,tenant_id,project_id,name,owner,repository,environment)
        VALUES($1,$2,$3,'Test','Team','fixture/test','test')`,[id,ids.tenant,pid]);
    }
    for(const p of seats)await h.operator.query('INSERT INTO identity.tech_roster(tenant_id,user_id) VALUES($1,$2)',[ids.tenant,p.id]);
    await h.operator.query('INSERT INTO identity.telegram_links(tenant_id,user_id,telegram_id) VALUES($1,$2,$3)',[ids.tenant,tech.id,'9110000010']);
    const labels=Array.from({length:48},(_,i)=>i<21?'LBRC':i<29?'XECA':'IBS HI');
    const title=(i:number)=>'Đầu việc thử TEST'+(500+i);
    const rows=labels.map((bu,i)=>{
      const n=i+1,done=n<=15||n>=22&&n<=28||n===30;
      return {stt:n,code:'TEST'+(500+n),titleHash:digest(title(n)),bu,
        reported:done?'Hoàn thành':'Đang triển khai',sourceDue:n===44||n===21?'2026-11-13':null,
        priority:n===44,checkOwner:n===44,route:[17,18,19,20,21,29].includes(n)?'lbros':n===16?'internal':'classify',card:n===21?'IT-TEST-2026-0036':null};
    });
    const plan=planSchema.parse({sourceId:SOURCE_KEY,sheet:SHEET,gid:'123',observedAt:'2026-12-17T12:00:00Z',rows});
    const env=envelope(rows.map(r=>row8({title:title(r.stt),bu:r.bu,stt:String(r.stt),status:r.reported,due:r.stt===44?'13/11/2026':''})));
    const imp=new SheetImportService(h.db),pre=await imp.preview(tech,{...env,projects});
    await imp.commit(tech,{...env,projects,previewDigest:pre.previewDigest,requestKey:randomUUID(),owners:[]});
    const source=async()=>JSON.stringify((await h.operator.query('SELECT * FROM work_import_rows ORDER BY stt')).rows);
    const before=await source(),service=new WorkRequestService(h.db);
    const reqs=await h.operator.query<{id:string;project_id:string}>('SELECT id,project_id FROM work_requests');
    expect(reqs.rows).toHaveLength(48);
    for(const r of reqs.rows)await service.decide(actor,r.id,{decision:'approve',expectedVersion:1,serviceId:sv.get(r.project_id),assigneeId:tech.id,code:null,note:'Đã kiểm thử.'},randomUUID());

    const identity=new IdentityService(h.operator,ids.tenant);
    await mapDomain(h,projectIds.lbrc,'LIBERICO_BU');
    await mapDomain(h,projectIds.xeca,'XECA');
    await mapDomain(h,projectIds.ibs,'IBS_HI');
    const project=projectIds.ibs;
    const at=new Date('2026-12-21T01:30:00Z'),tomorrow=new Date('2026-12-22T01:30:00Z');
    const ledger=new Commitments(h.db,async()=>plan,()=>at);
    const route=(id:string)=>({lead:pm.id,cards:pm.id,projects:[id]});
    const basic={LBRC:route(projectIds.lbrc),XECA:route(projectIds.xeca),'IBS HI':route(project)};
    const enabled={...basic,'IBS HI':{...basic['IBS HI'],workerDmProjects:[project]}};
    const run=(now=at,config=enabled)=>planDigests(h.db,identity,now,{plan,routes:routesSchema.parse(config)});
    const silent=(now=at)=>planDigests(h.db,identity,now,{plan,routes:routesSchema.parse(basic)});
    expect(()=>routesSchema.parse({...basic,'IBS HI':{...route(project),workerDmProjects:[projectIds.lbrc]}})).toThrow();
    const x={source:'DEMO',code:'QA-001',worker:tech.name,holder:{side:'worker',name:tech.name},
      due:'2026-12-18',changedOn:'2026-12-16',sourceUrl:'https://docs.google.com/document/d/fixture-one',stt:31};
    const requester={...x,code:'QA-002',due:'2026-12-21',holder:{side:'requester',name:'Điều phối mẫu'}};
    const mismatch={...x,worker:pm.name,holder:{side:'worker',name:pm.name},code:'QA-003'};
    const batch=[x,requester,mismatch];
    const read=(rows:unknown[],more={})=>ledger.import(actor,{project,rows,...more},randomUUID(),enabled);
    const apply=async(rows:unknown[],which=project)=>{
      const input={project:which,rows};
      const preview=await ledger.import(actor,input,randomUUID(),enabled);
      return ledger.import(actor,{...input,expected:preview.snapshot,confirmLinks:true},randomUUID(),enabled);
    };
    await h.operator.query("INSERT INTO identity.memberships(tenant_id,user_id,project_id,project_role) VALUES($1,$2,$3,'engineer')",[ids.tenant,tech.id,project]);
    const find=(r:Awaited<ReturnType<typeof run>>,user:string)=>r.notes.find(n=>n.bu==='IBS HI'&&n.recipient===user);
    return {actor,project,plan,at,tomorrow,ledger,basic,run,silent,x,requester,mismatch,batch,read,apply,source,before,identity,find,route};
}

test('project commitments keep revisions, separate requester, recheck delivery and leave the source and assignments alone',async()=>{
  const h=await openHarness();
  try{
    const {actor,project,at,tomorrow,ledger,basic,run,silent,x,requester,mismatch,batch,read,apply,source,before,identity,find,route}=await seedCohort(h);
    await expect(ledger.list(tech,project)).rejects.toMatchObject({code:'SCOPE_DENIED'});
    await expect(read([{...x,content:'not a field'}])).rejects.toThrow();
    await expect(read([{...x,sourceUrl:'https://docs.google.com/test?data=1'}])).rejects.toThrow();
    await expect(read([{...x,stt:1}])).rejects.toMatchObject({code:'INVALID_EXTRACT'});
    await expect(read([x,x])).rejects.toThrow();
    const wrong={...basic,'IBS HI':{...route(project),lead:approver.id}};
    await expect(ledger.import(actor,{project,rows:batch},randomUUID(),wrong)).rejects.toMatchObject({code:'SCOPE_DENIED'});
    const preview=await read(batch);
    expect(await ledger.list(actor,project)).toEqual([]);
    await expect(read(batch,{expected:preview.snapshot})).rejects.toMatchObject({code:'LINK_CONFIRM'});
    expect((await apply(batch)).changes).toBe(3);
    await expect(read(batch,{expected:preview.snapshot,confirmLinks:true})).rejects.toMatchObject({code:'REVISION_CONFLICT'});
    expect((await apply(batch)).changes).toBe(0);
    expect((await ledger.list(actor,project))).toHaveLength(3);
    const moved={...x,due:'2026-12-19',changedOn:'2026-12-17'};
    expect((await read([moved])).preview[0].moves).toBe(1);
    expect((await apply([moved])).changes).toBe(1);
    expect((await apply([moved])).changes).toBe(0);
    await expect(read([x])).rejects.toMatchObject({code:'STALE_EXTRACT'});
    const clear=await read([{...moved,stt:null}]);
    expect(clear.links).toEqual([31]);
    await expect(read([{...moved,stt:null}],{expected:clear.snapshot})).rejects.toMatchObject({code:'LINK_CONFIRM'});
    const waiting={...moved,code:'QA-004',changedOn:'2026-12-21',stt:null};
    await apply([waiting]);
    const history=await h.operator.query<{payload:{due:string;moves:number}}>("SELECT payload FROM registry_events WHERE project_id=$1 AND kind='pm_commitment_revision' AND payload->>'code'='QA-001' ORDER BY (payload->>'version')::int",[project]);
    expect(history.rows.map(r=>[r.payload.due,r.payload.moves])).toEqual([[x.due,0],[moved.due,1]]);
    expect((await apply([{...x,stt:null}],projectIds.xeca)).changes).toBe(1);
    expect(await ledger.list(actor,projectIds.xeca)).toHaveLength(1);
    const fixture=JSON.parse(await readFile('docs/templates/pm-commitments.example.json','utf8'));
    expect((await read(fixture)).changes).toBe(2);
    const restricted=await silent();
    expect(restricted.held).toEqual([]);
    expect(find(restricted,tech.id)).toBeUndefined();
    expect(find(restricted,pm.id)?.params.watch).toContain('QA-001:W:L:4:A');
    const first=await run();
    expect(first.held).toEqual([]);
    const lead=find(first,pm.id)!,worker=find(first,tech.id)!;
    expect(lead.params.watch).toContain('QA-002:R:T:5:R');
    expect(lead.params.watch).toContain('QA-003:W:L:5:M');
    expect(worker.params.watch).toContain('1:DEMO:QA-001:W:L:4:W');
    expect(worker.params.watch).not.toMatch(/QA-002|QA-003/);
    expect(JSON.stringify(worker.params)).not.toMatch(/https|fixture|Điều phối mẫu|Tech thử/);
    const probe={recipient_user_id:worker.recipient,target_chat_id:worker.telegram,payload:{params:worker.params,pmRevision:worker.revision}};
    expect(confirmPm(restricted,probe,at)).toBe(false);
    expect(confirmPm(first,probe,at)).toBe(true);
    expect((await queueDigests(identity,{...first,notes:[lead,worker]},at)).queued).toBe(2);
    expect((await queueDigests(identity,{...first,notes:[lead,worker]},at)).queued).toBe(0);
    await h.operator.query("UPDATE identity.memberships SET project_role='viewer' WHERE project_id=$1 AND user_id=$2",[project,tech.id]);
    expect(confirmPm(await run(),probe,at)).toBe(false);
    const outbox=new OutboxService(h.operator,identity,{id:intakePrincipalId,tenantId:ids.tenant,projectIds:[ids.sales]},false,undefined,()=>at,()=>run());
    const sent=await outbox.pull({limit:10});
    expect(sent.deliveries).toHaveLength(0);
    expect(sent.counts.dead).toBe(2);
    await h.operator.query("UPDATE identity.memberships SET project_role='engineer' WHERE project_id=$1 AND user_id=$2",[project,tech.id]);
    await apply([{...moved,changedOn:'2026-12-21'},{...requester,changedOn:'2026-12-21'},{...mismatch,changedOn:'2026-12-21'}]);
    const following=await run(tomorrow);
    expect(find(following,pm.id)?.params.watch).toContain('QA-001:W:L:0:W');
    expect((await queueDigests(identity,{...following,notes:[find(following,pm.id)!]},tomorrow)).queued).toBe(1);
    const out=new OutboxService(h.operator,identity,{id:intakePrincipalId,tenantId:ids.tenant,projectIds:[ids.sales]},false,undefined,()=>tomorrow,()=>run(tomorrow));
    const d=(await out.pull({limit:10})).deliveries[0];
    expect((await out.report({receipts:[{outboxId:d.outboxId,attemptNo:d.attemptNo,leaseToken:d.leaseToken,phase:'send',outcome:'delivered',telegramMessageId:'77',reportedAt:new Date().toISOString()}]})).accepted).toBe(1);
    const day3=new Date('2026-12-23T01:30:00Z'),again=await run(day3);
    expect(find(again,pm.id)?.params.watch).toContain('QA-001:W:L:0:W');
    expect(find(again,pm.id)?.params.watch).toBe(find(following,pm.id)?.params.watch);
    expect((await queueDigests(identity,{...again,notes:[find(again,pm.id)!]},day3)).queued).toBe(1);
    await h.operator.query('DELETE FROM identity.telegram_links WHERE user_id=$1',[tech.id]);
    expect(find(await run(),tech.id)).toBeUndefined();
    // A project with no commitments still repeats idle items once per working day.
    const future=new Date(Math.max(Date.now(),day3.getTime())+10*86400000);
    future.setUTCHours(1,30,0,0);
    while([0,5,6].includes(future.getUTCDay()))future.setUTCDate(future.getUTCDate()+1);
    const idleLead=async(day:Date)=>{
      const runAt=await run(day);
      const note=runAt.notes.find(n=>n.bu==='LBRC'&&n.recipient===pm.id)!;
      expect(note.params.watch).toBeUndefined();
      expect(note.params.idleDays).toMatch(/^16=\d+$/);
      return {...runAt,notes:[note]};
    };
    const idleRun=await idleLead(future);
    expect((await queueDigests(identity,idleRun,future)).queued).toBe(1);
    const idleOut=new OutboxService(h.operator,identity,{id:intakePrincipalId,tenantId:ids.tenant,projectIds:[ids.sales]},false,undefined,()=>future,()=>run(future));
    const delivery=(await idleOut.pull({limit:10})).deliveries.find(d=>d.envelope.payload.params.bu==='LBRC')!;
    expect((await idleOut.report({receipts:[{outboxId:delivery.outboxId,attemptNo:delivery.attemptNo,leaseToken:delivery.leaseToken,
      phase:'send',outcome:'delivered',telegramMessageId:'78',reportedAt:new Date().toISOString()}]})).accepted).toBe(1);
    expect((await queueDigests(identity,idleRun,future)).queued).toBe(0);
    const after=new Date(future.getTime()+86400000);
    expect((await queueDigests(identity,await idleLead(after),after)).queued).toBe(1);
    expect(await source()).toBe(before);
    expect((await h.operator.query('SELECT id FROM work_items WHERE assignee_id=$1',[tech.id])).rows).toHaveLength(48);
  }finally{vi.unstubAllEnvs();await h.reset();await h.close();}
},60000);

test('closing and cancelling stop alerts, keep history and require a fresh preview to reopen',async()=>{
  const h=await openHarness();
  try{
    const {actor,project,at,tomorrow,ledger,run,x,read,apply,source,before,find}=await seedCohort(h);
    const second={...x,code:'QA-005',stt:null};
    // Read an event written before the status fields existed, without a migration.
    await h.operator.query(`INSERT INTO registry_events
      (tenant_id,project_id,entity_type,entity_id,actor_id,kind,command_key,payload)
      VALUES($1,$2,'project_profile',$2,$3,'pm_commitment_revision',$4,$5)`,
      [ids.tenant,project,actor.id,randomUUID(),JSON.stringify({...second,moves:0,version:1})]);
    expect((await apply([x,second])).unchanged).toBe(1);
    const initial=await run(),worker=find(initial,tech.id)!;
    expect(worker.params.watch).toContain('QA-001:W:L:5:W');
    const probe={recipient_user_id:worker.recipient,target_chat_id:worker.telegram,payload:{params:worker.params,pmRevision:worker.revision}};
    expect(confirmPm(initial,probe,at)).toBe(true);
    const end={changedOn:'2026-12-20',closedOn:'2026-12-20'};
    const closed={...x,...end,status:'closed'},cancelled={...second,...end,status:'cancelled'};
    const rows=[closed,cancelled];
    for(const invalid of [{...closed,status:'open'},{...cancelled,closedOn:null},{...closed,closedOn:'2026-12-21'}])
      await expect(read([invalid])).rejects.toThrow();
    const preview=await read(rows);
    expect(preview.preview.map(r=>[r.status,r.closedOn,r.version])).toEqual([['closed',end.closedOn,2],['cancelled',end.closedOn,2]]);
    expect((await ledger.list(actor,project)).map(r=>r.status)).toEqual(['open','open']);
    await expect(read(rows,{expected:preview.snapshot})).rejects.toMatchObject({code:'LINK_CONFIRM'});
    await apply([{...second,changedOn:'2026-12-17'}]);
    await expect(read(rows,{expected:preview.snapshot,confirmLinks:true})).rejects.toMatchObject({code:'REVISION_CONFLICT'});
    expect((await apply(rows)).changes).toBe(2);
    expect((await apply(rows)).unchanged).toBe(2);
    expect((await ledger.list(actor,project)).map(r=>[r.status,r.version])).toEqual([['closed',2],['cancelled',3]]);
    expect(confirmPm(await run(),probe,at)).toBe(false);
    for(const day of [tomorrow,new Date('2027-01-20T01:30:00Z')]){
      const stopped=await run(day);
      expect(stopped.held).toEqual([]);
      expect(find(stopped,pm.id)!.params.watch).toBeUndefined();
      expect(find(stopped,tech.id)).toBeUndefined();
    }
    await expect(read([{...x,changedOn:'2026-12-21'}])).rejects.toMatchObject({code:'STATUS_REQUIRED'});
    const reopen={...x,changedOn:'2026-12-21',status:'open',closedOn:null};
    expect((await apply([reopen])).changes).toBe(1);
    expect((await apply([reopen])).changes).toBe(0);
    const resumed=await run(tomorrow);
    for(const id of [tech.id,pm.id]){
      const params=find(resumed,id)!.params;
      expect(params.watch).toContain('QA-001:W:L:0:W');
      expect(params.watch).not.toContain('QA-005');
    }
    const history=await h.operator.query(`SELECT payload->>'status' status FROM registry_events WHERE project_id=$1
      AND kind='pm_commitment_revision' AND payload->>'code'='QA-001' ORDER BY (payload->>'version')::int`,[project]);
    expect(history.rows.map(r=>r.status)).toEqual(['open','closed','open']);
    expect(await source()).toBe(before);
  }finally{await h.reset();await h.close();}
},60000);

async function actionable(h:Harness,project:string,due:string|null='2026-12-18'){
  const changed=await h.operator.query<{id:string;version:number}>(`UPDATE work_items SET due_at=$2,
    state='doing',version=version+1 WHERE project_id=$1 AND code IN ('TEST531','TEST532') RETURNING id,version`,[project,due&&due+'T10:00:00Z']);
  expect(changed.rows).toHaveLength(2);
  for(const row of changed.rows){
    const command={action:'progress',state:'doing',due,reason:null,proof:null,ownerConfirmed:true};
    await h.operator.query(`INSERT INTO audit_events(tenant_id,project_id,work_id,actor_id,kind,payload)
      VALUES($1,$2,$3,$4,'bom_progress',$5)`,[ids.tenant,project,row.id,pm.id,JSON.stringify({version:row.version,command})]);
  }
}

test('A12 reroutes overdue actions to the coordinator but still reports revoked access and a missing Telegram link',async()=>{
  const h=await openHarness();
  try{
    const {project,run,silent,find}=await seedCohort(h);
    await actionable(h,project);
    const off=await silent(),on=await run();
    for(const result of [off,on]){
      expect(result.held).toEqual([]);
      expect(result.unreachable).toBe(0);
      expect(find(result,pm.id)!.params.access).toBeUndefined();
    }
    expect(find(off,tech.id)).toBeUndefined();
    expect(find(off,pm.id)!.params.late).toBe('31,32');
    expect(find(on,tech.id)!.params.late).toBe('31,32');
    expect(find(on,pm.id)!.params.late).toBeUndefined();
    await h.operator.query('DELETE FROM identity.tech_roster WHERE user_id=$1',[tech.id]);
    const revoked=await silent();
    await h.operator.query('INSERT INTO identity.tech_roster(tenant_id,user_id) VALUES($1,$2)',[ids.tenant,tech.id]);
    await h.operator.query('DELETE FROM identity.telegram_links WHERE user_id=$1',[tech.id]);
    for(const result of [revoked,await silent(),await run()]){
      expect(result.unreachable).toBeGreaterThanOrEqual(2);
      expect(find(result,pm.id)!.params.access).toBe('31,32');
      expect(find(result,pm.id)!.params.late).toBeUndefined();
      expect(find(result,tech.id)).toBeUndefined();
    }
  }finally{await h.reset();await h.close();}
},60000);

test('A12 keeps the original due today, missing date and stale actions',async()=>{
  const h=await openHarness();
  try{
    const {project,at,run,silent,find}=await seedCohort(h);
    const later=new Date(Math.max(Date.now(),at.getTime())+14*86400000);
    later.setUTCHours(1,30,0,0);
    const future=new Date(later.getTime()+10*86400000).toISOString().slice(0,10);
    for(const [action,due,when] of [['today','2026-12-21',at],['missing',null,at],['stale',future,later]] as const){
      await actionable(h,project,due);
      const off=await silent(when),on=await run(when);
      expect(off.held).toEqual([]);
      expect(off.unreachable).toBe(0);
      expect(find(off,tech.id)).toBeUndefined();
      expect(find(off,pm.id)!.params[action]).toBe('31,32');
      expect(find(on,tech.id)!.params[action]).toBe('31,32');
    }
  }finally{await h.reset();await h.close();}
},60000);

test.skipIf(!native||!process.env.SLICE1_WEB_DATABASE_URL)('A12 preview and queue exit 0 with restricted PostgreSQL logins',async()=>{
  const h=await openHarness();
  const dir=await mkdtemp(join(tmpdir(),'pm-cli-'));
  const role='pm_test_'+randomUUID().replaceAll('-','');
  try{
    const {project,plan,basic,at}=await seedCohort(h);
    await actionable(h,project);
    const web=process.env.SLICE1_WEB_DATABASE_URL!;
    assertIsolated(process.env.SLICE1_TEST_DATABASE_URL!,web);
    const auth=new URL(web);
    auth.username=role;
    auth.password=randomUUID();
    await h.operator.query(`CREATE ROLE ${role} LOGIN NOINHERIT IN ROLE libetech_identity PASSWORD '${auth.password}'`);
    const routesFile=join(dir,'routes.json'),planFile=join(dir,'plan.json');
    await writeFile(routesFile,JSON.stringify(basic));
    await writeFile(planFile,JSON.stringify(plan));
    // Freeze only the child CLI's calendar. It can enqueue local rows but never starts a delivery worker.
    const clock=`import {mock} from 'node:test';mock.timers.enable({apis:['Date'],now:${at.getTime()}})`;
    for(const mode of ['--preview','--queue']){
      const proc=spawnSync(process.execPath,['--import','tsx','--import','data:text/javascript,'+encodeURIComponent(clock),
        'scripts/pm-digest.ts',mode],{encoding:'utf8',timeout:15000,env:{
          NODE_ENV:'test',PATH:process.env.PATH,DATABASE_URL:web,IDENTITY_DATABASE_URL:auth.href,LIBETECH_TENANT_ID:ids.tenant,
          LIBETECH_PM_SEND:'1',LIBETECH_PM_ROUTES_FILE:routesFile,LIBETECH_PM_ROUTES_SHA256:digest(JSON.stringify(basic)),
          LIBETECH_BOM_PLAN_FILE:planFile,LIBETECH_BOM_PLAN_SHA256:digest(JSON.stringify(plan))
        }});
      expect(proc.status).toBe(0);
      const result=JSON.parse(proc.stdout);
      expect(result).toMatchObject({event:'pm_run',mode,unreachable:0,held:[]});
      if(mode==='--preview')expect(result.queued).toBe(0);
      else expect(result.queued).toBeGreaterThan(0);
    }
    const notes=await h.operator.query(`SELECT recipient_user_id,payload->'params' params FROM outbox_messages
      WHERE template='pm.digest' AND payload->'params'->>'bu'='IBS HI'`);
    expect(notes.rows).toHaveLength(1);
    expect(notes.rows[0]).toMatchObject({recipient_user_id:pm.id,params:{late:'31,32'}});
  }finally{
    await h.operator.query('DROP ROLE IF EXISTS '+role);
    await rm(dir,{recursive:true,force:true});
    await h.reset();await h.close();
  }
},60000);
