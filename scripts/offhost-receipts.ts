/** Serialized, offline receipt log. Replay verifies every stored signature against a pinned key.
 * A separate trusted watermark guards against replacement by a valid but stale prefix. */
import {createPublicKey,type KeyObject} from 'node:crypto';
import {z} from 'zod';
import {canonical,ensure,envelope,record,tierSchema,type Envelope,type Source,type Tier} from './offhost-contract';
import {acceptReceipt,provision,type Ledger} from './offhost-fetch-status';
import {checkpoint,resume} from './offhost-state';
import {verifyRemote,type VersionReader} from './offhost-verify-remote';

type Role='verifier'|'status';
export type Trust={scope:string; keySha256:string; sources:Source[]; watermark:Pick<Ledger,'sequence'|'stamp'>};
type Store={ledger:Ledger; history:Envelope[]};

function findSource(trust:Trust,id:string) {
  const rows=trust.sources.filter(s=>s.id===id && s.scope===trust.scope);
  ensure(rows.length===1,'UNKNOWN_OR_AMBIGUOUS_SOURCE');
  return record.parse(rows[0]);
}

export function replay(dir:string,role:Role,trust:Trust,key:KeyObject,now:number):Store {
  const history=z.array(envelope).parse(resume(dir,role));
  const mark=trust.watermark;
  ensure(Number.isSafeInteger(mark.sequence) && mark.sequence>=0 &&
    history.length>=mark.sequence,'CURSOR_LOST');
  let ledger=provision(trust.scope,trust.keySha256);
  if (!mark.sequence) ensure(mark.stamp===ledger.stamp,'CURSOR_MISMATCH');
  for (const [i,packet] of history.entries()) {
    ensure(packet.body.sequence===i+1,'INVALID_LOG_ORDER');
    ledger=acceptReceipt(ledger,findSource(trust,packet.body.id),packet.body.tier,packet,key,now);
    if (ledger.sequence===mark.sequence) ensure(ledger.stamp===mark.stamp,'CURSOR_MISMATCH');
  }
  return {ledger,history};
}

// Save before making a signed packet visible. On a lost response, resend the saved sequence.
// Always replay and reconcile to an independently retained watermark after a crash.
export async function verifyAndStore(dir:string,trust:Trust,reader:VersionReader,id:string,
                                     tier:Tier,signer:KeyObject,now:number):Promise<Envelope> {
  const key=createPublicKey(signer);
  const {ledger,history}=replay(dir,'verifier',trust,key,now);
  const source=findSource(trust,id);
  const prior=ledger.entries.find(e=>e.source.id===id && e.tier===tier);
  const packet=await verifyRemote(reader,source,tierSchema.parse(tier),ledger.sequence+1,now,signer,prior?.pin);
  acceptReceipt(ledger,source,tier,packet,key,now);
  checkpoint(dir,'verifier',[...history,packet]);
  return packet;
}

// The status reader sees signed metadata only. Never advance its cursor on failed storage.
export function receiveAndStore(dir:string,trust:Trust,input:unknown,key:KeyObject,now:number):Ledger {
  const packet=envelope.parse(input);
  const {ledger,history}=replay(dir,'status',trust,key,now);
  const source=findSource(trust,packet.body.id);
  const next=acceptReceipt(ledger,source,packet.body.tier,packet,key,now);
  if (ledger.sequence===next.sequence) {
    ensure(canonical(history.at(-1))===canonical(packet),'REPLAY_CONFLICT');
    return ledger;
  }
  checkpoint(dir,'status',[...history,packet]);
  return next;
}
