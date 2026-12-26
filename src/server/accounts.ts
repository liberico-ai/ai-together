import { randomUUID } from 'node:crypto';
import { z } from 'zod';
import { invariant } from './errors';
import { digest, IdentityService, secret } from './identity';
import type { Queryable } from './db';
import type { GrantPermission, Principal, ProjectGrant } from './types';
import {approvalReady,decideNow,verifiedApprovalSeats} from './account-approval';
import {DOC_APPROVAL_PREFIX,DOC_APPROVAL_TYPES,docApprovalCode,docApprovalDelta,widensAccess} from './access-grants';

// The three report permissions and the eight doc_approve codes (OQ-31 b). Duplicate values are handled exactly as before: not refused here.
const grantPermission=z.enum(['people_read','quality_review','report_approve',...DOC_APPROVAL_TYPES.map(docApprovalCode)] as [GrantPermission,...GrantPermission[]]);
export const grantsSchema=z.array(z.object({
  projectId:z.uuid(),role:z.enum(['manager','engineer','technical','business','viewer']),
  reportPermissions:z.array(grantPermission).max(11),
}).strict()).min(1).max(30).refine(grants=>new Set(grants.map(grant=>grant.projectId)).size===grants.length);
const reason=z.string().trim().min(5).max(500);
const edit={userId:z.uuid(),expectedVersion:z.number().int().positive(),reason};
const commandSchema=z.discriminatedUnion('kind',[
  z.object({kind:z.literal('invite'),username:z.string().trim().toLowerCase().regex(/^[a-z0-9][a-z0-9._-]{2,63}$/),
    name:z.string().trim().min(2).max(100),grants:grantsSchema,reason}).strict(),
  // Task 7c (OQ-37 c, T7C-11): `proposerIsCoordinator` is the proposer standing the admin saw; read only when a coordinator ballot is applied
  z.object({kind:z.literal('access'),...edit,grants:grantsSchema,proposerIsCoordinator:z.boolean().optional()}).strict(),
  z.object({kind:z.literal('propose_access_change'),...edit,grants:grantsSchema}).strict(),
  // Task 7c (OQ-36 d, OQ-49 a): close a coordinator's open access-change ballot of this account; the account itself is not changed
  z.object({kind:z.literal('cancel_access_change'),...edit,approvalId:z.uuid().transform(value=>value.toLowerCase())}).strict(),
  z.object({kind:z.literal('propose_pilot_reissue'),...edit,reason:reason.max(450)}).strict(),
  z.object({kind:z.literal('issue_pilot_reissue'),...edit,approvalId:z.uuid()}).strict(),
  z.object({kind:z.enum(['reissue','cancel','disable','enable','revoke_sessions','unlink_github']),...edit}).strict(),
  z.object({kind:z.literal('verify_github'),...edit,githubId:z.string().regex(/^[1-9][0-9]{0,19}$/),
    sourceId:z.url({protocol:/^https$/}).max(800).refine(value=>{
      const url=new URL(value);
      return !url.username&&!url.password&&!url.search&&!url.hash;
    })}).strict(),
]);
export type PilotReissue={approvalId:string|null;state:'pending'|'approved'|null};
type Account={id:string;username:string;name:string;active:boolean;activated:boolean;version:number};
/** Task 7c: the open access-change ballot of an account, as the admin list shows it. Open = pending or approved, unexpired and frozen at the
 * account's current version (T7C-9). */
export type OpenAccessChange={approvalId:string;state:'pending'|'approved';reason:string;expiresAt:string;grants:ProjectGrant[];previousGrants:ProjectGrant[];
  viaProjectManager:boolean;            // the proposer is not the account admin
  proposerIsCoordinator:boolean|null};  // null for a ballot the admin proposed; else: the proposer IS STILL an active, activated manager of the project the ballot adds codes in
const summary='id,username,name,active,password_hash IS NOT NULL AS activated,account_version AS version';
const reviewRegistration=z.discriminatedUnion('kind',[
 z.object({kind:z.literal('approve_registration'),requestId:z.uuid(),grants:grantsSchema,reason}).strict(),
 z.object({kind:z.literal('issue_approved_registration'),requestId:z.uuid(),reason}).strict(),
 z.object({kind:z.literal('reject_registration'),requestId:z.uuid(),reason}).strict(),
]);
/** Grants compared as a set: entries ordered by projectId, report permissions ordered within each entry. */
export function sameGrants(a:ProjectGrant[],b:ProjectGrant[]) {
 const norm=(grants:ProjectGrant[])=>JSON.stringify([...grants]
  .map(grant=>({projectId:grant.projectId,role:grant.role,reportPermissions:[...grant.reportPermissions].sort()}))
  .sort((x,y)=>x.projectId<y.projectId?-1:x.projectId>y.projectId?1:0));
 return norm(a)===norm(b);
}

export class AccountService {
  constructor(private identity:IdentityService) {}

  private async operator(tx:Queryable,p:Principal) {
    invariant(p.tenantId===this.identity.tenantId && p.role!=='bot' && (p.id===this.identity.adminId || await this.identity.isAccountBom(tx,p.id)),
      'ACCOUNT_ADMIN_REQUIRED','Cần quyền quản trị tài khoản.',403);
    // Match the existing coordinator lock order. Serializing before locking the
    // actor avoids two operators holding different voter rows during FK checks.
    // This lock does not depend on the administrator being online or active.
    if (p.id!==this.identity.adminId && this.identity.adminId)
      await tx.query('SELECT id FROM identity.users WHERE id=$1 FOR UPDATE',[this.identity.adminId]);
    const active=await tx.query('SELECT id FROM identity.users WHERE id=$1 AND active AND password_hash IS NOT NULL FOR UPDATE',[p.id]);
    invariant(active.rows.length,'ACCOUNT_ADMIN_REQUIRED','Cần quyền quản trị tài khoản.',403);
    return new Set((await this.identity.grants(tx,p.id)).map(grant=>grant.projectId));
  }

  private validate(grants:ProjectGrant[],scope:Set<string>) {
    invariant(grants.length && grants.every(grant=>scope.has(grant.projectId)),
      'SCOPE_DENIED','Dự án ngoài phạm vi quản trị.',403);
  }

  async list(p:Principal) {
    return this.identity.scope(async tx=>{
      const scope=await this.operator(tx,p);
      const rows=(await tx.query<Account>(`SELECT ${summary} FROM identity.users u WHERE id<>$1 AND id IS DISTINCT FROM $3::uuid
        AND EXISTS (SELECT 1 FROM identity.memberships WHERE user_id=u.id)
        AND NOT EXISTS (SELECT 1 FROM identity.memberships WHERE user_id=u.id AND NOT project_id=ANY($2::uuid[]))
        ORDER BY username LIMIT 200`,[p.id,[...scope],this.identity.adminId])).rows;
      // Task 7c: the open ballots are read one account at a time, before the Promise.all below, so this task issues no query on a busy client
      const pilots=await this.pilotReissues(tx,p,rows.filter(u=>u.active&&!u.activated).map(u=>u.id));
      const changes=new Map<string,OpenAccessChange|null>();
      for(const user of rows) {
        const change=await this.openAccessChange(tx,user);
        changes.set(user.id,change?.grants.every(g=>scope.has(g.projectId))?change:null);
      }
      return Promise.all(rows.map(async user=>({...user,grants:await this.identity.grants(tx,user.id),
        githubId:(await tx.query<{github_id:string}>('SELECT github_id FROM identity.github_links WHERE user_id=$1 AND ended_at IS NULL',[user.id])).rows[0]?.github_id??null,
        pilotReissue:pilots.get(user.id)?.ballot??null,accessChange:changes.get(user.id)??null})));
    });
  }

  /** Task 7c (OQ-37 c, T7C-11, T7C-15): the open access-change ballot of one account, whoever proposed it; at most one row (index
   * account_approval_active_access_change). A ballot whose stored grants do not parse is not shown. For a coordinator ballot the proposer's
   * standing is read in this transaction, which holds the account-admin row: the same reading the `access` command makes. Unexpired is judged
   * on the statement clock, as in every Task 7c ballot read (Codex gate round 1, P1): `operator` may have waited for the admin row. */
  private async openAccessChange(tx:Queryable,user:Account):Promise<OpenAccessChange|null> {
    const row=(await tx.query<{id:string;state:'pending'|'approved';reason:string;expires_at:string|Date;grants:unknown;previous_grants:unknown;proposer_id:string}>(
      `SELECT id,state,reason,expires_at,grants,previous_grants,proposer_id FROM identity.account_approvals
      WHERE kind='access_change' AND subject_user_id=$1 AND state IN ('pending','approved') AND expires_at>clock_timestamp() AND subject_account_version=$2
      ORDER BY created_at DESC LIMIT 1`,[user.id,user.version])).rows[0];
    if(!row) return null;
    const grants=grantsSchema.safeParse(row.grants),previous=grantsSchema.safeParse(row.previous_grants);
    if(!grants.success||!previous.success) return null;
    const viaProjectManager=row.proposer_id!==this.identity.adminId?.toLowerCase();
    let proposerIsCoordinator:boolean|null=null;
    if(viaProjectManager) {
      const delta=docApprovalDelta(previous.data,grants.data);
      proposerIsCoordinator=delta!==null&&(await this.identity.activeProjectRole(tx,row.proposer_id,delta.projectId))==='manager';
    }
    return {approvalId:row.id,state:row.state,reason:row.reason,expiresAt:new Date(row.expires_at).toISOString(),grants:grants.data,
      previousGrants:previous.data,viaProjectManager,proposerIsCoordinator};
  }

  async pendingRegistrations(p:Principal) {
    return this.identity.scope(async tx=>{
      const scope=await this.operator(tx,p);
      return (await tx.query<{id:string;username:string;name:string;project_interest:string;note:string;created_at:string;
        approval_id:string|null;approval_state:string|null;approval_agreed:number;chairman_agreed:boolean;bom_agreed:number;approval_grants:ProjectGrant[]|null}>(`
        SELECT r.id,r.username,r.name,r.project_interest,r.note,r.created_at,
          a.id AS approval_id,a.state AS approval_state,a.grants AS approval_grants,
          (SELECT count(*)::integer FROM identity.account_approval_votes v
             WHERE v.approval_id=a.id AND v.choice='agree') AS approval_agreed,
          EXISTS(SELECT 1 FROM identity.account_approval_votes v
             JOIN identity.account_approval_voters av ON av.approval_id=v.approval_id AND av.user_id=v.voter_id
             WHERE v.approval_id=a.id AND av.seat='chairman' AND v.choice='agree') AS chairman_agreed,
          (SELECT count(*)::integer FROM identity.account_approval_votes v
             JOIN identity.account_approval_voters av ON av.approval_id=v.approval_id AND av.user_id=v.voter_id
             WHERE v.approval_id=a.id AND av.seat<>'chairman' AND v.choice='agree') AS bom_agreed
        FROM identity.registration_requests r
        LEFT JOIN LATERAL (SELECT id,state,grants FROM identity.account_approvals
          WHERE registration_id=r.id ORDER BY created_at DESC LIMIT 1) a ON true
        WHERE r.state='pending' AND r.user_id IS NULL AND NOT EXISTS(
          SELECT 1 FROM jsonb_array_elements(a.grants) g WHERE NOT ((g->>'projectId')::uuid=ANY($1::uuid[])))
        ORDER BY r.created_at LIMIT 100`,[[...scope]])).rows;
    });
  }

  async registrationDecision(p:Principal,input:unknown) {
    const cmd=reviewRegistration.parse(input);
    return this.identity.scope(async tx=>{
      const scope=await this.operator(tx,p);
      const req=(await tx.query<{id:string;username:string;name:string}>(`
        SELECT id,username,name FROM identity.registration_requests WHERE id=$1 AND state='pending' AND user_id IS NULL FOR UPDATE`,
        [cmd.requestId])).rows[0];
      invariant(req,'REGISTRATION_NOT_PENDING','Yêu cầu đã xử lý hoặc ngoài phạm vi.',409);
      const prior=await tx.query<{grants:ProjectGrant[]}>(`SELECT grants FROM identity.account_approvals
        WHERE registration_id=$1 AND state IN ('pending','approved') FOR UPDATE`,[req.id]);
      for(const ballot of prior.rows) this.validate(grantsSchema.parse(ballot.grants),scope);
      if(cmd.kind==='reject_registration') {
        await tx.query(`UPDATE identity.account_approvals SET state='rejected',updated_at=now()
          WHERE registration_id=$1 AND state IN ('pending','approved')`,[req.id]);
        await tx.query(`UPDATE identity.registration_requests SET state='rejected',reviewed_by=$2,
          reviewed_at=now(),updated_at=now() WHERE id=$1`,[req.id,p.id]);
        await tx.query(`INSERT INTO identity.events(tenant_id,actor_id,kind,detail)
          VALUES($1,$2,'registration_rejected',$3)`,[p.tenantId,p.id,JSON.stringify({requestId:req.id,reason:cmd.reason})]);
        return {reviewed:true};
      }
      if(cmd.kind==='approve_registration') {
        const staged=await this.proposeRegistration(tx,p,scope,req.id,cmd.grants,cmd.reason);
        await decideNow(tx,p,staged.approvalId);
      }
      const approvalId=(await tx.query<{id:string}>(`SELECT id FROM identity.account_approvals
        WHERE registration_id=$1 AND state='approved' ORDER BY created_at DESC LIMIT 1`,[req.id])).rows[0]?.id;
      invariant(approvalId,'APPROVAL_NOT_READY','Cần một người duyệt.',409);
      const approval=await approvalReady(tx,this.identity,approvalId,'registration');
      const approvedGrants=grantsSchema.parse((await tx.query<{grants:ProjectGrant[]}>(
        'SELECT grants FROM identity.account_approvals WHERE id=$1',[approval.id])).rows[0].grants);
      this.validate(approvedGrants,scope);
      const user=(await tx.query<Account>(`INSERT INTO identity.users(tenant_id,username,name,role)
        VALUES($1,$2,$3,'viewer') ON CONFLICT(tenant_id,username) DO NOTHING RETURNING ${summary}`,
        [p.tenantId,req.username,req.name])).rows[0];
      invariant(user,'ACCOUNT_EXISTS','Tên đăng nhập đã có; xử lý trùng trước khi cấp lời mời.',409);
      await this.setGrants(tx,user.id,approvedGrants);
      const invitation=await this.issue(tx,p,user.id,user.version,approval.id);
      await this.markIssued(tx,approval.id);
      await tx.query(`UPDATE identity.registration_requests SET state='approved',reviewed_by=$2,
        reviewed_at=now(),user_id=$3,updated_at=now() WHERE id=$1`,[req.id,p.id,user.id]);
      await this.audit(tx,p,user.id,'registration_approved',
        {requestId:req.id,approvalId:approval.id,reason:cmd.reason,proposedBy:approval.proposer_id,decidedBy:approval.decidedBy,issuedBy:p.id,before:[],after:approvedGrants,grants:approvedGrants,version:user.version});
      return {user,invitation,approvalId:approval.id};
    });
  }

  private async markIssued(tx:Queryable,id:string) {
    const issued=await tx.query(`UPDATE identity.account_approvals SET state='issued',updated_at=clock_timestamp()
       WHERE id=$1 AND state='approved' AND expires_at>clock_timestamp() RETURNING id`,[id]);
    invariant(issued.rows.length,'APPROVAL_NOT_READY','Phiếu hết hạn. Cần trình lại.',409);
  }

  // The historic exception proves the link to an existing account only. It never authorizes a new invitation.
  private async pilotReissues(tx:Queryable,p:Principal,ids:string[]) {
    const result=new Map<string,{registrationId:string;ballot:PilotReissue}>();
    if(!ids.length)return result;
    const rows=await tx.query<PilotReissue & {user_id:string;registration_id:string}>(`
      SELECT e.user_id,e.registration_id,a.id AS "approvalId",a.state
      FROM identity.pilot_onboarding_exceptions e
      JOIN identity.users u ON (u.tenant_id,u.id)=(e.tenant_id,e.user_id)
      JOIN identity.registration_requests r ON (r.tenant_id,r.id,r.user_id)=(e.tenant_id,e.registration_id,u.id)
      JOIN identity.invitations i ON (i.tenant_id,i.id,i.user_id)=(e.tenant_id,e.invitation_id,u.id)
      LEFT JOIN identity.account_approvals a ON (a.tenant_id,a.registration_id)=(e.tenant_id,r.id)
        AND a.state IN ('pending','approved') AND a.expires_at>clock_timestamp()
      WHERE e.tenant_id=$1 AND e.authorized_by=$2 AND e.user_id=ANY($3::uuid[])
        AND e.batch_key='pilot-20261111' AND e.expires_at<=clock_timestamp()
        AND r.state='approved' AND r.username=u.username AND u.active AND u.password_hash IS NULL
        AND i.issuer_id=$2 AND i.account_version=u.account_version AND i.consumed_at IS NULL
        AND i.account_approval_id IS NULL AND i.expires_at<=clock_timestamp()`,[p.tenantId,this.identity.adminId,ids]);
    for(const {user_id,registration_id,approvalId,state} of rows.rows)
      result.set(user_id,{registrationId:registration_id,ballot:{approvalId,state}});
    return result;
  }

  private async proposeRegistration(tx:Queryable,p:Principal,scope:Set<string>,requestId:string,grants:ProjectGrant[],
    reason:string,pilotVersion?:number) {
    // Document approval is granted only to an activated account through an access-change ballot (OQ-31 b, S32).
    invariant(!grants.some(grant=>grant.reportPermissions.some(permission=>permission.startsWith(DOC_APPROVAL_PREFIX))),
      'DOC_APPROVAL_NEEDS_ACCESS_CHANGE','Quyền duyệt bản chuẩn chỉ cấp qua phiếu đổi quyền cho tài khoản đã kích hoạt.',422);
    this.validate(grants,scope);
    const traceId=randomUUID();
    const seats=await verifiedApprovalSeats(tx,this.identity);
    await tx.query(`UPDATE identity.account_approvals SET state='expired',updated_at=now()
      WHERE registration_id=$1 AND state IN ('pending','approved') AND expires_at<=clock_timestamp()`,[requestId]);
    const active=(await tx.query<{id:string}>(`SELECT id FROM identity.account_approvals
      WHERE registration_id=$1 AND state IN ('pending','approved','issued')`,[requestId])).rows[0];
    invariant(!active,'APPROVAL_PENDING','Đã có phiếu duyệt còn hiệu lực.',409);
    const proposal=(await tx.query<{id:string}>(`INSERT INTO identity.account_approvals
      (tenant_id,registration_id,proposer_id,grants,reason,subject_account_version)
      VALUES($1,$2,$3,$4,$5,$6) RETURNING id`,[p.tenantId,requestId,p.id,
      JSON.stringify(grants),reason,pilotVersion??null])).rows[0];
    for(const seat of seats) await tx.query(`INSERT INTO identity.account_approval_voters
      (approval_id,tenant_id,seat,user_id) VALUES($1,$2,$3,$4)`,
      [proposal.id,p.tenantId,seat.seat,seat.user_id]);
    await tx.query(`INSERT INTO identity.events(tenant_id,actor_id,kind,detail)
      VALUES($1,$2,'account_approval_proposed',$3)`,[p.tenantId,p.id,
      JSON.stringify({requestId,approvalId:proposal.id,grants,reason,traceId,pilotVersion})]);
    return {approvalId:proposal.id};
  }

  private async setGrants(tx:Queryable,userId:string,grants:ProjectGrant[]) {
    await tx.query('DELETE FROM identity.memberships WHERE user_id=$1',[userId]);
    for(const grant of grants) {
      await tx.query('INSERT INTO identity.memberships(tenant_id,user_id,project_id,project_role,report_permissions) VALUES($1,$2,$3,$4,$5)',
        [this.identity.tenantId,userId,grant.projectId,grant.role,[...new Set(grant.reportPermissions)]]);
    }
  }

  private async audit(tx:Queryable,p:Principal,userId:string,kind:string,detail:object) {
    await tx.query('INSERT INTO identity.events(tenant_id,user_id,actor_id,kind,detail) VALUES($1,$2,$3,$4,$5)',
      [this.identity.tenantId,userId,p.id,kind,JSON.stringify(detail)]);
  }

  private async issue(tx:Queryable,p:Principal,userId:string,version:number,approvalId:string) {
    const token=secret();
    await tx.query(`INSERT INTO identity.invitations(tenant_id,user_id,issuer_id,account_version,
      account_approval_id,token_hash,expires_at)
      VALUES($1,$2,$3,$4,$5,$6,now()+interval '24 hours')`,
      [this.identity.tenantId,userId,p.id,version,approvalId,digest(token)]);
    return {token,expiresInHours:24};
  }

  async command(p:Principal,input:unknown) {
    const cmd=commandSchema.parse(input);
    return this.identity.scope(async tx=>{
      const scope=await this.operator(tx,p);
      if(cmd.kind==='invite'){
        invariant(false,'TELEGRAM_APPROVAL_REQUIRED','Thành viên mới cần đăng ký và được duyệt.',409);
      }

      invariant(p.id===this.identity.adminId||['propose_access_change','access','propose_pilot_reissue','issue_pilot_reissue','reissue'].includes(cmd.kind),
        'ACCOUNT_ADMIN_REQUIRED','Cần quyền quản trị tài khoản.',403);
      invariant(cmd.userId.toLowerCase()!==p.id.toLowerCase() && cmd.userId.toLowerCase()!==this.identity.adminId?.toLowerCase(),'ACCOUNT_SCOPE_DENIED','Tài khoản quản trị được quản lý riêng.',403);
      const user=(await tx.query<Account>(`SELECT ${summary} FROM identity.users WHERE id=$1 FOR UPDATE`,[cmd.userId])).rows[0];
      invariant(user,'ACCOUNT_SCOPE_DENIED','Tài khoản ngoài phạm vi được cấp.',404);
      const before=await this.identity.grants(tx,user.id);
      this.validate(before,scope);
      invariant(user.version===cmd.expectedVersion,'VERSION_CONFLICT','Tài khoản đã thay đổi. Tải lại trước khi lưu.',409);
      let directAccess:string|undefined;
      let decision={proposedBy:p.id,decidedBy:p.id};
      if(cmd.kind==='propose_access_change') {
        const staged=await this.proposeAccessChange(tx,p,scope,user,before,cmd.grants,cmd.reason);
        directAccess=staged.approvalId;
        await decideNow(tx,p,directAccess);
      }
      if(cmd.kind==='cancel_access_change') return this.cancelAccessChange(tx,p,user,cmd.approvalId,cmd.reason);
      let pilotApprovalId:string|undefined;
      if(cmd.kind==='propose_pilot_reissue'||cmd.kind==='issue_pilot_reissue') {
        const pilot=(await this.pilotReissues(tx,p,[user.id])).get(user.id);
        invariant(pilot,'INVITATION_UNAVAILABLE','Không có lời mời thử hết hạn phù hợp với tài khoản này.',409);
        let ballotId:string;
        if(cmd.kind==='propose_pilot_reissue') {
          const ballot=await this.proposeRegistration(tx,p,scope,pilot.registrationId,grantsSchema.parse(before),
            'Cấp lại lời mời, giữ nguyên quyền. '+cmd.reason,user.version);
          await decideNow(tx,p,ballot.approvalId);
          ballotId=ballot.approvalId;
        } else {
          invariant(pilot.ballot.approvalId===cmd.approvalId&&pilot.ballot.state==='approved',
            'APPROVAL_NOT_READY','Cần đúng phiếu đã được duyệt.',409);
          ballotId=cmd.approvalId;
        }
        const approval=await approvalReady(tx,this.identity,ballotId,'registration');
        invariant(approval.registration_id===pilot.registrationId&&approval.subject_account_version===user.version,
          'VERSION_CONFLICT','Phiếu không khớp với tài khoản. Tải lại để kiểm tra.',409);
        const frozen=(await tx.query<{grants:unknown}>('SELECT grants FROM identity.account_approvals WHERE id=$1',[approval.id])).rows[0];
        invariant(sameGrants(grantsSchema.parse(frozen.grants),before),'VERSION_CONFLICT','Phạm vi đã đổi. Cần trình lại.',409);
        await this.markIssued(tx,approval.id);
        decision={proposedBy:approval.proposer_id,decidedBy:approval.decidedBy};
        pilotApprovalId=approval.id;
      }
      const nextVersion=user.version+1;
      let accessApprovalId:string|undefined;
      let proposerDetail:{proposedBy:string;proposerNoLongerCoordinator?:true}|undefined;
      if(cmd.kind==='access'||cmd.kind==='propose_access_change') {
        invariant(user.activated && (user.active||p.id===this.identity.adminId),'TELEGRAM_APPROVAL_REQUIRED',
          'Cần tài khoản đã kích hoạt.',409);
        this.validate(cmd.grants,scope);
        // Reducing access needs no ballot. Widening it needs an approved access-change ballot for this account, frozen at this
        // account version, whose grants are exactly these grants.
        if(widensAccess(before,cmd.grants)) {
          const ballot=(await tx.query<{id:string;grants:ProjectGrant[];subject_account_version:number;previous_grants:ProjectGrant[];proposer_id:string}>(`SELECT id,grants,subject_account_version,previous_grants,proposer_id
            FROM identity.account_approvals WHERE kind='access_change' AND subject_user_id=$1 AND state='approved' AND expires_at>now()
            ORDER BY created_at DESC LIMIT 1`,[user.id])).rows[0];
          invariant(ballot&&ballot.subject_account_version===user.version&&sameGrants(grantsSchema.parse(ballot.grants),cmd.grants)
            &&sameGrants(grantsSchema.parse(ballot.previous_grants),before),
            'TELEGRAM_APPROVAL_REQUIRED','Mở rộng quyền cần phiếu duyệt Telegram mới.',409);
          // Task 7c: two checks for a ballot a project coordinator proposed only; a ballot the admin proposed goes on exactly as before.
          if(ballot.id!==directAccess&&ballot.proposer_id!==this.identity.adminId?.toLowerCase()) {
            // (1) S1 of the old gate: a coordinator ballot adds doc_approve:* codes to one project and nothing else
            const delta=docApprovalDelta(grantsSchema.parse(ballot.previous_grants),grantsSchema.parse(ballot.grants));
            invariant(delta,'TELEGRAM_APPROVAL_REQUIRED','Mở rộng quyền cần phiếu duyệt Telegram mới.',409);
            // (2) OQ-37 (c), N2 of gate round 1: read in this transaction, which holds the account-admin row FOR UPDATE (`operator`). The admin
            // applies what the page showed: a missing or different value is a conflict, never applied. An equal value goes on, even false.
            // Plain read, no lock: every application write of memberships, users.active or account_version runs in this service, after
            // `operator` locked the admin row. Under READ COMMITTED (a plain BEGIN, db.ts) this is the committed value. Under REPEATABLE READ
            // the snapshot would predate that lock, so this read would have to lock, or the echo could match a stale value.
            const actual=(await this.identity.activeProjectRole(tx,ballot.proposer_id,delta.projectId))==='manager';
            invariant(cmd.kind==='access'&&cmd.proposerIsCoordinator===actual,'VERSION_CONFLICT','Tình trạng người trình đã đổi. Tải lại để xem trước khi áp.',409);
            proposerDetail={proposedBy:ballot.proposer_id,...(actual?{}:{proposerNoLongerCoordinator:true as const})};
          }
          const approval=await approvalReady(tx,this.identity,ballot.id,'access_change');
          await this.markIssued(tx,approval.id);
          decision={proposedBy:approval.proposer_id,decidedBy:approval.decidedBy};
          accessApprovalId=approval.id;
        }
        await this.setGrants(tx,user.id,cmd.grants);
      }
      if(cmd.kind==='disable'||cmd.kind==='access'||cmd.kind==='propose_access_change'||cmd.kind==='revoke_sessions'){
        await tx.query('UPDATE identity.sessions SET revoked_at=now(),updated_at=now() WHERE user_id=$1 AND revoked_at IS NULL',[user.id]);
      }
      if(!user.activated) {
        // Consuming the old invite also closes its unissued ballot (e.g. disable/cancel during voting).
        await tx.query(`UPDATE identity.account_approvals a SET state='expired',updated_at=now()
          FROM identity.pilot_onboarding_exceptions e
          WHERE (a.tenant_id,a.registration_id)=(e.tenant_id,e.registration_id)
            AND e.tenant_id=$1 AND e.user_id=$2 AND a.subject_account_version=$3
            AND a.kind='registration' AND a.state IN ('pending','approved')`,[p.tenantId,user.id,user.version]);
        await tx.query('UPDATE identity.invitations SET consumed_at=now(),updated_at=now() WHERE user_id=$1 AND consumed_at IS NULL',[user.id]);
      }
      if(cmd.kind==='reissue'||cmd.kind==='cancel')
        invariant(user.active&&!user.activated,'INVITATION_UNAVAILABLE','Tài khoản không còn chờ kích hoạt.',409);
      if(cmd.kind==='disable'||cmd.kind==='access'||cmd.kind==='propose_access_change'){
        await tx.query('UPDATE identity.telegram_codes SET consumed_at=now(),updated_at=now() WHERE user_id=$1 AND consumed_at IS NULL',[user.id]);
      }
      if(cmd.kind==='verify_github'||cmd.kind==='unlink_github'){
        invariant(user.active&&user.activated,'ACCOUNT_INACTIVE','Cần tài khoản đang hoạt động.',409);
        await tx.query('UPDATE identity.github_links SET ended_at=now(),updated_at=now() WHERE user_id=$1 AND ended_at IS NULL',[user.id]);
        if(cmd.kind==='verify_github'){
          const link=await tx.query(`INSERT INTO identity.github_links(tenant_id,user_id,github_id,source_id,verified_by)
            VALUES($1,$2,$3,$4,$5) ON CONFLICT DO NOTHING RETURNING id`,[p.tenantId,user.id,cmd.githubId,cmd.sourceId,p.id]);
          invariant(link.rows.length,'IDENTITY_CONFLICT','Tài khoản GitHub đã được xác minh cho người khác.',409);
        }
      }
      const active=cmd.kind==='disable'?false:cmd.kind==='enable'?true:user.active;
      const updated=(await tx.query<Account>(`UPDATE identity.users SET active=$2,account_version=$3,updated_at=now()
        WHERE id=$1 RETURNING ${summary}`,[user.id,active,nextVersion])).rows[0];
      const approved=(await tx.query<{account_approval_id:string}>(`SELECT account_approval_id FROM identity.invitations
        WHERE user_id=$1 AND account_approval_id IS NOT NULL ORDER BY created_at DESC LIMIT 1`,[user.id])).rows[0];
      if(cmd.kind==='reissue') invariant(approved,'TELEGRAM_APPROVAL_REQUIRED','Chưa có phiếu duyệt Telegram.',409);
      const invitationApproval=pilotApprovalId??(cmd.kind==='reissue'?approved.account_approval_id:undefined);
      const invitation=invitationApproval?await this.issue(tx,p,user.id,nextVersion,invitationApproval):undefined;
      const action=cmd.kind==='propose_access_change'?'access':cmd.kind==='propose_pilot_reissue'?'issue_pilot_reissue':cmd.kind;
      await this.audit(tx,p,user.id,'account_'+action,{
        ...decision,...(invitationApproval?{before,after:before,approvalId:invitationApproval}:{}),
        reason:cmd.reason,previousVersion:user.version,version:nextVersion,previousActive:user.active,active,...(pilotApprovalId?{approvalId:pilotApprovalId}:{}),
        ...(cmd.kind==='access'||cmd.kind==='propose_access_change'?{before,after:cmd.grants,...(accessApprovalId?{approvalId:accessApprovalId}:{}),...proposerDetail}:{}),
        ...(cmd.kind==='verify_github'?{githubId:cmd.githubId,sourceId:cmd.sourceId}:{}),
      });
      return {user:updated,invitation,approvalId:invitationApproval??accessApprovalId};
    });
  }

  /** Stage a decision for the current version. The caller votes and applies it before commit. */
  private async proposeAccessChange(tx:Queryable,p:Principal,scope:Set<string>,user:Account,before:ProjectGrant[],grants:ProjectGrant[],reason:string) {
    invariant(user.active&&user.activated,'ACCOUNT_INACTIVE','Cần tài khoản đang hoạt động.',409);
    this.validate(grants,scope);
    invariant(widensAccess(before,grants),'ACCESS_CHANGE_NOT_NEEDED','Thay đổi chỉ giảm quyền; áp trực tiếp, không cần phiếu.',409);
    // Ballots past their deadline, or frozen at an older account version, can never apply: close them before checking for an open one.
    const expired=(await tx.query<{id:string}>(`UPDATE identity.account_approvals SET state='expired',updated_at=now()
      WHERE kind='access_change' AND subject_user_id=$1 AND state IN ('pending','approved')
        AND (expires_at<=now() OR subject_account_version<>$2) RETURNING id`,[user.id,user.version])).rows.map(row=>row.id);
    const open=(await tx.query<{id:string}>(`SELECT id FROM identity.account_approvals
      WHERE kind='access_change' AND subject_user_id=$1 AND state IN ('pending','approved')`,[user.id])).rows[0];
    invariant(!open,'APPROVAL_PENDING','Đã có phiếu duyệt còn hiệu lực.',409);
    const traceId=randomUUID();
    const seats=await verifiedApprovalSeats(tx,this.identity,user.id);
    const proposal=(await tx.query<{id:string}>(`INSERT INTO identity.account_approvals
      (tenant_id,kind,subject_user_id,subject_account_version,previous_grants,proposer_id,grants,reason)
      VALUES($1,'access_change',$2,$3,$4,$5,$6,$7) RETURNING id`,[p.tenantId,user.id,user.version,
      JSON.stringify(before),p.id,JSON.stringify(grants),reason])).rows[0];
    for(const seat of seats) await tx.query(`INSERT INTO identity.account_approval_voters
      (approval_id,tenant_id,seat,user_id) VALUES($1,$2,$3,$4)`,[proposal.id,p.tenantId,seat.seat,seat.user_id]);
    await this.audit(tx,p,user.id,'access_change_proposed',
      {approvalId:proposal.id,accountVersion:user.version,before,after:grants,reason,traceId,...(expired.length?{expiredApprovalIds:expired}:{})});
    return {approvalId:proposal.id};
  }

  /** Task 7c, OQ-36 (d), OQ-49 (a), OQ-51 (b): the account admin closes an open access-change ballot of this account that a project coordinator
   * proposed, pending or approved, frozen at the account's current version (R3 of gate round 1: a ballot frozen at an older version is dead and
   * is not found). Only the ballot state changes, to `expired`; the reason is in the event. Nothing here writes identity.users, sessions,
   * invitations, Telegram codes or memberships, so the account version stays as it is. */
  private async cancelAccessChange(tx:Queryable,p:Principal,user:Account,approvalId:string,reason:string) {
    const ballot=(await tx.query<{id:string;state:string;proposer_id:string;subject_account_version:number}>(`SELECT id,state,
      proposer_id,subject_account_version FROM identity.account_approvals
      WHERE id=$1 AND kind='access_change' AND subject_user_id=$2 AND subject_account_version=$3 FOR UPDATE`,[approvalId,user.id,user.version])).rows[0];
    invariant(ballot,'APPROVAL_NOT_FOUND','Không tìm thấy phiếu duyệt.',404);
    invariant(ballot.proposer_id!==this.identity.adminId?.toLowerCase(),
      'BALLOT_CANCEL_NOT_ALLOWED','Lệnh huỷ chỉ áp cho phiếu do điều phối dự án trình.',403);
    // Codex gate round 1, P1: the deadline is read on the statement clock, in a statement of its own once the row lock is held. now() is the
    // start of this transaction, which may have waited at `operator`; and a FOR UPDATE that waited on the row (a vote holds it) returns what it
    // computed before the wait unless the holder changed the row. expires_at never changes after the insert. The stamp is the statement clock too.
    const deadline=(await tx.query<{overdue:boolean}>('SELECT expires_at<=clock_timestamp() AS overdue FROM identity.account_approvals WHERE id=$1',[ballot.id])).rows[0];
    invariant(deadline?.overdue===false&&(ballot.state==='pending'||ballot.state==='approved'),'APPROVAL_CLOSED','Phiếu đã kết thúc hoặc hết hạn.',409);
    await tx.query(`UPDATE identity.account_approvals SET state='expired',updated_at=clock_timestamp() WHERE id=$1`,[ballot.id]);
    await this.audit(tx,p,user.id,'access_change_cancelled',{approvalId:ballot.id,reason,previousState:ballot.state,proposerId:ballot.proposer_id,
      frozenVersion:ballot.subject_account_version,accountVersion:user.version});
    return {user,invitation:undefined,cancelledApprovalId:ballot.id};
  }
}
