import {handoverStatus} from '../src/server/pm-handover';
import {BomService} from '../src/server/bom';
import {member} from './slice1-fixtures';
import {readFile} from 'node:fs/promises';
import {mapDomain} from './slice3-fixtures';
import {IdentityService} from '../src/server/identity';
import {planDigests,routesSchema,confirmPm} from '../src/server/pm-digest';
import {expect,test} from 'vitest';
import {randomUUID} from 'node:crypto';
import {ids} from '../src/server/identities';
import {openHarness} from './slice1-db';
import {pm,seedSlice1} from './slice1-fixtures';
import {approver,reviewer,seedMembers} from './slice3-fixtures';
import {envelope,projectIds,row8,seedImport,SHEET,SOURCE_KEY,tech} from './sheet-import-fixtures';
import {SheetImportService} from '../src/server/sheet-import';
import {WorkRequestService} from '../src/server/work-requests';
import {ProgressService} from '../src/server/bom-progress';
import {digest,planSchema} from '../src/server/bom-plan';

test('project handover preserves all seats and requires a verified pilot before the second wave',async()=>{
  const h=await openHarness();
  try{
    await h.reset();await seedSlice1(h);await seedMembers(h);await seedImport(h);
    const sql=(filename:string)=>readFile('migrations/'+filename+'.sql','utf8');
    for(const dir of ['rollback/','rollback/','',''])await h.exec(await sql(dir+'034_pm_digest'));

    const seats=[pm,reviewer,approver];
    const projects=Object.entries({LBRC:projectIds.lbrc,XECA:projectIds.xeca,'IBS HI':projectIds.ibs}).map(([buLabel,projectId])=>({buLabel,projectId}));
    const actor={...pm,projectIds:projects.map(p=>p.projectId),grants:projects.map(p=>({projectId:p.projectId,role:'manager' as const,reportPermissions:[]}))};
    const sv=new Map<string,string>();
    for(const [i,p] of seats.entries()){
      await h.operator.query('INSERT INTO identity.telegram_links(tenant_id,user_id,telegram_id) VALUES($1,$2,$3)',[ids.tenant,p.id,String(9110000000+i)]);
    }
    for(const {projectId:pid} of projects){
      for(const p of seats)await h.operator.query('INSERT INTO identity.memberships(tenant_id,user_id,project_id,project_role) VALUES($1,$2,$3,$4)',[ids.tenant,p.id,pid,'viewer']);
      await h.operator.query('INSERT INTO bom_scopes(tenant_id,project_id,seat_ids,enabled) VALUES($1,$2,$3,true)',[ids.tenant,pid,seats.map(x=>x.id)]);
      const id=randomUUID();sv.set(pid,id);
      await h.operator.query(`INSERT INTO services(id,tenant_id,project_id,name,owner,repository,environment)
        VALUES($1,$2,$3,'Test','Team','fixture/test','test')`,[id,ids.tenant,pid]);
    }
    for(const p of seats)await h.operator.query('INSERT INTO identity.tech_roster(tenant_id,user_id) VALUES($1,$2)',[ids.tenant,p.id]);
    await h.operator.query('INSERT INTO identity.telegram_links(tenant_id,user_id,telegram_id) VALUES($1,$2,$3)',[ids.tenant,tech.id,'9110000010']);
    // Generate the cohort here. No rows or owner mappings are loaded from a workbook.
    const shape=Array.from({length:51},(_,i)=>i+1).filter(n=>![20,25,50].includes(n)).map(stt=>({
      bu:stt<=8?'XECA':stt>=17&&stt<=37?'IBS HI':'LBRC',stt,
      reported:stt===23?'Hoàn thành':'Đang triển khai',
      checkOwner:false,route:stt===51?'lbros':'classify',priority:false,
      sourceDue:stt===27?'2026-11-12':null
    }));
    const title=(n:number)=>'Đầu việc thử TEST'+(500+n);
    const rows=shape.map(a=>({...a,code:'TEST'+(500+a.stt),titleHash:digest(title(a.stt)),card:a.stt===51?'IT-TEST-2026-0036':null}));
    const plan=planSchema.parse({sourceId:SOURCE_KEY,sheet:SHEET,gid:'123',observedAt:'2026-12-18T03:00:00Z',rows});
    const env=envelope(Array.from({length:51},(_,i)=>{
      const n=i+1, a=rows.find(x=>x.stt===n);
      return row8({stt:String(n),title:title(n),bu:a?.bu??(n===20?'IBS HI':'LBRC'),status:a?.reported??'Đang triển khai',due:a?.sourceDue?.split('-').reverse().join('/')??''});
    }));
    const imp=new SheetImportService(h.db),pre=await imp.preview(tech,{...env,projects});
    await imp.commit(tech,{...env,projects,previewDigest:pre.previewDigest,requestKey:randomUUID(),owners:[]});
    const source=async()=>JSON.stringify((await h.operator.query('SELECT * FROM work_import_rows ORDER BY stt')).rows);
    const before=await source(),service=new WorkRequestService(h.db);
    const reqs=await h.operator.query<{id:string;project_id:string;n:number}>('SELECT r.id,r.project_id,i.stt::int n FROM work_requests r JOIN work_import_rows i ON i.request_id=r.id');
    expect(reqs.rows).toHaveLength(51);
    const A=reviewer.id, P=pm.id, Q=approver.id, C=member.id;
    const aa=[17,18,19,21,22,23,24,26], qq=[27,28,29];
    const owner=(n:number)=>aa.includes(n)?A:qq.includes(n)?Q:P;
    for(const r of reqs.rows){
      if(!rows.some(x=>x.stt===r.n)){
        if(r.n===20)await service.decide(actor,r.id,{decision:'reject',expectedVersion:1,code:null,serviceId:null,note:'Old coordination request.'},randomUUID());
        continue;
      }
      await service.decide(actor,r.id,{decision:'approve',expectedVersion:1,serviceId:sv.get(r.project_id),assigneeId:owner(r.n),code:null,note:'Lab verified.'},randomUUID());
    }
    const pid=projectIds.ibs;
    await h.operator.query("INSERT INTO identity.memberships(tenant_id,user_id,project_id,project_role) VALUES($1,$2,$3,'viewer')",[ids.tenant,C,pid]);
    const svc=new ProgressService(h.db,async()=>plan),bom=new BomService(h.db);
    const all=()=>svc.list(actor), ib=async()=>(await all()).filter(x=>x.bu==='IBS HI');
    const result=await all();
    expect(result).toHaveLength(48);
    const counts=async()=>Promise.all([A,P,Q,C].map(async who=>(await ib()).filter(x=>x.assignee===who).length));
    expect(await counts()).toEqual([8,8,3,0]);
    const identity=new IdentityService(h.operator,ids.tenant),at=new Date('2026-12-22T01:30:30Z');
    const route=(id:string)=>({lead:P,cards:Q,projects:[id]});
    const routes=routesSchema.parse({LBRC:route(projectIds.lbrc),XECA:route(projectIds.xeca),'IBS HI':route(pid)});
    await mapDomain(h,projectIds.lbrc,'LIBERICO_BU');await mapDomain(h,projectIds.xeca,'XECA');await mapDomain(h,pid,'IBS_HI');
    const run=(lead:string)=>planDigests(h.db,identity,at,{plan,routes:{...routes,'IBS HI':{...route(pid),lead}}});
    const initial=await run(A), moved=await run(P);
    const only=(v:typeof moved)=>v.notes.filter(n=>n.bu==='IBS HI');
    const rest=(v:typeof moved)=>v.notes.filter(n=>n.bu!=='IBS HI');
    expect(initial.held).toEqual([]);expect(moved.held).toEqual([]);
    expect(only(initial).map(n=>n.recipient)).toEqual([A]);
    expect(only(moved).map(n=>n.recipient)).toEqual([P]);
    expect(only(initial)[0].params).toEqual(only(moved)[0].params);
    expect(only(moved)[0].params.stats).toEqual('19,0,1,0,17,0,0,1,0,0,0');
    expect(rest(moved)).toEqual(rest(initial));
    const probe=(n:typeof initial.notes[number])=>({recipient_user_id:n.recipient,target_chat_id:n.telegram,payload:{params:n.params,pmRevision:n.revision}});
    expect(confirmPm(moved,probe(only(initial)[0]),at)).toBe(false);
    expect(confirmPm(moved,probe(only(moved)[0]),at)).toBe(true);
    expect(await counts()).toEqual([8,8,3,0]);
    const byStt=async(n:number)=>(await ib()).find(x=>x.stt===n)!;
    const ballot=async(n:number,to:string)=>{
      const x=await byStt(n);
      return bom.command(actor,{action:'propose',workId:x.id,expectedVersion:x.version,allocation:{lead_id:to,parts:[]},reason:'Isolated handover exercise'},randomUUID());
    };
    await expect(ballot(17,C)).rejects.toMatchObject({code:'INVALID_ASSIGNMENT'});
    const reason='sha256:'+'1'.repeat(64);
    const code=(n:number)=>'TEST'+(500+n);
    const next=aa.filter(n=>n!==17&&n!==23);
    const pilot={previous:A,support:Q,worker:C,pilot:code(17),next:[] as string[]};
    const cfg=(handover:typeof pilot)=>routesSchema.parse({...routes,'IBS HI':{lead:P,cards:P,projects:[pid],workerDmProjects:[pid],handover}});
    expect(()=>cfg({...pilot,support:P})).toThrow();
    expect(()=>cfg({...pilot,next:[pilot.pilot]})).toThrow();
    const model=(now:Date,handover=pilot)=>planDigests(h.db,identity,now,{plan,routes:cfg(handover)});
    expect((await model(at,{...pilot,next:[code(23)]})).held).toEqual(['IBS HI']);
    const preview=await model(at);
    expect(rest(preview)).toEqual(rest(initial));
    expect(only(preview)).toEqual(only(moved));
    expect(confirmPm(preview,probe(only(initial)[0]),at)).toBe(false);
    const role=(role:string)=>h.operator.query('UPDATE identity.memberships SET project_role=$1 WHERE project_id=$2 AND user_id=$3',[role,pid,C]);
    await role('engineer');
    const act=(id:string)=>({...actor,id,projectIds:[pid],grants:[{projectId:pid,role:'viewer' as const,reportPermissions:[]}]});
    const evidence=await byStt(23);
    const wave=async(n:number)=>{
      const b=await ballot(n,C);
      const vote=(id:string)=>bom.command(act(id),{action:'vote',proposalId:b.proposal.id,choice:'agree',note:'Test fixture'},randomUUID());
      await vote(P);const second=await vote(Q);
      expect(second.votes.length).toBe(2);expect(second.receipt).toBeNull();
      expect((await byStt(n)).assignee).toBe(A);
      const third=await vote(A);
      expect(third.votes.length).toBe(3);expect(third.receipt).toBeTruthy();
      const transferred=await byStt(n);
      expect(transferred).toMatchObject({assignee:C,ownerCheck:true,transfer:{from:A,to:C}});
      expect(transferred.reviewers.sort()).toEqual([P,Q].sort());
    };
    const stage=async()=>handoverStatus(await ib(),pid,{...pilot,next:next.map(code)});
    expect(await stage()).toMatchObject({assigned:false,confirmed:false,remaining:7});
    await wave(17);
    expect(await stage()).toMatchObject({assigned:true,confirmed:false,remaining:6});
    expect(await counts()).toEqual([7,8,3,1]);
    const when=new Date(Math.max(Date.now()+86400000,at.getTime()+86400000));
    while(when.getUTCDay()===0||when.getUTCDay()===6)when.setUTCDate(when.getUTCDate()+1);
    const due=when.toISOString().slice(0,10),then=new Date(due+'T01:30:30Z');
    const progress=async(n:number)=>{
      const r=await byStt(n);
      await svc.command(act(P),{workId:r.id,snapshot:r.snapshot,confirmed:true,expectedVersion:r.version,internal:true,
        ownerConfirmed:true,action:'progress',next:'test',state:'doing',due,reason:null,proof:reason},randomUUID());
    };
    await progress(17);
    expect(await stage()).toMatchObject({assigned:true,confirmed:true});
    const report=(r:typeof preview)=>only(r).find(n=>n.recipient===P)!.params;
    const forWorker=(r:typeof preview)=>only(r).find(n=>n.recipient===C);
    expect(report(await model(then)).access).toBe('17');
    await h.operator.query("INSERT INTO identity.telegram_links(tenant_id,user_id,telegram_id) VALUES($1,$2,'9110000924')",[ids.tenant,C]);
    const after=await model(then),note=forWorker(after)!;
    expect(note.params).toEqual({date:due,bu:'IBS HI',today:'17'});
    expect(only(after).map(n=>n.recipient).sort()).toEqual([P,C].sort());
    expect(after.held).toEqual([]);expect(after.unreachable).toBe(0);
    expect(confirmPm(after,probe(note),then)).toBe(true);
    await h.operator.query("UPDATE identity.users SET active=false WHERE id=$1",[C]);
    expect(confirmPm(await model(then),probe(note),then)).toBe(false);
    await h.operator.query("UPDATE identity.users SET active=true WHERE id=$1",[C]);
    await role('viewer');
    const revoked=await model(then);
    expect(confirmPm(revoked,probe(note),then)).toBe(false);
    expect(report(revoked).access).toBe('17');
    await role('engineer');
    for(const n of next)await wave(n);
    await progress(19);
    expect(forWorker(await model(then))!.params.today).toBe('17');
    const global=await model(then,{...pilot,next:next.map(code)});
    expect(forWorker(global)!.params.today.split(',').sort()).toEqual(['17','19']);
    expect(report(global).evidence).toBe('23');
    expect(await counts()).toEqual([1,8,3,7]);
    expect((await stage()).remaining).toBe(0);
    expect(await byStt(23)).toEqual(evidence);
    expect(rest(global)).toEqual(rest(await planDigests(h.db,identity,then,{plan,routes})));
    expect(await source()).toBe(before);
    expect((await h.operator.query("SELECT count(*)::int n FROM outbox_messages WHERE template='pm.digest'")).rows[0].n).toBe(0);
  }finally{await h.reset();await h.close();}
},60000);
