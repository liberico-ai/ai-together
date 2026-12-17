import policy from '../../deploy/offhost-policy.json';
import {constants as flags} from 'node:fs';
import {lstat,open,realpath} from 'node:fs/promises';
import path from 'node:path';
import {z} from 'zod';

const archive=/^libetech-ai-os-(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})Z(?:-(?:0[1-9]|[1-9]\d))?\.dump\.age$/;
const receipt=z.strictObject({
  name:z.string().regex(archive),sha256:z.string().regex(/^[a-f0-9]{64}$/),
  device:z.literal('pull-01'),receivedAt:z.string().datetime(),
});
const drill=receipt.extend({drillSha256:z.string().regex(/^[a-f0-9]{64}$/),runId:z.string().regex(/^[1-9]\d{15}-[a-f0-9]{16}$/),drillReceivedAt:z.string().datetime(),verifiedAt:z.string().datetime(),matchedTables:z.number().int().nonnegative(),passed:z.boolean()});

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

// Return a projection only. Neither the raw config nor the SSH device code enters an observation.
async function collect(backupDir?:string) {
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
    const ackFile='offhost-receipt.json',drillFile='offhost-drill.json';
    if (!await exists(path.join(out,ackFile))) return {enabled:true};
    const ack=receipt.parse(await read(ackFile));
    const captured=ack.name.replace(archive,'$1-$2-$3T$4:$5:$6Z');
    if (new Date(captured).toISOString()!==captured.replace('Z','.000Z')) throw new Error('BAD_TIME');
    const file=path.join(out,ack.name);
    // Publisher verified bytes once. A replaced/modified inode invalidates that evidence.
    const info=await lstat(file,{bigint:true});
    const meta=await read(ack.name+'.meta.json');
    const saved=receipt.parse(await read(ack.name+'.ack.json'));
    const shaMatch=info.isFile() && info.nlink===1n && (info.mode&0o777n)===0o600n &&
      Number(info.uid)===process.getuid?.() && info.size>0n && info.size<=540n*1024n*1024n &&
      meta.name===ack.name && meta.sha256===ack.sha256 && meta.bytes===Number(info.size) &&
      meta.identity===[info.dev,info.ino,info.mtimeNs,info.ctimeNs].join(':') &&
      JSON.stringify(saved)===JSON.stringify(ack) &&
      await checked(file+'.sha256',256)===ack.sha256+'  '+ack.name+'\n';
    const result={enabled:true,dumpAt:captured,receivedAt:ack.receivedAt,shaMatch};
    if (!await exists(path.join(out,drillFile))) return result;
    const d=drill.parse(await read(drillFile));
    const matching=receipt.parse(await read(d.name+'.ack.json'));
    return {...result,drillAt:d.verifiedAt,drillPass:d.passed && d.matchedTables===policy.matchedTables &&
      JSON.stringify(drill.parse(await read('drill-'+d.runId+'.json')))===JSON.stringify(d) &&
      Math.floor(Number(d.runId.slice(0,16))/1000)===Date.parse(d.verifiedAt) &&
      Date.parse(d.verifiedAt)<=Date.parse(d.drillReceivedAt)+61000 &&
      d.name===matching.name && d.drillSha256===d.sha256 && d.sha256===matching.sha256 && d.receivedAt===matching.receivedAt &&
      Date.parse(d.verifiedAt)>=Date.parse(d.receivedAt)};
  } catch {return {enabled:true,invalid:true};}
}

// Off-host evidence has its own short budget inside the shared collector's 45 seconds.
export async function observeOffhost(backupDir?:string,deadlineMs=performance.now()+1500) {
  const remaining=Math.min(1500,deadlineMs-performance.now());
  if (remaining<=0) return {enabled:true,invalid:true};
  let timer:ReturnType<typeof setTimeout>|undefined;
  try {
    return await Promise.race([collect(backupDir),new Promise<{enabled:true,invalid:true}>(resolve=>{
      timer=setTimeout(()=>resolve({enabled:true,invalid:true}),remaining);
    })]);
  } finally {clearTimeout(timer);}
}
