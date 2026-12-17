import {sign,type KeyObject} from 'node:crypto';
import {assertPair,assertProof,canonical,ensure,epoch,hex,objectName,proof,record,result,tierSchema,
  type Envelope,type Pair,type Proof,type Result,type Source,type Tier} from './offhost-contract';

export interface VersionReader {
  versions(bucket:Tier,key:string):Promise<{id:string;deleted:boolean;latest:boolean}[]>;
  read(bucket:Tier,key:string,version:string):Promise<{
    data:Buffer; version:string; created:number; retainUntil:number; mode:string; sse:string;
  }>;
}

async function retrieve(reader:VersionReader, source:Source, tier:Tier, at:number, previous?:Proof,
                        historical=false) {
  const pins=[];
  const bodies:Buffer[]=[];
  for (const side of [false,true]) {
    const key=objectName(source,side);
    const prior=side?previous?.sidecar:previous?.cipher;
    let version=prior?.version;
    if (!historical) {
      const list=await reader.versions(tier,key);
      ensure(list.length===1 && list[0].latest===true && list[0].deleted===false &&
        (!prior || list[0].id===prior.version),'UNEXPECTED_VERSION');
      version=list[0].id;
    }
    ensure(version && version!=='null','VERSION_REQUIRED');
    const object=await reader.read(tier,key,version);
    ensure(object.version===version && object.mode==='COMPLIANCE' && object.sse==='AES256','PROTECTION_INVALID');
    const data=Buffer.from(object.data);
    const observed={version,created:object.created,retainUntil:object.retainUntil,sha256:hex(data)};
    if (prior) ensure(prior.sha256===observed.sha256 && prior.created===observed.created &&
      prior.retainUntil<=observed.retainUntil,'PIN_CHANGED');
    bodies.push(data);
    pins.push(observed);
  }
  const pair={cipher:bodies[0],sidecar:bodies[1]};
  assertPair(source,pair);
  const evidence=proof.parse({cipher:pins[0],sidecar:pins[1]});
  assertProof(source,tier,evidence,at);
  return {evidence,pair};
}

// The verifier owns its signing key and version ledger. It has no write permission on the archive.
export async function verifyRemote(reader:VersionReader,source:Source,tier:Tier,sequence:number,
                                  now:number,signer:KeyObject,previous?:Proof):Promise<Envelope> {
  ensure(signer.type==='private' && signer.asymmetricKeyType==='ed25519','SIGNER_REQUIRED');
  source=record.parse(source);
  if (previous) previous=proof.parse(previous);
  ensure(source.captured<=now+60000,'SOURCE_IN_FUTURE');
  tierSchema.parse(tier);
  epoch.parse(now);
  const common={purpose:'oq72-pair-v1' as const,scope:source.scope,id:source.id,policy:source.policy,
    bytes:source.bytes,cipherSha256:source.cipherSha256,tier,sequence,verified:now};
  let body:Result;
  try {
    const {evidence}=await retrieve(reader,source,tier,now,previous);
    body={...common,ok:true,proof:evidence};
  } catch {
    body={...common,ok:false,reason:'PAIR_UNVERIFIED'};
  }
  result.parse(body);
  return {body,signature:sign(null,Buffer.from(canonical(body)),signer).toString('base64')};
}

// Only for a previously verified immutable version. Never select the latest revision here.
export async function readPinned(reader:VersionReader,source:Source,tier:Tier,
                                 pinned:Proof,now:number):Promise<Pair> {
  return (await retrieve(reader,record.parse(source),tierSchema.parse(tier),epoch.parse(now),
    proof.parse(pinned),true)).pair;
}
