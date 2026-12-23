-- Operator only. Keep history after the first queued digest.
BEGIN;
SET LOCAL row_security=off;
SET LOCAL lock_timeout='500ms';
LOCK TABLE public.outbox_messages IN ACCESS EXCLUSIVE MODE;
DO $$ BEGIN
 IF EXISTS(SELECT 1 FROM schema_migrations WHERE version>'034') OR
    EXISTS(SELECT 1 FROM public.outbox_messages WHERE template='pm.digest') THEN
    RAISE EXCEPTION 'PM history or later migrations exist. Keep 034 and disable scheduling.';
 END IF;
END $$;
DROP POLICY IF EXISTS pm_insert_guard ON public.outbox_messages;
ALTER TABLE public.outbox_messages DROP CONSTRAINT IF EXISTS pm_dm_only;
ALTER TABLE public.outbox_messages DROP CONSTRAINT IF EXISTS outbox_messages_template_check;
ALTER TABLE public.outbox_messages ADD CONSTRAINT outbox_messages_template_check
 CHECK(template IN ('intake.received','intake.recovered','intake.attachment_failed','account_approval.pending','intake.pool_received',
  'reminder.golive_status','reminder.bom_meeting','reminder.bom_meeting_question'));
DELETE FROM schema_migrations WHERE version='034';
COMMIT;
