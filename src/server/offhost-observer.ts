import policy from '../../deploy/offhost-policy.json';
import {constants as flags} from 'node:fs';
import {lstat,open,opendir,realpath} from 'node:fs/promises';
import path from 'node:path';
import {z} from 'zod';

const archive=/^libetech-ai-os-(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})Z(?:-(?:0[1-9]|[1-9]\d))?\.dump$/;
const receipt=z.strictObject({
  name:z.string().regex(archive),sha256:z.string().regex(/^[a-f0-9]{64}$/),
  device:z.literal('pull-01'),receivedAt:z.string().datetime(),
});
const digest=z.string().regex(/^[a-f0-9]{64}$/);
const runId=z.string().regex(/^[1-9]\d{15}-[a-f0-9]{16}$/);
const drill=receipt.extend({drillSha256:digest,runId,drillReceivedAt:z.string().datetime(),
  verifiedAt:z.string().datetime(),matchedTables:z.number().int().nonnegative(),passed:z.boolean(),
  attempt:digest.optional()});
const started=z.strictObject({name:z.string().regex(archive),sha256:digest,attempt:digest,
  startedUs:z.number().int().min(1e15)});
const reported=started.extend({runId});
const confirmed=reported.extend({matchedTables:z.number().int(),journalSha256:digest,containerCheck:z.literal('CLEAR')});
const session=z.union([started,reported,confirmed]);

async function checked(file:string,cap:number) {
  const dir=path.dirname(file);
  if (!path.isAbsolute(file) || await realpath(dir)!==dir) throw new Error('UNSAFE_PATH');
  const fd=await open(file,flags.O_RDONLY|flags.O_NOFOLLOW|flags.O_NONBLOCK);
  try {
    const st=await fd.stat();
    if (!st.isFile() || st.nlink!==1 || st.size<1 || st.size>cap ||
        st.uid!==process.getuid?.() || (st.mode&0o777)!==0o600) throw new Error('INVALID_FILE');
    const buf=Buffer.alloc(st.size+1);
    const {bytesRead}=await fd.read(buf,0,buf.length,0);
    if (bytesRead!==st.size) throw new Error('SIZE_CHANGED');
    return buf.subarray(0,bytesRead).toString('utf8');
  } finally {await fd.close();}
}

async function exists(file:string) {
  try {await lstat(file);return true;}
  catch (e) {if ((e as NodeJS.ErrnoException).code==='ENOENT') return false;throw e;}
}

// A crash between writing an individual receipt and updating the summary
// must not leave a stale green card. Stop reading even if the caller timed out.
async function latestDrill(out:string,deadline:number) {
  let latest:string|undefined;
  let ambiguous=false;
  for await (const entry of await opendir(out)) {
    if (performance.now()>=deadline) throw new Error('SCAN_TIMEOUT');
    if (entry.name.startsWith('invalid-drill-')) throw new Error('UNRESOLVED_DRILL');
    if (!entry.name.startsWith('drill-') || !entry.name.endsWith('.json')) continue;
    const id=entry.name.slice(6,-5);
    if (!/^[1-9]\d{15}-[a-f0-9]{16}$/.test(id)) throw new Error('INVALID_RUN');
    if (!latest || id.slice(0,16)>latest.slice(0,16)) {
      latest=id;
      ambiguous=false;
    } else if (id.slice(0,16)===latest.slice(0,16)) ambiguous=true;
  }
  if (ambiguous) throw new Error('AMBIGUOUS_RUN');
  return latest;
}

// Return a projection only. Neither the raw config nor the SSH device code enters an observation.
async function collect(backupDir:string|undefined,deadline:number) {
  if (!backupDir) return {enabled:false};
  const base=path.dirname(backupDir),out=path.join(base,'backups-offhost');
  const config=path.join(base,'config','backup.env');
  try {
    if (!await exists(config)) return await exists(out)?{enabled:true,invalid:true}:{enabled:false};
    const settings=(await checked(config,65536)).split(/\r?\n/)
      .filter(line=>line.startsWith('LIBETECH_OFFHOST_ENABLED='))
      .map(line=>line.slice('LIBETECH_OFFHOST_ENABLED='.length).trim().replace(/^(["'])([01])\1$/,'$2'));
    if (!settings.length || (settings.length===1 && settings[0]==='0')) return {enabled:false};
    if (settings.length!==1 || settings[0]!=='1') throw new Error('INVALID_FLAG');
    if (!await exists(out)) return {enabled:true};
    const s=await lstat(out);
    if (!s.isDirectory() || (s.mode&0o777)!==0o700 || s.uid!==process.getuid?.()) throw new Error('BAD_DIR');
    const read=async(name:string)=>JSON.parse(await checked(path.join(out,name),2048));
    const ackFile='offhost-receipt.json',drillFile='offhost-drill.json',sessionFile='offhost-session.json';
    if (!await exists(path.join(out,ackFile))) {
      if (await exists(path.join(out,drillFile)) || await exists(path.join(out,sessionFile)) || await latestDrill(out,deadline))
        throw new Error('MISSING_ACK');
      return {enabled:true};
    }
    const ack=receipt.parse(await read(ackFile));
    const captured=ack.name.replace(archive,'$1-$2-$3T$4:$5:$6Z');
    if (new Date(captured).toISOString()!==captured.replace('Z','.000Z')) throw new Error('BAD_TIME');
    const file=path.join(out,ack.name);
    // Publisher verified bytes once. A replaced/modified inode invalidates that evidence.
    const info=await lstat(file,{bigint:true});
    const meta=await read(ack.name+'.meta.json');
    const saved=receipt.parse(await read(ack.name+'.ack.json'));
    const shaMatch=info.isFile() && info.nlink===1n && (info.mode&0o777n)===0o600n &&
      Number(info.uid)===process.getuid?.() && info.size>0n && info.size<=512n*1024n*1024n &&
      meta.name===ack.name && meta.sha256===ack.sha256 && meta.bytes===Number(info.size) &&
      meta.identity===[info.dev,info.ino,info.mtimeNs,info.ctimeNs].join(':') &&
      JSON.stringify(saved)===JSON.stringify(ack) &&
      await checked(file+'.sha256',256)===ack.sha256+'  '+ack.name+'\n';
    const result={enabled:true,dumpAt:captured,receivedAt:ack.receivedAt,shaMatch};
    const before=await lstat(out,{bigint:true});
    const active=await exists(path.join(out,sessionFile)) ? session.parse(await read(sessionFile)) : undefined;
    const latest=await latestDrill(out,deadline);
    if (!latest && !await exists(path.join(out,drillFile))) {
      if (active && 'runId' in active) throw new Error('MISSING_DRILL');
      return active ? {...result,senderConfirmed:false} : result;
    }
    const raw=await checked(path.join(out,drillFile),2048);
    const ids=raw.match(/[1-9]\d{15}-[a-f0-9]{16}/g);
    const d=drill.parse(JSON.parse(raw));
    if (ids?.length!==1 || ids[0]!==d.runId || latest!==d.runId) throw new Error('STALE_DRILL');
    const matching=receipt.parse(await read(d.name+'.ack.json'));
    const savedDrill=drill.parse(await read('drill-'+d.runId+'.json'));
    const after=await lstat(out,{bigint:true});
    if (before.ino!==after.ino || before.dev!==after.dev || before.ctimeNs!==after.ctimeNs)
      throw new Error('CHANGED_DURING_SCAN');
    if (JSON.stringify(savedDrill)!==JSON.stringify(d)) throw new Error('CONFLICTING_DRILL');
    const valid=d.matchedTables===(d.passed?policy.matchedTables:0) &&
      Math.floor(Number(d.runId.slice(0,16))/1000)===Date.parse(d.verifiedAt) &&
      Date.parse(d.verifiedAt)<=Date.parse(d.drillReceivedAt)+61000 &&
      d.name===matching.name && d.drillSha256===d.sha256 && d.sha256===matching.sha256 && d.receivedAt===matching.receivedAt &&
      Date.parse(d.verifiedAt)>=Date.parse(d.receivedAt);
    if (!valid) throw new Error('INVALID_DRILL');
    // Never reuse a prior success while a new exercise is starting.
    if (active && !('runId' in active) && active.startedUs>Number(d.runId.slice(0,16)))
      return {...result,senderConfirmed:false};
    const observed={...result,drillAt:d.verifiedAt,drillPass:d.passed};
    if (!active || !d.attempt) return {...observed,senderConfirmed:false};
    if (!('runId' in active) || active.runId!==d.runId || active.attempt!==d.attempt || active.name!==d.name ||
        active.sha256!==d.sha256 || active.startedUs>Number(d.runId.slice(0,16)) ||
        ('matchedTables' in active && (!d.passed || active.matchedTables!==d.matchedTables)))
      throw new Error('CONFIRMATION_MISMATCH');
    return {...observed,senderConfirmed:'journalSha256' in active};
  } catch {return {enabled:true,invalid:true};}
}

// Off-host evidence has its own short budget inside the shared collector's 45 seconds.
export async function observeOffhost(backupDir?:string,deadlineMs=performance.now()+1500) {
  const remaining=Math.min(1500,deadlineMs-performance.now());
  if (remaining<=0) return {enabled:true,invalid:true};
  let timer:ReturnType<typeof setTimeout>|undefined;
  try {
    return await Promise.race([collect(backupDir,performance.now()+remaining),new Promise<{enabled:true,invalid:true}>(resolve=>{
      timer=setTimeout(()=>resolve({enabled:true,invalid:true}),remaining);
    })]);
  } finally {clearTimeout(timer);}
}
