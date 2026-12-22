import policy from '../deploy/offhost-policy.json';
import {spawnSync} from 'node:child_process';
import {createHash} from 'node:crypto';
import {readFileSync,mkdtempSync,mkdirSync,rmSync,writeFileSync} from 'node:fs';
import {chmodSync,realpathSync,lstatSync,readdirSync,readlinkSync,symlinkSync,unlinkSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join,resolve} from 'node:path';
import {renderToStaticMarkup} from 'react-dom/server';
import {expect,test,vi} from 'vitest';
import type {Database} from '../src/server/db';
import {collectOpsObservations,runOpsPass} from '../src/server/ops-observer';
import {lstat} from 'node:fs/promises';

vi.mock('node:fs/promises',async importOriginal=>{
  const real=await importOriginal<typeof import('node:fs/promises')>();
  return {...real,lstat:vi.fn(real.lstat)};
});
import {evaluateOffhost} from '../src/server/offhost-status';
import {observeOffhost} from '../src/server/offhost-observer';
import {deriveClientOpsStatus,OpsStatusView} from '../src/components/ops-status';
import {evaluateOpsStatus,type ObservationRow} from '../src/server/ops-status';

const now=Date.parse('2026-12-17T08:00:00Z');
const iso=(ms=0)=>new Date(now-ms).toISOString();
const good={enabled:true,dumpAt:iso(1000),receivedAt:iso(),shaMatch:true,drillPass:true,drillAt:iso(2000)};
const hours=26*3600000,days=35*86400000;

test.each([-1,0,1])('original UTC + 26h and last exercise + 35d, boundary delta %i ms',delta=>{
  const status=delta>0?'error':'ok';
  expect(evaluateOffhost({...good,dumpAt:iso(hours+delta)},now).status).toBe(status);
  expect(evaluateOffhost({...good,drillAt:iso(days+delta)},now).status).toBe(status);
});

test('show distinct receipt, dump and exercise faults without echoing input',()=>{
  for (const [input,label] of [
    [{invalid:true},'Lỗi biên nhận'],
    [{shaMatch:false},'Bản sao hoặc SHA không khớp'],
    [{drillPass:false},'Diễn tập chưa đạt'],
  ] as const) {
    expect(evaluateOffhost({...good,...input,detail:'private'},now)).toMatchObject({status:'error',label});
  }
});

function snapshot(offhost:unknown,at=now) {
  const timestamp=new Date(at).toISOString();
  const row:ObservationRow={kind:'backup',created_at:timestamp,observed_at:timestamp,run_id:'run',id:'a',collector_host:'lab',
    collector_version:'0.9.8',target_key:'libetech-ai-os-postgres',status:'ok',summary:'',
    payload:{archiveName:'fake.dump',lastBackupAt:timestamp,archiveSha256:'a'.repeat(64),shaVerified:true,sizeBytes:100,offhost}};
  return evaluateOpsStatus([row],new Date(at));
}

test('legacy and disabled retain V4 health, enabled but absent is unmeasured, failed evidence turns red',()=>{
  for (const input of [undefined,{enabled:false}]) {
    expect(snapshot(input).backup.effectiveStatus).toBe('ok');
    expect(snapshot(input).backup.offhost?.label).toBe('Chưa bật');
  }
  expect(snapshot({enabled:true}).backup.offhost?.label).toBe('Chưa đo');
  for (const invalid of [{invalid:true},{shaMatch:false},{drillPass:false},{receivedAt:iso(-61000)},
    {dumpAt:iso(hours+1)},{drillAt:iso(days+1)}]) {
    const server=snapshot({...good,...invalid});
    for (const result of [server,deriveClientOpsStatus(server,now+1)]) {
      expect(result.backup.effectiveStatus).toBe('ok');
      expect(result.backup.offhost?.status).toBe('error');
      expect(result.overallStatus).toBe('error');
      expect(result.alerts.some(v=>v.includes('Bản sao ngoài máy'))).toBe(true);
    }
  }
  const view=snapshot({...good,dumpAt:iso(hours)});
  expect(view.backup.effectiveStatus).toBe('ok');
  const expired=deriveClientOpsStatus(view,now+1);
  expect(expired.backup.effectiveStatus).toBe('ok');
  expect(expired.backup.offhost?.status).toBe('error');
  expect(expired.overallStatus).toBe('error');
  const html=renderToStaticMarkup(<OpsStatusView initial={view} nowMs={now}/>);
  expect(html).toContain('Bản sao ngoài máy');
  expect(html).toContain('Diễn tập '+policy.matchedTables+' bảng');
  expect(html).not.toContain('pull-01');
});

test('check pinned metadata without rereading dump, verify receipt, omit names and paths from observer projection',async()=>{
  const root=realpathSync(mkdtempSync(join(tmpdir(),'offhost-ops-')));
  const backup=join(root,'backups'),out=join(root,'backups-offhost');
  const write=(name:string,data:string)=>writeFileSync(join(out,name),data,{mode:0o600});
  try {
    mkdirSync(join(root,'config'),{mode:0o700});
    expect(await observeOffhost(backup)).toEqual({enabled:false});
    writeFileSync(join(root,'config','backup.env'),'LIBETECH_OFFHOST_ENABLED= "0"  \n',{mode:0o600});
    expect(await observeOffhost(backup)).toEqual({enabled:false});
    writeFileSync(join(root,'config','backup.env'),'LIBETECH_OFFHOST_ENABLED=1\n',{mode:0o600});
    mkdirSync(out,{mode:0o700});
    expect(await observeOffhost(backup)).toEqual({enabled:true});
    const name='libetech-ai-os-20261217T075959Z-01.dump';
    const sha256=createHash('sha256').update('fake').digest('hex');
    const receipt={name,sha256,device:'pull-01',receivedAt:iso()};
    write(name,'fake');write(name+'.sha256',sha256+'  '+name+'\n');
    const st=lstatSync(join(out,name),{bigint:true});
    write(name+'.meta.json',JSON.stringify({name,sha256,bytes:4,identity:[st.dev,st.ino,st.mtimeNs,st.ctimeNs].join(':')}));
    write('offhost-receipt.json',JSON.stringify(receipt));write(name+'.ack.json',JSON.stringify(receipt));
    expect(snapshot(await observeOffhost(backup)).backup.offhost?.status).toBe('unmeasured');
    const runId=String(now*1000)+'-0123456789abcdef';
    const drill={...receipt,drillSha256:sha256,runId,verifiedAt:iso(),drillReceivedAt:iso(),matchedTables:policy.matchedTables,passed:true};
    write('offhost-drill.json',JSON.stringify(drill));
    write('drill-'+runId+'.json',JSON.stringify(drill));
    const value=await observeOffhost(backup);
    expect(snapshot(value).backup.offhost?.status).toBe('ok');
    for(const sensitive of [sha256,name,root,receipt.device]) expect(JSON.stringify(value)).not.toContain(sensitive);
    const nextId=String((now+1)*1000)+'-0123456789abcdef';
    const next={...drill,runId:nextId,passed:false,matchedTables:0,verifiedAt:iso(-1),drillReceivedAt:iso(-1)};
    const red=async()=>{
      const view=snapshot(await observeOffhost(backup));
      expect(view.backup.offhost).toMatchObject({status:'error',label:'Lỗi biên nhận'});
      expect(view.overallStatus).toBe('error');
      const html=renderToStaticMarkup(<OpsStatusView initial={view} nowMs={now}/>);
      expect(html).toContain('Lỗi biên nhận');
      expect(html).not.toContain('Đã nhận · Diễn tập');
    };
    unlinkSync(join(out,'offhost-receipt.json'));
    await red(); // existing drill evidence without the ACK is not an empty store
    write('offhost-receipt.json',JSON.stringify(receipt));
    write('offhost-drill.json',JSON.stringify(next));
    await red(); // latest failed run lost its individual file
    write('offhost-drill.json',JSON.stringify(drill));
    write('drill-'+nextId+'.json',JSON.stringify(next));
    await red(); // interrupted between writing the failure and moving the pointer
    write('offhost-drill.json',JSON.stringify(next));
    expect(snapshot(await observeOffhost(backup)).backup.offhost?.label).toBe('Diễn tập chưa đạt');
    unlinkSync(join(out,'offhost-drill.json'));
    await red();
    unlinkSync(join(out,'drill-'+nextId+'.json'));
    write('offhost-drill.json',JSON.stringify(drill));
    for (const other of [runId.slice(0,17)+'fedcba9876543210','invalid']) {
      write('drill-'+other+'.json',JSON.stringify({...drill,runId:other}));
      await red();
      unlinkSync(join(out,'drill-'+other+'.json'));
    }
    expect(snapshot(await observeOffhost(backup)).backup.offhost?.status).toBe('ok');
    for (const drillSha256 of [undefined,'0'.repeat(64)]) {
      const invalid=JSON.stringify({...drill,drillSha256});
      write('offhost-drill.json',invalid);
      write('drill-'+runId+'.json',invalid);
      expect(snapshot(await observeOffhost(backup)).backup.offhost?.status).toBe('error');
    }
    write('offhost-drill.json',JSON.stringify(drill));
    write('drill-'+runId+'.json',JSON.stringify(drill));
    unlinkSync(join(out,name));write(name,'edit');
    expect(snapshot(await observeOffhost(backup)).backup.offhost?.status).toBe('error');
  } finally {rmSync(root,{recursive:true,force:true});}
});

test.each([
  'truncated pointer without archive','conflicting results for one ID',
  'no ID','symlink','damaged runId key','dangling symlink','duplicate IDs',
  'unresolved quarantine','truncated pointer with archive','wrong archive mode',
  'missing pointer with intact archive',
])(
  'an older success cannot turn the card green after replay: %s',async fault=>{
    const home=realpathSync(mkdtempSync(join(tmpdir(),'drill-replay-')));
    const root=join(home,'.local/share/libetech-ai-os'),out=join(root,'backups-offhost');
    const pointer=join(out,'offhost-drill.json');
    const write=(file:string,value:string)=>writeFileSync(join(out,file),value,{mode:0o600});
    try {
      mkdirSync(join(root,'config'),{recursive:true,mode:0o700});
      mkdirSync(out,{mode:0o700});
      writeFileSync(join(root,'config','backup.env'),'LIBETECH_OFFHOST_ENABLED=1\n',{mode:0o600});
      const clock=Math.floor(Date.now()/1000)*1000;
      const stamp=new Date(clock).toISOString().replace('.000Z','Z');
      const name='libetech-ai-os-'+stamp.replace(/[:-]/g,'')+'.dump';
      const sha256=createHash('sha256').update('fake').digest('hex');
      const ack=JSON.stringify({name,sha256,device:'pull-01',receivedAt:stamp});
      write(name,'fake');write(name+'.sha256',sha256+'  '+name+'\n');
      const st=lstatSync(join(out,name),{bigint:true});
      write(name+'.meta.json',JSON.stringify({name,sha256,bytes:4,identity:[st.dev,st.ino,st.mtimeNs,st.ctimeNs].join(':')}));
      write('offhost-receipt.json',ack);write(name+'.ack.json',ack);
      const send=(id:string,result:string)=>spawnSync('python3',['-IB','scripts/offhost.py','serve'],{
        encoding:'utf8',timeout:5000,env:{NODE_ENV:'test',PATH:process.env.PATH,HOME:home,
          SSH_ORIGINAL_COMMAND:`ack-drill ${name} ${sha256} ${result} ${id}`},
      });
      const r1=clock*1000+'-0123456789abcdef',r2=(clock+1)*1000+'-0123456789abcdef';
      const card=async()=>snapshot(await observeOffhost(join(root,'backups')),clock);
      expect(send(r1,'81 true').status).toBe(0);
      expect((await card()).backup.offhost?.status).toBe('ok');
      expect(send(r2,'0 false').status).toBe(0);
      const failed=readFileSync(pointer,'utf8').trimEnd();
      const archive='drill-'+r2+'.json';
      const sendOlder=()=>send(r1,'81 true');
      const pass=readFileSync(join(out,'drill-'+r1+'.json'),'utf8');
      const target=join(home,'symlink-target');
      writeFileSync(target,failed,{mode:0o600});
      const evidence=()=>[...readdirSync(out).sort().map(file=>join(out,file)),target].map(file=>{
        const st=lstatSync(file);
        return [file,st.mode,st.isSymbolicLink()?readlinkSync(file,{encoding:'buffer'}):readFileSync(file)];
      });
      if(fault==='missing pointer with intact archive'){
        const intact=evidence();
        unlinkSync(pointer);
        expect((await card()).backup.offhost?.status).toBe('error');
        const replay=sendOlder();
        expect(replay.status).toBe(0);
        expect(replay.stdout).toBe('OK\n');
        expect(replay.stderr.trim()).toBe('OFFHOST_DRILL_RECOVERED');
        expect(evidence()).toEqual(intact);
        expect((await card()).backup.offhost).toMatchObject({status:'error',label:'Diễn tập chưa đạt'});
        const r3=(clock+2)*1000+'-0123456789abcdef';
        expect(send(r3,'81 true').status).toBe(0);
        expect((await card()).backup.offhost?.status).toBe('ok');
        const latest=evidence();
        expect(send(r3,'81 true').status).toBe(0);
        expect(sendOlder().status).toBe(0);
        expect(evidence()).toEqual(latest);
        return;
      }
      if(fault==='conflicting results for one ID'){
        write(archive,JSON.stringify({...JSON.parse(failed),passed:true,matchedTables:81}));
      } else if(fault==='wrong archive mode'){
        chmodSync(join(out,archive),0o644);
      } else if(fault==='truncated pointer with archive'){
        write('offhost-drill.json',failed.slice(0,-1));
      } else {
        unlinkSync(join(out,archive));
        switch(fault){
          case 'no ID': write('offhost-drill.json','{');break;
          case 'symlink':
          case 'dangling symlink':
            unlinkSync(pointer);
            symlinkSync(fault==='symlink'?target:target+'.missing',pointer);
            break;
          case 'damaged runId key': write('offhost-drill.json',failed.replace('"runId"','"runIe"'));break;
          case 'duplicate IDs': write('offhost-drill.json','{"runId":"'+r2+'",'+pass.slice(1));break;
          case 'unresolved quarantine':
            write('offhost-drill.json',pass);
            write('invalid-drill-old.bin','{');
            break;
          case 'truncated pointer without archive': write('offhost-drill.json',failed.slice(0,-1));break;
          default: throw new Error('unknown fixture');
        }
      }
      const checkRed=async()=>{
        const view=await card();
        expect(view.backup.offhost?.status).toBe('error');
        expect(view.overallStatus).toBe('error');
        const html=renderToStaticMarkup(<OpsStatusView initial={view} nowMs={clock}/>);
        expect(html).not.toContain('Đã nhận · Diễn tập');
        return view.backup.offhost?.label;
      };
      const original=evidence();
      const before=await checkRed();
      const replay=sendOlder();
      const after=await checkRed();
      expect(evidence()).toEqual(original);
      expect([before,after]).toEqual(['Lỗi biên nhận','Lỗi biên nhận']);
      expect(replay.status).toBe(1);
      expect(replay.stdout).toBe('');
      expect(replay.stderr.trim()).toBe('OFFHOST_DRILL_RECEIPT');
      const fresh=send((clock+2)*1000+'-0123456789abcdef','81 true');
      expect(fresh.status).toBe(1);
      expect(fresh.stdout).toBe('');
      expect(fresh.stderr.trim()).toBe('OFFHOST_DRILL_RECEIPT');
      await checkRed();
      expect(evidence()).toEqual(original);
    } finally {rmSync(home,{recursive:true,force:true});}
  });

test.each([0,39_800,44_000])('offhost shares the 45s unit deadline after %i ms of startup',async elapsed=>{
  vi.useFakeTimers();
  const stat=vi.mocked(lstat);
  stat.mockClear();
  if (elapsed<40_000) stat.mockImplementationOnce(()=>new Promise(()=>{}));
  try {
    const start=performance.now();
    const slow=elapsed===0 ? 44_000 : 0;
    let first=true;
    const run=collectOpsObservations({
      gatewayUnit:'fixture.service',outboxUnit:'fixture',remindersUnit:'fixture',
      backupDir:'/fixture/backups',pluginScanDirs:[],
    },{
      collectionDeadlineMs:start+40_000-elapsed,
      readSystemdUnit:async()=>{
        if(first && slow) await new Promise(resolve=>setTimeout(resolve,slow));
        first=false;
        return null;
      },
    });
    expect(stat.mock.calls.some(([file])=>file==='/fixture/config/backup.env')).toBe(elapsed<40_000);
    await vi.advanceTimersByTimeAsync(slow || Math.max(0,40_000-elapsed));
    const rows=await run;
    expect(rows.find(r=>r.kind==='backup')?.payload.offhost).toEqual({enabled:true,invalid:true});
    expect(rows.length).toBeGreaterThan(1);
    expect(performance.now()-start+elapsed).toBeLessThan(45_000);
  } finally { stat.mockReset();vi.useRealTimers(); }
},3000);

test('publish V4 without a transformation and verify forced-command fixtures',()=>{
  expect(process.env.OQ72_TEST_IMAGE).toBeTruthy();
  const args=['run','--rm','--pull=never','--network=none','--read-only','--cap-drop=ALL',
    '--security-opt=no-new-privileges','--user=postgres','--tmpfs','/tmp:rw,exec,nosuid,mode=1777,size=900m',
    '-v',resolve('deploy/offhost-policy.json')+':/app/deploy/offhost-policy.json:ro',
    '-v',resolve('scripts')+':/app/scripts:ro','-v',resolve('tests/offhost-server.sh')+':/test.sh:ro',
    '--entrypoint','/bin/bash',
    process.env.OQ72_TEST_IMAGE!,'/test.sh'];
  const done=spawnSync('docker',args,{encoding:'utf8',timeout:90000});
  expect(done.status,done.stderr.slice(-400)).toBe(0);
  expect(done.stdout.trim()).toBe('OFFHOST_SERVER_OK');
},100000);

test.each([
  // collection, checkout, insert, close, expected result
  [44_000, 0, 1_100, 0, 'collect'],
  [45_100, 0, 0, 0, 'collect'],
  [39_900, 4_000, 0, 0, 'record'],
  [39_900, 0, 4_000, 0, 'record'],
  [39_900, 0, 1_100, 3_000, 'record'],
  [39_900, 100, 1_100, 100, 'ok'],
] as const)('whole observer pass %i + %i + %i + %i ms -> %s', async (read, connect, insert, close, outcome) => {
  vi.useFakeTimers();
  try {
    const sleep = (ms:number) => new Promise<void>(resolve=>setTimeout(resolve,ms));
    const query = vi.fn(async (sql:string) => {
      if (sql.includes('INSERT INTO')) await sleep(insert);
      return {rows:[]};
    });
    const db: Database = {
      query,
      async transaction(fn) { await sleep(connect); return fn({query}); },
      close: async()=>{ await sleep(close); },
    };
    const open = vi.fn(()=>db);
    const pass = runOpsPass(async end=>{
      expect(end).toBe(40_000);
      await sleep(read);
      return [{ kind:'backup', observedAt:iso(), runId:'00000000-0000-4000-8000-000000000002', collectorHost:'lab',
        collectorVersion:'0.9.8', targetKey:'test', status:'ok', summary:'ok', payload:{} }];
    },{open,tenantId:'00000000-0000-4000-8000-000000000001'});
    const result = pass.then(r=>({value:r.recorded,at:performance.now()}),e=>({value:e.phase??e.message,at:performance.now()}));
    await vi.advanceTimersByTimeAsync(46_000);
    const {value,at} = await result;
    expect(value).toBe(outcome==='ok'?1:outcome);
    expect(at).toBe(outcome==='collect'?40_000:outcome==='record'?43_000:read+connect+insert+close);
    expect(open).toHaveBeenCalledTimes(outcome==='collect'?0:1);
    if (connect===4_000) expect(query).not.toHaveBeenCalled();
    if (outcome==='ok') expect(query.mock.calls.some(([sql])=>sql.includes('INSERT INTO'))).toBe(true);
  } finally { vi.useRealTimers(); }
});

test('service watchdog covers a blocked Node event loop, inside the 45s unit limit',()=>{
  const unit=readFileSync(resolve('deploy/libetech-ai-os-ops-observe.service'),'utf8');
  expect(unit).toMatch(/^ExecStart=\/usr\/bin\/timeout --signal=KILL 44s .*scripts\/observe-ops\.ts$/m);
  expect(unit).toMatch(/^TimeoutStartSec=45$/m);
});
