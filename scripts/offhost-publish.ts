import {z} from 'zod';
import {acceptPreparation, assertPair, canonical, ensure, epoch, hex, objectName, record,
  requiredTiers, tierSchema, type Pair, type Source, type Tier} from './offhost-contract';

// Separate bucket per tier. A future transport must enforce TLS and supply only put.
export type ConditionalPut = Readonly<{
  Bucket:Tier; Key:string; Body:Buffer; IfNoneMatch:'*'; ServerSideEncryption:'AES256';
  ChecksumAlgorithm:'SHA256'; ChecksumSHA256:string; tls:true;
}>;
export interface WriteOnly {
  put(request:ConditionalPut):Promise<200|409|412>;
}

const backoffMinutes = [15,30,60,180,360,720] as const;
const job = z.strictObject({
  source:record, tier:tierSchema, attempts:z.number().int().min(0).max(backoffMinutes.length+1),
  due:epoch, phase:z.enum(['queued','retry','awaiting-verifier','exhausted'])
});
export type Job = z.infer<typeof job>;
export const queueSchema = z.array(job).max(1536);
export const jobKey = (s:Source,tier:Tier) => [s.scope,s.id,tier].join('/');

export function enqueue(
  queue:Job[], receipt:unknown, scope:string, now:number, budget:number, catchUp:Tier[]=[]
):Job[] {
  const source = acceptPreparation(receipt,scope,now);
  const entries = queueSchema.parse(queue);
  const sizes = new Map<string,number>();
  const keys = new Set<string>();
  for (const entry of entries) {
    const key=jobKey(entry.source,entry.tier);
    ensure(entry.source.scope===scope && !keys.has(key), 'QUEUE_CONFLICT');
    keys.add(key);
    if (source.id===entry.source.id)
      ensure(canonical(entry.source)===canonical(source),'ID_REUSE');
    sizes.set(entry.source.id,entry.source.bytes+128);
  }
  sizes.set(source.id,source.bytes+128);
  ensure(Number.isSafeInteger(budget) && [...sizes.values()].reduce((a,b)=>a+b,0)<=budget,'QUEUE_FULL');
  // Catch-up never rewrites the actual source timestamp. The caller specifies missing tiers.
  for (const tier of new Set([...requiredTiers(source), ...catchUp])) {
    if (!keys.has(jobKey(source,tier)))
      entries.push({source,tier,attempts:0,due:now,phase:'queued'});
  }
  return queueSchema.parse(entries);
}

function request(s:Source,tier:Tier,body:Buffer,side:boolean):ConditionalPut {
  return {Bucket:tier,Key:objectName(s,side),Body:body,tls:true,IfNoneMatch:'*',
    ChecksumAlgorithm:'SHA256',ChecksumSHA256:Buffer.from(hex(body),'hex').toString('base64'),
    ServerSideEncryption:'AES256'};
}

// One serialized writer. A crash before persisting this result replays the identical immutable pair.
// HTTP success or precondition failure says nothing about retention or remote integrity.
export async function publish(
  current:Job, readPair:(id:string)=>Pair, writer:WriteOnly, now:number, enabled=false
):Promise<Job> {
  ensure(enabled===true,'SEND_DISABLED');
  const j=job.parse(current);
  epoch.parse(now);
  if (now<j.due || j.phase==='exhausted') return j;
  ensure(j.attempts<=backoffMinutes.length,'RETRY_LIMIT');
  const pair=readPair(j.source.id);
  // Snapshot both members before the first await, including when the reader reuses mutable buffers.
  const safe={cipher:Buffer.from(pair.cipher),sidecar:Buffer.from(pair.sidecar)};
  assertPair(j.source,safe);
  const attempts=j.attempts+1;
  const due=now+(backoffMinutes[j.attempts]??720)*60000;
  try {
    for (const side of [false,true]) {
      const status=await writer.put(request(j.source,j.tier,side?safe.sidecar:safe.cipher,side));
      if (status===409) throw new Error('WRITE_CONFLICT');
      if (status!==200 && status!==412) throw new Error('PUT_FAILED');
    }
    return {...j, attempts, due, phase:attempts>backoffMinutes.length?'exhausted':'awaiting-verifier'};
  } catch {
    return {...j, attempts, due, phase:attempts>backoffMinutes.length?'exhausted':'retry'};
  }
}
