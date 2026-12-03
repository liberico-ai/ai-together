"""V1 pre-install / pre-upgrade preflight checks (deploy/preflight.py + install-d1.sh)."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True

REPO_ROOT = Path(__file__).resolve().parents[1]
DEPLOY = REPO_ROOT / "deploy"
PREFLIGHT = DEPLOY / "preflight.py"


def make_bundle(
    root: Path,
    *,
    version: str = "0.9.8",
    manifest_version: str | None = None,
    plugin_version: str = "0.3.6",
    init_version: str | None = None,
    migrations: list[str] | None = None,
    rollbacks: list[str] | None = None,
    service_user: str = "libetech-os",
    extra_files: dict[str, bytes] | None = None,
) -> dict:
    """Create a realistic minimal release bundle matching scripts/package-release.py."""
    migrations = migrations if migrations is not None else [
        *(f"{i:03d}_m{i}.sql" for i in range(1, 13)),
        "013_project_registry.sql",
    ]
    rollbacks = rollbacks if rollbacks is not None else ["013_project_registry.sql"]
    init_ver = plugin_version if init_version is None else init_version

    files: dict[str, bytes] = {
        "package.json": json.dumps({"name": "libetech-ai-os", "version": version}).encode(),
        "bot-plugin/plugin.yaml": (
            f'name: libetech-ai-os-bridge\nversion: "{plugin_version}"\n'
            "description: Test bridge plugin\n"
            "provides_tools:\n  - libetech_os_read\n"
        ).encode(),
        "bot-plugin/__init__.py": f'VERSION = "{init_ver}"\n'.encode(),
        "deploy/libetech-ai-os.service": (
            "[Unit]\nDescription=LibeTech AI OS\n\n[Service]\n"
            f"User={service_user}\nGroup={service_user}\n"
            "ExecStart=/opt/libetech-ai-os/node/bin/node server.js\n"
        ).encode(),
        "deploy/pre-restore.sql": b"-- pre-restore\n",
        "deploy/post-restore.sql": b"-- post-restore\n",
        "deploy/restore-plan.py": b"# restore-plan\n",
        "deploy/preflight.py": b"# preflight placeholder\n",
    }
    for name in migrations:
        ver = name.split("_", 1)[0]
        files[f"migrations/{name}"] = (
            f"BEGIN;\nINSERT INTO schema_migrations(version) VALUES ('{ver}') ON CONFLICT DO NOTHING;\nCOMMIT;\n"
        ).encode()
    for name in rollbacks:
        files[f"migrations/rollback/{name}"] = b"BEGIN;\nCOMMIT;\n"
    if extra_files:
        files.update(extra_files)

    hashes: dict[str, str] = {}
    for rel, content in sorted(files.items()):
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        hashes[rel] = hashlib.sha256(content).hexdigest()

    tree_sha = hashlib.sha256(
        json.dumps(hashes, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    manifest = {
        "version": version if manifest_version is None else manifest_version,
        "createdAt": "2026-11-28T00:00:00+00:00",
        "kind": "source-tree-digest-not-git-commit",
        "treeSha256": tree_sha,
        "files": hashes,
    }
    (root / "deploy/BUNDLE-MANIFEST.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def write_plugin(
    directory: Path,
    *,
    name: str = "libetech-ai-os-bridge",
    version: str = "0.3.6",
    init_version: str | None = None,
    raw_yaml: str | None = None,
) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    if raw_yaml is not None:
        (directory / "plugin.yaml").write_text(raw_yaml)
    else:
        (directory / "plugin.yaml").write_text(
            f'name: {name}\nversion: "{version}"\nprovides_tools:\n  - libetech_os_read\n'
        )
    code_ver = version if init_version is None else init_version
    if code_ver is not None:
        (directory / "__init__.py").write_text(f'VERSION = "{code_ver}"\n')
    return directory


def write_release_env(path: Path, lines: list[str], mode: int = 0o600) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n")
    path.chmod(mode)
    return path


def write_fake_psql(
    path: Path,
    *,
    table_exists: bool = True,
    versions: list[str] | None = None,
    fail_stderr: str | None = None,
    capture_file: Path | None = None,
) -> Path:
    """Create a fake psql executable that records argv/env and answers read-only ledger queries."""
    versions = versions if versions is not None else ["001", "002"]
    script = f"""#!{sys.executable}
import json, os, sys
capture = {str(capture_file)!r}
sql = sys.stdin.read()
if capture != 'None':
    entry = {{
        "argv": sys.argv[1:],
        "pg_env": {{k: v for k, v in os.environ.items() if k.startswith("PG")}},
        "sql": sql,
    }}
    with open(capture, "a") as fh:
        fh.write(json.dumps(entry) + "\\n")
fail_stderr = {fail_stderr!r}
if fail_stderr is not None:
    sys.stderr.write(fail_stderr)
    sys.exit(2)
if "to_regclass('public.schema_migrations')" in sql:
    print("t" if {table_exists!r} else "f")
    sys.exit(0)
if "FROM public.schema_migrations" in sql:
    for v in {versions!r}:
        print(v)
    sys.exit(0)
sys.stderr.write("unexpected query\\n")
sys.exit(3)
"""
    path.write_text(script)
    path.chmod(0o700)
    return path


def run_preflight(args: list[str], env: dict[str, str] | None = None) -> tuple[int, dict | None, str, str]:
    run_env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": os.environ.get("HOME", "/tmp")}
    if env:
        run_env.update(env)
    proc = subprocess.run(
        [sys.executable, "-I", str(PREFLIGHT), *args],
        capture_output=True,
        text=True,
        env=run_env,
        check=False,
    )
    payload = None
    if proc.stdout.strip():
        try:
            payload = json.loads(proc.stdout)
        except json.JSONDecodeError:
            payload = None
    return proc.returncode, payload, proc.stdout, proc.stderr


class PreflightChecks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.bundle = self.root / "bundle"
        self.manifest = make_bundle(self.bundle)
        self.scan_dir = self.root / "hermes/profiles/libetech/plugins"
        self.shared_scan_dir = self.root / "hermes/plugins"
        self.backup_dir = self.root / "backups"
        self.system_units = self.root / "etc/systemd/system"
        self.user_units = self.root / "home/iptech/.config/systemd/user"
        self.scan_dir.mkdir(parents=True)
        self.shared_scan_dir.mkdir(parents=True)
        self.backup_dir.mkdir(parents=True)
        self.system_units.mkdir(parents=True)
        self.user_units.mkdir(parents=True)
        write_plugin(self.scan_dir / "libetech-ai-os-bridge", version="0.3.6")
        write_plugin(self.scan_dir / "libetech-priority1", name="libetech-priority1", version="1.1.4")
        self.release_env = write_release_env(
            self.root / "config/release.env",
            [
                f'LIBETECH_BUILD_DIGEST={self.manifest["treeSha256"]}',
                "LIBETECH_RELEASE_VERSION=0.9.8",
                "LIBETECH_PLUGIN_VERSION=0.3.6",
            ],
        )
        (self.user_units / "libetech-ai-os.service").write_text(
            "[Unit]\nDescription=LibeTech AI OS\n[Service]\nExecStart=/opt/node server.js\n"
        )
        (self.user_units / "libetech-ai-os-outbox.service").write_text(
            "[Unit]\nDescription=Outbox\n[Service]\nExecStart=/usr/bin/python3 __init__.py --once\n"
        )
        self.capture = self.root / "psql-capture.jsonl"
        self.fake_psql = write_fake_psql(
            self.root / "fake-psql",
            versions=[f"{i:03d}" for i in range(1, 13)],
            capture_file=self.capture,
        )

    def tearDown(self):
        self.tmp.cleanup()

    def base_upgrade_args(self) -> list[str]:
        return [
            "--mode", "upgrade",
            "--bundle", str(self.bundle),
            "--plugin-scan-dir", str(self.scan_dir),
            "--plugin-scan-dir", str(self.shared_scan_dir),
            "--release-env", str(self.release_env),
            "--backup-dir", str(self.backup_dir),
            "--system-unit-dir", str(self.system_units),
            "--user-unit-dir", str(self.user_units),
            "--user-unit-owner", "iptech",
            "--expected-web-user", "iptech",
            "--psql-bin", str(self.fake_psql),
        ]

    def base_db_env(self) -> dict[str, str]:
        return {"PREFLIGHT_DATABASE_URL": "postgresql://ops_user:DB_SECRET_PASS_42@127.0.0.1:5547/libetech_ai_os"}

    # --- (a) Duplicate plugins & winner reporting (V1 primary acceptance criterion) ---

    def test_v1_duplicate_plugin_backup_makes_preflight_red_and_moving_outside_makes_it_green(self):
        """Incident D regression: 0.3.2 backup copy inside Hermes scan dir overrides 0.3.6."""
        dup_copy = write_plugin(self.scan_dir / "libetech-ai-os-bridge.bak-0.3.2", version="0.3.2")

        code, data, out, err = run_preflight(self.base_upgrade_args(), self.base_db_env())
        self.assertEqual(code, 1, f"expected red preflight, got stdout={out} stderr={err}")
        self.assertIsNotNone(data)
        self.assertFalse(data["ok"])
        codes = {e["code"] for e in data["errors"]}
        self.assertIn("PREFLIGHT-PLUGIN-DUPLICATE", codes)
        dups = data["checks"]["plugins"]["duplicates"]
        self.assertEqual(len(dups), 1)
        self.assertEqual(dups[0]["name"], "libetech-ai-os-bridge")
        self.assertEqual(dups[0]["winner"]["version"], "0.3.2")
        self.assertTrue(dups[0]["winner"]["path"].endswith("libetech-ai-os-bridge.bak-0.3.2"))

        # Move the 0.3.2 backup copy OUTSIDE the Hermes scan dir into external backup_dir.
        shutil.move(str(dup_copy), str(self.backup_dir / "libetech-ai-os-bridge.bak-0.3.2"))

        code2, data2, out2, err2 = run_preflight(self.base_upgrade_args(), self.base_db_env())
        self.assertEqual(code2, 0, f"expected green preflight after move, got stdout={out2} stderr={err2}")
        self.assertIsNotNone(data2)
        self.assertTrue(data2["ok"])
        self.assertEqual(data2["checks"]["plugins"]["duplicates"], [])

    def test_duplicate_plugin_across_two_scan_dirs_fails_and_respects_precedence_reporting(self):
        write_plugin(self.shared_scan_dir / "libetech-ai-os-bridge", version="0.3.2")

        # Two custom scan dirs across different roots: blocked, winner undetermined (Hermes has no custom tier).
        code, data, _, _ = run_preflight(self.base_upgrade_args(), self.base_db_env())
        self.assertEqual(code, 1)
        dup = data["checks"]["plugins"]["duplicates"][0]
        self.assertEqual(dup["precedence"], "last-wins")
        self.assertFalse(dup["winner_determined"])
        self.assertIsNone(dup["winner"])
        self.assertNotIn("bundled", (dup.get("winner_note") or "").lower())

        # --precedence first-wins is unsupported by Hermes: blocked, winner undetermined + warning.
        code_first, data_first, _, _ = run_preflight(
            self.base_upgrade_args() + ["--precedence", "first-wins"], self.base_db_env()
        )
        self.assertEqual(code_first, 1)
        dup_first = data_first["checks"]["plugins"]["duplicates"][0]
        self.assertEqual(dup_first["precedence"], "first-wins")
        self.assertFalse(dup_first["winner_determined"])
        self.assertIsNone(dup_first["winner"])
        self.assertIn("PREFLIGHT-PRECEDENCE-UNSUPPORTED", {w["code"] for w in data_first["warnings"]})

    def test_nested_copy_symlink_copy_and_symlink_cycle_are_handled(self):
        nested = write_plugin(self.scan_dir / "archive/libetech-ai-os-bridge", version="0.3.2")
        code, data, _, _ = run_preflight(self.base_upgrade_args(), self.base_db_env())
        self.assertEqual(code, 1)
        self.assertIn("PREFLIGHT-PLUGIN-DUPLICATE", {e["code"] for e in data["errors"]})
        shutil.rmtree(nested.parent)

        # Symlink copy inside the same scan dir causes Hermes to see two entries with same name.
        link = self.scan_dir / "zzz-bridge-link"
        link.symlink_to(self.scan_dir / "libetech-ai-os-bridge")
        code2, data2, _, _ = run_preflight(self.base_upgrade_args(), self.base_db_env())
        self.assertEqual(code2, 1)
        self.assertIn("PREFLIGHT-PLUGIN-DUPLICATE", {e["code"] for e in data2["errors"]})
        link.unlink()

        # Symlink cycle inside scan dir must not hang.
        cycle = self.scan_dir / "self-loop"
        cycle.symlink_to(self.scan_dir)
        code3, data3, _, _ = run_preflight(self.base_upgrade_args(), self.base_db_env())
        self.assertIsNotNone(data3)
        cycle.unlink()

    def test_plugin_yaml_malformed_or_version_skew_with_init_fails_closed(self):
        write_plugin(self.scan_dir / "broken-plugin", raw_yaml="description: missing name\n")
        code, data, _, _ = run_preflight(self.base_upgrade_args(), self.base_db_env())
        self.assertEqual(code, 1)
        self.assertIn("PREFLIGHT-PLUGIN-MANIFEST-INVALID", {e["code"] for e in data["errors"]})
        shutil.rmtree(self.scan_dir / "broken-plugin")

        # Half-upgraded plugin: plugin.yaml says 0.3.6 while __init__.py still says 0.3.2.
        write_plugin(self.scan_dir / "libetech-ai-os-bridge", version="0.3.6", init_version="0.3.2")
        code2, data2, _, _ = run_preflight(self.base_upgrade_args(), self.base_db_env())
        self.assertEqual(code2, 1)
        self.assertIn("PREFLIGHT-PLUGIN-VERSION-MISMATCH", {e["code"] for e in data2["errors"]})

    def test_duplicate_scan_root_alias_does_not_false_positive_and_missing_explicit_scan_dir_fails(self):
        alias = self.root / "scan-alias"
        alias.symlink_to(self.scan_dir)
        code, data, out, err = run_preflight(
            self.base_upgrade_args() + ["--plugin-scan-dir", str(alias)], self.base_db_env()
        )
        self.assertEqual(code, 0, f"stdout={out} stderr={err}")
        self.assertTrue(data["ok"])

        code_missing, data_missing, _, _ = run_preflight(
            self.base_upgrade_args() + ["--plugin-scan-dir", str(self.root / "no-such-dir")],
            self.base_db_env(),
        )
        self.assertEqual(code_missing, 1)
        self.assertIn("PREFLIGHT-SCAN-DIR-MISSING", {e["code"] for e in data_missing["errors"]})

    # --- (b) release.env matches bundle (digest/version) + secret non-leakage ---

    def test_release_env_mismatches_and_security_guards_fail_closed(self):
        # Digest mismatch
        bad_digest = write_release_env(
            self.root / "config/bad-digest.env",
            [f"LIBETECH_BUILD_DIGEST={'0' * 64}", "LIBETECH_RELEASE_VERSION=0.9.8"],
        )
        args = [str(bad_digest) if a == str(self.release_env) else a for a in self.base_upgrade_args()]
        code, data, _, _ = run_preflight(args, self.base_db_env())
        self.assertEqual(code, 1)
        self.assertIn("PREFLIGHT-RELEASE-DIGEST-MISMATCH", {e["code"] for e in data["errors"]})

        # Version mismatch
        bad_ver = write_release_env(
            self.root / "config/bad-ver.env",
            [f'LIBETECH_BUILD_DIGEST={self.manifest["treeSha256"]}', "LIBETECH_RELEASE_VERSION=0.9.7"],
        )
        args = [str(bad_ver) if a == str(self.release_env) else a for a in self.base_upgrade_args()]
        code, data, _, _ = run_preflight(args, self.base_db_env())
        self.assertEqual(code, 1)
        self.assertIn("PREFLIGHT-RELEASE-VERSION-MISMATCH", {e["code"] for e in data["errors"]})

        # Plugin version mismatch
        bad_plug = write_release_env(
            self.root / "config/bad-plug.env",
            [
                f'LIBETECH_BUILD_DIGEST={self.manifest["treeSha256"]}',
                "LIBETECH_RELEASE_VERSION=0.9.8",
                "LIBETECH_PLUGIN_VERSION=0.3.2",
            ],
        )
        args = [str(bad_plug) if a == str(self.release_env) else a for a in self.base_upgrade_args()]
        code, data, _, _ = run_preflight(args, self.base_db_env())
        self.assertEqual(code, 1)
        self.assertIn("PREFLIGHT-RELEASE-PLUGIN-VERSION-MISMATCH", {e["code"] for e in data["errors"]})

        # World-writable release.env
        self.release_env.chmod(0o666)
        code, data, _, _ = run_preflight(self.base_upgrade_args(), self.base_db_env())
        self.assertEqual(code, 1)
        self.assertIn("PREFLIGHT-RELEASE-ENV-UNSAFE", {e["code"] for e in data["errors"]})
        self.release_env.chmod(0o600)

        # Symlinked release.env
        sym_env = self.root / "config/sym.env"
        sym_env.symlink_to(self.release_env)
        args = [str(sym_env) if a == str(self.release_env) else a for a in self.base_upgrade_args()]
        code, data, _, _ = run_preflight(args, self.base_db_env())
        self.assertEqual(code, 1)
        self.assertIn("PREFLIGHT-RELEASE-ENV-UNSAFE", {e["code"] for e in data["errors"]})

    def test_release_env_never_leaks_secrets_even_with_malformed_lines(self):
        leaky = write_release_env(
            self.root / "config/leaky.env",
            [
                f'LIBETECH_BUILD_DIGEST={self.manifest["treeSha256"]}',
                "LIBETECH_RELEASE_VERSION=0.9.8",
                "DATABASE_URL=postgresql://admin:TOP_SECRET_PASSWORD_999@127.0.0.1:5547/db",
                "TELEGRAM_BOT_TOKEN=123456:ULTRA_SECRET_TOKEN_XYZ",
                "MALFORMED_LINE_WITH_SECRET_ABC",
            ],
        )
        args = [str(leaky) if a == str(self.release_env) else a for a in self.base_upgrade_args()]
        code, _, out, err = run_preflight(args, self.base_db_env())
        self.assertEqual(code, 1)
        combined = out + err
        for secret in ("TOP_SECRET_PASSWORD_999", "ULTRA_SECRET_TOKEN_XYZ", "MALFORMED_LINE_WITH_SECRET_ABC", "DB_SECRET_PASS_42"):
            self.assertNotIn(secret, combined)

    def test_tampered_bundle_file_fails_closed(self):
        (self.bundle / "bot-plugin/__init__.py").write_text('VERSION = "0.3.2"\n')
        code, data, _, _ = run_preflight(self.base_upgrade_args(), self.base_db_env())
        self.assertEqual(code, 1)
        self.assertIn("PREFLIGHT-BUNDLE-INVALID", {e["code"] for e in data["errors"]})

    # --- (c) Migration ledger (bundle + PostgreSQL) ---

    def test_migration_ledger_passes_cleanly_and_keeps_credentials_out_of_argv(self):
        code, data, out, err = run_preflight(
            self.base_upgrade_args() + ["--expected-schema-max", "012"], self.base_db_env()
        )
        self.assertEqual(code, 0, f"stdout={out} stderr={err}")
        ledger = data["checks"]["migration_ledger"]
        self.assertEqual(ledger["applied"], [f"{i:03d}" for i in range(1, 13)])
        self.assertEqual(ledger["pending"], ["013"])
        self.assertEqual(ledger["unknown_applied"], [])
        self.assertEqual(ledger["gaps"], [])

        calls = [json.loads(line) for line in self.capture.read_text().splitlines()]
        self.assertGreaterEqual(len(calls), 2)
        for call in calls:
            self.assertNotIn("DB_SECRET_PASS_42", " ".join(call["argv"]))
            self.assertEqual(call["pg_env"].get("PGPASSWORD"), "DB_SECRET_PASS_42")
            self.assertIn("default_transaction_read_only=on", call["pg_env"].get("PGOPTIONS", ""))
            self.assertIn("BEGIN READ ONLY;", call["sql"])

    def test_migration_ledger_detects_gap_unknown_version_wrong_baseline_and_db_error(self):
        # Gap: 001..011 and 013 applied, 012 missing
        gap_psql = write_fake_psql(self.root / "psql-gap", versions=[*(f"{i:03d}" for i in range(1, 12)), "013"])
        args = [str(gap_psql) if a == str(self.fake_psql) else a for a in self.base_upgrade_args()]
        code, data, _, _ = run_preflight(args, self.base_db_env())
        self.assertEqual(code, 1)
        self.assertIn("PREFLIGHT-LEDGER-GAP", {e["code"] for e in data["errors"]})
        self.assertEqual(data["checks"]["migration_ledger"]["gaps"], ["012"])

        # Unknown applied version ahead of bundle (099)
        ahead_psql = write_fake_psql(self.root / "psql-ahead", versions=[*(f"{i:03d}" for i in range(1, 14)), "099"])
        args = [str(ahead_psql) if a == str(self.fake_psql) else a for a in self.base_upgrade_args()]
        code, data, _, _ = run_preflight(args, self.base_db_env())
        self.assertEqual(code, 1)
        self.assertIn("PREFLIGHT-LEDGER-UNKNOWN-APPLIED", {e["code"] for e in data["errors"]})

        # Unexpected baseline schema max
        code, data, _, _ = run_preflight(
            self.base_upgrade_args() + ["--expected-schema-max", "011"], self.base_db_env()
        )
        self.assertEqual(code, 1)
        self.assertIn("PREFLIGHT-LEDGER-UNEXPECTED-STATE", {e["code"] for e in data["errors"]})

        # Missing schema_migrations table
        no_tbl = write_fake_psql(self.root / "psql-notbl", table_exists=False)
        args = [str(no_tbl) if a == str(self.fake_psql) else a for a in self.base_upgrade_args()]
        code, data, _, _ = run_preflight(args, self.base_db_env())
        self.assertEqual(code, 1)
        self.assertIn("PREFLIGHT-LEDGER-TABLE-MISSING", {e["code"] for e in data["errors"]})

        # DB failure must not leak DETAIL / password
        err_psql = write_fake_psql(
            self.root / "psql-err",
            fail_stderr="ERROR: auth failed\nDETAIL: secret_row_value_xyz DB_SECRET_PASS_42\n",
        )
        args = [str(err_psql) if a == str(self.fake_psql) else a for a in self.base_upgrade_args()]
        code, data, out, err = run_preflight(args, self.base_db_env())
        self.assertEqual(code, 1)
        self.assertIn("PREFLIGHT-LEDGER-DB-ERROR", {e["code"] for e in data["errors"]})
        self.assertNotIn("secret_row_value_xyz", out + err)
        self.assertNotIn("DB_SECRET_PASS_42", out + err)

        # Missing DB env without --skip-db-check fails closed in upgrade mode
        code, data, _, _ = run_preflight(self.base_upgrade_args(), {})
        self.assertEqual(code, 1)
        self.assertIn("PREFLIGHT-LEDGER-DB-REQUIRED", {e["code"] for e in data["errors"]})

    def test_bundle_missing_rollback_or_duplicate_migration_version_fails(self):
        b2 = self.root / "bundle-no-rb"
        m2 = make_bundle(b2, migrations=[*(f"{i:03d}_m.sql" for i in range(1, 14))], rollbacks=[])
        r2 = write_release_env(
            self.root / "config/r2.env",
            [f'LIBETECH_BUILD_DIGEST={m2["treeSha256"]}', "LIBETECH_RELEASE_VERSION=0.9.8"],
        )
        args = [
            str(b2) if a == str(self.bundle) else (str(r2) if a == str(self.release_env) else a)
            for a in self.base_upgrade_args()
        ]
        code, data, _, _ = run_preflight(args, self.base_db_env())
        self.assertEqual(code, 1)
        self.assertIn("PREFLIGHT-MIGRATION-MISSING-ROLLBACK", {e["code"] for e in data["errors"]})

        b_gap = self.root / "bundle-gap-mig"
        m_gap = make_bundle(b_gap, migrations=["001_a.sql", "003_c.sql"], rollbacks=[])
        r_gap = write_release_env(
            self.root / "config/r-gap.env",
            [f'LIBETECH_BUILD_DIGEST={m_gap["treeSha256"]}', "LIBETECH_RELEASE_VERSION=0.9.8"],
        )
        args = [
            str(b_gap) if a == str(self.bundle) else (str(r_gap) if a == str(self.release_env) else a)
            for a in self.base_upgrade_args()
        ]
        code, data, _, _ = run_preflight(args, self.base_db_env())
        self.assertEqual(code, 1)
        self.assertIn("PREFLIGHT-MIGRATION-GAP", {e["code"] for e in data["errors"]})

        b3 = self.root / "bundle-dup-mig"
        m3 = make_bundle(b3, migrations=["001_a.sql", "002_first.sql", "002_second.sql"], rollbacks=[])
        r3 = write_release_env(
            self.root / "config/r3.env",
            [f'LIBETECH_BUILD_DIGEST={m3["treeSha256"]}', "LIBETECH_RELEASE_VERSION=0.9.8"],
        )
        args = [
            str(b3) if a == str(self.bundle) else (str(r3) if a == str(self.release_env) else a)
            for a in self.base_upgrade_args()
        ]
        code, data, _, _ = run_preflight(args, self.base_db_env())
        self.assertEqual(code, 1)
        self.assertIn("PREFLIGHT-MIGRATION-DUPLICATE", {e["code"] for e in data["errors"]})

    # --- (d) Systemd unit user & scope ---

    def test_system_unit_without_user_or_root_dropin_fails(self):
        # DELIVERY-020 P0 scenario: outbox unit installed in /etc/systemd/system without User=
        (self.system_units / "libetech-ai-os-outbox-sys.service").write_text(
            "[Unit]\nDescription=Outbox\n[Service]\nExecStart=/usr/bin/python3 /home/iptech/.hermes/x.py\n"
        )
        code, data, _, _ = run_preflight(self.base_upgrade_args(), self.base_db_env())
        self.assertEqual(code, 1)
        self.assertIn("PREFLIGHT-UNIT-RUNS-AS-ROOT", {e["code"] for e in data["errors"]})
        (self.system_units / "libetech-ai-os-outbox-sys.service").unlink()

        # Drop-in override resets User= to root
        (self.system_units / "libetech-ai-os-extra.service").write_text(
            "[Service]\nUser=libetech-os\nExecStart=/bin/true\n"
        )
        dropin_dir = self.system_units / "libetech-ai-os-extra.service.d"
        dropin_dir.mkdir()
        (dropin_dir / "10-override.conf").write_text("[Service]\nUser=\n")
        code, data, _, _ = run_preflight(self.base_upgrade_args(), self.base_db_env())
        self.assertEqual(code, 1)
        self.assertIn("PREFLIGHT-UNIT-RUNS-AS-ROOT", {e["code"] for e in data["errors"]})

    def test_duplicate_unit_across_scopes_and_user_unit_with_user_directive_fail(self):
        # Same unit in both system and user scope
        (self.system_units / "libetech-ai-os.service").write_text(
            "[Service]\nUser=libetech-os\nExecStart=/bin/true\n"
        )
        code, data, _, _ = run_preflight(self.base_upgrade_args(), self.base_db_env())
        self.assertEqual(code, 1)
        self.assertIn("PREFLIGHT-UNIT-DUPLICATE-SCOPE", {e["code"] for e in data["errors"]})
        (self.system_units / "libetech-ai-os.service").unlink()

        # User unit setting User=
        (self.user_units / "libetech-ai-os-outbox.service").write_text(
            "[Service]\nUser=iptech\nExecStart=/usr/bin/python3 __init__.py --once\n"
        )
        code, data, _, _ = run_preflight(self.base_upgrade_args(), self.base_db_env())
        self.assertEqual(code, 1)
        self.assertIn("PREFLIGHT-USER-UNIT-INVALID-DIRECTIVE", {e["code"] for e in data["errors"]})

    def test_expected_web_user_mismatch_fails(self):
        args = [
            "libetech-os" if a == "iptech" and i > 0 and self.base_upgrade_args()[i - 1] == "--expected-web-user" else a
            for i, a in enumerate(self.base_upgrade_args())
        ]
        code, data, _, _ = run_preflight(args, self.base_db_env())
        self.assertEqual(code, 1)
        self.assertIn("PREFLIGHT-UNIT-USER-MISMATCH", {e["code"] for e in data["errors"]})

    # --- (e) Backup dir outside scan paths ---

    def test_backup_dir_inside_or_enclosing_scan_dir_and_backup_artifacts_in_scan_dir_fail(self):
        for bad_backup, expected_code in (
            (self.scan_dir, "PREFLIGHT-BACKUP-INSIDE-SCAN-DIR"),
            (self.scan_dir / "backups", "PREFLIGHT-BACKUP-INSIDE-SCAN-DIR"),
            (self.scan_dir.parent, "PREFLIGHT-BACKUP-CONTAINS-SCAN-DIR"),
        ):
            with self.subTest(bad_backup=bad_backup):
                args = [str(bad_backup) if a == str(self.backup_dir) else a for a in self.base_upgrade_args()]
                code, data, _, _ = run_preflight(args, self.base_db_env())
                self.assertEqual(code, 1)
                self.assertIn(expected_code, {e["code"] for e in data["errors"]})

        # Symlink pointing inside scan dir
        sym_backup = self.root / "sneaky-backup-link"
        sym_backup.symlink_to(self.scan_dir)
        args = [str(sym_backup) if a == str(self.backup_dir) else a for a in self.base_upgrade_args()]
        code, data, _, _ = run_preflight(args, self.base_db_env())
        self.assertEqual(code, 1)
        self.assertIn("PREFLIGHT-BACKUP-INSIDE-SCAN-DIR", {e["code"] for e in data["errors"]})

        # Stray backup directory inside scan dir even without plugin.yaml
        stray = self.scan_dir / "libetech-ai-os-bridge.bak"
        stray.mkdir()
        (stray / "__init__.py").write_text("# old copy\n")
        code, data, _, _ = run_preflight(self.base_upgrade_args(), self.base_db_env())
        self.assertEqual(code, 1)
        self.assertIn("PREFLIGHT-BACKUP-ARTIFACT-IN-SCAN-DIR", {e["code"] for e in data["errors"]})

    # --- Install mode (called by deploy/install-d1.sh) ---

    def test_install_mode_clean_passes_and_existing_bridge_under_any_name_fails(self):
        empty_scan = self.root / "install-scan/plugins"
        empty_scan.mkdir(parents=True)
        write_plugin(empty_scan / "libetech-priority1", name="libetech-priority1", version="1.1.4")
        empty_sys = self.root / "install-sys-units"
        empty_usr = self.root / "install-usr-units"
        empty_sys.mkdir()
        empty_usr.mkdir()

        install_args = [
            "--mode", "install",
            "--bundle", str(self.bundle),
            "--expected-digest", self.manifest["treeSha256"],
            "--plugin-scan-dir", str(empty_scan),
            "--backup-dir", str(self.backup_dir),
            "--system-unit-dir", str(empty_sys),
            "--user-unit-dir", str(empty_usr),
            "--expected-web-user", "libetech-os",
        ]
        code, data, out, err = run_preflight(install_args)
        self.assertEqual(code, 0, f"stdout={out} stderr={err}")
        self.assertTrue(data["ok"])

        # Stray renamed copy of libetech-ai-os-bridge inside scan dir blocks initial install!
        write_plugin(empty_scan / "old-bridge-copy", name="libetech-ai-os-bridge", version="0.3.2")
        code2, data2, _, _ = run_preflight(install_args)
        self.assertEqual(code2, 1)
        self.assertIn("PREFLIGHT-PLUGIN-ALREADY-EXISTS", {e["code"] for e in data2["errors"]})

    def test_install_d1_sh_invokes_preflight_isolated_and_before_mutations(self):
        text = (DEPLOY / "install-d1.sh").read_text()
        lines = [l for l in text.splitlines() if not l.lstrip().startswith("#")]
        at = lambda needle: next(i for i, l in enumerate(lines) if needle in l)

        preflight_line = at('$snap/deploy/preflight.py"')
        self.assertIn("python3 -I", lines[preflight_line])
        self.assertLess(at('tree=$(check_bundle "$snap")'), preflight_line)
        for mutation in ("apt-get", "useradd", "install -d", 'cp -a "$node_source"', "pg_createcluster", "pg_restore"):
            self.assertLess(preflight_line, at(mutation), mutation)
        self.assertIn('"deploy/preflight.py"', text, "check_bundle must require deploy/preflight.py in manifest")
        self.assertIn('--hermes-user="$hermes_user"', text, "install-d1.sh must pass --hermes-user=... to preflight.py")
        self.assertIn('runuser -u "$hermes_user"', text, "install-d1.sh must share hermes_user with Hermes install")

    def test_internal_plugin_file_named_backup_does_not_false_positive(self):
        (self.scan_dir / "libetech-priority1/backup_helper.py").write_text("# legitimate helper\n")
        code, data, out, err = run_preflight(self.base_upgrade_args(), self.base_db_env())
        self.assertEqual(code, 0, f"stdout={out} stderr={err}")
        self.assertTrue(data["ok"])

    def test_unreadable_dropin_fails_closed(self):
        (self.system_units / "libetech-ai-os-extra.service").write_text(
            "[Service]\nUser=libetech-os\nExecStart=/bin/true\n"
        )
        dropin_dir = self.system_units / "libetech-ai-os-extra.service.d"
        dropin_dir.mkdir()
        broken_dropin = dropin_dir / "99-broken.conf"
        broken_dropin.symlink_to(self.root / "nonexistent.conf")
        code, data, _, _ = run_preflight(self.base_upgrade_args(), self.base_db_env())
        self.assertEqual(code, 1)
        self.assertIn("PREFLIGHT-UNIT-UNREADABLE", {e["code"] for e in data["errors"]})

    # --- Round 2 (Claude Code #59 findings: P0-1, P1-1, P1-2, P2-1..P2-5) ---

    def test_p0_1_hermes_grouped_plugins_with_same_name_different_key_pass_green(self):
        """P0-1: Hermes bundled image_gen/fal and video_gen/fal have distinct Hermes keys and must NOT fail."""
        hermes_root = self.root / "hermes-p0"
        bundled = hermes_root / "hermes-agent/plugins"
        profile = hermes_root / "profiles/libetech"
        for group in ("image_gen", "video_gen"):
            for name in ("deepinfra", "fal", "openrouter", "xai"):
                write_plugin(bundled / group / name, name=name, version="1.0.0", init_version=None)
        # Also include a YAML document marker '---', multi-line quoted description, and a bundled plugin VERSION mismatch (warn only)
        (bundled / "image_gen/fal/plugin.yaml").write_text('---\nname: fal\nversion: 1.0\ndescription: "multi-line\n  description"\n...\n')
        write_plugin(profile / "plugins/libetech-ai-os-bridge", version="0.3.6")

        args = [
            "--mode", "upgrade",
            "--bundle", str(self.bundle),
            "--hermes-root", str(hermes_root),
            "--hermes-profile", str(profile),
            "--release-env", str(self.release_env),
            "--backup-dir", str(self.backup_dir),
            "--system-unit-dir", str(self.system_units),
            "--user-unit-dir", str(self.user_units),
            "--user-unit-owner", "iptech",
            "--expected-web-user", "iptech",
            "--psql-bin", str(self.fake_psql),
        ]
        code, data, out, err = run_preflight(args, self.base_db_env())
        self.assertEqual(code, 0, f"expected green on standard Hermes bundled plugins: stdout={out} stderr={err}")
        self.assertTrue(data["ok"])
        self.assertEqual(data["checks"]["plugins"]["duplicates"], [])
        keys = {p["key"] for p in data["checks"]["plugins"]["discovered"]}
        self.assertIn("image_gen/fal", keys)
        self.assertIn("video_gen/fal", keys)
        self.assertIn("libetech-ai-os-bridge", keys)

    def test_p1_1_plugin_yml_and_plugin_json_duplicates_are_detected(self):
        """P1-1: Old 0.3.2 bridge using plugin.yml or plugin.json in a non-backup dir must fail red."""
        for fname, content in (
            ("plugin.yml", 'name: libetech-ai-os-bridge\nversion: "0.3.2"\n'),
            ("plugin.json", json.dumps({"name": "libetech-ai-os-bridge", "version": "0.3.2"})),
        ):
            with self.subTest(manifest=fname):
                stray = self.scan_dir / "zz-bridge-032"
                stray.mkdir(parents=True, exist_ok=True)
                (stray / fname).write_text(content)
                try:
                    code, data, out, err = run_preflight(self.base_upgrade_args(), self.base_db_env())
                    self.assertEqual(code, 1, f"expected red for {fname}: stdout={out} stderr={err}")
                    self.assertIn("PREFLIGHT-PLUGIN-DUPLICATE", {e["code"] for e in data["errors"]})
                    dup = data["checks"]["plugins"]["duplicates"][0]
                    self.assertEqual(dup["winner"]["version"], "0.3.2")
                    self.assertTrue(dup["winner"]["path"].endswith("zz-bridge-032"))
                finally:
                    shutil.rmtree(stray)

    def test_p1_2_default_hermes_source_order_bundled_lt_user_reports_user_winner(self):
        """P1-2 / Round 3 C: Between bundled 0.3.2 and user ($HERMES_HOME/plugins) 0.3.6 (same dir), user wins."""
        hermes_root = self.root / "hermes-p1-2"
        bundled = hermes_root / "hermes-agent/plugins"
        profile = hermes_root / "profiles/libetech"
        write_plugin(bundled / "libetech-ai-os-bridge", version="0.3.2")
        write_plugin(profile / "plugins/libetech-ai-os-bridge", version="0.3.6")

        args = [
            "--mode", "upgrade",
            "--bundle", str(self.bundle),
            "--hermes-root", str(hermes_root),
            "--hermes-profile", str(profile),
            "--release-env", str(self.release_env),
            "--backup-dir", str(self.backup_dir),
            "--system-unit-dir", str(self.system_units),
            "--user-unit-dir", str(self.user_units),
            "--user-unit-owner", "iptech",
            "--expected-web-user", "iptech",
            "--psql-bin", str(self.fake_psql),
        ]
        code, data, out, err = run_preflight(args, self.base_db_env())
        self.assertEqual(code, 1, f"stdout={out} stderr={err}")
        self.assertIn("PREFLIGHT-PLUGIN-DUPLICATE", {e["code"] for e in data["errors"]})
        dup = data["checks"]["plugins"]["duplicates"][0]
        self.assertTrue(dup["winner_determined"])
        self.assertEqual(dup["winner"]["version"], "0.3.6")
        self.assertEqual(dup["winner"]["source"], "user")

    def test_strict_bridge_rule_catches_noncanonical_single_copy_and_grouped_bridge_duplicate(self):
        """Strict rule for libetech-ai-os-bridge: any copy outside canonical location or grouped duplicate fails."""
        # Grouped duplicate under archive/libetech-ai-os-bridge (different Hermes key, same bridge name)
        grouped = write_plugin(self.scan_dir / "group_x/libetech-ai-os-bridge", version="0.3.2")
        code, data, _, _ = run_preflight(self.base_upgrade_args(), self.base_db_env())
        self.assertEqual(code, 1)
        self.assertIn("PREFLIGHT-PLUGIN-DUPLICATE", {e["code"] for e in data["errors"]})
        shutil.rmtree(grouped.parent)

        # Single copy installed under wrong folder name (zz-bridge-032) instead of libetech-ai-os-bridge
        shutil.rmtree(self.scan_dir / "libetech-ai-os-bridge")
        write_plugin(self.scan_dir / "zz-bridge-032", version="0.3.6")
        code2, data2, _, _ = run_preflight(self.base_upgrade_args(), self.base_db_env())
        self.assertEqual(code2, 1)
        self.assertIn("PREFLIGHT-BRIDGE-NONCANONICAL", {e["code"] for e in data2["errors"]})

    def test_p2_1_does_not_descend_into_already_manifested_plugin_dir(self):
        """P2-1 / Round 3 E: Nested manifest at depth 2 (<bridge>/old) must be skipped because parent has a manifest."""
        nested_copy = self.scan_dir / "libetech-ai-os-bridge/old"
        write_plugin(nested_copy, version="0.3.2")
        code, data, out, err = run_preflight(self.base_upgrade_args(), self.base_db_env())
        self.assertEqual(code, 0, f"expected green (Hermes does not recurse into manifested plugin): stdout={out} stderr={err}")
        self.assertTrue(data["ok"])
        discovered_paths = [p["path"] for p in data["checks"]["plugins"]["discovered"]]
        self.assertFalse(any(p.endswith("/old") for p in discovered_paths))

    def test_p2_2_unreadable_or_explicit_missing_unit_dir_fails_closed(self):
        """P2-2: chmod 000 unit dir (hiding a root unit) must fail closed, never silently report 0 units."""
        locked = self.root / "locked-sys-units"
        locked.mkdir()
        (locked / "libetech-hidden.service").write_text("[Service]\nExecStart=/bin/true\n")
        locked.chmod(0o000)
        try:
            args = [str(locked) if a == str(self.system_units) else a for a in self.base_upgrade_args()]
            code, data, _, _ = run_preflight(args, self.base_db_env())
            self.assertEqual(code, 1)
            self.assertIn("PREFLIGHT-UNIT-DIR-UNREADABLE", {e["code"] for e in data["errors"]})
        finally:
            locked.chmod(0o700)

        missing = self.root / "missing-sys-units"
        args2 = [str(missing) if a == str(self.system_units) else a for a in self.base_upgrade_args()]
        code2, data2, _, _ = run_preflight(args2, self.base_db_env())
        self.assertEqual(code2, 1)
        self.assertIn("PREFLIGHT-UNIT-DIR-MISSING", {e["code"] for e in data2["errors"]})

    def test_p2_3_systemd_prefix_and_type_dropins_are_evaluated(self):
        """P2-3: service.d/*.conf and libetech-.service.d/*.conf overriding User=root must fail."""
        (self.system_units / "libetech-extra.service").write_text(
            "[Service]\nUser=libetech-os\nExecStart=/bin/true\n"
        )
        # Prefix drop-in libetech-.service.d/
        prefix_d = self.system_units / "libetech-.service.d"
        prefix_d.mkdir()
        (prefix_d / "10-root.conf").write_text("[Service]\nUser=root\n")
        code, data, _, _ = run_preflight(self.base_upgrade_args(), self.base_db_env())
        self.assertEqual(code, 1)
        self.assertIn("PREFLIGHT-UNIT-RUNS-AS-ROOT", {e["code"] for e in data["errors"]})
        shutil.rmtree(prefix_d)

        # Top-level service.d/ override (cleared when unit sets User=libetech-os? No, drop-ins apply AFTER unit file!)
        svc_d = self.system_units / "service.d"
        svc_d.mkdir()
        (svc_d / "10-root.conf").write_text("[Service]\nUser=\n")
        code2, data2, _, _ = run_preflight(self.base_upgrade_args(), self.base_db_env())
        self.assertEqual(code2, 1)
        self.assertIn("PREFLIGHT-UNIT-RUNS-AS-ROOT", {e["code"] for e in data2["errors"]})

    def test_p2_4_db_url_query_port_is_passed_to_psql(self):
        """P2-4: postgresql://u@/db?host=/tmp/sock&port=6000 must pass PGPORT=6000 and PGHOST=/tmp/sock."""
        code, data, out, err = run_preflight(
            self.base_upgrade_args(),
            {"PREFLIGHT_DATABASE_URL": "postgresql://ops_user@/libetech_ai_os?host=/tmp/pgsock&port=6000"},
        )
        self.assertEqual(code, 0, f"stdout={out} stderr={err}")
        calls = [json.loads(line) for line in self.capture.read_text().splitlines()]
        self.assertTrue(calls)
        self.assertEqual(calls[0]["pg_env"].get("PGHOST"), "/tmp/pgsock")
        self.assertEqual(calls[0]["pg_env"].get("PGPORT"), "6000")

    def test_p2_5_install_d1_sh_preflight_block_actually_halts_on_failure(self):
        """P2-5: Execute the real preflight block extracted from install-d1.sh; non-zero exit must stop install."""
        text = (DEPLOY / "install-d1.sh").read_text()
        start = text.index("hermes_user=")
        end = text.index("\n# Group IDs live on the server", start)
        block = text[start:end]

        fake_snap = self.root / "fake-snap"
        (fake_snap / "deploy").mkdir(parents=True)
        # Failing preflight.py -> bash block must exit 1 and NOT continue
        (fake_snap / "deploy/preflight.py").write_text("import sys\nsys.exit(1)\n")
        script = (
            "set -euo pipefail\n"
            f'snap={str(fake_snap)!r}\n'
            f'release_sha={"a" * 64!r}\n'
            + block
            + "\necho CONTINUED\n"
        )
        r_fail = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
        self.assertEqual(r_fail.returncode, 1)
        self.assertNotIn("CONTINUED", r_fail.stdout)
        self.assertIn("Operational preflight failed; nothing was installed.", r_fail.stderr)

        # Passing preflight.py -> bash block must exit 0 and continue
        (fake_snap / "deploy/preflight.py").write_text("import sys\nsys.exit(0)\n")
        r_ok = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
        self.assertEqual(r_ok.returncode, 0, r_ok.stderr)
        self.assertIn("CONTINUED", r_ok.stdout)

    # --- Round 3 (Claude Code A, C, D, E + Codex P1, P2) ---

    def test_round3_a_non_plain_yaml_name_and_version_fail_closed(self):
        """Round 3 A: YAML folded (>-, |), anchors (&n), tags (!!str), multiline, and escapes must fail closed."""
        cases = {
            "folded-block-name": 'name: >-\n  libetech-ai-os-bridge\nversion: "0.3.2"\n',
            "literal-block-name": 'name: |\n  libetech-ai-os-bridge\nversion: "0.3.2"\n',
            "anchor-name": 'name: &n libetech-ai-os-bridge\nversion: "0.3.2"\n',
            "tag-name": 'name: !!str libetech-ai-os-bridge\nversion: "0.3.2"\n',
            "empty-multiline-name": 'name:\n  libetech-ai-os-bridge\nversion: "0.3.2"\n',
            "plain-continuation-name": 'name: libetech-ai-os-\n  bridge\nversion: "0.3.2"\n',
            "double-quoted-escape-name": 'name: "libetech-ai-os-\\x62ridge"\nversion: "0.3.2"\n',
            "tag-version": 'name: helper-plugin\nversion: !!str 0.3.2\n',
            "anchor-version": 'name: helper-plugin\nversion: &v 0.3.2\n',
            "folded-version": 'name: helper-plugin\nversion: >-\n  0.3.2\n',
        }
        for label, raw_yaml in cases.items():
            with self.subTest(case=label):
                stray = self.scan_dir / "zz-bridge-032"
                stray.mkdir(parents=True, exist_ok=True)
                (stray / "plugin.yaml").write_text(raw_yaml)
                try:
                    code, data, out, err = run_preflight(self.base_upgrade_args(), self.base_db_env())
                    self.assertEqual(code, 1, f"{label}: expected red, got stdout={out} stderr={err}")
                    self.assertIn("PREFLIGHT-PLUGIN-MANIFEST-INVALID", {e["code"] for e in data["errors"]})
                finally:
                    shutil.rmtree(stray)

    def test_round3_c_hermes_root_plugins_not_general_layer_but_stray_bridge_caught(self):
        """Round 3 C: ~/.hermes/plugins is not a layer under $HERMES_HOME/plugins; valid unrelated plugins pass, stray bridge fails."""
        hermes_root = self.root / "hermes-r3-c"
        profile = hermes_root / "profiles/libetech"
        # Same valid unrelated plugin in both ~/.hermes/plugins and <profile>/plugins
        write_plugin(hermes_root / "plugins/disk-tool", name="disk-tool", version="1.0", init_version=None)
        write_plugin(profile / "plugins/disk-tool", name="disk-tool", version="1.0", init_version=None)
        write_plugin(profile / "plugins/libetech-ai-os-bridge", version="0.3.6")

        args = [
            "--mode", "upgrade",
            "--bundle", str(self.bundle),
            "--hermes-root", str(hermes_root),
            "--hermes-profile", str(profile),
            "--release-env", str(self.release_env),
            "--backup-dir", str(self.backup_dir),
            "--system-unit-dir", str(self.system_units),
            "--user-unit-dir", str(self.user_units),
            "--user-unit-owner", "iptech",
            "--expected-web-user", "iptech",
            "--psql-bin", str(self.fake_psql),
        ]
        code, data, out, err = run_preflight(args, self.base_db_env())
        self.assertEqual(code, 0, f"expected green for unrelated plugin in ~/.hermes/plugins: stdout={out} stderr={err}")
        self.assertTrue(data["ok"])
        self.assertEqual(data["checks"]["plugins"]["duplicates"], [])

        # Now drop a stray libetech-ai-os-bridge into ~/.hermes/plugins -> must be blocked!
        write_plugin(hermes_root / "plugins/libetech-ai-os-bridge", version="0.3.2")
        code2, data2, out2, err2 = run_preflight(args, self.base_db_env())
        self.assertEqual(code2, 1, f"expected red for stray bridge in ~/.hermes/plugins: stdout={out2} stderr={err2}")
        self.assertIn("PREFLIGHT-BRIDGE-NONCANONICAL", {e["code"] for e in data2["errors"]})

    def test_round3_c_cross_source_different_dir_names_marks_winner_undetermined(self):
        """Round 3 C / Codex P1: bundled/kanban vs user/other-dir (same key, different dir names) blocks and marks winner undetermined."""
        hermes_root = self.root / "hermes-r3-winner"
        bundled = hermes_root / "hermes-agent/plugins"
        profile = hermes_root / "profiles/libetech"
        write_plugin(bundled / "kanban", name="kanban", version="1.0.0", init_version=None)
        write_plugin(profile / "plugins/other-dir", name="kanban", version="1.1.0", init_version=None)
        write_plugin(profile / "plugins/libetech-ai-os-bridge", version="0.3.6")

        args = [
            "--mode", "upgrade",
            "--bundle", str(self.bundle),
            "--hermes-root", str(hermes_root),
            "--hermes-profile", str(profile),
            "--release-env", str(self.release_env),
            "--backup-dir", str(self.backup_dir),
            "--system-unit-dir", str(self.system_units),
            "--user-unit-dir", str(self.user_units),
            "--user-unit-owner", "iptech",
            "--expected-web-user", "iptech",
            "--psql-bin", str(self.fake_psql),
        ]
        code, data, out, err = run_preflight(args, self.base_db_env())
        self.assertEqual(code, 1, f"stdout={out} stderr={err}")
        self.assertIn("PREFLIGHT-PLUGIN-DUPLICATE", {e["code"] for e in data["errors"]})
        dups = [d for d in data["checks"]["plugins"]["duplicates"] if d["key"] == "kanban"]
        self.assertEqual(len(dups), 1)
        self.assertFalse(dups[0]["winner_determined"])
        self.assertIsNone(dups[0]["winner"])
        self.assertTrue(dups[0]["winner_note"])

    def test_round3_d_release_env_errors_never_echo_input_values(self):
        """Round 3 D / Codex P2: LIBETECH_PLUGIN_VERSION and other release.env errors name only keys, never input values."""
        bad_env = write_release_env(
            self.root / "config/bad-secret-values.env",
            [
                "LIBETECH_BUILD_DIGEST=SENTINEL_DIGEST_VAL_111",
                "LIBETECH_RELEASE_VERSION=SENTINEL_RELEASE_VAL_222",
                "LIBETECH_PLUGIN_VERSION=SENTINEL_PLUGIN_VAL_333",
                "SOURCE_SHA=SENTINEL_SOURCE_VAL_444",
                "LIBETECH_ARCHIVE_SHA256=SENTINEL_ARCHIVE_VAL_555",
            ],
        )
        args = [str(bad_env) if a == str(self.release_env) else a for a in self.base_upgrade_args()]
        code, data, out, err = run_preflight(args, self.base_db_env())
        self.assertEqual(code, 1)
        codes = {e["code"] for e in data["errors"]}
        self.assertIn("PREFLIGHT-RELEASE-PLUGIN-VERSION-MISMATCH", codes)
        plugin_err = next(e for e in data["errors"] if e["code"] == "PREFLIGHT-RELEASE-PLUGIN-VERSION-MISMATCH")
        self.assertIn("LIBETECH_PLUGIN_VERSION", plugin_err["message"])
        combined = out + "\n" + err
        for sentinel in (
            "SENTINEL_DIGEST_VAL_111",
            "SENTINEL_RELEASE_VAL_222",
            "SENTINEL_PLUGIN_VAL_333",
            "SENTINEL_SOURCE_VAL_444",
            "SENTINEL_ARCHIVE_VAL_555",
        ):
            self.assertNotIn(sentinel, combined, f"release.env value {sentinel} leaked to output!")

    def test_round3_nonsudo_install_runbook_command_passes_clean_and_blocks_stray_bridge(self):
        """Round 3 RUNBOOK §4.2: non-sudo install command (--archive + --user-unit-owner iptech) works verbatim."""
        hermes_root = self.root / "hermes-nonsudo"
        profile = hermes_root / "profiles/libetech"
        (profile / "plugins").mkdir(parents=True)
        empty_sys = self.root / "nonsudo-sys"
        empty_usr = self.root / "nonsudo-usr"
        empty_sys.mkdir()
        empty_usr.mkdir()
        archive = self.root / "pilot.dump"
        archive.write_bytes(b"PGDMP-test-payload\n")
        archive_sha = hashlib.sha256(archive.read_bytes()).hexdigest()

        cmd_args = [
            "--mode", "install",
            "--bundle", str(self.bundle),
            "--expected-digest", self.manifest["treeSha256"],
            "--archive", str(archive),
            "--backup-dir", str(self.backup_dir),
            "--hermes-root", str(hermes_root),
            "--hermes-profile", str(profile),
            "--system-unit-dir", str(empty_sys),
            "--user-unit-dir", str(empty_usr),
            "--user-unit-owner", "iptech",
        ]
        code, data, out, err = run_preflight(cmd_args, {"LIBETECH_ARCHIVE_SHA256": archive_sha})
        self.assertEqual(code, 0, f"expected green for RUNBOOK §4.2 command: stdout={out} stderr={err}")
        self.assertTrue(data["ok"])

        # Stray bridge in ~/.hermes/plugins blocks non-sudo initial install too.
        write_plugin(hermes_root / "plugins/libetech-ai-os-bridge", version="0.3.2")
        code2, data2, out2, err2 = run_preflight(cmd_args, {"LIBETECH_ARCHIVE_SHA256": archive_sha})
        self.assertEqual(code2, 1, f"expected red with stray bridge in ~/.hermes/plugins: stdout={out2} stderr={err2}")
        self.assertIn("PREFLIGHT-PLUGIN-ALREADY-EXISTS", {e["code"] for e in data2["errors"]})

    # --- Follow-up PR (Codex P1 on --plugin-scan-dir winner certainty) ---

    def test_plugin_scan_dir_cross_dir_different_names_matches_default_undetermined_winner(self):
        """P1: default config AND explicit --plugin-scan-dir <bundled> --plugin-scan-dir <user> both block with winner=null."""
        hermes_root = self.root / "hermes-p1-scandir"
        bundled = hermes_root / "hermes-agent/plugins"
        profile = hermes_root / "profiles/libetech"
        user_plugins = profile / "plugins"
        write_plugin(bundled / "kanban", name="kanban", version="1.0.0", init_version=None)
        write_plugin(user_plugins / "other-dir", name="kanban", version="1.1.0", init_version=None)
        write_plugin(user_plugins / "libetech-ai-os-bridge", version="0.3.6")

        common = [
            "--mode", "upgrade",
            "--bundle", str(self.bundle),
            "--release-env", str(self.release_env),
            "--backup-dir", str(self.backup_dir),
            "--system-unit-dir", str(self.system_units),
            "--user-unit-dir", str(self.user_units),
            "--user-unit-owner", "iptech",
            "--expected-web-user", "iptech",
            "--psql-bin", str(self.fake_psql),
        ]

        # 1. Default layout (--hermes-root + --hermes-profile, no --plugin-scan-dir)
        cmd_default = common + [
            "--hermes-root", str(hermes_root),
            "--hermes-profile", str(profile),
        ]
        # 2. Explicit --plugin-scan-dir (bundled then user) with --hermes-root + --hermes-profile
        cmd_explicit_known = cmd_default + [
            "--plugin-scan-dir", str(bundled),
            "--plugin-scan-dir", str(user_plugins),
        ]
        # 3. Explicit --plugin-scan-dir with arbitrary paths (neither matches default hermes_root/profile)
        arb_bundled = self.root / "arb-bundled"
        arb_user = self.root / "arb-user"
        write_plugin(arb_bundled / "kanban", name="kanban", version="1.0.0", init_version=None)
        write_plugin(arb_user / "other-dir", name="kanban", version="1.1.0", init_version=None)
        write_plugin(arb_user / "libetech-ai-os-bridge", version="0.3.6")
        cmd_explicit_arbitrary = common + [
            "--plugin-scan-dir", str(arb_bundled),
            "--plugin-scan-dir", str(arb_user),
        ]

        for label, cmd, expect_sources in (
            ("default", cmd_default, {"bundled", "user"}),
            ("explicit-known-hermes-dirs", cmd_explicit_known, {"bundled", "user"}),
            ("explicit-arbitrary-dirs", cmd_explicit_arbitrary, {"custom"}),
        ):
            with self.subTest(config=label):
                code, data, out, err = run_preflight(cmd, self.base_db_env())
                self.assertEqual(code, 1, f"{label}: stdout={out} stderr={err}")
                self.assertIn("PREFLIGHT-PLUGIN-DUPLICATE", {e["code"] for e in data["errors"]})
                dups = [d for d in data["checks"]["plugins"]["duplicates"] if d["key"] == "kanban"]
                self.assertEqual(len(dups), 1)
                self.assertFalse(dups[0]["winner_determined"], f"{label} falsely claimed winner={dups[0]['winner']}")
                self.assertIsNone(dups[0]["winner"])
                self.assertTrue(dups[0]["winner_note"])
                self.assertEqual({c["source"] for c in dups[0]["copies"]}, expect_sources)

    def test_plugin_scan_dir_keeps_standard_bundled_green_and_catches_stale_032_bridge(self):
        """With explicit --plugin-scan-dir <bundled> --plugin-scan-dir <user>: standard bundled plugins pass, stale 0.3.2 bridge fails."""
        hermes_root = self.root / "hermes-p1-std"
        bundled = hermes_root / "hermes-agent/plugins"
        profile = hermes_root / "profiles/libetech"
        user_plugins = profile / "plugins"
        for group in ("image_gen", "video_gen"):
            for name in ("deepinfra", "fal", "openrouter", "xai"):
                write_plugin(bundled / group / name, name=name, version="1.0.0", init_version=None)
        write_plugin(user_plugins / "libetech-ai-os-bridge", version="0.3.6")

        cmd = [
            "--mode", "upgrade",
            "--bundle", str(self.bundle),
            "--hermes-root", str(hermes_root),
            "--hermes-profile", str(profile),
            "--plugin-scan-dir", str(bundled),
            "--plugin-scan-dir", str(user_plugins),
            "--release-env", str(self.release_env),
            "--backup-dir", str(self.backup_dir),
            "--system-unit-dir", str(self.system_units),
            "--user-unit-dir", str(self.user_units),
            "--user-unit-owner", "iptech",
            "--expected-web-user", "iptech",
            "--psql-bin", str(self.fake_psql),
        ]
        code, data, out, err = run_preflight(cmd, self.base_db_env())
        self.assertEqual(code, 0, f"expected green on standard bundled plugins via --plugin-scan-dir: stdout={out} stderr={err}")
        self.assertTrue(data["ok"])
        self.assertEqual(data["checks"]["plugins"]["duplicates"], [])

        # Adding a stale 0.3.2 bridge copy inside user_plugins must still fail red and identify 0.3.2 as winner.
        stale = write_plugin(user_plugins / "zz-bridge-032", version="0.3.2")
        code2, data2, out2, err2 = run_preflight(cmd, self.base_db_env())
        self.assertEqual(code2, 1, f"expected red with stale 0.3.2 bridge: stdout={out2} stderr={err2}")
        self.assertIn("PREFLIGHT-PLUGIN-DUPLICATE", {e["code"] for e in data2["errors"]})
        dup = data2["checks"]["plugins"]["duplicates"][0]
        self.assertTrue(dup["winner_determined"])
        self.assertEqual(dup["winner"]["version"], "0.3.2")
        self.assertEqual(dup["winner"]["path"], str(stale))

    # --- V1b (P2-2, P2-3, P2-4, nit, #60 P2-a/P2-b/P2-c) ---

    def _hermes_upgrade_args(self, hermes_root: Path, profile: Path, extra: list[str] | None = None) -> list[str]:
        args = [
            "--mode", "upgrade",
            "--bundle", str(self.bundle),
            "--hermes-root", str(hermes_root),
            "--hermes-profile", str(profile),
            "--release-env", str(self.release_env),
            "--backup-dir", str(self.backup_dir),
            "--system-unit-dir", str(self.system_units),
            "--user-unit-dir", str(self.user_units),
            "--user-unit-owner", "iptech",
            "--expected-web-user", "iptech",
            "--psql-bin", str(self.fake_psql),
        ]
        if extra:
            args.extend(extra)
        return args

    def test_v1b_p2_2_unreadable_dirs_and_manifests_fail_closed(self):
        """V1b P2-2: mode 000 dirs/manifests in scan paths & ~/.hermes/plugins fail closed without printing contents."""
        hermes_root = self.root / "hermes-p2-2"
        profile = hermes_root / "profiles/libetech"
        write_plugin(profile / "plugins/libetech-ai-os-bridge", version="0.3.6")

        # Non-existent ~/.hermes/plugins is allowed (green).
        args = self._hermes_upgrade_args(hermes_root, profile)
        code_ok, data_ok, out_ok, err_ok = run_preflight(args, self.base_db_env())
        self.assertEqual(code_ok, 0, f"non-existent ~/.hermes/plugins should pass: stdout={out_ok} stderr={err_ok}")
        self.assertTrue(data_ok["ok"])

        # Repro3 P2-2: stray bridge under ~/.hermes/plugins/grp/old -> readable is red, mode 000 on old/grp/plugins MUST be red!
        stray_dir = write_plugin(hermes_root / "plugins/grp/old", version="0.3.2")
        code_r, data_r, _, _ = run_preflight(args, self.base_db_env())
        self.assertEqual(code_r, 1)
        self.assertIn("PREFLIGHT-BRIDGE-NONCANONICAL", {e["code"] for e in data_r["errors"]})

        for label, target in (
            ("depth2-old", stray_dir),
            ("depth1-grp", hermes_root / "plugins/grp"),
            ("root-plugins", hermes_root / "plugins"),
        ):
            with self.subTest(unreadable_dir=label):
                os.chmod(target, 0)
                try:
                    code, data, out, err = run_preflight(args, self.base_db_env())
                    self.assertEqual(code, 1, f"{label}: expected fail-closed red, got stdout={out} stderr={err}")
                    codes = {e["code"] for e in data["errors"]}
                    self.assertIn("PREFLIGHT-SCAN-DIR-UNREADABLE", codes)
                    msgs = [e["message"] for e in data["errors"] if e["code"] == "PREFLIGHT-SCAN-DIR-UNREADABLE"]
                    self.assertTrue(any(str(target) in m for m in msgs), msgs)
                finally:
                    os.chmod(target, 0o755)
        shutil.rmtree(hermes_root / "plugins")

        # Unreadable manifest (chmod 000) in profile scan dir AND in ~/.hermes/plugins -> PREFLIGHT-MANIFEST-UNREADABLE, no content leak!
        for label, mdir in (
            ("profile-manifest", profile / "plugins/locked-tool"),
            ("root-plugins-manifest", hermes_root / "plugins/neutral-locked"),
        ):
            with self.subTest(unreadable_manifest=label):
                mdir.mkdir(parents=True, exist_ok=True)
                mfile = mdir / "plugin.yaml"
                mfile.write_text('name: SECRET_MANIFEST_LEAK_TOKEN\nversion: "1.0"\n')
                os.chmod(mfile, 0)
                try:
                    code, data, out, err = run_preflight(args, self.base_db_env())
                    self.assertEqual(code, 1, f"{label}: expected red, got stdout={out} stderr={err}")
                    codes = {e["code"] for e in data["errors"]}
                    self.assertIn("PREFLIGHT-MANIFEST-UNREADABLE", codes)
                    self.assertNotIn("SECRET_MANIFEST_LEAK_TOKEN", out + "\n" + err)
                    msgs = [e["message"] for e in data["errors"] if e["code"] == "PREFLIGHT-MANIFEST-UNREADABLE"]
                    self.assertTrue(any(str(mfile) in m for m in msgs), msgs)
                finally:
                    os.chmod(mfile, 0o644)
                    shutil.rmtree(mdir)

        # Readable manifest in ~/.hermes/plugins with undetermined name (name: >-) must fail red, never silently skipped.
        bad_root = hermes_root / "plugins/neutral-folded"
        bad_root.mkdir(parents=True)
        (bad_root / "plugin.yaml").write_text('name: >-\n  libetech-ai-os-bridge\nversion: "0.3.2"\n')
        code_bad, data_bad, out_bad, err_bad = run_preflight(args, self.base_db_env())
        self.assertEqual(code_bad, 1, f"expected red for name: >- in ~/.hermes/plugins: stdout={out_bad} stderr={err_bad}")
        self.assertIn("PREFLIGHT-PLUGIN-MANIFEST-INVALID", {e["code"] for e in data_bad["errors"]})

    def test_v1b_p2_3_valid_hermes_plain_name_and_empty_null_version_accepted_except_bridge(self):
        """V1b P2-3: accept 6 Hermes-valid manifest forms on third-party plugins, handle null-version duplicates, keep bridge strict."""
        hermes_root = self.root / "hermes-p2-3"
        profile = hermes_root / "profiles/libetech"
        u = profile / "plugins"
        write_plugin(u / "libetech-ai-os-bridge", version="0.3.6")

        repro3_manifests = [
            ("my-plugin", 'name: My Plugin\nversion: "1.0"\n', "My Plugin", "1.0"),
            ("cong-cu", "name: công-cụ\nversion: 1\n", "công-cụ", "1"),
            ("ver-empty", "name: tool-empty\nversion:\n", "tool-empty", None),
            ("ver-empty-str", 'name: tool-empty-str\nversion: ""\n', "tool-empty-str", None),
            ("ver-null", "name: tool-null\nversion: null\n", "tool-null", None),
            ("ver-beta", "name: tool-beta\nversion: 2.0 (beta)\n", "tool-beta", "2.0 (beta)"),
        ]
        for folder, raw_yaml, _, _ in repro3_manifests:
            write_plugin(u / folder, raw_yaml=raw_yaml, init_version=None)

        args = self._hermes_upgrade_args(hermes_root, profile)
        code, data, out, err = run_preflight(args, self.base_db_env())
        self.assertEqual(code, 0, f"all 6 repro3 P2-3 manifests must pass: stdout={out} stderr={err}")
        self.assertTrue(data["ok"])
        by_key = {d["key"]: d for d in data["checks"]["plugins"]["discovered"]}
        for _, _, expect_key, expect_ver in repro3_manifests:
            self.assertIn(expect_key, by_key)
            self.assertEqual(by_key[expect_key]["version"], expect_ver)

        # Duplicate detection and winner selection must work cleanly when version is null.
        dup_null = write_plugin(u / "zz-tool-null-copy", raw_yaml="name: tool-null\nversion: null\n", init_version=None)
        code_dup, data_dup, out_dup, err_dup = run_preflight(args, self.base_db_env())
        self.assertEqual(code_dup, 1, f"stdout={out_dup} stderr={err_dup}")
        self.assertIn("PREFLIGHT-PLUGIN-DUPLICATE", {e["code"] for e in data_dup["errors"]})
        dup = [d for d in data_dup["checks"]["plugins"]["duplicates"] if d["key"] == "tool-null"][0]
        self.assertTrue(dup["winner_determined"])
        self.assertIsNone(dup["winner"]["version"])
        self.assertEqual(dup["winner"]["path"], str(dup_null))
        shutil.rmtree(dup_null)

        # Empty version followed by indented continuation must STILL fail closed!
        bad_cont = write_plugin(u / "bad-cont", raw_yaml="name: bad-cont\nversion:\n  1.0\n", init_version=None)
        code_c, data_c, _, _ = run_preflight(args, self.base_db_env())
        self.assertEqual(code_c, 1)
        self.assertIn("PREFLIGHT-PLUGIN-MANIFEST-INVALID", {e["code"] for e in data_c["errors"]})
        shutil.rmtree(bad_cont)

        # Strict bridge rule: libetech-ai-os-bridge still rejects empty/null/beta version!
        for label, bad_ver_yaml in (
            ("bridge-empty-ver", "name: libetech-ai-os-bridge\nversion:\n"),
            ("bridge-empty-str", 'name: libetech-ai-os-bridge\nversion: ""\n'),
            ("bridge-null-ver", "name: libetech-ai-os-bridge\nversion: null\n"),
            ("bridge-beta-ver", "name: libetech-ai-os-bridge\nversion: 2.0 (beta)\n"),
        ):
            with self.subTest(bridge_case=label):
                (u / "libetech-ai-os-bridge/plugin.yaml").write_text(bad_ver_yaml)
                code_b, data_b, out_b, err_b = run_preflight(args, self.base_db_env())
                self.assertEqual(code_b, 1, f"{label}: bridge must remain strict: stdout={out_b} stderr={err_b}")
                self.assertIn("PREFLIGHT-PLUGIN-MANIFEST-INVALID", {e["code"] for e in data_b["errors"]})

    def test_v1b_p2_4_mutation_guards_different_keys_neutral_root_bridge_and_bad_archive_sha(self):
        """V1b P2-4: catch mutations to len(keys)>1, parsed name check in ~/.hermes/plugins, and --archive SHA compare."""
        # 1. Kills `if len(keys) > 1:` -> `if False:` (depth-1 vs depth-2 bridge in same scan dir, same dir basename)
        grouped = write_plugin(self.scan_dir / "group_x/libetech-ai-os-bridge", version="0.3.2")
        try:
            code, data, out, err = run_preflight(self.base_upgrade_args(), self.base_db_env())
            self.assertEqual(code, 1, f"stdout={out} stderr={err}")
            dups = [d for d in data["checks"]["plugins"]["duplicates"] if d["match_kind"] == "bridge-name"]
            self.assertEqual(len(dups), 1)
            self.assertFalse(dups[0]["winner_determined"], "different Hermes keys must mark winner_determined=False")
            self.assertIsNone(dups[0]["winner"])
        finally:
            shutil.rmtree(grouped.parent)

        # 2. Kills `if parsed.get("name") == bundle_plugin_name:` -> `if False:` (NEUTRAL dir name under ~/.hermes/plugins)
        hermes_root = self.root / "hermes-p2-4"
        profile = hermes_root / "profiles/libetech"
        write_plugin(profile / "plugins/libetech-ai-os-bridge", version="0.3.6")
        write_plugin(hermes_root / "plugins/neutral-helper", name="libetech-ai-os-bridge", version="0.3.2")
        code_n, data_n, out_n, err_n = run_preflight(self._hermes_upgrade_args(hermes_root, profile), self.base_db_env())
        self.assertEqual(code_n, 1, f"neutral-named stray bridge in ~/.hermes/plugins must fail: stdout={out_n} stderr={err_n}")
        self.assertIn("PREFLIGHT-BRIDGE-NONCANONICAL", {e["code"] for e in data_n["errors"]})

        # 3. Kills `elif not hmac.compare_digest(sha256_file(archive_path), expected_arch):` -> `elif False:`
        archive = self.root / "pilot-bad-sha.dump"
        archive.write_bytes(b"PGDMP-actual-content\n")
        empty_scan = self.root / "p2-4-install-scan"
        empty_sys = self.root / "p2-4-install-sys"
        empty_usr = self.root / "p2-4-install-usr"
        for d in (empty_scan, empty_sys, empty_usr):
            d.mkdir(parents=True)
        install_args = [
            "--mode", "install",
            "--bundle", str(self.bundle),
            "--expected-digest", self.manifest["treeSha256"],
            "--archive", str(archive),
            "--plugin-scan-dir", str(empty_scan),
            "--backup-dir", str(self.backup_dir),
            "--system-unit-dir", str(empty_sys),
            "--user-unit-dir", str(empty_usr),
            "--user-unit-owner", "iptech",
        ]
        code_a, data_a, out_a, err_a = run_preflight(install_args, {"LIBETECH_ARCHIVE_SHA256": "0" * 64})
        self.assertEqual(code_a, 1, f"wrong archive SHA-256 must fail: stdout={out_a} stderr={err_a}")
        self.assertIn("PREFLIGHT-ARCHIVE-SHA-MISMATCH", {e["code"] for e in data_a["errors"]})

    def test_v1b_p2_a_plugin_scan_dir_bridge_location_and_explicit_symlink_user_dir(self):
        """V1b #60 P2-a: --plugin-scan-dir keeps stray ~/.hermes/plugins & bundled-only bridge checks + explicit symlink user dir."""
        # 1. Stray bridge in ~/.hermes/plugins with --plugin-scan-dir <bundled> <user>
        hermes_root = self.root / "hermes-p2-a-1"
        bundled = hermes_root / "hermes-agent/plugins"
        profile = hermes_root / "profiles/libetech"
        u = profile / "plugins"
        bundled.mkdir(parents=True)
        write_plugin(u / "libetech-ai-os-bridge", version="0.3.6")
        write_plugin(hermes_root / "plugins/libetech-ai-os-bridge", version="0.3.2")
        args1 = self._hermes_upgrade_args(hermes_root, profile, ["--plugin-scan-dir", str(bundled), "--plugin-scan-dir", str(u)])
        code1, data1, out1, err1 = run_preflight(args1, self.base_db_env())
        self.assertEqual(code1, 1, f"stdout={out1} stderr={err1}")
        self.assertIn("PREFLIGHT-BRIDGE-NONCANONICAL", {e["code"] for e in data1["errors"]})

        # 2. Only bridge copy sitting in bundled dir with --plugin-scan-dir <bundled> <user>
        hermes_root2 = self.root / "hermes-p2-a-2"
        bundled2 = hermes_root2 / "hermes-agent/plugins"
        profile2 = hermes_root2 / "profiles/libetech"
        u2 = profile2 / "plugins"
        u2.mkdir(parents=True)
        write_plugin(bundled2 / "libetech-ai-os-bridge", version="0.3.6")
        args2 = self._hermes_upgrade_args(hermes_root2, profile2, ["--plugin-scan-dir", str(bundled2), "--plugin-scan-dir", str(u2)])
        code2, data2, out2, err2 = run_preflight(args2, self.base_db_env())
        self.assertEqual(code2, 1, f"stdout={out2} stderr={err2}")
        self.assertIn("PREFLIGHT-BRIDGE-NONCANONICAL", {e["code"] for e in data2["errors"]})

        # 3. User plugins dir passed through an explicit symlink (kills P07 on Linux AND macOS!)
        hermes_root3 = self.root / "hermes-p2-a-3"
        bundled3 = hermes_root3 / "hermes-agent/plugins"
        profile3 = hermes_root3 / "profiles/libetech"
        u3 = profile3 / "plugins"
        bundled3.mkdir(parents=True)
        write_plugin(u3 / "libetech-ai-os-bridge", version="0.3.6")
        write_plugin(hermes_root3 / "plugins/neutral-stray", name="libetech-ai-os-bridge", version="0.3.2")
        user_symlink = self.root / "explicit-user-plugins-symlink"
        user_symlink.symlink_to(u3)
        args3 = self._hermes_upgrade_args(hermes_root3, profile3, ["--plugin-scan-dir", str(bundled3), "--plugin-scan-dir", str(user_symlink)])
        code3, data3, out3, err3 = run_preflight(args3, self.base_db_env())
        self.assertEqual(code3, 1, f"stdout={out3} stderr={err3}")
        scan_sources = {d["path"]: d["source"] for d in data3["checks"]["plugins"]["scan_dirs"]}
        self.assertEqual(scan_sources.get(str(user_symlink)), "user", f"symlink user dir lost 'user' source: {scan_sources}")
        self.assertIn("PREFLIGHT-BRIDGE-NONCANONICAL", {e["code"] for e in data3["errors"]})

    def test_v1b_p2_b_hermes_source_ranking_and_nit_winner_note(self):
        """V1b #60 P2-b & nit: rank bundled<user<project regardless of arg order; custom pairs undetermined; no 'bundled' note unless bundled present."""
        hermes_root = self.root / "hermes-p2-b"
        bundled = hermes_root / "hermes-agent/plugins"
        profile = hermes_root / "profiles/libetech"
        u = profile / "plugins"
        proj = self.root / "proj-plugins"
        write_plugin(u / "libetech-ai-os-bridge", version="0.3.6")
        write_plugin(bundled / "kanban", name="kanban", version="1.0.0", init_version=None)
        write_plugin(u / "kanban", name="kanban", version="1.1.0", init_version=None)

        # Repro4 P2-b: reversed --plugin-scan-dir <user> --plugin-scan-dir <bundled> MUST report user 1.1.0 (never 1.0.0!)
        args_rev = self._hermes_upgrade_args(hermes_root, profile, ["--plugin-scan-dir", str(u), "--plugin-scan-dir", str(bundled)])
        code, data, out, err = run_preflight(args_rev, self.base_db_env())
        self.assertEqual(code, 1, f"stdout={out} stderr={err}")
        dup = [d for d in data["checks"]["plugins"]["duplicates"] if d["key"] == "kanban"][0]
        self.assertTrue(dup["winner_determined"])
        self.assertEqual(dup["winner"]["version"], "1.1.0")
        self.assertEqual(dup["winner"]["source"], "user")

        # Project > user > bundled regardless of order
        write_plugin(proj / "kanban", name="kanban", version="2.0.0", init_version=None)
        args_proj = self._hermes_upgrade_args(
            hermes_root, profile,
            ["--plugin-scan-dir", str(u), "--plugin-scan-dir", str(bundled), "--project-plugin-dir", str(proj)],
        )
        code_p, data_p, _, _ = run_preflight(args_proj, self.base_db_env())
        self.assertEqual(code_p, 1)
        dup_p = [d for d in data_p["checks"]["plugins"]["duplicates"] if d["key"] == "kanban"][0]
        self.assertTrue(dup_p["winner_determined"])
        self.assertEqual(dup_p["winner"]["version"], "2.0.0")
        self.assertEqual(dup_p["winner"]["source"], "project")

        # Nit & P2-b: custom+custom (same OR different dir name), user+custom, two --project-plugin-dir, user+project (diff dir)
        # MUST be undetermined AND MUST NOT mention "bundled copy"!
        x = self.root / "custom-x"
        y = self.root / "custom-y"
        p1 = self.root / "proj-1"
        p2 = self.root / "proj-2"
        write_plugin(x / "aaa", name="kanban", version="1.0.0", init_version=None)
        write_plugin(y / "zzz", name="kanban", version="1.1.0", init_version=None)
        write_plugin(x / "same-name", name="same-name", version="1.0.0", init_version=None)
        write_plugin(y / "same-name", name="same-name", version="1.1.0", init_version=None)
        write_plugin(x / "libetech-ai-os-bridge", version="0.3.6")
        write_plugin(p1 / "p-one", name="proj-dup", version="1.0.0", init_version=None)
        write_plugin(p2 / "p-two", name="proj-dup", version="1.1.0", init_version=None)

        no_bundled_cases = [
            ("custom-custom-diff-dir", self._hermes_upgrade_args(hermes_root, profile, ["--plugin-scan-dir", str(x), "--plugin-scan-dir", str(y)]), "kanban"),
            ("custom-custom-same-dir", self._hermes_upgrade_args(hermes_root, profile, ["--plugin-scan-dir", str(x), "--plugin-scan-dir", str(y)]), "same-name"),
            ("user-custom", self._hermes_upgrade_args(hermes_root, profile, ["--plugin-scan-dir", str(u), "--plugin-scan-dir", str(y)]), "kanban"),
            ("two-project-dirs", self._hermes_upgrade_args(hermes_root, profile, ["--project-plugin-dir", str(p1), "--project-plugin-dir", str(p2)]), "proj-dup"),
        ]
        for label, case_args, target_key in no_bundled_cases:
            with self.subTest(no_bundled_case=label):
                c_code, c_data, c_out, c_err = run_preflight(case_args, self.base_db_env())
                self.assertEqual(c_code, 1, f"{label}: stdout={c_out} stderr={c_err}")
                c_dups = [d for d in c_data["checks"]["plugins"]["duplicates"] if d["key"] == target_key]
                self.assertEqual(len(c_dups), 1, f"{label}: {c_data['checks']['plugins']['duplicates']}")
                self.assertFalse(c_dups[0]["winner_determined"], f"{label} should be undetermined")
                self.assertIsNone(c_dups[0]["winner"])
                self.assertNotIn("bundled", (c_dups[0].get("winner_note") or "").lower(), f"{label} note={c_dups[0].get('winner_note')}")

    def test_v1b_p2_c_first_wins_marks_winner_undetermined_and_warns(self):
        """V1b #60 P2-c: --precedence first-wins is unsupported by Hermes; emits warning, sets winner=null, keeps blocking duplicates."""
        hermes_root = self.root / "hermes-p2-c"
        bundled = hermes_root / "hermes-agent/plugins"
        profile = hermes_root / "profiles/libetech"
        u = profile / "plugins"
        write_plugin(u / "libetech-ai-os-bridge", version="0.3.6")

        # Clean tree with --precedence first-wins: exit 0 + warning
        args = self._hermes_upgrade_args(hermes_root, profile, ["--precedence", "first-wins"])
        code0, data0, out0, err0 = run_preflight(args, self.base_db_env())
        self.assertEqual(code0, 0, f"stdout={out0} stderr={err0}")
        self.assertIn("PREFLIGHT-PRECEDENCE-UNSUPPORTED", {w["code"] for w in data0["warnings"]})

        # Duplicate with --precedence first-wins: exit 1, winner_determined=False, winner=None, warning present
        write_plugin(bundled / "kanban", name="kanban", version="1.0.0", init_version=None)
        write_plugin(u / "kanban", name="kanban", version="1.1.0", init_version=None)
        code1, data1, out1, err1 = run_preflight(args, self.base_db_env())
        self.assertEqual(code1, 1, f"stdout={out1} stderr={err1}")
        self.assertIn("PREFLIGHT-PLUGIN-DUPLICATE", {e["code"] for e in data1["errors"]})
        self.assertIn("PREFLIGHT-PRECEDENCE-UNSUPPORTED", {w["code"] for w in data1["warnings"]})
        dup = [d for d in data1["checks"]["plugins"]["duplicates"] if d["key"] == "kanban"][0]
        self.assertFalse(dup["winner_determined"])
        self.assertIsNone(dup["winner"])

    # --- V1b Round 2 (Codex P2 0111 & 5 YAML forms; Claude Code P2-1, P2-2 __init__.py 000, P2-3 V01..V21) ---

    def _hermes_install_args(self, hermes_root: Path, profile: Path, extra: list[str] | None = None) -> list[str]:
        empty_sys = self.root / "r2-empty-sys"
        empty_usr = self.root / "r2-empty-usr"
        empty_sys.mkdir(exist_ok=True)
        empty_usr.mkdir(exist_ok=True)
        args = [
            "--mode", "install",
            "--bundle", str(self.bundle),
            "--expected-digest", self.manifest["treeSha256"],
            "--hermes-root", str(hermes_root),
            "--hermes-profile", str(profile),
            "--backup-dir", str(self.backup_dir),
            "--system-unit-dir", str(empty_sys),
            "--user-unit-dir", str(empty_usr),
            "--user-unit-owner", "iptech",
        ]
        if extra:
            args.extend(extra)
        return args

    def test_v1b_r2_mode_0111_traverse_only_dirs_fail_closed(self):
        """V1b Round 2 #1 (Codex P2): mode 0111 dirs (bundled/user/group/plugin/~/.hermes/plugins) must fail PREFLIGHT-SCAN-DIR-UNREADABLE."""
        for mode in ("install", "upgrade"):
            for explicit in (False, True):
                for target_kind in (
                    "bundled-root",
                    "bundled-plugin",
                    "user-root",
                    "user-group",
                    "user-plugin",
                    "root-plugins",
                    "root-plugins-plugin",
                ):
                    with self.subTest(mode=mode, explicit=explicit, target=target_kind):
                        case_root = self.root / f"m0111-{mode}-{int(explicit)}-{target_kind}"
                        bundled = case_root / "hermes-agent/plugins"
                        profile = case_root / "profiles/libetech"
                        user_plugins = profile / "plugins"
                        root_plugins = case_root / "plugins"

                        write_plugin(bundled / "b-helper", name="b-helper", version="1.0", init_version=None)
                        write_plugin(user_plugins / "u-helper", name="u-helper", version="1.0", init_version=None)
                        write_plugin(user_plugins / "grp/g-helper", name="g-helper", version="1.0", init_version=None)
                        write_plugin(root_plugins / "r-helper", name="r-helper", version="1.0", init_version=None)
                        if mode == "upgrade":
                            write_plugin(user_plugins / "libetech-ai-os-bridge", version="0.3.6")

                        target_map = {
                            "bundled-root": bundled,
                            "bundled-plugin": bundled / "b-helper",
                            "user-root": user_plugins,
                            "user-group": user_plugins / "grp",
                            "user-plugin": user_plugins / "u-helper",
                            "root-plugins": root_plugins,
                            "root-plugins-plugin": root_plugins / "r-helper",
                        }
                        target = target_map[target_kind]
                        extra = ["--plugin-scan-dir", str(bundled), "--plugin-scan-dir", str(user_plugins)] if explicit else None
                        args = (
                            self._hermes_install_args(case_root, profile, extra)
                            if mode == "install"
                            else self._hermes_upgrade_args(case_root, profile, extra)
                        )
                        env = None if mode == "install" else self.base_db_env()

                        os.chmod(target, 0o111)
                        try:
                            code, data, out, err = run_preflight(args, env)
                            self.assertEqual(code, 1, f"{mode}/{explicit}/{target_kind}: expected red, got stdout={out} stderr={err}")
                            self.assertIsNotNone(data, f"stdout was not JSON: {out!r} stderr={err!r}")
                            codes = {e["code"] for e in data["errors"]}
                            self.assertIn("PREFLIGHT-SCAN-DIR-UNREADABLE", codes)
                            msgs = [e["message"] for e in data["errors"] if e["code"] == "PREFLIGHT-SCAN-DIR-UNREADABLE"]
                            self.assertTrue(any(str(target) in m for m in msgs), msgs)
                        finally:
                            os.chmod(target, 0o755)
                            shutil.rmtree(case_root)

    def test_v1b_r2_five_hermes_valid_yaml_forms_accepted_and_bridge_stays_strict(self):
        """V1b Round 2 #2 (Codex P2 / Claude Code P2-1): accept ?helper, :helper, quoted key, version ' ', version true/false; keep bridge strict."""
        hermes_root = self.root / "hermes-r2-yaml"
        bundled = hermes_root / "hermes-agent/plugins"
        profile = hermes_root / "profiles/libetech"
        u = profile / "plugins"
        bundled.mkdir(parents=True)
        write_plugin(u / "libetech-ai-os-bridge", version="0.3.6")

        five_forms = [
            ("q-helper", "name: ?helper\n", "?helper", None),
            ("c-helper", "name: :helper\n", ":helper", None),
            ("quoted-key", '"name": quoted-key-tool\n"version": "1.2"\n', "quoted-key-tool", "1.2"),
            ("single-quoted-key", "'name': single-quoted-tool\n", "single-quoted-tool", None),
            ("space-ver", 'name: space-ver-tool\nversion: " "\n', "space-ver-tool", " "),
            ("bool-true", "name: bool-true-tool\nversion: true\n", "bool-true-tool", "True"),
            ("bool-false", "name: bool-false-tool\nversion: false\n", "bool-false-tool", "False"),
        ]
        for folder, raw_yaml, _, _ in five_forms:
            write_plugin(u / folder, raw_yaml=raw_yaml, init_version=None)

        for label, extra in (
            ("default", None),
            ("explicit-scan-dir", ["--plugin-scan-dir", str(bundled), "--plugin-scan-dir", str(u)]),
        ):
            with self.subTest(config=label):
                code, data, out, err = run_preflight(self._hermes_upgrade_args(hermes_root, profile, extra), self.base_db_env())
                self.assertEqual(code, 0, f"{label}: all 5 forms must pass: stdout={out} stderr={err}")
                self.assertTrue(data["ok"])
                by_key = {d["key"]: d for d in data["checks"]["plugins"]["discovered"]}
                for _, _, expect_key, expect_ver in five_forms:
                    self.assertIn(expect_key, by_key)
                    self.assertEqual(by_key[expect_key]["version"], expect_ver)

        # Quoted key carrying bridge name as duplicate MUST still be caught!
        q_bridge = write_plugin(u / "zz-quoted-bridge", raw_yaml='"name": libetech-ai-os-bridge\n"version": "0.3.2"\n', init_version=None)
        code_qb, data_qb, _, _ = run_preflight(self._hermes_upgrade_args(hermes_root, profile), self.base_db_env())
        self.assertEqual(code_qb, 1)
        self.assertIn("PREFLIGHT-PLUGIN-DUPLICATE", {e["code"] for e in data_qb["errors"]})
        shutil.rmtree(q_bridge)

        # Duplicate top-level key via normal + quoted name MUST fail closed!
        dup_key = write_plugin(u / "zz-dup-key", raw_yaml='name: decoy\n"name": libetech-ai-os-bridge\n', init_version=None)
        code_dk, data_dk, _, _ = run_preflight(self._hermes_upgrade_args(hermes_root, profile), self.base_db_env())
        self.assertEqual(code_dk, 1)
        self.assertIn("PREFLIGHT-PLUGIN-MANIFEST-INVALID", {e["code"] for e in data_dk["errors"]})
        shutil.rmtree(dup_key)

        # Strict keep-closed cases MUST still fail PREFLIGHT-PLUGIN-MANIFEST-INVALID
        for label, bad_yaml in (
            ("explicit-key-space", "name: ? helper\n"),
            ("colon-space", "name: : helper\n"),
            ("whitespace-name", 'name: " "\n'),
            ("flow-mapping", "{name: flow-tool}\n"),
            ("list-version", "name: list-ver-tool\nversion: [1, 2]\n"),
            ("escape-name", 'name: "tool\\tx"\n'),
        ):
            with self.subTest(keep_strict=label):
                bad_dir = write_plugin(u / f"bad-{label}", raw_yaml=bad_yaml, init_version=None)
                try:
                    c_b, d_b, _, _ = run_preflight(self._hermes_upgrade_args(hermes_root, profile), self.base_db_env())
                    self.assertEqual(c_b, 1, f"{label} should stay blocked")
                    self.assertIn("PREFLIGHT-PLUGIN-MANIFEST-INVALID", {e["code"] for e in d_b["errors"]})
                finally:
                    shutil.rmtree(bad_dir)

        # Bridge plugin MUST STILL reject version: " ", true, false!
        for label, bad_bridge_yaml in (
            ("bridge-space-ver", 'name: libetech-ai-os-bridge\nversion: " "\n'),
            ("bridge-true-ver", "name: libetech-ai-os-bridge\nversion: true\n"),
            ("bridge-false-ver", "name: libetech-ai-os-bridge\nversion: false\n"),
        ):
            with self.subTest(bridge_strict=label):
                (u / "libetech-ai-os-bridge/plugin.yaml").write_text(bad_bridge_yaml)
                c_br, d_br, out_br, err_br = run_preflight(self._hermes_upgrade_args(hermes_root, profile), self.base_db_env())
                self.assertEqual(c_br, 1, f"{label}: bridge must stay strict: stdout={out_br} stderr={err_br}")
                self.assertIn("PREFLIGHT-PLUGIN-MANIFEST-INVALID", {e["code"] for e in d_br["errors"]})

    def test_v1b_r2_unreadable_init_py_returns_valid_json_error(self):
        """V1b Round 2 #3 (Claude Code P2-2): __init__.py mode 000 in user or bundled plugin exits 1 with valid JSON (no traceback)."""
        for location in ("user", "bundled"):
            for mode in ("install", "upgrade"):
                with self.subTest(location=location, mode=mode):
                    case_root = self.root / f"init000-{location}-{mode}"
                    bundled = case_root / "hermes-agent/plugins"
                    profile = case_root / "profiles/libetech"
                    u = profile / "plugins"
                    bundled.mkdir(parents=True)
                    u.mkdir(parents=True)
                    if mode == "upgrade":
                        write_plugin(u / "libetech-ai-os-bridge", version="0.3.6")

                    pdir = (u if location == "user" else bundled) / "locked-init-plugin"
                    write_plugin(pdir, name="locked-init-plugin", version="1.0.0", init_version="1.0.0")
                    init_file = pdir / "__init__.py"
                    init_file.write_text('VERSION = "1.0.0"\n# SECRET_INIT_LEAK_777\n')
                    os.chmod(init_file, 0)
                    try:
                        args = (
                            self._hermes_install_args(case_root, profile)
                            if mode == "install"
                            else self._hermes_upgrade_args(case_root, profile)
                        )
                        env = None if mode == "install" else self.base_db_env()
                        code, data, out, err = run_preflight(args, env)
                        self.assertEqual(code, 1, f"stdout={out} stderr={err}")
                        self.assertEqual(err, "", f"unexpected stderr traceback: {err}")
                        self.assertIsNotNone(data, f"stdout must be valid JSON, got: {out!r}")
                        self.assertFalse(data["ok"])
                        codes = {e["code"] for e in data["errors"]}
                        self.assertIn("PREFLIGHT-PLUGIN-FILE-UNREADABLE", codes)
                        msgs = [e["message"] for e in data["errors"] if e["code"] == "PREFLIGHT-PLUGIN-FILE-UNREADABLE"]
                        self.assertTrue(any(str(init_file) in m for m in msgs), msgs)
                        self.assertNotIn("SECRET_INIT_LEAK_777", out + "\n" + err)
                    finally:
                        os.chmod(init_file, 0o644)
                        shutil.rmtree(case_root)

    def test_v1b_r2_fail_closed_and_ranking_mutation_guards_v01_to_v21(self):
        """V1b Round 2 #4 (Claude Code P2-3): pin V08 (mandatory), V01, V02, V07, V14, V15, V20, V21 against mutations."""
        # V08 (mandatory): $HERMES_HOME mode 0444 -> stat(plugins) gets EACCES -> MUST fail red in BOTH install and upgrade!
        for mode in ("install", "upgrade"):
            with self.subTest(guard="V08", mode=mode):
                hr = self.root / f"v08-{mode}"
                prof = hr / "profiles/libetech"
                (prof / "plugins").mkdir(parents=True)
                os.chmod(prof, 0o444)
                try:
                    args = self._hermes_install_args(hr, prof) if mode == "install" else self._hermes_upgrade_args(hr, prof)
                    code, data, out, err = run_preflight(args, None if mode == "install" else self.base_db_env())
                    self.assertEqual(code, 1, f"V08/{mode}: stdout={out} stderr={err}")
                    self.assertIn("PREFLIGHT-SCAN-DIR-UNREADABLE", {e["code"] for e in data["errors"]})
                finally:
                    os.chmod(prof, 0o755)
                    shutil.rmtree(hr)

        # V01: $HERMES_HOME/plugins mode 000 in both install and upgrade
        for mode in ("install", "upgrade"):
            with self.subTest(guard="V01", mode=mode):
                hr = self.root / f"v01-{mode}"
                prof = hr / "profiles/libetech"
                u = prof / "plugins"
                write_plugin(u / "some-tool", name="some-tool", version="1.0", init_version=None)
                os.chmod(u, 0)
                try:
                    args = self._hermes_install_args(hr, prof) if mode == "install" else self._hermes_upgrade_args(hr, prof)
                    code, data, out, err = run_preflight(args, None if mode == "install" else self.base_db_env())
                    self.assertEqual(code, 1, f"V01/{mode}: stdout={out} stderr={err}")
                    self.assertIn("PREFLIGHT-SCAN-DIR-UNREADABLE", {e["code"] for e in data["errors"]})
                finally:
                    os.chmod(u, 0o755)
                    shutil.rmtree(hr)

        # V02: $HERMES_HOME/plugins mode 0444 (listable, not searchable -> stat(child) gets EACCES) in both install and upgrade
        for mode in ("install", "upgrade"):
            with self.subTest(guard="V02", mode=mode):
                hr = self.root / f"v02-{mode}"
                prof = hr / "profiles/libetech"
                u = prof / "plugins"
                write_plugin(u / "some-tool", name="some-tool", version="1.0", init_version=None)
                os.chmod(u, 0o444)
                try:
                    args = self._hermes_install_args(hr, prof) if mode == "install" else self._hermes_upgrade_args(hr, prof)
                    code, data, out, err = run_preflight(args, None if mode == "install" else self.base_db_env())
                    self.assertEqual(code, 1, f"V02/{mode}: stdout={out} stderr={err}")
                    self.assertIn("PREFLIGHT-SCAN-DIR-UNREADABLE", {e["code"] for e in data["errors"]})
                finally:
                    os.chmod(u, 0o755)
                    shutil.rmtree(hr)

        # V07: ~/.hermes/plugins is a symlink into locked target (both direct 000 dir and inside 000 parent -> stat EACCES)
        for mode in ("install", "upgrade"):
            for variant in ("direct-000", "parent-000"):
                with self.subTest(guard="V07", mode=mode, variant=variant):
                    hr = self.root / f"v07-{mode}-{variant}"
                    prof = hr / "profiles/libetech"
                    u = prof / "plugins"
                    u.mkdir(parents=True)
                    if mode == "upgrade":
                        write_plugin(u / "libetech-ai-os-bridge", version="0.3.6")
                    locked_parent = self.root / f"v07-locked-{mode}-{variant}"
                    locked_sub = locked_parent / "sub"
                    locked_sub.mkdir(parents=True)
                    if variant == "direct-000":
                        (hr / "plugins").symlink_to(locked_sub)
                        chmod_target = locked_sub
                    else:
                        (hr / "plugins").symlink_to(locked_sub)
                        chmod_target = locked_parent
                    os.chmod(chmod_target, 0)
                    try:
                        args = self._hermes_install_args(hr, prof) if mode == "install" else self._hermes_upgrade_args(hr, prof)
                        code, data, out, err = run_preflight(args, None if mode == "install" else self.base_db_env())
                        self.assertEqual(code, 1, f"V07/{mode}/{variant}: stdout={out} stderr={err}")
                        self.assertIn("PREFLIGHT-SCAN-DIR-UNREADABLE", {e["code"] for e in data["errors"]})
                    finally:
                        os.chmod(chmod_target, 0o755)
                        shutil.rmtree(locked_parent)
                        shutil.rmtree(hr)

        # V14: resolve_scan_dirs orders scan_dirs as bundled < user regardless of CLI order (independent of V15!)
        hr14 = self.root / "v14"
        b14 = hr14 / "hermes-agent/plugins"
        p14 = hr14 / "profiles/libetech"
        u14 = p14 / "plugins"
        b14.mkdir(parents=True)
        write_plugin(u14 / "libetech-ai-os-bridge", version="0.3.6")
        args14 = self._hermes_upgrade_args(hr14, p14, ["--plugin-scan-dir", str(u14), "--plugin-scan-dir", str(b14)])
        code14, data14, out14, err14 = run_preflight(args14, self.base_db_env())
        self.assertEqual(code14, 0, f"V14: stdout={out14} stderr={err14}")
        self.assertEqual([d["source"] for d in data14["checks"]["plugins"]["scan_dirs"]], ["bundled", "user"])

        # V15: _resolve_duplicate_winner ranks bundled < user even when check_plugins_and_backups is called with reversed specs directly!
        import importlib.util
        spec = importlib.util.spec_from_file_location("preflight_v15", PREFLIGHT)
        pf = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pf)
        write_plugin(b14 / "kanban", name="kanban", version="1.0.0", init_version=None)
        write_plugin(u14 / "kanban", name="kanban", version="1.1.0", init_version=None)
        errs15: list[dict] = []
        info15, _ = pf.check_plugins_and_backups(
            [(u14, True, "user"), (b14, True, "bundled")],
            mode="upgrade",
            precedence="last-wins",
            bundle_plugin_name="libetech-ai-os-bridge",
            backup_dirs=[self.backup_dir],
            hermes_root=hr14,
            errors=errs15,
            warnings=[],
        )
        dup15 = [d for d in info15["duplicates"] if d["key"] == "kanban"][0]
        self.assertTrue(dup15["winner_determined"])
        self.assertEqual(dup15["winner"]["version"], "1.1.0")
        self.assertEqual(dup15["winner"]["source"], "user")

        # V20: bundle bot-plugin/plugin.yaml with invalid/null/beta/bool bridge version MUST fail PREFLIGHT-BUNDLE-INVALID
        for bad_ver in ("null", "true", "2.0 (beta)"):
            with self.subTest(guard="V20", bad_ver=bad_ver):
                bad_bundle = self.root / f"v20-bundle-{bad_ver.replace(' ', '_')}"
                bad_man = make_bundle(
                    bad_bundle,
                    extra_files={"bot-plugin/plugin.yaml": f"name: libetech-ai-os-bridge\nversion: {bad_ver}\n".encode()},
                )
                args20 = [
                    "--mode", "install",
                    "--bundle", str(bad_bundle),
                    "--expected-digest", bad_man["treeSha256"],
                    "--plugin-scan-dir", str(self.shared_scan_dir),
                    "--backup-dir", str(self.backup_dir),
                    "--system-unit-dir", str(self.system_units),
                    "--user-unit-dir", str(self.user_units),
                ]
                code20, data20, out20, err20 = run_preflight(args20)
                self.assertEqual(code20, 1, f"V20/{bad_ver}: stdout={out20} stderr={err20}")
                self.assertIn("PREFLIGHT-BUNDLE-INVALID", {e["code"] for e in data20["errors"]})

        # V21: same dir passed via both --plugin-scan-dir (custom) and --project-plugin-dir (project) keeps higher rank 'project'
        proj_dup_dir = self.root / "v21-shared-proj"
        proj_dup_dir.mkdir(parents=True)
        args21 = self._hermes_upgrade_args(
            hr14,
            p14,
            ["--plugin-scan-dir", str(proj_dup_dir), "--project-plugin-dir", str(proj_dup_dir)],
        )
        # Note: bridge is not in proj_dup_dir so only checking scan_dirs deduplication + source retention
        _, data21, out21, err21 = run_preflight(args21, self.base_db_env())
        self.assertIsNotNone(data21, f"V21: stdout={out21} stderr={err21}")
        self.assertEqual(len(data21["checks"]["plugins"]["scan_dirs"]), 1)
        self.assertEqual(data21["checks"]["plugins"]["scan_dirs"][0]["source"], "project")

    # --- V1c (root Hermes identity drop, P2-1 skipped dirs, P2-2 V03, nit-2, nit-3 R2l/R2h) ---

    def test_v1c_p2_1_hermes_skipped_plugin_dirs_are_ignored_everywhere(self):
        """V1c P2-1: __x__ and external tool dirs (.claude-plugin etc.) are skipped at all depths in all walkers."""
        for mode in ("install", "upgrade"):
            with self.subTest(mode=mode):
                hr = self.root / f"v1c-skip-{mode}"
                bundled = hr / "hermes-agent/plugins"
                prof = hr / "profiles/libetech"
                u = prof / "plugins"
                rp = hr / "plugins"
                bundled.mkdir(parents=True)
                if mode == "upgrade":
                    write_plugin(u / "libetech-ai-os-bridge", version="0.3.6")

                # Real grouped plugin next to mode 0111 __cache__ and .claude-plugin + depth-1 mode 000 __locked__
                write_plugin(u / "grp/real", name="real", version="1.0", init_version=None)
                (u / "grp/__cache__").mkdir(parents=True)
                (u / "grp/.claude-plugin").mkdir(parents=True)
                (u / "__locked__").mkdir(parents=True)
                # Dunder dir with duplicate manifest -> must NOT create a duplicate
                write_plugin(u / "__vendor__", name="real", version="0.9", init_version=None)
                write_plugin(bundled / "__vendor__", name="real", version="0.8", init_version=None)
                # External tool plugin dirs carrying bridge name -> must NOT trigger bridge errors
                for ext_dir in (".claude-plugin", ".codex-plugin", ".cursor-plugin", ".devin-plugin", ".kimi-plugin"):
                    p = u / "tool" / ext_dir
                    p.mkdir(parents=True, exist_ok=True)
                    (p / "plugin.json").write_text('{"name": "libetech-ai-os-bridge", "version": "0.3.2"}\n')
                # Same inside ~/.hermes/plugins (mode 0111 __cache__, mode 000 __locked__, and .claude-plugin with bridge manifest)
                (rp / "grp/__cache__").mkdir(parents=True)
                (rp / "grp/.claude-plugin").mkdir(parents=True)
                (rp / "__locked__").mkdir(parents=True)
                (rp / "tool/.claude-plugin").mkdir(parents=True)
                (rp / "tool/.claude-plugin/plugin.json").write_text('{"name": "libetech-ai-os-bridge", "version": "0.3.2"}\n')

                locked_0111 = [
                    u / "grp/__cache__",
                    u / "grp/.claude-plugin",
                    rp / "grp/__cache__",
                    rp / "grp/.claude-plugin",
                ]
                locked_000 = [
                    u / "__locked__",
                    rp / "__locked__",
                ]
                for d in locked_0111:
                    os.chmod(d, 0o111)
                for d in locked_000:
                    os.chmod(d, 0)
                try:
                    args = self._hermes_install_args(hr, prof) if mode == "install" else self._hermes_upgrade_args(hr, prof)
                    code, data, out, err = run_preflight(args, None if mode == "install" else self.base_db_env())
                    self.assertEqual(code, 0, f"skipped dirs should not fail ({mode}): stdout={out} stderr={err}")
                    self.assertTrue(data["ok"])
                    keys = {p["key"] for p in data["checks"]["plugins"]["discovered"]}
                    self.assertIn("grp/real", keys)
                    self.assertEqual(data["checks"]["plugins"]["duplicates"], [])

                    # Real bridge in normal dir MUST still be caught!
                    write_plugin(u / "zz-real-bridge-copy", name="libetech-ai-os-bridge", version="0.3.2")
                    code2, data2, out2, err2 = run_preflight(args, None if mode == "install" else self.base_db_env())
                    self.assertEqual(code2, 1, f"real bridge copy must still fail ({mode}): stdout={out2} stderr={err2}")
                    expected = "PREFLIGHT-PLUGIN-ALREADY-EXISTS" if mode == "install" else "PREFLIGHT-PLUGIN-DUPLICATE"
                    self.assertIn(expected, {e["code"] for e in data2["errors"]})
                finally:
                    for d in locked_0111 + locked_000:
                        os.chmod(d, 0o755)
                    shutil.rmtree(hr)

    def test_v1c_p2_2_v03_depth2_non_searchable_modes_fail_closed(self):
        """V1c P2-2: grp/tool at mode 0444/0644/0400 in user, bundled, and ~/.hermes/plugins kills V03 in install & upgrade."""
        for mode in ("install", "upgrade"):
            for perm in (0o444, 0o644, 0o400):
                for loc in ("user", "bundled", "root-plugins"):
                    with self.subTest(mode=mode, perm=oct(perm), loc=loc):
                        hr = self.root / f"v03-{mode}-{oct(perm)}-{loc}"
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
                        os.chmod(target, perm)
                        try:
                            args = self._hermes_install_args(hr, prof) if mode == "install" else self._hermes_upgrade_args(hr, prof)
                            code, data, out, err = run_preflight(args, None if mode == "install" else self.base_db_env())
                            self.assertEqual(code, 1, f"V03 {mode}/{oct(perm)}/{loc}: stdout={out} stderr={err}")
                            self.assertIn("PREFLIGHT-SCAN-DIR-UNREADABLE", {e["code"] for e in data["errors"]})
                        finally:
                            os.chmod(target, 0o755)
                            shutil.rmtree(hr)

    def test_v1c_nit2_quoted_key_requires_whitespace_after_colon(self):
        """V1c nit-2: '\"name\":tool' (no whitespace after ':') is rejected by Hermes and must fail PLUGIN-MANIFEST-INVALID."""
        hr = self.root / "v1c-nit2"
        prof = hr / "profiles/libetech"
        u = prof / "plugins"
        write_plugin(u / "libetech-ai-os-bridge", version="0.3.6")

        # Control: single-quoted and double-quoted WITH space after ':' remain accepted
        write_plugin(u / "ok-single", raw_yaml="'name': ok-single\n", init_version=None)
        write_plugin(u / "ok-double", raw_yaml='"name": ok-double\n"version":\n', init_version=None)
        args = self._hermes_upgrade_args(hr, prof)
        code_ok, data_ok, out_ok, err_ok = run_preflight(args, self.base_db_env())
        self.assertEqual(code_ok, 0, f"stdout={out_ok} stderr={err_ok}")

        for label, bad_yaml in (
            ("double-no-space", '"name":tool\n'),
            ("single-no-space", "'name':tool\n"),
            ("version-no-space", 'name: valid-tool\n"version":1.0\n'),
            ("secondary-no-space", 'name: valid-tool\n"name":tool\n'),
        ):
            with self.subTest(case=label):
                bad = u / f"bad-{label}"
                bad.mkdir()
                (bad / "plugin.yaml").write_text(bad_yaml)
                try:
                    c, d, out, err = run_preflight(args, self.base_db_env())
                    self.assertEqual(c, 1, f"{label}: expected invalid, got stdout={out} stderr={err}")
                    self.assertIn("PREFLIGHT-PLUGIN-MANIFEST-INVALID", {e["code"] for e in d["errors"]})
                finally:
                    shutil.rmtree(bad)

    def test_v1c_nit3_pins_r2l_duplicate_key_and_r2h_manifest_only_plugin(self):
        """V1c nit-3: pin R2l (duplicate name: bridge then decoy with valid version) and R2h (plugin without __init__.py)."""
        hr = self.root / "v1c-nit3"
        prof = hr / "profiles/libetech"
        u = prof / "plugins"
        write_plugin(u / "libetech-ai-os-bridge", version="0.3.6")

        # R2h: plugin with ONLY plugin.yaml and NO __init__.py MUST pass green!
        manifest_only = u / "manifest-only-plugin"
        manifest_only.mkdir(parents=True)
        (manifest_only / "plugin.yaml").write_text('name: manifest-only-plugin\nversion: "1.0.0"\n')
        self.assertFalse((manifest_only / "__init__.py").exists())

        args = self._hermes_upgrade_args(hr, prof)
        code_ok, data_ok, out_ok, err_ok = run_preflight(args, self.base_db_env())
        self.assertEqual(code_ok, 0, f"R2h manifest-only plugin must pass green: stdout={out_ok} stderr={err_ok}")
        found = [p for p in data_ok["checks"]["plugins"]["discovered"] if p["key"] == "manifest-only-plugin"]
        self.assertEqual(len(found), 1)
        self.assertIsNone(found[0]["sha256_init"])

        # R2l: duplicate 'name' with bridge FIRST and decoy SECOND + valid version MUST fail PLUGIN-MANIFEST-INVALID!
        dup_r2l = u / "dup-r2l-plugin"
        dup_r2l.mkdir(parents=True)
        (dup_r2l / "plugin.yaml").write_text('name: libetech-ai-os-bridge\nname: decoy\nversion: "0.3.6"\n')
        code_dup, data_dup, out_dup, err_dup = run_preflight(args, self.base_db_env())
        self.assertEqual(code_dup, 1, f"R2l duplicate name must fail: stdout={out_dup} stderr={err_dup}")
        self.assertIn("PREFLIGHT-PLUGIN-MANIFEST-INVALID", {e["code"] for e in data_dup["errors"]})

    def test_v1c_root_identity_unverified_unit_guards(self):
        """V1c #1 unit guards: when euid==0 cannot resolve/drop to a non-root Hermes user, fail PREFLIGHT-HERMES-IDENTITY-UNVERIFIED."""
        import importlib.util
        from unittest import mock

        spec = importlib.util.spec_from_file_location("preflight_v1c_id", PREFLIGHT)
        pf = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pf)

        hr = self.root / "v1c-root-unit"
        prof = hr / "profiles/libetech"
        (prof / "plugins").mkdir(parents=True)

        for bad_user in ("", "root", "0", "nonexistent_hermes_user_xyz_999"):
            with self.subTest(bad_user=bad_user):
                errs: list[dict] = []
                with mock.patch.object(pf.os, "geteuid", return_value=0):
                    pinfo, _ = pf.check_plugins_and_backups(
                        pf.resolve_scan_dirs(None, hr, prof, "install"),
                        mode="install",
                        precedence="last-wins",
                        bundle_plugin_name="libetech-ai-os-bridge",
                        backup_dirs=[self.backup_dir],
                        hermes_root=hr,
                        hermes_user=bad_user,
                        errors=errs,
                        warnings=[],
                    )
                self.assertIn("PREFLIGHT-HERMES-IDENTITY-UNVERIFIED", {e["code"] for e in errs})
                self.assertFalse(pinfo["identity"]["privilege_dropped"])

        # Also simulate OSError during dropped-privilege worker execution (e.g., restricted container / cannot setuid)
        errs_os: list[dict] = []
        fake_pw = mock.MagicMock(pw_name="iptech", pw_uid=1000, pw_gid=1000, pw_dir="/home/iptech")
        with (
            mock.patch.object(pf.os, "geteuid", return_value=0),
            mock.patch.object(pf.pwd, "getpwnam", return_value=fake_pw),
            mock.patch.object(pf.subprocess, "run", side_effect=PermissionError("setuid blocked")),
        ):
            pinfo_os, _ = pf.check_plugins_and_backups(
                pf.resolve_scan_dirs(None, hr, prof, "install"),
                mode="install",
                precedence="last-wins",
                bundle_plugin_name="libetech-ai-os-bridge",
                backup_dirs=[self.backup_dir],
                hermes_root=hr,
                hermes_user="iptech",
                errors=errs_os,
                warnings=[],
            )
        self.assertIn("PREFLIGHT-HERMES-IDENTITY-UNVERIFIED", {e["code"] for e in errs_os})
        self.assertFalse(pinfo_os["identity"]["privilege_dropped"])

    # --- V1c Round 2 (P2-1 is_skipped_plugin_dir, P2-2 schema+resuid, P2-3 N_97/N_uid0, P2-4 guards, nit-3, nit-4) ---

    def test_v1c_r2_p2_1_is_skipped_plugin_dir_exact_hermes_rule(self):
        """V1c R2 P2-1: match Hermes caafe538 exactly (no length gate on __...__); kills N_skip_len."""
        import importlib.util

        spec = importlib.util.spec_from_file_location("preflight_v1c_r2_skip", PREFLIGHT)
        pf = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pf)

        for skipped in ("__", "___", "____", "_____", "__pycache__", "__a__", ".claude-plugin", ".kimi-plugin"):
            self.assertTrue(pf.is_skipped_plugin_dir(skipped), f"{skipped!r} must be skipped like Hermes caafe538")
        for kept in ("_x_", "__x", "x__", "_", "claude-plugin", "real"):
            self.assertFalse(pf.is_skipped_plugin_dir(kept), f"{kept!r} must NOT be skipped")

        hr = self.root / "v1c-r2-skip"
        prof = hr / "profiles/libetech"
        u = prof / "plugins"
        rp = hr / "plugins"
        write_plugin(u / "libetech-ai-os-bridge", version="0.3.6")

        # Short dunder dirs (__, ___, ____, _____) carrying bridge manifests or mode 0111 MUST be ignored
        locked: list[Path] = []
        for idx, dname in enumerate(("__", "___", "____", "_____")):
            write_plugin(u / dname, name="libetech-ai-os-bridge", version="0.3.2")
            write_plugin(rp / dname, name="libetech-ai-os-bridge", version="0.3.2")
            gdir = u / "grp" / dname
            gdir.mkdir(parents=True, exist_ok=True)
            os.chmod(gdir, 0o111)
            locked.append(gdir)
        # Non-skipped edge names MUST be discovered
        for keep_name in ("_x_", "__x", "x__", "_"):
            write_plugin(u / keep_name, name=f"plug-{keep_name}", version="1.0", init_version=None)

        try:
            code, data, out, err = run_preflight(self._hermes_upgrade_args(hr, prof), self.base_db_env())
            self.assertEqual(code, 0, f"short dunder dirs must be skipped: stdout={out} stderr={err}")
            discovered_keys = {p["key"] for p in data["checks"]["plugins"]["discovered"]}
            for keep_name in ("_x_", "__x", "x__", "_"):
                self.assertIn(f"plug-{keep_name}", discovered_keys)
            # Bridge inside non-skipped _x_ MUST still be caught
            write_plugin(u / "_x_", name="libetech-ai-os-bridge", version="0.3.2")
            code2, data2, out2, err2 = run_preflight(self._hermes_upgrade_args(hr, prof), self.base_db_env())
            self.assertEqual(code2, 1, f"bridge inside _x_ must fail: stdout={out2} stderr={err2}")
            self.assertIn("PREFLIGHT-PLUGIN-DUPLICATE", {e["code"] for e in data2["errors"]})
        finally:
            for d in locked:
                os.chmod(d, 0o755)
            shutil.rmtree(hr)

    def test_v1c_r2_p2_2_worker_schema_and_credential_validation(self):
        """V1c R2 P2-2: parent strictly validates worker output schema & reported resuid/resgid/groups; no traceback."""
        import importlib.util
        from unittest import mock

        spec = importlib.util.spec_from_file_location("preflight_v1c_r2_schema", PREFLIGHT)
        pf = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pf)

        hr = self.root / "v1c-r2-schema"
        prof = hr / "profiles/libetech"
        (prof / "plugins").mkdir(parents=True)
        fake_pw = mock.MagicMock(pw_name="iptech", pw_uid=1000, pw_gid=1000, pw_dir="/home/iptech")

        def valid_payload(**overrides):
            b_dir = hr / "hermes-agent/plugins"
            b_real = os.path.realpath(b_dir)
            u_real = os.path.realpath(prof / "plugins")
            base = {
                "worker_identity": {
                    "resuid": [1000, 1000, 1000],
                    "resgid": [1000, 1000, 1000],
                    "groups": [1000, 2000],
                },
                "plugin_info": {
                    "precedence_model": "last-wins",
                    "scan_dirs": [
                        {"path": str(b_dir), "realpath": b_real, "source": "bundled", "exists": False, "required": False},
                        {"path": str(prof / "plugins"), "realpath": u_real, "source": "user", "exists": True, "required": False},
                    ],
                    "discovered": [],
                    "duplicates": [],
                    "stray_root_bridge_copies": [],
                },
                "artifacts_in_scan": [],
                "canonical_scan_roots": [b_real, u_real],
                "errors": [],
                "warnings": [],
            }
            base.update(overrides)
            return base

        # Control: valid schema + matching credentials -> ok & privilege_dropped=True
        errs_ok: list[dict] = []
        fake_proc_ok = mock.MagicMock(returncode=0, stdout=json.dumps(valid_payload()), stderr="")
        with (
            mock.patch.object(pf.os, "geteuid", return_value=0),
            mock.patch.object(pf.pwd, "getpwnam", return_value=fake_pw),
            mock.patch.object(pf.os, "getgrouplist", return_value=[1000, 2000]),
            mock.patch.object(pf.subprocess, "run", return_value=fake_proc_ok),
        ):
            pinfo_ok, _ = pf.check_plugins_and_backups(
                pf.resolve_scan_dirs(None, hr, prof, "install"),
                mode="install",
                precedence="last-wins",
                bundle_plugin_name="libetech-ai-os-bridge",
                backup_dirs=[self.backup_dir],
                hermes_root=hr,
                hermes_user="iptech",
                errors=errs_ok,
                warnings=[],
            )
        self.assertEqual(errs_ok, [])
        self.assertTrue(pinfo_ok["identity"]["privilege_dropped"])
        self.assertEqual(pinfo_ok["identity"]["worker_resuid"], [1000, 1000, 1000])

        bad_outputs = [
            ("empty-plugin-info", {"plugin_info": {}}),
            ("errors-ints", {"plugin_info": {}, "errors": [1, 2]}),
            ("errors-str", {"plugin_info": {}, "errors": "xyz"}),
            ("canonical-str", {"plugin_info": {}, "canonical_scan_roots": str(self.backup_dir)}),
            ("artifacts-missing-path", {"plugin_info": {}, "artifacts_in_scan": [{}]}),
            ("plugin-info-list-N_schema", {"plugin_info": []}),
            ("top-level-list-N_schema", []),
            ("missing-worker-identity", {k: v for k, v in valid_payload().items() if k != "worker_identity"}),
            ("uid0-resuid", valid_payload(worker_identity={"resuid": [0, 0, 0], "resgid": [1000, 1000, 1000], "groups": [1000, 2000]})),
            ("wrong-uid-resuid", valid_payload(worker_identity={"resuid": [1000, 999, 1000], "resgid": [1000, 1000, 1000], "groups": [1000, 2000]})),
            ("root-resgid", valid_payload(worker_identity={"resuid": [1000, 1000, 1000], "resgid": [0, 0, 0], "groups": [1000, 2000]})),
            ("wrong-groups", valid_payload(worker_identity={"resuid": [1000, 1000, 1000], "resgid": [1000, 1000, 1000], "groups": [0]})),
            ("unknown-top-key", valid_payload(unexpected="boom")),
            ("warnings-bad-item", valid_payload(warnings=[{"code": 123, "message": "x"}])),
            ("plugin-info-missing-key", valid_payload(plugin_info={"precedence_model": "last-wins"})),
        ]
        for label, payload in bad_outputs:
            with self.subTest(case=label):
                errs: list[dict] = []
                fake_proc = mock.MagicMock(returncode=0, stdout=json.dumps(payload), stderr="")
                with (
                    mock.patch.object(pf.os, "geteuid", return_value=0),
                    mock.patch.object(pf.pwd, "getpwnam", return_value=fake_pw),
                    mock.patch.object(pf.os, "getgrouplist", return_value=[1000, 2000]),
                    mock.patch.object(pf.subprocess, "run", return_value=fake_proc),
                ):
                    pinfo, _ = pf.check_plugins_and_backups(
                        pf.resolve_scan_dirs(None, hr, prof, "install"),
                        mode="install",
                        precedence="last-wins",
                        bundle_plugin_name="libetech-ai-os-bridge",
                        backup_dirs=[self.backup_dir],
                        hermes_root=hr,
                        hermes_user="iptech",
                        errors=errs,
                        warnings=[],
                    )
                codes = {e["code"] for e in errs if isinstance(e, dict)}
                self.assertIn("PREFLIGHT-HERMES-IDENTITY-UNVERIFIED", codes, f"{label}: errs={errs}")
                self.assertNotIn("PREFLIGHT-BACKUP-INSIDE-SCAN-DIR", codes, f"{label}: fake backup error from unvalidated worker output")
                self.assertFalse(pinfo["identity"]["privilege_dropped"])

    def test_v1c_r2_p2_3_and_p2_4_worker_97_uid0_and_drop_guards_unit(self):
        """V1c R2 P2-3 & P2-4 unit guards: kills N_97, N_uid0 (individually & paired), N_rc, N_timeout, N_env, N_group, N_xgroups."""
        import importlib.util
        from unittest import mock

        spec = importlib.util.spec_from_file_location("preflight_v1c_r2_guards", PREFLIGHT)
        pf = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pf)

        hr = self.root / "v1c-r2-guards"
        prof = hr / "profiles/libetech"
        (prof / "plugins").mkdir(parents=True)

        # 1. Kills N_97: direct call to _run_plugin_worker when os.geteuid() == 0 MUST return 97
        worker_payload = {
            "hermes_root": str(hr),
            "mode": "install",
            "precedence": "last-wins",
            "bundle_plugin_name": "libetech-ai-os-bridge",
            "use_resolve": False,
            "scan_specs": [[str(prof / "plugins"), False, "user"]],
        }
        with mock.patch.object(pf.os, "geteuid", return_value=0):
            rc97 = pf._run_plugin_worker(worker_payload)
        self.assertEqual(rc97, 97, "_run_plugin_worker must return 97 when euid == 0 (kills N_97)")

        # 2. Kills N_uid0: _resolve_hermes_identity rejects uid-0 alias ('toor')
        fake_toor = mock.MagicMock(pw_name="toor", pw_uid=0, pw_gid=0, pw_dir="/root")
        with mock.patch.object(pf.pwd, "getpwnam", return_value=fake_toor):
            with self.assertRaises(RuntimeError):
                pf._resolve_hermes_identity("toor")
            errs_toor: list[dict] = []
            with mock.patch.object(pf.os, "geteuid", return_value=0):
                pinfo_toor, _ = pf.check_plugins_and_backups(
                    pf.resolve_scan_dirs(None, hr, prof, "install"),
                    mode="install",
                    precedence="last-wins",
                    bundle_plugin_name="libetech-ai-os-bridge",
                    backup_dirs=[self.backup_dir],
                    hermes_root=hr,
                    hermes_user="toor",
                    errors=errs_toor,
                    warnings=[],
                )
        self.assertIn("PREFLIGHT-HERMES-IDENTITY-UNVERIFIED", {e["code"] for e in errs_toor})
        self.assertFalse(pinfo_toor["identity"]["privilege_dropped"])

        # 3. Kills N_rc (exit 1 with valid JSON), N_env, N_group, N_xgroups, N_timeout (kwargs + TimeoutExpired)
        fake_pw = mock.MagicMock(pw_name="iptech", pw_uid=1000, pw_gid=1000, pw_dir="/home/iptech")
        u_real_g = os.path.realpath(prof / "plugins")
        valid_json = json.dumps({
            "worker_identity": {"resuid": [1000, 1000, 1000], "resgid": [1000, 1000, 1000], "groups": [1000, 2000]},
            "plugin_info": {
                "precedence_model": "last-wins",
                "scan_dirs": [
                    {"path": str(prof / "plugins"), "realpath": u_real_g, "source": "user", "exists": True, "required": False},
                ],
                "discovered": [],
                "duplicates": [],
                "stray_root_bridge_copies": [],
            },
            "artifacts_in_scan": [],
            "canonical_scan_roots": [u_real_g],
            "errors": [],
            "warnings": [],
        })
        captured_kwargs: dict = {}

        def fake_run_rc1(*a, **kw):
            captured_kwargs.update(kw)
            return mock.MagicMock(returncode=1, stdout=valid_json, stderr="")

        errs_rc: list[dict] = []
        with (
            mock.patch.dict(os.environ, {"PREFLIGHT_DATABASE_URL": "postgresql://u:SEC_M@127.0.0.1/db", "TELEGRAM_BOT_TOKEN": "TOK_M"}),
            mock.patch.object(pf.os, "geteuid", return_value=0),
            mock.patch.object(pf.pwd, "getpwnam", return_value=fake_pw),
            mock.patch.object(pf.os, "getgrouplist", return_value=[1000, 2000]),
            mock.patch.object(pf.subprocess, "run", side_effect=fake_run_rc1),
        ):
            pinfo_rc, _ = pf.check_plugins_and_backups(
                pf.resolve_scan_dirs(None, hr, prof, "install"),
                mode="install",
                precedence="last-wins",
                bundle_plugin_name="libetech-ai-os-bridge",
                backup_dirs=[self.backup_dir],
                hermes_root=hr,
                hermes_user="iptech",
                errors=errs_rc,
                warnings=[],
            )
        self.assertIn("PREFLIGHT-HERMES-IDENTITY-UNVERIFIED", {e["code"] for e in errs_rc})
        self.assertFalse(pinfo_rc["identity"]["privilege_dropped"])
        self.assertEqual(captured_kwargs.get("user"), 1000)
        self.assertEqual(captured_kwargs.get("group"), 1000)
        self.assertEqual(captured_kwargs.get("extra_groups"), [1000, 2000])
        self.assertIsInstance(captured_kwargs.get("timeout"), (int, float))
        self.assertGreater(captured_kwargs["timeout"], 0)
        child_env = captured_kwargs.get("env")
        self.assertIsInstance(child_env, dict)
        self.assertNotIn("PREFLIGHT_DATABASE_URL", child_env)
        self.assertNotIn("TELEGRAM_BOT_TOKEN", child_env)

        errs_to: list[dict] = []
        with (
            mock.patch.object(pf.os, "geteuid", return_value=0),
            mock.patch.object(pf.pwd, "getpwnam", return_value=fake_pw),
            mock.patch.object(pf.os, "getgrouplist", return_value=[1000, 2000]),
            mock.patch.object(pf.subprocess, "run", side_effect=subprocess.TimeoutExpired(["python3"], 30)),
        ):
            pinfo_to, _ = pf.check_plugins_and_backups(
                pf.resolve_scan_dirs(None, hr, prof, "install"),
                mode="install",
                precedence="last-wins",
                bundle_plugin_name="libetech-ai-os-bridge",
                backup_dirs=[self.backup_dir],
                hermes_root=hr,
                hermes_user="iptech",
                errors=errs_to,
                warnings=[],
            )
        self.assertIn("PREFLIGHT-HERMES-IDENTITY-UNVERIFIED", {e["code"] for e in errs_to})
        self.assertFalse(pinfo_to["identity"]["privilege_dropped"])

    def test_v1c_r2_nit3_and_nit4_leading_dash_and_whitespace_hermes_user(self):
        """V1c R2 nit-3 & nit-4: --hermes-user -iptech returns JSON IDENTITY-UNVERIFIED; whitespace/newline names are not stripped."""
        import importlib.util
        import io
        from contextlib import redirect_stderr, redirect_stdout
        from unittest import mock

        spec = importlib.util.spec_from_file_location("preflight_v1c_r2_nits", PREFLIGHT)
        pf = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pf)

        # nit-4: do not strip() account name
        for bad_ws in (" iptech ", "iptech\n", "\tiptech", "ip tech", " "):
            with self.subTest(ws_user=bad_ws):
                with self.assertRaises(RuntimeError):
                    pf._resolve_hermes_identity(bad_ws)

        # nit-3: --hermes-user -iptech must NOT exit 2 from argparse; must emit valid JSON with IDENTITY-UNVERIFIED
        hr = self.root / "v1c-r2-nit3"
        prof = hr / "profiles/libetech"
        (prof / "plugins").mkdir(parents=True)
        argv = self._hermes_install_args(hr, prof, ["--hermes-user", "-iptech"])
        out_buf = io.StringIO()
        err_buf = io.StringIO()
        with (
            mock.patch.object(pf.os, "geteuid", return_value=0),
            redirect_stdout(out_buf),
            redirect_stderr(err_buf),
        ):
            rc = pf.main(argv)
        self.assertEqual(rc, 1, f"stdout={out_buf.getvalue()} stderr={err_buf.getvalue()}")
        self.assertEqual(err_buf.getvalue(), "")
        parsed = json.loads(out_buf.getvalue())
        self.assertIn("PREFLIGHT-HERMES-IDENTITY-UNVERIFIED", {e["code"] for e in parsed["errors"]})

    # --- V1c Round 3 (Claude Code P2-A, Codex P2 deep schema, nit-3 20 mutations, nit-1, nit-2) ---

    def test_v1c_r3_p2_a_canonicalize_root_path_preserves_abs_and_symlinks(self):
        """V1c R3 P2-A: absolute paths stay verbatim (no realpath/symlink/.. collapse); relative paths only fold leading ./.. against cwd."""
        import importlib.util
        import io
        from contextlib import redirect_stdout
        from unittest import mock

        spec = importlib.util.spec_from_file_location("preflight_v1c_r3_p2a", PREFLIGHT)
        pf = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pf)

        target_dir = self.root / "p2a-real-target"
        target_dir.mkdir()
        ro_dir = self.root / "p2a-ro"
        ro_dir.mkdir()
        sym_in_ro = ro_dir / "hlink"
        sym_in_ro.symlink_to(target_dir)

        # Absolute paths (symlink or containing '..') MUST remain verbatim (kills realpath-on-absolute mutation!)
        self.assertEqual(pf._canonicalize_root_path(str(sym_in_ro)), str(sym_in_ro))
        abs_with_dotdot = f"{ro_dir}/sub/../../p2a-real-target"
        self.assertEqual(pf._canonicalize_root_path(abs_with_dotdot), abs_with_dotdot)

        # Relative paths fold ONLY leading '.', '..', '' against physical cwd and keep interior symlinks/.. intact
        sub_cwd = ro_dir / "inner"
        sub_cwd.mkdir()
        old_cwd = os.getcwd()
        os.chdir(sub_cwd)
        try:
            phys_ro = os.path.dirname(os.getcwd())
            self.assertEqual(pf._canonicalize_root_path("../hlink"), os.path.join(phys_ro, "hlink"))
            self.assertEqual(pf._canonicalize_root_path("./../hlink"), os.path.join(phys_ro, "hlink"))
            self.assertEqual(pf._canonicalize_root_path("../hlink/../x"), os.path.join(phys_ro, "hlink/../x"))
            self.assertEqual(pf._canonicalize_root_path("."), os.getcwd())
            self.assertEqual(pf._canonicalize_root_path(".."), phys_ro)
        finally:
            os.chdir(old_cwd)

        # Pin N_backup_canon on dev: root branch in main() must resolve relative --backup-dir via _canonicalize_root_path
        hr = self.root / "r3-bak-hermes"
        prof = hr / "profiles/libetech"
        (prof / "plugins").mkdir(parents=True)
        fake_pw = mock.MagicMock(pw_name="iptech", pw_uid=1000, pw_gid=1000, pw_dir="/home/iptech")
        real_b = os.path.realpath(hr / "hermes-agent/plugins")
        real_u = os.path.realpath(prof / "plugins")
        ok_worker_out = json.dumps({
            "worker_identity": {"resuid": [1000, 1000, 1000], "resgid": [1000, 1000, 1000], "groups": [1000]},
            "plugin_info": {
                "precedence_model": "last-wins",
                "scan_dirs": [
                    {"path": str(hr / "hermes-agent/plugins"), "realpath": real_b, "source": "bundled", "exists": False, "required": False},
                    {"path": str(prof / "plugins"), "realpath": real_u, "source": "user", "exists": True, "required": False},
                ],
                "discovered": [],
                "duplicates": [],
                "stray_root_bridge_copies": [],
            },
            "artifacts_in_scan": [],
            "canonical_scan_roots": [real_b, real_u],
            "errors": [],
            "warnings": [],
        })
        os.chdir(sub_cwd)
        try:
            rel_bak = os.path.relpath(self.backup_dir, os.getcwd())
            argv = self._hermes_install_args(hr, prof, ["--hermes-user", "iptech"])
            bidx = argv.index("--backup-dir")
            argv[bidx + 1] = rel_bak
            out_buf = io.StringIO()
            with (
                mock.patch.object(pf.os, "geteuid", return_value=0),
                mock.patch.object(pf.pwd, "getpwnam", return_value=fake_pw),
                mock.patch.object(pf.os, "getgrouplist", return_value=[1000]),
                mock.patch.object(pf.subprocess, "run", return_value=mock.MagicMock(returncode=0, stdout=ok_worker_out, stderr="")),
                redirect_stdout(out_buf),
            ):
                rc = pf.main(argv)
            self.assertEqual(rc, 0, out_buf.getvalue())
            rep = json.loads(out_buf.getvalue())
            bak_path = rep["checks"]["backups"]["backup_dirs"][0]["path"]
            self.assertTrue(os.path.isabs(bak_path), f"root main() left backup_dir relative (N_backup_canon): {bak_path!r}")
        finally:
            os.chdir(old_cwd)

    def test_v1c_r3_codex_p2_and_nit3_nested_worker_schema_and_20_mutations(self):
        """V1c R3 Codex P2 & Claude Code nit-3: deep schema checks & parameterized guard killing all 20 allowlist mutations."""
        import copy
        import importlib.util
        import io
        from contextlib import redirect_stdout
        from unittest import mock

        spec = importlib.util.spec_from_file_location("preflight_v1c_r3_schema", PREFLIGHT)
        pf = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pf)

        def make_disc(name="tool-a", path="/tmp/u/tool-a", realpath="/tmp/u/tool-a", source="user", version="1.0.0", depth=1):
            return {
                "key": name,
                "name": name,
                "prefix": None,
                "manifest_file": "plugin.yaml",
                "version": version,
                "code_version": version,
                "path": path,
                "realpath": realpath,
                "is_symlink": False,
                "scan_dir": "/tmp/u",
                "source": source,
                "depth": depth,
                "sha256_manifest": "a" * 64,
                "sha256_init": "b" * 64,
            }

        def make_valid_full():
            c1 = make_disc(name="kanban", path="/tmp/b/kanban", realpath="/tmp/b/kanban", source="bundled", version="1.0.0")
            c2 = make_disc(name="kanban", path="/tmp/u/kanban", realpath="/tmp/u/kanban", source="user", version="1.1.0")
            return {
                "worker_identity": {"resuid": [1000, 1000, 1000], "resgid": [1000, 1000, 1000], "groups": [1000, 2000]},
                "plugin_info": {
                    "precedence_model": "last-wins",
                    "scan_dirs": [
                        {"path": "/tmp/b", "realpath": "/tmp/b", "source": "bundled", "exists": True, "required": False},
                        {"path": "/tmp/u", "realpath": "/tmp/u", "source": "user", "exists": True, "required": True},
                    ],
                    "discovered": [c1, c2],
                    "duplicates": [{
                        "key": "kanban",
                        "name": "kanban",
                        "match_kind": "hermes-key",
                        "count": 2,
                        "precedence": "last-wins",
                        "winner_determined": True,
                        "winner": copy.deepcopy(c2),
                        "winner_note": None,
                        "shadowed": [copy.deepcopy(c1)],
                        "copies": [copy.deepcopy(c1), copy.deepcopy(c2)],
                    }],
                    "stray_root_bridge_copies": [{
                        "name": "libetech-ai-os-bridge",
                        "version": "0.3.2",
                        "path": "/tmp/h/plugins/libetech-ai-os-bridge",
                        "realpath": "/tmp/h/plugins/libetech-ai-os-bridge",
                        "scan_dir": "/tmp/h/plugins",
                        "source": "hermes-root-plugins",
                        "depth": 1,
                    }],
                },
                "artifacts_in_scan": [{"path": "/tmp/u/old.bak", "scan_dir": "/tmp/u", "name": "old.bak"}],
                "canonical_scan_roots": ["/tmp/b", "/tmp/u"],
                "errors": [{"code": "PREFLIGHT-PLUGIN-DUPLICATE", "check": "plugins", "message": "dup"}],
                "warnings": [{"code": "PREFLIGHT-PLUGIN-VERSION-MISMATCH", "check": "plugins", "message": "warn"}],
            }

        # Control: full realistic payload passes _validate_worker_output cleanly
        pf._validate_worker_output(
            make_valid_full(),
            expected_uid=1000,
            expected_gid=1000,
            expected_groups=[1000, 2000],
            expected_precedence="last-wins",
        )

        # Kills N_uid0_val directly: expected_uid == 0 MUST be rejected even if resuid matches [0, 0, 0]
        uid0_data = make_valid_full()
        uid0_data["worker_identity"]["resuid"] = [0, 0, 0]
        with self.assertRaises(ValueError, msg="N_uid0_val: expected_uid=0 must raise ValueError"):
            pf._validate_worker_output(uid0_data, expected_uid=0, expected_gid=1000, expected_groups=[1000, 2000], expected_precedence="last-wins")

        # Kills N_exact_int directly on uid/gid/groups with bool == 1
        bool_ident_cases = [
            ("resuid-bool", [True, True, True], [1, 1, 1], [1], 1, 1, [1]),
            ("resgid-bool", [1, 1, 1], [True, True, True], [1], 1, 1, [1]),
            ("groups-bool", [1, 1, 1], [1, 1, 1], [True], 1, 1, [1]),
            ("resuid-float", [1000.0, 1000.0, 1000.0], [1000, 1000, 1000], [1000, 2000], 1000, 1000, [1000, 2000]),
            ("resgid-float", [1000, 1000, 1000], [1000.0, 1000.0, 1000.0], [1000, 2000], 1000, 1000, [1000, 2000]),
            ("groups-float", [1000, 1000, 1000], [1000, 1000, 1000], [1000.0, 2000], 1000, 1000, [1000, 2000]),
        ]
        for lbl, ruid, rgid, grps, euid, egid, egrps in bool_ident_cases:
            with self.subTest(ident_type_case=lbl):
                d = make_valid_full()
                d["worker_identity"] = {"resuid": ruid, "resgid": rgid, "groups": grps}
                with self.assertRaises(ValueError, msg=f"{lbl} must fail _validate_worker_output"):
                    pf._validate_worker_output(d, expected_uid=euid, expected_gid=egid, expected_groups=egrps, expected_precedence="last-wins")

        # Kills N_worker_ident_fake: _run_plugin_worker MUST emit os.getresuid()/os.getresgid() rather than getuid()/geteuid()
        hr_w = self.root / "r3-worker-ident"
        prof_w = hr_w / "profiles/libetech"
        (prof_w / "plugins").mkdir(parents=True)
        w_buf = io.StringIO()
        with (
            mock.patch.object(pf.os, "geteuid", return_value=1000),
            mock.patch.object(pf.os, "getuid", return_value=1000),
            mock.patch.object(pf.os, "getgid", return_value=1000),
            mock.patch.object(pf.os, "getegid", return_value=1000),
            mock.patch.object(pf.os, "getresuid", return_value=(1000, 1000, 0), create=True),
            mock.patch.object(pf.os, "getresgid", return_value=(1000, 1000, 0), create=True),
            mock.patch.object(pf.os, "getgroups", return_value=[1000, 2000], create=True),
            redirect_stdout(w_buf),
        ):
            rc_w = pf._run_plugin_worker({
                "hermes_root": str(hr_w),
                "mode": "install",
                "precedence": "last-wins",
                "bundle_plugin_name": "libetech-ai-os-bridge",
                "use_resolve": False,
                "scan_specs": [[str(prof_w / "plugins"), False, "user"]],
            })
        self.assertEqual(rc_w, 0)
        w_parsed = json.loads(w_buf.getvalue())
        self.assertEqual(w_parsed["worker_identity"]["resuid"], [1000, 1000, 0], "worker must report real getresuid (kills N_worker_ident_fake)")
        self.assertEqual(w_parsed["worker_identity"]["resgid"], [1000, 1000, 0])
        self.assertEqual(w_parsed["worker_identity"]["groups"], [1000, 2000])

        # Parameterized invalid cases covering Codex P2 + ALL remaining nit-3 allowlist mutations
        mutators = [
            # N_groups_sup / N_groups_sub
            ("groups-sup-plus1", lambda d: d["worker_identity"].__setitem__("groups", [1000, 2000, 3000])),
            ("groups-sub-minus1", lambda d: d["worker_identity"].__setitem__("groups", [1000])),
            # N_resuid_eff / saved uid 0 / saved gid mismatch
            ("resuid-real-mismatch", lambda d: d["worker_identity"].__setitem__("resuid", [999, 1000, 1000])),
            ("resuid-saved-uid0", lambda d: d["worker_identity"].__setitem__("resuid", [1000, 1000, 0])),
            ("resgid-saved-gid0", lambda d: d["worker_identity"].__setitem__("resgid", [1000, 1000, 0])),
            # N_ident_keys
            ("ident-not-dict", lambda d: d.__setitem__("worker_identity", [])),
            ("ident-missing-groups", lambda d: d["worker_identity"].pop("groups")),
            ("ident-extra-key", lambda d: d["worker_identity"].__setitem__("extra", 1)),
            # N_prec
            ("prec-mismatch", lambda d: d["plugin_info"].__setitem__("precedence_model", "first-wins")),
            ("prec-non-str", lambda d: d["plugin_info"].__setitem__("precedence_model", 1)),
            # N_pi_keys
            ("pi-missing-scan_dirs", lambda d: d["plugin_info"].pop("scan_dirs")),
            ("pi-missing-discovered", lambda d: d["plugin_info"].pop("discovered")),
            ("pi-missing-duplicates", lambda d: d["plugin_info"].pop("duplicates")),
            ("pi-missing-stray", lambda d: d["plugin_info"].pop("stray_root_bridge_copies")),
            ("pi-extra-identity", lambda d: d["plugin_info"].__setitem__("identity", {})),
            # N_listtypes
            ("scan_dirs-not-list", lambda d: d["plugin_info"].__setitem__("scan_dirs", {})),
            ("discovered-non-dict", lambda d: d["plugin_info"].__setitem__("discovered", [1])),
            ("duplicates-not-list", lambda d: d["plugin_info"].__setitem__("duplicates", "x")),
            ("stray-non-dict", lambda d: d["plugin_info"].__setitem__("stray_root_bridge_copies", ["x"])),
            # N_sd
            ("sd-bad-exists-int", lambda d: d["plugin_info"]["scan_dirs"][0].__setitem__("exists", 1)),
            ("sd-bad-required-int", lambda d: d["plugin_info"]["scan_dirs"][0].__setitem__("required", 0)),
            ("sd-rel-path", lambda d: d["plugin_info"]["scan_dirs"][0].__setitem__("path", "rel/b")),
            ("sd-dotdot-realpath", lambda d: d["plugin_info"]["scan_dirs"][0].__setitem__("realpath", "/tmp/../b")),
            ("sd-extra-key", lambda d: d["plugin_info"]["scan_dirs"][0].__setitem__("extra", True)),
            # Codex P2 + N_disc
            ("disc-version-object", lambda d: d["plugin_info"]["discovered"][0].__setitem__("version", {"bad": 1})),
            ("disc-depth-bool", lambda d: d["plugin_info"]["discovered"][0].__setitem__("depth", True)),
            ("disc-depth-zero", lambda d: d["plugin_info"]["discovered"][0].__setitem__("depth", 0)),
            ("disc-rel-path", lambda d: d["plugin_info"]["discovered"][0].__setitem__("path", "rel/kanban")),
            ("disc-dotdot-realpath", lambda d: d["plugin_info"]["discovered"][0].__setitem__("realpath", "/tmp/../b/kanban")),
            ("disc-missing-key", lambda d: d["plugin_info"]["discovered"][0].pop("sha256_manifest")),
            ("disc-extra-key", lambda d: d["plugin_info"]["discovered"][0].__setitem__("extra", 1)),
            ("disc-is-symlink-int", lambda d: d["plugin_info"]["discovered"][0].__setitem__("is_symlink", 0)),
            ("disc-bad-manifest-file", lambda d: d["plugin_info"]["discovered"][0].__setitem__("manifest_file", "bad.txt")),
            # Codex P2 + N_dupe
            ("dupe-copies-null", lambda d: d["plugin_info"]["duplicates"][0]["copies"].__setitem__(0, None)),
            ("dupe-count-bool", lambda d: d["plugin_info"]["duplicates"][0].__setitem__("count", True)),
            ("dupe-winner-mismatch-true-none", lambda d: d["plugin_info"]["duplicates"][0].__setitem__("winner", None)),
            ("dupe-winner-mismatch-false-obj", lambda d: d["plugin_info"]["duplicates"][0].__setitem__("winner_determined", False)),
            ("dupe-shadowed-null", lambda d: d["plugin_info"]["duplicates"][0].__setitem__("shadowed", [None])),
            ("dupe-bad-match-kind", lambda d: d["plugin_info"]["duplicates"][0].__setitem__("match_kind", "other")),
            ("dupe-extra-key", lambda d: d["plugin_info"]["duplicates"][0].__setitem__("extra", 1)),
            # N_stray
            ("stray-depth-bool", lambda d: d["plugin_info"]["stray_root_bridge_copies"][0].__setitem__("depth", True)),
            ("stray-version-obj", lambda d: d["plugin_info"]["stray_root_bridge_copies"][0].__setitem__("version", {})),
            ("stray-rel-path", lambda d: d["plugin_info"]["stray_root_bridge_copies"][0].__setitem__("path", "rel/stray")),
            ("stray-missing-key", lambda d: d["plugin_info"]["stray_root_bridge_copies"][0].pop("source")),
            # N_err_list (errors & warnings, including empty dict & check must be str)
            ("errors-not-list", lambda d: d.__setitem__("errors", {})),
            ("warnings-not-list", lambda d: d.__setitem__("warnings", {})),
            ("errors-missing-check", lambda d: d["errors"][0].pop("check")),
            ("errors-check-non-str", lambda d: d["errors"][0].__setitem__("check", 123)),
            ("warnings-check-non-str", lambda d: d["warnings"][0].__setitem__("check", None)),
            ("errors-extra-key", lambda d: d["errors"][0].__setitem__("extra", 1)),
            # N_art_list / N_art_items (empty dict kills N_art_list independently of item loop!)
            ("art-empty-dict", lambda d: d.__setitem__("artifacts_in_scan", {})),
            ("art-not-list", lambda d: d.__setitem__("artifacts_in_scan", "bad")),
            ("art-rel-path", lambda d: d["artifacts_in_scan"][0].__setitem__("path", "rel/old.bak")),
            ("art-missing-name", lambda d: d["artifacts_in_scan"][0].pop("name")),
            ("art-extra-key", lambda d: d["artifacts_in_scan"][0].__setitem__("extra", 1)),
            # Codex P2 + N_roots
            ("roots-not-list", lambda d: d.__setitem__("canonical_scan_roots", "/tmp/b")),
            ("roots-rel-path", lambda d: d["canonical_scan_roots"].__setitem__(0, "rel/b")),
            ("roots-dot-seg", lambda d: d["canonical_scan_roots"].__setitem__(0, "/tmp/./b")),
            ("roots-dotdot-seg", lambda d: d["canonical_scan_roots"].__setitem__(0, "/tmp/../b")),
            ("roots-len-mismatch", lambda d: d["canonical_scan_roots"].pop()),
        ]
        for label, mutate in mutators:
            with self.subTest(schema_case=label):
                payload = make_valid_full()
                mutate(payload)
                with self.assertRaises(ValueError, msg=f"{label} must be rejected by _validate_worker_output"):
                    pf._validate_worker_output(
                        payload,
                        expected_uid=1000,
                        expected_gid=1000,
                        expected_groups=[1000, 2000],
                        expected_precedence="last-wins",
                    )

        # Codex P2 end-to-end backup evasion check: relative scan root MUST fail IDENTITY-UNVERIFIED AND never return ok=True
        hr_ev = self.root / "r3-codex-evasion"
        b_ev = hr_ev / "hermes-agent/plugins"
        prof_ev = hr_ev / "profiles/libetech"
        u_ev = prof_ev / "plugins"
        bak_inside_b = b_ev / "backups"
        bak_inside_b.mkdir(parents=True)
        u_ev.mkdir(parents=True)
        fake_pw = mock.MagicMock(pw_name="iptech", pw_uid=1000, pw_gid=1000, pw_dir="/home/iptech")

        tampered_rel_root = make_valid_full()
        tampered_rel_root["plugin_info"]["discovered"] = []
        tampered_rel_root["plugin_info"]["duplicates"] = []
        tampered_rel_root["plugin_info"]["stray_root_bridge_copies"] = []
        tampered_rel_root["artifacts_in_scan"] = []
        tampered_rel_root["errors"] = []
        tampered_rel_root["warnings"] = []
        tampered_rel_root["canonical_scan_roots"] = ["relative/bundled", os.path.realpath(u_ev)]
        errs_ev: list[dict] = []
        with (
            mock.patch.object(pf.os, "geteuid", return_value=0),
            mock.patch.object(pf.pwd, "getpwnam", return_value=fake_pw),
            mock.patch.object(pf.os, "getgrouplist", return_value=[1000, 2000]),
            mock.patch.object(pf.subprocess, "run", return_value=mock.MagicMock(returncode=0, stdout=json.dumps(tampered_rel_root), stderr="")),
        ):
            pinfo_ev, _ = pf.check_plugins_and_backups(
                pf.resolve_scan_dirs(None, hr_ev, prof_ev, "install"),
                mode="install",
                precedence="last-wins",
                bundle_plugin_name="libetech-ai-os-bridge",
                backup_dirs=[bak_inside_b],
                hermes_root=hr_ev,
                hermes_user="iptech",
                errors=errs_ev,
                warnings=[],
            )
        codes_ev = {e["code"] for e in errs_ev}
        self.assertIn("PREFLIGHT-HERMES-IDENTITY-UNVERIFIED", codes_ev)
        self.assertIn("PREFLIGHT-BACKUP-INSIDE-SCAN-DIR", codes_ev)
        self.assertFalse(pinfo_ev["identity"]["privilege_dropped"])

    def test_v1c_r3_nit1_and_nit2_error_messages_and_cli_hermes_user_forms(self):
        """V1c R3 nit-1 & nit-2: distinct timeout/decode messages; allow_abbrev=False and flag-like/missing --hermes-user return JSON."""
        import importlib.util
        import io
        from contextlib import redirect_stderr, redirect_stdout
        from unittest import mock

        spec = importlib.util.spec_from_file_location("preflight_v1c_r3_nits", PREFLIGHT)
        pf = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pf)

        # nit-2: allow_abbrev must be False
        self.assertFalse(pf.build_parser().allow_abbrev)

        hr = self.root / "r3-nits-hermes"
        prof = hr / "profiles/libetech"
        (prof / "plugins").mkdir(parents=True)
        fake_pw = mock.MagicMock(pw_name="iptech", pw_uid=1000, pw_gid=1000, pw_dir="/home/iptech")

        # nit-1: timeout, non-UTF-8 decode, and drop failure have distinct messages, all IDENTITY-UNVERIFIED
        nit1_cases = [
            ("timeout", subprocess.TimeoutExpired(["python3"], 30), "worker did not finish within", "Failed to drop privileges"),
            ("decode", UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad byte"), "non-UTF-8", "Failed to drop privileges"),
            ("drop-perm", PermissionError("setuid blocked"), "Failed to drop privileges", "worker did not finish"),
        ]
        for lbl, exc, must_have, must_not_have in nit1_cases:
            with self.subTest(nit1=lbl):
                errs: list[dict] = []
                with (
                    mock.patch.object(pf.os, "geteuid", return_value=0),
                    mock.patch.object(pf.pwd, "getpwnam", return_value=fake_pw),
                    mock.patch.object(pf.os, "getgrouplist", return_value=[1000]),
                    mock.patch.object(pf.subprocess, "run", side_effect=exc),
                ):
                    pf.check_plugins_and_backups(
                        pf.resolve_scan_dirs(None, hr, prof, "install"),
                        mode="install",
                        precedence="last-wins",
                        bundle_plugin_name="libetech-ai-os-bridge",
                        backup_dirs=[self.backup_dir],
                        hermes_root=hr,
                        hermes_user="iptech",
                        errors=errs,
                        warnings=[],
                    )
                self.assertEqual([e["code"] for e in errs], ["PREFLIGHT-HERMES-IDENTITY-UNVERIFIED"])
                self.assertIn(must_have, errs[0]["message"])
                self.assertNotIn(must_not_have, errs[0]["message"])

        # nit-2: --hermes-user -h, --hermes-user --mode, --hermes-user (missing value), --hermes-user before --mode install -> JSON exit 1
        base_install = self._hermes_install_args(hr, prof)
        cli_cases = [
            ("dash-h", base_install + ["--hermes-user", "-h"]),
            ("dash-mode-end", base_install + ["--hermes-user", "--mode"]),
            ("missing-at-end", base_install + ["--hermes-user"]),
            ("missing-before-flag", ["--hermes-user"] + base_install),
        ]
        for lbl, argv in cli_cases:
            with self.subTest(nit2=lbl):
                out_buf = io.StringIO()
                err_buf = io.StringIO()
                with (
                    mock.patch.object(pf.os, "geteuid", return_value=0),
                    redirect_stdout(out_buf),
                    redirect_stderr(err_buf),
                ):
                    rc = pf.main(argv)
                self.assertEqual(rc, 1, f"{lbl}: stdout={out_buf.getvalue()} stderr={err_buf.getvalue()}")
                self.assertEqual(err_buf.getvalue(), "")
                parsed = json.loads(out_buf.getvalue())
                self.assertIn("PREFLIGHT-HERMES-IDENTITY-UNVERIFIED", {e["code"] for e in parsed["errors"]})

    # --- V1d (Codex P2 scan_roots vs scan_dirs, Claude Code P2-B Python <=3.12 0444, RecursionError, 13 R3 mutations) ---

    def test_v1d_codex_p2_canonical_scan_roots_must_match_scan_dirs_realpath(self):
        """V1d #1 (Codex P2): canonical_scan_roots[i] must equal plugin_info.scan_dirs[i].realpath; decoy valid abs root must fail IDENTITY-UNVERIFIED."""
        import importlib.util
        from unittest import mock

        spec = importlib.util.spec_from_file_location("preflight_v1d_p2", PREFLIGHT)
        pf = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pf)

        hr = self.root / "v1d-codex-p2"
        b = hr / "hermes-agent/plugins"
        prof = hr / "profiles/libetech"
        u = prof / "plugins"
        bak_in_b = b / "backups"
        bak_in_b.mkdir(parents=True)
        u.mkdir(parents=True)
        b_real = os.path.realpath(b)
        u_real = os.path.realpath(u)
        fake_pw = mock.MagicMock(pw_name="iptech", pw_uid=1000, pw_gid=1000, pw_dir="/home/iptech")

        def make_payload(roots):
            return {
                "worker_identity": {"resuid": [1000, 1000, 1000], "resgid": [1000, 1000, 1000], "groups": [1000]},
                "plugin_info": {
                    "precedence_model": "last-wins",
                    "scan_dirs": [
                        {"path": str(b), "realpath": b_real, "source": "bundled", "exists": True, "required": False},
                        {"path": str(u), "realpath": u_real, "source": "user", "exists": True, "required": False},
                    ],
                    "discovered": [],
                    "duplicates": [],
                    "stray_root_bridge_copies": [],
                },
                "artifacts_in_scan": [],
                "canonical_scan_roots": roots,
                "errors": [],
                "warnings": [],
            }

        # Control: matching roots -> privilege_dropped=True & BACKUP-INSIDE-SCAN-DIR
        errs_ctrl: list[dict] = []
        with (
            mock.patch.object(pf.os, "geteuid", return_value=0),
            mock.patch.object(pf.pwd, "getpwnam", return_value=fake_pw),
            mock.patch.object(pf.os, "getgrouplist", return_value=[1000]),
            mock.patch.object(pf.subprocess, "run", return_value=mock.MagicMock(returncode=0, stdout=json.dumps(make_payload([b_real, u_real])), stderr="")),
        ):
            pinfo_ctrl, _ = pf.check_plugins_and_backups(
                pf.resolve_scan_dirs(None, hr, prof, "install"),
                mode="install",
                precedence="last-wins",
                bundle_plugin_name="libetech-ai-os-bridge",
                backup_dirs=[bak_in_b],
                hermes_root=hr,
                hermes_user="iptech",
                errors=errs_ctrl,
                warnings=[],
            )
        self.assertTrue(pinfo_ctrl["identity"]["privilege_dropped"])
        self.assertEqual({e["code"] for e in errs_ctrl}, {"PREFLIGHT-BACKUP-INSIDE-SCAN-DIR"})

        # Decoy valid absolute root OR swapped order MUST fail IDENTITY-UNVERIFIED and keep BACKUP-INSIDE-SCAN-DIR via fallback!
        for label, bad_roots in (
            ("decoy-valid-abs", ["/tmp/decoy-other-valid-dir", u_real]),
            ("swapped-order", [u_real, b_real]),
        ):
            with self.subTest(case=label):
                errs_bad: list[dict] = []
                with (
                    mock.patch.object(pf.os, "geteuid", return_value=0),
                    mock.patch.object(pf.pwd, "getpwnam", return_value=fake_pw),
                    mock.patch.object(pf.os, "getgrouplist", return_value=[1000]),
                    mock.patch.object(pf.subprocess, "run", return_value=mock.MagicMock(returncode=0, stdout=json.dumps(make_payload(bad_roots)), stderr="")),
                ):
                    pinfo_bad, _ = pf.check_plugins_and_backups(
                        pf.resolve_scan_dirs(None, hr, prof, "install"),
                        mode="install",
                        precedence="last-wins",
                        bundle_plugin_name="libetech-ai-os-bridge",
                        backup_dirs=[bak_in_b],
                        hermes_root=hr,
                        hermes_user="iptech",
                        errors=errs_bad,
                        warnings=[],
                    )
                codes_bad = {e["code"] for e in errs_bad}
                self.assertIn("PREFLIGHT-HERMES-IDENTITY-UNVERIFIED", codes_bad, f"{label}: errs={errs_bad}")
                self.assertIn("PREFLIGHT-BACKUP-INSIDE-SCAN-DIR", codes_bad)
                self.assertFalse(pinfo_bad["identity"]["privilege_dropped"])

    def test_v1d_p2_b_mode_0444_scan_dirs_and_locked_init_symlink_return_valid_json(self):
        """V1d #2 (Claude Code P2-B): mode 0444 scan dirs (bundled/user/group) & locked __init__.py symlink return JSON without traceback on Python 3.11-3.14."""
        for mode in ("install", "upgrade"):
            for target_kind in ("bundled-root", "user-root", "user-group"):
                with self.subTest(mode=mode, target=target_kind):
                    hr = self.root / f"v1d-0444-{mode}-{target_kind}"
                    b = hr / "hermes-agent/plugins"
                    prof = hr / "profiles/libetech"
                    u = prof / "plugins"
                    write_plugin(b / "b-tool", name="b-tool", version="1.0", init_version=None)
                    write_plugin(u / "u-tool", name="u-tool", version="1.0", init_version=None)
                    write_plugin(u / "grp/g-tool", name="g-tool", version="1.0", init_version=None)
                    if mode == "upgrade":
                        write_plugin(u / "libetech-ai-os-bridge", version="0.3.6")
                    target = {"bundled-root": b, "user-root": u, "user-group": u / "grp"}[target_kind]
                    os.chmod(target, 0o444)
                    try:
                        args = self._hermes_install_args(hr, prof) if mode == "install" else self._hermes_upgrade_args(hr, prof)
                        code, data, out, err = run_preflight(args, None if mode == "install" else self.base_db_env())
                        self.assertEqual(code, 1, f"{mode}/{target_kind}: stdout={out} stderr={err}")
                        self.assertEqual(err, "", f"{mode}/{target_kind}: unexpected stderr traceback: {err}")
                        self.assertIsNotNone(data, f"{mode}/{target_kind}: expected valid JSON, got {out!r}")
                        self.assertIn("PREFLIGHT-SCAN-DIR-UNREADABLE", {e["code"] for e in data["errors"]})
                    finally:
                        os.chmod(target, 0o755)
                        shutil.rmtree(hr)

        # Symlinked __init__.py into a mode 000 directory -> JSON PREFLIGHT-PLUGIN-FILE-UNREADABLE, no traceback on Python <= 3.12!
        hr_s = self.root / "v1d-init-sym-000"
        prof_s = hr_s / "profiles/libetech"
        u_s = prof_s / "plugins"
        locked_dir = self.root / "v1d-locked-init-target"
        locked_dir.mkdir()
        (locked_dir / "real_init.py").write_text('VERSION = "1.0"\n')
        pdir = u_s / "sym-init-plug"
        pdir.mkdir(parents=True)
        (pdir / "plugin.yaml").write_text('name: sym-init-plug\nversion: "1.0"\n')
        (pdir / "__init__.py").symlink_to(locked_dir / "real_init.py")
        os.chmod(locked_dir, 0)
        try:
            code_s, data_s, out_s, err_s = run_preflight(self._hermes_install_args(hr_s, prof_s))
            self.assertEqual(code_s, 1, f"stdout={out_s} stderr={err_s}")
            self.assertEqual(err_s, "", f"unexpected stderr: {err_s}")
            self.assertIsNotNone(data_s)
            self.assertIn("PREFLIGHT-PLUGIN-FILE-UNREADABLE", {e["code"] for e in data_s["errors"]})
        finally:
            os.chmod(locked_dir, 0o755)
            shutil.rmtree(locked_dir)
            shutil.rmtree(hr_s)

    def test_v1d_nit1_deeply_nested_worker_json_recursion_error_returns_identity_unverified(self):
        """V1d #3 (Claude Code nit 1): RecursionError from deeply nested worker JSON returns IDENTITY-UNVERIFIED without traceback."""
        import importlib.util
        from unittest import mock

        spec = importlib.util.spec_from_file_location("preflight_v1d_rec", PREFLIGHT)
        pf = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pf)

        hr = self.root / "v1d-rec"
        prof = hr / "profiles/libetech"
        (prof / "plugins").mkdir(parents=True)
        fake_pw = mock.MagicMock(pw_name="iptech", pw_uid=1000, pw_gid=1000, pw_dir="/home/iptech")

        # 1. Real deeply-nested JSON array (200,000 levels triggers RecursionError in Python 3.11-3.14 json.loads)
        deep_json = "[" * 200000 + "]" * 200000
        errs_deep: list[dict] = []
        with (
            mock.patch.object(pf.os, "geteuid", return_value=0),
            mock.patch.object(pf.pwd, "getpwnam", return_value=fake_pw),
            mock.patch.object(pf.os, "getgrouplist", return_value=[1000]),
            mock.patch.object(pf.subprocess, "run", return_value=mock.MagicMock(returncode=0, stdout=deep_json, stderr="")),
        ):
            pinfo_deep, _ = pf.check_plugins_and_backups(
                pf.resolve_scan_dirs(None, hr, prof, "install"),
                mode="install",
                precedence="last-wins",
                bundle_plugin_name="libetech-ai-os-bridge",
                backup_dirs=[self.backup_dir],
                hermes_root=hr,
                hermes_user="iptech",
                errors=errs_deep,
                warnings=[],
            )
        self.assertEqual([e["code"] for e in errs_deep], ["PREFLIGHT-HERMES-IDENTITY-UNVERIFIED"])
        self.assertFalse(pinfo_deep["identity"]["privilege_dropped"])

        # 2. Explicit RecursionError raised by json.loads
        errs_rec: list[dict] = []
        with (
            mock.patch.object(pf.os, "geteuid", return_value=0),
            mock.patch.object(pf.pwd, "getpwnam", return_value=fake_pw),
            mock.patch.object(pf.os, "getgrouplist", return_value=[1000]),
            mock.patch.object(pf.subprocess, "run", return_value=mock.MagicMock(returncode=0, stdout="{}", stderr="")),
            mock.patch.object(pf.json, "loads", side_effect=RecursionError("stack overflow")),
        ):
            pinfo_rec, _ = pf.check_plugins_and_backups(
                pf.resolve_scan_dirs(None, hr, prof, "install"),
                mode="install",
                precedence="last-wins",
                bundle_plugin_name="libetech-ai-os-bridge",
                backup_dirs=[self.backup_dir],
                hermes_root=hr,
                hermes_user="iptech",
                errors=errs_rec,
                warnings=[],
            )
        self.assertEqual([e["code"] for e in errs_rec], ["PREFLIGHT-HERMES-IDENTITY-UNVERIFIED"])
        self.assertFalse(pinfo_rec["identity"]["privilege_dropped"])

    def test_v1d_nit2_pins_13_round3_surviving_mutations(self):
        """V1d #4 (Claude Code nit 2): pin all 13 surviving Round 3 mutations (discovered/duplicates/diagnostics/helpers/fallback_roots)."""
        import copy
        import importlib.util
        from unittest import mock

        spec = importlib.util.spec_from_file_location("preflight_v1d_13m", PREFLIGHT)
        pf = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pf)

        def make_disc(name="kanban", path="/tmp/u/kanban", realpath="/tmp/u/kanban", scan_dir="/tmp/u", source="user", version="1.0.0"):
            return {
                "key": name,
                "name": name,
                "prefix": None,
                "manifest_file": "plugin.yaml",
                "version": version,
                "code_version": version,
                "path": path,
                "realpath": realpath,
                "is_symlink": False,
                "scan_dir": scan_dir,
                "source": source,
                "depth": 1,
                "sha256_manifest": "a" * 64,
                "sha256_init": "b" * 64,
            }

        def make_full():
            c1 = make_disc(path="/tmp/b/kanban", realpath="/tmp/b/kanban", scan_dir="/tmp/b", source="bundled", version="1.0.0")
            c2 = make_disc(path="/tmp/u/kanban", realpath="/tmp/u/kanban", scan_dir="/tmp/u", source="user", version="1.1.0")
            return {
                "worker_identity": {"resuid": [1000, 1000, 1000], "resgid": [1000, 1000, 1000], "groups": [1000, 2000]},
                "plugin_info": {
                    "precedence_model": "last-wins",
                    "scan_dirs": [
                        {"path": "/tmp/b", "realpath": "/tmp/b", "source": "bundled", "exists": True, "required": False},
                        {"path": "/tmp/u", "realpath": "/tmp/u", "source": "user", "exists": True, "required": True},
                    ],
                    "discovered": [c1, c2],
                    "duplicates": [{
                        "key": "kanban",
                        "name": "kanban",
                        "match_kind": "hermes-key",
                        "count": 2,
                        "precedence": "last-wins",
                        "winner_determined": True,
                        "winner": copy.deepcopy(c2),
                        "winner_note": None,
                        "shadowed": [copy.deepcopy(c1)],
                        "copies": [copy.deepcopy(c1), copy.deepcopy(c2)],
                    }],
                    "stray_root_bridge_copies": [],
                },
                "artifacts_in_scan": [{"path": "/tmp/u/old.bak", "scan_dir": "/tmp/u", "name": "old.bak"}],
                "canonical_scan_roots": ["/tmp/b", "/tmp/u"],
                "errors": [{"code": "PREFLIGHT-PLUGIN-DUPLICATE", "check": "plugins", "message": "dup"}],
                "warnings": [{"code": "PREFLIGHT-PLUGIN-VERSION-MISMATCH", "check": "plugins", "message": "warn"}],
            }

        # Direct helper pins for N_h_nonempty and N_h_nul
        self.assertFalse(pf._is_nonempty_str(""))
        self.assertFalse(pf._is_abs_path_str("/tmp/bad\x00path"))

        cases_12 = [
            # N_d_prefix
            ("N_d_prefix-empty", lambda d: d["plugin_info"]["discovered"][0].__setitem__("prefix", "")),
            ("N_d_prefix-int", lambda d: d["plugin_info"]["discovered"][0].__setitem__("prefix", 123)),
            # N_d_codever
            ("N_d_codever-obj", lambda d: d["plugin_info"]["discovered"][0].__setitem__("code_version", {"v": 1})),
            ("N_d_codever-int", lambda d: d["plugin_info"]["discovered"][0].__setitem__("code_version", 123)),
            # N_d_scandir
            ("N_d_scandir-rel", lambda d: d["plugin_info"]["discovered"][0].__setitem__("scan_dir", "rel/b")),
            ("N_d_scandir-empty", lambda d: d["plugin_info"]["discovered"][0].__setitem__("scan_dir", "")),
            # N_d_sha_init
            ("N_d_sha_init-empty", lambda d: d["plugin_info"]["discovered"][0].__setitem__("sha256_init", "")),
            ("N_d_sha_init-int", lambda d: d["plugin_info"]["discovered"][0].__setitem__("sha256_init", 99)),
            # N_u_count_min (count=1 AND len(copies)=1 so only count<2 catches it!)
            ("N_u_count_min", lambda d: (d["plugin_info"]["duplicates"][0].__setitem__("count", 1), d["plugin_info"]["duplicates"][0]["copies"].pop())),
            # N_u_len (count=3 >= 2 while len(copies)=2 so only len(copies)!=count catches it!)
            ("N_u_len", lambda d: d["plugin_info"]["duplicates"][0].__setitem__("count", 3)),
            # N_u_prec
            ("N_u_prec", lambda d: d["plugin_info"]["duplicates"][0].__setitem__("precedence", "first-wins")),
            # N_u_wd (1 == True in Python, so only type(...) is bool catches it!)
            ("N_u_wd-int1", lambda d: d["plugin_info"]["duplicates"][0].__setitem__("winner_determined", 1)),
            # N_u_note
            ("N_u_note-int", lambda d: d["plugin_info"]["duplicates"][0].__setitem__("winner_note", 123)),
            # N_g_msg
            ("N_g_msg-err-empty", lambda d: d["errors"][0].__setitem__("message", "")),
            ("N_g_msg-warn-empty", lambda d: d["warnings"][0].__setitem__("message", "")),
            # N_h_nonempty (through schema too)
            ("N_h_nonempty-key", lambda d: d["plugin_info"]["discovered"][0].__setitem__("key", "")),
            ("N_h_nonempty-art-name", lambda d: d["artifacts_in_scan"][0].__setitem__("name", "")),
            # N_h_nul (through schema too)
            ("N_h_nul-disc-path", lambda d: d["plugin_info"]["discovered"][0].__setitem__("path", "/tmp/b/bad\x00x")),
            ("N_h_nul-sd-path", lambda d: d["plugin_info"]["scan_dirs"][0].__setitem__("path", "/tmp/b\x00x")),
        ]
        for label, mutate in cases_12:
            with self.subTest(mut_case=label):
                payload = make_full()
                mutate(payload)
                with self.assertRaises(ValueError, msg=f"{label} must raise ValueError"):
                    pf._validate_worker_output(
                        payload,
                        expected_uid=1000,
                        expected_gid=1000,
                        expected_groups=[1000, 2000],
                        expected_precedence="last-wins",
                    )

        # #13: N_fallback_raw — both scan_specs branch and use_resolve_in_worker branch MUST realpath symlinks in fallback_roots!
        real_scan = self.root / "v1d-fallback-real"
        bak_in_real = real_scan / "backups"
        bak_in_real.mkdir(parents=True)
        sym_scan = self.root / "v1d-fallback-sym"
        sym_scan.symlink_to(real_scan)

        for branch_lbl, call_kwargs in (
            ("scan_specs-branch", {"scan_specs": [(sym_scan, True, "custom")], "use_resolve_in_worker": False}),
            ("explicit_dirs-branch", {"scan_specs": [], "explicit_dirs": [str(sym_scan)], "hermes_profile": self.root / "p", "use_resolve_in_worker": True}),
        ):
            with self.subTest(fallback_branch=branch_lbl):
                errs_fb: list[dict] = []
                with mock.patch.object(pf.os, "geteuid", return_value=0):
                    pf.check_plugins_and_backups(
                        call_kwargs["scan_specs"],
                        mode="install",
                        precedence="last-wins",
                        bundle_plugin_name="libetech-ai-os-bridge",
                        backup_dirs=[bak_in_real],
                        hermes_root=self.root / "h",
                        hermes_user="root",  # force identity failure -> triggers fallback_roots
                        explicit_dirs=call_kwargs.get("explicit_dirs"),
                        hermes_profile=call_kwargs.get("hermes_profile"),
                        use_resolve_in_worker=call_kwargs["use_resolve_in_worker"],
                        errors=errs_fb,
                        warnings=[],
                    )
                codes_fb = {e["code"] for e in errs_fb}
                self.assertIn("PREFLIGHT-HERMES-IDENTITY-UNVERIFIED", codes_fb)
                self.assertIn("PREFLIGHT-BACKUP-INSIDE-SCAN-DIR", codes_fb, f"{branch_lbl}: fallback_roots dropped realpath (kills N_fallback_raw)")

    # --- V1d Round 2 (Claude Code P2-1, P2-2 systemd 7 mutations, nit-1..nit-5) ---

    def test_v1d_r2_p2_2_systemd_0444_dropin_and_unitdir_symlinks_and_nit3(self):
        """V1d R2 #1 (P2-2) + nit-3: cover all 3 rewritten systemd branches (7 systemd mutations) + 000 parent dir."""
        hr = self.root / "v1d-r2-systemd-hr"
        prof = hr / "profiles/libetech"
        (prof / "plugins").mkdir(parents=True)

        def base_install_with_units(sys_dir: Path, usr_dir: Path) -> list[str]:
            return [
                "--mode", "install",
                "--bundle", str(self.bundle),
                "--expected-digest", self.manifest["treeSha256"],
                "--hermes-root", str(hr),
                "--hermes-profile", str(prof),
                "--backup-dir", str(self.backup_dir),
                "--system-unit-dir", str(sys_dir),
                "--user-unit-dir", str(usr_dir),
                "--user-unit-owner", "iptech",
                "--expected-web-user", "libetech-os",
            ]

        empty_dir = self.root / "v1d-r2-sys-empty"
        empty_dir.mkdir()

        # 1. Unit dir mode 0444 containing libetech-ai-os.service -> UNIT-UNREADABLE, clean JSON (kills N_unit_lstat_masked, N_unit_lstat_revert)
        if os.geteuid() != 0:
            for scope_lbl in ("system", "user"):
                with self.subTest(unit_dir_0444=scope_lbl):
                    u0444 = self.root / f"v1d-r2-u0444-{scope_lbl}"
                    u0444.mkdir()
                    (u0444 / "libetech-ai-os.service").write_text("[Service]\nUser=libetech-os\nExecStart=/bin/true\n")
                    os.chmod(u0444, 0o444)
                    try:
                        args = (
                            base_install_with_units(u0444, empty_dir)
                            if scope_lbl == "system"
                            else base_install_with_units(empty_dir, u0444)
                        )
                        code, data, out, err = run_preflight(args)
                        self.assertEqual(code, 1, f"{scope_lbl}: stdout={out} stderr={err}")
                        self.assertEqual(err, "", f"{scope_lbl}: unexpected stderr={err!r}")
                        self.assertIsNotNone(data)
                        self.assertIn("PREFLIGHT-UNIT-UNREADABLE", {e["code"] for e in data["errors"]})
                    finally:
                        os.chmod(u0444, 0o755)

        # 2. Drop-in dir is broken symlink, self-loop symlink, or regular file -> UNIT-UNREADABLE (kills N_dropin_err_skip, N_dropin_isdir)
        for drop_kind in ("broken-symlink", "self-loop-symlink", "regular-file"):
            with self.subTest(dropin=drop_kind):
                sdir = self.root / f"v1d-r2-dropin-{drop_kind}"
                sdir.mkdir()
                (sdir / "libetech-ai-os.service").write_text("[Service]\nUser=libetech-os\nExecStart=/bin/true\n")
                dropin = sdir / "libetech-ai-os.service.d"
                if drop_kind == "broken-symlink":
                    dropin.symlink_to(sdir / "does-not-exist-target")
                elif drop_kind == "self-loop-symlink":
                    dropin.symlink_to(dropin)
                else:
                    dropin.write_text("not a dir\n")
                code, data, out, err = run_preflight(base_install_with_units(sdir, empty_dir))
                self.assertEqual(code, 1, f"{drop_kind}: stdout={out} stderr={err}")
                self.assertEqual(err, "", f"{drop_kind}: unexpected stderr={err!r}")
                self.assertIsNotNone(data)
                self.assertIn("PREFLIGHT-UNIT-UNREADABLE", {e["code"] for e in data["errors"]})

        # 3. --system-unit-dir is broken symlink, self-loop symlink, or regular file -> UNIT-DIR-UNREADABLE, NOT MISSING
        #    (kills N_unitdir_err_silent, N_unitdir_err_missing, N_unitdir_isdir)
        for udir_kind in ("broken-symlink", "self-loop-symlink", "regular-file"):
            with self.subTest(system_unit_dir=udir_kind):
                udir = self.root / f"v1d-r2-udir-{udir_kind}"
                if udir_kind == "broken-symlink":
                    udir.symlink_to(self.root / "v1d-r2-missing-unitdir-target")
                elif udir_kind == "self-loop-symlink":
                    udir.symlink_to(udir)
                else:
                    udir.write_text("not a dir\n")
                code, data, out, err = run_preflight(base_install_with_units(udir, empty_dir))
                self.assertEqual(code, 1, f"{udir_kind}: stdout={out} stderr={err}")
                self.assertEqual(err, "", f"{udir_kind}: unexpected stderr={err!r}")
                self.assertIsNotNone(data)
                codes = {e["code"] for e in data["errors"]}
                self.assertIn("PREFLIGHT-UNIT-DIR-UNREADABLE", codes, f"{udir_kind}: codes={codes}")
                self.assertNotIn("PREFLIGHT-UNIT-DIR-MISSING", codes, f"{udir_kind}: must be UNREADABLE not MISSING")

        # 4. nit-3: --system-unit-dir / --user-unit-dir under mode 000 parent -> UNIT-DIR-UNREADABLE, NOT MISSING
        if os.geteuid() != 0:
            for scope_lbl in ("system", "user"):
                with self.subTest(unit_dir_parent_000=scope_lbl):
                    parent000 = self.root / f"v1d-r2-parent000-{scope_lbl}"
                    child_dir = parent000 / "units"
                    child_dir.mkdir(parents=True)
                    os.chmod(parent000, 0)
                    try:
                        args = (
                            base_install_with_units(child_dir, empty_dir)
                            if scope_lbl == "system"
                            else base_install_with_units(empty_dir, child_dir)
                        )
                        code, data, out, err = run_preflight(args)
                        self.assertEqual(code, 1, f"{scope_lbl}: stdout={out} stderr={err}")
                        self.assertEqual(err, "")
                        self.assertIsNotNone(data)
                        codes = {e["code"] for e in data["errors"]}
                        self.assertIn("PREFLIGHT-UNIT-DIR-UNREADABLE", codes, f"{scope_lbl}: codes={codes}")
                        self.assertNotIn("PREFLIGHT-UNIT-DIR-MISSING", codes)
                    finally:
                        os.chmod(parent000, 0o755)

    def test_v1d_r2_p2_1_parent_crosschecks_worker_specs_and_synthesizes_errors(self):
        """V1d R2 #2 (P2-1 (a)+(b)+(c)): parent cross-checks scan_dirs against sent specs/resolve constraints and synthesizes missing errors (G3/G4/G5/G7/G8)."""
        import copy
        import importlib.util
        from unittest import mock

        spec = importlib.util.spec_from_file_location("preflight_v1d_r2_p21", PREFLIGHT)
        pf = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pf)

        hr = self.root / "v1d-r2-p21-hr"
        bundled = hr / "hermes-agent/plugins"
        prof = hr / "profiles/libetech"
        u = prof / "plugins"
        bak_in_b = bundled / "backups"
        bak_in_b.mkdir(parents=True)
        u.mkdir(parents=True)
        fake_pw = mock.MagicMock(pw_name="iptech", pw_uid=1000, pw_gid=1000, pw_dir="/home/iptech")

        def make_valid_worker_out():
            c1 = {
                "key": "dup-tool", "name": "dup-tool", "prefix": None, "manifest_file": "plugin.yaml",
                "version": "1.0.0", "code_version": None, "path": str(bundled / "dup-tool"),
                "realpath": os.path.realpath(bundled / "dup-tool"), "is_symlink": False,
                "scan_dir": str(bundled), "source": "bundled", "depth": 1,
                "sha256_manifest": "a" * 64, "sha256_init": None,
            }
            c2 = {
                "key": "dup-tool", "name": "dup-tool", "prefix": None, "manifest_file": "plugin.yaml",
                "version": "1.1.0", "code_version": None, "path": str(u / "dup-tool"),
                "realpath": os.path.realpath(u / "dup-tool"), "is_symlink": False,
                "scan_dir": str(u), "source": "user", "depth": 1,
                "sha256_manifest": "b" * 64, "sha256_init": None,
            }
            return {
                "worker_identity": {"resuid": [1000, 1000, 1000], "resgid": [1000, 1000, 1000], "groups": [1000]},
                "plugin_info": {
                    "precedence_model": "last-wins",
                    "scan_dirs": [
                        {"path": str(bundled), "realpath": os.path.realpath(bundled), "source": "bundled", "exists": True, "required": False},
                        {"path": str(u), "realpath": os.path.realpath(u), "source": "user", "exists": True, "required": True},
                    ],
                    "discovered": [c1, c2],
                    "duplicates": [{
                        "key": "dup-tool", "name": "dup-tool", "match_kind": "hermes-key", "count": 2,
                        "precedence": "last-wins", "winner_determined": True, "winner": copy.deepcopy(c2),
                        "winner_note": None, "shadowed": [copy.deepcopy(c1)], "copies": [copy.deepcopy(c1), copy.deepcopy(c2)],
                    }],
                    "stray_root_bridge_copies": [],
                },
                "artifacts_in_scan": [],
                "canonical_scan_roots": [os.path.realpath(bundled), os.path.realpath(u)],
                "errors": [{"code": "PREFLIGHT-PLUGIN-DUPLICATE", "check": "plugins", "message": "dup"}],
                "warnings": [],
            }

        def run_with_worker_obj(obj: dict, *, use_resolve: bool, scan_specs_arg: list | None = None, explicit_dirs=None, project_dirs=None, backup_dir=None, mode="upgrade"):
            errs: list[dict] = []
            with (
                mock.patch.object(pf.os, "geteuid", return_value=0),
                mock.patch.object(pf.pwd, "getpwnam", return_value=fake_pw),
                mock.patch.object(pf.os, "getgrouplist", return_value=[1000]),
                mock.patch.object(pf.subprocess, "run", return_value=mock.MagicMock(returncode=0, stdout=json.dumps(obj), stderr="")),
            ):
                pinfo, _ = pf.check_plugins_and_backups(
                    scan_specs_arg if scan_specs_arg is not None else [(bundled, False, "bundled"), (u, True, "user")],
                    mode=mode,
                    precedence="last-wins",
                    bundle_plugin_name="libetech-ai-os-bridge",
                    backup_dirs=[backup_dir or self.backup_dir],
                    hermes_root=hr,
                    hermes_user="iptech",
                    explicit_dirs=explicit_dirs,
                    project_dirs=project_dirs,
                    hermes_profile=prof,
                    use_resolve_in_worker=use_resolve,
                    errors=errs,
                    warnings=[],
                )
            return pinfo, errs

        # (a) scan_specs branch: G3 (path/source/required tampered), G4/G8 (pop bundled + root), G5 (empty all + clear errors)
        for label, mutate, bak in (
            ("G3-path", lambda d: d["plugin_info"]["scan_dirs"][0].__setitem__("path", "/tmp/decoy"), self.backup_dir),
            ("G3-source", lambda d: d["plugin_info"]["scan_dirs"][0].__setitem__("source", "custom"), self.backup_dir),
            ("G3-required", lambda d: d["plugin_info"]["scan_dirs"][0].__setitem__("required", True), self.backup_dir),
            ("G4-G8-pop-bundled", lambda d: (d["plugin_info"]["scan_dirs"].pop(0), d["canonical_scan_roots"].pop(0)), bak_in_b),
            ("G5-empty-all", lambda d: (d["plugin_info"]["scan_dirs"].clear(), d["canonical_scan_roots"].clear(), d["plugin_info"]["duplicates"].clear(), d["errors"].clear()), self.backup_dir),
        ):
            with self.subTest(scan_specs_case=label):
                obj = make_valid_worker_out()
                mutate(obj)
                pinfo, errs = run_with_worker_obj(obj, use_resolve=False, backup_dir=bak)
                codes = {e["code"] for e in errs}
                self.assertIn("PREFLIGHT-HERMES-IDENTITY-UNVERIFIED", codes, f"{label}: errs={errs}")
                self.assertFalse(pinfo["identity"]["privilege_dropped"])
                if label == "G4-G8-pop-bundled":
                    self.assertIn("PREFLIGHT-BACKUP-INSIDE-SCAN-DIR", codes)

        # (a) Control: trailing slash in parent scan_specs must NOT cause false red (normalized via _normalize_scan_spec)
        obj_ctrl = make_valid_worker_out()
        obj_ctrl["plugin_info"]["duplicates"].clear()
        obj_ctrl["errors"].clear()
        pinfo_ts, errs_ts = run_with_worker_obj(
            obj_ctrl,
            use_resolve=False,
            scan_specs_arg=[(Path(str(bundled) + "/"), False, "bundled"), (Path(str(u) + "/"), True, "user")],
        )
        self.assertEqual(errs_ts, [], f"trailing slash false red: {errs_ts}")
        self.assertTrue(pinfo_ts["identity"]["privilege_dropped"])

        # (b) use_resolve branch: G5 (empty scan_dirs, default & explicit), G3 (unknown path), G4 (missing required user in upgrade), explicit_dirs required=False
        for label, mutate, kwargs in (
            ("resolve-G5-empty", lambda d: (d["plugin_info"]["scan_dirs"].clear(), d["canonical_scan_roots"].clear(), d["plugin_info"]["duplicates"].clear(), d["errors"].clear()), {}),
            ("resolve-explicit-G5-empty", lambda d: (d["plugin_info"]["scan_dirs"].clear(), d["canonical_scan_roots"].clear(), d["plugin_info"]["duplicates"].clear(), d["errors"].clear()), {"explicit_dirs": [str(bundled), str(u)]}),
            ("resolve-G3-unknown-path", lambda d: d["plugin_info"]["scan_dirs"][0].__setitem__("path", "/tmp/evil-path"), {}),
            ("resolve-G4-missing-required-user", lambda d: (d["plugin_info"]["scan_dirs"].pop(1), d["canonical_scan_roots"].pop(1)), {}),
            ("resolve-explicit-required-false", lambda d: d["plugin_info"]["scan_dirs"][0].__setitem__("required", False), {"explicit_dirs": [str(bundled), str(u)]}),
        ):
            with self.subTest(use_resolve_case=label):
                obj = make_valid_worker_out()
                if "explicit_dirs" in kwargs:
                    obj["plugin_info"]["scan_dirs"][0]["required"] = True
                mutate(obj)
                pinfo, errs = run_with_worker_obj(obj, use_resolve=True, scan_specs_arg=[], **kwargs)
                self.assertIn("PREFLIGHT-HERMES-IDENTITY-UNVERIFIED", {e["code"] for e in errs}, f"{label}: errs={errs}")
                self.assertFalse(pinfo["identity"]["privilege_dropped"])

        # (c) G7: worker clears errors while duplicates is non-empty -> parent MUST synthesize PREFLIGHT-PLUGIN-DUPLICATE!
        for use_res in (False, True):
            with self.subTest(g7_use_resolve=use_res):
                obj_g7 = make_valid_worker_out()
                obj_g7["errors"].clear()
                pinfo_g7, errs_g7 = run_with_worker_obj(obj_g7, use_resolve=use_res, scan_specs_arg=[] if use_res else None)
                codes_g7 = {e["code"] for e in errs_g7}
                self.assertIn("PREFLIGHT-PLUGIN-DUPLICATE", codes_g7, f"G7 slipped through: errs={errs_g7}")
                self.assertTrue(pinfo_g7["identity"]["privilege_dropped"])

    def test_v1d_r2_nit1_deeply_nested_plugin_json_returns_manifest_invalid(self):
        """V1d R2 #4 (nit-1): deeply nested plugin.json triggering RecursionError returns PLUGIN-MANIFEST-INVALID with valid JSON."""
        hr = self.root / "v1d-r2-deep-pjson"
        prof = hr / "profiles/libetech"
        u = prof / "plugins"
        pdir = u / "deep-json-plug"
        pdir.mkdir(parents=True)
        (pdir / "plugin.json").write_text("[" * 100000 + "]" * 100000, encoding="utf-8")

        code, data, out, err = run_preflight(self._hermes_install_args(hr, prof))
        self.assertEqual(code, 1, f"stdout={out} stderr={err}")
        self.assertEqual(err, "", f"unexpected stderr traceback: {err!r}")
        self.assertIsNotNone(data)
        self.assertIn("PREFLIGHT-PLUGIN-MANIFEST-INVALID", {e["code"] for e in data["errors"]})

    def test_v1d_r2_nit2_init_py_eloop_broken_symlink_or_dir_warns_not_red(self):
        """V1d R2 #5 (nit-2): __init__.py encountering ELOOP/broken symlink/directory emits PREFLIGHT-BROKEN-SYMLINK warning only (exit 0)."""
        for kind in ("eloop", "broken-symlink", "is-dir"):
            with self.subTest(init_kind=kind):
                hr = self.root / f"v1d-r2-init-{kind}"
                prof = hr / "profiles/libetech"
                u = prof / "plugins"
                pdir = u / "helper-plug"
                pdir.mkdir(parents=True)
                (pdir / "plugin.yaml").write_text('name: helper-plug\nversion: "1.0"\n')
                init_p = pdir / "__init__.py"
                if kind == "eloop":
                    init_p.symlink_to(init_p)
                elif kind == "broken-symlink":
                    init_p.symlink_to(pdir / "missing-init-target.py")
                else:
                    init_p.mkdir()
                code, data, out, err = run_preflight(self._hermes_install_args(hr, prof))
                self.assertEqual(code, 0, f"{kind}: must warn only, not red: stdout={out} stderr={err}")
                self.assertEqual(err, "")
                self.assertTrue(data["ok"])
                self.assertIn("PREFLIGHT-BROKEN-SYMLINK", {w["code"] for w in data["warnings"]})

        # Control: plain missing __init__.py MUST NOT emit PREFLIGHT-BROKEN-SYMLINK
        hr_ok = self.root / "v1d-r2-init-absent"
        prof_ok = hr_ok / "profiles/libetech"
        pdir_ok = prof_ok / "plugins/no-init-plug"
        pdir_ok.mkdir(parents=True)
        (pdir_ok / "plugin.yaml").write_text('name: no-init-plug\nversion: "1.0"\n')
        c_ok, d_ok, _, _ = run_preflight(self._hermes_install_args(hr_ok, prof_ok))
        self.assertEqual(c_ok, 0)
        self.assertNotIn("PREFLIGHT-BROKEN-SYMLINK", {w["code"] for w in d_ok["warnings"]})

    def test_v1d_r2_init_py_eio_fails_unreadable_while_eloop_warns(self):
        """PR #63 small fix: os.stat(__init__.py) raising EIO on bridge (0.3.6/0.3.2, upgrade) fails PREFLIGHT-PLUGIN-FILE-UNREADABLE; ELOOP warns only."""
        import errno
        import importlib.util
        from unittest import mock

        spec = importlib.util.spec_from_file_location("preflight_v1d_eio", PREFLIGHT)
        pf = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pf)

        hr = self.root / "v1d-init-eio-hr"
        prof = hr / "profiles/libetech"
        u = prof / "plugins"
        bridge = u / "libetech-ai-os-bridge"
        write_plugin(bridge, name="libetech-ai-os-bridge", version="0.3.6", init_version="0.3.2")
        bridge_init = bridge / "__init__.py"
        real_stat = os.stat

        def stat_raises(err_no: int):
            def _wrapped(path, *args, **kwargs):
                if os.fspath(path) == str(bridge_init):
                    raise OSError(err_no, os.strerror(err_no), os.fspath(path))
                return real_stat(path, *args, **kwargs)
            return _wrapped

        # 1. EIO on bridge __init__.py in upgrade mode MUST fail closed with PREFLIGHT-PLUGIN-FILE-UNREADABLE (not hide 0.3.6 vs 0.3.2)
        errs_eio: list[dict] = []
        warns_eio: list[dict] = []
        with mock.patch.object(pf.os, "stat", side_effect=stat_raises(errno.EIO)):
            pf._check_plugins_local(
                pf.resolve_scan_dirs(None, hr, prof, "upgrade"),
                mode="upgrade",
                precedence="last-wins",
                bundle_plugin_name="libetech-ai-os-bridge",
                hermes_root=hr,
                errors=errs_eio,
                warnings=warns_eio,
            )
        self.assertIn("PREFLIGHT-PLUGIN-FILE-UNREADABLE", {e["code"] for e in errs_eio}, f"EIO must fail red, got errs={errs_eio} warns={warns_eio}")

        # 2. ELOOP on __init__.py MUST still only warn PREFLIGHT-BROKEN-SYMLINK (no red error)
        errs_eloop: list[dict] = []
        warns_eloop: list[dict] = []
        with mock.patch.object(pf.os, "stat", side_effect=stat_raises(errno.ELOOP)):
            pf._check_plugins_local(
                pf.resolve_scan_dirs(None, hr, prof, "upgrade"),
                mode="upgrade",
                precedence="last-wins",
                bundle_plugin_name="libetech-ai-os-bridge",
                hermes_root=hr,
                errors=errs_eloop,
                warnings=warns_eloop,
            )
        self.assertEqual(errs_eloop, [], f"ELOOP must warn only, got errs={errs_eloop}")
        self.assertIn("PREFLIGHT-BROKEN-SYMLINK", {w["code"] for w in warns_eloop})

    def test_v1d_r2_nit5_both_realpath_and_root_with_dot_segment_rejected(self):
        """V1d R2 #7 (nit-5): changing BOTH scan_dirs[0].realpath AND canonical_scan_roots[0] to '/tmp/./b' must still fail (kills N_h_canon_dot)."""
        import importlib.util

        spec = importlib.util.spec_from_file_location("preflight_v1d_r2_dot", PREFLIGHT)
        pf = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pf)

        for bad_canon in ("/tmp/./b", "/tmp/b/.."):
            with self.subTest(bad_canon=bad_canon):
                payload = {
                    "worker_identity": {"resuid": [1000, 1000, 1000], "resgid": [1000, 1000, 1000], "groups": [1000]},
                    "plugin_info": {
                        "precedence_model": "last-wins",
                        "scan_dirs": [
                            {"path": "/tmp/b", "realpath": bad_canon, "source": "bundled", "exists": True, "required": False},
                        ],
                        "discovered": [],
                        "duplicates": [],
                        "stray_root_bridge_copies": [],
                    },
                    "artifacts_in_scan": [],
                    "canonical_scan_roots": [bad_canon],
                    "errors": [],
                    "warnings": [],
                }
                with self.assertRaises(ValueError, msg=f"{bad_canon} must be rejected even when both sides match (kills N_h_canon_dot)"):
                    pf._validate_worker_output(
                        payload,
                        expected_uid=1000,
                        expected_gid=1000,
                        expected_groups=[1000],
                        expected_precedence="last-wins",
                    )


if __name__ == "__main__":
    unittest.main()
