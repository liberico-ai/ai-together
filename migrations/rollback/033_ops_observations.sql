-- Rollback of 033 only. Throwaway test copy use; never run against a serving database without Chairman approval.
-- Refuses while a later migration is recorded or while ops.observations holds recorded observation history.
-- Idempotent (safe to run twice). No CASCADE.
-- Cluster-wide roles libetech_ops_observer and libetech_ops_observer_svc stay without any grants.
BEGIN;
-- A login that row level security binds would count 0 rows and drop history: with row_security off it errors instead.
SET LOCAL row_security = off;

DO $$ DECLARE n bigint; BEGIN
 IF EXISTS (SELECT 1 FROM schema_migrations WHERE version > '033') THEN
  RAISE EXCEPTION 'Roll back the later migrations before 033.';
 END IF;
 IF to_regclass('ops.observations') IS NOT NULL THEN
  EXECUTE 'LOCK TABLE ops.observations IN ACCESS EXCLUSIVE MODE';
  EXECUTE 'SELECT count(*) FROM ops.observations' INTO n;
  IF n > 0 THEN
   RAISE EXCEPTION 'ops.observations holds recorded history: 033 only goes forward once observations exist.';
  END IF;
 END IF;
END $$;

DO $$ BEGIN
 IF to_regclass('ops.observations') IS NOT NULL THEN
  EXECUTE 'REVOKE ALL ON TABLE ops.observations FROM PUBLIC, libetech_ops_observer, libetech_runtime, libetech_intake, libetech_identity, libetech_projector, libetech_reminder';
 END IF;
 IF EXISTS (SELECT 1 FROM pg_catalog.pg_namespace WHERE nspname='ops') THEN
  EXECUTE 'REVOKE ALL ON SCHEMA ops FROM PUBLIC, libetech_ops_observer, libetech_runtime';
 END IF;
END $$;

DROP TABLE IF EXISTS ops.observations;
DROP SCHEMA IF EXISTS ops;

DELETE FROM schema_migrations WHERE version='033';
COMMIT;
