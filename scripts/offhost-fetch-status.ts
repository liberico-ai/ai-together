import {verify, type KeyObject} from 'node:crypto';
import {z} from 'zod';
import {assertProof,canonical,day,digest,ensure,envelope,epoch,hex,proof,record,requiredTiers,scope,
  tierSchema,type Envelope,type Source,type Tier} from './offhost-contract';
import {jobKey,queueSchema,type Job} from './offhost-publish';

export function fingerprint(key:KeyObject):string {
  ensure(key.type==='public' && key.asymmetricKeyType==='ed25519','VERIFIER_KEY_REQUIRED');
  return hex(key.export({format:'der',type:'spki'}));
}

const entry = z.strictObject({
  source:record,tier:tierSchema,ok:z.boolean(),pin:proof.optional(),verified:epoch,
});
const state = z.strictObject({
  scope, key:digest, sequence:z.number().int().nonnegative(),
  verified:z.number().int().nonnegative(), stamp:digest, entries:z.array(entry),
});
export type Ledger = z.infer<typeof state>;

// Explicit provisioning only. Loss of local state requires reconciliation, never auto-bootstrap.
export function provision(deployment:string,pinnedKey:string):Ledger {
  return state.parse({scope:deployment,key:pinnedKey,sequence:0,verified:0,stamp:'0'.repeat(64),entries:[]});
}

export function acceptReceipt(current:Ledger,expected:Source,tier:Tier,input:unknown,
                              key:KeyObject,now:number):Ledger {
  const parsed=state.safeParse(current);
  ensure(parsed.success,'LEDGER_REQUIRED');
  const ledger=parsed.data;
  const source=record.parse(expected);
  epoch.parse(now);
  const packet=envelope.safeParse(input);
  ensure(packet.success && ledger.key===fingerprint(key),'UNTRUSTED_RECEIPT');
  const {body,signature}=packet.data;
  const bytes=Buffer.from(signature,'base64');
  ensure(bytes.toString('base64')===signature &&
    verify(null,Buffer.from(canonical(body)),key,bytes),'BAD_SIGNATURE');
  ensure(body.scope===ledger.scope && body.scope===source.scope && body.tier===tier &&
    body.id===source.id && body.cipherSha256===source.cipherSha256 &&
    body.bytes===source.bytes && body.policy===source.policy,'WRONG_SOURCE');
  ensure(body.verified<=now+60000 && body.verified>=source.captured-60000 &&
    source.captured<=now+60000,'INVALID_TIME');
  const stamp=hex(canonical(packet.data));
  const entries=ledger.entries;
  for (const row of entries) {
    if (row.source.id===source.id) ensure(canonical(row.source)===canonical(source),'ID_REUSE');
  }
  const prior=entries.find(e=>e.source.id===source.id && e.tier===tier);
  if (body.sequence===ledger.sequence) {
    ensure(stamp===ledger.stamp && prior && prior.verified===body.verified,'REPLAY_CONFLICT');
    return ledger;
  }
  ensure(body.sequence===ledger.sequence+1 && body.verified>=ledger.verified,'OUT_OF_ORDER');
  if (body.ok) {
    assertProof(source,tier,body.proof,body.verified);
    for (const side of ['cipher','sidecar'] as const) {
      const old=prior?.pin?.[side], next=body.proof[side];
      ensure(!old || (next.version===old.version && next.created===old.created &&
        next.retainUntil>=old.retainUntil),'PIN_CHANGED');
    }
  }
  const row={source,tier,verified:body.verified,ok:body.ok,pin:body.ok?body.proof:prior?.pin};
  if (prior) entries[entries.indexOf(prior)]=row;
  else entries.push(row);
  return state.parse({...ledger,stamp,verified:body.verified,sequence:body.sequence,entries});
}

// A status reader cannot list or retrieve archive data. Persist the returned state before
// acknowledging delivery. A missing receipt, gap, bad signature or failed checkpoint is an alarm.
export interface StatusReader {next(after:number):Promise<Envelope | null>}
export async function fetchStatus(reader:StatusReader,current:Ledger,sources:Source[],
                                  key:KeyObject,now:number):Promise<Ledger> {
  const packet=await reader.next(state.parse(current).sequence);
  ensure(packet,'NO_RECEIPT');
  const {body}=envelope.parse(packet);
  const source=sources.find(s=>s.id===body.id && s.scope===current.scope);
  ensure(source,'UNKNOWN_SOURCE');
  return acceptReceipt(current,source,body.tier,packet,key,now);
}

export function outstanding(queue:Job[],ledger:Ledger):Job[] {
  const approved=new Map(state.parse(ledger).entries.filter(r=>r.ok && r.pin)
    .map(r=>[jobKey(r.source,r.tier),canonical(r.source)]));
  return queueSchema.parse(queue).filter(j=>approved.get(jobKey(j.source,j.tier))!==canonical(j.source));
}

// Transport only. This does not attest decryption or the separate recovery drill.
export function confirmed(ledger:Ledger,expected:Source,now:number,extra:Tier[]=[]):boolean {
  const s=record.parse(expected);
  epoch.parse(now);
  const rows=state.parse(ledger).entries;
  const local=new Date(now+7*3600000);
  const today=local.toISOString().slice(0,10);
  if (ledger.scope!==s.scope || s.captured>now+60000 || now-s.captured>26*3600000 ||
    ((now+7*3600000)%day>=690*60000 && new Date(s.captured+7*3600000).toISOString().slice(0,10)!==today))
    return false;
  return [...requiredTiers(s),...extra].every(tier=>rows.some(r=>r.tier===tier && r.ok &&
    canonical(r.source)===canonical(s) && r.verified<=now+60000 && r.pin &&
    r.pin.cipher.retainUntil>now && r.pin.sidecar.retainUntil>now));
}
