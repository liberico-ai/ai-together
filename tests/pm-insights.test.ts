import {expect,test} from 'vitest';
import {assess,summarize,type PmRow} from '../src/server/pm-insights';
import {pmWindow,routesSchema} from '../src/server/pm-digest';
const day='2026-12-18';
function row(patch:Partial<PmRow>={}):PmRow{
  return {id:'record',bu:'LBRC',stt:1,project:'one',version:1,state:'planned',reported:'Đang triển khai',priority:false,
    assignee:'worker',ownerCheck:false,sourceDue:null,due:null,handoff:null,external:false,card:null,history:[],reviewers:['a','b'],
    observedAt:'2026-12-17T17:00:00Z',updatedAt:'2026-12-01T00:00:00Z',route:'internal',...patch};
}
const a=(r:Partial<PmRow>)=>assess(row(r),day);
const history=(action:string)=>[{at:'2026-12-18T01:00:00Z',command:{action,reason:'dependency'}}] as PmRow['history'];
const form=(techOK=false,businessOK=false)=>({techOK,businessOK,technical:'a',business:'b'} as PmRow['handoff']);
test('Source never accepts work, evidence wins and a later blocker or return supersedes a reported completion',()=>{
  expect(a({reported:'Hoàn thành',due:'2026-11-13'})).toMatchObject({action:'evidence',recipient:null});
  expect(a({reported:'Hoàn thành',state:'blocked',version:2})).toMatchObject({action:'blocked'});
  expect(a({reported:'Hoàn thành',history:history('return')})).toMatchObject({action:'returned',recipient:'worker'});
  expect(a({state:'done'}).action).toBe('authority');
  expect(a({state:'done',handoff:form(true,true)}).flags.has('done')).toBe(true);
});
test('Old deadline retained, current one wins. Hold an unresolved owner and never point at an unconfirmed person',()=>{
  const conflict=a({stt:44,priority:true,ownerCheck:true,sourceDue:'2026-11-13',route:'classify'});
  expect(conflict).toMatchObject({rank:0,recipient:null,action:'owner'});
  expect(conflict.flags.has('late')).toBe(true);
  expect(a({sourceDue:'2026-11-13',due:day}).action).toBe('today');
  expect(a({sourceDue:'2026-11-13',due:'2026-12-22'}).action).toBeNull();
  expect(a({assignee:null}).action).toBe('owner');
  expect(a({route:'classify'}).action).toBe('classify');
  expect(a({})).toMatchObject({action:'missing',recipient:'worker'});
});
test('Never ask for a duplicate deadline when a card or a reason is recorded',()=>{
  expect(a({external:true,card:'IT-EXAMPLE-2026-1234',due:'2020-01-01'}).flags).toEqual(new Set(['linked']));
  const unlinked=a({external:true,ownerCheck:true});
  expect(unlinked.action).toBe('card');expect(unlinked.flags).toEqual(new Set(['card','missing']));
  expect(a({history:history('progress')})).toMatchObject({action:null});
  const paused=row({history:history('progress')});
  expect(assess(paused,'2026-12-24').action).toBeNull();
  expect(assess(paused,'2026-12-25').action).toBe('follow');
  expect(assess(row({due:'2027-01-01'}),'2026-12-25').action).toBe('stale');
});
test('Only the reviewer whose turn it is. An invalidated seat goes back to BoM',()=>{
  expect(a({state:'review',handoff:form()})).toMatchObject({action:'technical',recipient:'a'});
  expect(a({state:'review',handoff:form(true)})).toMatchObject({action:'output',recipient:'b'});
  expect(a({state:'review',handoff:form(),reviewers:['b']})).toMatchObject({action:'authority',recipient:null});
});
test('No cross-BU summary, no double counting; suggest load balancing only for multiple late actions',()=>{
  const x=row({due:'2026-12-17'});
  expect(()=>summarize([x,x],day)).toThrow('PM_SCOPE');
  expect(()=>summarize([x,row({bu:'XECA',stt:2,id:'2'})],day)).toThrow('PM_SCOPE');
  const s=summarize([x,{...x,id:'2',stt:2}],day);
  expect(s.pressure).toEqual([['worker',2]]);expect(s.count('late')).toBe(2);
});
test('Weekdays, 08:30–09:29 ICT only; no ambiguous recipient config',()=>{
  for(const [at,ok] of [['18T01:29',false],['18T01:30',true],['18T02:29',true],['18T02:30',false],['19T01:31',false]] as const)
    expect(pmWindow(new Date('2026-12-'+at+':00Z'))).toBe(ok);
  const id='15000000-0000-4000-8000-000000000003',duplicate={lead:id,cards:id,projects:[id]};
  expect(routesSchema.safeParse({LBRC:duplicate,XECA:duplicate,'IBS HI':duplicate}).success).toBe(false);
});
test('Allocation alone never clears the evidence request for a source-reported completion',()=>{
  const input={version:2,reported:'Hoàn thành',transfer:{from:'prior',to:'worker',version:2},ownerCheck:true};
  expect(a(input).action).toBe('evidence');
  expect(a({...input,state:'blocked',ownerCheck:false}).action).toBe('blocked');
});
