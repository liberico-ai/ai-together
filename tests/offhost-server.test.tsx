import policy from '../deploy/offhost-policy.json';
import {promisify} from 'node:util';
import {spawnSync,execFile} from 'node:child_process';
import {createHash} from 'node:crypto';
import {mkdtempSync,mkdirSync,rmSync} from 'node:fs';
import {chmodSync,realpathSync,lstatSync,readdirSync,readlinkSync,symlinkSync,unlinkSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join,resolve} from 'node:path';
import {renderToStaticMarkup} from 'react-dom/server';
import {expect,test,vi} from 'vitest';
import type {Database} from '../src/server/db';
import {collectOpsObservations,runOpsPass} from '../src/server/ops-observer';
import {lstat,readFile,writeFile,mkdir,copyFile,realpath,mkdtemp,rm} from 'node:fs/promises';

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
const good={enabled:true,dumpAt:iso(1000),receivedAt:iso(),shaMatch:true,drillPass:true,drillAt:iso(2000),senderConfirmed:true};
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
  // All other observations are healthy so only the off-host signal can clear green.
  const evidenceObservedAt=timestamp;
  return evaluateOpsStatus([row,
    {...row,id:'b',kind:'gateway',target_key:'hermes-gateway',payload:{processActive:true,unitState:'active',
      connectedProfiles:20,expectedProfiles:20,measurementSource:'gateway_runtime_status',evidenceObservedAt}},
    {...row,id:'c',kind:'plugin_runtime',target_key:'profile:libetech',payload:{profile:'libetech',
      pluginName:'libetech-ai-os-bridge',loadedVersion:'0.3.6',expectedVersion:'0.3.6',diskVersion:'0.3.6',
      verificationMethod:'runtime_probe',duplicateDetected:false,evidenceObservedAt}},
    {...row,id:'d',kind:'outbox',target_key:'libetech-ai-os-outbox',payload:{unitState:'active',timerEnabled:true,
      lastRunAt:timestamp,lastExitCode:0,pendingCount:0,uncertainCount:0,deadCount:0,evidenceObservedAt}},
    {...row,id:'e',kind:'reminders',target_key:'libetech-ai-os-reminders',status:'disabled',
      payload:{expectedState:'disabled',loadState:'loaded',unitState:'inactive',timerEnabled:false,
        enabledTargets:0,lastRunAt:null,lastExitCode:null}},
  ],new Date(at));
}

test('legacy and disabled retain V4 health, enabled but absent is unmeasured, failed evidence turns red',()=>{
  for (const input of [undefined,{enabled:false}]) {
    expect(snapshot(input).backup.effectiveStatus).toBe('ok');
    expect(snapshot(input).backup.offhost?.label).toBe('Chưa bật');
  }
  expect(snapshot({enabled:true}).backup.offhost?.label).toBe('Chưa đo');
  expect(snapshot(good).overallStatus).toBe('ok');
  for (const senderConfirmed of [undefined,false,'true',1]) {
    const old=snapshot({...good,senderConfirmed});
    expect(old.overallStatus).toBe('unmeasured');
    expect(old.backup.offhost?.label).toBe('Chờ xác nhận từ bên gửi');
  }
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
  const write=(name:string,data:string)=>writeFile(join(out,name),data,{mode:0o600});
  try {
    mkdirSync(join(root,'config'),{mode:0o700});
    expect(await observeOffhost(backup)).toEqual({enabled:false});
    await writeFile(join(root,'config','backup.env'),'LIBETECH_OFFHOST_ENABLED= "0"  \n',{mode:0o600});
    expect(await observeOffhost(backup)).toEqual({enabled:false});
    await writeFile(join(root,'config','backup.env'),'LIBETECH_OFFHOST_ENABLED=1\n',{mode:0o600});
    mkdirSync(out,{mode:0o700});
    expect(await observeOffhost(backup)).toEqual({enabled:true});
    const name='libetech-ai-os-20261217T075959Z-01.dump';
    const sha256=createHash('sha256').update('fake').digest('hex');
    const receipt={name,sha256,device:'pull-01',receivedAt:iso()};
    await write(name,'fake');await write(name+'.sha256',sha256+'  '+name+'\n');
    const st=lstatSync(join(out,name),{bigint:true});
    await write(name+'.meta.json',JSON.stringify({name,sha256,bytes:4,identity:[st.dev,st.ino,st.mtimeNs,st.ctimeNs].join(':')}));
    await write('offhost-receipt.json',JSON.stringify(receipt));await write(name+'.ack.json',JSON.stringify(receipt));
    expect(snapshot(await observeOffhost(backup)).backup.offhost?.status).toBe('unmeasured');
    const runId=String(now*1000)+'-0123456789abcdef';
    const attempt='a'.repeat(64);
    const drill={...receipt,drillSha256:sha256,runId,verifiedAt:iso(),drillReceivedAt:iso(),matchedTables:policy.matchedTables,passed:true,attempt};
    await write('offhost-drill.json',JSON.stringify(drill));
    await write('drill-'+runId+'.json',JSON.stringify(drill));
    expect(snapshot(await observeOffhost(backup)).backup.offhost?.label).toBe('Chờ xác nhận từ bên gửi');
    const reported={name,sha256,runId,attempt,startedUs:now*1000};
    const confirmed={...reported,matchedTables:policy.matchedTables,journalSha256:'c'.repeat(64),containerCheck:'CLEAR'};
    await write('offhost-session.json',JSON.stringify(confirmed));
    const value=await observeOffhost(backup);
    expect(snapshot(value).backup.offhost?.status).toBe('ok');
    for(const sensitive of [sha256,name,root,receipt.device,attempt,runId]) expect(JSON.stringify(value)).not.toContain(sensitive);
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
    for (const wrong of [{name:name.replace('-01','-02')},{sha256:'1'.repeat(64)},
      {matchedTables:0},{attempt:'0'.repeat(64)},{runId:nextId},{startedUs:now*1000+1},
      {journalSha256:undefined},{journalSha256:'bad'},{containerCheck:'LEFTOVER'}]) {
      await write('offhost-session.json',JSON.stringify({...confirmed,...wrong}));
      await red();
    }
    await write('offhost-session.json',JSON.stringify(confirmed));
    unlinkSync(join(out,'offhost-receipt.json'));
    await red(); // existing drill evidence without the ACK is not an empty store
    await write('offhost-receipt.json',JSON.stringify(receipt));
    await write('offhost-drill.json',JSON.stringify(next));
    await red(); // latest failed run lost its individual file
    await write('offhost-drill.json',JSON.stringify(drill));
    await write('drill-'+nextId+'.json',JSON.stringify(next));
    await red(); // interrupted between writing the failure and moving the pointer
    await write('offhost-drill.json',JSON.stringify(next));
    await write('offhost-session.json',JSON.stringify({...reported,runId:nextId}));
    expect(snapshot(await observeOffhost(backup)).backup.offhost?.label).toBe('Diễn tập chưa đạt');
    unlinkSync(join(out,'offhost-drill.json'));
    await red();
    unlinkSync(join(out,'drill-'+nextId+'.json'));
    await write('offhost-drill.json',JSON.stringify(drill));
    await write('offhost-session.json',JSON.stringify(confirmed));
    for (const other of [runId.slice(0,17)+'fedcba9876543210','invalid']) {
      await write('drill-'+other+'.json',JSON.stringify({...drill,runId:other}));
      await red();
      unlinkSync(join(out,'drill-'+other+'.json'));
    }
    expect(snapshot(await observeOffhost(backup)).backup.offhost?.status).toBe('ok');
    for (const drillSha256 of [undefined,'0'.repeat(64)]) {
      const invalid=JSON.stringify({...drill,drillSha256});
      await write('offhost-drill.json',invalid);
      await write('drill-'+runId+'.json',invalid);
      expect(snapshot(await observeOffhost(backup)).backup.offhost?.status).toBe('error');
    }
    await write('offhost-drill.json',JSON.stringify(drill));
    await write('drill-'+runId+'.json',JSON.stringify(drill));
    unlinkSync(join(out,name));await write(name,'edit');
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
    const write=(file:string,value:string)=>writeFile(join(out,file),value,{mode:0o600});
    try {
      mkdirSync(join(root,'config'),{recursive:true,mode:0o700});
      mkdirSync(out,{mode:0o700});
      await writeFile(join(root,'config','backup.env'),'LIBETECH_OFFHOST_ENABLED=1\n',{mode:0o600});
      const clock=Math.floor(Date.now()/1000)*1000;
      const stamp=new Date(clock).toISOString().replace('.000Z','Z');
      const name='libetech-ai-os-'+stamp.replace(/[:-]/g,'')+'.dump';
      const sha256=createHash('sha256').update('fake').digest('hex');
      const ack=JSON.stringify({name,sha256,device:'pull-01',receivedAt:stamp});
      await write(name,'fake');await write(name+'.sha256',sha256+'  '+name+'\n');
      const st=lstatSync(join(out,name),{bigint:true});
      await write(name+'.meta.json',JSON.stringify({name,sha256,bytes:4,identity:[st.dev,st.ino,st.mtimeNs,st.ctimeNs].join(':')}));
      await write('offhost-receipt.json',ack);await write(name+'.ack.json',ack);
      const request=(command:string)=>spawnSync('python3',['-IB','scripts/offhost.py','serve'],{
        encoding:'utf8',timeout:5000,env:{NODE_ENV:'test',PATH:process.env.PATH,HOME:home,
          SSH_ORIGINAL_COMMAND:command},
      });
      const send=(id:string,result:string)=>request(`ack-drill ${name} ${sha256} ${result} ${id}`);
      const confirm=(id:string)=>{
        const attempt=createHash('sha256').update(id).digest('hex');
        expect(request(`begin-drill ${name} ${sha256} ${id.slice(0,16)} ${attempt}`).status).toBe(0);
        expect(send(id+' '+attempt,'81 true').status).toBe(0);
        expect(request(`confirm-drill ${name} ${sha256} 81 ${id} ${attempt} ${'d'.repeat(64)} CLEAR`).status).toBe(0);
      };
      const r1=clock*1000+'-0123456789abcdef',r2=(clock+1)*1000+'-0123456789abcdef';
      const card=async()=>snapshot(await observeOffhost(join(root,'backups')),clock);
      confirm(r1);
      expect((await card()).backup.offhost?.status).toBe('ok');
      expect(send(r2,'0 false').status).toBe(0);
      const failed=(await readFile(pointer,'utf8')).trimEnd();
      const archive='drill-'+r2+'.json';
      const sendOlder=()=>send(r1,'81 true');
      const pass=await readFile(join(out,'drill-'+r1+'.json'),'utf8');
      const target=join(home,'symlink-target');
      await writeFile(target,failed,{mode:0o600});
      const evidence=async()=>Promise.all([...readdirSync(out).sort().map(file=>join(out,file)),target].map(async file=>{
        const st=lstatSync(file);
        return [file,st.mode,st.isSymbolicLink()?readlinkSync(file,{encoding:'buffer'}):await readFile(file)];
      }));
      if(fault==='missing pointer with intact archive'){
        const intact=await evidence();
        unlinkSync(pointer);
        expect((await card()).backup.offhost?.status).toBe('error');
        const replay=sendOlder();
        expect(replay.status).toBe(0);
        expect(replay.stdout).toBe('OK\n');
        expect(replay.stderr.trim()).toBe('OFFHOST_DRILL_RECOVERED');
        expect(await evidence()).toEqual(intact);
        expect((await card()).backup.offhost).toMatchObject({status:'error',label:'Diễn tập chưa đạt'});
        const r3=(clock+2)*1000+'-0123456789abcdef';
        confirm(r3);
        expect((await card()).backup.offhost?.status).toBe('ok');
        const latest=await evidence();
        expect(send(r3,'81 true').status).toBe(0);
        expect(sendOlder().status).toBe(0);
        expect(await evidence()).toEqual(latest);
        return;
      }
      if(fault==='conflicting results for one ID'){
        await write(archive,JSON.stringify({...JSON.parse(failed),passed:true,matchedTables:81}));
      } else if(fault==='wrong archive mode'){
        chmodSync(join(out,archive),0o644);
      } else if(fault==='truncated pointer with archive'){
        await write('offhost-drill.json',failed.slice(0,-1));
      } else {
        unlinkSync(join(out,archive));
        switch(fault){
          case 'no ID': await write('offhost-drill.json','{');break;
          case 'symlink':
          case 'dangling symlink':
            unlinkSync(pointer);
            symlinkSync(fault==='symlink'?target:target+'.missing',pointer);
            break;
          case 'damaged runId key': await write('offhost-drill.json',failed.replace('"runId"','"runIe"'));break;
          case 'duplicate IDs': await write('offhost-drill.json','{"runId":"'+r2+'",'+pass.slice(1));break;
          case 'unresolved quarantine':
            await write('offhost-drill.json',pass);
            await write('invalid-drill-old.bin','{');
            break;
          case 'truncated pointer without archive': await write('offhost-drill.json',failed.slice(0,-1));break;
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
      const original=await evidence();
      const before=await checkRed();
      const replay=sendOlder();
      const after=await checkRed();
      expect(await evidence()).toEqual(original);
      expect([before,after]).toEqual(['Lỗi biên nhận','Lỗi biên nhận']);
      expect(replay.status).toBe(1);
      expect(replay.stdout).toBe('');
      expect(replay.stderr.trim()).toBe('OFFHOST_DRILL_RECEIPT');
      const fresh=send((clock+2)*1000+'-0123456789abcdef','81 true');
      expect(fresh.status).toBe(1);
      expect(fresh.stdout).toBe('');
      expect(fresh.stderr.trim()).toBe('OFFHOST_DRILL_RECEIPT');
      await checkRed();
      expect(await evidence()).toEqual(original);
    } finally {rmSync(home,{recursive:true,force:true});}
  });

test('the sender journal gates receiver, server, rendered card and client over restarts',async()=>{
  const home=await realpath(await mkdtemp(join(tmpdir(),'offhost-confirm-')));
  const base=join(home,'.local/share/libetech-ai-os'),out=join(base,'backups-offhost');
  const sender=join(home,'.libetech-pull'),mac=join(sender,'release/deploy/macos');
  const stamp=new Date().toISOString().slice(0,19)+'Z';
  const name='libetech-ai-os-'+stamp.replace(/[:-]/g,'')+'.dump',data='PGDMPfixture';
  const sha=createHash('sha256').update(data).digest('hex');
  const env={HOME:home,PATH:home+':/usr/bin:/bin',RECEIVER:resolve('scripts/offhost.py')};
  const write=(file:string,body:string)=>writeFile(file,body,{mode:0o600});
  const load=(file:string)=>readFile(file,'utf8');
  const call=async (args:string[],mode:string,command?:string)=>{
    try {
      const result=await promisify(execFile)('python3',['-IB',...args],{
        env:{...env,NODE_ENV:'test',MODE:mode,SSH_ORIGINAL_COMMAND:command},timeout:8000,encoding:'utf8'});
      return {ok:true,...result};
    } catch (error) {
      const failure=error as {stdout:string;stderr:string};
      return {ok:false,stdout:failure.stdout,stderr:failure.stderr};
    }
  };
  const send=(cmd:string)=>call([env.RECEIVER,'serve'],'direct',cmd);
  const run=(mode:string)=>call([join(mac,'offhost_sender.py'),'drill',name,sha],mode);
  const marker=join(out,'offhost-session.json');
  const card=async(ok:boolean)=>{
    const value=await observeOffhost(join(base,'backups'));
    const clock=Date.now();
    const view=snapshot(value,clock);
    for (const current of [view,deriveClientOpsStatus(view,clock+1)]) {
      expect(current.backup.effectiveStatus).toBe('ok');
      expect(current.backup.offhost?.status==='ok').toBe(ok);
      expect(current.overallStatus==='ok').toBe(ok);
      if (!ok) {
        expect(current.overallStatus).not.toBe('ok');
        expect(current.alerts.some(a=>a.includes('Bản sao ngoài máy'))).toBe(true);
      }
    }
    const html=renderToStaticMarkup(<OpsStatusView initial={view} nowMs={clock}/>);
    expect(html).toContain('data-is-green="'+String(ok)+'"');
    expect(html.includes('Đã nhận · Diễn tập')).toBe(ok);
    expect(html).not.toContain(sha);
    expect(html).not.toContain(name);
    return view.backup.offhost?.label;
  };
  try {
    const dump=join(sender,'archives',name);
    for (const dir of [join(base,'config'),out,join(sender,'logs'),mac,dump])
      await mkdir(dir,{recursive:true,mode:0o700});
    await write(join(base,'config/backup.env'),'LIBETECH_OFFHOST_ENABLED=1\n');
    const ack=JSON.stringify({name,sha256:sha,device:'pull-01',receivedAt:stamp});
    await write(join(out,'offhost-receipt.json'),ack);
    await write(join(out,name+'.ack.json'),ack);
    for (const dir of [out,dump]) {
      await write(join(dir,name),data);
      await write(join(dir,name+'.sha256'),sha+'  '+name+'\n');
    }
    const st=await lstat(join(out,name),{bigint:true});
    await write(join(out,name+'.meta.json'),JSON.stringify({name,sha256:sha,bytes:data.length,
      identity:[st.dev,st.ino,st.mtimeNs,st.ctimeNs].join(':')}));
    for (const file of ['offhost_sender.py','offhost-drill.sh'])
      await copyFile(join('deploy/macos',file),join(mac,file));
    await copyFile('deploy/offhost-policy.json',join(mac,'../offhost-policy.json'));
    const worker=await load('deploy/macos/offhost_mac.py'),stub=await load('tests/offhost-confirmation-stub.py');
    const main='if __name__ == "__main__":';
    expect(worker.split(main)).toHaveLength(2);
    await write(join(mac,'offhost_mac.py'),worker.replace(main,()=>stub+'\n'+main));
    await writeFile(join(home,'docker'),'#!/bin/bash\ncase "$MODE" in leftover) echo container;; docker-error) exit 1;; esac\n',{mode:0o700});

    const initial=await run('good');
    expect(initial.ok,initial.stderr).toBe(true);
    await card(true);
    const trace=async()=> (await load(join(sender,'trace'))).trim().split('\n');
    const [begin,ackDrill,final]=await trace();
    const first=await load(marker);
    const conflicting=final.split(' ');
    conflicting[6]='f'.repeat(64);
    expect((await send(conflicting.join(' '))).ok).toBe(false);
    expect((await send(final)).ok).toBe(true);
    expect((await send(ackDrill)).ok).toBe(true);
    expect(await load(marker)).toBe(first);
    const broken=await run('journal-io');
    expect(broken.stderr).toContain('DRILL_LOG_IO');
    expect(await card(false)).toBe('Chờ xác nhận từ bên gửi');
    const journal=join(sender,'logs/drill-sender.jsonl'),pending=join(sender,'drill-sender.pending');
    const before=await load(journal),waiting=await load(marker);
    expect((await run('good')).stderr).toContain('DRILL_LOG_PENDING');
    expect(await load(journal)).toBe(before);
    for (const cmd of [begin,ackDrill,final]) expect((await send(cmd)).ok).toBe(false);
    expect(await load(marker)).toBe(waiting);
    const hash=(s:string)=>createHash('sha256').update(s).digest('hex');
    const recovery=await call([join(mac,'offhost_sender.py'),'reconcile',hash(await load(pending)),hash(before)],'clear');
    expect(recovery.ok,recovery.stderr).toBe(true);
    expect(await load(marker)).toBe(waiting);
    expect(await trace()).toHaveLength(5);
    await card(false);

    for (const mode of ['offline-ack-drill','lost-ack-drill','docker-error','leftover','failed','offline-confirm-drill']) {
      const stop=await run(mode);
      expect(stop.ok,mode).toBe(false);
      expect(stop.stdout).not.toContain('READY_FOR_STEP_5');
      await card(false);
    }
    const late=(await trace()).at(-1)!;
    expect(late.startsWith('confirm-drill ')).toBe(true);
    const fields=late.split(' ');
    for (const [i,replacement] of [[1,name.replace('.dump','-01.dump')],[2,'f'.repeat(64)],
      [3,'0'],[4,final.split(' ')[4]],[5,'e'.repeat(64)],[6,'bad'],[7,'LEFTOVER']] as const) {
      const parts=fields.slice();
      parts[i]=replacement;
      expect((await send(parts.join(' '))).ok).toBe(false);
      await card(false);
    }
    // A command received without its preliminary ACK cannot commit.
    const next=await run('offline-ack-drill');
    expect(next.ok).toBe(false);
    const missing=(await trace()).at(-1)!.split(' ');
    expect((await send(['confirm-drill',...missing.slice(1,4),...missing.slice(5),'a'.repeat(64),'CLEAR'].join(' '))).ok).toBe(false);
    expect((await send(late)).ok).toBe(false);
    await card(false);
    const success=await run('good');
    expect(success.ok,success.stderr).toBe(true);
    await card(true);
    const saved=await load(marker);
    expect((await send(late)).ok).toBe(false);
    expect((await send((await trace()).at(-1)!)).ok).toBe(true);
    expect(await load(marker)).toBe(saved);
    await card(true);
    // Receiver stored a valid final proof, but the response to the Mac was lost.
    const unknown=await run('lost-confirm-drill');
    expect(unknown.stderr).toContain('DRILL_CONFIRM_UNVERIFIED');
    expect(unknown.stdout).not.toContain('READY_FOR_STEP_5');
    await card(true);
  } finally {await rm(home,{recursive:true,force:true});}
},30000);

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

test('service watchdog covers a blocked Node event loop, inside the 45s unit limit',async()=>{
  const unit=await readFile(resolve('deploy/libetech-ai-os-ops-observe.service'),'utf8');
  expect(unit).toMatch(/^ExecStart=\/usr\/bin\/timeout --signal=KILL 44s .*scripts\/observe-ops\.ts$/m);
  expect(unit).toMatch(/^TimeoutStartSec=45$/m);
});
