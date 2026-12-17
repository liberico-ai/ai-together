/** Offline OQ-72 transport contract. No environment, network or cloud client here. */
import {createHash} from 'node:crypto';
import {z} from 'zod';

export const day = 86_400_000;
export const periods = {daily:30, weekly:56, monthly:366} as const;
export const tierSchema = z.enum(['daily','weekly','monthly']);
export type Tier = z.infer<typeof tierSchema>;
export const maxBytes = 540 * 1024 * 1024;
export const hex = (b: Uint8Array | string) => createHash('sha256').update(b).digest('hex');
export const digest = z.string().regex(/^[a-f0-9]{64}$/);
export const id = z.string().regex(/^[a-f0-9]{32}$/);
export const scope = z.string().regex(/^[a-z0-9][a-z0-9-]{0,47}$/);
export const epoch = z.number().int().positive().max(8_640_000_000_000_000);
export const bytes = z.number().int().positive().max(maxBytes);
export const policy = z.literal('liberico-v1');

export function ensure(condition: unknown, code: string): asserts condition {
  if (!condition) throw new Error(code);
}

const preparation = z.strictObject({
  ok:z.literal(true), tables:z.literal(81), sourceSha256:digest, exportSha256:digest,
  omitted:z.number().int().nonnegative(), policy, id, bytes, cipherSha256:digest,
  snapshotUtc:z.string().regex(/^\d{8}T\d{6}Z$/),
});
export const record = z.strictObject({scope, id, policy, bytes, cipherSha256:digest, captured:epoch});
export type Source = z.infer<typeof record>;
export type Pair = {cipher:Buffer; sidecar:Buffer};

// Keep cleartext hashes, counts, identity and arbitrary fields off the transfer interface.
export function acceptPreparation(receipt:unknown, deployment:string, now:number):Source {
  const p = preparation.safeParse(receipt);
  ensure(p.success, 'PREPARATION_INVALID');
  const {id,bytes,cipherSha256,snapshotUtc,policy} = p.data;
  const captured = Date.parse(snapshotUtc.replace(/^(.{4})(..)(..)T(..)(..)(..)Z$/, '$1-$2-$3T$4:$5:$6Z'));
  ensure(Number.isFinite(captured) && captured <= now + 60000 &&
    new Date(captured).toISOString().replace(/[-:]|\.000/g,'') === snapshotUtc, 'CAPTURE_INVALID');
  return record.parse({scope:deployment,id,policy,bytes,cipherSha256,captured});
}

export function requiredTiers(source:Source):Tier[] {
  const local = new Date(source.captured + 7*3600000);
  const result:Tier[] = ['daily'];
  if (local.getUTCDay() === 0) result.push('weekly');
  if (local.getUTCDate() === 1) result.push('monthly');
  return result;
}

export const objectName = (source:Source, side:boolean) =>
  source.scope + '/' + source.id + '.age' + (side ? '.sha256' : '');

export function assertPair(source:Source, pair:Pair):void {
  ensure(pair.cipher.length === source.bytes && pair.cipher.length <= maxBytes &&
    pair.cipher.subarray(0,22).equals(Buffer.from('age-encryption.org/v1\n')) &&
    hex(pair.cipher) === source.cipherSha256, 'CIPHER_INVALID');
  ensure(pair.sidecar.equals(Buffer.from(source.cipherSha256 + '  ' + source.id + '.age\n')), 'SIDECAR_INVALID');
}

const version = z.string().min(1).max(1024).regex(/^[\x21-\x7e]+$/).refine(v=>v!=='null');
export const pin = z.strictObject({
  version, sha256:digest, created:epoch, retainUntil:epoch,
});
export const proof = z.strictObject({cipher:pin, sidecar:pin});
export type Proof = z.infer<typeof proof>;
const message = z.strictObject({
  purpose:z.literal('oq72-pair-v1'), scope, id, policy, bytes, cipherSha256:digest,
  tier:tierSchema, sequence:z.number().int().positive().safe(), verified:epoch,
});
export const result = z.discriminatedUnion('ok',[
  message.extend({ok:z.literal(true), proof}),
  message.extend({ok:z.literal(false), reason:z.literal('PAIR_UNVERIFIED')}),
]);
export type Result = z.infer<typeof result>;
export const envelope = z.strictObject({body:result, signature:z.string().regex(/^[A-Za-z0-9+/]{86}==$/)});
export type Envelope = z.infer<typeof envelope>;

// Restricted canonical JSON: plain known keys, ASCII strings, booleans and safe integers only.
export function canonical(value:unknown):string {
  if (typeof value==='string' || typeof value==='boolean' || Number.isSafeInteger(value))
    return JSON.stringify(value);
  ensure(value && typeof value==='object' && !Array.isArray(value),'INVALID_CANONICAL_VALUE');
  const obj = value as Record<string,unknown>;
  return '{' + Object.keys(obj).sort().map(k=>JSON.stringify(k)+':'+canonical(obj[k])).join(',') + '}';
}

export function assertProof(source:Source, tier:Tier, evidence:Proof, verified:number):void {
  ensure(evidence.cipher.sha256===source.cipherSha256 &&
    evidence.sidecar.sha256===hex(source.cipherSha256 + '  ' + source.id + '.age\n'), 'PROOF_MISMATCH');
  for (const p of [evidence.cipher,evidence.sidecar]) {
    ensure(p.created >= source.captured-60000 && p.created <= verified+60000 &&
      p.retainUntil >= p.created + periods[tier]*day && p.retainUntil > verified,'RETENTION_INVALID');
  }
}
