#!/bin/bash
# Real PG16 test in a disposable Docker tmpfs. Never use host PostgreSQL.
set -euo pipefail
umask 077
test "$(id -u)" != 0
export PGHOST=/tmp PGUSER=postgres PGPORT=5481
initdb -D /tmp/source --no-locale -E UTF8 -A trust --no-sync -U postgres >/dev/null
pg_ctl -D /tmp/source -l /tmp/source.log -w -o "-F -h '' -k /tmp -p 5481" start >/dev/null
createdb demo
for f in /app/migrations/[0-9]*.sql; do
  psql -Xqw -v ON_ERROR_STOP=1 -d demo -f "$f" >>/tmp/migration.log 2>&1
done
# Fail explicitly on migration drift. Never lower the restore threshold at runtime.
tables_sql=$(python3 -IB /app/deploy/restore-plan.py --tables-sql)
psql -XAtqw -v ON_ERROR_STOP=1 -d demo -c "$tables_sql" > /tmp/v4-schema
python3 -IB - <<'PY'
import json
from pathlib import Path
count=len(set(Path("/tmp/v4-schema").read_text().splitlines())-{"public.schema_migrations"})
if count != json.loads(Path("/app/deploy/offhost-policy.json").read_text())["matchedTables"]:
    raise SystemExit(f"Review offhost-policy.json against {count} migrated tables")
PY
pg_dump -Fc --data-only --exclude-table-data=public.schema_migrations -d demo -f /tmp/demo.dump 2>/tmp/dump.log
pg_ctl -D /tmp/source -w -m fast stop >/dev/null
sandbox=/app/deploy/macos/offhost-sandbox.sh
name=libetech-ai-os-20261217T023000Z.dump
sha=$(sha256sum /tmp/demo.dump | cut -d' ' -f1)
/bin/bash "$sandbox" "$name" "$sha" </tmp/demo.dump
# A valid but different dump must not be acknowledged for this digest.
if /bin/bash "$sandbox" "$name" "$(printf '%064d' 0)" </tmp/demo.dump >/tmp/rejected 2>&1; then exit 1; fi
bad=$(printf PGDMPbroken | sha256sum | cut -d' ' -f1)
if printf PGDMPbroken | /bin/bash "$sandbox" "$name" "$bad" >/tmp/rejected 2>&1; then exit 1; fi
if grep -q "^V4_OK" /tmp/rejected; then exit 1; fi
