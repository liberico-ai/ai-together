import type {Queryable} from '../src/server/db';
import type {Principal} from '../src/server/types';

// Only the isolated fixture can still produce an undecided, pre-035 nomination.
export async function legacyAllocation(db:Queryable,workId:string,actor:Principal,allocation:unknown) {
 const proposal=(await db.query<{id:string}>(`INSERT INTO bom_proposals(tenant_id,project_id,work_id,proposer_id,
   work_version,scope_version,seat_ids,source_ref,source_fingerprint,before_assignment,proposed_assignment,reason)
   SELECT w.tenant_id,w.project_id,w.id,$2,w.version,b.version,b.seat_ids,s.source_ref,s.fingerprint,
    jsonb_build_object('lead_id',w.assignee_id,'parts','[]'::jsonb),$3,'Phân công mô phỏng trong bản thử'
    FROM work_items w JOIN bom_scopes b ON b.project_id=w.project_id JOIN bom_sources s ON s.work_id=w.id WHERE w.id=$1 RETURNING id`,
    [workId,actor.id,JSON.stringify(allocation)])).rows[0];
 return {proposal};
}
export async function historicalVote(db:Queryable,id:string,actor:Principal){
 await db.query(`INSERT INTO bom_votes(proposal_id,tenant_id,project_id,voter_id,choice,note)
   SELECT id,tenant_id,project_id,$2,'agree','Xác nhận bằng phiên thử nghiệm' FROM bom_proposals WHERE id=$1`,[id,actor.id]);
}
