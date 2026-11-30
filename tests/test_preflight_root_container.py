"""Root-mode (UID 0 / sudo) Hermes-identity permission tests for deploy/preflight.py.

Runs inside an isolated Linux container (e.g., `python:3.14-slim`, `--network none`)
as UID 0 alongside a non-root Hermes account (default `iptech`, or set via
`PREFLIGHT_TEST_HERMES_USER`). Skipped automatically when executed as a non-root
user on developer workstations.
"""
from __future__ import annotations

import os
from pathlib import Path
import pwd
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_preflight import make_bundle, run_preflight, write_fake_psql, write_plugin, write_release_env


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

        for bad_user in ("nonexistent-hermes-user-xyz", "root", "0", ""):
            with self.subTest(bad_user=bad_user):
                args, env = self._args("install", hr, prof)
                idx = args.index("--hermes-user")
                args[idx + 1] = bad_user
                code, data, out, err = run_preflight(args, env)
                self.assertEqual(code, 1, f"bad_user={bad_user!r}: stdout={out} stderr={err}")
                self.assertIsNotNone(data)
                self.assertIn("PREFLIGHT-HERMES-IDENTITY-UNVERIFIED", {e["code"] for e in data["errors"]})


if __name__ == "__main__":
    unittest.main()
