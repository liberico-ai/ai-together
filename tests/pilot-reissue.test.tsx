import {afterEach,beforeEach,expect,test} from 'vitest';
import {randomUUID} from 'node:crypto';
import {renderToStaticMarkup} from 'react-dom/server';
import {AccountForm} from '../src/components/team-accounts';
import {AccountService} from '../src/server/accounts';
import {AccountApprovalService} from '../src/server/account-approval';
import {IdentityService,digest,secret} from '../src/server/identity';
import {ids} from '../src/server/identities';
import type {Principal} from '../src/server/types';
import {provisionApprovers} from './account-approval-fixture';
import {openHarness,type Harness} from './slice1-db';
import {seedSlice1} from './slice1-fixtures';

let h:Harness,identity:IdentityService,accounts:AccountService,admin:Principal;
let userId:string,oldToken:string;
const reason='Cấp lại sau đợt thử',password='Synthetic test only 2026!';
beforeEach(async()=>{
 h=await openHarness();await h.reset();await seedSlice1(h);
 const id=randomUUID(),db=h.operator;
 identity=new IdentityService(db,ids.tenant,id);accounts=new AccountService(identity);
 admin={id,tenantId:ids.tenant,role:'manager',name:'Admin',accountAdmin:true,projectIds:[ids.sales],
  grants:[{projectId:ids.sales,role:'manager',reportPermissions:[]}]};
 userId=randomUUID();oldToken=secret();
 await db.query(`INSERT INTO identity.users(id,tenant_id,username,name,role,password_hash) VALUES
   ($1,$2,'admin.test','Admin','manager','fixture'),($3,$2,'pilot.test','Pilot','viewer',NULL)`,[id,ids.tenant,userId]);
 await db.query(`INSERT INTO identity.memberships(tenant_id,user_id,project_id,project_role)
   VALUES ($1,$2,$3,'manager'),($1,$4,$3,'viewer')`,[ids.tenant,id,ids.sales,userId]);
 await provisionApprovers(db,identity,id,ids.sales);
 const req=randomUUID(),invite=randomUUID();
 await db.query(`INSERT INTO identity.registration_requests(id,tenant_id,user_id,username,name,project_interest,state,reviewed_by,reviewed_at)
   VALUES($1,$2,$3,'pilot.test','Pilot','Demo','approved',$4,now())`,[req,ids.tenant,userId,id]);
 await db.query(`INSERT INTO identity.invitations(id,tenant_id,user_id,issuer_id,account_version,token_hash,created_at,expires_at)
   VALUES($1,$2,$3,$4,1,$5,now()-interval '2 days',now()-interval '1 day')`,[invite,ids.tenant,userId,id,digest(oldToken)]);
 await db.query(`INSERT INTO identity.pilot_onboarding_exceptions
   (tenant_id,registration_id,user_id,invitation_id,authorized_by,batch_key,reason,created_at,expires_at)
   VALUES($1,$2,$3,$4,$5,'pilot-20261111','Pilot fixture',now()-interval '2 days',now()-interval '1 day')`,
   [ids.tenant,req,userId,invite,id]);
});
afterEach(async()=>{await h.reset();await h.close();});
const member=async()=>(await accounts.list(admin)).find(u=>u.id===userId)!;
const form=async()=>renderToStaticMarkup(<AccountForm user={await member()} projects={[]} expands={false} busy={false} onExpands={()=>{}} onSubmit={()=>{}}/>);
const edit=(kind:string,extra={})=>({kind,userId,expectedVersion:1,reason,...extra});
const propose=async()=>{
 const result=await accounts.command(admin,edit('propose_pilot_reissue'));
 if(!('approvalId' in result)||!result.approvalId)throw Error('missing approval');
 return result.approvalId;
};
const vote=(id:string,who='900001',choice='agree')=>new AccountApprovalService(identity).vote(who,who,'private',id,choice);
const issue=(approvalId:string)=>accounts.command(admin,edit('issue_pilot_reissue',{approvalId}));

test('expired pilot requires both votes, preserves the same user and grants and issues a single-use invitation',async()=>{
 const before=await member();
 expect(await form()).toContain('value="propose_pilot_reissue"');
 await expect(accounts.command(admin,edit('reissue'))).rejects.toMatchObject({code:'TELEGRAM_APPROVAL_REQUIRED'});
 const id=await propose();
 const pending=await new AccountApprovalService(identity).pendingForPrincipal(admin);
 expect(pending).toContainEqual(expect.objectContaining({id,reason:expect.stringContaining('Cấp lại lời mời'),grants:before.grants}));
 expect((await member()).version).toBe(1);
 expect(await form()).toContain('Chờ duyệt cấp lại');
 await expect(issue(id)).rejects.toMatchObject({code:'APPROVAL_NOT_READY'});
 await vote(id,'900002');
 await expect(issue(id)).rejects.toMatchObject({code:'APPROVAL_NOT_READY'});
 await vote(id);
 expect(await form()).toContain('value="issue_pilot_reissue"');
 const result=await issue(id);
 expect(result.user.id).toBe(userId);
 expect(result.invitation?.expiresInHours).toBe(24);
 expect(await member()).toMatchObject({version:2,activated:false,grants:before.grants});
 await expect(identity.activate({token:oldToken,password})).rejects.toMatchObject({code:'INVITATION_INVALID'});
 const token=result.invitation!.token;
 const activated=await identity.activate({token,password});
 expect(activated.principal).toMatchObject({id:userId,grants:before.grants});
 await expect(identity.activate({token,password})).rejects.toMatchObject({code:'INVITATION_INVALID'});
 expect(await form()).not.toContain('pilot_reissue');
 expect((await h.operator.query(`SELECT count(*)::int n FROM identity.pilot_onboarding_exceptions WHERE user_id=$1`,[userId])).rows[0].n).toBe(1);
});

test('two simultaneous submissions produce one ballot, then one new invitation',async()=>{
 const proposals=await Promise.allSettled([propose(),propose()]);
 expect(proposals.filter(p=>p.status==='fulfilled')).toHaveLength(1);
 expect(proposals).toContainEqual(expect.objectContaining({reason:expect.objectContaining({code:'APPROVAL_PENDING'})}));
 const id=(await member()).pilotReissue!.approvalId!;
 await vote(id);
 await expect(issue(id)).rejects.toMatchObject({code:'APPROVAL_NOT_READY'});
 await vote(id,'900002');
 const issued=await Promise.allSettled([issue(id),issue(id)]);
 expect(issued.filter(p=>p.status==='fulfilled')).toHaveLength(1);
 expect(issued).toContainEqual(expect.objectContaining({reason:expect.objectContaining({code:'VERSION_CONFLICT'})}));
 const rows=await h.operator.query('SELECT account_approval_id FROM identity.invitations WHERE user_id=$1 AND consumed_at IS NULL',[userId]);
 expect(rows.rows).toEqual([{account_approval_id:id}]);
});

test('a rejected or expired ballot cannot issue, even after a later approval',async()=>{
 const rejected=await propose();
 await vote(rejected,'900001','reject');
 await expect(issue(rejected)).rejects.toMatchObject({code:'APPROVAL_NOT_READY'});
 const expired=await propose();
 await vote(expired);await vote(expired,'900002');
 await h.operator.query("UPDATE identity.account_approvals SET expires_at=now()-interval '1 minute' WHERE id=$1",[expired]);
 await expect(issue(expired)).rejects.toMatchObject({code:'APPROVAL_NOT_READY'});
 const fresh=await propose();
 await vote(fresh);await vote(fresh,'900002');
 await expect(issue(expired)).rejects.toMatchObject({code:'APPROVAL_NOT_READY'});
 expect((await issue(fresh)).invitation).toBeDefined();
});

test('only the admin may propose, the client cannot add grants and the approved scope is checked again',async()=>{
 await expect(accounts.command({...admin,tenantId:randomUUID()},edit('propose_pilot_reissue'))).rejects.toMatchObject({code:'ACCOUNT_ADMIN_REQUIRED'});
 await expect(accounts.command({...admin,id:randomUUID()},edit('propose_pilot_reissue'))).rejects.toMatchObject({code:'ACCOUNT_ADMIN_REQUIRED'});
 await expect(accounts.command(admin,edit('propose_pilot_reissue',{grants:admin.grants}))).rejects.toMatchObject({name:'ZodError'});
 const id=await propose();
 await vote(id);await vote(id,'900002');
 await h.operator.query("UPDATE identity.memberships SET project_role='engineer' WHERE user_id=$1",[userId]);
 await expect(issue(id)).rejects.toMatchObject({code:'VERSION_CONFLICT'});
 expect((await member()).version).toBe(1);
});

test('no recovery for a still usable, consumed or cancelled historical invitation',async()=>{
 await h.operator.query("UPDATE identity.invitations SET expires_at=now()+interval '1 hour' WHERE user_id=$1",[userId]);
 await expect(propose()).rejects.toMatchObject({code:'INVITATION_UNAVAILABLE'});
 expect(await form()).not.toContain('pilot_reissue');
 await h.operator.query("UPDATE identity.invitations SET expires_at=now()-interval '1 hour' WHERE user_id=$1",[userId]);
 const id=await propose();
 await vote(id);await vote(id,'900002');
 await accounts.command(admin,edit('cancel'));
 await expect(accounts.command(admin,edit('issue_pilot_reissue',{approvalId:id,expectedVersion:2}))).rejects.toMatchObject({code:'INVITATION_UNAVAILABLE'});
 expect(await form()).not.toContain('pilot_reissue');
});

test('disabling the account closes its pending ballot and prevents both voting and reissue',async()=>{
 const id=await propose();
 await accounts.command(admin,edit('disable'));
 expect(await new AccountApprovalService(identity).pendingForPrincipal(admin)).toHaveLength(0);
 await expect(vote(id)).rejects.toMatchObject({code:'APPROVAL_CLOSED'});
 await expect(accounts.command(admin,edit('propose_pilot_reissue',{expectedVersion:2}))).rejects.toMatchObject({code:'INVITATION_UNAVAILABLE'});
 expect(await member()).toMatchObject({active:false,pilotReissue:null});
});
