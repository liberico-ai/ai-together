"""Local fixtures only. The client copy used by these tests cannot execute SSH."""
import datetime as dt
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
import os, sys, json, hashlib
from pathlib import Path
base=Path(__file__).parent
cmd=sys.argv[-1]
for option in ("StrictHostKeyChecking=yes","IdentitiesOnly=yes","IdentityAgent=none","GlobalKnownHostsFile=/dev/null",
               "BatchMode=yes","ClearAllForwardings=yes","HostKeyAlias=oq72-v4","UserKnownHostsFile="+str(base/"known_hosts")):
    assert option in sys.argv
assert sys.argv[-2]=="lab@invalid.test" and "SSH_AUTH_SOCK" not in os.environ
with (base/"calls").open("a") as calls: print(cmd,file=calls)
mode=(base/"mode").read_text()
if cmd=="list":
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
    if mode=="lost": sys.exit(1)
    print("OK")
elif cmd.startswith("ack-drill "):
    local=json.loads((base/"offhost-drill.json").read_text())
    assert str(local["passed"]).lower()==cmd.split()[-1]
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
        self.name = dt.datetime.now(dt.timezone.utc).strftime("libetech-ai-os-%Y%m%dT%H%M%SZ.dump.age")
        self.data = b"age-encryption.org/v1\ntransport-fixture" + b"x"*512
        self.sha = c.sha(self.data)
        self.target = self.store / self.name / self.name
        self.calls = self.lab / "calls"
        self.calls.touch()
        self.listing = f"{self.name} {len(self.data)} {self.sha}\n"
        (self.lab / "listing").write_text(self.listing)
        (self.lab / "payload").write_bytes(self.data)
        (self.lab / "mode").write_text("normal")
        for file in ("pull_identity", "known_hosts"):
            (self.lab / file).write_text("local-fixture-only")
        (self.lab / "config.json").write_text(json.dumps(dict(enabled=True,host="invalid.test",user="lab",port=22)))
        stub = self.lab / "ssh-stub"
        stub.write_text("#!" + sys.executable + "\n" + STUB)
        stub.chmod(0o700)
        code = MODULE.read_text().replace('SSH = "/usr/bin/ssh"', "SSH = " + repr(str(stub)))
        self.assertNotIn('/usr/bin/ssh',code)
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
            self.assertEqual(p.stderr,b"OFFHOST_FAILED\n")
        return p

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

    def test_recheck_existing(self):
        self.command()
        self.calls.write_text("")
        self.target.write_bytes(b"corruption")
        self.command(ok=False)
        self.assertEqual(self.target.read_bytes(),b"corruption")
        self.assertEqual(self.calls.read_text(),"")  # local integrity gate precedes SSH

    def test_no_links_or_overwrite(self):
        target=self.lab/"payload"
        self.target.parent.symlink_to(self.lab)
        self.command(ok=False)
        self.assertEqual(self.calls.read_text(),"")  # local integrity gate precedes SSH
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
        self.assertEqual(c.instant("libetech-ai-os-20261031T170000Z.dump.age")[0].date(),dt.date(2026,11,1))

    def test_local_retention_only(self):
        def old(day):
            name="libetech-ai-os-200101"+day+"T000000Z.dump.age"
            folder=self.store/name
            folder.mkdir()
            (folder/name).write_bytes(self.data)
            (folder/(name+".sha256")).write_bytes(c.sidecar(name,self.sha))
            return folder
        first,second=old("02"),old("03")
        self.command("retention")
        self.assertFalse(first.exists())
        self.assertTrue(second.exists())
        self.assertEqual(self.calls.read_text(),"")

    def test_failed_drill(self):
        self.command()
        self.command("drill",self.name,"/not-an-identity",ok=False)
        self.assertTrue(self.calls.read_text().endswith("ack-drill "+self.name+" 0 false\n"))
        self.assertFalse(json.loads((self.lab/"offhost-drill.json").read_text())["passed"])

    def test_drill_receipt_written_first(self):
        with mock.patch.object(c,"ROOT",self.lab),mock.patch.object(c,"exercise"),mock.patch.object(c,"request") as reply:
            def record(config,cmd):
                saved=json.loads((self.lab/"offhost-drill.json").read_text())
                self.assertEqual((saved["matchedTables"],saved["passed"]),(81,True))
                self.assertEqual(cmd,"ack-drill "+self.name+" 81 true")
                return b"OK\n"
            reply.side_effect=record
            c.drill({},self.name,Path("placeholder"))

    def test_calendar(self):
        raw=next(MODULE.parent.glob("*.plist")).read_bytes()
        item=plistlib.loads(raw)
        self.assertEqual(item["StartCalendarInterval"],[{"Hour":10,"Minute":n} for n in (0,20,40)])
        self.assertTrue(item["RunAtLoad"])
        self.assertNotIn("drill",str(item))


if __name__=="__main__":
    unittest.main()
