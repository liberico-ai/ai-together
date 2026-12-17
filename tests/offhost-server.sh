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
  grep -Eq '^OFFHOST_[A-Z0-9_]+$' /tmp/bad.err
}
postgres --version | grep -q ' 16\.'
/tools/age --version | grep -Eq '^v?1\.4\.0$'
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
CREATE TABLE public.synthetic AS SELECT md5(n::text) FROM generate_series(1,90000) n;
CREATE SCHEMA analytics;
CREATE TABLE analytics.tech_source_notes_held (note text);
INSERT INTO analytics.tech_source_notes_held SELECT 'fake-held-' || n FROM generate_series(1,9) n;
SQL
pg_dump -Fc --data-only -d postgres > "$file"
deny encrypt
printf 'bad\n' > "$file.sha256"
deny encrypt
(cd "$src"; sha256sum "$name" > "$name.sha256")
# Exercise all three attempts without a real ten-minute wait.
python3 -IB - <<'PY'
import runpy,fcntl,time,contextlib
C=runpy.run_path('/app/scripts/offhost.py')
with (C['BACKUPS']/'.backup.lock').open('rb') as lock, contextlib.ExitStack() as stack:
    fcntl.flock(lock,fcntl.LOCK_EX)
    delays=[]
    def retry(seconds):
        delays.append(seconds)
        if len(delays)==2:
            fcntl.flock(lock,fcntl.LOCK_UN)
    time.sleep=retry
    C['pin_v4'](stack)
    assert delays==[300,300]
PY
# Sidecars alone flag an incomplete list, even with no ciphertext to enumerate.
python3 -IB - <<'PY'
import contextlib, io, runpy, signal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
g=runpy.run_path("/app/scripts/offhost.py")["serve"].__globals__
day=g["iso"]().replace("-","").replace(":","")
with TemporaryDirectory() as folder:
    root=g["OUT"]=Path(folder)
    orphan=root/f"libetech-ai-os-{day}.dump.age"
    (root/(orphan.name+".ack.json")).touch()
    (root/"libetech-ai-os-20000101T000000Z.dump.age.sha256").touch()
    (root/(orphan.name+".meta.json.sha256")).touch()
    def check_list(broken):
        out,err=io.StringIO(),io.StringIO()
        with contextlib.redirect_stdout(out),contextlib.redirect_stderr(err):
            try: g["serve"]("list")
            except ValueError:
                assert broken and g["ERROR"]==b"OFFHOST_LIST_INCOMPLETE\n"
            else:
                assert not broken and err.getvalue().startswith("OFFHOST_UTC ")
        assert not out.getvalue()
    check_list(False)
    for suffix in (".sha256",".meta.json"):
        side=root/(orphan.name+suffix)
        side.touch()
        check_list(True)
        assert side.exists()
        side.unlink()

# Exercise the real SIGALRM handler at each cleanup boundary. None of
# these interrupts may turn into a partial cleanup followed by publish.
signal.signal(signal.SIGALRM,g["timeout"])
def interrupt(*args,**kwargs):
    signal.raise_signal(signal.SIGALRM)
for part in (".offhost-stale","libetech-ai-os-20000101T000000Z.dump.age.sha256",None):
    with TemporaryDirectory() as folder:
        root=g["OUT"]=Path(folder)
        if part: (root/part).touch()
        published=[]
        hooks={"opened" if part else "prune":interrupt,"publish":lambda _: published.append(True)}
        with patch.dict(g,hooks):
            try: g["encrypt"]({})
            except TimeoutError: assert g["ERROR"]==b"OFFHOST_TIMEOUT\n"
            else: raise AssertionError("alarm swallowed")
            assert not published and (not part or (root/part).exists())
with TemporaryDirectory() as folder:
    root=g["OUT"]=Path(folder)
    part=root/"libetech-ai-os-20000101T000000Z.dump.age"
    part.touch()
    with patch.object(Path,"lstat",interrupt), patch.dict(g,{"publish":lambda _: published.append(True)}):
        try: g["encrypt"]({})
        except TimeoutError: assert g["ERROR"]==b"OFFHOST_TIMEOUT\n"
        else: raise AssertionError("alarm swallowed by existence check")
    assert not published and part.exists()
PY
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
touch "$out/libetech-ai-os-20010101T000000Z.dump.age.sha256" "$out/.offhost-stale"
touch "$out/libetech-ai-os-20010102T000000Z.dump.age"
mkdir "$out/.offhost-broken"
# V4 must actually complete during off-host streaming, even with an undrainable orphan.
LIBETECH_BACKUP_DIR="$src" LIBETECH_BACKUP_PREFIX=lab PGDATABASE=postgres python3 -IB - <<'PY'
import runpy,subprocess,sys,io,contextlib
C=runpy.run_path('/app/scripts/offhost.py')
def concurrent(stream,limit,sink=None):
    if sink:
        first=stream.read(64)
        assert first.startswith(b"PGDMP")
        subprocess.run(['bash','/app/scripts/backup-db.sh'],check=True,stdout=subprocess.DEVNULL)
        stream.seek(0)
    return C['stream_hash'](stream,limit,sink)
C['main'].__globals__['stream_hash']=concurrent
sys.argv=['offhost','encrypt']
with contextlib.redirect_stderr(io.StringIO()) as log:
    C['main']()
assert 'OFFHOST_PRUNE_INCOMPLETE' in log.getvalue()
PY
test -f "$(find "$src" -name 'lab-*.dump' -print -quit)"
rmdir "$out/.offhost-broken"
test ! -e "$out/.offhost-stale"
test ! -e "$out/libetech-ai-os-20010101T000000Z.dump.age.sha256"
test ! -e "$out/libetech-ai-os-20010102T000000Z.dump.age"
pg_ctl -D /tmp/cluster -m fast -w stop >/dev/null
cipher="$name.age"
target="$out/$cipher"
test "$(stat -c %a "$target")" = 600
test "$(stat -c %a "$target.sha256")" = 600
test "$(stat -c %a "$out")" = 700
hash=$(sha "$target")
encrypt
test "$(serve list 2>/tmp/time.err)" = "$cipher $(stat -c %s "$target") $hash"
grep -Eq '^OFFHOST_UTC [0-9]{10}$' /tmp/time.err
test "$(wc -l </tmp/time.err)" = 1
# Simulate a crash after the ciphertext rename, before the metadata rename.
unfinished="$out/$(basename "$cipher" .dump.age)-01.dump.age"
cp "$target" "$unfinished"
cp "$target.sha256" "$unfinished.sha256"
for state in missing malformed wrong-type; do
  case "$state" in
    malformed) printf '{' > "$unfinished.meta.json" ;;
    wrong-type) printf '{"sha256":false}' > "$unfinished.meta.json" ;;
  esac
  serve list >/tmp/list.out 2>/tmp/list.err
  test "$(cat /tmp/list.out)" = "$cipher $(stat -c %s "$target") $hash"
  grep -qx OFFHOST_LIST_INCOMPLETE /tmp/list.err
  deny serve "get $(basename "$unfinished")"
done
unlink "$unfinished.meta.json"
unlink "$unfinished.sha256"
unlink "$unfinished"
for suffix in .sha256 .meta.json; do
  touch "$unfinished$suffix"
  serve list >/tmp/list.out 2>/tmp/list.err
  test "$(cat /tmp/list.out)" = "$cipher $(stat -c %s "$target") $hash"
  grep -qx OFFHOST_LIST_INCOMPLETE /tmp/list.err
  unlink "$unfinished$suffix"
done
# Keep stdout blocked on a real pipe. The publisher/other SSH calls still acquire OUT.
python3 -IB - "$out" "$cipher" <<'PY'
import os,sys,fcntl,subprocess,signal
p=subprocess.Popen(['bash','/app/scripts/offhost-serve.sh'],env=dict(os.environ,SSH_ORIGINAL_COMMAND='get '+sys.argv[2]),
                   stdout=subprocess.PIPE,stderr=subprocess.PIPE)
try:
    assert p.stdout.read(1)==b'a' and p.poll() is None
    fd=os.open(sys.argv[1],os.O_DIRECTORY)
    fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
    os.close(fd)
    p.send_signal(signal.SIGALRM)
    assert p.wait(timeout=5)!=0 and p.stderr.read().strip()==b'OFFHOST_TIMEOUT'
finally:
    if p.poll() is None:p.kill();p.wait()
PY
serve "get $cipher" >/tmp/copy
"$bin/age" -d -i /tmp/lab-id /tmp/copy | cmp - "$file"
(cd "$src"; sha256sum -c --status "$name.sha256")
for cmd in '' 'ls' 'list ' 'list more' 'get ../a' 'get /etc/passwd' "get ../$cipher" "get $cipher " \
  "get  $cipher" "get $cipher.sha256" "get $name" "get $cipher; list" $'list\n' "get libetech-ai-os-20260230T000000Z.dump.age" \
  "ack $cipher $(printf '%064d' 0)" "ack ../$cipher $hash" "ack $cipher BAD" "ack-drill $cipher $hash 81 true" \
  "ack libetech-ai-os-20200101T000000Z.dump.age $hash" "ack-drill $cipher $hash 80 true"; do deny serve "$cmd"; done
cp "$target" /tmp/saved
unlink "$target"
ln -s /tmp/saved "$target"
deny serve list
deny serve "get $cipher"
deny serve "ack $cipher $hash"
unlink "$target"
mv /tmp/saved "$target"
deny serve "get $cipher"
unlink "$target"
encrypt
hash=$(sha "$target")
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
# The service must repair the index without refreshing ACK timestamps or
# losing the damaged bytes. Fixtures use real pinned file metadata.
python3 -IB - <<'PY'
import contextlib, hashlib, io, json, os, runpy, stat
from pathlib import Path
from tempfile import TemporaryDirectory
api=runpy.run_path("/app/scripts/offhost.py")
g=api["serve"].__globals__
with TemporaryDirectory() as folder:
    root=g["OUT"]=Path(folder)
    ptr=root/"offhost-receipt.json"
    day=api["iso"]().replace("-","").replace(":","")
    def add(seq):
        name=f"libetech-ai-os-{day}-{seq:02d}.dump.age"
        data=b"age-encryption.org/v1\n"+bytes([seq])
        digest=hashlib.sha256(data).hexdigest()
        path=root/name
        path.write_bytes(data)
        (root/(name+".sha256")).write_text(f"{digest}  {name}\n")
        api["save"](root/(name+".meta.json"),dict(name=name,bytes=len(data),sha256=digest,identity=api["identity"](path.stat())))
        return name,digest
    def ack(pair,repaired=False):
        out,err=io.StringIO(),io.StringIO()
        with contextlib.redirect_stdout(out),contextlib.redirect_stderr(err):
            api["serve"]("ack %s %s"%pair)
        assert out.getvalue()=="OK\n"
        assert ("OFFHOST_ACK_RECOVERED" in err.getvalue())==repaired
    def file(pair):
        return root/(pair[0]+".ack.json")
    a,b,c=map(add,[1,2,3])
    ack(a)
    first=file(a).read_bytes()
    ptr.write_bytes(b"{damaged")
    ack(b,True)
    last=file(b).read_bytes()
    assert ptr.read_bytes()==last
    # A plausible newer ACK with a mismatched ciphertext cannot win.
    api["save"](file(c),dict(json.loads(last),name=c[0]))
    for broken in [b"null",b"",b'{"name":1}',b'x'*2050,b'{',file(c).read_bytes()]:
        ptr.write_bytes(broken)
        ack(a,True)
        assert ptr.read_bytes()==last
    bad=list(root.glob("invalid-ack-*.bin"))
    assert len(bad)==7 and any(f.read_bytes()==b"{damaged" for f in bad)
    assert all(stat.S_IMODE(f.stat().st_mode)==0o600 for f in bad)
    ptr.unlink()
    ack(a,True)
    ack(b)
    assert ptr.read_bytes()==last and file(a).read_bytes()==first and file(b).read_bytes()==last
    # A fresh ACK must succeed even if the summary links to an older ACK.
    before=api["identity"](file(a).stat())
    fresh=add(4)
    ptr.unlink()
    ptr.symlink_to(file(a))
    ack(fresh,True)
    expected=file(fresh).read_bytes()
    assert not ptr.is_symlink() and ptr.read_bytes()==expected
    assert api["identity"](file(a).stat())==before and file(a).read_bytes()==first
    ack(fresh)
    assert file(fresh).read_bytes()==expected
    # An older retry still restores the newest valid ACK. Keep raw link
    # bytes as private regular files, including dangling and cyclic links.
    links=[os.fsencode(file(a)),b"../missing-\xff",os.fsencode(ptr.name)]
    for link in links[1:]:
        ptr.unlink()
        os.symlink(link,os.fsencode(ptr))
        ack(a,True)
        assert not ptr.is_symlink() and ptr.read_bytes()==expected
    evidence=list(root.glob("invalid-ack-link-*.bin"))
    assert all(stat.S_ISREG(f.lstat().st_mode) and stat.S_IMODE(f.lstat().st_mode)==0o600 for f in evidence)
    assert sorted(f.read_bytes() for f in evidence)==sorted(links)
    # A missing newer ciphertext must stay visible to the observer.
    missing=root/fresh[0]
    hidden=root/"hidden"
    missing.rename(hidden)
    err=io.StringIO()
    with contextlib.redirect_stdout(io.StringIO()),contextlib.redirect_stderr(err):
        api["serve"]("ack %s %s"%a)
    assert err.getvalue()=="OFFHOST_CIPHER_MISSING\n" and ptr.read_bytes()==expected
    hidden.rename(missing)
    # Rename changed ctime. Only the publisher may bind the original bytes again.
    with contextlib.ExitStack() as stack:
        api["verify_existing"](stack,fresh[0])
    # An alarm during an ACK retry cannot be swallowed as "file missing".
    from unittest.mock import patch
    original=Path.lstat
    def alarm(path,*args,**kwargs):
        if path==file(a): api["timeout"]()
        return original(path,*args,**kwargs)
    with patch.object(Path,"lstat",alarm):
        try: ack(a)
        except TimeoutError: pass
        else: raise AssertionError("alarm swallowed")
    assert api["identity"](file(a).stat())==before and file(a).read_bytes()==first
    # A summary hard link must still be refused without altering either entry.
    ptr.unlink()
    os.link(file(a),ptr)
    try: ack(fresh)
    except (ValueError,OSError): pass
    else: raise AssertionError("hard link accepted")
    assert ptr.samefile(file(a)) and file(a).read_bytes()==first
    ptr.unlink()
    ack(fresh,True)
    # No recovery exception for individual ACKs.
    file(fresh).unlink()
    file(fresh).symlink_to(file(a))
    try: ack(fresh)
    except (ValueError,OSError): pass
    else: raise AssertionError("individual ACK link accepted")
    assert file(fresh).is_symlink() and file(a).read_bytes()==first and ptr.read_bytes()==expected
PY
deny serve "ack-drill $cipher $hash 80 true"
deny serve "ack-drill $cipher $hash +81 true"
run_id() { printf '%s-%s' "$(date +%s%6N)" 0123456789abcdef; }
r1=$(run_id)
# Equal name, different exercise digest, legacy message and malformed digest all fail closed.
deny serve "ack-drill $cipher $(printf '%064d' 0) 81 true $r1"
deny serve "ack-drill $cipher 81 true $r1"
deny serve "ack-drill $cipher BAD 0 false $r1"
test ! -e "$out/drill-$r1.json"
test ! -e "$out/offhost-drill.json"
deny serve "ack-drill $cipher $hash 80 true $r1"
test "$(serve "ack-drill $cipher $hash 0 false $r1")" = OK
r2=$(run_id)
test "$(serve "ack-drill $cipher $hash 81 true $r2")" = OK
drill="$out/offhost-drill.json"
cp "$drill" /tmp/original
grep -q "\"drillSha256\":\"$hash\"" "$drill"
deny serve "ack-drill $cipher $(printf '%064d' 0) 81 true $r2"
cmp "$drill" /tmp/original
sleep 1
test "$(serve "ack-drill $cipher $hash 81 true $r2")" = OK
test "$(serve "ack-drill $cipher $hash 0 false $r1")" = OK
deny serve "ack-drill $cipher $hash 0 false $r2"
cmp "$drill" /tmp/original
r3=$(run_id)
test "$(serve "ack-drill $cipher $hash 81 true $r3")" = OK
test "$(stat -c %a "$drill")" = 600
grep -q "$r3" "$drill"
cmp "$drill" "$out/drill-$r3.json"
test "$(find "$out" -name 'drill-*.json' | wc -l)" = 3
old="$out/libetech-ai-os-20010101T000000Z.dump.age"
cp "$target" "$old"
cp "$target.sha256" "$old.sha256"
encrypt
test ! -f "$old"
test ! -f "$old.sha256"
test -f "$target" && test -f "$file"
# An accidental future V4 filename must not censor the valid current pair.
touch "$src/libetech-ai-os-20990101T000000Z.dump"
touch "$target"
deny serve "get $cipher"
encrypt 2>/tmp/repin
grep -qx OFFHOST_V4_TIMESTAMP_SKIPPED /tmp/repin
grep -qx OFFHOST_CIPHER_REVERIFIED /tmp/repin
test "$(serve "get $cipher" | sha256sum | cut -d' ' -f1)" = "$hash"
cp "$target" /tmp/cipher-good
printf x >> "$target"
deny encrypt
cp /tmp/cipher-good "$target"
encrypt 2>/tmp/repin
test "$(sha "$target")" = "$hash"
cp "$receipt" /tmp/ack-good
chmod 0644 "$receipt"
test "$(serve "ack $cipher $hash" 2>/tmp/repair)" = OK
grep -qx OFFHOST_ACK_RECOVERED /tmp/repair
cmp "$receipt" /tmp/ack-good
test "$(stat -c %a "$receipt")" = 600
test "$(stat -c %a "$out"/invalid-ack-*.bin)" = 600
cmp "$out"/invalid-ack-*.bin /tmp/ack-good

printf '{' > "$drill"
test "$(serve "ack-drill $cipher $hash 0 false $r1" 2>/tmp/repair)" = OK
grep -qx OFFHOST_DRILL_RECOVERED /tmp/repair
cmp "$drill" "$out/drill-$r3.json"
test "$(cat "$out"/invalid-drill-*.bin)" = '{'
unlink "$drill"
ln -s /tmp/ack-good "$drill"
r4=$(run_id)
test "$(serve "ack-drill $cipher $hash 0 false $r4")" = OK
test ! -L "$drill"
cmp /tmp/ack-good "$receipt"
cmp "$drill" "$out/drill-$r4.json"
chmod 0644 "$drill"
test "$(serve "ack-drill $cipher $hash 81 true $r3")" = OK
cmp "$drill" "$out/drill-$r4.json"
test "$(stat -c %a "$drill")" = 600
other="${r4%-*}-fedcba9876543210"
deny serve "ack-drill $cipher $hash 81 true $other"
test ! -e "$out/drill-$other.json"
printf 'null' > "$out/drill-$r4.json"
deny serve "ack-drill $cipher $hash 81 true $r3"
grep -q '"passed":false' "$drill"
test "$(cat "$out/drill-$r4.json")" = null
printf 'OFFHOST_SERVER_OK\n'
