-- 033 — Quan sát trạng thái vận hành (GIAO VIỆC 11 · V2 «Trạng thái vận hành»).
-- Additive and idempotent. Rollback: migrations/rollback/033_ops_observations.sql (refuses while a later migration is recorded or ops.observations holds rows).
--
-- What it adds:
-- 1. Schema ops and append-only table ops.observations (UUID PK, timestamptz, tenant_id, forced RLS, immutable_history trigger).
--    Records observed runtime state from d1-ai1: gateway (process + connected profiles n/20), ACTUALLY LOADED plugin version per profile
--    (27-28/11 lesson: disk SHA and /api/health are not enough), latest outbox run, latest reminders run, and latest backup metadata (pointers/hashes only, FA #1).
-- 2. Dedicated single-table write-only role libetech_ops_observer (NOLOGIN) and login libetech_ops_observer_svc (NOINHERIT, no password here: operations sets one).
--    Its ONLY privilege across the entire database is INSERT on ops.observations (tenant-scoped via RLS); it cannot SELECT/UPDATE/DELETE ops.observations
--    and cannot read or write any business, identity, outbox, reminder, analytics, or intelligence table.
-- 3. libetech_runtime receives SELECT-only on ops.observations scoped to app.tenant_id so the web UI can display «Vận hành › Trạng thái»
--    without ever being able to fabricate or alter observations.
BEGIN;

CREATE SCHEMA IF NOT EXISTS ops;
REVOKE ALL ON SCHEMA ops FROM PUBLIC;

DO $$ BEGIN
 IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname='libetech_ops_observer') THEN
  CREATE ROLE libetech_ops_observer NOLOGIN NOSUPERUSER NOBYPASSRLS;
 END IF;
 IF NOT EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname='libetech_ops_observer_svc') THEN
  CREATE ROLE libetech_ops_observer_svc LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
 END IF;
END $$;
GRANT libetech_ops_observer TO libetech_ops_observer_svc;

-- guard:ops-observer-role begin
DO $$ BEGIN
 IF EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname='libetech_ops_observer' AND (rolcanlogin OR rolsuper OR rolbypassrls)) THEN
  RAISE EXCEPTION 'libetech_ops_observer must be NOLOGIN, NOSUPERUSER and NOBYPASSRLS';
 END IF;
 IF EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname='libetech_ops_observer_svc' AND (rolsuper OR rolbypassrls OR rolcreatedb OR rolcreaterole OR rolinherit)) THEN
  RAISE EXCEPTION 'libetech_ops_observer_svc must be NOINHERIT, NOSUPERUSER, NOBYPASSRLS, NOCREATEDB and NOCREATEROLE';
 END IF;
 IF EXISTS (SELECT 1 FROM pg_catalog.pg_roles r
   JOIN pg_catalog.pg_roles a ON a.rolname='libetech_ops_observer'
   JOIN pg_catalog.pg_roles b ON b.rolname IN ('libetech_runtime','libetech_intake','libetech_identity','libetech_projector','libetech_reminder','libetech_outbox_audit','libetech_ai')
   WHERE NOT r.rolsuper AND pg_catalog.pg_has_role(r.oid,a.oid,'MEMBER') AND pg_catalog.pg_has_role(r.oid,b.oid,'MEMBER')) THEN
  RAISE EXCEPTION 'A role can act both as libetech_ops_observer and as another application role; separate the logins before applying this migration';
 END IF;
END $$;
-- guard:ops-observer-role end

CREATE TABLE IF NOT EXISTS ops.observations (
 id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
 tenant_id uuid NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),
 updated_at timestamptz NOT NULL DEFAULT now(),
 observed_at timestamptz NOT NULL,
 collector_host text NOT NULL CHECK (length(collector_host) BETWEEN 1 AND 128 AND collector_host ~ '^[A-Za-z0-9._-]+$'),
 collector_version text NOT NULL CHECK (length(collector_version) BETWEEN 1 AND 64),
 run_id uuid NOT NULL,
 kind text NOT NULL CHECK (kind IN ('gateway','plugin_runtime','outbox','reminders','backup')),
 target_key text NOT NULL CHECK (length(target_key) BETWEEN 1 AND 128 AND target_key ~ '^[A-Za-z0-9._:/-]+$'),
 status text NOT NULL CHECK (status IN ('ok','warn','error','disabled','unmeasured')),
 summary text NOT NULL DEFAULT '' CHECK (length(summary) <= 300),
 payload jsonb NOT NULL CHECK (jsonb_typeof(payload) = 'object' AND octet_length(payload::text) <= 8192),
 UNIQUE (tenant_id, run_id, kind, target_key)
);

CREATE INDEX IF NOT EXISTS idx_ops_observations_latest ON ops.observations(tenant_id, kind, target_key, observed_at DESC, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_ops_observations_created ON ops.observations(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_ops_observations_tenant_created ON ops.observations(tenant_id, created_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS idx_ops_observations_run ON ops.observations(tenant_id, run_id);

DROP TRIGGER IF EXISTS immutable_history ON ops.observations;
CREATE TRIGGER immutable_history BEFORE UPDATE OR DELETE ON ops.observations FOR EACH ROW EXECUTE FUNCTION public.reject_history_mutation();

ALTER TABLE ops.observations ENABLE ROW LEVEL SECURITY;
ALTER TABLE ops.observations FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS ops_observer_insert ON ops.observations;
CREATE POLICY ops_observer_insert ON ops.observations FOR INSERT TO libetech_ops_observer
 WITH CHECK (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid);

DROP POLICY IF EXISTS ops_runtime_read ON ops.observations;
CREATE POLICY ops_runtime_read ON ops.observations FOR SELECT TO libetech_runtime
 USING (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid);

REVOKE ALL ON TABLE ops.observations FROM PUBLIC;
REVOKE ALL ON TABLE ops.observations FROM libetech_ops_observer, libetech_runtime, libetech_intake, libetech_identity, libetech_projector, libetech_reminder;
GRANT USAGE ON SCHEMA ops TO libetech_ops_observer, libetech_runtime;
GRANT INSERT(tenant_id, observed_at, collector_host, collector_version, run_id, kind, target_key, status, summary, payload)
 ON ops.observations TO libetech_ops_observer;
GRANT SELECT ON ops.observations TO libetech_runtime;

INSERT INTO schema_migrations(version) VALUES('033') ON CONFLICT(version) DO NOTHING;
COMMIT;
