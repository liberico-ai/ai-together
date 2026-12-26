BEGIN;
SET LOCAL lock_timeout='500ms';
SET LOCAL row_security=off;

DO $$ BEGIN
 IF EXISTS(SELECT 1 FROM schema_migrations WHERE version>'035') THEN RAISE EXCEPTION 'Rollback newer migrations first'; END IF;
END $$;
-- Keep historic receipts. NOT VALID applies 034 constraints to new writes
-- without fabricating votes, changing ownership or losing old decisions.
DROP TRIGGER IF EXISTS one_decider_request ON public.work_requests;
DROP FUNCTION IF EXISTS public.one_decider_request_guard();
DROP TRIGGER IF EXISTS account_voter_subject ON identity.account_approval_votes;
DROP FUNCTION IF EXISTS identity.guard_account_voter();
REVOKE UPDATE(updated_at) ON identity.account_approval_seats FROM libetech_identity;
ALTER TABLE public.work_requests DROP CONSTRAINT IF EXISTS work_request_distinct_034;
ALTER TABLE public.work_requests ADD CONSTRAINT work_request_distinct_034 CHECK (decided_by IS NULL OR decided_by<>requester_id) NOT VALID;
ALTER TABLE public.bom_scopes DROP CONSTRAINT IF EXISTS bom_scope_seats_035;
ALTER TABLE public.bom_scopes DROP CONSTRAINT IF EXISTS bom_scope_seats_034;
ALTER TABLE public.bom_scopes ADD CONSTRAINT bom_scope_seats_034 CHECK (cardinality(seat_ids)=3 AND array_lower(seat_ids,1)=1
 AND array_position(seat_ids,NULL) IS NULL AND seat_ids[1]<>seat_ids[2] AND seat_ids[1]<>seat_ids[3] AND seat_ids[2]<>seat_ids[3]) NOT VALID;
CREATE OR REPLACE FUNCTION public.bom_guard_assignment() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
BEGIN
 IF OLD.assignee_id IS DISTINCT FROM NEW.assignee_id
  AND EXISTS(SELECT 1 FROM public.bom_scopes s
    WHERE s.tenant_id=OLD.tenant_id AND s.project_id=OLD.project_id AND s.enabled)
  AND NOT EXISTS(
    SELECT 1 FROM public.bom_receipts r JOIN public.bom_proposals b ON b.id=r.proposal_id
    WHERE r.work_id=OLD.id AND r.work_version=OLD.version+1 AND NEW.version=r.work_version
      AND b.work_version=OLD.version AND b.proposed_assignment->>'lead_id'=NEW.assignee_id::text
      AND (SELECT count(*) FROM public.bom_votes v
        WHERE v.proposal_id=b.id AND v.choice='agree' AND v.voter_id=ANY(b.seat_ids))=3
  ) THEN
   RAISE EXCEPTION 'BoM receipt with 3/3 votes required for allocation';
 END IF;
 RETURN NEW;
END;
$$;
CREATE OR REPLACE FUNCTION public.work_access_grants_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
BEGIN
 IF NEW.granted_by IS DISTINCT FROM nullif(current_setting('app.person_id',true),'')::uuid THEN
  RAISE EXCEPTION 'A work access grant is written by the person who gives the work.';
 END IF;
 IF NEW.user_id=NEW.granted_by THEN
  RAISE EXCEPTION 'Nobody grants themselves access to a project.';
 END IF;
 IF NOT EXISTS (SELECT 1 FROM public.tech_performers_among(ARRAY[NEW.user_id]) t) THEN
  RAISE EXCEPTION 'A work access grant goes to a Team Tech member only.';
 END IF;
 IF NOT (
  (NEW.source_kind='work_request' AND EXISTS (SELECT 1 FROM public.work_requests r JOIN public.work_items w ON w.id=r.work_id
    WHERE r.id=NEW.source_id AND r.work_id=NEW.work_id AND r.tenant_id=NEW.tenant_id AND r.project_id=NEW.project_id AND r.state='approved'
     AND r.decided_by=NEW.granted_by AND r.decided_at=now() AND w.assignee_id=NEW.user_id))
  OR (NEW.source_kind='bom_allocation' AND EXISTS (SELECT 1 FROM public.bom_proposals b JOIN public.bom_receipts rc ON rc.proposal_id=b.id
    WHERE b.id=NEW.source_id AND b.work_id=NEW.work_id AND b.tenant_id=NEW.tenant_id AND b.project_id=NEW.project_id AND rc.created_at=now()
     AND EXISTS (SELECT 1 FROM public.bom_votes v WHERE v.proposal_id=b.id AND v.voter_id=NEW.granted_by)
     AND (b.proposed_assignment->>'lead_id'=NEW.user_id::text
      OR EXISTS (SELECT 1 FROM jsonb_array_elements(coalesce(b.proposed_assignment->'parts','[]'::jsonb)) part WHERE part->>'owner_id'=NEW.user_id::text))))
  OR (NEW.source_kind='revise' AND EXISTS (SELECT 1 FROM public.audit_events a JOIN public.work_items w ON w.id=a.work_id
    WHERE a.id=NEW.source_id AND a.work_id=NEW.work_id AND a.tenant_id=NEW.tenant_id AND a.project_id=NEW.project_id AND a.kind='revise'
     AND a.actor_id=NEW.granted_by AND a.created_at=now() AND w.assignee_id=NEW.user_id))
 ) THEN
  RAISE EXCEPTION 'A work access grant points at the decision that gave this work to this member.';
 END IF;
 RETURN NEW;
END $$;
DELETE FROM schema_migrations WHERE version='035';
COMMIT;
