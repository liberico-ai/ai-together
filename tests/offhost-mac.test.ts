import {spawnSync} from 'node:child_process';
import policy from '../deploy/offhost-policy.json';
import {resolve} from 'node:path';
import {test,expect} from 'vitest';

test('Mac pull, local retention, pinned SSH stub and receipt order',()=>{
  const p=spawnSync('python3',['-IB','tests/offhost-client.py'],{encoding:'utf8',timeout:120000});
  expect(p.status,p.stderr.slice(-1200)).toBe(0);
  expect(p.stderr).toMatch(/Ran 54 tests/);
},130000);

const image=process.env.OQ72_TEST_IMAGE;
test('isolated PG16 exercise uses V4, drops the temporary DB and rejects damage',()=>{
  expect(image,'OQ72_TEST_IMAGE is required').toBeTruthy();
  const args=['run','--rm','--pull=never','--network=none','--read-only','--cap-drop=ALL',
    '--security-opt=no-new-privileges','--user=postgres','--tmpfs','/tmp:rw,noexec,nosuid,mode=1777,size=4096m'];
  for(const file of ['scripts','migrations','deploy']) args.push('-v',resolve(file)+':/app/'+file+':ro');
  args.push('-v',resolve('tests/offhost-v4-fixture.sh')+':/fixture:ro','--entrypoint','/bin/bash',image!,'/fixture');
  const p=spawnSync('docker',args,{encoding:'utf8',timeout:240000});
  expect(p.status,p.stderr.slice(-400)).toBe(0);
  expect(p.stdout.trim()).toBe('V4_OK '+policy.matchedTables+' 0');
},250000);

test('real local Docker removes a loaded synthetic tmpfs after timeout and SIGTERM',()=>{
  const p=spawnSync('python3',['-IB','tests/offhost-cancel.py'],{encoding:'utf8',timeout:180000});
  expect(p.status,p.stderr.slice(-1000)).toBe(0);
  expect(p.stdout.trim()).toBe('LOADED_TIMEOUT_REMOVED LOADED_SIGTERM_REMOVED');
},190000);
