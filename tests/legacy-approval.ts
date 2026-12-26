// Synthetic snapshots of pre-035 pending ballots. Never create them through the live one-click command.
import {randomUUID} from 'node:crypto';
import {AccountService,grantsSchema} from '../src/server/accounts';
import {notifyVoters,verifiedApprovalSeats} from '../src/server/account-approval';
import type {IdentityService} from '../src/server/identity';
import type {Principal,ProjectGrant} from '../src/server/types';

export const legacyRegistration=(identity:IdentityService,actor:Principal,cmd:{requestId:string;grants:ProjectGrant[];reason:string;kind?:string},notify=notifyVoters,version?:number)=>
 identity.scope(async tx=>{
  const service=new AccountService(identity);
  const scope=await service['operator'](tx,actor);
  const staged=await service['proposeRegistration'](tx,actor,scope,cmd.requestId,cmd.grants,cmd.reason,version);
  await notify(tx,identity,staged.approvalId,await verifiedApprovalSeats(tx,identity),randomUUID());
  return {...staged,pendingTelegramApproval:true,agreed:0};
 });

export const legacyAccess=(identity:IdentityService,actor:Principal,id:string,grants:ProjectGrant[],reason:string)=>
 identity.scope(async tx=>{
  const service=new AccountService(identity);
  const scope=await service['operator'](tx,actor);
  const user=(await tx.query<{id:string;username:string;name:string;active:boolean;activated:boolean;version:number}>(
    'SELECT id,username,name,active,password_hash IS NOT NULL AS activated,account_version AS version FROM identity.users WHERE id=$1 FOR UPDATE',[id])).rows[0];
  const before=await identity.grants(tx,id);
  const staged=await service['proposeAccessChange'](tx,actor,scope,user,before,grants,reason);
  await notifyVoters(tx,identity,staged.approvalId,await verifiedApprovalSeats(tx,identity,id),randomUUID());
  return {...staged,pendingTelegramApproval:true,agreed:0};
 });

export const legacyAdminProposal=(identity:IdentityService,actor:Principal,cmd:{kind:string;userId:string;expectedVersion:number;grants:unknown;reason:string})=>
 legacyAccess(identity,actor,cmd.userId,grantsSchema.parse(cmd.grants),cmd.reason);
