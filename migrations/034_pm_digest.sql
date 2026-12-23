-- Extend 031's closed template list. Preserve forced tenant isolation.
BEGIN;
SET LOCAL lock_timeout='500ms';
ALTER TABLE public.outbox_messages ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.outbox_messages FORCE ROW LEVEL SECURITY;
ALTER TABLE public.outbox_messages DROP CONSTRAINT IF EXISTS outbox_messages_template_check;
ALTER TABLE public.outbox_messages ADD CONSTRAINT outbox_messages_template_check
 CHECK(template IN ('intake.received','intake.recovered','intake.attachment_failed','account_approval.pending','intake.pool_received',
  'reminder.golive_status','reminder.bom_meeting','reminder.bom_meeting_question','pm.digest')) NOT VALID;
ALTER TABLE public.outbox_messages DROP CONSTRAINT IF EXISTS pm_dm_only;
ALTER TABLE public.outbox_messages ADD CONSTRAINT pm_dm_only CHECK(template<>'pm.digest' OR (
 audience='dm' AND event_type=template AND project_id IS NULL AND recipient_user_id IS NOT NULL
 AND target_topic_id='' AND reply_to_message_id IS NULL
 AND (payload->'params'->>'bu' IN ('LBRC','XECA','IBS HI')
   AND payload->'params'->>'date' ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}$'
   AND payload->>'pmRevision' ~ '^[0-9a-f]{64}$'
   AND dedupe_key='pm.digest:'||(payload->'params'->>'bu')||':'||recipient_user_id::text||':'||(payload->'params'->>'date')) IS TRUE
 )) NOT VALID;
ALTER TABLE public.outbox_messages VALIDATE CONSTRAINT outbox_messages_template_check;
ALTER TABLE public.outbox_messages VALIDATE CONSTRAINT pm_dm_only;
DROP POLICY IF EXISTS pm_insert_guard ON public.outbox_messages;
CREATE POLICY pm_insert_guard ON public.outbox_messages AS RESTRICTIVE FOR INSERT TO PUBLIC
 WITH CHECK(template<>'pm.digest' OR current_user='libetech_identity');
INSERT INTO schema_migrations(version) VALUES ('034') ON CONFLICT DO NOTHING;
COMMIT;
