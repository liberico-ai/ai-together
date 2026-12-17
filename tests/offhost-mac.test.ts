import {spawnSync} from 'node:child_process';
import {resolve} from 'node:path';
import {test,expect} from 'vitest';

test('Mac pull, local retention, pinned SSH stub and receipt order',()=>{
  const p=spawnSync('python3',['-IB','tests/offhost-client.py'],{encoding:'utf8',timeout:120000});
  expect(p.status,p.stderr.slice(-1200)).toBe(0);
  expect(p.stderr).toMatch(/Ran 12 tests/);
},130000);

const image=process.env.OQ72_TEST_IMAGE;
test.skipIf(!image)('isolated PG16 exercise uses V4, drops the temporary DB and rejects damage',()=>{
  const args=['run','--rm','--pull=never','--network=none','--read-only','--cap-drop=ALL',
    '--security-opt=no-new-privileges','--user=postgres','--tmpfs','/tmp:rw,noexec,nosuid,mode=1777,size=4096m'];
  for(const file of ['scripts','migrations','deploy']) args.push('-v',resolve(file)+':/app/'+file+':ro');
  args.push('-v',resolve('tests/offhost-v4-fixture.sh')+':/fixture:ro','--entrypoint','/bin/bash',image!,'/fixture');
  const p=spawnSync('docker',args,{encoding:'utf8',timeout:240000});
  expect(p.status,p.stderr.slice(-400)).toBe(0);
  expect(p.stdout.trim()).toBe('V4_OK 81 0');
},250000);
