import type {ProgressItem} from './bom-progress';

export type ProjectHandover={
  previous:string;support:string;worker:string;pilot:string;next:string[];
};
export type HandoverView={
  lead:string;support:string;worker:string;pilot:string;project:string;
  assigned:boolean;confirmed:boolean;eligible:boolean;linked:boolean;remaining:number;
};

// Inputs must already be scoped to the coordinator's project. A confirmation on the
// *previous* allocation is deliberately excluded by the owner marker in ProgressService.
export function handoverStatus(rows:ProgressItem[],project:string,h:ProjectHandover){
  const scoped=rows.filter(r=>r.bu==='IBS HI'&&r.projectBu===r.bu&&r.project===project&&r.domain==='IBS_HI');
  const index=new Map(scoped.map(row=>[row.code,row]));
  if(index.size!==scoped.length||[h.pilot,...h.next].some(code=>{
    const r=index.get(code);
    return !r||r.reported==='Hoàn thành'||r.external||r.card;
  }))throw Error('PM_SCOPE');
  const transferred=(r:ProgressItem)=>r.assignee===h.worker&&r.transfer?.from===h.previous&&r.transfer.to===h.worker;
  const pilot=index.get(h.pilot)!;
  const assigned=transferred(pilot);
  const confirmed=assigned&&!pilot.ownerCheck&&pilot.history.some(e=>e.command.action==='progress'&&
    e.version>(pilot.transfer?.version??Infinity)&&e.command.ownerConfirmed&&e.command.proof);
  const allowed=new Set<string>();
  if(assigned)allowed.add(h.pilot);
  if(confirmed)for(const code of h.next)if(transferred(index.get(code)!))allowed.add(code);
  const remaining=scoped.filter(x=>x.assignee===h.previous&&x.reported!=='Hoàn thành'&&!x.external&&x.state!=='done').length;
  return {assigned,confirmed,allowed,remaining};
}
