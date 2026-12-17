import {spawnSync} from 'node:child_process';
import {createHash} from 'node:crypto';
import {mkdtempSync,mkdirSync,rmSync,writeFileSync} from 'node:fs';
import {realpathSync,lstatSync,unlinkSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join,resolve} from 'node:path';
import {renderToStaticMarkup} from 'react-dom/server';
import {expect,test} from 'vitest';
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

function snapshot(offhost:unknown) {
  const row:ObservationRow={kind:'backup',created_at:iso(),observed_at:iso(),run_id:'run',id:'a',collector_host:'lab',
    collector_version:'0.9.8',target_key:'libetech-ai-os-postgres',status:'ok',summary:'',
    payload:{archiveName:'fake.dump',lastBackupAt:iso(),archiveSha256:'a'.repeat(64),shaVerified:true,sizeBytes:100,offhost}};
  return evaluateOpsStatus([row],new Date(now));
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
  expect(html).toContain('Diễn tập 81 bảng');
  expect(html).not.toContain('pull-01');
});

test('check pinned metadata without rereading ciphertext, verify receipt, omit names and paths from observer projection',async()=>{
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
    const name='libetech-ai-os-20261217T075959Z-01.dump.age';
    const sha256=createHash('sha256').update('fake').digest('hex');
    const receipt={name,sha256,device:'pull-01',receivedAt:iso()};
    write(name,'fake');write(name+'.sha256',sha256+'  '+name+'\n');
    const st=lstatSync(join(out,name),{bigint:true});
    write(name+'.meta.json',JSON.stringify({name,sha256,bytes:4,identity:[st.dev,st.ino,st.mtimeNs,st.ctimeNs].join(':')}));
    write('offhost-receipt.json',JSON.stringify(receipt));write(name+'.ack.json',JSON.stringify(receipt));
    expect(snapshot(await observeOffhost(backup)).backup.offhost?.status).toBe('unmeasured');
    const runId=String(now*1000)+'-0123456789abcdef';
    const drill={...receipt,runId,verifiedAt:iso(),drillReceivedAt:iso(),matchedTables:81,passed:true};
    write('offhost-drill.json',JSON.stringify(drill));
    write('drill-'+runId+'.json',JSON.stringify(drill));
    const value=await observeOffhost(backup);
    expect(snapshot(value).backup.offhost?.status).toBe('ok');
    for(const sensitive of [sha256,name,root,receipt.device]) expect(JSON.stringify(value)).not.toContain(sensitive);
    unlinkSync(join(out,name));write(name,'edit');
    expect(snapshot(await observeOffhost(backup)).backup.offhost?.status).toBe('error');
  } finally {rmSync(root,{recursive:true,force:true});}
});

const bins=process.env.OQ72_TEST_AGE_BIN;
test('bash with isolated age and forced-command fixtures',()=>{
  expect(bins,'OQ72_TEST_AGE_BIN is mandatory for A1 acceptance').toBeTruthy();
  const args=['run','--rm','--pull=never','--network=none','--read-only','--cap-drop=ALL',
    '--security-opt=no-new-privileges','--user=postgres','--tmpfs','/tmp:rw,exec,nosuid,mode=1777,size=900m',
    '-v',resolve('deploy/offhost-policy.json')+':/app/deploy/offhost-policy.json:ro',
    '-v',resolve('scripts')+':/app/scripts:ro','-v',resolve('tests/offhost-server.sh')+':/test.sh:ro',
    '-v',resolve(bins!)+':/tools:ro','--entrypoint','/bin/bash',
    process.env.OQ72_TEST_IMAGE || 'libetech-oq72-pr1:isolated','/test.sh'];
  const done=spawnSync('docker',args,{encoding:'utf8',timeout:90000});
  expect(done.status,done.stderr.slice(-400)).toBe(0);
  expect(done.stdout.trim()).toBe('OFFHOST_SERVER_OK');
},100000);
