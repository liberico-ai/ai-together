import {spawnSync} from 'node:child_process';
import {generateKeyPairSync,sign} from 'node:crypto';
import fs,{chmodSync,linkSync,mkdirSync,mkdtempSync,rmSync,symlinkSync,unlinkSync,writeFileSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join,resolve} from 'node:path';
import {afterEach,expect,test,vi} from 'vitest';
import {canonical,day,hex,objectName,type Envelope,type Pair,
  type Result} from '../scripts/offhost-contract';
import {enqueue,publish,queueSchema,type WriteOnly} from '../scripts/offhost-publish';
import {readPinned,verifyRemote,type VersionReader} from '../scripts/offhost-verify-remote';
import {acceptReceipt,confirmed,fetchStatus,fingerprint,outstanding,provision} from '../scripts/offhost-fetch-status';
import {checkpoint,localPair,resume} from '../scripts/offhost-state';
import {receiveAndStore,replay,verifyAndStore} from '../scripts/offhost-receipts';
import {fakeStore} from './offhost-store';

const now=Date.parse('2026-12-17T02:30:00Z');
const minute=60000;
const scope='test-01';
const reference='a'.repeat(32);
const cipher=Buffer.from('age-encryption.org/v1\nsynthetic transport fixture');
const pair={cipher,sidecar:Buffer.from(hex(cipher)+'  '+reference+'.age\n')};
const prepared={id:reference,policy:'liberico-v1',ok:true,tables:81,omitted:9,
  snapshotUtc:'20261217T023000Z',bytes:cipher.length,cipherSha256:hex(cipher),
  sourceSha256:hex('not for the transport'),exportSha256:hex('also private')};
const jobs=enqueue([],prepared,scope,now,1024);
const job=jobs[0];
const source=job.source;
const {publicKey,privateKey}=generateKeyPairSync('ed25519');
const initial=provision(scope,fingerprint(publicKey));
const verify=(reader:VersionReader,seq=1,at=now)=>verifyRemote(reader,source,'daily',seq,at,privateKey);
const accept=(packet:unknown,ledger=initial,at=now)=>acceptReceipt(ledger,source,'daily',packet,publicKey,at);
const deliver=(writer:WriteOnly,j=job,at=now,p=pair)=>publish(j,()=>p,writer,at,true);
const reSign=(body:Result)=>({body,signature:sign(null,Buffer.from(canonical(body)),privateKey).toString('base64')});
async function ready() {
  const store=fakeStore(()=>now);
  const pending=await deliver(store.writer);
  const receipt=await verify(store.reader);
  if (!receipt.body.ok) throw new Error('FIXTURE_VERIFICATION_FAILED');
  return {...store,pending,receipt,pin:receipt.body.proof};
}
const scratch:string[]=[];
function temp() {
  const dir=mkdtempSync(join(tmpdir(),'offhost-lab-'));
  scratch.push(dir);
  return dir;
}
afterEach(()=>{ for (const dir of scratch.splice(0)) rmSync(dir,{recursive:true,force:true}); });

test('default deny, private provenance stays local, no read/delete path for writer',async()=>{
  const store=fakeStore(()=>now);
  expect(Object.keys(store.writer)).toEqual(['put']);
  expect(Object.keys(store.reader).sort()).toEqual(['read','versions']);
  await expect(publish(job,()=>pair,store.writer,now)).rejects.toThrow('SEND_DISABLED');
  expect(JSON.stringify(jobs)).not.toContain(prepared.sourceSha256);
  expect(JSON.stringify(jobs)).not.toContain(prepared.exportSha256);
  expect(enqueue(jobs,prepared,scope,now,1024)).toEqual(jobs);
  expect(()=>enqueue(jobs,{...prepared,bytes:9},scope,now,1024)).toThrow('ID_REUSE');
  expect(()=>enqueue(jobs,prepared,scope,now,1)).toThrow('QUEUE_FULL');
  for (const invalid of [{ok:false},{tables:80},{policy:'other'},{id:'../x'},{annotation:'extra'},
    {snapshotUtc:'20260230T000000Z'},{snapshotUtc:'20261217T023101Z'}]) {
    expect(()=>enqueue([],{...prepared,...invalid},scope,now,1024)).toThrow();
  }
});

test('ICT Sunday and first of month overlap, retention starts at PUT, replay keeps capture',async()=>{
  const all=enqueue([],{...prepared,snapshotUtc:'20261031T170000Z'},scope,now,1024);
  expect(all.map(j=>j.tier)).toEqual(['daily','weekly','monthly']);
  const store=fakeStore(()=>now);
  let ledger=initial;
  for (const [i,j] of all.entries()) {
    await deliver(store.writer,j);
    const packet=await verifyRemote(store.reader,j.source,j.tier,i+1,now,privateKey);
    if (!packet.body.ok) throw new Error('unexpected failure');
    for (const member of Object.values(packet.body.proof))
      expect(member.retainUntil-now).toBe([30,56,366][i]*day);
    ledger=acceptReceipt(ledger,j.source,j.tier,packet,publicKey,now);
    expect(outstanding(all,ledger)).toHaveLength(2-i);
  }
  expect(confirmed(ledger,all[0].source,now)).toBe(false);
  expect(enqueue(jobs,prepared,scope,now,1024,['weekly','weekly'])).toHaveLength(2);
});

test.each(['cipher','sidecar'] as const)('invalid local %s stops before first PUT',async member=>{
  const put=vi.fn();
  await expect(deliver({put},job,now,{...pair,[member]:Buffer.from('wrong')})).rejects.toThrow();
  expect(put).not.toHaveBeenCalled();
});

test('both buffers are frozen before first await and 200/412 do not confirm a copy',async()=>{
  const store=fakeStore(()=>now);
  const local={cipher:Buffer.from(cipher),sidecar:Buffer.from(pair.sidecar)};
  const pending=await deliver({put(req){local.sidecar.fill(0);return store.writer.put(req);}},job,now,local);
  expect(pending.phase).toBe('awaiting-verifier');
  expect(outstanding([pending],initial)).toHaveLength(1);
  const dup=await deliver(store.writer);
  expect(dup.phase).toBe('awaiting-verifier');
  expect(confirmed(initial,source,now)).toBe(false);
  const receipt=await verify(store.reader);
  expect(confirmed(accept(receipt),source,now)).toBe(true);
  for (const side of [true,false]) expect(store.history('daily',objectName(source,side))).toHaveLength(1);
});

test.each(['between','response','409'])('bounded retry reuses bytes after %s loss',async fault=>{
  const store=fakeStore(()=>now);
  const failed=await deliver({async put(req){
    if (fault==='409') return 409;
    if (req.Key.endsWith('.sha256') && fault==='between') throw new Error('network');
    const rc=await store.writer.put(req);
    if (fault==='response') throw new Error('no reply');
    return rc;
  }});
  expect(failed.phase).toBe('retry');
  expect((await verify(store.reader)).body.ok).toBe(false);
  expect(await deliver(store.writer,failed,failed.due-1)).toEqual(failed);
  const retried=await deliver(store.writer,failed,failed.due);
  expect(retried.phase).toBe('awaiting-verifier');
  expect((await verify(store.reader,2,failed.due)).body.ok).toBe(true);
  expect(store.history('daily',objectName(source,false))).toHaveLength(1);
});

test('backoff stops, including a busy destination',async()=>{
  let j=job;
  const put=vi.fn(async()=>409 as const);
  for (const minutes of [15,30,60,180,360,720,720]) {
    const t=j.due;
    j=await deliver({put},j,t);
    expect(j.due-t).toBe(minutes*minute);
  }
  expect(j.phase).toBe('exhausted');
  expect(await deliver({put},j,j.due)).toEqual(j);
  expect(put).toHaveBeenCalledTimes(7);
});

test('an existing wrong object gives 412 and independent verification fails',async()=>{
  const store=await ready();
  const versions=store.history('daily',objectName(source,false));
  versions[0].data[25]^=1;
  const pending=await deliver(store.writer);
  expect(pending.phase).toBe('awaiting-verifier');
  const ledger=accept(await verify(store.reader,2),accept(store.receipt));
  expect(confirmed(ledger,source,now)).toBe(false);
  expect(ledger.entries[0].pin).toEqual(store.pin);
  expect(outstanding([pending],ledger)).toHaveLength(1);
});

test.each(['cipher','sidecar','short','mode','sse','version','missing','null','delete','duplicate','clock'])(
  'verifier refuses %s without leaking details',async fault=>{
    const store=await ready();
    const items=store.history('daily',objectName(source,fault!=='cipher'));
    const member=items[0];
    switch (fault) {
      case 'cipher': case 'sidecar': member.data[0]^=1; break;
      case 'short': member.retainUntil--; break;
      case 'mode': member.mode='GOVERNANCE'; break;
      case 'sse': member.sse='aws:kms'; break;
      case 'missing': items.pop(); break;
      case 'null': member.version='null'; break;
      case 'delete': member.deleted=true; break;
      case 'duplicate': items.push({...member,version:'second'}); break;
      case 'clock': member.created+=60001; member.retainUntil+=60001; break;
    }
    const reader=fault!=='version'?store.reader:{...store.reader,
      async read(...args:Parameters<VersionReader['read']>){
        return {...await store.reader.read(...args),version:'wrong'};
      }};
    const packet=await verify(reader);
    expect(packet.body).toMatchObject({ok:false,reason:'PAIR_UNVERIFIED'});
    expect(confirmed(accept(packet),source,now)).toBe(false);
    expect(JSON.stringify(packet)).not.toContain('synthetic');
  });

test('older pinned versions remain retrievable beneath a new version and a delete marker',async()=>{
  const store=await ready();
  for (const side of [true,false]) {
    const v=store.history('daily',objectName(source,side));
    v.unshift({...v[0],version:'new',data:Buffer.from('different')});
    v.unshift({...v[0],version:'marker',deleted:true});
  }
  expect((await verifyRemote(store.reader,source,'daily',2,now,privateKey,store.pin)).body.ok).toBe(false);
  const restored=await readPinned(store.reader,source,'daily',store.pin,now);
  expect(restored.cipher.equals(cipher) && restored.sidecar.equals(pair.sidecar)).toBe(true);
  await expect(readPinned(store.reader,source,'daily',store.pin,now+31*day)).rejects.toThrow();
});

test('signed, pinned and monotone receipts only, exact replay never renews freshness',async()=>{
  const {reader,receipt}=await ready();
  const ledger=accept(receipt);
  expect(accept(receipt,ledger,now+day)).toEqual(ledger);
  expect(confirmed(ledger,source,now+day+53*minute)).toBe(true);
  expect(confirmed(ledger,source,now+day+120*minute)).toBe(false); // 11:30 ICT deadline
  expect(confirmed(ledger,source,now+day+121*minute)).toBe(false);
  expect(()=>accept(receipt,initial,now-60001)).toThrow();
  expect(()=>acceptReceipt(null as never,source,'daily',receipt,publicKey,now)).toThrow('LEDGER_REQUIRED');
  expect(()=>acceptReceipt(initial,source,'weekly',receipt,publicKey,now)).toThrow('WRONG_SOURCE');
  const other=generateKeyPairSync('ed25519');
  expect(()=>acceptReceipt(initial,source,'daily',receipt,other.publicKey,now)).toThrow();
  expect(()=>acceptReceipt(initial,source,'daily',receipt,privateKey,now)).toThrow();
  expect(()=>accept({...receipt,body:{...receipt.body,sequence:2}})).toThrow('BAD_SIGNATURE');
  expect(()=>accept({...receipt,extra:'x'})).toThrow();
  for (const change of [{scope:'unrelated'},{id:'b'.repeat(32)},{bytes:3},{cipherSha256:hex('x')},
    {verified:now+60001},{sequence:3}]) {
    expect(()=>accept(reSign({...receipt.body,...change}))).toThrow();
  }
  const otherTime=await verify(reader,1,now+1);
  expect(()=>accept(otherTime,ledger)).toThrow('REPLAY_CONFLICT');
  const next=accept(await verify(reader,2,now+1),ledger);
  expect(()=>accept(receipt,next)).toThrow('OUT_OF_ORDER');
  expect(()=>accept(reSign({...receipt.body,sequence:3}),next)).toThrow('OUT_OF_ORDER');
  expect(()=>acceptReceipt(ledger,{...source,captured:now-1},'daily',receipt,publicKey,now)).toThrow('ID_REUSE');
});

test('reject signed but altered proof and preserve the original pin after failure',async()=>{
  const {receipt,pin}=await ready();
  const first=accept(receipt);
  if (!receipt.body.ok) throw new Error('unverified');
  for (const delta of [{version:'other'},{sha256:hex('bad')},{retainUntil:now+day}]) {
    const packet=reSign({...receipt.body,sequence:2,proof:{...pin,sidecar:{...pin.sidecar,...delta}}});
    expect(()=>accept(packet,first)).toThrow();
  }
  const failed=accept(await verify(fakeStore(()=>now).reader,2),first);
  expect(failed.entries[0].pin).toEqual(pin);
  expect(()=>accept(receipt,failed)).toThrow('OUT_OF_ORDER');
  const replacement=reSign({...receipt.body,sequence:3,proof:{...pin,cipher:{...pin.cipher,version:'x'}}});
  expect(()=>accept(replacement,failed)).toThrow('PIN_CHANGED');
});

test('status port accepts only known sources and never silently resets lost sequence',async()=>{
  const {receipt}=await ready();
  const status={next:vi.fn(async()=>receipt)};
  const saved=await fetchStatus(status,initial,[source],publicKey,now);
  expect(status.next).toHaveBeenCalledWith(0);
  expect(saved.sequence).toBe(1);
  await expect(fetchStatus(status,initial,[],publicKey,now)).rejects.toThrow('UNKNOWN_SOURCE');
  await expect(fetchStatus({next:async()=>null},saved,[source],publicKey,now)).rejects.toThrow('NO_RECEIPT');
});

test('crash after PUT before checkpoint replays exact local bytes and fsyncs the approved cursor',async()=>{
  const dir=temp(), folder=join(dir,reference);
  mkdirSync(folder,{mode:0o700});
  const target=join(folder,reference+'.age');
  writeFileSync(target,cipher,{mode:0o600});
  expect(()=>localPair(dir,reference)).toThrow('PAIR_INCOMPLETE');
  writeFileSync(target+'.sha256',pair.sidecar,{mode:0o600});
  const store=fakeStore(()=>now);
  checkpoint(dir,'queue',jobs);
  const send=()=>publish(queueSchema.parse(resume(dir,'queue'))[0],id=>localPair(dir,id),store.writer,now,true);
  await send(); // process exits before saving the return value
  const retry=await send();
  expect(store.history('daily',objectName(source,false))).toHaveLength(1);
  const packet=await verify(store.reader);
  checkpoint(dir,'verifier',[packet]);
  const ledger=accept((resume(dir,'verifier') as Envelope[])[0]);
  checkpoint(dir,'status',ledger);
  expect(resume(dir,'status')).toEqual(ledger);
  checkpoint(dir,'queue',outstanding([retry],ledger));
  expect(resume(dir,'queue')).toEqual([]);
  expect(()=>checkpoint(dir,'queue','x'.repeat(8*1024*1024))).toThrow('CHECKPOINT_FULL');
  expect(resume(dir,'queue')).toEqual([]);
  writeFileSync(join(dir,'status.json'),'{"body":"bad","checksum":"bad"}');
  expect(()=>resume(dir,'status')).toThrow('CHECKPOINT_CORRUPT');
  expect(()=>localPair(dir,'../')).toThrow();
  const other=join(dir,'other');
  linkSync(target,other);
  expect(()=>localPair(dir,reference)).toThrow();
  unlinkSync(target);
  symlinkSync(other,target);
  expect(()=>localPair(dir,reference)).toThrow();
  chmodSync(dir,0o755);
  expect(()=>checkpoint(dir,'queue',jobs)).toThrow('PRIVATE_DIRECTORY_REQUIRED');
});

const bins=process.env.OQ72_TEST_AGE_BIN;
test.skipIf(!bins)('real PG16 synthetic data through the PR1 age worker and PR2 destination double',async()=>{
  const args=['run','--rm','--network','none','--user','postgres','--read-only','--cap-drop','ALL',
    '--security-opt','no-new-privileges','--tmpfs','/tmp:rw,noexec,nosuid,mode=1777,size=900m',
    '--entrypoint','python3'];
  for (const file of ['scripts','deploy','tests','migrations','package.json'])
    args.push('-v',resolve(file)+':/repo/'+file+':ro');
  for (const bin of ['age','age-keygen'])
    args.push('-v',join(resolve(bins!),bin)+':/usr/local/bin/'+bin+':ro');
  const py=[
    'import runpy,json,base64',
    'C=runpy.run_path("/repo/tests/offhost-integration.py")["Offhost"]',
    'try:',
    '    C.setUpClass()',
    '    t=C("test_round_trip")',
    '    r=t.worker()',
    '    name=r["id"]',
    '    def encode(s): return base64.b64encode((t.output/name/(name+s)).read_bytes()).decode("ascii")',
    '    print(json.dumps(dict(receipt=r,cipher=encode(".age"),sidecar=encode(".age.sha256"))))',
    'finally:',
    '    C.doClassCleanups()',
  ].join('\n');
  const execution=spawnSync('docker',[...args,'libetech-oq72-pr1:isolated','-IB','-c',py],
    {encoding:'utf8',timeout:200000,maxBuffer:8*1024*1024});
  expect(execution.status,execution.stderr.slice(-500)).toBe(0);
  const output=JSON.parse(execution.stdout);
  expect(output.receipt.omitted).toBe(9);
  const payload:Pair={cipher:Buffer.from(output.cipher,'base64'),sidecar:Buffer.from(output.sidecar,'base64')};
  const captured=Date.parse('2026-12-01T01:02:03Z');
  const pending=enqueue([],output.receipt,scope,captured,8*1024*1024);
  expect(pending.map(j=>j.tier)).toEqual(['daily','monthly']);
  const store=fakeStore(()=>captured);
  let ledger=initial;
  for (const [i,j] of pending.entries()) {
    const sent=await publish(j,()=>payload,store.writer,captured,true);
    expect(sent.phase).toBe('awaiting-verifier');
    const packet=await verifyRemote(store.reader,j.source,j.tier,i+1,captured,privateKey);
    ledger=acceptReceipt(ledger,j.source,j.tier,packet,publicKey,captured);
    expect(confirmed(ledger,j.source,captured)).toBe(i===1);
  }
  expect(outstanding(pending,ledger)).toEqual([]);
},220000);

test('transport freshness ends just above 26 hours before daily cutoff',async()=>{
  const j=enqueue([],{...prepared,snapshotUtc:'20261217T010000Z'},scope,now,1024)[0];
  const store=fakeStore(()=>now);
  await deliver(store.writer,j);
  const packet=await verifyRemote(store.reader,j.source,'daily',1,now,privateKey);
  const ledger=acceptReceipt(initial,j.source,'daily',packet,publicKey,now);
  const cutoff=j.source.captured+26*3600000;
  expect(confirmed(ledger,j.source,cutoff)).toBe(true);
  expect(confirmed(ledger,j.source,cutoff+1)).toBe(false);
});

test('ENOSPC leaves both prior journals intact, replay detects stale or modified histories',async()=>{
  const {reader}=await ready();
  const verifier=temp(),status=temp();
  const trust={scope,keySha256:fingerprint(publicKey),sources:[source],watermark:initial};
  const issue=()=>verifyAndStore(verifier,trust,reader,source.id,'daily',privateKey,now);
  expect(()=>replay(verifier,'verifier',trust,publicKey,now)).toThrow();
  checkpoint(verifier,'verifier',[]);
  checkpoint(status,'status',[]);
  const full=()=>vi.spyOn(fs,'writeFileSync').mockImplementationOnce(()=>{
    throw Object.assign(new Error('disk full'),{code:'ENOSPC'});
  });
  const first=full();
  try { await expect(issue()).rejects.toMatchObject({code:'ENOSPC'}); }
  finally { first.mockRestore(); }
  expect(resume(verifier,'verifier')).toEqual([]);
  const packet=await issue();
  expect(packet.body.sequence).toBe(1);
  const second=full();
  try { expect(()=>receiveAndStore(status,trust,packet,publicKey,now)).toThrow('disk full'); }
  finally { second.mockRestore(); }
  expect(resume(status,'status')).toEqual([]);
  const recovered=replay(verifier,'verifier',trust,publicKey,now).history[0];
  const saved=receiveAndStore(status,trust,recovered,publicKey,now);
  expect(receiveAndStore(status,trust,recovered,publicKey,now+1)).toEqual(saved);
  expect(resume(status,'status')).toEqual([packet]);
  const anchored={...trust,watermark:saved};
  const next=await verifyAndStore(verifier,anchored,fakeStore(()=>now).reader,source.id,'daily',privateKey,now);
  expect(next.body.sequence).toBe(2);
  expect(confirmed(receiveAndStore(status,anchored,next,publicKey,now),source,now)).toBe(false);
  checkpoint(status,'status',[]);
  expect(()=>replay(status,'status',anchored,publicKey,now)).toThrow('CURSOR_LOST');
  checkpoint(status,'status',[{...packet,body:{...packet.body,verified:now+1}}]);
  expect(()=>replay(status,'status',anchored,publicKey,now)).toThrow('BAD_SIGNATURE');
});

test('offline schedules have four isolated users, no activation and no shared credentials',()=>{
  const actors=new Set<string>();
  for (const [suffix,schedule] of [['-prepare','09:45:00'],['','*:00,15,30,45:00'],
    ['-verify','10:00,20,40:00'],['-receipt','*:05:00']]) {
    const file='deploy/libetech-ai-os-offhost'+suffix;
    const unit=fs.readFileSync(file+'.service','utf8');
    const timer=fs.readFileSync(file+'.timer','utf8');
    const user=unit.match(/^User=(oq72-\w+)$/m)?.[1];
    expect(user).toBeTruthy();
    actors.add(user!);
    for (const line of ['NoNewPrivileges=yes','PrivateNetwork=yes','RestrictAddressFamilies=AF_UNIX',
      'Environment=LIBETECH_OFFHOST_PREPARE=0 LIBETECH_OFFHOST_SEND=0','UMask=0077'])
      expect(unit.split('\n')).toContain(line);
    expect(unit).not.toContain('EnvironmentFile');
    expect(timer).toContain('OnCalendar=*-*-* '+schedule+' Asia/Ho_Chi_Minh');
    for (const config of [unit,timer]) {
      expect(config).not.toMatch(/^\[Install\]/m);
      expect(config).toContain('ConditionPathExists=/etc/oq72/lab-only');
    }
  }
  expect(actors.size).toBe(4);
});
