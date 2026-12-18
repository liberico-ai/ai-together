#!/bin/bash
# Inside a disposable, networkless, non-root PG16 container only. Check the V4 stream before restore.
set -euo pipefail
umask 077
[[ $# -eq 2 && $2 =~ ^[a-f0-9]{64}$ && $1 =~ ^libetech-ai-os-[0-9]{8}T[0-9]{6}Z(-[0-9]{2})?\.dump$ ]]
[[ "$(id -u)" != 0 && "$(postgres --version)" == *" 16."* ]]
[[ "$(stat -f -c %T /tmp)" == tmpfs && -d /app/migrations ]]
work=$(mktemp -d /tmp/drill.XXXXXXXX)
export PGHOST="$work" PGUSER=postgres PGPORT=5471 LIBETECH_APP_DIR=/app LIBETECH_BACKUP_DIR="$work/backups"
mkdir -m700 "$LIBETECH_BACKUP_DIR"
cd "$LIBETECH_BACKUP_DIR"
head -c 536870913 > "$1"
[[ "$(stat -c %s "$1")" -le 536870912 && "$(head -c 5 "$1")" == PGDMP ]]
printf '%s  %s\n' "$2" "$1" > "$1.sha256"
sha256sum --check --status "$1.sha256"
initdb -U postgres -D "$work/pg" --no-locale -E UTF8 -A trust --no-sync >/dev/null
pg_ctl -D "$work/pg" -w -l "$work/pg.log" -o "-F -h '' -k $work -p 5471" start >/dev/null
trap 'pg_ctl -D "$work/pg" -w -m immediate stop >/dev/null' EXIT
bash /app/scripts/verify-backup.sh > "$work/verify.log"
tables=$(python3 -IB - "$1" <<'PY'
import json,sys
from pathlib import Path
r=json.loads(Path("latest-restore-receipt.json").read_text())
expected=json.loads(Path("/app/deploy/offhost-policy.json").read_text())["matchedTables"]
if not (r["passed"] is True and r["matchedTables"]==expected and r["archiveName"]==sys.argv[1]
        and r["archiveSha256"]==Path(sys.argv[1]+".sha256").read_text().split()[0]):
    raise SystemExit(1)
print(expected)
PY
)
remaining=$(psql -XAtqw -v ON_ERROR_STOP=1 -d postgres -c "SELECT count(*) FROM pg_database WHERE datname NOT IN ('postgres','template0','template1')")
[[ "$remaining" == 0 ]]
printf 'V4_OK %s 0\n' "$tables"
