"""Local fixtures only. The client copy used by these tests cannot execute SSH."""
import datetime as dt
import errno
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / "deploy/macos/offhost_mac.py"
SPEC = importlib.util.spec_from_file_location("client", MODULE)
c = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(c)
STUB = r'''
import os, sys, json, hashlib, time
from pathlib import Path
base=Path(__file__).parent
cmd=sys.argv[-1]
for option in ("StrictHostKeyChecking=yes","IdentitiesOnly=yes","IdentityAgent=none","GlobalKnownHostsFile=/dev/null",
               "BatchMode=yes","ClearAllForwardings=yes","HostKeyAlias=oq72-v4","UserKnownHostsFile="+str(base/"known_hosts")):
    assert option in sys.argv
assert sys.argv[-2]=="lab@invalid.test" and "SSH_AUTH_SOCK" not in os.environ
with (base/"calls").open("a") as calls: print(cmd,file=calls)
mode=(base/"mode").read_text()
if mode.startswith("first-"):
    first=(base/"listing").read_text().split()[0]
    mode=mode[6:] if first in cmd.split() else "normal"
if cmd=="list":
    if mode=="offline": sys.exit(1)
    if mode=="clock-malformed": print("OFFHOST_UTC tomorrow",file=sys.stderr)
    if mode not in ("clock-missing","clock-malformed"):
        skew={"clock-before":-75*86400,"clock-ahead":86400}.get(mode,0)
        print("OFFHOST_UTC",int(time.time())+skew,file=sys.stderr)
    if mode=="clock-repeat": print("OFFHOST_UTC",int(time.time()),file=sys.stderr)
    if mode=="noise": print("OFFHOST_ACK_RECOVERED",file=sys.stderr)
    if mode=="partial": print("OFFHOST_LIST_INCOMPLETE",file=sys.stderr)
    sys.stdout.buffer.write((base/"listing").read_bytes())
elif cmd.startswith("get "):
    raw=(base/"payload").read_bytes()
    if mode=="interrupt": sys.exit(1)
    if mode=="corrupt": raw=raw[:-1]+b"X"
    if mode=="excess": raw+=b"x"*1024
    sys.stdout.buffer.write(raw)
elif cmd.startswith("ack "):
    _,name,sha=cmd.split()
    target=base/"archives"/name
    assert (target/name).read_bytes()==(base/"payload").read_bytes()
    assert (target/(name+".sha256")).read_text()==sha+"  "+name+"\n"
    assert hashlib.sha256((target/name).read_bytes()).hexdigest()==sha
    if mode in ("recover","noise","bad-reply","bad-status"):
        print("private-fixture\nOFFHOST_LIST_INCOMPLETE\nOFFHOST_ACK_RECOVERED_extra",file=sys.stderr)
        if mode!="noise": print("OFFHOST_ACK_RECOVERED\nOFFHOST_ACK_RECOVERED",file=sys.stderr)
        if mode=="bad-status": print("OK"); sys.exit(1)
        if mode=="bad-reply": print("BAD"); sys.exit(0)
    if mode=="long":
        for _ in range(300): sys.stderr.buffer.write(b"x"*4096)
        sys.stderr.buffer.write(b"OFFHOST_ACK_RECOVERED\nOFFHOST_ACK_")
        sys.stderr.buffer.flush()
        sys.stderr.buffer.write(b"RECOVERED\n")
    if mode=="partial-marker":
        sys.stderr.buffer.write(b"OFFHOST_ACK_RECOVERED\rCONTINUED\nOFFHOST_ACK_RECOVERED")
    if mode=="long-fake":
        sys.stderr.buffer.write(b"abc"+b"x"*16381+b"OFFHOST_ACK_RECOVERED\n")
    if mode=="lost": sys.exit(1)
    print("OK")
elif cmd.startswith("ack-drill "):
    local=json.loads((base/"offhost-drill.json").read_text())
    assert cmd.split()[2]==local["sha256"] and len(cmd.split())==6
    assert str(local["passed"]).lower()==cmd.split()[-2] and local["runId"]==cmd.split()[-1]
    print("OK")
else: sys.exit(2)
'''


class Pull(unittest.TestCase):
    def setUp(self):
        os.umask(0o077)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = Path(temp.name).resolve()
        self.lab = home / ".libetech-pull"
        self.lab.mkdir()
        self.store = self.lab / "archives"
        self.store.mkdir()
        self.env = {"HOME": str(home), "PATH": "/usr/bin:/bin", "SSH_AUTH_SOCK":"not-real"}
        self.name = dt.datetime.now(dt.timezone.utc).strftime("libetech-ai-os-%Y%m%dT%H%M%SZ.dump")
        self.data = b"PGDMPtransport-fixture" + b"x"*512
        self.sha = hashlib.sha256(self.data).hexdigest()
        self.target = self.store / self.name / self.name
        self.calls = self.lab / "calls"
        self.calls.touch()
        self.listing = f"{self.name} {len(self.data)} {self.sha}\n"
        (self.lab / "listing").write_text(self.listing)
        (self.lab / "payload").write_bytes(self.data)
        (self.lab / "mode").write_text("normal")
        for file in ("pull_identity", "known_hosts"):
            (self.lab / file).write_text("local-fixture-only")
        (self.lab / "config.json").write_text(json.dumps(dict(enabled=True,host="invalid.test",user="lab",port=22,minFreeBytes=1,
            localOnlyStore=f"{self.store}:{self.store.stat().st_ino}")))
        shutil.copy(c.POLICY,home/"offhost-policy.json")
        stub = self.lab / "ssh-stub"
        stub.write_text("#!" + sys.executable + "\n" + STUB)
        stub.chmod(0o700)
        code = MODULE.read_text().replace('SSH = "/usr/bin/ssh"', "SSH = " + repr(str(stub)))
        self.assertNotIn('/usr/bin/ssh',code)
        # Synthetic copy only. No device query or real SSH is allowed here.
        code = code.replace('Path("/System/Volumes/Data")', 'ROOT').replace(
            '["/usr/bin/fdesetup", "status"]', '["/bin/echo", "FileVault is On."]')
        self.assertNotIn('/usr/bin/fdesetup',code)
        tm=self.lab/"tm-stub"
        tm.write_text("""#!/bin/sh
test "$1" = isexcluded || exit 4
case "$2" in
  "$HOME/.libetech-pull"|"$HOME/.libetech-pull/archives"|"$HOME/.libetech-pull/archives/.quarantine-"*) ;;
  *) exit 5 ;;
esac
printf '[Excluded]    %s\\n' "$2"
""")
        tm.chmod(0o700)
        code=code.replace('"/usr/bin/tmutil"',repr(str(tm)))
        self.assertNotIn('/usr/bin/tmutil',code)
        (self.lab / MODULE.name).write_text(code)
        for f in MODULE.parent.glob("offhost-*.sh"):
            shutil.copy(f,self.lab)

    def command(self, role="pull", *args, ok=True):
        p = subprocess.run(["/bin/bash",self.lab/("offhost-"+role+".sh"),*args],env=self.env,
                           capture_output=True,timeout=20)
        if ok:
            self.assertEqual(p.returncode,0,p.stderr)
        else:
            self.assertNotEqual(p.returncode,0)
            self.assertRegex(p.stderr,rb"^OFFHOST_[A-Z0-9_]+\n$")
        return p

    def test_wake_before_network(self):
        lost=subprocess.CalledProcessError(255,["test"])
        with mock.patch.object(c,"STORE",self.store),mock.patch.object(c.time,"sleep") as delay,\
                mock.patch.object(c,"request",side_effect=[lost,lost,b""]):
            self.assertEqual(c.pull(dict(minFreeBytes=1),dt.datetime.now(c.ICT)),0)
            self.assertEqual(delay.call_args_list,[mock.call(30),mock.call(30)])

    def test_once_and_retry(self):
        (self.lab/"mode").write_text("lost")
        self.command(ok=False)
        inode=self.target.stat().st_ino
        (self.lab/"mode").write_text("normal")
        self.command()
        self.assertEqual(self.target.stat().st_ino,inode)
        self.assertEqual(self.calls.read_text().splitlines(),["list","get "+self.name,
            "ack "+self.name+" "+self.sha,"list","ack "+self.name+" "+self.sha])
        self.assertEqual(self.target.stat().st_mode & 0o777,0o600)
        self.assertEqual(self.target.parent.stat().st_mode & 0o777,0o700)

    def test_partial_and_corruption(self):
        for mode in ("interrupt","corrupt","excess"):
            (self.lab/"mode").write_text(mode)
            self.command(ok=False)
            self.assertEqual(list(self.store.iterdir()),[])
        self.assertNotIn("ack ",self.calls.read_text())

    def two_entries(self,mode,stage):
        older=(dt.datetime.now(dt.timezone.utc)-dt.timedelta(hours=12)).strftime("libetech-ai-os-%Y%m%dT%H%M%SZ.dump")
        (self.lab/"listing").write_text(self.listing.replace(self.name,older)+self.listing)
        (self.lab/"mode").write_text("first-"+mode)
        p=self.command(ok=False)
        self.assertEqual(p.stderr,("OFFHOST_"+stage+"\n").encode())
        self.assertNotIn(b"PULL_OK",p.stdout)
        self.assertEqual(self.target.read_bytes(),self.data)
        calls=self.calls.read_text().splitlines()
        self.assertEqual(calls[-1],"ack "+self.name+" "+self.sha)
        self.assertIn("get "+older,calls)
        self.assertEqual("ack "+older+" "+self.sha in calls,mode=="lost")
        self.assertFalse(list(self.store.glob(".incoming-*")))

    def test_get_failure_continues(self):
        self.two_entries("interrupt","GET")

    def test_checksum_failure_continues_without_bad_ack(self):
        self.two_entries("corrupt","CHECKSUM")

    def test_ack_failure_continues(self):
        self.two_entries("lost","ACK")

    def test_recovered_ack_only_forwards_fixed_warning(self):
        for mode,expected in [("recover",b"OFFHOST_ACK_RECOVERED\n"),("noise",b"")]:
            (self.lab/"mode").write_text(mode)
            p=self.command()
            self.assertEqual(p.stdout,b"PULL_OK 1\n")
            self.assertEqual(p.stderr,expected)
            self.assertEqual(self.target.read_bytes(),self.data)

    def test_exact_lf_marker_and_bounded_banner(self):
        for mode,expected in [("partial-marker",b""),("long-fake",b""),("long",b"OFFHOST_ACK_RECOVERED\n")]:
            with self.subTest(mode=mode):
                (self.lab/"mode").write_text(mode)
                p=self.command()
                self.assertEqual(p.stdout,b"PULL_OK 1\n")
                self.assertEqual(p.stderr,expected)
                self.assertEqual(self.target.read_bytes(),self.data)

    def test_quarantined_dump_is_not_overwritten_by_retry(self):
        self.command()
        self.target.write_bytes(b"bad")
        self.command(ok=False)
        isolated=self.store/(".quarantine-"+self.name)/self.name
        before=isolated.stat()
        self.assertEqual(self.command().stdout,b"PULL_OK 1\n")
        self.assertEqual(self.target.read_bytes(),self.data)
        self.assertEqual(isolated.read_bytes(),b"bad")
        self.assertEqual(isolated.stat().st_ino,before.st_ino)
        self.assertEqual(self.calls.read_text().count("get "),2)

    def test_second_corruption_preserves_both_copies_and_retention_progress(self):
        self.command()
        self.target.write_bytes(b"first")
        self.command(ok=False)
        first=self.store/(".quarantine-"+self.name)/self.name
        before=first.stat()
        self.command()
        self.target.write_bytes(b"second")
        old=self.add_copy("libetech-ai-os-20010203T000000Z.dump")
        self.add_copy("libetech-ai-os-20010205T000000Z.dump")
        self.assertEqual(self.command("retention",ok=False).stderr,b"OFFHOST_RETENTION\n")
        self.assertFalse(self.target.exists())
        second,=self.store.glob(".quarantine-"+self.name+"-*")
        self.assertTrue(old.exists())
        self.command("retention")
        self.assertFalse(old.exists())
        self.assertEqual(first.read_bytes(),b"first")
        self.assertEqual(first.stat().st_ino,before.st_ino)
        self.assertEqual((second/self.name).read_bytes(),b"second")
        self.assertEqual(self.command(ok=False).stderr,b"OFFHOST_CAPACITY\n")
        self.assertEqual(self.calls.read_text().count("get "),2)

    def test_quarantine_retry_cannot_skip_daily_limit(self):
        self.command()
        self.target.write_bytes(b"bad")
        self.command(ok=False)
        self.add_copy(self.name.replace(".dump","-01.dump"))
        self.calls.write_text("")
        self.assertEqual(self.command(ok=False).stderr,b"OFFHOST_CAPACITY\n")
        self.assertFalse(self.target.exists())
        self.assertNotIn("get ",self.calls.read_text())

    def test_suspend_veto_preserves_saved_transfer(self):
        with mock.patch.object(c,"ROOT",self.lab),mock.patch.object(c,"STORE",self.store), \
                mock.patch.object(c,"require_filevault"), mock.patch.object(c,"require_local_storage"), \
                mock.patch.object(c.time,"monotonic",side_effect=[100,101]), \
                mock.patch.object(c,"retention") as cleanup, \
                mock.patch.object(c,"pull",return_value=1), \
                mock.patch.object(sys,"argv",["fixture","pull"]):
            real=dt.datetime
            start=real.now(c.ICT)
            with mock.patch.object(c.dt,"datetime") as now:
                now.now.side_effect=[start,start+dt.timedelta(hours=2)]
                with self.assertRaises(ValueError): c.main()
            self.assertEqual(c.ERROR,"WAKE_OR_CLOCK")
            cleanup.assert_not_called()

    def test_recovery_marker_cannot_validate_failed_ack(self):
        for mode in ("bad-reply","bad-status"):
            (self.lab/"mode").write_text(mode)
            p=self.command(ok=False)
            self.assertEqual(p.stderr,b"OFFHOST_ACK\n")
            self.assertNotIn(b"PULL_OK",p.stdout)

    def test_incomplete_server_list_still_pulls_valid_rows(self):
        (self.lab/"mode").write_text("partial")
        p=self.command(ok=False)
        self.assertEqual(p.stderr,b"OFFHOST_LIST_INCOMPLETE\n")
        self.assertIn("ack "+self.name,self.calls.read_text())
        self.assertEqual(self.target.read_bytes(),self.data)

    def test_daily_limit_does_not_block_other_day(self):
        yesterday=(dt.datetime.now(c.ICT)-dt.timedelta(days=1)).astimezone(dt.timezone.utc)
        base=yesterday.strftime("libetech-ai-os-%Y%m%dT%H%M%SZ")
        for suffix in ("-01","-02"):
            self.add_copy(base+suffix+".dump")
        excess=base+"-03.dump"
        (self.lab/"listing").write_text(self.listing.replace(self.name,excess)+self.listing)
        p=self.command(ok=False)
        self.assertEqual(p.stderr,b"OFFHOST_CAPACITY\n")
        self.assertNotIn(excess,self.calls.read_text())
        self.assertIn("ack "+self.name,self.calls.read_text())

    def test_recheck_existing(self):
        self.command()
        self.calls.write_text("")
        self.target.write_bytes(b"corruption")
        self.command(ok=False)
        self.assertEqual((self.store/(".quarantine-"+self.name)/self.name).read_bytes(),b"corruption")
        self.assertEqual(self.calls.read_text(),"list\n")

    def test_no_links_or_overwrite(self):
        target=self.lab/"payload"
        self.target.parent.symlink_to(self.lab)
        self.command(ok=False)
        self.assertEqual(self.calls.read_text(),"list\n")
        self.assertEqual(target.read_bytes(),self.data)

    def test_reject_list(self):
        for data in ("../"+self.listing,self.listing*2,self.listing.strip(),self.listing+"delete\n",
                     self.listing.replace(self.sha,"bad"),self.listing.replace(" "+str(len(self.data))+" "," 999999999 ")):
            (self.lab/"listing").write_text(data)
            self.command(ok=False)
        self.assertNotIn("get ",self.calls.read_text())
        self.assertFalse(list(self.store.iterdir()))

    def test_count_limits(self):
        now=dt.datetime.now(c.ICT)
        rows="".join(self.listing.replace(".dump",f"-{n:02}.dump") for n in range(1,34))
        with self.assertRaises(ValueError): c.listing(rows.encode(),now)
        with self.assertRaises(ValueError): c.listing(b"x"*8193,now)

    def test_disabled_and_missing_pins(self):
        pin=self.lab/"known_hosts"
        pin.unlink()
        self.command(ok=False)
        pin.write_text("placeholder")
        (self.lab/"config.json").write_text('{"enabled":false}')
        self.command(ok=False)
        self.assertFalse(self.calls.read_text())

    def test_retention_boundaries(self):
        today=dt.date(2026,12,20)
        self.assertTrue(c.protected(dt.date(2026,11,1),dt.date(2026,12,27)))
        for age,keep in [(29,True),(30,False),(49,True),(56,False)]:
            self.assertEqual(c.protected(today-dt.timedelta(days=age),today),keep)
        self.assertTrue(c.protected(dt.date(2026,1,1),today))
        self.assertFalse(c.protected(dt.date(2025,12,1),today))
        self.assertEqual(c.instant("libetech-ai-os-20261031T170000Z.dump")[0].date(),dt.date(2026,11,1))

    def test_local_retention_only(self):
        def old(day):
            name="libetech-ai-os-200101"+day+"T000000Z.dump"
            folder=self.store/name
            folder.mkdir()
            (folder/name).write_bytes(self.data)
            (folder/(name+".sha256")).write_bytes(c.sidecar(name,self.sha))
            return folder
        first,second=old("02"),old("03")
        self.command("retention")
        self.assertFalse(first.exists())
        self.assertTrue(second.exists())
        self.assertEqual(self.calls.read_text(),"list\n")

    def test_failed_drill(self):
        self.command()
        self.command("drill",self.name,ok=False)
        self.assertIn("ack-drill "+self.name+" "+self.sha+" 0 false ",self.calls.read_text())
        self.assertFalse(json.loads((self.lab/"offhost-drill.json").read_text())["passed"])

    def test_drill_receipt_written_first(self):
        self.command()
        with mock.patch.object(c,"ROOT",self.lab),mock.patch.object(c,"STORE",self.store),mock.patch.object(c,"exercise"),mock.patch.object(c,"request") as reply:
            def record(config,cmd):
                saved=json.loads((self.lab/"offhost-drill.json").read_text())
                self.assertEqual((saved["matchedTables"],saved["passed"]),(81,True))
                self.assertEqual(cmd,"ack-drill "+self.name+" "+self.sha+" 81 true "+saved["runId"])
                return b"OK\n"
            reply.side_effect=record
            c.drill({},self.name)

    def test_calendar(self):
        raw=next(MODULE.parent.glob("*.plist")).read_bytes()
        item=plistlib.loads(raw)
        self.assertEqual(item["StartCalendarInterval"],[{"Hour":10,"Minute":n} for n in (0,20,40)])
        self.assertIn("StandardOutPath",item)
        self.assertIn("StandardErrorPath",item)
        self.assertTrue(item["RunAtLoad"])
        self.assertNotIn("drill",str(item))



    def add_copy(self,name):
        dest=self.store/name
        dest.mkdir()
        (dest/name).write_bytes(self.data)
        (dest/(name+".sha256")).write_bytes(c.sidecar(name,self.sha))
        return dest

    def test_only_absent_drills_directory_yields_empty_set(self):
        directory=self.lab/"drills"
        real_stat=Path.lstat
        def fail_stat(path):
            if path==directory: raise OSError(errno.EIO,"unavailable")
            return real_stat(path)
        with mock.patch.object(c,"ROOT",self.lab):
            self.assertEqual(c.verified_monthlies({}),set())
            with mock.patch.object(Path,"lstat",fail_stat),self.assertRaises(OSError):
                c.verified_monthlies({})

    def test_unreadable_drills_abort_all_moves_even_after_one_receipt(self):
        old=self.add_copy("libetech-ai-os-20010101T000000Z.dump")
        expired=self.add_copy("libetech-ai-os-20010102T000000Z.dump")
        self.add_copy(self.name)
        today=dt.datetime.now(c.ICT).date()
        directory=self.lab/"drills"
        real_scan=os.scandir
        def partial():
            with real_scan(directory) as entries:
                yield min(entries,key=lambda entry:entry.name)
            raise OSError(errno.EIO,"incomplete")
        with mock.patch.object(c,"ROOT",self.lab),mock.patch.object(c,"STORE",self.store), \
                mock.patch.object(c,"checked_day",return_value=today):
            c.record_drill(old.name,self.sha,False)
            c.record_drill(old.name,self.sha,True)
            self.assertEqual(c.verified_monthlies({old.name:self.sha}),{old.name})
            for error in [PermissionError(errno.EACCES,"denied"),OSError(errno.EIO,"unavailable"),None]:
                def scan(path):
                    if Path(path)!=directory: return real_scan(path)
                    if error: raise error
                    return mock.MagicMock(__enter__=mock.Mock(return_value=partial()))
                with self.subTest(error=error),mock.patch.object(os,"scandir",side_effect=scan), \
                        mock.patch.object(c,"exclusive_move") as move, mock.patch.object(c.shutil,"rmtree") as delete:
                    with self.assertRaises(OSError):
                        c.retention(today,{})
                    move.assert_not_called()
                    delete.assert_not_called()
                    self.assertTrue(old.exists() and expired.exists())

    def test_monthly_proof_outlives_failed_retry_and_unverified_newer_copy(self):
        self.command()
        a=self.add_copy("libetech-ai-os-20010101T000000Z.dump")
        b=self.add_copy("libetech-ai-os-20010201T000000Z.dump")
        with mock.patch.object(c,"ROOT",self.lab):
            c.record_drill(a.name,self.sha,True)
            c.record_drill(a.name,self.sha,False)
            self.command("retention")
            self.assertTrue(a.exists())
            self.assertFalse(b.exists())  # expired, never verified
            self.add_copy(b.name)
            c.record_drill(b.name,self.sha,True)
            self.command("retention")
            self.assertTrue(b.exists())
            self.assertFalse(a.exists())
            self.assertEqual(len(list((self.lab/"drills").glob("*.json"))),3)

    def test_backlog_progress_and_monthly_protection(self):
        monthly=self.add_copy("libetech-ai-os-20010101T000000Z.dump")
        with mock.patch.object(c,"ROOT",self.lab):
            c.record_drill(monthly.name,self.sha,True)
        expired=[self.add_copy(f"libetech-ai-os-200102{day:02d}T000000Z.dump") for day in range(2,20)]
        for remaining in (10,2,0):
            self.command()
            self.assertTrue(monthly.exists() and self.target.exists())
            self.assertEqual(sum(item.exists() for item in expired),remaining)
            self.assertTrue(all(not d.exists() for d in expired[:len(expired)-remaining]))

    def test_future_copy_stops_even_small_cleanup(self):
        old=self.add_copy("libetech-ai-os-20010203T000000Z.dump")
        self.add_copy("libetech-ai-os-20990101T000000Z.dump")
        self.assertEqual(self.command("retention",ok=False).stderr,b"OFFHOST_CLOCK\n")
        self.assertTrue(old.exists())

    def test_clock_was_wrong_before_start(self):
        # All 12 copies are 0..11 days old on the independent clock.
        local=dt.datetime.now(dt.timezone.utc)
        names=[(local-dt.timedelta(days=75+i)).strftime("libetech-ai-os-%Y%m%dT%H%M%SZ.dump")
               for i in range(12)]
        for name in names:
            self.add_copy(name)
        (self.lab/"listing").write_bytes(b"")
        (self.lab/"mode").write_text("clock-before")
        for role in ("retention","pull"):
            self.assertEqual(self.command(role,ok=False).stderr,b"OFFHOST_CLOCK\n")
            self.assertEqual(sorted(os.listdir(self.store)),sorted(names))
            for name in names:
                self.assertEqual((self.store/name/name).read_bytes(),self.data)

    def test_no_cleanup_without_one_fresh_clock_sample(self):
        self.add_copy(self.name)
        old=self.add_copy("libetech-ai-os-20010203T000000Z.dump")
        for mode in ("clock-missing","clock-malformed","clock-repeat","clock-ahead","offline"):
            (self.lab/"mode").write_text(mode)
            self.assertEqual(self.command("retention",ok=False).stderr,b"OFFHOST_CLOCK\n")
            self.assertTrue(old.exists())
        (self.lab/"mode").write_text("normal")
        self.command("retention")
        self.assertFalse(old.exists())

    def test_batch_oversize_list_resumes_without_recharging_ack(self):
        now=dt.datetime.now(c.ICT).replace(hour=0,minute=0,second=0,microsecond=0)
        names=[(now-dt.timedelta(hours=h)).astimezone(dt.timezone.utc).strftime("libetech-ai-os-%Y%m%dT%H%M%SZ.dump")
               for h in (48,40,24,16,0)]
        size=500*1024**2
        raw="".join(f"{n} {size} {self.sha}\n" for n in names).encode()
        self.assertEqual(len(c.listing(raw,now)),5)
        calls=[]
        def rpc(config,cmd,*args):
            calls.append(cmd)
            if cmd=="list": return raw
            if cmd.startswith("ack "): return b"OK\n"
            self.fail(cmd)
        def save(config,name,n,checksum):
            self.assertEqual((n,checksum),(size,self.sha))
            calls.append("get "+name)
            self.add_copy(name)
            # Sparse fixture. Stand in only for the disk hashing step.
            with (self.store/name/name).open("r+b") as handle: handle.truncate(size)
        with mock.patch.object(c,"STORE",self.store),mock.patch.object(c,"ROOT",self.lab), \
                mock.patch.object(c,"request",side_effect=rpc),mock.patch.object(c,"receive",side_effect=save), \
                mock.patch.object(c,"pair",return_value=self.sha):
            with self.assertRaises(ValueError):
                c.pull(dict(minFreeBytes=1),now)
            self.assertEqual(c.ERROR,"TRANSFER_PENDING")
            self.assertEqual(sum(cmd.startswith("get ") for cmd in calls),4)
            self.assertIn("ack "+names[-1]+" "+self.sha,calls)
            self.assertEqual(c.pull(dict(minFreeBytes=1),now),5)
        self.assertEqual(sorted(cmd[4:] for cmd in calls if cmd.startswith("get ")),sorted(names))
        self.assertEqual(sum(cmd.startswith("ack ") for cmd in calls),9)

    def test_failed_get_counts_toward_transfer_budget(self):
        now=dt.datetime.now(dt.timezone.utc)
        names=[(now-dt.timedelta(hours=12*i)).strftime("libetech-ai-os-%Y%m%dT%H%M%SZ.dump") for i in range(5)]
        raw="".join(f"{n} {c.MAX_BYTES} {self.sha}\n" for n in names).encode()
        def fail(*args):
            c.stage("GET")
            raise OSError()
        with mock.patch.object(c,"STORE",self.store),mock.patch.object(c,"ROOT",self.lab), \
                mock.patch.object(c,"request",return_value=raw),mock.patch.object(c,"receive",side_effect=fail) as recv:
            with self.assertRaises(ValueError): c.pull(dict(minFreeBytes=1),now)
            self.assertEqual(c.ERROR,"GET")
            self.assertEqual(recv.call_count,4)
            self.assertEqual(recv.call_args_list[0].args[1],names[0])
            with self.assertRaises(ValueError): c.pull(dict(minFreeBytes=1),now)
            self.assertIn(names[-1],[call.args[1] for call in recv.call_args_list[4:]])

    def test_clock_jump_stops_cleanup(self):
        old=self.add_copy("libetech-ai-os-20010203T000000Z.dump")
        self.add_copy(self.name)
        with mock.patch.object(c,"ROOT",self.lab),mock.patch.object(c,"STORE",self.store), \
                mock.patch.object(c,"require_filevault"), mock.patch.object(c,"require_local_storage"), \
                mock.patch.object(c.time,"monotonic",side_effect=[10,200]), \
                mock.patch.object(sys,"argv",["fixture","retention"]):
            with self.assertRaises(ValueError):
                c.main()
            self.assertEqual(c.ERROR,"CLOCK")
            self.assertTrue(old.exists())

    def test_retry_rejects_malformed_digest_without_sending(self):
        with mock.patch.object(c,"ROOT",self.lab), mock.patch.object(c,"request") as sent:
            row=c.record_drill(self.name,self.sha,True)
            for value in ["",self.sha.upper(),self.sha+" extra",self.sha+"\n"]:
                with self.assertRaises(ValueError):
                    c.report({},dict(row,sha256=value))
            sent.assert_not_called()

    def test_resume_after_partial_delete_and_partial_download(self):
        for stage in (".incoming-cut",".deleting-cut"):
            path=self.store/stage
            path.mkdir()
            (path/"leftover").write_bytes(self.data)
        self.command()
        self.assertEqual(list(self.store.iterdir()),[self.target.parent])

    def test_retention_rename_precedes_first_unlink(self):
        old=self.add_copy("libetech-ai-os-20010203T000000Z.dump")
        self.add_copy(self.name)
        with mock.patch.object(c,"ROOT",self.lab),mock.patch.object(c,"STORE",self.store),\
                mock.patch.object(c,"checked_day",return_value=dt.datetime.now(c.ICT).date()),mock.patch.object(c.shutil,"rmtree",side_effect=InterruptedError):
            with self.assertRaises(InterruptedError):
                c.retention(dt.datetime.now(c.ICT).date(),{})
        self.assertFalse(old.exists())
        tomb,=self.store.glob(".deleting-*")
        self.assertEqual(len(list(tomb.iterdir())),2)
        self.command()
        self.assertFalse(tomb.exists())

    def test_bad_item_does_not_block_new_arrival(self):
        old=self.add_copy("libetech-ai-os-20020101T000000Z.dump")
        (old/".DS_Store").touch()
        self.command(ok=False)
        self.assertTrue(self.target.exists())
        self.assertIn("ack "+self.name,self.calls.read_text())
        self.assertTrue((self.store/(".quarantine-"+old.name)).exists())
        self.command()

    def test_two_per_ict_date_including_previous_invocations(self):
        for n in range(1,5):
            (self.lab/"listing").write_text(self.listing.replace(".dump",f"-{n:02}.dump"))
            p=self.command(ok=n<=2)
            if n>2:
                self.assertEqual(p.stderr,b"OFFHOST_CAPACITY\n")
        self.assertEqual(self.calls.read_text().count("get "),2)
        self.assertEqual(len(list(self.store.iterdir())),2)

    def test_capacity_is_not_a_delete_trigger(self):
        old=self.add_copy("libetech-ai-os-20010203T000000Z.dump")
        config=self.lab/"config.json"
        settings=json.loads(config.read_text())
        for field,value in (("maxStoreBytes",1),("minFreeBytes",2**60)):
            config.write_text(json.dumps({**settings,field:value}))
            self.assertEqual(self.command(ok=False).stderr,b"OFFHOST_CAPACITY\n")
            self.assertTrue(old.exists())
            self.assertNotIn("get ",self.calls.read_text())

    def test_atomic_no_replace(self):
        a,b=self.lab/"a",self.lab/"b"
        a.mkdir()
        b.mkdir()
        ino=b.stat().st_ino
        with self.assertRaises(OSError):
            c.exclusive_move(a,b)
        self.assertTrue(a.exists())
        self.assertEqual(ino,b.stat().st_ino)

    def test_no_remote_restore(self):
        with mock.patch.object(c, "sandbox") as start:
            for env in ({"DOCKER_HOST":"tcp://invalid.test"},{"DOCKER_CONTEXT":"other"}):
                with mock.patch.dict(os.environ,env),self.assertRaises(ValueError):
                    c.exercise({},self.name,self.sha)
            start.assert_not_called()

    def test_dump_is_original_and_no_key_argument(self):
        self.command()
        self.assertEqual(self.target.read_bytes(), self.data)
        self.assertEqual((self.target.parent/(self.name+".sha256")).read_bytes(),
                         c.sidecar(self.name,self.sha))
        self.command("drill",self.name,"extra",ok=False)
        self.assertNotIn("ack-drill",self.calls.read_text())

    def test_time_machine_requires_exact_positive_status_before_ssh(self):
        for response in ("[Included]    $2", "", "[Excluded] /other", "[Excluded] $2\\n[Included] $2",
                         "unknown", "[Excluded] $2"):
            with self.subTest(response=response):
                status=1 if response=="[Excluded] $2" else 0
                (self.lab/"tm-stub").write_text(f'#!/bin/sh\necho "{response}"\nexit {status}\n')
                self.assertEqual(self.command(ok=False).stderr,b"OFFHOST_TIME_MACHINE\n")
        self.assertFalse(self.calls.read_text())

    def test_check_each_quarantine_and_both_parents_before_use(self):
        folder=self.store/(".quarantine-"+self.name)
        folder.mkdir()
        for name in (self.lab,self.store,folder):
            (self.lab/"tm-stub").write_text(
                '#!/bin/sh\nif [ "$2" = "'+str(name)+'" ]; then echo "[Included] $2"; else echo "[Excluded] $2"; fi\n')
            for role in ("pull","drill","retention"):
                self.assertEqual(self.command(role,ok=False).stderr,b"OFFHOST_TIME_MACHINE\n")
        self.assertFalse(self.calls.read_text())

    def test_unknown_sync_scope_and_moved_store_block_fetch(self):
        file=self.lab/"config.json"
        config=json.loads(file.read_bytes())
        for wrong in (None,True,str(self.store),str(self.store)+":0"):
            file.write_text(json.dumps({**config,"localOnlyStore":wrong}))
            self.assertEqual(self.command(ok=False).stderr,b"OFFHOST_SYNC_SCOPE\n")
        self.assertFalse(self.calls.read_text())

    def test_synced_home_is_denied_even_when_scope_attested(self):
        for path in ("Library/Mobile Documents/com~apple~CloudDocs","Library/CloudStorage/provider",
                     "iCloud Drive","Dropbox (Team)","Google Drive","OneDrive - Team"):
            home=self.lab.parent/path
            root=home/".libetech-pull"
            store=root/"archives"
            store.mkdir(parents=True)
            with self.subTest(path=path),mock.patch.object(c,"ROOT",root),mock.patch.object(c,"STORE",store), \
                    mock.patch.object(Path,"home",return_value=home),mock.patch.object(c,"bounded") as runner:
                with self.assertRaises(ValueError):
                    c.require_local_storage({"localOnlyStore":f"{store}:{store.stat().st_ino}"})
                self.assertEqual(c.ERROR,"SYNC_SCOPE")
                runner.assert_not_called()

    def test_filevault_required_before_fetch(self):
        live = self.lab / MODULE.name
        live.write_text(live.read_text().replace('"/bin/echo", "FileVault is On."',
                                                '"/bin/echo", "FileVault is Off."'))
        for role in ("pull","drill","retention"):
            self.assertEqual(self.command(role,ok=False).stderr,b"OFFHOST_FILEVAULT\n")
        self.assertFalse(self.calls.read_text())

    def test_filevault_unknown_mounted_or_in_transition(self):
        with mock.patch.object(c.Path,"stat") as info, mock.patch.object(c,"bounded") as run:
            info.return_value.st_dev = 1
            run.return_value = b"FileVault is On.\n"
            c.require_filevault()
            run.assert_called_once_with(["/usr/bin/fdesetup","status"],seconds=10,cap=256)
            for status in (b"", b"FileVault is On.\nEncryption in progress\n", b"FileVault is Off.\n"):
                run.return_value = status
                with self.assertRaises(ValueError):
                    c.require_filevault()
            run.return_value = b"FileVault is On.\n"
            info.side_effect = [mock.Mock(st_dev=i) for i in (1,1,2)]
            with self.assertRaises(ValueError):
                c.require_filevault()

    def test_wrong_format_with_matching_hash(self):
        data=b"not a V4 dump"
        (self.lab/"payload").write_bytes(data)
        (self.lab/"listing").write_text(f"{self.name} {len(data)} {hashlib.sha256(data).hexdigest()}\n")
        self.command(ok=False)
        self.assertFalse(self.target.exists())
        self.assertNotIn("ack ",self.calls.read_text())

    def test_foreign_desktop_context(self):
        import socket
        sock=self.lab/"socket"
        with socket.socket(socket.AF_UNIX) as live:
            live.bind(str(sock))
            with mock.patch.dict(os.environ,{},clear=True),mock.patch.object(c.Path,"home",return_value=self.lab),\
                    mock.patch.object(c,"bounded",return_value=b"desktop-linux ssh://remote\n"):
                (self.lab/".docker/run").mkdir(parents=True)
                sock.rename(self.lab/".docker/run/docker.sock")
                with self.assertRaises(ValueError):
                    c.engine()

    def test_reject_large_stdout_and_unconfirmed_cleanup(self):
        with self.assertRaises(ValueError):
            c.bounded([sys.executable,"-c","print('x'*20000)"],cap=128)
        with mock.patch.object(c,"bounded",return_value=b"still-alive\n"):
            with self.assertRaises(RuntimeError):
                c.remove_container(["docker"],"fake")
            self.assertEqual(c.ERROR,"CLEANUP_UNVERIFIED")

    def test_retry_preserves_drill_id(self):
        self.command()
        with mock.patch.object(c,"ROOT",self.lab):
            row=c.record_drill(self.name,self.sha,True)
            for _ in range(2):
                p=subprocess.run([sys.executable,"-IB",self.lab/MODULE.name,"retry",row["runId"]],
                                 env=self.env,capture_output=True,timeout=10)
                self.assertEqual(p.returncode,0,p.stderr)
        lines=self.calls.read_text().splitlines()
        self.assertEqual(lines[-1],lines[-2])
        self.assertTrue(lines[-1].endswith(row["runId"]))


if __name__=="__main__":
    unittest.main()
