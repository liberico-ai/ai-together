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
pg_dump -Fc --data-only --exclude-table-data=public.schema_migrations -d demo -f /tmp/demo.dump 2>/tmp/dump.log
pg_ctl -D /tmp/source -w -m fast stop >/dev/null
/bin/bash /app/deploy/macos/offhost-sandbox.sh libetech-ai-os-20261217T023000Z.dump </tmp/demo.dump
if /bin/bash /app/deploy/macos/offhost-sandbox.sh libetech-ai-os-20261217T023000Z.dump <<<PGDMPbroken >/tmp/rejected 2>&1; then exit 1; fi
if grep -q "^V4_OK" /tmp/rejected; then exit 1; fi
