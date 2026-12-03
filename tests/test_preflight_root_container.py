"""Root-mode (UID 0 / sudo) Hermes-identity permission tests for deploy/preflight.py.

Runs inside an isolated Linux container (e.g., `python:3.14-slim`, `--network none`)
as UID 0 alongside a non-root Hermes account (default `iptech`, or set via
`PREFLIGHT_TEST_HERMES_USER`). Skipped automatically when executed as a non-root
user on developer workstations.
"""
from __future__ import annotations

import grp
import importlib.util
import json
import os
from pathlib import Path
import pwd
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_preflight import PREFLIGHT, make_bundle, run_preflight, write_fake_psql, write_plugin, write_release_env


def _load_preflight_module(name: str):
    spec = importlib.util.spec_from_file_location(name, PREFLIGHT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _resolve_test_hermes_account() -> tuple[str, int, int] | None:
    name = os.environ.get("PREFLIGHT_TEST_HERMES_USER", "iptech")
    try:
        pw = pwd.getpwnam(name)
    except KeyError:
        return None
    if pw.pw_uid == 0:
        return None
    return pw.pw_name, pw.pw_uid, pw.pw_gid


@unittest.skipUnless(
    os.geteuid() == 0,
    "requires Linux root (UID 0) container to verify privilege drop to non-root Hermes user",
)
class PreflightRootIdentityContainerTests(unittest.TestCase):
    _created_uid0_alias: str | None = None
    _created_extra_group: str | None = None
    _uid0_alias: str | None = None
    _extra_gid: int | None = None

    @classmethod
    def setUpClass(cls):
        if os.geteuid() != 0:
            return
        acct = _resolve_test_hermes_account()
        if acct is None:
            return
        h_user, _h_uid, h_gid = acct

        # Find or create a supplementary non-zero group for the Hermes test account.
        current_gids = [g for g in os.getgrouplist(h_user, h_gid) if g != h_gid and g != 0]
        if current_gids:
            cls._extra_gid = current_gids[0]
        elif shutil.which("groupadd") and shutil.which("usermod"):
            gname = "pfextragrp"
            subprocess.run(["groupadd", gname], check=False, capture_output=True)
            res = subprocess.run(["usermod", "-aG", gname, h_user], check=False, capture_output=True)
            if res.returncode == 0:
                try:
                    cls._extra_gid = grp.getgrnam(gname).gr_gid
                    cls._created_extra_group = gname
                except KeyError:
                    pass

        # Find or create a uid-0 alias account (e.g., toor) for N_uid0 / paired N_97+N_uid0 tests.
        existing_uid0 = [p.pw_name for p in pwd.getpwall() if p.pw_uid == 0 and p.pw_name != "root"]
        if existing_uid0:
            cls._uid0_alias = existing_uid0[0]
        elif shutil.which("useradd"):
            alias = "toor"
            res = subprocess.run(
                ["useradd", "-o", "-u", "0", "-g", "0", "-M", "-N", alias],
                check=False,
                capture_output=True,
            )
            if res.returncode == 0:
                cls._uid0_alias = alias
                cls._created_uid0_alias = alias

    @classmethod
    def tearDownClass(cls):
        if os.geteuid() != 0:
            return
        if cls._created_uid0_alias and shutil.which("userdel"):
            subprocess.run(["userdel", cls._created_uid0_alias], check=False, capture_output=True)
        if cls._created_extra_group:
            acct = _resolve_test_hermes_account()
            if acct and shutil.which("gpasswd"):
                subprocess.run(["gpasswd", "-d", acct[0], cls._created_extra_group], check=False, capture_output=True)
            if shutil.which("groupdel"):
                subprocess.run(["groupdel", cls._created_extra_group], check=False, capture_output=True)

    def setUp(self):
        acct = _resolve_test_hermes_account()
        if acct is None:
            self.skipTest(
                "non-root Hermes test user (default 'iptech' or PREFLIGHT_TEST_HERMES_USER) not found in /etc/passwd"
            )
        self.hermes_user, self.hermes_uid, self.hermes_gid = acct
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        # Ensure non-root Hermes account can traverse self.root while bundle lives in root-only 0700 dir (like install-d1.sh $snap).
        os.chmod(self.root, 0o755)

        self.root_only_snap_parent = self.root / "root-snap-0700"
        self.root_only_snap_parent.mkdir(mode=0o700)
        os.chmod(self.root_only_snap_parent, 0o700)
        self.bundle = self.root_only_snap_parent / "bundle"
        self.manifest = make_bundle(self.bundle)

        self.backup_dir = self.root / "backups"
        self.system_units = self.root / "sys-units"
        self.user_units = self.root / "usr-units"
        self.empty_sys = self.root / "empty-sys"
        self.empty_usr = self.root / "empty-usr"
        for d in (self.backup_dir, self.system_units, self.user_units, self.empty_sys, self.empty_usr):
            d.mkdir(parents=True)
        (self.user_units / "libetech-ai-os.service").write_text("[Service]\nExecStart=/bin/true\n")
        self.release_env = write_release_env(
            self.root_only_snap_parent / "release.env",
            [
                f'LIBETECH_BUILD_DIGEST={self.manifest["treeSha256"]}',
                "LIBETECH_RELEASE_VERSION=0.9.8",
                "LIBETECH_PLUGIN_VERSION=0.3.6",
            ],
            mode=0o600,
        )
        self.fake_psql = write_fake_psql(
            self.root / "fake-psql",
            versions=[f"{i:03d}" for i in range(1, 13)],
        )

    def tearDown(self):
        self.tmp.cleanup()

    def _chown_tree(self, path: Path) -> None:
        os.chown(path, self.hermes_uid, self.hermes_gid)
        for dirpath, dirnames, filenames in os.walk(path):
            os.chown(dirpath, self.hermes_uid, self.hermes_gid)
            for name in dirnames + filenames:
                p = Path(dirpath) / name
                if not p.is_symlink():
                    os.chown(p, self.hermes_uid, self.hermes_gid)

    def _args(self, mode: str, hr: Path, prof: Path, extra: list[str] | None = None) -> tuple[list[str], dict[str, str] | None]:
        if mode == "install":
            args = [
                "--mode", "install",
                "--bundle", str(self.bundle),
                "--expected-digest", self.manifest["treeSha256"],
                "--hermes-root", str(hr),
                "--hermes-profile", str(prof),
                "--hermes-user", self.hermes_user,
                "--backup-dir", str(self.backup_dir),
                "--system-unit-dir", str(self.empty_sys),
                "--user-unit-dir", str(self.empty_usr),
                "--user-unit-owner", self.hermes_user,
            ]
            env = None
        else:
            args = [
                "--mode", "upgrade",
                "--bundle", str(self.bundle),
                "--hermes-root", str(hr),
                "--hermes-profile", str(prof),
                "--hermes-user", self.hermes_user,
                "--release-env", str(self.release_env),
                "--backup-dir", str(self.backup_dir),
                "--system-unit-dir", str(self.system_units),
                "--user-unit-dir", str(self.user_units),
                "--user-unit-owner", self.hermes_user,
                "--expected-web-user", self.hermes_user,
                "--psql-bin", str(self.fake_psql),
            ]
            env = {"PREFLIGHT_DATABASE_URL": "postgresql://ops_user:DB_SECRET_PASS_42@127.0.0.1:5547/libetech_ai_os"}
        if extra:
            args.extend(extra)
        return args, env

    def test_root_clean_fixture_passes_with_root_only_snap_and_reports_dropped_identity(self):
        hr = self.root / "clean-hermes"
        bundled = hr / "hermes-agent/plugins"
        prof = hr / "profiles/libetech"
        u = prof / "plugins"
        write_plugin(bundled / "image_gen/fal", name="fal", version="1.0.0", init_version=None)
        write_plugin(bundled / "video_gen/fal", name="fal", version="1.0.0", init_version=None)
        write_plugin(u / "helper", name="helper", version="1.0.0", init_version="1.0.0")
        self._chown_tree(hr)

        # Install mode running under umask 077 and cwd inside root-only 0700 dir (mirrors install-d1.sh).
        old_umask = os.umask(0o077)
        old_cwd = os.getcwd()
        try:
            os.chdir(self.root_only_snap_parent)
            args, env = self._args("install", hr, prof)
            code, data, out, err = run_preflight(args, env)
        finally:
            os.chdir(old_cwd)
            os.umask(old_umask)
        self.assertEqual(code, 0, f"stdout={out} stderr={err}")
        self.assertTrue(data["ok"])
        ident = data["checks"]["plugins"]["identity"]
        self.assertEqual(ident["process_euid"], 0)
        self.assertEqual(ident["hermes_user"], self.hermes_user)
        self.assertTrue(ident["privilege_dropped"])
        self.assertEqual(ident["worker_uid"], self.hermes_uid)

        # Upgrade mode with root-only 0600 release.env + DB secret env var + relative --plugin-scan-dir.
        write_plugin(u / "libetech-ai-os-bridge", version="0.3.6")
        self._chown_tree(u / "libetech-ai-os-bridge")
        os.chdir(self.root)
        try:
            rel_bundled = os.path.relpath(bundled, self.root)
            rel_user = os.path.relpath(u, self.root)
            args_u, env_u = self._args("upgrade", hr, prof, ["--plugin-scan-dir", rel_bundled, "--plugin-scan-dir", rel_user])
            code_u, data_u, out_u, err_u = run_preflight(args_u, env_u)
        finally:
            os.chdir(old_cwd)
        self.assertEqual(code_u, 0, f"upgrade stdout={out_u} stderr={err_u}")
        self.assertTrue(data_u["ok"])
        self.assertNotIn("DB_SECRET_PASS_42", out_u + "\n" + err_u)
        self.assertTrue(data_u["checks"]["plugins"]["identity"]["privilege_dropped"])

    def test_root_0111_matrix_all_levels_default_and_explicit_fail_red_as_hermes_user(self):
        for mode in ("install", "upgrade"):
            for explicit in (False, True):
                for target_kind in (
                    "bundled-root",
                    "bundled-plugin",
                    "user-root",
                    "user-group",
                    "user-plugin",
                    "user-group-plugin",
                    "root-plugins",
                    "root-plugins-plugin",
                ):
                    with self.subTest(mode=mode, explicit=explicit, target=target_kind):
                        hr = self.root / f"m0111-{mode}-{int(explicit)}-{target_kind}"
                        bundled = hr / "hermes-agent/plugins"
                        prof = hr / "profiles/libetech"
                        u = prof / "plugins"
                        rp = hr / "plugins"
                        write_plugin(bundled / "b-helper", name="b-helper", version="1.0", init_version=None)
                        write_plugin(u / "u-helper", name="u-helper", version="1.0", init_version=None)
                        write_plugin(u / "grp/g-helper", name="g-helper", version="1.0", init_version=None)
                        write_plugin(rp / "r-helper", name="r-helper", version="1.0", init_version=None)
                        if mode == "upgrade":
                            write_plugin(u / "libetech-ai-os-bridge", version="0.3.6")
                        self._chown_tree(hr)

                        target = {
                            "bundled-root": bundled,
                            "bundled-plugin": bundled / "b-helper",
                            "user-root": u,
                            "user-group": u / "grp",
                            "user-plugin": u / "u-helper",
                            "user-group-plugin": u / "grp/g-helper",
                            "root-plugins": rp,
                            "root-plugins-plugin": rp / "r-helper",
                        }[target_kind]
                        extra = ["--plugin-scan-dir", str(bundled), "--plugin-scan-dir", str(u)] if explicit else None
                        args, env = self._args(mode, hr, prof, extra)
                        os.chmod(target, 0o111)
                        try:
                            code, data, out, err = run_preflight(args, env)
                            self.assertEqual(code, 1, f"{mode}/{explicit}/{target_kind}: expected red under root->hermes, got stdout={out} stderr={err}")
                            self.assertIsNotNone(data, f"not JSON: {out!r} stderr={err!r}")
                            self.assertIn("PREFLIGHT-SCAN-DIR-UNREADABLE", {e["code"] for e in data["errors"]})
                        finally:
                            os.chmod(target, 0o755)
                            shutil.rmtree(hr)

    def test_root_0444_grp_tool_and_000_manifest_and_init_py_fail_red_as_hermes_user(self):
        # 1. grp/tool mode 0444 in user, bundled, ~/.hermes/plugins (install & upgrade)
        for mode in ("install", "upgrade"):
            for loc in ("user", "bundled", "root-plugins"):
                with self.subTest(case="0444", mode=mode, loc=loc):
                    hr = self.root / f"m0444-{mode}-{loc}"
                    bundled = hr / "hermes-agent/plugins"
                    prof = hr / "profiles/libetech"
                    u = prof / "plugins"
                    rp = hr / "plugins"
                    bundled.mkdir(parents=True)
                    u.mkdir(parents=True)
                    if mode == "upgrade":
                        write_plugin(u / "libetech-ai-os-bridge", version="0.3.6")
                    base = {"user": u, "bundled": bundled, "root-plugins": rp}[loc]
                    target = write_plugin(base / "grp/tool", name="tool", version="1.0", init_version=None)
                    self._chown_tree(hr)
                    os.chmod(target, 0o444)
                    try:
                        args, env = self._args(mode, hr, prof)
                        code, data, out, err = run_preflight(args, env)
                        self.assertEqual(code, 1, f"0444/{mode}/{loc}: stdout={out} stderr={err}")
                        self.assertIn("PREFLIGHT-SCAN-DIR-UNREADABLE", {e["code"] for e in data["errors"]})
                    finally:
                        os.chmod(target, 0o755)
                        shutil.rmtree(hr)

        # 2. __init__.py mode 000 & plugin.yaml mode 000 & root-owned 0600 plugin.yaml
        for mode in ("install", "upgrade"):
            for loc in ("user", "bundled"):
                for file_case, fname, perm, chown_root, expect_code in (
                    ("init-000", "__init__.py", 0o000, False, "PREFLIGHT-PLUGIN-FILE-UNREADABLE"),
                    ("manifest-000", "plugin.yaml", 0o000, False, "PREFLIGHT-MANIFEST-UNREADABLE"),
                    ("manifest-root-0600", "plugin.yaml", 0o600, True, "PREFLIGHT-MANIFEST-UNREADABLE"),
                ):
                    with self.subTest(case=file_case, mode=mode, loc=loc):
                        hr = self.root / f"f-{file_case}-{mode}-{loc}"
                        bundled = hr / "hermes-agent/plugins"
                        prof = hr / "profiles/libetech"
                        u = prof / "plugins"
                        bundled.mkdir(parents=True)
                        u.mkdir(parents=True)
                        if mode == "upgrade":
                            write_plugin(u / "libetech-ai-os-bridge", version="0.3.6")
                        base = u if loc == "user" else bundled
                        pdir = write_plugin(base / "locked-tool", name="locked-tool", version="1.0.0", init_version="1.0.0")
                        target_file = pdir / fname
                        if fname == "__init__.py":
                            target_file.write_text('VERSION = "1.0.0"\n# SECRET_CONTAINER_INIT_123\n')
                        else:
                            target_file.write_text('name: locked-tool\nversion: "1.0.0"\n# SECRET_CONTAINER_YAML_123\n')
                        self._chown_tree(hr)
                        if chown_root:
                            os.chown(target_file, 0, 0)
                        os.chmod(target_file, perm)
                        try:
                            args, env = self._args(mode, hr, prof)
                            code, data, out, err = run_preflight(args, env)
                            self.assertEqual(code, 1, f"{file_case}/{mode}/{loc}: stdout={out} stderr={err}")
                            self.assertEqual(err, "", f"unexpected stderr: {err}")
                            self.assertIsNotNone(data)
                            self.assertIn(expect_code, {e["code"] for e in data["errors"]})
                            self.assertNotIn("SECRET_CONTAINER_", out + "\n" + err)
                        finally:
                            os.chmod(target_file, 0o644)
                            shutil.rmtree(hr)

    def test_root_without_valid_nonroot_hermes_user_fails_identity_unverified(self):
        hr = self.root / "bad-ident-hermes"
        prof = hr / "profiles/libetech"
        (prof / "plugins").mkdir(parents=True)
        self._chown_tree(hr)

        for bad_user in ("nonexistent-hermes-user-xyz", "root", "0", "", "-iptech", f" {self.hermes_user} ", f"{self.hermes_user}\n"):
            with self.subTest(bad_user=bad_user):
                args, env = self._args("install", hr, prof)
                idx = args.index("--hermes-user")
                args[idx + 1] = bad_user
                code, data, out, err = run_preflight(args, env)
                self.assertEqual(code, 1, f"bad_user={bad_user!r}: stdout={out} stderr={err}")
                self.assertEqual(err, "", f"bad_user={bad_user!r}: unexpected stderr={err!r}")
                self.assertIsNotNone(data, f"bad_user={bad_user!r}: expected JSON, got {out!r}")
                self.assertIn("PREFLIGHT-HERMES-IDENTITY-UNVERIFIED", {e["code"] for e in data["errors"]})
                self.assertFalse(data["checks"]["plugins"]["identity"]["privilege_dropped"])

    def test_root_uid0_alias_and_worker_97_fail_identity_unverified(self):
        """V1c R2 P2-3: uid-0 alias ('toor') and direct euid==0 worker return 97 fail closed (kills N_97, N_uid0, and paired)."""
        pf = _load_preflight_module("preflight_container_p23")
        hr = self.root / "uid0-hermes"
        prof = hr / "profiles/libetech"
        grp_dir = prof / "plugins/grp"
        write_plugin(grp_dir / "hidden", name="hidden", version="1.0", init_version=None)
        self._chown_tree(hr)
        os.chown(grp_dir, 0, 0)
        os.chmod(grp_dir, 0o700)

        # Direct call under real kernel UID 0 -> MUST return 97 (kills N_97 without mocks!)
        rc97 = pf._run_plugin_worker({
            "hermes_root": str(hr),
            "mode": "install",
            "precedence": "last-wins",
            "bundle_plugin_name": "libetech-ai-os-bridge",
            "use_resolve": False,
            "scan_specs": [[str(prof / "plugins"), False, "user"]],
        })
        self.assertEqual(rc97, 97, "real UID 0 _run_plugin_worker must return 97")

        # Direct + CLI check against real uid-0 alias ('toor')
        self.assertIsNotNone(self._uid0_alias, "uid-0 alias account (e.g. 'toor') must exist in root container")
        with self.assertRaises(RuntimeError):
            pf._resolve_hermes_identity(self._uid0_alias)

        args, env = self._args("install", hr, prof)
        idx = args.index("--hermes-user")
        args[idx + 1] = self._uid0_alias
        code, data, out, err = run_preflight(args, env)
        self.assertEqual(code, 1, f"toor must fail closed: stdout={out} stderr={err}")
        self.assertEqual(err, "")
        self.assertIsNotNone(data)
        self.assertIn("PREFLIGHT-HERMES-IDENTITY-UNVERIFIED", {e["code"] for e in data["errors"]})
        self.assertFalse(data["checks"]["plugins"]["identity"]["privilege_dropped"])

    def test_root_group_and_extra_groups_0750_enforced(self):
        """V1c R2 P2-4: root:root 0750 fails SCAN-DIR-UNREADABLE (kills N_group & N_xgroups); root:<extra_gid> 0750 succeeds (kills N_xgroups)."""
        self.assertIsNotNone(self._extra_gid, "Hermes test account must have a non-zero supplementary group")

        # 1. root:root 0750 inside scan dir -> RED PREFLIGHT-SCAN-DIR-UNREADABLE
        hr1 = self.root / "grp-root-0750-hermes"
        prof1 = hr1 / "profiles/libetech"
        u1 = prof1 / "plugins"
        locked_grp = u1 / "grp-root-0750"
        write_plugin(locked_grp / "secret-tool", name="secret-tool", version="1.0", init_version=None)
        self._chown_tree(hr1)
        os.chown(locked_grp, 0, 0)
        os.chmod(locked_grp, 0o750)
        args1, env1 = self._args("install", hr1, prof1)
        code1, data1, out1, err1 = run_preflight(args1, env1)
        self.assertEqual(code1, 1, f"root:root 0750 must fail: stdout={out1} stderr={err1}")
        self.assertIsNotNone(data1)
        self.assertIn("PREFLIGHT-SCAN-DIR-UNREADABLE", {e["code"] for e in data1["errors"]})

        # 2. root:<extra_gid> 0750 inside scan dir -> GREEN and plugin discovered
        hr2 = self.root / "grp-extra-0750-hermes"
        prof2 = hr2 / "profiles/libetech"
        u2 = prof2 / "plugins"
        extra_grp = u2 / "grp-extra-0750"
        extra_plug = write_plugin(extra_grp / "shared-tool", name="shared-tool", version="1.0", init_version=None)
        self._chown_tree(hr2)
        for p in (extra_grp, extra_plug):
            os.chown(p, 0, self._extra_gid)
            os.chmod(p, 0o750)
        for f in extra_plug.iterdir():
            os.chown(f, 0, self._extra_gid)
            os.chmod(f, 0o640)
        args2, env2 = self._args("install", hr2, prof2)
        code2, data2, out2, err2 = run_preflight(args2, env2)
        self.assertEqual(code2, 0, f"root:<extra_gid> 0750 must pass: stdout={out2} stderr={err2}")
        self.assertTrue(data2["ok"])
        keys2 = {p["key"] for p in data2["checks"]["plugins"]["discovered"]}
        self.assertIn("grp-extra-0750/shared-tool", keys2)
        self.assertIn(self._extra_gid, data2["checks"]["plugins"]["identity"]["worker_groups"])

    def test_root_worker_env_rc_timeout_and_schema_guards(self):
        """V1c R2 P2-2 & P2-4: real dropped worker verifies N_env, N_rc, N_timeout, N_schema, and all 5 P2-2 malformed outputs."""
        pf = _load_preflight_module("preflight_container_p24")
        hr = self.root / "guards-hermes"
        prof = hr / "profiles/libetech"
        u = prof / "plugins"
        write_plugin(u / "ok-tool", name="ok-tool", version="1.0", init_version=None)
        self._chown_tree(hr)
        scan_specs = pf.resolve_scan_dirs(None, hr, prof, "install")

        # 1. N_env: parent has secret markers; real dropped child writes its actual os.environ -> zero markers!
        env_dump = self.root / "worker-env.json"
        env_dump.write_text("")
        os.chown(env_dump, self.hermes_uid, self.hermes_gid)
        os.chmod(env_dump, 0o600)
        orig_bootstrap = pf._WORKER_BOOTSTRAP
        env_bootstrap = (
            f"import json, os, pathlib\n"
            f"pathlib.Path({str(env_dump)!r}).write_text(json.dumps(dict(os.environ)))\n"
            + orig_bootstrap
        )
        secret_markers = {
            "PREFLIGHT_DATABASE_URL": "postgresql://ops:MARKER_ENV_DB@127.0.0.1:5547/db",
            "DATABASE_URL": "postgresql://ops:MARKER_ENV_DB2@127.0.0.1:5547/db",
            "TELEGRAM_BOT_TOKEN": "MARKER_ENV_TG_SECRET",
            "LIBETECH_ARCHIVE_SHA256": "MARKER_ENV_ARCH_SECRET",
            "LIBETECH_PILOT_CHATS": "MARKER_ENV_CHAT_SECRET",
        }
        errs_env: list[dict] = []
        with (
            mock.patch.dict(os.environ, secret_markers),
            mock.patch.object(pf, "_WORKER_BOOTSTRAP", env_bootstrap),
        ):
            pinfo_env, _ = pf.check_plugins_and_backups(
                scan_specs,
                mode="install",
                precedence="last-wins",
                bundle_plugin_name="libetech-ai-os-bridge",
                backup_dirs=[self.backup_dir],
                hermes_root=hr,
                hermes_user=self.hermes_user,
                errors=errs_env,
                warnings=[],
            )
        self.assertEqual(errs_env, [], f"env check failed unexpectedly: {errs_env}")
        self.assertTrue(pinfo_env["identity"]["privilege_dropped"])
        child_env = json.loads(env_dump.read_text())
        for k in secret_markers:
            self.assertNotIn(k, child_env, f"secret env var {k} leaked to worker (N_env)")
        self.assertNotIn("MARKER_ENV_", json.dumps(child_env))

        # 2. N_rc: real dropped worker prints 100% valid JSON then exits 1 -> MUST fail IDENTITY-UNVERIFIED!
        rc1_bootstrap = (
            "import json, sys\n"
            "ns = {'__name__': 'preflight_worker'}\n"
            "exec(compile(sys.stdin.read(), '<preflight-worker>', 'exec'), ns)\n"
            "ns['_run_plugin_worker'](json.loads(sys.argv[1]))\n"
            "raise SystemExit(1)\n"
        )
        errs_rc: list[dict] = []
        with mock.patch.object(pf, "_WORKER_BOOTSTRAP", rc1_bootstrap):
            pinfo_rc, _ = pf.check_plugins_and_backups(
                scan_specs,
                mode="install",
                precedence="last-wins",
                bundle_plugin_name="libetech-ai-os-bridge",
                backup_dirs=[self.backup_dir],
                hermes_root=hr,
                hermes_user=self.hermes_user,
                errors=errs_rc,
                warnings=[],
            )
        self.assertIn("PREFLIGHT-HERMES-IDENTITY-UNVERIFIED", {e["code"] for e in errs_rc})
        self.assertFalse(pinfo_rc["identity"]["privilege_dropped"])

        # 3. N_timeout: real dropped worker sleeps 4s with WORKER_TIMEOUT_SECONDS=1 -> MUST fail in < 2.5s!
        errs_to: list[dict] = []
        t0 = time.monotonic()
        with (
            mock.patch.object(pf, "WORKER_TIMEOUT_SECONDS", 1),
            mock.patch.object(pf, "_WORKER_BOOTSTRAP", "import time\ntime.sleep(4)\n"),
        ):
            pinfo_to, _ = pf.check_plugins_and_backups(
                scan_specs,
                mode="install",
                precedence="last-wins",
                bundle_plugin_name="libetech-ai-os-bridge",
                backup_dirs=[self.backup_dir],
                hermes_root=hr,
                hermes_user=self.hermes_user,
                errors=errs_to,
                warnings=[],
            )
        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 2.5, f"hanging worker was not timed out promptly (elapsed={elapsed:.2f}s, kills N_timeout)")
        self.assertIn("PREFLIGHT-HERMES-IDENTITY-UNVERIFIED", {e["code"] for e in errs_to})
        self.assertTrue(
            any("worker did not finish within" in e["message"] for e in errs_to),
            f"timeout message must be distinct from privilege-drop error (nit-1): {errs_to}",
        )
        self.assertFalse(pinfo_to["identity"]["privilege_dropped"])

        # 4. P2-2 & N_schema: 5 malformed P2-2 payloads + plugin_info list + top-level list + uid 0 worker_identity
        bad_payloads = [
            ("empty-plugin-info", {"plugin_info": {}}),
            ("errors-ints", {"plugin_info": {}, "errors": [1, 2]}),
            ("errors-str", {"plugin_info": {}, "errors": "xyz"}),
            ("canonical-str", {"plugin_info": {}, "canonical_scan_roots": str(self.backup_dir)}),
            ("artifacts-missing-path", {"plugin_info": {}, "artifacts_in_scan": [{}]}),
            ("plugin-info-list-N_schema", {"plugin_info": []}),
            ("top-level-list-N_schema", []),
            ("worker-claims-uid0", {
                "worker_identity": {"resuid": [0, 0, 0], "resgid": [self.hermes_gid] * 3, "groups": [self.hermes_gid]},
                "plugin_info": {"precedence_model": "last-wins", "scan_dirs": [], "discovered": [], "duplicates": [], "stray_root_bridge_copies": []},
                "artifacts_in_scan": [],
                "canonical_scan_roots": [str(u)],
                "errors": [],
                "warnings": [],
            }),
        ]
        for label, bad_obj in bad_payloads:
            with self.subTest(bad_worker_output=label):
                bad_bootstrap = f"import json\nprint(json.dumps({bad_obj!r}))\n"
                errs_bad: list[dict] = []
                with mock.patch.object(pf, "_WORKER_BOOTSTRAP", bad_bootstrap):
                    pinfo_bad, _ = pf.check_plugins_and_backups(
                        scan_specs,
                        mode="install",
                        precedence="last-wins",
                        bundle_plugin_name="libetech-ai-os-bridge",
                        backup_dirs=[self.backup_dir],
                        hermes_root=hr,
                        hermes_user=self.hermes_user,
                        errors=errs_bad,
                        warnings=[],
                    )
                codes_bad = {e["code"] for e in errs_bad if isinstance(e, dict)}
                self.assertIn("PREFLIGHT-HERMES-IDENTITY-UNVERIFIED", codes_bad, f"{label}: errs={errs_bad}")
                self.assertNotIn("PREFLIGHT-BACKUP-INSIDE-SCAN-DIR", codes_bad)
                self.assertFalse(pinfo_bad["identity"]["privilege_dropped"])

        # 5. V1d nit 1: deeply nested JSON causing RecursionError in parent json.loads -> IDENTITY-UNVERIFIED, no traceback
        errs_rec: list[dict] = []
        with mock.patch.object(pf, "_WORKER_BOOTSTRAP", "print('[' * 200000 + ']' * 200000)\n"):
            pinfo_rec, _ = pf.check_plugins_and_backups(
                scan_specs,
                mode="install",
                precedence="last-wins",
                bundle_plugin_name="libetech-ai-os-bridge",
                backup_dirs=[self.backup_dir],
                hermes_root=hr,
                hermes_user=self.hermes_user,
                errors=errs_rec,
                warnings=[],
            )
        self.assertEqual([e["code"] for e in errs_rec], ["PREFLIGHT-HERMES-IDENTITY-UNVERIFIED"])
        self.assertFalse(pinfo_rec["identity"]["privilege_dropped"])

    def test_root_relative_paths_from_root_only_0700_cwd(self):
        """V1c R2 Codex P2: from root-only 0700 cwd, relative ../ paths to iptech-readable dirs match absolute; unreadable targets still fail red."""
        hr = self.root / "codex-p2-hermes"
        bundled = hr / "hermes-agent/plugins"
        prof = hr / "profiles/libetech"
        u = prof / "plugins"
        proj = self.root / "codex-p2-proj"
        locked_target = self.root / "codex-p2-locked"
        inside_root_only = self.root_only_snap_parent / "inside-root-only-plugins"
        sym_to_root_only = self.root / "codex-p2-sym-root-only"

        write_plugin(bundled / "b-tool", name="b-tool", version="1.0", init_version=None)
        write_plugin(u / "libetech-ai-os-bridge", version="0.3.6")
        write_plugin(proj / "p-tool", name="p-tool", version="1.0", init_version=None)
        write_plugin(locked_target / "l-tool", name="l-tool", version="1.0", init_version=None)
        write_plugin(inside_root_only / "r-tool", name="r-tool", version="1.0", init_version=None)
        self._chown_tree(hr)
        self._chown_tree(proj)
        self._chown_tree(locked_target)
        os.chmod(locked_target, 0o111)
        sym_to_root_only.symlink_to(inside_root_only)

        # Control: absolute paths in upgrade mode -> exit 0
        args_abs, env_u = self._args(
            "upgrade",
            hr,
            prof,
            ["--plugin-scan-dir", str(bundled), "--plugin-scan-dir", str(u), "--project-plugin-dir", str(proj)],
        )
        code_abs, data_abs, out_abs, err_abs = run_preflight(args_abs, env_u)
        self.assertEqual(code_abs, 0, f"absolute control failed: stdout={out_abs} stderr={err_abs}")

        old_cwd = os.getcwd()
        os.chdir(self.root_only_snap_parent)
        try:
            rel_hr = os.path.relpath(hr, self.root_only_snap_parent)
            rel_prof = os.path.relpath(prof, self.root_only_snap_parent)
            rel_bundled = os.path.relpath(bundled, self.root_only_snap_parent)
            rel_u = os.path.relpath(u, self.root_only_snap_parent)
            rel_proj = os.path.relpath(proj, self.root_only_snap_parent)
            rel_bak = os.path.relpath(self.backup_dir, self.root_only_snap_parent)

            # 1. Relative ../ paths from 0700 root:root cwd to iptech-readable dirs -> MUST pass (exit 0), matching absolute!
            args_rel = [
                "--mode", "upgrade",
                "--bundle", str(self.bundle),
                "--hermes-root", rel_hr,
                "--hermes-profile", rel_prof,
                "--hermes-user", self.hermes_user,
                "--release-env", str(self.release_env),
                "--backup-dir", rel_bak,
                "--system-unit-dir", str(self.system_units),
                "--user-unit-dir", str(self.user_units),
                "--user-unit-owner", self.hermes_user,
                "--expected-web-user", self.hermes_user,
                "--psql-bin", str(self.fake_psql),
                "--plugin-scan-dir", rel_bundled,
                "--plugin-scan-dir", rel_u,
                "--project-plugin-dir", rel_proj,
            ]
            code_rel, data_rel, out_rel, err_rel = run_preflight(args_rel, env_u)
            self.assertEqual(code_rel, 0, f"relative ../ from 0700 cwd must match absolute: stdout={out_rel} stderr={err_rel}")
            self.assertEqual(
                {p["key"] for p in data_rel["checks"]["plugins"]["discovered"]},
                {p["key"] for p in data_abs["checks"]["plugins"]["discovered"]},
            )
            self.assertEqual(
                data_rel["checks"]["backups"]["backup_dirs"][0]["path"],
                str(self.backup_dir),
                "root main() must resolve relative --backup-dir (kills N_backup_canon)",
            )

            # Nonexistent relative scan dir -> PREFLIGHT-SCAN-DIR-MISSING (R3)
            args_missing = list(args_rel) + ["--project-plugin-dir", "../does-not-exist-r3-proj"]
            c_m, d_m, out_m, err_m = run_preflight(args_missing, env_u)
            self.assertEqual(c_m, 1, f"missing rel dir: stdout={out_m} stderr={err_m}")
            self.assertIn("PREFLIGHT-SCAN-DIR-MISSING", {e["code"] for e in d_m["errors"]})

            # 2. Unreadable relative/symlink targets from 0700 root:root cwd MUST STILL FAIL RED!
            for label, bad_rel in (
                ("rel-locked-0111", os.path.relpath(locked_target, self.root_only_snap_parent)),
                ("inside-root-only", "./inside-root-only-plugins"),
                ("sym-to-root-only", os.path.relpath(sym_to_root_only, self.root_only_snap_parent)),
            ):
                with self.subTest(bad_rel=label):
                    args_bad = list(args_rel) + ["--project-plugin-dir", bad_rel]
                    c_b, d_b, out_b, err_b = run_preflight(args_bad, env_u)
                    self.assertEqual(c_b, 1, f"{label}: must fail red, stdout={out_b} stderr={err_b}")
                    self.assertIn("PREFLIGHT-SCAN-DIR-UNREADABLE", {e["code"] for e in d_b["errors"]})
        finally:
            os.chdir(old_cwd)
            os.chmod(locked_target, 0o755)

    def test_root_p2_a_absolute_paths_through_root_only_0700_fail_like_iptech(self):
        """V1c R3 P2-A: A1 (--hermes-root/profile), A2 (--plugin-scan-dir), A3 (abs with ..), and --project-plugin-dir via /ro 0700 all fail SCAN-DIR-UNREADABLE like iptech."""
        hr = self.root / "p2a-readable-hermes"
        bundled = hr / "hermes-agent/plugins"
        prof = hr / "profiles/libetech"
        u = prof / "plugins"
        proj = self.root / "p2a-readable-proj"
        write_plugin(bundled / "b-ok", name="b-ok", version="1.0", init_version=None)
        write_plugin(u / "libetech-ai-os-bridge", version="0.3.6")
        write_plugin(proj / "p-ok", name="p-ok", version="1.0", init_version=None)
        self._chown_tree(hr)
        self._chown_tree(proj)

        ro = self.root / "p2a-ro-0700"
        ro_sub = ro / "sub"
        ro_sub.mkdir(parents=True)
        os.chown(ro, 0, 0)
        os.chown(ro_sub, 0, 0)
        os.chmod(ro_sub, 0o700)
        hlink = ro / "hlink"
        ulink = ro / "ulink"
        plink = ro / "plink"
        hlink.symlink_to(hr)
        ulink.symlink_to(u)
        plink.symlink_to(proj)
        os.chmod(ro, 0o700)

        abs_dotdot_u = f"{ro_sub}/../../{hr.name}/profiles/libetech/plugins"
        try:
            # A0 control: direct readable paths -> exit 0
            args0, env_u = self._args("upgrade", hr, prof)
            c0, d0, out0, err0 = run_preflight(args0, env_u)
            self.assertEqual(c0, 0, f"A0 control failed: stdout={out0} stderr={err0}")

            # A1, A2, A3, and --project-plugin-dir through root:root 0700 MUST ALL fail PREFLIGHT-SCAN-DIR-UNREADABLE
            cases = [
                ("A1-hermes-root-profile-symlink", self._args("upgrade", hlink, hlink / "profiles/libetech")),
                ("A2-scan-dir-symlink", self._args("upgrade", hr, prof, ["--plugin-scan-dir", str(bundled), "--plugin-scan-dir", str(ulink)])),
                ("A3-abs-dotdot-through-ro", self._args("upgrade", hr, prof, ["--plugin-scan-dir", str(bundled), "--plugin-scan-dir", abs_dotdot_u])),
                ("A4-project-dir-symlink", self._args("upgrade", hr, prof, ["--project-plugin-dir", str(plink)])),
            ]
            for label, (c_args, c_env) in cases:
                with self.subTest(p2a_case=label):
                    code, data, out, err = run_preflight(c_args, c_env)
                    self.assertEqual(code, 1, f"{label}: must fail red like iptech (kills realpath-on-abs), stdout={out} stderr={err}")
                    self.assertEqual(err, "")
                    self.assertIsNotNone(data)
                    self.assertIn("PREFLIGHT-SCAN-DIR-UNREADABLE", {e["code"] for e in data["errors"]})
        finally:
            os.chmod(ro, 0o755)
            os.chmod(ro_sub, 0o755)

    def test_root_codex_p2_real_worker_tampered_nested_fields_and_backup_evasion(self):
        """V1c R3 Codex P2: tampering one nested field on REAL worker output (version obj, depth bool, copies[0]=None, relative scan root) fails IDENTITY-UNVERIFIED."""
        pf = _load_preflight_module("preflight_container_codex_p2")

        # 1. Fixture with real plugin + backup inside bundled (control catches BACKUP-INSIDE-SCAN-DIR)
        hr = self.root / "codex-nested-hermes"
        bundled = hr / "hermes-agent/plugins"
        prof = hr / "profiles/libetech"
        u = prof / "plugins"
        bak_in_b = bundled / "backups"
        bak_in_b.mkdir(parents=True)
        write_plugin(u / "real-tool", name="real-tool", version="1.0.0", init_version="1.0.0")
        self._chown_tree(hr)
        scan_specs = pf.resolve_scan_dirs(None, hr, prof, "install")

        # Control: untouched real worker output catches BACKUP-INSIDE-SCAN-DIR
        errs_ctrl: list[dict] = []
        pinfo_ctrl, _ = pf.check_plugins_and_backups(
            scan_specs,
            mode="install",
            precedence="last-wins",
            bundle_plugin_name="libetech-ai-os-bridge",
            backup_dirs=[bak_in_b],
            hermes_root=hr,
            hermes_user=self.hermes_user,
            errors=errs_ctrl,
            warnings=[],
        )
        self.assertTrue(pinfo_ctrl["identity"]["privilege_dropped"])
        self.assertIn("PREFLIGHT-BACKUP-INSIDE-SCAN-DIR", {e["code"] for e in errs_ctrl})
        self.assertNotIn("PREFLIGHT-HERMES-IDENTITY-UNVERIFIED", {e["code"] for e in errs_ctrl})

        def tamper_bootstrap(snippet: str) -> str:
            return (
                "import io, json, sys\n"
                "from contextlib import redirect_stdout\n"
                "ns = {'__name__': 'preflight_worker'}\n"
                "exec(compile(sys.stdin.read(), '<preflight-worker>', 'exec'), ns)\n"
                "buf = io.StringIO()\n"
                "with redirect_stdout(buf):\n"
                "    rc = ns['_run_plugin_worker'](json.loads(sys.argv[1]))\n"
                "obj = json.loads(buf.getvalue())\n"
                + snippet
                + "\nprint(json.dumps(obj))\nraise SystemExit(rc)\n"
            )

        for label, snippet, use_backup in (
            ("version-object", "obj['plugin_info']['discovered'][0]['version'] = {'bad': 1}", self.backup_dir),
            ("depth-bool", "obj['plugin_info']['discovered'][0]['depth'] = True", self.backup_dir),
            ("rel-scan-root-evasion", "obj['canonical_scan_roots'][0] = 'relative/bundled'", bak_in_b),
            ("decoy-valid-abs-root-evasion", "obj['canonical_scan_roots'][0] = '/tmp/decoy-other-valid-dir'", bak_in_b),
        ):
            with self.subTest(codex_tamper=label):
                errs_t: list[dict] = []
                with mock.patch.object(pf, "_WORKER_BOOTSTRAP", tamper_bootstrap(snippet)):
                    pinfo_t, _ = pf.check_plugins_and_backups(
                        scan_specs,
                        mode="install",
                        precedence="last-wins",
                        bundle_plugin_name="libetech-ai-os-bridge",
                        backup_dirs=[use_backup],
                        hermes_root=hr,
                        hermes_user=self.hermes_user,
                        errors=errs_t,
                        warnings=[],
                    )
                codes_t = {e["code"] for e in errs_t}
                self.assertIn("PREFLIGHT-HERMES-IDENTITY-UNVERIFIED", codes_t, f"{label}: errs={errs_t}")
                self.assertFalse(pinfo_t["identity"]["privilege_dropped"])
                self.assertEqual(pinfo_t["discovered"], [])
                if label in ("rel-scan-root-evasion", "decoy-valid-abs-root-evasion"):
                    self.assertIn("PREFLIGHT-BACKUP-INSIDE-SCAN-DIR", codes_t)

        # 2. Duplicate fixture: tampering duplicates[0]['copies'][0] = None MUST fail IDENTITY-UNVERIFIED with NO tainted duplicate in receipt
        write_plugin(bundled / "dup-tool", name="dup-tool", version="1.0.0", init_version=None)
        write_plugin(u / "dup-tool", name="dup-tool", version="1.1.0", init_version=None)
        self._chown_tree(hr)
        errs_dup_ctrl: list[dict] = []
        pinfo_dup_ctrl, _ = pf.check_plugins_and_backups(
            scan_specs,
            mode="install",
            precedence="last-wins",
            bundle_plugin_name="libetech-ai-os-bridge",
            backup_dirs=[self.backup_dir],
            hermes_root=hr,
            hermes_user=self.hermes_user,
            errors=errs_dup_ctrl,
            warnings=[],
        )
        self.assertIn("PREFLIGHT-PLUGIN-DUPLICATE", {e["code"] for e in errs_dup_ctrl})
        self.assertEqual(len(pinfo_dup_ctrl["duplicates"]), 1)

        errs_dup_bad: list[dict] = []
        with mock.patch.object(pf, "_WORKER_BOOTSTRAP", tamper_bootstrap("obj['plugin_info']['duplicates'][0]['copies'][0] = None")):
            pinfo_dup_bad, _ = pf.check_plugins_and_backups(
                scan_specs,
                mode="install",
                precedence="last-wins",
                bundle_plugin_name="libetech-ai-os-bridge",
                backup_dirs=[self.backup_dir],
                hermes_root=hr,
                hermes_user=self.hermes_user,
                errors=errs_dup_bad,
                warnings=[],
            )
        codes_dup = {e["code"] for e in errs_dup_bad}
        self.assertIn("PREFLIGHT-HERMES-IDENTITY-UNVERIFIED", codes_dup)
        self.assertNotIn("PREFLIGHT-PLUGIN-DUPLICATE", codes_dup)
        self.assertEqual(pinfo_dup_bad["duplicates"], [])
        self.assertFalse(pinfo_dup_bad["identity"]["privilege_dropped"])

    def test_root_p2_b_mode_0444_scan_roots_fail_scan_unreadable_not_worker_crash(self):
        """V1d #2 (Claude Code P2-B): mode 0444 scan roots on Python 3.11/3.12/3.14 must report SCAN-DIR-UNREADABLE (never worker crash IDENTITY-UNVERIFIED)."""
        for mode in ("install", "upgrade"):
            for explicit in (False, True):
                for loc in ("bundled-root", "user-root", "user-group"):
                    with self.subTest(mode=mode, explicit=explicit, loc=loc):
                        hr = self.root / f"p2b-0444-{mode}-{int(explicit)}-{loc}"
                        bundled = hr / "hermes-agent/plugins"
                        prof = hr / "profiles/libetech"
                        u = prof / "plugins"
                        write_plugin(bundled / "b-tool", name="b-tool", version="1.0", init_version=None)
                        write_plugin(u / "u-tool", name="u-tool", version="1.0", init_version=None)
                        write_plugin(u / "grp/g-tool", name="g-tool", version="1.0", init_version=None)
                        if mode == "upgrade":
                            write_plugin(u / "libetech-ai-os-bridge", version="0.3.6")
                        self._chown_tree(hr)
                        target = {"bundled-root": bundled, "user-root": u, "user-group": u / "grp"}[loc]
                        extra = ["--plugin-scan-dir", str(bundled), "--plugin-scan-dir", str(u)] if explicit else None
                        args, env = self._args(mode, hr, prof, extra)
                        os.chmod(target, 0o444)
                        try:
                            code, data, out, err = run_preflight(args, env)
                            self.assertEqual(code, 1, f"{mode}/{explicit}/{loc}: stdout={out} stderr={err}")
                            self.assertEqual(err, "", f"{mode}/{explicit}/{loc}: unexpected stderr={err!r}")
                            self.assertIsNotNone(data)
                            codes = {e["code"] for e in data["errors"]}
                            self.assertIn("PREFLIGHT-SCAN-DIR-UNREADABLE", codes, f"{mode}/{explicit}/{loc}: codes={codes}")
                            self.assertNotIn("PREFLIGHT-HERMES-IDENTITY-UNVERIFIED", codes, f"worker crashed on Python <=3.12: {data['errors']}")
                        finally:
                            os.chmod(target, 0o755)
                            shutil.rmtree(hr)

    def test_root_v1d_r2_p2_1_real_worker_G3_G4_G5_G7_G8_and_nit1_nit2(self):
        """V1d R2: real dropped worker tamper cases G3/G4/G5/G7/G8 (scan_specs & use_resolve), nit-1 deep plugin.json, nit-2 __init__.py ELOOP."""
        pf = _load_preflight_module("preflight_container_v1d_r2")

        hr = self.root / "v1d-r2-hermes"
        bundled = hr / "hermes-agent/plugins"
        prof = hr / "profiles/libetech"
        u = prof / "plugins"
        bak_in_b = bundled / "backups"
        bak_in_b.mkdir(parents=True)
        write_plugin(bundled / "dup-tool", name="dup-tool", version="1.0.0", init_version=None)
        write_plugin(u / "dup-tool", name="dup-tool", version="1.1.0", init_version=None)
        self._chown_tree(hr)
        scan_specs = pf.resolve_scan_dirs(None, hr, prof, "upgrade")

        def tamper_bootstrap(snippet: str) -> str:
            return (
                "import io, json, sys\n"
                "from contextlib import redirect_stdout\n"
                "ns = {'__name__': 'preflight_worker'}\n"
                "exec(compile(sys.stdin.read(), '<preflight-worker>', 'exec'), ns)\n"
                "buf = io.StringIO()\n"
                "with redirect_stdout(buf):\n"
                "    rc = ns['_run_plugin_worker'](json.loads(sys.argv[1]))\n"
                "obj = json.loads(buf.getvalue())\n"
                + snippet
                + "\nprint(json.dumps(obj))\nraise SystemExit(rc)\n"
            )

        # G3, G4/G8, G5 on scan_specs branch
        for label, snippet, bak in (
            ("G3-path", "obj['plugin_info']['scan_dirs'][0]['path'] = '/tmp/other-path'", self.backup_dir),
            ("G3-source", "obj['plugin_info']['scan_dirs'][0]['source'] = 'custom'", self.backup_dir),
            ("G3-required", "obj['plugin_info']['scan_dirs'][0]['required'] = True", self.backup_dir),
            ("G4-G8-pop-bundled", "obj['plugin_info']['scan_dirs'].pop(0); obj['canonical_scan_roots'].pop(0)", bak_in_b),
            ("G5-empty-all", "obj['plugin_info']['scan_dirs'].clear(); obj['canonical_scan_roots'].clear(); obj['plugin_info']['duplicates'].clear(); obj['errors'].clear()", self.backup_dir),
        ):
            with self.subTest(root_tamper=label):
                errs: list[dict] = []
                with mock.patch.object(pf, "_WORKER_BOOTSTRAP", tamper_bootstrap(snippet)):
                    pinfo, _ = pf.check_plugins_and_backups(
                        scan_specs,
                        mode="upgrade",
                        precedence="last-wins",
                        bundle_plugin_name="libetech-ai-os-bridge",
                        backup_dirs=[bak],
                        hermes_root=hr,
                        hermes_user=self.hermes_user,
                        errors=errs,
                        warnings=[],
                    )
                codes = {e["code"] for e in errs}
                self.assertIn("PREFLIGHT-HERMES-IDENTITY-UNVERIFIED", codes, f"{label}: errs={errs}")
                self.assertFalse(pinfo["identity"]["privilege_dropped"])
                if label == "G4-G8-pop-bundled":
                    self.assertIn("PREFLIGHT-BACKUP-INSIDE-SCAN-DIR", codes)

        # G7: worker clears errors while duplicates stays non-empty -> parent synthesizes PREFLIGHT-PLUGIN-DUPLICATE
        errs_g7: list[dict] = []
        with mock.patch.object(pf, "_WORKER_BOOTSTRAP", tamper_bootstrap("obj['errors'].clear()")):
            pinfo_g7, _ = pf.check_plugins_and_backups(
                scan_specs,
                mode="upgrade",
                precedence="last-wins",
                bundle_plugin_name="libetech-ai-os-bridge",
                backup_dirs=[self.backup_dir],
                hermes_root=hr,
                hermes_user=self.hermes_user,
                errors=errs_g7,
                warnings=[],
            )
        self.assertIn("PREFLIGHT-PLUGIN-DUPLICATE", {e["code"] for e in errs_g7})
        self.assertTrue(pinfo_g7["identity"]["privilege_dropped"])

        # G5 on use_resolve branch
        errs_res: list[dict] = []
        with mock.patch.object(
            pf,
            "_WORKER_BOOTSTRAP",
            tamper_bootstrap("obj['plugin_info']['scan_dirs'].clear(); obj['canonical_scan_roots'].clear(); obj['plugin_info']['duplicates'].clear(); obj['errors'].clear()"),
        ):
            pinfo_res, _ = pf.check_plugins_and_backups(
                [],
                mode="upgrade",
                precedence="last-wins",
                bundle_plugin_name="libetech-ai-os-bridge",
                backup_dirs=[self.backup_dir],
                hermes_root=hr,
                hermes_user=self.hermes_user,
                hermes_profile=prof,
                use_resolve_in_worker=True,
                errors=errs_res,
                warnings=[],
            )
        self.assertIn("PREFLIGHT-HERMES-IDENTITY-UNVERIFIED", {e["code"] for e in errs_res})
        self.assertFalse(pinfo_res["identity"]["privilege_dropped"])

        # nit-1 under root: deeply nested plugin.json -> PLUGIN-MANIFEST-INVALID (privilege_dropped=True, NOT worker crash!)
        hr_n1 = self.root / "v1d-r2-deep-json"
        prof_n1 = hr_n1 / "profiles/libetech"
        pdir_n1 = prof_n1 / "plugins/deep-plug"
        pdir_n1.mkdir(parents=True)
        (pdir_n1 / "plugin.json").write_text("[" * 100000 + "]" * 100000, encoding="utf-8")
        self._chown_tree(hr_n1)
        args_n1, env_n1 = self._args("install", hr_n1, prof_n1)
        c_n1, d_n1, out_n1, err_n1 = run_preflight(args_n1, env_n1)
        self.assertEqual(c_n1, 1, f"stdout={out_n1} stderr={err_n1}")
        self.assertEqual(err_n1, "")
        self.assertIsNotNone(d_n1)
        self.assertTrue(d_n1["checks"]["plugins"]["identity"]["privilege_dropped"])
        self.assertIn("PREFLIGHT-PLUGIN-MANIFEST-INVALID", {e["code"] for e in d_n1["errors"]})
        self.assertNotIn("PREFLIGHT-HERMES-IDENTITY-UNVERIFIED", {e["code"] for e in d_n1["errors"]})

        # nit-2 under root: __init__.py ELOOP -> exit 0 + PREFLIGHT-BROKEN-SYMLINK warning
        hr_n2 = self.root / "v1d-r2-init-eloop"
        prof_n2 = hr_n2 / "profiles/libetech"
        pdir_n2 = prof_n2 / "plugins/eloop-plug"
        pdir_n2.mkdir(parents=True)
        (pdir_n2 / "plugin.yaml").write_text('name: eloop-plug\nversion: "1.0"\n')
        (pdir_n2 / "__init__.py").symlink_to(pdir_n2 / "__init__.py")
        self._chown_tree(hr_n2)
        args_n2, env_n2 = self._args("install", hr_n2, prof_n2)
        c_n2, d_n2, out_n2, err_n2 = run_preflight(args_n2, env_n2)
        self.assertEqual(c_n2, 0, f"stdout={out_n2} stderr={err_n2}")
        self.assertEqual(err_n2, "")
        self.assertIn("PREFLIGHT-BROKEN-SYMLINK", {w["code"] for w in d_n2["warnings"]})


if __name__ == "__main__":
    unittest.main()
