import {randomUUID} from 'node:crypto';
import {afterEach,beforeEach,expect,test} from 'vitest';
import {openHarness,type Harness} from './slice1-db';
import {seedSlice1,pm,member} from './slice1-fixtures';
import {seedBom} from './slice3-fixtures';
import {legacyAllocation,historicalVote} from './legacy-allocation';
import {takeOffAbove,putBack} from './migration-stack';
import {provisionApprovers} from './account-approval-fixture';
import {IdentityService} from '../src/server/identity';
import {AccountService} from '../src/server/accounts';
import {AccountApprovalService} from '../src/server/account-approval';
import {BomService} from '../src/server/bom';
import {WorkRequestService} from '../src/server/work-requests';
import {ids} from '../src/server/identities';
import type {Principal} from '../src/server/types';

let h:Harness,identity:IdentityService,accounts:AccountService,admin:Principal,operator:Principal;
const grants=[{projectId:ids.sales,role:'engineer' as const,reportPermissions:[]}];
const reason='Synthetic decision';
const request=async()=>{
 const username='demo-'+randomUUID();
 await identity.requestRegistration({name:'Demo User',username,projectInterest:'Demo',note:''});
 const requestId=(await accounts.pendingRegistrations(admin)).find(r=>r.username===username)!.id;
 return {kind:'approve_registration',requestId,grants,reason};
};
const access=(id:string)=>({kind:'propose_access_change',userId:id,expectedVersion:1,reason,
 grants:[{projectId:ids.sales,role:'engineer',reportPermissions:['people_read']}]});
const rows=async(sql:string,args:unknown[]=[])=>(await h.operator.query(sql,args)).rows;

beforeEach(async()=>{
 h=await openHarness();await h.reset();await seedSlice1(h);
 const id=randomUUID();
 identity=new IdentityService(h.operator,ids.tenant,id);
 accounts=new AccountService(identity);
 await rows("INSERT INTO identity.users(id,tenant_id,username,name,role,password_hash) VALUES($1,$2,'adm','Admin','manager','fixture')",[id,ids.tenant]);
 await rows("INSERT INTO identity.memberships(tenant_id,user_id,project_id,project_role) VALUES($1,$2,$3,'manager')",[ids.tenant,id,ids.sales]);
 await rows("INSERT INTO identity.memberships(tenant_id,user_id,project_id,project_role) VALUES($1,$2,$3,'engineer')",[ids.tenant,member.id,ids.sales]);
 await provisionApprovers(h.operator,identity,id,ids.sales);
 admin=await identity.telegramPrincipal('900001');
 operator=await identity.telegramPrincipal('900002');
});
afterEach(async()=>{await h.reset();await h.close();});

test('one remaining active seat can register, reissue and change access without an admin session or a DM',async()=>{
 const cmd=await request();
 await rows('DELETE FROM identity.account_approval_seats WHERE user_id<>$1',[operator.id]);
 await rows('UPDATE identity.users SET active=false WHERE id=$1',[admin.id]);
 const result=await accounts.registrationDecision(operator,cmd);
 if(!result.invitation) throw Error('missing invitation');
 expect(result.invitation.expiresInHours).toBe(24);
 await expect(accounts.registrationDecision(operator,cmd)).rejects.toMatchObject({code:'REGISTRATION_NOT_PENDING'});
 const again=await accounts.command(operator,{kind:'reissue',userId:result.user.id,expectedVersion:1,reason});
 const password='Fixture passphrase 2026!';
 await expect(identity.activate({token:result.invitation.token,password})).rejects.toMatchObject({code:'INVITATION_INVALID'});
 await identity.activate({token:again.invitation!.token,password});
 await expect(identity.activate({token:again.invitation!.token,password})).rejects.toMatchObject({code:'INVITATION_INVALID'});
 const user=(await accounts.list(operator)).find(r=>r.id===result.user.id)!;
 const change={...access(user.id),expectedVersion:user.version};
 await accounts.command(operator,change);
 await expect(accounts.command(operator,change)).rejects.toMatchObject({code:'VERSION_CONFLICT'});
 expect((await accounts.list(operator)).find(r=>r.id===user.id)?.grants).toEqual(change.grants);
 expect(await rows('SELECT * FROM outbox_messages')).toEqual([]);
 const log=JSON.stringify(await rows('SELECT detail FROM identity.events'));
 for(const token of [result.invitation.token,again.invitation!.token]) expect(log).not.toContain(token);
});

test('same target, two operators: one link, one version bump and no second application',async()=>{
 const cmd=await request();
 const issued=await Promise.allSettled([admin,operator].map(who=>accounts.registrationDecision(who,cmd)));
 expect(issued.filter(i=>i.status==='fulfilled')).toHaveLength(1);
 expect(await rows('SELECT id FROM identity.invitations')).toHaveLength(1);
 const change=access(member.id);
 const prior=await rows("SELECT id FROM identity.events WHERE kind='account_access' AND user_id=$1",[member.id]);
 const decisions=await Promise.allSettled([admin,operator].map(who=>accounts.command(who,change)));
 expect(decisions.filter(i=>i.status==='fulfilled')).toHaveLength(1);
 expect(decisions).toContainEqual(expect.objectContaining({reason:expect.objectContaining({code:'VERSION_CONFLICT'})}));
 expect(await rows("SELECT * FROM identity.account_approvals WHERE state='issued'")).toHaveLength(2);
 const events=await rows("SELECT id,actor_id,detail FROM identity.events WHERE kind='account_access' AND user_id=$1",[member.id]);
 expect(events).toHaveLength(prior.length+1);
 const last=events.find(e=>!prior.some(prev=>prev.id===e.id))!;
 expect(last.detail).toMatchObject({proposedBy:last.actor_id,decidedBy:last.actor_id,previousVersion:1,version:2});
 await expect(accounts.command(admin,change)).rejects.toMatchObject({code:'VERSION_CONFLICT'});
});

test('operator scope is re-read, denies self, admin and forged roles, revocation and disabled account',async()=>{
 expect(operator.accountOperator).toBe(true);
 expect(operator.accountAdmin).toBe(false);
 expect((await accounts.list(operator)).map(u=>u.id)).not.toContain(admin.id);
 for(const target of [operator.id.toUpperCase(),admin.id,admin.id.toUpperCase()])
  await expect(accounts.command(operator,access(target))).rejects.toMatchObject({code:'ACCOUNT_SCOPE_DENIED'});
 await expect(accounts.command(operator,{...access(member.id),grants:[{...grants[0],role:'admin'}]})).rejects.toMatchObject({name:'ZodError'});
 await expect(accounts.command(operator,{...access(member.id),grants:[{...grants[0],projectId:ids.transport}]})).rejects.toMatchObject({code:'SCOPE_DENIED'});
 await expect(accounts.command({...member,accountOperator:true,accountAdmin:true},access(operator.id))).rejects.toMatchObject({code:'ACCOUNT_ADMIN_REQUIRED'});
 await rows('UPDATE identity.users SET active=false WHERE id=$1',[operator.id]);
 await expect(accounts.command(operator,access(member.id))).rejects.toMatchObject({code:'ACCOUNT_ADMIN_REQUIRED'});
 await rows('UPDATE identity.users SET active=true WHERE id=$1',[operator.id]);
 await rows('DELETE FROM identity.account_approval_seats WHERE user_id=$1',[operator.id]);
 await expect(accounts.command(operator,access(member.id))).rejects.toMatchObject({code:'ACCOUNT_ADMIN_REQUIRED'});
});

test('legacy account vote alone cannot issue on upgrade; authorization checked on page, action and database',async()=>{
 const files=await takeOffAbove(h,34);
 const cmd=await request();
 const old={approvalId:randomUUID()};
 await rows(`INSERT INTO identity.account_approvals(id,tenant_id,registration_id,proposer_id,grants,reason)
   VALUES($1,$2,$3,$4,$5,$6)`,[old.approvalId,ids.tenant,cmd.requestId,admin.id,JSON.stringify(grants),reason]);
 await rows("INSERT INTO identity.account_approval_voters(tenant_id,approval_id,user_id,seat) SELECT tenant_id,$1,user_id,seat FROM identity.account_approval_seats",[old.approvalId]);
 await rows("INSERT INTO identity.account_approval_votes(tenant_id,approval_id,voter_id,choice) VALUES($1,$2,$3,'agree')",[ids.tenant,old.approvalId,admin.id]);
 await putBack(h,files);
 const approvals=new AccountApprovalService(identity);
 expect(await approvals.voteForPrincipal(admin,old.approvalId,'agree')).toMatchObject({state:'pending',replayed:true});
 expect(await rows('SELECT id FROM identity.invitations')).toHaveLength(0);
 expect(await approvals.voteForPrincipal(operator,old.approvalId,'reject')).toMatchObject({state:'rejected'});
 const proposal=(await rows(`INSERT INTO identity.account_approvals(tenant_id,kind,subject_user_id,subject_account_version,previous_grants,proposer_id,grants,reason)
   VALUES($1,'access_change',$2,1,$3,$4,$3,$5) RETURNING id`,[ids.tenant,operator.id,JSON.stringify(grants),admin.id,reason]))[0];
 await rows("INSERT INTO identity.account_approval_voters(tenant_id,approval_id,user_id,seat) SELECT tenant_id,$1,user_id,seat FROM identity.account_approval_seats",[proposal.id]);
 expect(await approvals.pendingForPrincipal(operator)).toHaveLength(0);
 await expect(approvals.voteForPrincipal(operator,String(proposal.id),'agree')).rejects.toMatchObject({code:'APPROVER_REQUIRED'});
 await expect(rows("INSERT INTO identity.account_approval_votes(tenant_id,approval_id,voter_id,choice) VALUES($1,$2,$3,'agree')",[ids.tenant,proposal.id,operator.id])).rejects.toThrow('No self approval');
});

test('the sole project seat can allocate once, without a second seat or a second click',async()=>{
 const s=await seedBom(h);
 await rows('UPDATE public.bom_scopes SET seat_ids=$2 WHERE project_id=$1',[ids.sales,[pm.id]]);
 const bom=new BomService(h.db);
 const key=randomUUID();
 const update={action:'propose',workId:s.workId,expectedVersion:1,allocation:s.selection,reason};
 await expect(bom.command(s.roster[2],update,randomUUID())).rejects.toMatchObject({code:'SCOPE_DENIED'});
 const made=await bom.command(pm,update,key);
 const replayed=await bom.command(pm,update,key);
 expect(made.votes).toHaveLength(1);
 expect(made.receipt).toBeTruthy();
 expect(replayed.proposal.id).toBe(made.proposal.id);
 expect((await bom.read(pm,s.workId,[])).work).toMatchObject({version:2,assignee_id:pm.id});
 expect(await rows('SELECT * FROM bom_receipts')).toHaveLength(1);
});

test('034 → 035 → 034 → 035 preserves historical votes, one-seat work and one receipt, with no implicit apply',async()=>{
 const files=await takeOffAbove(h,34);
 const s=await seedBom(h);
 const old=await legacyAllocation(h.operator,s.workId,pm,s.selection);
 await historicalVote(h.operator,old.proposal.id,member);
 await putBack(h,files);
 const bom=new BomService(h.db);
 expect((await bom.read(pm,s.workId,[])).work.version).toBe(1);
 expect(await rows('SELECT * FROM bom_receipts')).toHaveLength(0);
 const update={action:'propose',workId:s.workId,expectedVersion:1,allocation:s.selection,reason};
 const race=await Promise.allSettled([pm,s.roster[2]].map(who=>bom.command(who,update,randomUUID())));
 expect(race.filter(r=>r.status==='fulfilled')).toHaveLength(1);
 const work=new WorkRequestService(h.db);
 const input={projectId:ids.sales,requestKey:randomUUID(),code:null,title:'Demo task',priority:'normal',dueAt:null,criteria:'',specUrl:null,assigneeId:member.id,technicalId:null,businessId:null};
 const results=await Promise.all([work.submit(pm,input),work.submit(pm,input)]);
 expect(results.map(r=>r.replayed).sort()).toEqual([false,true]);
 expect(results[0].request.work_id).toBeTruthy();
 expect(results[0].request.work_id).toBe(results[1].request.work_id);
 expect((await work.creation(pm)).find(i=>i.id===ids.sales)).toMatchObject({direct:true,services:[{id:ids.salesService}]});
 await takeOffAbove(h,34);
 expect(await rows("SELECT id FROM work_requests WHERE state='approved' AND decided_by=requester_id")).toHaveLength(1);
 await putBack(h,files);
 expect(await rows("SELECT id FROM bom_proposals WHERE state='pending'")).toHaveLength(1);
 expect(await rows("SELECT * FROM bom_receipts")).toHaveLength(1);
 const v=await bom.command(pm,{action:'vote',proposalId:old.proposal.id,choice:'agree',note:reason},randomUUID());
 expect(v.proposal.state).toBe('reconcile');
 expect(await rows("SELECT * FROM bom_receipts")).toHaveLength(1);
});
