BEGIN;
SET LOCAL lock_timeout='500ms';
SET LOCAL row_security=off;

-- 024 named neither check. Match their expressions instead of guessing generated names.
DO $$ DECLARE c text; BEGIN
 FOR c IN SELECT conname FROM pg_constraint WHERE conrelid='public.work_requests'::regclass
   AND contype='c' AND pg_get_expr(conbin,conrelid) LIKE '%decided_by <> requester_id%'
 LOOP EXECUTE format('ALTER TABLE public.work_requests DROP CONSTRAINT %I',c); END LOOP;
 FOR c IN SELECT conname FROM pg_constraint WHERE conrelid='public.bom_scopes'::regclass
   AND contype='c' AND pg_get_expr(conbin,conrelid) LIKE '%cardinality(seat_ids)%'
 LOOP EXECUTE format('ALTER TABLE public.bom_scopes DROP CONSTRAINT %I',c); END LOOP;
END $$;
ALTER TABLE public.bom_scopes ADD CONSTRAINT bom_scope_seats_035 CHECK (
 cardinality(seat_ids) BETWEEN 1 AND 3 AND array_ndims(seat_ids)=1 AND array_lower(seat_ids,1)=1
 AND array_position(seat_ids,NULL) IS NULL AND (cardinality(seat_ids)<2 OR seat_ids[1]<>seat_ids[2])
 AND (cardinality(seat_ids)<3 OR (seat_ids[1]<>seat_ids[3] AND seat_ids[2]<>seat_ids[3])));
-- No existing proposal is applied here. A fresh decision is required.
-- Preserve 024's actor, version and audit guard and 028's SELF_GRANT trigger.
CREATE OR REPLACE FUNCTION public.one_decider_request_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
 IF NEW.decided_by=NEW.requester_id AND (TG_OP='INSERT' OR NEW.created_at<>now() OR NEW.state<>'approved' OR NEW.origin='import'
      OR NOT public.work_request_seat(NEW.project_id)) THEN
   RAISE EXCEPTION 'A filing seat can approve only new work';
 END IF;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS one_decider_request ON public.work_requests;
CREATE TRIGGER one_decider_request BEFORE INSERT OR UPDATE ON public.work_requests
 FOR EACH ROW EXECUTE FUNCTION public.one_decider_request_guard();

-- Include reissues that identify the subject through the original registration.
CREATE OR REPLACE FUNCTION identity.guard_account_voter() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
 IF EXISTS (SELECT 1 FROM identity.account_approvals a LEFT JOIN identity.registration_requests r
   ON (r.id,r.tenant_id)=(a.registration_id,a.tenant_id)
   WHERE a.id=NEW.approval_id AND a.tenant_id=NEW.tenant_id
    AND (NEW.voter_id=a.subject_user_id OR NEW.voter_id=r.user_id)) THEN
  RAISE EXCEPTION 'No self approval of an account';
 END IF;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS account_voter_subject ON identity.account_approval_votes;
CREATE TRIGGER account_voter_subject BEFORE INSERT ON identity.account_approval_votes
 FOR EACH ROW EXECUTE FUNCTION identity.guard_account_voter();
GRANT UPDATE(updated_at) ON identity.account_approval_seats TO libetech_identity;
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
      AND (r.tenant_id,r.project_id,b.work_id)=(OLD.tenant_id,OLD.project_id,OLD.id)
      AND b.state='pending' AND b.expires_at>clock_timestamp()
      AND r.created_at=now() AND EXISTS (
       SELECT 1 FROM public.bom_scopes s JOIN public.bom_votes v ON v.proposal_id=b.id
       JOIN public.bom_sources src ON src.work_id=b.work_id
       WHERE (s.tenant_id,s.project_id,s.version,s.seat_ids)=(b.tenant_id,b.project_id,b.scope_version,b.seat_ids)
        AND src.source_ref=b.source_ref AND src.fingerprint=b.source_fingerprint
        AND src.checked_at=r.source_checked_at AND src.valid_until>clock_timestamp()
        AND v.choice='agree' AND v.created_at=now() AND v.voter_id=ANY(s.seat_ids)
        AND v.voter_id=nullif(current_setting('app.person_id',true),'')::uuid
        AND EXISTS (SELECT 1 FROM public.bom_eligible_members(s.project_id,ARRAY[v.voter_id],true) m WHERE m.linked))
  ) THEN
   RAISE EXCEPTION 'Current BoM decision and matching receipt required for allocation';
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
     AND EXISTS (SELECT 1 FROM public.bom_votes v WHERE v.proposal_id=b.id AND v.voter_id=NEW.granted_by AND v.choice='agree' AND v.created_at=now() AND v.voter_id=ANY(b.seat_ids))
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
INSERT INTO schema_migrations(version) VALUES('035') ON CONFLICT(version) DO NOTHING;
COMMIT;
