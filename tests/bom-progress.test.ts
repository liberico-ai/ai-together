import {afterAll,beforeAll,beforeEach,expect,test,vi} from 'vitest';
import {randomUUID} from 'node:crypto';
import {openHarness,type Harness} from './slice1-db';
import {bot,member,pm,seedSlice1,viewer} from './slice1-fixtures';
import {approver,reviewer,seedMembers,mapDomain} from './slice3-fixtures';
import {envelope,projectIds,row8,seedImport,SHEET,SOURCE_KEY} from './sheet-import-fixtures';
import {ids} from '../src/server/identities';
import {SheetImportService} from '../src/server/sheet-import';
import {WorkRequestService} from '../src/server/work-requests';
import {WorkService} from '../src/server/service';
import {digest,planSchema,readPlan,type ReviewPlan} from '../src/server/bom-plan';
import {ProgressService} from '../src/server/bom-progress';

let h:Harness,plan:ReviewPlan,workId:string;
const svc=()=>new ProgressService(h.db,async()=>plan);
const view=async()=> (await svc().list(pm))[0];
const proof='https://docs.google.com/document/d/test-review';
const basic=()=>({workId,expectedVersion:1,confirmed:true,snapshot:digest(JSON.stringify(plan))});
const progress=()=>({...basic(),action:'progress',internal:true,ownerConfirmed:true,state:'doing',next:'test',due:'2099-12-23',reason:null,proof});
const handoff=()=>({...basic(),action:'handoff',internal:true,ownerConfirmed:true,technical:reviewer.id,business:approver.id,
  mandate:proof,criteria:proof+'/spec',techProof:proof+'/ci',uatProof:proof+'/uat',artifact:{type:'code',sha:'a'.repeat(40)}});
const createPlan=()=>planSchema.parse({sourceId:SOURCE_KEY,sheet:SHEET,gid:'123',observedAt:'2026-12-17T12:00:00Z',
 rows:[{stt:1,code:'TEST1601',titleHash:digest('Việc thử cho BoM TEST1601'),bu:'LBRC',reported:'Hoàn thành',sourceDue:null,
  priority:false,checkOwner:false,route:'classify',card:null}]});
beforeAll(async()=>{h=await openHarness();});
afterAll(async()=>{await h.close();});
beforeEach(async()=>{
  if(!h.native){await h.close();h=await openHarness();}
  await h.reset();await seedSlice1(h);await seedMembers(h);await seedImport(h);
  for(const [i,p] of [pm,reviewer,approver].entries())
    await h.operator.query('INSERT INTO identity.telegram_links(tenant_id,user_id,telegram_id) VALUES($1,$2,$3) ON CONFLICT DO NOTHING',[ids.tenant,p.id,String(9100123400+i)]);
  await h.operator.query('INSERT INTO bom_scopes(tenant_id,project_id,seat_ids,enabled) VALUES($1,$2,$3,true)',[ids.tenant,ids.sales,[pm.id,reviewer.id,approver.id]]);
  const imp=new SheetImportService(h.db);
  const env=envelope([row8({title:'Việc thử cho BoM TEST1601',owner:'Người thực hiện',status:'Hoàn thành',due:''})]);
  const projects=[{buLabel:'LBRC',projectId:ids.sales},{buLabel:'XECA',projectId:projectIds.xeca},{buLabel:'IBS HI',projectId:projectIds.ibs}];
  const owners=[{text:'Người thực hiện',projectId:ids.sales,userId:member.id}];
  const pre=await imp.preview(pm,{...env,projects,owners});
  await imp.commit(pm,{...env,projects,owners,previewDigest:pre.previewDigest,requestKey:randomUUID()});
  const req=(await h.operator.query<{id:string;version:number}>('SELECT id,version FROM work_requests')).rows[0];
  const ok=await new WorkRequestService(h.db).decide(reviewer,req.id,{decision:'approve',expectedVersion:req.version,serviceId:ids.salesService,code:null,note:'Đã kiểm và đồng ý.'},randomUUID());
  workId=ok.work!.id;plan=createPlan();
});
test('approved imports only, origin status is not an acceptance, no read or write outside current seats',async()=>{
  expect(await view()).toMatchObject({code:'TEST1601',state:'planned',reported:'Hoàn thành',handoff:null,receiptCount:0});
  expect(await svc().list(viewer)).toEqual([]);
  expect(await svc().list({...pm,tenantId:ids.otherTenant})).toEqual([]);
  expect(await svc().list({...pm,projectIds:[ids.transport]})).toEqual([]);
  await expect(svc().command(member,progress(),randomUUID())).rejects.toMatchObject({code:'SCOPE_DENIED'});
  await expect(svc().list(bot)).rejects.toMatchObject({code:'SCOPE_DENIED'});
  await expect(svc().command(pm,{...progress(),assigneeId:pm.id},randomUUID())).rejects.toThrow();
  await h.operator.query('DELETE FROM identity.telegram_links WHERE user_id=$1',[pm.id]);
  await expect(svc().command(pm,progress(),randomUUID())).rejects.toMatchObject({code:'SCOPE_DENIED'});
});
test('priority requires a reference, date or explicit reason, no retrospective dates, no direct change of assignee',async()=>{
  Object.assign(plan.rows[0],{priority:true,checkOwner:true});
  await expect(svc().command(pm,handoff(),randomUUID())).rejects.toMatchObject({code:'OWNER_CHECK'});
  for(const [patch,code] of [[{proof:null},'OWNER_PROOF_REQUIRED'],[{due:null},'SCHEDULE_REQUIRED'],[{due:'2020-02-02'},'PAST_DUE']] as const)
    await expect(svc().command(pm,{...progress(),...patch},randomUUID())).rejects.toMatchObject({code});
  const key=randomUUID(),result=await svc().command(pm,progress(),key);
  expect(await svc().command(pm,progress(),key)).toEqual(result);
  expect(await view()).toMatchObject({assignee:member.id,version:2,due:'2099-12-23',state:'doing',ownerCheck:false,receiptCount:1});
  await expect(svc().command(pm,{...progress(),next:'wait'},key)).rejects.toMatchObject({code:'IDEMPOTENCY_CONFLICT'});
  await svc().command(pm,{...progress(),expectedVersion:2,due:null,reason:'dependency',state:'blocked'},randomUUID());
  expect(await view()).toMatchObject({due:'2099-12-23',state:'blocked',receiptCount:2});
});
test('two BoM members on the same version yield only one effective receipt',async()=>{
  const out=await Promise.allSettled([pm,approver].map(person=>svc().command(person,progress(),randomUUID())));
  expect(out.filter(x=>x.status==='fulfilled')).toHaveLength(1);
  expect(out.find(x=>x.status==='rejected')).toMatchObject({reason:{code:'VERSION_CONFLICT'}});
  expect((await view()).receiptCount).toBe(1);
});
test('external item has only a card reference, with no duplicated state, including the original editor',async()=>{
  plan.rows[0].route='lbros';
  await expect(svc().command(pm,progress(),randomUUID())).rejects.toMatchObject({code:'LBROS_ONLY'});
  const data={...basic(),action:'link',card:'IT-TEST-2026-0001'};
  await expect(svc().command(pm,{...data,card:'https://other.example'},randomUUID())).rejects.toThrow();
  await expect(svc().command(pm,{...data,state:'done'},randomUUID())).rejects.toThrow();
  await svc().command(pm,data,randomUUID());
  expect(await view()).toMatchObject({card:data.card,state:'planned',due:null,version:2});
  await expect(new WorkService(h.db).command(member,workId,{kind:'transition',state:'doing',note:'Thử cập nhật',expectedVersion:2},randomUUID())).rejects.toMatchObject({code:'LBROS_ONLY'});
  await expect(svc().command(pm,{...handoff(),expectedVersion:2},randomUUID())).rejects.toMatchObject({code:'LBROS_ONLY'});
});
test('two separate people sign the exact handoff, technical first, with no self delegation or stale submission',async()=>{
  await expect(svc().command(pm,{...handoff(),technical:pm.id},randomUUID())).rejects.toMatchObject({code:'INDEPENDENT_REVIEW'});
  await expect(svc().command(pm,{...handoff(),technical:member.id},randomUUID())).rejects.toMatchObject({code:'INDEPENDENT_REVIEW'});
  const r=await svc().command(pm,handoff(),randomUUID());
  const sign={...basic(),expectedVersion:2,action:'accept',stage:'technical',handoff:r.receiptId};
  await expect(svc().command(pm,sign,randomUUID())).rejects.toMatchObject({code:'WRONG_ACCEPTOR'});
  await expect(svc().command(approver,{...sign,stage:'business'},randomUUID())).rejects.toMatchObject({code:'REVIEW_ORDER'});
  await svc().command(reviewer,sign,randomUUID());
  expect(await view()).toMatchObject({state:'review',handoff:{techOK:true,businessOK:false}});
  await expect(svc().command(approver,{...sign,stage:'business'},randomUUID())).rejects.toMatchObject({code:'VERSION_CONFLICT'});
  await svc().command(approver,{...sign,stage:'business',expectedVersion:3},randomUUID());
  expect(await view()).toMatchObject({state:'done',receiptCount:3});
  const detail=await new WorkService(h.db).detail(pm,workId);
  expect(detail.acceptance).toEqual({technical:true,business:true});
  expect(detail.evidence.map(e=>e.kind).sort()).toEqual(['checks','uat']);
});
test('document digest survives a return, outdated links and stale revisions cannot be signed',async()=>{
  const doc={...handoff(),artifact:{type:'document',sha:'b'.repeat(64)}};
  const r=await svc().command(pm,doc,randomUUID());
  await svc().command(reviewer,{...basic(),expectedVersion:2,action:'return',handoff:r.receiptId,reason:'evidence'},randomUUID());
  expect(await view()).toMatchObject({state:'doing',handoff:null});
  const again=await svc().command(pm,{...doc,expectedVersion:3},randomUUID());
  const sign={...basic(),expectedVersion:4,action:'accept',stage:'technical',handoff:r.receiptId};
  await expect(svc().command(reviewer,sign,randomUUID())).rejects.toMatchObject({code:'HANDOFF_CHANGED'});
  await svc().command(reviewer,{...sign,handoff:again.receiptId},randomUUID());
  await svc().command(approver,{...sign,handoff:again.receiptId,expectedVersion:5,stage:'business'},randomUUID());
  expect(await view()).toMatchObject({state:'done',handoff:{artifact:doc.artifact}});
  expect((await new WorkService(h.db).detail(pm,workId)).work.source_sha).toBeNull();
});
test('IBS mapping hides title, snapshot change and an outside host are refused',async()=>{
  await mapDomain(h,ids.sales,'IBS_HI');
  expect(JSON.stringify(await view())).not.toContain('Việc thử cho BoM');
  await expect(svc().command(pm,{...progress(),proof:'https://outside.example/path'},randomUUID())).rejects.toThrow();
  const cmd=progress();plan.rows[0].checkOwner=true;
  await expect(svc().command(pm,cmd,randomUUID())).rejects.toMatchObject({code:'VERSION_CONFLICT'});
  plan.rows[0].titleHash=digest('drift');
  await expect(svc().list(pm)).rejects.toMatchObject({code:'SOURCE_CHANGED'});
});
test('deployment plan is pinned, missing configuration cannot enable the queue',async()=>{
  try{
    vi.stubEnv('LIBETECH_TENANT_ID',ids.tenant);vi.stubEnv('LIBETECH_BOM_PLAN_FILE','/missing-test-file');
    vi.stubEnv('LIBETECH_BOM_PLAN_SHA256',digest('x'));
    expect(await readPlan(ids.otherTenant)).toBeNull();
    await expect(readPlan(ids.tenant)).rejects.toMatchObject({code:'PLAN_INVALID'});
  } finally {vi.unstubAllEnvs();}
});

test('old work screen follows the private plan even before a linked card gets a first event',async()=>{
  const {mkdtemp,writeFile,unlink,rmdir}=await import('node:fs/promises');
  const {tmpdir}=await import('node:os');
  const dir=await mkdtemp(tmpdir()+'/bom-route-'),file=dir+'/fixture.json';
  try{
    vi.stubEnv('LIBETECH_TENANT_ID',ids.tenant);
    vi.stubEnv('LIBETECH_BOM_PLAN_FILE',file);
    plan.rows[0].route='lbros';
    const ordinary=new WorkService(h.db);
    for(const card of [null,'IT-TEST-2026-0036']){
      plan.rows[0].card=card;
      const raw=JSON.stringify(plan);
      await writeFile(file,raw,{mode:0o600});
      vi.stubEnv('LIBETECH_BOM_PLAN_SHA256',digest(raw));
      const old=await ordinary.detail(member,workId);
      expect(old.reviewRoute).toEqual({kind:'lbros',card});
      await expect(ordinary.command(member,workId,{kind:'transition',state:'doing',note:'Thử ghi trùng',expectedVersion:1},randomUUID()))
        .rejects.toMatchObject({code:'LBROS_ONLY'});
      expect((await new ProgressService(h.db).list(pm))[0]).toMatchObject({external:true,card,version:1,state:'planned'});
    }
    vi.stubEnv('LIBETECH_BOM_PLAN_SHA256',digest('different'));
    await expect(ordinary.command(member,workId,{kind:'transition',state:'doing',note:'Thử lại',expectedVersion:1},randomUUID()))
      .rejects.toMatchObject({code:'PLAN_INVALID'});
    expect((await view()).receiptCount).toBe(0);
  }finally{vi.unstubAllEnvs();await unlink(file);await rmdir(dir);}
});
test('an assignment change reopens the owner check and disqualifies previous performers and split owners',async()=>{
  Object.assign(plan.rows[0],{priority:true,checkOwner:true});
  await svc().command(pm,progress(),randomUUID());
  const a={lead_id:reviewer.id,parts:[{owner_id:approver.id}]};
  const b={lead_id:member.id,parts:[]};
  await h.operator.query(`INSERT INTO audit_events(tenant_id,project_id,work_id,actor_id,kind,payload)
    VALUES($1,$2,$3,$4,'bom_allocation_applied',$5)`,[ids.tenant,ids.sales,workId,pm.id,JSON.stringify({before:a,after:b})]);
  const row=await view();
  expect(row.ownerCheck).toBe(true);
  expect(row.reviewers).toEqual([pm.id]);
  await expect(svc().command(pm,{...handoff(),expectedVersion:2},randomUUID())).rejects.toMatchObject({code:'OWNER_CHECK'});
  await svc().command(pm,{...progress(),expectedVersion:2},randomUUID());
  await expect(svc().command(pm,{...handoff(),expectedVersion:3},randomUUID())).rejects.toMatchObject({code:'INDEPENDENT_REVIEW'});
});
