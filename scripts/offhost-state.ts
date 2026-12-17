/** Local rehearsal under a trusted, private root. Each checkpoint has one serialized owner. */
import fs,{closeSync,constants as F,fstatSync,fsyncSync,lstatSync,openSync,readFileSync,
  readdirSync,renameSync,unlinkSync} from 'node:fs';
import {randomUUID} from 'node:crypto';
import {isAbsolute,join,normalize} from 'node:path';
import {ensure,hex,id,maxBytes,type Pair} from './offhost-contract';

const maxState=8*1024*1024;
type Lane='queue'|'verifier'|'status';

function privateDir(dir:string) {
  const st=lstatSync(dir);
  ensure(isAbsolute(dir) && normalize(dir)===dir && st.isDirectory() &&
    (st.mode&0o777)===0o700 && st.uid===process.getuid?.(),'PRIVATE_DIRECTORY_REQUIRED');
}
function load(file:string,limit:number):Buffer {
  const fd=openSync(file,F.O_RDONLY|F.O_NOFOLLOW|F.O_NONBLOCK);
  try {
    const st=fstatSync(fd);
    ensure(st.isFile() && st.nlink===1 && st.uid===process.getuid?.() &&
      (st.mode&0o777)===0o600 && st.size>0 && st.size<=limit,'UNSAFE_MEMBER');
    const data=readFileSync(fd);
    ensure(data.length===st.size,'SIZE_CHANGED');
    return data;
  } finally { closeSync(fd); }
}

// Mount only an approved ciphertext spool. The worker independently validates both hashes after read.
export function localPair(root:string,reference:string):Pair {
  privateDir(root);
  const dir=join(root,id.parse(reference));
  privateDir(dir);
  const name=reference+'.age';
  ensure(readdirSync(dir).sort().join('\0')===name+'\0'+name+'.sha256','PAIR_INCOMPLETE');
  return {cipher:load(join(dir,name),maxBytes),sidecar:load(join(dir,name+'.sha256'),128)};
}

// JSON is stored under an integrity checksum against torn writes. It is not authentication.
// Never provision a new ledger implicitly on a read error or roll a cursor back after a crash.
export function checkpoint(dir:string,lane:Lane,value:unknown) {
  privateDir(dir);
  ensure(['queue','verifier','status'].includes(lane),'INVALID_LANE');
  const body=JSON.stringify(value);
  const data=Buffer.from(JSON.stringify({body,checksum:hex(body)}));
  ensure(data.length<=maxState,'CHECKPOINT_FULL');
  const dest=join(dir,lane+'.json'), temp=dest+'.'+randomUUID();
  let staged=false;
  try {
    const fd=openSync(temp,F.O_WRONLY|F.O_CREAT|F.O_EXCL|F.O_NOFOLLOW,0o600);
    staged=true;
    try { fs.writeFileSync(fd,data); fsyncSync(fd); } finally { closeSync(fd); }
    renameSync(temp,dest);
    staged=false;
    const parent=openSync(dir,F.O_RDONLY|F.O_DIRECTORY|F.O_NOFOLLOW);
    try { fsyncSync(parent); } finally { closeSync(parent); }
  } finally {
    if (staged) unlinkSync(temp);
  }
}
export function resume(dir:string,lane:Lane):unknown {
  privateDir(dir);
  ensure(['queue','verifier','status'].includes(lane),'INVALID_LANE');
  const {body,checksum}=JSON.parse(load(join(dir,lane+'.json'),maxState).toString('utf8'));
  ensure(typeof body==='string' && hex(body)===checksum,'CHECKPOINT_CORRUPT');
  return JSON.parse(body);
}
