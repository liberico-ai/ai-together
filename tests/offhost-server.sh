#!/bin/bash
# No key material or plaintext leaves this ephemeral, networkless Linux lab.
set -euo pipefail
umask 077
export HOME=/tmp/test-home
base="$HOME/.local/share/libetech-ai-os"
cfg="$base/config"
src="$base/backups"
out="$base/backups-offhost"
bin="$HOME/.local/libexec/libetech/age/1.4.0"
mkdir -p "$bin" "$cfg" "$src"
cp /tools/age "$bin/age"
chmod 700 "$bin/age"
/tools/age-keygen -o /tmp/lab-id 2>/dev/null
/tools/age-keygen -y /tmp/lab-id > "$cfg/recipient.pub"
sha() { sha256sum "$1" | cut -d' ' -f1; }
configure() {
  printf 'LIBETECH_OFFHOST_ENABLED=%s\nLIBETECH_OFFHOST_AGE_SHA256=%s\nLIBETECH_OFFHOST_RECIPIENT_SHA256=%s\n' \
    "$1" "$(sha "$bin/age")" "$(sha "$cfg/recipient.pub")" > "$cfg/backup.env"
}
encrypt() { /bin/bash /app/scripts/offhost-encrypt.sh; }
serve() { SSH_ORIGINAL_COMMAND="$1" /bin/bash /app/scripts/offhost-serve.sh; }
deny() {
  if "$@" >/tmp/bad.out 2>/tmp/bad.err; then echo "expected denial at $LINENO"; exit 1; fi
  test ! -s /tmp/bad.out
  test "$(cat /tmp/bad.err)" = OFFHOST_DENIED
}
configure 0
deny encrypt
deny serve list
configure 1
touch "$src/.backup.lock"
name="libetech-ai-os-$(date -u +%Y%m%dT%H%M%SZ).dump"
file="$src/$name"
export PGHOST=/tmp PGUSER=postgres
initdb -U postgres --auth-local=trust --no-sync -D /tmp/cluster >/dev/null
pg_ctl -D /tmp/cluster -l /tmp/pg.log -o "-k /tmp -c listen_addresses=''" -w start >/dev/null
psql -Xqw -v ON_ERROR_STOP=1 -d postgres <<'SQL'
CREATE SCHEMA analytics;
CREATE TABLE analytics.tech_source_notes_held (note text);
INSERT INTO analytics.tech_source_notes_held SELECT 'fake-held-' || n FROM generate_series(1,9) n;
SQL
pg_dump -Fc --data-only -d postgres > "$file"
pg_ctl -D /tmp/cluster -m fast -w stop >/dev/null
deny encrypt
printf 'bad\n' > "$file.sha256"
deny encrypt
(cd "$src"; sha256sum "$name" > "$name.sha256")
( flock -x 8; deny encrypt ) 8>"$src/.backup.lock"
# Exhaust the free-space budget without filling the host.
python3 -IB - <<'PY'
import runpy,sys,shutil
from types import SimpleNamespace
C=runpy.run_path("/app/scripts/offhost.py")
shutil.disk_usage=lambda path:SimpleNamespace(free=1)
sys.argv=["offhost","encrypt"]
try: C["main"]()
except ValueError: pass
else: raise AssertionError()
PY
test ! -e "$out/$name.age"
cp "$cfg/recipient.pub" /tmp/recipient
cat /tmp/recipient >> "$cfg/recipient.pub"
configure 1
deny encrypt
cp /tmp/recipient "$cfg/recipient.pub"
deny encrypt
configure 1
sed -i 's/^LIBETECH_OFFHOST_AGE_SHA256=.*/LIBETECH_OFFHOST_AGE_SHA256=invalid/' "$cfg/backup.env"
deny encrypt
configure 1
encrypt
cipher="$name.age"
target="$out/$cipher"
test "$(stat -c %a "$target")" = 600
test "$(stat -c %a "$target.sha256")" = 600
test "$(stat -c %a "$out")" = 700
hash=$(sha "$target")
encrypt
test "$(serve list)" = "$cipher $(stat -c %s "$target") $hash"
serve "get $cipher" >/tmp/copy
"$bin/age" -d -i /tmp/lab-id /tmp/copy | cmp - "$file"
(cd "$src"; sha256sum -c --status "$name.sha256")
for cmd in '' 'ls' 'list ' 'list more' 'get ../a' 'get /etc/passwd' "get ../$cipher" "get $cipher " \
  "get  $cipher" "get $cipher.sha256" "get $name" "get $cipher; list" $'list\n' "get libetech-ai-os-20260230T000000Z.dump.age" \
  "ack $cipher $(printf '%064d' 0)" "ack ../$cipher $hash" "ack $cipher BAD" "ack-drill $cipher 81 true" \
  "ack libetech-ai-os-20200101T000000Z.dump.age $hash" "ack-drill $cipher 80 true"; do deny serve "$cmd"; done
mv "$target" /tmp/saved
ln -s /tmp/saved "$target"
deny serve list
deny serve "get $cipher"
deny serve "ack $cipher $hash"
unlink "$target"
mv /tmp/saved "$target"
cp "$target.sha256" /tmp/side
printf x > "$target.sha256"
deny serve "get $cipher"
cp /tmp/side "$target.sha256"
test "$(serve "ack $cipher $hash")" = OK
receipt="$out/offhost-receipt.json"
test "$(stat -c %a "$receipt")" = 600
ino=$(stat -c %i "$receipt")
test "$(serve "ack $cipher $hash")" = OK
test "$(stat -c %i "$receipt")" = "$ino"
deny serve "ack-drill $cipher 80 true"
deny serve "ack-drill $cipher +81 true"
test "$(serve "ack-drill $cipher 0 false")" = OK
test "$(serve "ack-drill $cipher 81 true")" = OK
test "$(stat -c %a "$out/offhost-drill.json")" = 600
old="$out/libetech-ai-os-20010101T000000Z.dump.age"
cp "$target" "$old"
cp "$target.sha256" "$old.sha256"
encrypt
test ! -f "$old"
test ! -f "$old.sha256"
test -f "$target" && test -f "$file"
printf 'OFFHOST_SERVER_OK\n'
