"""Synthetic only. Run in the networkless PG16 test container, never against an existing cluster."""
import fcntl
import hashlib
import runpy
import sys
import json
import os
import socket
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
TENANT = "10000000-0000-4000-8000-000000000001"
LOCAL = "20000000-0000-4000-8000-000000000001"
POINTER = "20000000-0000-4000-8000-000000000002"
HELD = "analytics.tech_source_notes_held"
STAMP = "20261201T010203Z"
SCRIPT = ROOT / "scripts/offhost-prepare.sh"
FIXTURE = f"""
INSERT INTO projects(id,tenant_id,name,bu) VALUES
 ('{LOCAL}','{TENANT}','Example A','LBRC'), ('{POINTER}','{TENANT}','Example B','LBRC');
INSERT INTO analytics.tech_source_tasks
 (tenant_id,project_id,source_id,source_row,stt,source_ref,snapshot_hash,fingerprint,title,source_status,source_note)
 SELECT '{TENANT}',CASE WHEN i=10 THEN '{LOCAL}' ELSE '{POINTER}' END::uuid,
 'synthetic',i+1,i::text,'ref:'||i,repeat('a',64),repeat('b',64),'Tech '||i,'open',
 CASE WHEN i=10 THEN 'retain-liberico' ELSE 'private-fixture-'||i END FROM generate_series(1,10) AS i;
-- Exercise the real 029 trigger in the fixture before taking the original archive.
UPDATE projects SET bu='IBS HI' WHERE id='{POINTER}';
INSERT INTO services(id,tenant_id,project_id,name,owner,repository,environment)
 VALUES ('30000000-0000-4000-8000-000000000001','{TENANT}','{LOCAL}','demo','team','fixture','test');
INSERT INTO work_items(id,tenant_id,project_id,service_id,code,title)
 VALUES ('40000000-0000-4000-8000-000000000001','{TENANT}','{LOCAL}',
 '30000000-0000-4000-8000-000000000001','TEST-1','Allowed');
INSERT INTO audit_events(tenant_id,project_id,work_id,actor_id,kind,payload)
 VALUES ('{TENANT}','{LOCAL}','40000000-0000-4000-8000-000000000001',gen_random_uuid(),
 'test','{{"safe":[{{"note":"preserve-json"}}]}}');
SELECT setval('public.meeting_changes_seq_seq',42,true);
"""


def digest(data):
    return hashlib.sha256(data).hexdigest()


def call(*args, **kwargs):
    return subprocess.run(args, check=True, stdout=subprocess.PIPE, **kwargs).stdout


def query(db, text):
    return call("psql", "-XqAtw", "-d", db, "-v", "ON_ERROR_STOP=1", "-c", text).decode().strip()


def independent_review(db):
    # Independent reference: only the explicitly seeded rows may be present. No runtime policy file.
    rows = {"analytics.tech_source_tasks": 10, "public.projects": 6, "public.audit_events": 1,
            "analytics.tech_platform_catalog": 17, "identity.users": 2, "identity.memberships": 5, "identity.events": 4,
            "public.services": 1, "public.work_items": 1}
    tables = query(db, """SELECT schemaname||'.'||tablename FROM pg_tables
        WHERE schemaname NOT IN ('pg_catalog','information_schema') AND tablename<>'schema_migrations'""").splitlines()
    if len(tables) != 81 or HELD not in tables:
        raise ValueError("wrong schema")
    entries = []
    for table in tables:
        values = query(db, f"SELECT to_jsonb(t)::text FROM {table} t").splitlines() if table in rows else []
        if len(values) != rows.get(table, 0):
            raise ValueError("unexpected fixture")
        hashes = "".join(sorted(digest(value.encode()) for value in values))
        entries.append(f"{table}|{len(values)}|{digest(hashes.encode())}")
    entries += ["public.intake_pool_events_seq_seq|1|false", "public.meeting_changes_seq_seq|42|true",
                "public.reminder_config_events_seq_seq|1|false"]
    return digest("\n".join(sorted(entries, key=lambda line: line.split("|")[0])).encode())


class Offhost(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.umask(0o077)
        if os.geteuid() == 0 or any(name != "lo" and int(Path(f"/sys/class/net/{name}/flags").read_text(), 16) & 1
                                    for _, name in socket.if_nameindex()):
            raise RuntimeError("use the isolated test container")
        tmp = tempfile.TemporaryDirectory(dir="/tmp", prefix="fixture-")
        cls.addClassCleanup(tmp.cleanup)
        cls.home = Path(tmp.name)
        cls.input = cls.home / "input"
        cls.keys = cls.home / "keys"
        cls.output = cls.home / "output"
        for path in (cls.keys, cls.input, cls.output):
            path.mkdir(mode=0o700)
        cls.archive = cls.input / f"libetech-ai-os-{STAMP}.dump"
        cls.side = Path(str(cls.archive) + ".sha256")
        cls.lock = cls.input / ".backup.lock"
        cls.lock.touch(mode=0o600)
        cls.key = cls.keys / "offline"
        cls.pub = cls.keys / "recipient"
        for key in (cls.key, cls.keys / "wrong"):
            call("age-keygen", "-o", key, stderr=subprocess.DEVNULL)
        cls.pub.write_bytes(call("age-keygen", "-y", cls.key))
        cls.pin = digest(cls.pub.read_bytes())
        # The worker must ignore these inherited PG settings and use its own private socket.
        os.environ.update(PGHOST=str(cls.home), PGUSER="postgres", PGPORT="5471", PGTZ="UTC",
                          PGOPTIONS="-c client_min_messages=warning")
        data = cls.home / "db"
        call("initdb", "-D", data, "--no-locale", "-E", "UTF8", "-A", "trust", "-U", "postgres")
        call("pg_ctl", "-D", data, "-w", "-l", cls.home / "db.log",
             "-o", f"-F -h '' -k {cls.home} -p 5471", "start")
        cls.addClassCleanup(call, "pg_ctl", "-D", data, "-w", "-m", "immediate", "stop")
        query("postgres", "CREATE DATABASE fixture")
        files = sorted((ROOT / "migrations").glob("[0-9]*.sql"))
        call("psql", "-XqAtw", "-v", "ON_ERROR_STOP=1", "-d", "fixture",
             *[arg for file in files for arg in ("-f", file)])
        query("postgres", "CREATE DATABASE source TEMPLATE fixture")
        query("source", FIXTURE)
        # Reproduce the seeded internal workspace, catalog and a read-only Tech grant.
        query("source", f"""INSERT INTO identity.users(tenant_id,username,name,role,password_hash)
          VALUES ('{TENANT}','chairman','Synthetic A','manager','fixture'),
                 ('{TENANT}','sample','Synthetic B','viewer',NULL)""")
        for migration in ("008_platform_workspace.sql", "011_team_source_catalog.sql"):
            call("psql", "-XqAtw", "-v", "ON_ERROR_STOP=1", "-d", "source",
                 "-f", ROOT / "migrations" / migration)
        query("source", f"""INSERT INTO identity.memberships(tenant_id,user_id,project_id,project_role)
          SELECT u.tenant_id,u.id,p.id,'viewer' FROM identity.users u JOIN projects p ON p.tenant_id=u.tenant_id
          WHERE u.username='sample' AND p.name='IBS HI · Team Tech';
          INSERT INTO analytics.tech_platform_catalog(tenant_id,project_id,source_id,source_url,source_modified_at,name)
          SELECT tenant_id,id,'sample-catalog','https://docs.google.com/spreadsheets/d/FAKE/edit',now(),'Platform '||n
          FROM projects CROSS JOIN generate_series(1,17) n
          WHERE name=CASE WHEN n<=4 THEN 'IBS HI · Team Tech' WHEN n<=9 THEN 'XECA · Team Tech'
                          ELSE 'LBRC · Team Tech' END""")
        cls.review = independent_review("source")
        cls.backup("source")
        cls.original = cls.archive.read_bytes()
        cls.original_side = cls.side.read_bytes()

    @classmethod
    def backup(cls, db, *extra):
        call("pg_dump", "-Fc", "--data-only", "--exclude-table-data=public.schema_migrations",
             "-d", db, "-f", cls.archive, *extra, stderr=subprocess.DEVNULL)
        cls.side.write_text(f"{digest(cls.archive.read_bytes())}  {cls.archive.name}\n")

    def worker(self, error=None, fault=None, **change):
        opts = dict(archive=self.archive, output_dir=self.output, recipient_file=self.pub,
                    snapshot_utc=STAMP, tenant=TENANT, review_sha256=self.review, recipient_sha256=self.pin)
        opts.update(change)
        old = set(self.output.iterdir())
        cmd = [SCRIPT] if not fault else [sys.executable, "-IB", __file__, "--fault", fault]
        p = subprocess.run([*cmd, *[a for k,v in opts.items() for a in ("--" + k.replace("_","-"), v)]],
                           env=dict(os.environ, LIBETECH_OFFHOST_PREPARE="1"), capture_output=True, timeout=180)
        self.assertFalse(list(Path("/tmp").glob("oq72-*")))
        if error:
            self.assertNotEqual(0, p.returncode)
            self.assertEqual(b"", p.stdout)
            self.assertEqual({"ok": False, "stage": error}, json.loads(p.stderr))
            self.assertEqual(old, set(self.output.iterdir()))
            return
        self.assertEqual(0, p.returncode, p.stderr.decode())
        self.assertEqual(b"", p.stderr)
        return json.loads(p.stdout)

    def test_round_trip(self):
        before = (self.archive.stat().st_mtime_ns, self.side.stat().st_mtime_ns)
        receipt = self.worker()
        self.assertTrue(receipt["ok"])
        self.assertEqual((receipt["tables"], receipt["omitted"]), (81,9))
        self.assertEqual(receipt["sourceSha256"], digest(self.original))
        self.assertEqual(self.original, self.archive.read_bytes())
        self.assertEqual(self.original_side, self.side.read_bytes())
        self.assertEqual(before, (self.archive.stat().st_mtime_ns, self.side.stat().st_mtime_ns))
        self.assertEqual("9", query("source", f"SELECT count(*) FROM {HELD}"))
        self.assertEqual(self.review, independent_review("source"))
        ref = receipt["id"]
        self.assertRegex(ref, r"^[0-9a-f]{32}$")
        pair = self.output / ref
        cipher = pair / (ref + ".age")
        side = pair / (ref + ".age.sha256")
        self.assertEqual({cipher,side}, set(pair.iterdir()))
        for f in pair.iterdir():
            self.assertEqual(0o600, f.stat().st_mode & 0o777)
        self.assertEqual(digest(cipher.read_bytes()), receipt["cipherSha256"])
        self.assertEqual(side.read_text(), receipt["cipherSha256"] + "  " + cipher.name + "\n")
        self.assertEqual(receipt["bytes"], cipher.stat().st_size)
        damaged = self.home / "corrupt"
        damaged.write_bytes(cipher.read_bytes()[:-1])
        for identity, archive in [(self.keys/"wrong",cipher),(self.key,damaged)]:
            p = subprocess.run(["age", "-d", "-i", identity, archive], capture_output=True)
            self.assertNotEqual(0, p.returncode)
        plain = self.home / "offline.tar"
        call("age", "-d", "-i", self.key, "-o", plain, cipher)
        exported = self.home / "restored.dump"
        with tarfile.open(plain) as tar:
            self.assertEqual(["manifest.json","liberico.dump"],tar.getnames())
            manifest = json.load(tar.extractfile("manifest.json"))
            exported.write_bytes(tar.extractfile("liberico.dump").read())
        self.assertEqual((manifest["id"], manifest["snapshotUtc"],manifest["tables"]), (ref,STAMP,81))
        self.assertEqual(manifest["sha256"], digest(exported.read_bytes()))
        self.assertEqual(receipt["exportSha256"], manifest["sha256"])
        self.assertEqual(manifest["bytes"], exported.stat().st_size)
        self.assertEqual(manifest["policy"], "liberico-v1")
        self.assertNotIn(receipt["sourceSha256"], json.dumps(manifest))
        self.assertRegex(manifest["policySha256"], r"^[a-f0-9]{64}$")
        assets = sorted((ROOT / "migrations").glob("[0-9]*.sql"))
        assets.extend(ROOT / "deploy" / name for name in ("pre-restore.sql","restore-plan.py","post-restore.sql"))
        expected = "".join(str(f.relative_to(ROOT))+"\0"+digest(f.read_bytes())+"\n" for f in assets)
        self.assertEqual(manifest["restoreSha256"], digest(expected.encode()))
        content = call("pg_restore","-f","-",exported)
        self.assertNotIn(b"private-fixture-",content)
        self.assertIn(b"retain-liberico",content)
        self.assertIn(b"preserve-json",content)
        self.assertEqual(81, len(re.findall(rb"^COPY ", content, re.M)))
        query("postgres","CREATE DATABASE finalcheck TEMPLATE fixture")
        call("psql","-Xqw","-v","ON_ERROR_STOP=1","-d","finalcheck","-f",ROOT/"deploy/pre-restore.sql")
        call("pg_restore","--data-only","--no-owner","--exit-on-error","--disable-triggers",
             "--single-transaction","-d","finalcheck",exported)
        post = call("psql","-XqAtw","-v","ON_ERROR_STOP=1","-d","finalcheck","-c",
                    "SET libetech.archive_kind = 'post-023'","-f",ROOT/"deploy/post-restore.sql")
        self.assertEqual(json.loads(post)["post_restore"], "pass")
        self.assertEqual("0", query("finalcheck",f"SELECT count(*) FROM {HELD}"))
        self.assertEqual("9", query("finalcheck",f"""SELECT count(*) FROM analytics.tech_source_tasks
            WHERE project_id='{POINTER}' AND source_note='' AND source_ref LIKE 'ref:%'"""))
        self.assertEqual("42", query("finalcheck","SELECT last_value FROM public.meeting_changes_seq_seq"))
        self.assertEqual("1", query("finalcheck", "SELECT count(*) FROM projects WHERE bu='LibeTech'"))
        self.assertEqual("manager,viewer", query("finalcheck", """SELECT string_agg(m.project_role,',' ORDER BY m.project_role)
            FROM identity.memberships m JOIN projects p ON (p.id,p.tenant_id)=(m.project_id,m.tenant_id)
            WHERE p.name='IBS HI · Team Tech' AND cardinality(m.report_permissions)=0"""))
        self.assertEqual("4", query("finalcheck", """SELECT count(*) FROM analytics.tech_platform_catalog c
            JOIN projects p ON (p.id,p.tenant_id)=(c.project_id,c.tenant_id) WHERE p.bu='IBS HI'"""))
        self.assertEqual(self.review, independent_review("finalcheck"))
        print("PG16+age PASS tables=81 sequences=3 held=9->0 pointers=9 source=unchanged projection=equal",flush=True)

    def test_guard_default_and_send(self):
        for flags in ({}, {"LIBETECH_OFFHOST_PREPARE":"1","LIBETECH_OFFHOST_SEND":"1"}):
            p = subprocess.run([SCRIPT], env=flags, capture_output=True)
            self.assertNotEqual(p.returncode,0)
            self.assertEqual(json.loads(p.stderr),{"ok":False,"stage":"disabled"})

    def test_receivers(self):
        self.worker("inputs", recipient_sha256="0"*64)
        for data in (self.pub.read_bytes() * 2, b"# extra\n" + self.pub.read_bytes()):
            extra = self.keys / "extra"
            extra.write_bytes(data)
            self.worker("inputs",recipient_file=extra,recipient_sha256=digest(data))
        invalid = self.keys / "invalid"
        invalid.write_bytes(b"age1" + b"q"*58 + b"\n")
        self.worker("encryption",recipient_file=invalid,recipient_sha256=digest(invalid.read_bytes()))

    def test_files_and_lock(self):
        self.worker("inputs",snapshot_utc="20261201T010204Z")
        with self.lock.open("rb") as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            self.worker("inputs")
        with tempfile.TemporaryDirectory(dir=self.home) as unsafe:
            directory = Path(unsafe)
            source = directory / self.archive.name
            side = directory / self.side.name
            (directory / self.lock.name).touch()
            source.symlink_to(self.archive)
            side.write_bytes(self.original_side)
            self.worker("inputs",archive=source)
            source.unlink()
            source.write_bytes(self.original)
            side.chmod(0o644)
            self.worker("inputs",archive=source)
            side.chmod(0o600)
            side.write_bytes(b"0"*64+self.original_side[64:])
            self.worker("inputs",archive=source)
            side.write_bytes(self.original_side.replace(b".dump",b"-01.dump"))
            self.worker("inputs",archive=source)
            side.write_bytes(self.original_side)
            extra = directory / "extra"
            os.link(source,extra)
            self.worker("inputs",archive=source)
            extra.unlink()
            alias = directory / "link"
            alias.symlink_to(directory)
            self.worker("inputs",archive=alias/self.archive.name)
            # Simulate a same-size replacement after open. Both content and pathname must remain pinned.
            pinned = runpy.run_path(str(SCRIPT.with_suffix(".py")))["pinned"]
            with self.assertRaises(ValueError):
                with pinned(source,len(self.original)) as fd:
                    extra.write_bytes(self.original)
                    extra.replace(source)
                    self.assertEqual(fd.read(),self.original)

    def test_changed_after_restore(self):
        for fault in ("empty", "missing", "same_size", "wrong_dump", "replace_identical"):
            with self.subTest(fault=fault):
                self.worker("encryption", fault=fault)

    def test_tenant_and_content(self):
        self.worker("scope",tenant="10000000-0000-4000-8000-000000000002")
        self.worker("review",review_sha256="1"*64)
        cases = [
            ("nested", """INSERT INTO audit_events(tenant_id,project_id,work_id,actor_id,kind,payload) SELECT tenant_id,project_id,work_id,actor_id,kind,'{"layer":[{"text":"see private-fixture-7 here"}]}'::jsonb FROM audit_events""","scope"),
            ("unreviewed", """INSERT INTO audit_events(tenant_id,project_id,work_id,actor_id,kind,payload) SELECT tenant_id,project_id,work_id,actor_id,kind,'{"layer":[{"text":"other unclassified note"}]}'::jsonb FROM audit_events""","review"),
            ("false_internal", f"UPDATE projects SET bu='LibeTech' WHERE id='{LOCAL}'", "scope"),
            ("extra_permission", """UPDATE identity.memberships SET report_permissions=ARRAY['quality_review']
                WHERE project_role='viewer'""", "scope"),
            ("other_role", "UPDATE identity.memberships SET project_role='engineer' WHERE project_role='viewer'", "scope"),
            ("null_role", "UPDATE identity.memberships SET project_role=NULL WHERE project_role='viewer'", "scope"),
            ("internal_mapping", """INSERT INTO project_domain_mappings
                (tenant_id,project_id,domain_code,confirmed_by,source,mapping_version)
                SELECT tenant_id,id,'IBS_HI',gen_random_uuid(),'fixture',1 FROM projects WHERE bu='LibeTech'""","scope"),
            ("catalog_url", """UPDATE analytics.tech_platform_catalog
                SET source_url='https://example.invalid/file' WHERE name='Platform 1'""","scope"),
            ("catalog_change", """UPDATE analytics.tech_platform_catalog
                SET name='Different asset' WHERE name='Platform 1'""","review"),
            ("catalog_text", """UPDATE analytics.tech_platform_catalog
                SET name='private-fixture-4' WHERE name='Platform 1'""","scope"),
            ("nonmetadata", f"""INSERT INTO public.services(tenant_id,project_id,name,owner,repository,environment)
                VALUES ('{TENANT}','{POINTER}','private','demo','demo','test')""","scope"),
            ("unknownbu", f"UPDATE projects SET bu='unknown' WHERE id='{LOCAL}'","scope"),
            ("mixed", """INSERT INTO projects(tenant_id,name,bu) VALUES(gen_random_uuid(),'extra','LBRC')""","scope"),
            ("sequence", "SELECT setval('public.meeting_changes_seq_seq',43,true)","review"),
            ("missing", "", "source-restore"),
            ("extra", "CREATE TABLE stray(id integer)", "source-restore")
        ]
        for name, change, error in cases:
            with self.subTest(name=name):
                query("postgres", f"CREATE DATABASE case_{name} TEMPLATE source")
                if change:
                    query("case_" + name, change)
                with tempfile.TemporaryDirectory(dir=self.home) as temp:
                    path = Path(temp) / self.archive.name
                    (path.parent / ".backup.lock").touch()
                    extra = ["--exclude-table-data=analytics.tech_source_notes_held"] if name in ("missing","extra") else []
                    call("pg_dump","-Fc","--data-only","--exclude-table-data=public.schema_migrations",
                         "-d","case_"+name,"-f",path,*extra,stderr=subprocess.DEVNULL)
                    Path(str(path)+".sha256").write_text(f"{digest(path.read_bytes())}  {path.name}\n")
                    self.worker(error,archive=path)
        self.assertEqual(self.archive.read_bytes(),self.original)
        self.assertEqual(self.side.read_bytes(),self.original_side)


def simulate_fault(kind):
    # Only the test driver has this seam. The worker has no environment toggle for faults.
    mod = runpy.run_path(str(SCRIPT.with_suffix(".py")))
    original = mod["prepare"]

    def change(work, source, policy, args):
        path, checked = original(work, source, policy, args)
        if kind == "empty":
            path.write_bytes(b"")
        elif kind == "missing":
            path.unlink()
        elif kind == "wrong_dump":
            path.write_bytes(source.read_bytes())
        elif kind == "same_size":
            with path.open("r+b") as f:
                f.write(b"ERROR")
        elif kind == "replace_identical":
            replacement = work / "duplicate"
            replacement.write_bytes(path.read_bytes())
            replacement.replace(path)
        else:
            raise ValueError("unknown fixture")
        return path, checked

    main = mod["main"]
    main.__globals__["prepare"] = change
    sys.argv = sys.argv[2:]
    try:
        main()
    except Exception:
        print(json.dumps({"ok":False, "stage":main.__globals__["STAGE"]}), file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__" and sys.argv[1:2] == ["--fault"]:
    simulate_fault(sys.argv[2])
elif __name__ == "__main__":
    unittest.main(verbosity=2)
