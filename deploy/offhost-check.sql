-- Run inside the disposable cluster only. Never mutate the loaded data.
-- Every ordinary application relation in 001..033 has tenant_id.
BEGIN READ ONLY;
SET LOCAL search_path = pg_catalog;
SET LOCAL row_security = off;
SET LOCAL TIME ZONE 'UTC';
SELECT set_config('offhost.tenant', :'tenant', true) IS NOT NULL AS tenant_set \gset
DO $guard$
DECLARE
  allowed uuid := current_setting('offhost.tenant')::uuid;
  tab record;
  bad boolean;
BEGIN
  IF NOT EXISTS (SELECT FROM public.projects WHERE tenant_id=allowed)
     OR EXISTS (SELECT FROM pg_largeobject_metadata)
     OR EXISTS (SELECT FROM public.projects p
                WHERE NOT (p.bu='LibeTech' AND p.name='LibeTech AI OS · Nội bộ'
                           AND NOT public.tech_source_project_is_ibs(p.tenant_id,p.id))
                  AND upper(btrim(bu)) NOT IN ('LIBERICO','LIBERICO BU','LBRC','BTNET','XECA','IBS HI','IBS_HI'))
     -- 011 creates internal access metadata. Restrict the exception to reviewed
     -- tenant-scoped role bindings, without extra report/document permissions.
     OR EXISTS (SELECT FROM identity.memberships m
                WHERE public.tech_source_project_is_ibs(m.tenant_id,m.project_id)
                  AND (m.project_role IS NULL OR m.project_role NOT IN ('viewer','manager')
                       OR cardinality(m.report_permissions) <> 0))
     -- 011's inventory contains platform names and document pointers only.
     -- Require a known project, a plain source identifier and an approved pointer
     -- shape. A different value still has to pass the independent content review.
     OR EXISTS (SELECT FROM analytics.tech_platform_catalog c
                JOIN public.projects p ON (p.tenant_id,p.id)=(c.tenant_id,c.project_id)
                WHERE public.tech_source_project_is_ibs(c.tenant_id,c.project_id)
                  AND (p.name<>'IBS HI · Team Tech' OR p.bu<>'IBS HI'
                       OR c.name !~ '^[^[:cntrl:]]{1,160}$' OR btrim(c.name)=''
                       OR c.source_id !~ '^[A-Za-z0-9_.:-]{1,200}$'
                       OR c.source_url !~ '^https://(docs[.]google[.]com/(spreadsheets|document)/d/[A-Za-z0-9_-]+(/edit)?(#gid=[0-9]+)?|drive[.]google[.]com/(file/d/[A-Za-z0-9_-]+/view|drive/folders/[A-Za-z0-9_-]+))$'))
     OR EXISTS (SELECT FROM analytics.tech_source_notes_held h
                WHERE NOT public.tech_source_project_is_ibs(h.tenant_id,h.project_id))
     OR EXISTS (SELECT FROM analytics.tech_source_tasks t
                WHERE t.source_note<>'' AND public.tech_source_project_is_ibs(t.tenant_id,t.project_id))
     OR EXISTS (SELECT FROM public.work_import_rows w WHERE w.source_note<>'' AND
                (public.work_import_is_ibs_text(w.bu_label) OR public.tech_source_project_is_ibs(w.tenant_id,w.project_id)))
  THEN RAISE EXCEPTION 'unclassified source'; END IF;

  FOR tab IN
    SELECT n.nspname AS ns,c.relname AS tbl,
           EXISTS (SELECT FROM pg_attribute WHERE attrelid=c.oid AND attname='project_id' AND NOT attisdropped) AS scoped
      FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
     WHERE c.relkind='r' AND n.nspname NOT LIKE 'pg\_%' AND n.nspname<>'information_schema'
       AND c.oid<>'public.schema_migrations'::regclass
  LOOP
    EXECUTE format('SELECT EXISTS (SELECT FROM %I.%I WHERE tenant_id IS DISTINCT FROM $1)',tab.ns,tab.tbl)
       INTO bad USING allowed;
    IF bad THEN RAISE EXCEPTION 'tenant mismatch'; END IF;

    IF tab.ns='analytics' AND tab.tbl='tech_source_notes_held' THEN CONTINUE; END IF;
    -- IBS is pointer-only. Refuse ambiguous operational histories instead of silently losing them.
    IF tab.scoped AND (tab.ns,tab.tbl) NOT IN (('analytics','tech_source_tasks'),('public','project_domain_mappings'),
                                              ('identity','memberships'),('analytics','tech_platform_catalog')) THEN
      EXECUTE format('SELECT EXISTS (SELECT FROM %I.%I t WHERE public.tech_source_project_is_ibs(t.tenant_id,t.project_id))',
                     tab.ns,tab.tbl) INTO bad;
      IF bad THEN RAISE EXCEPTION 'unclassified project data'; END IF;
    END IF;
    -- Defence in depth for literal copies, including JSON strings and nested arrays.
    -- This never grants permission. All retained values also require an independent review digest.
    EXECUTE format($check$
      SELECT EXISTS (
        SELECT FROM %I.%I t CROSS JOIN analytics.tech_source_notes_held h
        WHERE strpos(to_jsonb(t)::text, substr(to_jsonb(h.source_note)::text,2,length(to_jsonb(h.source_note)::text)-2))>0
      )$check$,tab.ns,tab.tbl) INTO bad;
    IF bad THEN RAISE EXCEPTION 'held note repeated'; END IF;
  END LOOP;
END
$guard$;
COMMIT;
SELECT 'scope-checked';
