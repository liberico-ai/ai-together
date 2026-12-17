/** Isolated versioned destination. The harness alone can simulate infrastructure faults. */
import {day,ensure,hex,periods,type Tier} from '../scripts/offhost-contract';
import type {WriteOnly} from '../scripts/offhost-publish';
import type {VersionReader} from '../scripts/offhost-verify-remote';

type Item=Awaited<ReturnType<VersionReader['read']>> & {deleted:boolean};
export function fakeStore(clock:()=>number) {
  let sequence=0;
  const buckets=new Map<string,Item[]>();
  function history(bucket:Tier,key:string):Item[] {
    const name=bucket+'/'+key;
    if (!buckets.has(name)) buckets.set(name,[]);
    return buckets.get(name)!;
  }
  const writer:WriteOnly={
    async put(request) {
      const {Key,Bucket,Body,ChecksumSHA256}=request;
      ensure(Object.keys(request).sort().join(',')===
        'Body,Bucket,ChecksumAlgorithm,ChecksumSHA256,IfNoneMatch,Key,ServerSideEncryption,tls' &&
        request.tls===true && request.ServerSideEncryption==='AES256' && request.IfNoneMatch==='*' &&
        request.ChecksumAlgorithm==='SHA256' && ChecksumSHA256===Buffer.from(hex(Body),'hex').toString('base64') &&
        /^[a-z0-9-]+\/[a-f0-9]{32}\.age(\.sha256)?$/.test(Key),'PUT_DENIED');
      const versions=history(Bucket,Key);
      if (versions.length && !versions[0].deleted) return 412;
      const created=clock();
      versions.unshift({version:'rev-'+(++sequence),data:Buffer.from(Body),created,deleted:false,
        retainUntil:created+periods[Bucket]*day,mode:'COMPLIANCE',sse:'AES256'});
      return 200;
    }
  };
  const reader:VersionReader={
    async versions(bucket,key) {
      return history(bucket,key).map((v,i)=>({id:v.version,deleted:v.deleted,latest:i===0}));
    },
    async read(bucket,key,version) {
      const found=history(bucket,key).find(v=>v.version===version && !v.deleted);
      ensure(found,'NOT_FOUND');
      return {...found,data:Buffer.from(found.data)};
    },
  };
  return {writer:Object.freeze(writer),reader:Object.freeze(reader),history};
}
