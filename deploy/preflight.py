"""Pre-install and pre-upgrade operational preflight for LibeTech AI OS (V1).

Runs strictly with the Python standard library so `install-d1.sh` and operators
can execute it under `python3 -I` (isolated mode). Never prints secrets,
database URLs, passwords, keys, tokens, or raw database error details.

Checks:
  (a) Duplicate Hermes plugin names across all scanned plugin directories and
      which copy wins under the loader precedence model (default: last-wins).
  (b) Bundle integrity and `release.env` match (treeSha256 digest + version,
      plus optional plugin version and archive SHA-256).
  (c) Migration ledger integrity (bundle files, rollback files for >= 013, and
      read-only PostgreSQL `public.schema_migrations` verification).
  (d) Systemd unit execution user and scope (`/etc/systemd/system` + drop-ins
      vs `systemd --user` + drop-ins; blocks root system units and split scope).
  (e) Backup directory strictly outside every Hermes plugin scan path, and no
      backup artifacts sitting inside any scan directory.
"""
from __future__ import annotations

import argparse
import errno
import hashlib
import hmac
import json
import os
from pathlib import Path
try:
    import pwd
except ImportError:  # pragma: no cover - non-POSIX fallback
    pwd = None  # type: ignore[assignment]
import re
import shutil
import stat
import subprocess
import sys
from urllib.parse import parse_qs, unquote, urlsplit

DEFAULT_HERMES_ROOT = Path("/home/iptech/.hermes")
DEFAULT_SYSTEM_UNIT_DIR = Path("/etc/systemd/system")
DEFAULT_USER_UNIT_DIR = Path("/home/iptech/.config/systemd/user")
DEFAULT_USER_UNIT_OWNER = "iptech"
DEFAULT_HERMES_USER = DEFAULT_USER_UNIT_OWNER
WORKER_TIMEOUT_SECONDS = 30
EXPECTED_WORKER_OUTPUT_KEYS = frozenset({
    "worker_identity",
    "plugin_info",
    "artifacts_in_scan",
    "canonical_scan_roots",
    "errors",
    "warnings",
})
EXPECTED_WORKER_IDENTITY_KEYS = frozenset({"resuid", "resgid", "groups"})
EXPECTED_PLUGIN_INFO_KEYS = frozenset({
    "precedence_model",
    "scan_dirs",
    "discovered",
    "duplicates",
    "stray_root_bridge_copies",
})
EXPECTED_SCAN_DIR_KEYS = frozenset({"path", "realpath", "source", "exists", "required"})
EXPECTED_DISCOVERED_KEYS = frozenset({
    "key",
    "name",
    "prefix",
    "manifest_file",
    "version",
    "code_version",
    "path",
    "realpath",
    "is_symlink",
    "scan_dir",
    "source",
    "depth",
    "sha256_manifest",
    "sha256_init",
})
EXPECTED_DUPLICATE_KEYS = frozenset({
    "key",
    "name",
    "match_kind",
    "count",
    "precedence",
    "winner_determined",
    "winner",
    "winner_note",
    "shadowed",
    "copies",
})
EXPECTED_STRAY_KEYS = frozenset({"name", "version", "path", "realpath", "scan_dir", "source", "depth"})
EXPECTED_DIAGNOSTIC_KEYS = frozenset({"code", "check", "message"})
EXPECTED_ARTIFACT_KEYS = frozenset({"path", "scan_dir", "name"})
DEFAULT_USER_PSQL = Path("/home/iptech/.local/share/libetech-ai-os/pgroot/usr/lib/postgresql/16/bin/psql")
DEFAULT_USER_PGLIB = Path("/home/iptech/.local/share/libetech-ai-os/pgroot/usr/lib/x86_64-linux-gnu")

HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
HEX40_RE = re.compile(r"^[0-9a-f]{40}$")
ENV_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
MIGRATION_FILE_RE = re.compile(r"^(\d+).*\.sql$")
PLUGIN_INIT_VERSION_RE = re.compile(r"""^VERSION\s*=\s*(['"])([^'"]+)\1\s*(?:#.*)?$""")
BACKUP_ARTIFACT_RE = re.compile(
    r"(?:^|[._-])(?:bak|backup|backups|old|orig|prev|disabled|rollback)(?:$|[._-].*)|~$|\.(?:tar|tar\.gz|tgz|zip)$",
    re.IGNORECASE,
)
BACKUP_FILE_EXT_RE = re.compile(
    r"(?:\.(?:bak|old|orig|prev|tar|tar\.gz|tgz|zip)|~)$",
    re.IGNORECASE,
)
MANIFEST_FILENAMES = ("plugin.yaml", "plugin.yml", "plugin.json")
SKIPPED_EXTERNAL_PLUGIN_DIRS = frozenset({
    ".claude-plugin",
    ".codex-plugin",
    ".cursor-plugin",
    ".devin-plugin",
    ".kimi-plugin",
})
STRICT_YAML_KEYS = frozenset({"name", "version"})
YAML_LEADING_INDICATORS = frozenset(">&*![]{},#%@`|")
YAML_NULL_LITERALS = frozenset({"~", "null"})
YAML_BOOL_LITERALS = frozenset({"true", "false"})
YAML_TRUE_LITERALS = frozenset({"true", "True", "TRUE"})
YAML_FALSE_LITERALS = frozenset({"false", "False", "FALSE"})
BRIDGE_VERSION_RE = re.compile(r"^[0-9][0-9A-Za-z._+-]*$")
HERMES_SOURCE_RANK = {
    "bundled": 0,
    "user": 1,
    "project": 2,
}
_YAML_INVALID = object()

# Strict non-secret allowlist for release.env. Unlisted keys (e.g., DATABASE_URL,
# tokens, passwords) are ignored and never stored or echoed.
RELEASE_ENV_ALLOWLIST = frozenset({
    "LIBETECH_BUILD_DIGEST",
    "LIBETECH_BUNDLE_TREE_SHA256",
    "LIBETECH_RELEASE_VERSION",
    "RELEASE_VERSION",
    "LIBETECH_PLUGIN_VERSION",
    "LIBETECH_ARCHIVE_SHA256",
    "SOURCE_SHA",
})

# Hermes scans only <root>/<name> (depth 1) or <root>/<group>/<name> (depth 2)
# and never descends into a directory that already holds a manifest.
MAX_PLUGIN_SCAN_DEPTH = 2


def add_error(errors: list[dict], code: str, check: str, message: str) -> None:
    errors.append({"code": code, "check": check, "message": message})


def is_skipped_plugin_dir(name: str) -> bool:
    """Match Hermes `is_skipped_plugin_dir` (`hermes_cli/plugins_discovery.py:138`, caafe538)."""
    return (name.startswith("__") and name.endswith("__")) or name in SKIPPED_EXTERNAL_PLUGIN_DIRS


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_simple_yaml_scalars(text: str) -> tuple[dict[str, str | None], list[str]]:
    """Parse top-level (0-indent) key: scalar pairs from plugin.yaml without PyYAML.

    Validates `name` and `version` fail-closed for non-plain YAML constructs:
    rejects block scalars (`>`, `|`), anchors/aliases (`&`, `*`), explicit tags
    (`!!str`), multiline continuations, backslash escapes in double-quoted strict
    values, and unsupported top-level YAML syntax.
    Accepts Hermes-compatible plain scalars (including spaces/non-ASCII in `name`
    and `2.0 (beta)` in `version`), as well as empty / `""` / `null` `version`
    (normalized to `None`). Tolerates multi-line/flow values on unrelated keys.
    """
    values: dict[str, str | None] = {}
    seen_strict_keys: set[str] = set()
    problems: list[str] = []
    if text.startswith("\ufeff"):
        text = text[1:]
    prev_strict_key: str | None = None
    for lineno, raw in enumerate(text.splitlines(), 1):
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped in ("---", "..."):
            prev_strict_key = None
            continue
        if raw[0] in (" ", "\t"):
            if prev_strict_key is not None:
                problems.append(f"line {lineno}: unexpected indented continuation after '{prev_strict_key}'")
                prev_strict_key = None
            # Nested mapping or block scalar continuation for non-strict key
            continue
        if raw[0] == "-":
            prev_strict_key = None
            continue

        prev_strict_key = None
        if raw.startswith(("<<:", "<< ", "? ")) or raw == "?" or raw[0] in ("&", "!", "*", "{", "["):
            problems.append(f"line {lineno}: unsupported top-level YAML syntax")
            continue
        if re.match(r'^"[^"]*\\[^"]*"\s*:', raw):
            problems.append(f"line {lineno}: escaped double-quoted top-level key not allowed")
            continue
        if re.match(r"""^(?:"(?:name|version)"|'(?:name|version)')\s*:[^ \t]""", raw):
            problems.append(f"line {lineno}: quoted top-level key must be followed by whitespace after ':'")
            continue
        quoted_key_m = re.match(r"""^(?:"(name|version)"|'(name|version)')\s*:(?:[ \t]+(.*)|\s*)$""", raw)
        if quoted_key_m:
            key = quoted_key_m.group(1) or quoted_key_m.group(2)
            rest = quoted_key_m.group(3) or ""
        else:
            if ":" not in raw:
                continue
            key, rest = raw.split(":", 1)
            key = key.strip()
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*", key):
                continue
        val = rest.strip()
        if key in STRICT_YAML_KEYS:
            prev_strict_key = key
            if key in seen_strict_keys:
                problems.append(f"line {lineno}: duplicate top-level key '{key}'")
                continue
            seen_strict_keys.add(key)
            if not val or val.startswith("#"):
                if key == "version":
                    values["version"] = None
                    continue
                problems.append(f"line {lineno}: missing or non-plain scalar for '{key}'")
                continue
            parsed = _unquote_yaml_scalar(val, strict_key=key)
            if parsed is _YAML_INVALID:
                problems.append(f"line {lineno}: non-plain or unsupported YAML scalar for '{key}'")
                continue
            values[key] = parsed  # type: ignore[assignment]
            continue

        if not val:
            # Block value starts on subsequent indented lines (e.g., provides_tools:)
            continue
        parsed = _unquote_yaml_scalar(val, strict_key=None)
        if parsed is _YAML_INVALID or parsed is None or key in values:
            continue
        values[key] = parsed  # type: ignore[assignment]
    return values, problems


def _unquote_yaml_scalar(val: str, *, strict_key: str | None = None) -> str | None | object:
    if val[0] == '"':
        out: list[str] = []
        i = 1
        escaped = False
        while i < len(val):
            ch = val[i]
            if escaped:
                out.append(ch)
                escaped = False
            elif ch == "\\":
                if strict_key is not None:
                    # Reject escape sequences (e.g., \x62, \u0062) in strict plugin name/version.
                    return _YAML_INVALID
                escaped = True
            elif ch == '"':
                trailing = val[i + 1 :].strip()
                if trailing and not trailing.startswith("#"):
                    return _YAML_INVALID
                res = "".join(out)
                if strict_key is not None:
                    if any(ord(c) < 32 or ord(c) == 127 for c in res):
                        return _YAML_INVALID
                    if strict_key == "version":
                        return None if res == "" else res
                    if not res.strip():
                        return _YAML_INVALID
                return res
            else:
                out.append(ch)
            i += 1
        return _YAML_INVALID
    if val[0] == "'":
        out = []
        i = 1
        while i < len(val):
            ch = val[i]
            if ch == "'":
                if i + 1 < len(val) and val[i + 1] == "'":
                    out.append("'")
                    i += 2
                    continue
                trailing = val[i + 1 :].strip()
                if trailing and not trailing.startswith("#"):
                    return _YAML_INVALID
                res = "".join(out)
                if strict_key is not None:
                    if any(ord(c) < 32 or ord(c) == 127 for c in res):
                        return _YAML_INVALID
                    if strict_key == "version":
                        return None if res == "" else res
                    if not res.strip():
                        return _YAML_INVALID
                return res
            out.append(ch)
            i += 1
        return _YAML_INVALID
    # Unquoted scalar: strip inline comment preceded by whitespace.
    m = re.search(r"\s+#", val)
    if m:
        val = val[: m.start()].rstrip()
    if strict_key is not None:
        if not val:
            return _YAML_INVALID
        if val[0] in YAML_LEADING_INDICATORS:
            return _YAML_INVALID
        if val in ("-", "?", ":") or val.startswith(("- ", "-\t", "? ", "?\t", ": ", ":\t")):
            return _YAML_INVALID
        if ": " in val or ":\t" in val or val.endswith(":"):
            return _YAML_INVALID
        if any(ord(c) < 32 or ord(c) == 127 for c in val):
            return _YAML_INVALID
        low = val.lower()
        if low in YAML_NULL_LITERALS:
            return None if strict_key == "version" else _YAML_INVALID
        if strict_key == "version":
            if val in YAML_TRUE_LITERALS:
                return "True"
            if val in YAML_FALSE_LITERALS:
                return "False"
        elif low in YAML_BOOL_LITERALS:
            return _YAML_INVALID
    return val


def read_init_version(init_path: Path) -> str | None:
    if not init_path.is_file():
        return None
    try:
        text = init_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    for line in text.splitlines():
        m = PLUGIN_INIT_VERSION_RE.match(line.strip())
        if m:
            return m.group(2)
    return None


def parse_release_env(path: Path) -> tuple[dict[str, str], list[str]]:
    """Read only allowlisted non-secret keys from release.env; never quote raw lines."""
    values: dict[str, str] = {}
    problems: list[str] = []
    text = path.read_text(encoding="utf-8", errors="replace")
    if text.startswith("\ufeff"):
        text = text[1:]
    for lineno, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export ") and len(line) > 7 and line[7].strip():
            line = line[7:].lstrip()
        if "=" not in line:
            problems.append(f"line {lineno}: malformed entry (missing '=')")
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        if not ENV_KEY_RE.fullmatch(key):
            problems.append(f"line {lineno}: invalid variable name")
            continue
        if key not in RELEASE_ENV_ALLOWLIST:
            # Never store or echo non-allowlisted values (secrets may exist if wrong file passed).
            continue
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
            val = val[1:-1]
        if key in values and values[key] != val:
            problems.append(f"line {lineno}: conflicting duplicate key '{key}'")
            continue
        values[key] = val
    return values, problems


def check_bundle_and_release(
    bundle: Path,
    *,
    mode: str,
    release_env_path: Path | None,
    expected_digest: str | None,
    expected_version: str | None,
    archive_path: Path | None,
    verify_files: bool,
    errors: list[dict],
) -> dict:
    """Check (b): bundle integrity + release.env digest/version alignment."""
    info: dict = {
        "bundle_path": str(bundle),
        "package_version": None,
        "manifest_version": None,
        "tree_sha256": None,
        "bundle_plugin_name": None,
        "bundle_plugin_version": None,
        "bundle_plugin_init_version": None,
        "manifest_files_checked": False,
        "release_env_path": str(release_env_path) if release_env_path else None,
        "release_env_status": "not-checked",
    }

    if not bundle.is_dir() or bundle.is_symlink():
        add_error(errors, "PREFLIGHT-BUNDLE-INVALID", "release", "Bundle path is missing or is a symlink.")
        return info
    bundle_real = Path(os.path.realpath(bundle))

    pkg_path = bundle_real / "package.json"
    manifest_path = bundle_real / "deploy/BUNDLE-MANIFEST.json"
    if not pkg_path.is_file() or pkg_path.is_symlink():
        add_error(errors, "PREFLIGHT-BUNDLE-INVALID", "release", "Bundle is missing regular package.json.")
        return info
    if not manifest_path.is_file() or manifest_path.is_symlink():
        add_error(errors, "PREFLIGHT-BUNDLE-INVALID", "release", "Bundle is missing regular deploy/BUNDLE-MANIFEST.json.")
        return info

    try:
        pkg = json.loads(pkg_path.read_text(encoding="utf-8"))
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        add_error(errors, "PREFLIGHT-BUNDLE-INVALID", "release", "Bundle package.json or BUNDLE-MANIFEST.json is unreadable JSON.")
        return info

    pkg_ver = pkg.get("version") if isinstance(pkg, dict) else None
    man_ver = manifest.get("version") if isinstance(manifest, dict) else None
    files = manifest.get("files") if isinstance(manifest, dict) else None
    declared_tree = manifest.get("treeSha256") if isinstance(manifest, dict) else None

    info["package_version"] = pkg_ver
    info["manifest_version"] = man_ver

    if not isinstance(pkg_ver, str) or not pkg_ver.strip():
        add_error(errors, "PREFLIGHT-BUNDLE-INVALID", "release", "package.json version is missing.")
        return info
    if not isinstance(files, dict) or not files or not isinstance(declared_tree, str) or not HEX64_RE.fullmatch(declared_tree):
        add_error(errors, "PREFLIGHT-BUNDLE-INVALID", "release", "BUNDLE-MANIFEST.json has invalid files map or treeSha256.")
        return info

    computed_tree = hashlib.sha256(
        json.dumps(files, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    info["tree_sha256"] = computed_tree
    if not hmac.compare_digest(computed_tree, declared_tree):
        add_error(errors, "PREFLIGHT-BUNDLE-INVALID", "release", "BUNDLE-MANIFEST.json treeSha256 does not match its files map.")

    if not isinstance(man_ver, str) or man_ver != pkg_ver:
        add_error(
            errors,
            "PREFLIGHT-BUNDLE-VERSION-MISMATCH",
            "release",
            f"BUNDLE-MANIFEST.json version ({man_ver!r}) does not match package.json version ({pkg_ver!r}).",
        )

    if verify_files:
        for rel, expected_hash in files.items():
            if not isinstance(rel, str) or not isinstance(expected_hash, str) or not HEX64_RE.fullmatch(expected_hash):
                add_error(errors, "PREFLIGHT-BUNDLE-INVALID", "release", "Invalid entry in BUNDLE-MANIFEST.json.")
                break
            target = bundle_real / rel
            if target.is_symlink() or not Path(os.path.realpath(target)).is_relative_to(bundle_real) or not target.is_file():
                add_error(errors, "PREFLIGHT-BUNDLE-INVALID", "release", f"Invalid or missing bundle file: {rel}")
                break
            if not hmac.compare_digest(sha256_file(target), expected_hash):
                add_error(errors, "PREFLIGHT-BUNDLE-INVALID", "release", f"Bundle content hash mismatch: {rel}")
                break
        else:
            # Also reject unlisted files, symlinks, and bytecode caches in the bundle.
            present: set[str] = set()
            unlisted_problem = False
            for dirpath, dirnames, filenames in os.walk(bundle_real):
                for d in dirnames:
                    p = Path(dirpath) / d
                    if p.is_symlink() or d == "__pycache__":
                        add_error(errors, "PREFLIGHT-BUNDLE-INVALID", "release", f"Forbidden symlinked directory or bytecode cache in bundle: {p.relative_to(bundle_real)}")
                        unlisted_problem = True
                        break
                if unlisted_problem:
                    break
                for n in filenames:
                    p = Path(dirpath) / n
                    if p.is_symlink() or n.endswith((".pyc", ".pyo")):
                        add_error(errors, "PREFLIGHT-BUNDLE-INVALID", "release", f"Forbidden symlink or bytecode file in bundle: {p.relative_to(bundle_real)}")
                        unlisted_problem = True
                        break
                    present.add(str(p.relative_to(bundle_real)))
                if unlisted_problem:
                    break
            if not unlisted_problem:
                extra = sorted(present - (set(files.keys()) | {"deploy/BUNDLE-MANIFEST.json", "docs/SOURCE-MANIFEST.json"}))
                if extra:
                    add_error(errors, "PREFLIGHT-BUNDLE-INVALID", "release", f"Unlisted file(s) present in bundle: {', '.join(extra[:5])}")
                else:
                    info["manifest_files_checked"] = True

    # Inspect bundle's bot-plugin manifest and __init__.py version consistency.
    bp_yaml = bundle_real / "bot-plugin/plugin.yaml"
    bp_init = bundle_real / "bot-plugin/__init__.py"
    if bp_yaml.is_file() and not bp_yaml.is_symlink():
        scalars, yprobs = parse_simple_yaml_scalars(bp_yaml.read_text(encoding="utf-8", errors="replace"))
        bp_name = scalars.get("name")
        bp_ver = scalars.get("version")
        if yprobs or not bp_name or not bp_ver or not BRIDGE_VERSION_RE.fullmatch(bp_ver):
            add_error(errors, "PREFLIGHT-BUNDLE-INVALID", "release", "Bundle bot-plugin/plugin.yaml is invalid or missing plain name/version.")
        else:
            info["bundle_plugin_name"] = bp_name
            info["bundle_plugin_version"] = bp_ver
            info["bundle_plugin_init_version"] = read_init_version(bp_init)
            if info["bundle_plugin_version"] and info["bundle_plugin_init_version"] and info["bundle_plugin_version"] != info["bundle_plugin_init_version"]:
                add_error(
                    errors,
                    "PREFLIGHT-BUNDLE-PLUGIN-VERSION-MISMATCH",
                    "release",
                    f"Bundle bot-plugin/plugin.yaml version ({info['bundle_plugin_version']}) disagrees with bot-plugin/__init__.py ({info['bundle_plugin_init_version']}).",
                )

    if expected_digest is not None:
        norm = expected_digest.strip().lower()
        if not HEX64_RE.fullmatch(norm) or not hmac.compare_digest(norm, computed_tree):
            add_error(errors, "PREFLIGHT-RELEASE-DIGEST-MISMATCH", "release", "Expected release digest does not match bundle treeSha256.")

    if expected_version is not None and expected_version != pkg_ver:
        add_error(errors, "PREFLIGHT-RELEASE-VERSION-MISMATCH", "release", "Expected release version does not match bundle package.json version.")

    # Check release.env
    archive_sha_expected: str | None = None
    if release_env_path is None:
        if mode == "upgrade":
            info["release_env_status"] = "missing"
            add_error(errors, "PREFLIGHT-RELEASE-ENV-MISSING", "release", "--release-env is required in upgrade mode.")
        else:
            if expected_digest is None:
                info["release_env_status"] = "missing"
                add_error(errors, "PREFLIGHT-RELEASE-ENV-MISSING", "release", "Either --release-env or --expected-digest is required in install mode.")
            else:
                info["release_env_status"] = "checked-via-expected-digest"
    else:
        try:
            st = os.lstat(release_env_path)
        except OSError:
            info["release_env_status"] = "missing"
            add_error(errors, "PREFLIGHT-RELEASE-ENV-UNSAFE", "release", "release.env does not exist or cannot be stat'd.")
            return info

        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
            info["release_env_status"] = "unsafe"
            add_error(errors, "PREFLIGHT-RELEASE-ENV-UNSAFE", "release", "release.env must be a regular non-symlink file.")
            return info
        if stat.S_IMODE(st.st_mode) & 0o002:
            info["release_env_status"] = "unsafe"
            add_error(errors, "PREFLIGHT-RELEASE-ENV-UNSAFE", "release", "release.env must not be world-writable.")
            return info

        env_vals, parse_problems = parse_release_env(release_env_path)
        if parse_problems:
            info["release_env_status"] = "parse-error"
            add_error(errors, "PREFLIGHT-RELEASE-ENV-PARSE", "release", "; ".join(parse_problems))
            return info

        d1 = env_vals.get("LIBETECH_BUILD_DIGEST")
        d2 = env_vals.get("LIBETECH_BUNDLE_TREE_SHA256")
        if d1 is not None and d2 is not None and d1.lower() != d2.lower():
            add_error(errors, "PREFLIGHT-RELEASE-DIGEST-CONFLICT", "release", "LIBETECH_BUILD_DIGEST and LIBETECH_BUNDLE_TREE_SHA256 disagree in release.env.")
        rel_digest = (d1 or d2 or "").strip().lower()
        if not HEX64_RE.fullmatch(rel_digest) or not hmac.compare_digest(rel_digest, computed_tree):
            add_error(errors, "PREFLIGHT-RELEASE-DIGEST-MISMATCH", "release", "release.env digest is missing, malformed, or does not match bundle treeSha256.")

        v1 = env_vals.get("LIBETECH_RELEASE_VERSION")
        v2 = env_vals.get("RELEASE_VERSION")
        if v1 is not None and v2 is not None and v1 != v2:
            add_error(errors, "PREFLIGHT-RELEASE-VERSION-CONFLICT", "release", "LIBETECH_RELEASE_VERSION and RELEASE_VERSION disagree in release.env.")
        rel_ver = v1 or v2
        if not rel_ver or rel_ver != pkg_ver:
            add_error(errors, "PREFLIGHT-RELEASE-VERSION-MISMATCH", "release", "release.env version is missing or does not match bundle version.")

        rel_plugin_ver = env_vals.get("LIBETECH_PLUGIN_VERSION")
        if rel_plugin_ver is not None and info["bundle_plugin_version"] and rel_plugin_ver != info["bundle_plugin_version"]:
            add_error(
                errors,
                "PREFLIGHT-RELEASE-PLUGIN-VERSION-MISMATCH",
                "release",
                "release.env LIBETECH_PLUGIN_VERSION does not match bundle bot-plugin version.",
            )

        src_sha = env_vals.get("SOURCE_SHA")
        if src_sha is not None and not HEX40_RE.fullmatch(src_sha):
            add_error(errors, "PREFLIGHT-RELEASE-SOURCE-SHA-INVALID", "release", "release.env SOURCE_SHA must be 40 lowercase hex digits.")

        arch_sha = env_vals.get("LIBETECH_ARCHIVE_SHA256")
        if arch_sha is not None:
            if not HEX64_RE.fullmatch(arch_sha.lower()):
                add_error(errors, "PREFLIGHT-RELEASE-ARCHIVE-SHA-INVALID", "release", "release.env LIBETECH_ARCHIVE_SHA256 must be 64 hex digits.")
            else:
                archive_sha_expected = arch_sha.lower()

        info["release_env_keys_checked"] = sorted(env_vals.keys())
        info["release_env_status"] = "verified"

    if archive_path is not None:
        expected_arch = archive_sha_expected or (os.environ.get("LIBETECH_ARCHIVE_SHA256", "").strip().lower() or None)
        if not expected_arch or not HEX64_RE.fullmatch(expected_arch):
            add_error(errors, "PREFLIGHT-ARCHIVE-SHA-MISMATCH", "release", "Archive SHA-256 expected value is missing or malformed.")
        elif archive_path.is_symlink() or not archive_path.is_file():
            add_error(errors, "PREFLIGHT-ARCHIVE-SHA-MISMATCH", "release", "Archive path is not a regular non-symlink file.")
        elif not hmac.compare_digest(sha256_file(archive_path), expected_arch):
            add_error(errors, "PREFLIGHT-ARCHIVE-SHA-MISMATCH", "release", "Archive SHA-256 does not match expected digest.")

    return info


def resolve_scan_dirs(
    explicit_dirs: list[str] | None,
    hermes_root: Path,
    hermes_profile: Path,
    mode: str,
    project_dirs: list[str] | None = None,
) -> list[tuple[Path, bool, str]]:
    """Return ordered list of (scan_dir, required, source) in Hermes load order (lowest -> highest precedence).

    Hermes scans bundled (<hermes_root>/hermes-agent/plugins) < user ($HERMES_HOME/plugins)
    < project (--project-plugin-dir). `~/.hermes/plugins` is NOT scanned by Hermes when
    HERMES_HOME points to a separate profile directory; stray copies of the LibeTech bridge
    there are checked separately.
    Deduplicates identical canonical paths while preserving the higher-precedence position and required flag.
    """
    raw: list[tuple[Path, bool, str]]
    if explicit_dirs:
        bundled_canon = Path(os.path.realpath(hermes_root / "hermes-agent/plugins"))
        user_canon = Path(os.path.realpath(hermes_profile / "plugins"))
        raw = []
        for d in explicit_dirs:
            p = Path(d)
            p_canon = Path(os.path.realpath(p))
            if p_canon == user_canon:
                src = "user"
            elif p_canon == bundled_canon:
                src = "bundled"
            else:
                src = "custom"
            raw.append((p, True, src))
    else:
        raw = [
            (hermes_root / "hermes-agent/plugins", False, "bundled"),
            (hermes_profile / "plugins", mode == "upgrade", "user"),
        ]
    if project_dirs:
        raw.extend((Path(d), True, "project") for d in project_dirs)

    by_canon: dict[Path, tuple[Path, bool, str]] = {}
    order: list[Path] = []
    for path, required, source in raw:
        canon = Path(os.path.realpath(path))
        if canon in by_canon:
            prev_path, prev_req, prev_src = by_canon[canon]
            prev_rank = HERMES_SOURCE_RANK.get(prev_src, -1)
            new_rank = HERMES_SOURCE_RANK.get(source, -1)
            chosen_src = source if new_rank >= prev_rank else prev_src
            chosen_path = path if chosen_src == source and source != "custom" else prev_path
            order.remove(canon)
            by_canon[canon] = (chosen_path, prev_req or required, chosen_src)
        else:
            by_canon[canon] = (path, required, source)
        order.append(canon)
    resolved = [by_canon[c] for c in order]
    # Rank known Hermes tiers (bundled < user < project) regardless of CLI argument order;
    # custom directories keep their relative order after known Hermes tiers.
    resolved.sort(key=lambda item: HERMES_SOURCE_RANK.get(item[2], len(HERMES_SOURCE_RANK)))
    return resolved


def _normalize_scan_spec(spec: tuple) -> tuple[Path, bool, str]:
    if len(spec) == 2:
        return Path(spec[0]), bool(spec[1]), "custom"
    return Path(spec[0]), bool(spec[1]), str(spec[2])


def _resolve_duplicate_winner(copies: list[dict], precedence: str) -> tuple[dict | None, bool, str | None]:
    """Resolve which duplicate copy wins under Hermes's precedence model, or report undetermined.

    - `--precedence first-wins` is not supported by Hermes (later sources win), so any
      duplicate under `first-wins` is marked undetermined (`winner_determined=False`).
    - Copies carrying different Hermes keys (depth-1 vs depth-2) are marked undetermined.
    - Copies spanning different scan roots that include a `custom` override path are marked
      undetermined (Hermes has no `custom` tier).
    - Copies spanning different scan roots/sources with different directory names are marked
      undetermined; the bundled-retention caveat is included only when a bundled copy is present.
    - Known Hermes tiers (`bundled < user < project`) are ranked by Hermes order regardless
      of CLI argument order; within a single scan root, sorted last entry wins.
    """
    if precedence == "first-wins":
        return (
            None,
            False,
            "Hermes has no 'first-wins' precedence rule (later sources win on key collision); winner is undetermined under --precedence first-wins.",
        )
    keys = {c["key"] for c in copies}
    if len(keys) > 1:
        return (
            None,
            False,
            "Copies have different Hermes keys (e.g., depth-1 vs depth-2); Hermes may load multiple copies simultaneously.",
        )
    sources = {c["source"] for c in copies}
    scan_roots = {os.path.realpath(c["scan_dir"]) for c in copies}
    dir_names = {Path(c["path"]).name for c in copies}
    has_bundled = "bundled" in sources
    if "custom" in sources and len(scan_roots) > 1:
        if has_bundled:
            note = "Duplicate copies span different scan directories including custom override path(s) and a bundled directory; Hermes may retain the bundled copy and has no 'custom' source tier."
        else:
            note = "Duplicate copies span different scan directories including custom override path(s) outside standard Hermes source tiers; winner cannot be determined reliably."
        return None, False, note
    if (len(sources) > 1 or len(scan_roots) > 1) and len(dir_names) > 1:
        if has_bundled:
            note = "Duplicate copies span different scan directories/sources with different directory names; Hermes may retain the bundled copy instead of applying last-wins."
        else:
            note = "Duplicate copies span different scan directories with different directory names; winner is not assumed without live Hermes resolution."
        return None, False, note
    if all(c["source"] in HERMES_SOURCE_RANK for c in copies):
        ordered = sorted(copies, key=lambda c: HERMES_SOURCE_RANK[c["source"]])
    else:
        ordered = copies
    return ordered[-1], True, None


def _find_stray_bridge_in_dir(
    root_plugins: Path,
    bundle_plugin_name: str,
    *,
    errors: list[dict],
) -> list[dict]:
    """Scan ~/.hermes/plugins fail-closed for stray copies of `bundle_plugin_name`.

    Valid unrelated manifests with a readable plain `name` are ignored. Unreadable
    directories, unreadable manifests, and manifests whose `name` cannot be determined
    fail closed without printing manifest contents.
    """
    found: list[dict] = []
    try:
        root_stat = os.stat(root_plugins)
    except OSError as exc:
        if exc.errno != errno.ENOENT:
            add_error(errors, "PREFLIGHT-SCAN-DIR-UNREADABLE", "plugins", f"Cannot access directory inside plugin scan path: {root_plugins}")
        return found
    if not stat.S_ISDIR(root_stat.st_mode):
        return found
    root_id = (root_stat.st_dev, root_stat.st_ino)
    bridge_prefixes = (
        bundle_plugin_name + ".",
        bundle_plugin_name + "-",
        bundle_plugin_name + "_",
    )

    def _walk(current: Path, depth: int, ancestors: frozenset[tuple[int, int]]) -> None:
        if depth >= MAX_PLUGIN_SCAN_DEPTH:
            return
        try:
            children = sorted(current.iterdir(), key=lambda p: p.name)
        except OSError:
            add_error(errors, "PREFLIGHT-SCAN-DIR-UNREADABLE", "plugins", f"Cannot list directory inside plugin scan path: {current}")
            return
        for child in children:
            if is_skipped_plugin_dir(child.name):
                continue
            try:
                st = os.stat(child)
            except OSError as exc:
                if exc.errno in (errno.EACCES, errno.EPERM):
                    add_error(errors, "PREFLIGHT-SCAN-DIR-UNREADABLE", "plugins", f"Cannot access directory inside plugin scan path: {child}")
                continue
            if not stat.S_ISDIR(st.st_mode):
                continue
            node_id = (st.st_dev, st.st_ino)
            if node_id in ancestors:
                continue
            manifests = _find_manifests_in_dir(child, errors)
            if manifests is None:
                # Directory could not be accessed; error already recorded.
                continue
            if manifests:
                matched_ver: str | None = None
                is_bridge = child.name == bundle_plugin_name or child.name.startswith(bridge_prefixes)
                for mpath in manifests:
                    parsed, problems, unreadable = _parse_manifest_file(mpath)
                    if unreadable:
                        add_error(errors, "PREFLIGHT-MANIFEST-UNREADABLE", "plugins", f"Cannot read plugin manifest: {mpath}")
                        continue
                    plugin_name = (parsed.get("name") or "").strip()
                    if problems or not plugin_name:
                        detail = "; ".join(problems) if problems else "missing top-level 'name'"
                        add_error(errors, "PREFLIGHT-PLUGIN-MANIFEST-INVALID", "plugins", f"Invalid plugin manifest {mpath}: {detail}")
                        continue
                    if parsed.get("name") == bundle_plugin_name:
                        is_bridge = True
                        if matched_ver is None:
                            matched_ver = parsed.get("version")
                if is_bridge:
                    found.append({
                        "name": bundle_plugin_name,
                        "version": matched_ver,
                        "path": str(child),
                        "realpath": os.path.realpath(child),
                        "scan_dir": str(root_plugins),
                        "source": "hermes-root-plugins",
                        "depth": depth + 1,
                    })
                continue
            if depth + 1 < MAX_PLUGIN_SCAN_DEPTH:
                _walk(child, depth + 1, ancestors | {node_id})

    _walk(root_plugins, 0, frozenset({root_id}))
    return found


_WORKER_BOOTSTRAP = (
    "import json, sys\n"
    "ns = {'__name__': 'preflight_worker'}\n"
    "exec(compile(sys.stdin.read(), '<preflight-worker>', 'exec'), ns)\n"
    "raise SystemExit(ns['_run_plugin_worker'](json.loads(sys.argv[1])))\n"
)


def _resolve_hermes_identity(hermes_user: str | None) -> tuple[str, int, int, str, list[int]]:
    """Resolve non-root POSIX account (name, uid, gid, home, supplementary gids) for Hermes plugin checks."""
    if not isinstance(hermes_user, str) or not hermes_user:
        raise RuntimeError("Hermes account name is missing or empty.")
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in hermes_user):
        raise RuntimeError("Hermes account name contains whitespace or control characters.")
    name = hermes_user
    if name in ("root", "0"):
        raise RuntimeError(f"Hermes account '{name}' is root; cannot verify non-root plugin permissions.")
    if pwd is None:
        raise RuntimeError(f"POSIX account lookup is unavailable for Hermes account '{name}'.")
    try:
        pw = pwd.getpwnam(name)
    except (KeyError, ValueError):
        raise RuntimeError(f"Unknown Hermes account '{name}'.") from None
    if pw.pw_uid == 0:
        raise RuntimeError(f"Hermes account '{pw.pw_name}' resolves to uid 0 (root); cannot verify non-root plugin permissions.")
    try:
        extra_groups = list(os.getgrouplist(pw.pw_name, pw.pw_gid))
    except (AttributeError, OSError):
        extra_groups = [pw.pw_gid]
    return pw.pw_name, pw.pw_uid, pw.pw_gid, pw.pw_dir or "/tmp", extra_groups


def _check_plugins_local(
    scan_specs: list[tuple],
    *,
    mode: str,
    precedence: str,
    bundle_plugin_name: str | None,
    hermes_root: Path,
    errors: list[dict],
    warnings: list[dict],
) -> tuple[dict, list[dict], list[Path]]:
    """Run check (a) plugin scan in the current process identity."""
    plugin_info: dict = {
        "precedence_model": precedence,
        "scan_dirs": [],
        "discovered": [],
        "duplicates": [],
        "stray_root_bridge_copies": [],
    }

    if precedence == "first-wins":
        warnings.append({
            "code": "PREFLIGHT-PRECEDENCE-UNSUPPORTED",
            "check": "plugins",
            "message": "Hermes has no 'first-wins' plugin precedence rule (later sources win on key collision); duplicate winners are reported as undetermined.",
        })

    canonical_scan_roots: list[Path] = []
    discovered: list[dict] = []
    artifacts_in_scan: list[dict] = []
    has_user_source = False

    for raw_spec in scan_specs:
        scan_path, required, source = _normalize_scan_spec(raw_spec)
        if source == "user":
            has_user_source = True
        scan_real = Path(os.path.realpath(scan_path))
        canonical_scan_roots.append(scan_real)
        try:
            root_stat = os.stat(scan_path)
            exists = stat.S_ISDIR(root_stat.st_mode)
            stat_err: OSError | None = None
        except OSError as exc:
            root_stat = None
            exists = False
            stat_err = exc
        plugin_info["scan_dirs"].append({
            "path": str(scan_path),
            "realpath": str(scan_real),
            "source": source,
            "exists": exists,
            "required": required,
        })
        if stat_err is not None:
            if stat_err.errno in (errno.EACCES, errno.EPERM):
                add_error(errors, "PREFLIGHT-SCAN-DIR-UNREADABLE", "plugins", f"Cannot access directory inside plugin scan path: {scan_path}")
            elif required:
                add_error(errors, "PREFLIGHT-SCAN-DIR-MISSING", "plugins", f"Required Hermes plugin scan directory does not exist: {scan_path}")
            continue
        if not exists or root_stat is None:
            if required:
                add_error(errors, "PREFLIGHT-SCAN-DIR-MISSING", "plugins", f"Required Hermes plugin scan directory does not exist: {scan_path}")
            continue

        root_id = (root_stat.st_dev, root_stat.st_ino)

        _walk_plugin_scan_dir(
            scan_root=scan_path,
            source=source,
            current=scan_path,
            depth=0,
            prefix="",
            bundle_plugin_name=bundle_plugin_name,
            ancestors=frozenset({root_id}),
            discovered=discovered,
            artifacts=artifacts_in_scan,
            errors=errors,
            warnings=warnings,
        )

    plugin_info["discovered"] = discovered

    # 1. General Hermes duplicate check: keyed by Hermes manifest key (prefix/dir or name).
    by_key: dict[str, list[dict]] = {}
    for entry in discovered:
        by_key.setdefault(entry["key"], []).append(entry)

    duplicates: list[dict] = []
    reported_bridge_paths: set[str] = set()
    for key in sorted(by_key.keys()):
        copies = by_key[key]
        if len(copies) > 1:
            winner, winner_determined, winner_note = _resolve_duplicate_winner(copies, precedence)
            shadowed = [c for c in copies if c is not winner] if winner is not None else []
            dup_name = winner["name"] if winner is not None else copies[0]["name"]
            dup_entry = {
                "key": key,
                "name": dup_name,
                "match_kind": "hermes-key",
                "count": len(copies),
                "precedence": precedence,
                "winner_determined": winner_determined,
                "winner": winner,
                "winner_note": winner_note,
                "shadowed": shadowed,
                "copies": copies,
            }
            duplicates.append(dup_entry)
            if bundle_plugin_name and any(c["name"] == bundle_plugin_name for c in copies):
                reported_bridge_paths.update(c["path"] for c in copies)
            if winner is not None:
                ver_label = winner["version"] if winner["version"] is not None else "null"
                msg = f"Duplicate plugin key '{key}' found ({len(copies)} copies); winner under {precedence}: {winner['path']} (version={ver_label})."
            else:
                msg = f"Duplicate plugin key '{key}' found ({len(copies)} copies); winner undetermined ({winner_note})."
            add_error(errors, "PREFLIGHT-PLUGIN-DUPLICATE", "plugins", msg)

    # 2. Strict rule for the LibeTech bridge plugin (libetech-ai-os-bridge):
    #    any copy anywhere carrying name == bundle_plugin_name outside the single canonical install is an error.
    if bundle_plugin_name:
        bridge_copies = [e for e in discovered if e["name"] == bundle_plugin_name]
        if mode == "install":
            if bridge_copies:
                paths = ", ".join(e["path"] for e in bridge_copies)
                add_error(
                    errors,
                    "PREFLIGHT-PLUGIN-ALREADY-EXISTS",
                    "plugins",
                    f"Plugin '{bundle_plugin_name}' already exists in Hermes scan path(s): {paths}",
                )
        else:
            if len(bridge_copies) > 1:
                all_paths = {c["path"] for c in bridge_copies}
                if not all_paths.issubset(reported_bridge_paths):
                    winner, winner_determined, winner_note = _resolve_duplicate_winner(bridge_copies, precedence)
                    shadowed = [c for c in bridge_copies if c is not winner] if winner is not None else []
                    duplicates.append({
                        "key": bundle_plugin_name,
                        "name": bundle_plugin_name,
                        "match_kind": "bridge-name",
                        "count": len(bridge_copies),
                        "precedence": precedence,
                        "winner_determined": winner_determined,
                        "winner": winner,
                        "winner_note": winner_note,
                        "shadowed": shadowed,
                        "copies": bridge_copies,
                    })
                    if winner is not None:
                        ver_label = winner["version"] if winner["version"] is not None else "null"
                        msg = f"Multiple copies of bridge plugin '{bundle_plugin_name}' found ({len(bridge_copies)} copies); winner under {precedence}: {winner['path']} (version={ver_label})."
                    else:
                        msg = f"Multiple copies of bridge plugin '{bundle_plugin_name}' found ({len(bridge_copies)} copies); winner undetermined ({winner_note})."
                    add_error(errors, "PREFLIGHT-PLUGIN-DUPLICATE", "plugins", msg)
            elif len(bridge_copies) == 1:
                only = bridge_copies[0]
                dir_name = Path(only["path"]).name
                bad_source = only["source"] == "bundled" or (has_user_source and only["source"] != "user")
                if only["depth"] != 1 or dir_name != bundle_plugin_name or bad_source:
                    add_error(
                        errors,
                        "PREFLIGHT-BRIDGE-NONCANONICAL",
                        "plugins",
                        f"Bridge plugin '{bundle_plugin_name}' is installed outside its canonical location ($HERMES_HOME/plugins/{bundle_plugin_name}): {only['path']} (source={only['source']}, depth={only['depth']}).",
                    )

        # Separate bridge-only scan of ~/.hermes/plugins when HERMES_HOME is a distinct profile directory.
        # Valid unrelated plugins are ignored, while unreadable dirs/manifests and undetermined names fail closed.
        root_plugins = hermes_root / "plugins"
        if has_user_source and os.path.lexists(root_plugins):
            try:
                rp_stat = os.stat(root_plugins)
            except OSError as exc:
                if exc.errno in (errno.EACCES, errno.EPERM):
                    add_error(errors, "PREFLIGHT-SCAN-DIR-UNREADABLE", "plugins", f"Cannot access directory inside plugin scan path: {root_plugins}")
                rp_stat = None
            if rp_stat is not None and stat.S_ISDIR(rp_stat.st_mode):
                root_plugins_real = Path(os.path.realpath(root_plugins))
                if root_plugins_real not in canonical_scan_roots:
                    stray_root_bridges = _find_stray_bridge_in_dir(root_plugins, bundle_plugin_name, errors=errors)
                    plugin_info["stray_root_bridge_copies"] = stray_root_bridges
                    for stray in stray_root_bridges:
                        err_code = "PREFLIGHT-PLUGIN-ALREADY-EXISTS" if mode == "install" else "PREFLIGHT-BRIDGE-NONCANONICAL"
                        add_error(
                            errors,
                            err_code,
                            "plugins",
                            f"Stray copy of bridge plugin '{bundle_plugin_name}' found in {root_plugins} (outside profile $HERMES_HOME/plugins): {stray['path']}",
                        )

    plugin_info["duplicates"] = duplicates
    return plugin_info, artifacts_in_scan, canonical_scan_roots


def _run_plugin_worker(payload: dict) -> int:
    """Dropped-privilege worker entry point for plugin checks (must never execute as euid 0)."""
    if os.geteuid() == 0:
        return 97
    resuid = list(os.getresuid()) if hasattr(os, "getresuid") else [os.getuid(), os.geteuid(), os.geteuid()]
    resgid = list(os.getresgid()) if hasattr(os, "getresgid") else [os.getgid(), os.getegid(), os.getegid()]
    groups = sorted(set(os.getgroups())) if hasattr(os, "getgroups") else [resgid[1]]

    hermes_root = Path(payload["hermes_root"])
    mode = str(payload["mode"])
    precedence = str(payload["precedence"])
    bundle_plugin_name = payload.get("bundle_plugin_name")
    if payload.get("use_resolve"):
        hermes_profile = Path(payload["hermes_profile"])
        scan_specs = resolve_scan_dirs(
            payload.get("explicit_dirs"),
            hermes_root,
            hermes_profile,
            mode,
            project_dirs=payload.get("project_dirs"),
        )
    else:
        scan_specs = [(Path(p), bool(req), str(src)) for p, req, src in payload["scan_specs"]]
    w_errors: list[dict] = []
    w_warnings: list[dict] = []
    plugin_info, artifacts_in_scan, canonical_scan_roots = _check_plugins_local(
        scan_specs,
        mode=mode,
        precedence=precedence,
        bundle_plugin_name=bundle_plugin_name,
        hermes_root=hermes_root,
        errors=w_errors,
        warnings=w_warnings,
    )
    print(json.dumps({
        "worker_identity": {
            "resuid": resuid,
            "resgid": resgid,
            "groups": groups,
        },
        "plugin_info": plugin_info,
        "artifacts_in_scan": artifacts_in_scan,
        "canonical_scan_roots": [str(p) for p in canonical_scan_roots],
        "errors": w_errors,
        "warnings": w_warnings,
    }))
    return 0


def _canonicalize_root_path(raw: Path | str) -> str:
    """Keep absolute paths verbatim (no realpath/symlink/.. collapse); for relative paths, fold only leading ./.. against physical cwd."""
    s = os.fspath(raw)
    if os.path.isabs(s):
        return s
    base = os.getcwd()
    parts = s.split("/")
    i = 0
    while i < len(parts) and parts[i] in (".", "..", ""):
        if parts[i] == "..":
            base = os.path.dirname(base)
        i += 1
    rest = "/".join(parts[i:])
    return os.path.join(base, rest) if rest else base


def _is_exact_int(val: object) -> bool:
    return type(val) is int


def _is_nonempty_str(val: object) -> bool:
    return isinstance(val, str) and bool(val)


def _is_opt_str(val: object) -> bool:
    return val is None or isinstance(val, str)


def _is_abs_path_str(val: object) -> bool:
    return isinstance(val, str) and bool(val) and "\x00" not in val and os.path.isabs(val)


def _is_canonical_abs_path_str(val: object) -> bool:
    return _is_abs_path_str(val) and not any(part in (".", "..") for part in val.split("/"))  # type: ignore[union-attr]


def _validate_discovered_entry(item: object) -> None:
    if not isinstance(item, dict) or set(item.keys()) != EXPECTED_DISCOVERED_KEYS:
        raise ValueError("malformed discovered entry")
    if not (
        _is_nonempty_str(item["key"])
        and _is_nonempty_str(item["name"])
        and (item["prefix"] is None or _is_nonempty_str(item["prefix"]))
        and isinstance(item["manifest_file"], str)
        and item["manifest_file"] in MANIFEST_FILENAMES
        and _is_opt_str(item["version"])
        and _is_opt_str(item["code_version"])
        and _is_abs_path_str(item["path"])
        and _is_canonical_abs_path_str(item["realpath"])
        and type(item["is_symlink"]) is bool
        and _is_abs_path_str(item["scan_dir"])
        and _is_nonempty_str(item["source"])
        and _is_exact_int(item["depth"])
        and 1 <= item["depth"] <= MAX_PLUGIN_SCAN_DEPTH
        and _is_nonempty_str(item["sha256_manifest"])
        and (item["sha256_init"] is None or _is_nonempty_str(item["sha256_init"]))
    ):
        raise ValueError("malformed discovered entry")


def _validate_worker_output(
    data: object,
    *,
    expected_uid: int,
    expected_gid: int,
    expected_groups: list[int],
    expected_precedence: str,
    expected_scan_specs: list[tuple[str, bool, str]] | None = None,
    resolve_context: dict | None = None,
) -> tuple[dict, dict, list[dict], list[dict], list[dict], list[Path]]:
    """Strictly validate dropped-privilege worker JSON output down to nested fields and canonical scan roots."""
    if not isinstance(data, dict) or set(data.keys()) != EXPECTED_WORKER_OUTPUT_KEYS:
        raise ValueError("unexpected worker payload keys")

    w_ident = data["worker_identity"]
    if not isinstance(w_ident, dict) or set(w_ident.keys()) != EXPECTED_WORKER_IDENTITY_KEYS:
        raise ValueError("malformed worker_identity")
    resuid = w_ident["resuid"]
    resgid = w_ident["resgid"]
    groups = w_ident["groups"]
    if (
        not isinstance(resuid, list)
        or len(resuid) != 3
        or not all(_is_exact_int(x) for x in resuid)
        or expected_uid == 0
        or resuid != [expected_uid, expected_uid, expected_uid]
    ):
        raise ValueError("worker resuid mismatch")
    if (
        not isinstance(resgid, list)
        or len(resgid) != 3
        or not all(_is_exact_int(x) for x in resgid)
        or resgid != [expected_gid, expected_gid, expected_gid]
    ):
        raise ValueError("worker resgid mismatch")
    if (
        not isinstance(groups, list)
        or not all(_is_exact_int(x) for x in groups)
        or sorted(set(groups)) != sorted(set(expected_groups))
    ):
        raise ValueError("worker groups mismatch")

    plugin_info = data["plugin_info"]
    if not isinstance(plugin_info, dict) or set(plugin_info.keys()) != EXPECTED_PLUGIN_INFO_KEYS:
        raise ValueError("malformed plugin_info")
    if not isinstance(plugin_info["precedence_model"], str) or plugin_info["precedence_model"] != expected_precedence:
        raise ValueError("malformed precedence_model")
    for list_key in ("scan_dirs", "discovered", "duplicates", "stray_root_bridge_copies"):
        if not isinstance(plugin_info[list_key], list) or not all(isinstance(x, dict) for x in plugin_info[list_key]):
            raise ValueError(f"malformed plugin_info.{list_key}")
    for sd in plugin_info["scan_dirs"]:
        if (
            set(sd.keys()) != EXPECTED_SCAN_DIR_KEYS
            or not _is_abs_path_str(sd["path"])
            or not _is_canonical_abs_path_str(sd["realpath"])
            or not _is_nonempty_str(sd["source"])
            or type(sd["exists"]) is not bool
            or type(sd["required"]) is not bool
        ):
            raise ValueError("malformed scan_dirs entry")
    for item in plugin_info["discovered"]:
        _validate_discovered_entry(item)
    for dup in plugin_info["duplicates"]:
        if (
            set(dup.keys()) != EXPECTED_DUPLICATE_KEYS
            or not _is_nonempty_str(dup["key"])
            or not _is_nonempty_str(dup["name"])
            or dup["match_kind"] not in ("hermes-key", "bridge-name")
            or not _is_exact_int(dup["count"])
            or dup["count"] < 2
            or not isinstance(dup["precedence"], str)
            or dup["precedence"] != expected_precedence
            or type(dup["winner_determined"]) is not bool
            or not _is_opt_str(dup["winner_note"])
            or not isinstance(dup["shadowed"], list)
            or not isinstance(dup["copies"], list)
            or len(dup["copies"]) != dup["count"]
        ):
            raise ValueError("malformed duplicates entry")
        if dup["winner_determined"]:
            _validate_discovered_entry(dup["winner"])
        elif dup["winner"] is not None:
            raise ValueError("malformed duplicates winner")
        for s_item in dup["shadowed"]:
            _validate_discovered_entry(s_item)
        for c_item in dup["copies"]:
            _validate_discovered_entry(c_item)
    for stray in plugin_info["stray_root_bridge_copies"]:
        if (
            set(stray.keys()) != EXPECTED_STRAY_KEYS
            or not _is_nonempty_str(stray["name"])
            or not _is_opt_str(stray["version"])
            or not _is_abs_path_str(stray["path"])
            or not _is_canonical_abs_path_str(stray["realpath"])
            or not _is_abs_path_str(stray["scan_dir"])
            or not _is_nonempty_str(stray["source"])
            or not _is_exact_int(stray["depth"])
            or not (1 <= stray["depth"] <= MAX_PLUGIN_SCAN_DEPTH)
        ):
            raise ValueError("malformed stray_root_bridge_copies entry")

    w_errors = data["errors"]
    w_warnings = data["warnings"]
    for label, entries in (("errors", w_errors), ("warnings", w_warnings)):
        if not isinstance(entries, list):
            raise ValueError(f"malformed {label}")
        for entry in entries:
            if (
                not isinstance(entry, dict)
                or set(entry.keys()) != EXPECTED_DIAGNOSTIC_KEYS
                or not _is_nonempty_str(entry["code"])
                or not _is_nonempty_str(entry["check"])
                or not _is_nonempty_str(entry["message"])
            ):
                raise ValueError(f"malformed {label} item")

    artifacts_in_scan = data["artifacts_in_scan"]
    if not isinstance(artifacts_in_scan, list):
        raise ValueError("malformed artifacts_in_scan")
    for art in artifacts_in_scan:
        if (
            not isinstance(art, dict)
            or set(art.keys()) != EXPECTED_ARTIFACT_KEYS
            or not _is_abs_path_str(art["path"])
            or not _is_abs_path_str(art["scan_dir"])
            or not _is_nonempty_str(art["name"])
        ):
            raise ValueError("malformed artifacts_in_scan item")

    raw_roots = data["canonical_scan_roots"]
    expected_roots = [sd["realpath"] for sd in plugin_info["scan_dirs"]]
    if (
        not isinstance(raw_roots, list)
        or len(raw_roots) != len(expected_roots)
        or not all(_is_canonical_abs_path_str(p) for p in raw_roots)
        or raw_roots != expected_roots
    ):
        raise ValueError("malformed canonical_scan_roots")

    if expected_scan_specs is not None:
        actual_scan_specs = [(sd["path"], sd["required"], sd["source"]) for sd in plugin_info["scan_dirs"]]
        if actual_scan_specs != expected_scan_specs:
            raise ValueError("scan_dirs mismatch against sent scan_specs")
    elif resolve_context is not None:
        scan_dirs = plugin_info["scan_dirs"]
        if len(scan_dirs) < 1:
            raise ValueError("empty scan_dirs from resolve worker")
        explicit = resolve_context["explicit_dirs"]
        projects = resolve_context["project_dirs"]
        r_mode = resolve_context["mode"]
        bundled_p = str(Path(resolve_context["hermes_root"]) / "hermes-agent/plugins")
        user_p = str(Path(resolve_context["hermes_profile"]) / "plugins")
        if explicit:
            allowed_paths = {str(Path(d)) for d in explicit}
            allowed_sources = {"bundled", "user", "custom"}
        else:
            allowed_paths = {bundled_p, user_p}
            allowed_sources = {"bundled", "user"}
        if projects:
            allowed_paths |= {str(Path(d)) for d in projects}
            allowed_sources.add("project")
        seen_paths: set[str] = set()
        for sd in scan_dirs:
            p_str = sd["path"]
            if p_str not in allowed_paths or p_str in seen_paths or sd["source"] not in allowed_sources:
                raise ValueError("unexpected scan_dir path or source from resolve worker")
            seen_paths.add(p_str)
        if explicit:
            if not all(sd["required"] for sd in scan_dirs):
                raise ValueError("explicit scan_dir missing required flag")
            if projects and not any(sd["source"] == "project" for sd in scan_dirs):
                raise ValueError("project scan_dir missing from resolve worker")
        elif projects:
            if not any(sd["source"] == "project" and sd["required"] for sd in scan_dirs):
                raise ValueError("required project scan_dir missing from resolve worker")
            for sd in scan_dirs:
                if sd["source"] == "project" and not sd["required"]:
                    raise ValueError("project scan_dir must be required")
                elif sd["source"] == "user" and sd["required"] != (r_mode == "upgrade"):
                    raise ValueError("user scan_dir required flag mismatch")
                elif sd["source"] == "bundled" and sd["required"]:
                    raise ValueError("bundled scan_dir must not be required")
        else:
            user_entries = [sd for sd in scan_dirs if sd["path"] == user_p]
            if len(user_entries) != 1 or user_entries[0]["source"] != "user" or user_entries[0]["required"] != (r_mode == "upgrade"):
                raise ValueError("user scan_dir missing or mismatched from resolve worker")
            for sd in scan_dirs:
                if sd["path"] != user_p and (sd["source"] != "bundled" or sd["required"]):
                    raise ValueError("bundled scan_dir mismatched from resolve worker")

    return (
        plugin_info,
        {"resuid": resuid, "resgid": resgid, "groups": sorted(set(groups))},
        w_errors,
        w_warnings,
        artifacts_in_scan,
        [Path(p) for p in raw_roots],
    )


def _run_plugins_dropped_to_hermes(
    scan_specs: list[tuple],
    *,
    mode: str,
    precedence: str,
    bundle_plugin_name: str | None,
    hermes_root: Path,
    hermes_user: str | None,
    explicit_dirs: list[str] | None,
    project_dirs: list[str] | None,
    hermes_profile: Path | None,
    use_resolve_in_worker: bool,
    errors: list[dict],
    warnings: list[dict],
) -> tuple[dict, list[dict], list[Path]]:
    """Run plugin checks in an isolated child process under the non-root Hermes account.

    Pipes this script's source via stdin (`cwd='/'`, minimal non-secret env) so root-only
    bundle snapshots such as `/root/.libetech-restore.*` never need to be opened by the
    Hermes account. Absolute input paths are kept verbatim while relative paths only fold
    leading `.`/`..` segments against the caller's physical cwd, so symlinks and traversal
    permissions are always evaluated by the unprivileged Hermes worker. Fails closed
    (`PREFLIGHT-HERMES-IDENTITY-UNVERIFIED`) if privileges cannot be dropped or worker output
    fails strict schema and credential verification.
    """
    if scan_specs:
        fallback_roots = [Path(os.path.realpath(_canonicalize_root_path(_normalize_scan_spec(s)[0]))) for s in scan_specs]
    else:
        raw_fallback: list[Path] = []
        if explicit_dirs:
            raw_fallback.extend(Path(d) for d in explicit_dirs)
        else:
            raw_fallback.append(hermes_root / "hermes-agent/plugins")
            if hermes_profile is not None:
                raw_fallback.append(hermes_profile / "plugins")
        if project_dirs:
            raw_fallback.extend(Path(d) for d in project_dirs)
        fallback_roots = [Path(os.path.realpath(_canonicalize_root_path(p))) for p in raw_fallback]
    empty_info: dict = {
        "precedence_model": precedence,
        "identity": {
            "process_euid": 0,
            "hermes_user": hermes_user,
            "privilege_dropped": False,
            "status": "unverified",
        },
        "scan_dirs": [],
        "discovered": [],
        "duplicates": [],
        "stray_root_bridge_copies": [],
    }
    try:
        pw_name, uid, gid, home_dir, extra_groups = _resolve_hermes_identity(hermes_user)
    except RuntimeError as exc:
        add_error(errors, "PREFLIGHT-HERMES-IDENTITY-UNVERIFIED", "plugins", str(exc))
        return empty_info, [], fallback_roots

    try:
        source_text = Path(__file__).read_text(encoding="utf-8")
    except OSError:
        add_error(
            errors,
            "PREFLIGHT-HERMES-IDENTITY-UNVERIFIED",
            "plugins",
            f"Cannot read preflight source to drop privileges to Hermes account '{pw_name}'.",
        )
        return empty_info, [], fallback_roots

    worker_payload: dict = {
        "hermes_root": _canonicalize_root_path(hermes_root),
        "mode": mode,
        "precedence": precedence,
        "bundle_plugin_name": bundle_plugin_name,
        "use_resolve": bool(use_resolve_in_worker and hermes_profile is not None),
    }
    if worker_payload["use_resolve"]:
        worker_payload["hermes_profile"] = _canonicalize_root_path(hermes_profile)  # type: ignore[arg-type]
        worker_payload["explicit_dirs"] = [_canonicalize_root_path(d) for d in explicit_dirs] if explicit_dirs else None
        worker_payload["project_dirs"] = [_canonicalize_root_path(d) for d in project_dirs] if project_dirs else None
    else:
        worker_payload["scan_specs"] = [
            [_canonicalize_root_path(p), bool(req), str(src)] for p, req, src in (_normalize_scan_spec(s) for s in scan_specs)
        ]

    child_env = {
        "PATH": "/usr/bin:/bin",
        "HOME": home_dir,
        "LANG": "C.UTF-8",
    }
    try:
        proc = subprocess.run(
            [sys.executable, "-I", "-c", _WORKER_BOOTSTRAP, json.dumps(worker_payload)],
            input=source_text,
            text=True,
            capture_output=True,
            cwd="/",
            env=child_env,
            user=uid,
            group=gid,
            extra_groups=extra_groups,
            timeout=WORKER_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        add_error(
            errors,
            "PREFLIGHT-HERMES-IDENTITY-UNVERIFIED",
            "plugins",
            f"Dropped-privilege plugin check under Hermes account '{pw_name}' (uid={uid}): worker did not finish within {WORKER_TIMEOUT_SECONDS}s.",
        )
        return empty_info, [], fallback_roots
    except UnicodeDecodeError:
        add_error(
            errors,
            "PREFLIGHT-HERMES-IDENTITY-UNVERIFIED",
            "plugins",
            f"Dropped-privilege plugin check under Hermes account '{pw_name}' (uid={uid}) returned non-UTF-8 output.",
        )
        return empty_info, [], fallback_roots
    except (OSError, ValueError):
        add_error(
            errors,
            "PREFLIGHT-HERMES-IDENTITY-UNVERIFIED",
            "plugins",
            f"Failed to drop privileges to Hermes account '{pw_name}' (uid={uid}) for plugin checks.",
        )
        return empty_info, [], fallback_roots

    if proc.returncode != 0 or not proc.stdout.strip():
        add_error(
            errors,
            "PREFLIGHT-HERMES-IDENTITY-UNVERIFIED",
            "plugins",
            f"Dropped-privilege plugin check under Hermes account '{pw_name}' (uid={uid}) failed (exit {proc.returncode}).",
        )
        return empty_info, [], fallback_roots

    try:
        data = json.loads(proc.stdout)
        if worker_payload["use_resolve"]:
            expected_specs_check = None
            resolve_ctx_check: dict | None = {
                "mode": mode,
                "hermes_root": worker_payload["hermes_root"],
                "hermes_profile": worker_payload["hermes_profile"],
                "explicit_dirs": worker_payload["explicit_dirs"],
                "project_dirs": worker_payload["project_dirs"],
            }
        else:
            expected_specs_check = [
                (str(p), req, src)
                for p, req, src in (_normalize_scan_spec((p, req, src)) for p, req, src in worker_payload["scan_specs"])
            ]
            resolve_ctx_check = None
        plugin_info, verified_ident, w_errors, w_warnings, artifacts_in_scan, canonical_roots = _validate_worker_output(
            data,
            expected_uid=uid,
            expected_gid=gid,
            expected_groups=extra_groups,
            expected_precedence=precedence,
            expected_scan_specs=expected_specs_check,
            resolve_context=resolve_ctx_check,
        )
    except (ValueError, RecursionError):
        add_error(
            errors,
            "PREFLIGHT-HERMES-IDENTITY-UNVERIFIED",
            "plugins",
            f"Dropped-privilege plugin check under Hermes account '{pw_name}' returned malformed JSON or unverified identity.",
        )
        return empty_info, [], fallback_roots

    plugin_info["identity"] = {
        "process_euid": 0,
        "hermes_user": pw_name,
        "privilege_dropped": True,
        "worker_uid": uid,
        "worker_gid": gid,
        "worker_resuid": verified_ident["resuid"],
        "worker_resgid": verified_ident["resgid"],
        "worker_groups": verified_ident["groups"],
    }
    errors.extend(w_errors)
    warnings.extend(w_warnings)
    if plugin_info["duplicates"] and not any(e["code"] == "PREFLIGHT-PLUGIN-DUPLICATE" for e in w_errors):
        dup_keys = ", ".join(d["key"] for d in plugin_info["duplicates"])
        add_error(
            errors,
            "PREFLIGHT-PLUGIN-DUPLICATE",
            "plugins",
            f"Duplicate plugin(s) reported by worker without corresponding error: {dup_keys}.",
        )
    if plugin_info["stray_root_bridge_copies"]:
        stray_code = "PREFLIGHT-PLUGIN-ALREADY-EXISTS" if mode == "install" else "PREFLIGHT-BRIDGE-NONCANONICAL"
        if not any(e["code"] == stray_code for e in w_errors):
            add_error(
                errors,
                stray_code,
                "plugins",
                f"Stray bridge copy reported by worker without corresponding error ({len(plugin_info['stray_root_bridge_copies'])} copy/copies).",
            )
    return plugin_info, artifacts_in_scan, canonical_roots or fallback_roots


def _check_backup_dirs(
    *,
    mode: str,
    backup_dirs: list[Path],
    hermes_root: Path,
    canonical_scan_roots: list[Path],
    artifacts_in_scan: list[dict],
    errors: list[dict],
    warnings: list[dict],
) -> dict:
    """Check (e): backup directories strictly outside scan roots + no backup artifacts in scan dirs."""
    backup_info: dict = {
        "backup_dirs": [],
        "artifacts_in_scan_dirs": artifacts_in_scan,
    }
    for art in artifacts_in_scan:
        add_error(
            errors,
            "PREFLIGHT-BACKUP-ARTIFACT-IN-SCAN-DIR",
            "backups",
            f"Backup-like entry inside Hermes plugin scan dir: {art['path']}",
        )

    if not backup_dirs:
        if mode == "upgrade":
            add_error(errors, "PREFLIGHT-BACKUP-DIR-MISSING", "backups", "--backup-dir (or LIBETECH_BACKUP_DIR) is required in upgrade mode.")
    else:
        hermes_real = Path(os.path.realpath(hermes_root))
        for bdir in backup_dirs:
            b_real = Path(os.path.realpath(bdir))
            entry = {"path": str(bdir), "realpath": str(b_real), "status": "ok"}
            for s_real in canonical_scan_roots:
                if b_real == s_real or b_real.is_relative_to(s_real):
                    entry["status"] = "fail"
                    add_error(
                        errors,
                        "PREFLIGHT-BACKUP-INSIDE-SCAN-DIR",
                        "backups",
                        f"Backup directory {bdir} resolves inside Hermes plugin scan directory {s_real}.",
                    )
                    break
                if s_real.is_relative_to(b_real):
                    entry["status"] = "fail"
                    add_error(
                        errors,
                        "PREFLIGHT-BACKUP-CONTAINS-SCAN-DIR",
                        "backups",
                        f"Backup directory {bdir} encloses Hermes plugin scan directory {s_real}.",
                    )
                    break
            if entry["status"] == "ok" and (b_real == hermes_real or b_real.is_relative_to(hermes_real)):
                warnings.append({
                    "code": "PREFLIGHT-BACKUP-INSIDE-HERMES-HOME",
                    "check": "backups",
                    "message": f"Backup directory {bdir} is inside Hermes home {hermes_real}; prefer a directory outside Hermes home.",
                })
            backup_info["backup_dirs"].append(entry)

    return backup_info


def check_plugins_and_backups(
    scan_specs: list[tuple],
    *,
    mode: str,
    precedence: str,
    bundle_plugin_name: str | None,
    backup_dirs: list[Path],
    hermes_root: Path,
    errors: list[dict],
    warnings: list[dict],
    hermes_user: str | None = DEFAULT_HERMES_USER,
    explicit_dirs: list[str] | None = None,
    project_dirs: list[str] | None = None,
    hermes_profile: Path | None = None,
    use_resolve_in_worker: bool = False,
) -> tuple[dict, dict]:
    """Checks (a) duplicate Hermes plugins (under Hermes's non-root identity when euid==0) and (e) backup dir outside scan paths."""
    if os.geteuid() == 0:
        plugin_info, artifacts_in_scan, canonical_scan_roots = _run_plugins_dropped_to_hermes(
            scan_specs,
            mode=mode,
            precedence=precedence,
            bundle_plugin_name=bundle_plugin_name,
            hermes_root=hermes_root,
            hermes_user=hermes_user,
            explicit_dirs=explicit_dirs,
            project_dirs=project_dirs,
            hermes_profile=hermes_profile,
            use_resolve_in_worker=use_resolve_in_worker,
            errors=errors,
            warnings=warnings,
        )
    else:
        plugin_info, artifacts_in_scan, canonical_scan_roots = _check_plugins_local(
            scan_specs,
            mode=mode,
            precedence=precedence,
            bundle_plugin_name=bundle_plugin_name,
            hermes_root=hermes_root,
            errors=errors,
            warnings=warnings,
        )
        plugin_info["identity"] = {
            "process_euid": os.geteuid(),
            "hermes_user": hermes_user,
            "privilege_dropped": False,
        }

    backup_info = _check_backup_dirs(
        mode=mode,
        backup_dirs=backup_dirs,
        hermes_root=hermes_root,
        canonical_scan_roots=canonical_scan_roots,
        artifacts_in_scan=artifacts_in_scan,
        errors=errors,
        warnings=warnings,
    )
    return plugin_info, backup_info


def _find_manifests_in_dir(plugin_dir: Path, errors: list[dict]) -> list[Path] | None:
    """Return manifest files in `plugin_dir`, or None if `plugin_dir` cannot be listed or accessed."""
    try:
        os.listdir(plugin_dir)
    except OSError:
        add_error(errors, "PREFLIGHT-SCAN-DIR-UNREADABLE", "plugins", f"Cannot list directory inside plugin scan path: {plugin_dir}")
        return None
    found: list[Path] = []
    for fname in MANIFEST_FILENAMES:
        candidate = plugin_dir / fname
        try:
            st = os.stat(candidate)
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError as exc:
            if exc.errno in (errno.EACCES, errno.EPERM):
                add_error(errors, "PREFLIGHT-SCAN-DIR-UNREADABLE", "plugins", f"Cannot access directory inside plugin scan path: {plugin_dir}")
                return None
            continue
        if stat.S_ISREG(st.st_mode):
            found.append(candidate)
    return found


def _parse_manifest_file(manifest_path: Path) -> tuple[dict[str, str | None], list[str], bool]:
    try:
        text = manifest_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}, ["unreadable manifest file"], True
    if manifest_path.name == "plugin.json":
        try:
            raw = json.loads(text)
        except (ValueError, RecursionError):
            return {}, ["invalid JSON in plugin.json"], False
        if not isinstance(raw, dict):
            return {}, ["plugin.json must be a JSON object"], False
        name = raw.get("name")
        if not isinstance(name, str) or not name.strip():
            return {}, ["missing or non-string 'name' in plugin.json"], False
        ver_raw = raw.get("version")
        if ver_raw is None:
            ver: str | None = None
        elif isinstance(ver_raw, str):
            ver = ver_raw.strip() or None
        elif isinstance(ver_raw, (int, float)) and not isinstance(ver_raw, bool):
            ver = str(ver_raw)
        else:
            return {}, ["invalid 'version' type in plugin.json"], False
        return {"name": name.strip(), "version": ver}, [], False
    scalars, problems = parse_simple_yaml_scalars(text)
    raw_name = scalars.get("name")
    return {"name": raw_name.strip() if isinstance(raw_name, str) and raw_name.strip() else None, "version": scalars.get("version")}, problems, False


def _walk_plugin_scan_dir(
    *,
    scan_root: Path,
    source: str,
    current: Path,
    depth: int,
    prefix: str,
    bundle_plugin_name: str | None,
    ancestors: frozenset[tuple[int, int]],
    discovered: list[dict],
    artifacts: list[dict],
    errors: list[dict],
    warnings: list[dict],
) -> None:
    """Walk at most 2 levels (<root>/<name> or <root>/<group>/<name>), never descending into manifested plugins."""
    if depth >= MAX_PLUGIN_SCAN_DEPTH:
        return

    try:
        children = sorted(current.iterdir(), key=lambda p: p.name)
    except OSError:
        add_error(errors, "PREFLIGHT-SCAN-DIR-UNREADABLE", "plugins", f"Cannot list directory inside plugin scan path: {current}")
        return

    for child in children:
        name = child.name
        if is_skipped_plugin_dir(name):
            continue
        try:
            lst = os.lstat(child)
            is_symlink = stat.S_ISLNK(lst.st_mode)
            st = os.stat(child) if is_symlink else lst
        except OSError as exc:
            if BACKUP_ARTIFACT_RE.search(name):
                artifacts.append({"path": str(child), "scan_dir": str(scan_root), "name": name})
            if exc.errno in (errno.EACCES, errno.EPERM):
                add_error(errors, "PREFLIGHT-SCAN-DIR-UNREADABLE", "plugins", f"Cannot access directory inside plugin scan path: {child}")
            else:
                warnings.append({
                    "code": "PREFLIGHT-BROKEN-SYMLINK",
                    "check": "plugins",
                    "message": f"Unreadable entry or broken symlink in plugin scan dir: {child}",
                })
            continue

        is_dir = stat.S_ISDIR(st.st_mode)
        if is_dir or is_symlink:
            if BACKUP_ARTIFACT_RE.search(name):
                artifacts.append({"path": str(child), "scan_dir": str(scan_root), "name": name})
        elif BACKUP_FILE_EXT_RE.search(name):
            artifacts.append({"path": str(child), "scan_dir": str(scan_root), "name": name})

        if not is_dir:
            continue

        node_id = (st.st_dev, st.st_ino)
        if node_id in ancestors:
            warnings.append({
                "code": "PREFLIGHT-SYMLINK-CYCLE",
                "check": "plugins",
                "message": f"Skipped cyclic symlink inside plugin scan dir: {child}",
            })
            continue

        manifests = _find_manifests_in_dir(child, errors)
        if manifests is None:
            # Directory could not be accessed; error already recorded.
            continue
        if manifests:
            _record_plugin_manifest(
                scan_root=scan_root,
                source=source,
                plugin_dir=child,
                manifests=manifests,
                prefix=prefix,
                depth=depth + 1,
                is_symlink=is_symlink,
                bundle_plugin_name=bundle_plugin_name,
                discovered=discovered,
                errors=errors,
                warnings=warnings,
            )
            # Hermes does not descend into directories that already contain a manifest.
            continue

        if depth + 1 < MAX_PLUGIN_SCAN_DEPTH:
            _walk_plugin_scan_dir(
                scan_root=scan_root,
                source=source,
                current=child,
                depth=depth + 1,
                prefix=name,
                bundle_plugin_name=bundle_plugin_name,
                ancestors=ancestors | {node_id},
                discovered=discovered,
                artifacts=artifacts,
                errors=errors,
                warnings=warnings,
            )


def _record_plugin_manifest(
    *,
    scan_root: Path,
    source: str,
    plugin_dir: Path,
    manifests: list[Path],
    prefix: str,
    depth: int,
    is_symlink: bool,
    bundle_plugin_name: str | None,
    discovered: list[dict],
    errors: list[dict],
    warnings: list[dict],
) -> None:
    manifest_names = {m.name for m in manifests}
    if "plugin.yaml" in manifest_names and "plugin.yml" in manifest_names:
        add_error(
            errors,
            "PREFLIGHT-PLUGIN-MANIFEST-AMBIGUOUS",
            "plugins",
            f"Plugin directory {plugin_dir} contains both plugin.yaml and plugin.yml.",
        )

    primary = manifests[0]
    parsed, problems, unreadable = _parse_manifest_file(primary)
    if unreadable:
        add_error(errors, "PREFLIGHT-MANIFEST-UNREADABLE", "plugins", f"Cannot read plugin manifest: {primary}")
        return
    plugin_name = (parsed.get("name") or "").strip()
    if problems or not plugin_name:
        detail = "; ".join(problems) if problems else "missing top-level 'name'"
        add_error(errors, "PREFLIGHT-PLUGIN-MANIFEST-INVALID", "plugins", f"Invalid plugin manifest {primary}: {detail}")
        return

    manifest_ver = parsed.get("version")
    for extra in manifests[1:]:
        extra_parsed, extra_probs, extra_unreadable = _parse_manifest_file(extra)
        if extra_unreadable:
            add_error(errors, "PREFLIGHT-MANIFEST-UNREADABLE", "plugins", f"Cannot read plugin manifest: {extra}")
        elif extra_probs:
            add_error(errors, "PREFLIGHT-PLUGIN-MANIFEST-INVALID", "plugins", f"Invalid secondary plugin manifest {extra}: {'; '.join(extra_probs)}")
        elif extra_parsed.get("name") != plugin_name or (extra_parsed.get("version") and manifest_ver and extra_parsed.get("version") != manifest_ver):
            add_error(
                errors,
                "PREFLIGHT-PLUGIN-MANIFEST-AMBIGUOUS",
                "plugins",
                f"Conflicting manifests in {plugin_dir}: {primary.name} vs {extra.name}.",
            )

    if bundle_plugin_name and plugin_name == bundle_plugin_name:
        if not manifest_ver or not BRIDGE_VERSION_RE.fullmatch(manifest_ver):
            add_error(
                errors,
                "PREFLIGHT-PLUGIN-MANIFEST-INVALID",
                "plugins",
                f"Bridge plugin '{plugin_name}' at {plugin_dir} must declare a plain non-empty version.",
            )

    init_path = plugin_dir / "__init__.py"
    code_ver: str | None = None
    sha_init: str | None = None
    init_is_regular = False
    try:
        init_st = os.stat(init_path)
        if stat.S_ISREG(init_st.st_mode):
            init_is_regular = True
        elif stat.S_ISDIR(init_st.st_mode):
            warnings.append({
                "code": "PREFLIGHT-BROKEN-SYMLINK",
                "check": "plugins",
                "message": f"Plugin __init__.py is a directory, not a regular file: {init_path}",
            })
    except (FileNotFoundError, NotADirectoryError):
        if os.path.lexists(init_path):
            warnings.append({
                "code": "PREFLIGHT-BROKEN-SYMLINK",
                "check": "plugins",
                "message": f"Unreadable entry or broken symlink for plugin __init__.py: {init_path}",
            })
        init_is_regular = False
    except OSError as exc:
        if exc.errno in (errno.EACCES, errno.EPERM):
            add_error(errors, "PREFLIGHT-PLUGIN-FILE-UNREADABLE", "plugins", f"Cannot read plugin file: {init_path}")
        else:
            warnings.append({
                "code": "PREFLIGHT-BROKEN-SYMLINK",
                "check": "plugins",
                "message": f"Unreadable entry or broken symlink for plugin __init__.py: {init_path}",
            })
        init_is_regular = False
    if init_is_regular:
        try:
            init_text = init_path.read_text(encoding="utf-8", errors="replace")
            sha_init = sha256_file(init_path)
        except OSError:
            add_error(errors, "PREFLIGHT-PLUGIN-FILE-UNREADABLE", "plugins", f"Cannot read plugin file: {init_path}")
        else:
            for line in init_text.splitlines():
                m = PLUGIN_INIT_VERSION_RE.match(line.strip())
                if m:
                    code_ver = m.group(2)
                    break

    if manifest_ver and code_ver and manifest_ver != code_ver:
        msg = f"Plugin '{plugin_name}' at {plugin_dir}: {primary.name} version ({manifest_ver}) disagrees with __init__.py VERSION ({code_ver})."
        if bundle_plugin_name is None or plugin_name == bundle_plugin_name:
            add_error(errors, "PREFLIGHT-PLUGIN-VERSION-MISMATCH", "plugins", msg)
        else:
            warnings.append({"code": "PREFLIGHT-PLUGIN-VERSION-MISMATCH", "check": "plugins", "message": msg})

    try:
        sha_manifest: str | None = sha256_file(primary)
    except OSError:
        add_error(errors, "PREFLIGHT-MANIFEST-UNREADABLE", "plugins", f"Cannot read plugin manifest: {primary}")
        return

    # Hermes manifest key rule: f"{prefix}/{dir}" for grouped depth-2 plugins, else manifest name.
    hermes_key = f"{prefix}/{plugin_dir.name}" if prefix else plugin_name

    discovered.append({
        "key": hermes_key,
        "name": plugin_name,
        "prefix": prefix or None,
        "manifest_file": primary.name,
        "version": manifest_ver,
        "code_version": code_ver,
        "path": str(plugin_dir),
        "realpath": os.path.realpath(plugin_dir),
        "is_symlink": is_symlink,
        "scan_dir": str(scan_root),
        "source": source,
        "depth": depth,
        "sha256_manifest": sha_manifest,
        "sha256_init": sha_init,
    })


def _parse_db_url_to_env(url: str) -> dict[str, str]:
    parsed = urlsplit(url)
    if parsed.scheme not in ("postgres", "postgresql"):
        raise ValueError("unsupported database URL scheme")
    env: dict[str, str] = {}
    if parsed.hostname:
        env["PGHOST"] = unquote(parsed.hostname)
    if parsed.port:
        env["PGPORT"] = str(parsed.port)
    if parsed.username is not None:
        env["PGUSER"] = unquote(parsed.username)
    if parsed.password is not None:
        env["PGPASSWORD"] = unquote(parsed.password)
    if parsed.path and parsed.path != "/":
        env["PGDATABASE"] = unquote(parsed.path.lstrip("/"))
    qs = parse_qs(parsed.query)
    if "host" in qs and qs["host"]:
        env["PGHOST"] = qs["host"][0]
    if "port" in qs and qs["port"]:
        qport = qs["port"][0].strip()
        if not re.fullmatch(r"\d+", qport) or not (1 <= int(qport) <= 65535):
            raise ValueError("invalid port query parameter")
        env["PGPORT"] = qport
    if "user" in qs and qs["user"]:
        env["PGUSER"] = qs["user"][0]
    if "password" in qs and qs["password"]:
        env["PGPASSWORD"] = qs["password"][0]
    if "dbname" in qs and qs["dbname"]:
        env["PGDATABASE"] = qs["dbname"][0]
    if "sslmode" in qs and qs["sslmode"]:
        env["PGSSLMODE"] = qs["sslmode"][0]
    return env


def _resolve_psql(explicit_bin: str | None) -> tuple[str | None, str | None]:
    if explicit_bin:
        p = Path(explicit_bin)
        if p.is_file() and os.access(p, os.X_OK):
            return str(p), None
        return None, None
    found = shutil.which("psql")
    if found:
        return found, None
    if DEFAULT_USER_PSQL.is_file() and os.access(DEFAULT_USER_PSQL, os.X_OK):
        return str(DEFAULT_USER_PSQL), str(DEFAULT_USER_PGLIB)
    return None, None


def _run_psql_readonly(psql_bin: str, pgenv: dict[str, str], sql: str) -> tuple[int, str]:
    cmd = [
        psql_bin,
        "-X",
        "-q",
        "-At",
        "-v",
        "ON_ERROR_STOP=1",
        "-v",
        "VERBOSITY=terse",
        "-v",
        "SHOW_CONTEXT=never",
        "-f",
        "-",
    ]
    res = subprocess.run(cmd, input=sql, text=True, capture_output=True, env=pgenv, timeout=20, check=False)
    return res.returncode, res.stdout


def check_migration_ledger(
    bundle: Path,
    *,
    mode: str,
    psql_bin_arg: str | None,
    db_url_env: str,
    pg_host: str | None,
    pg_port: str | None,
    pg_user: str | None,
    pg_db: str | None,
    expected_schema_max: str | None,
    require_current: bool,
    skip_db_check: bool,
    errors: list[dict],
) -> dict:
    """Check (c): bundle migration files/rollbacks and PostgreSQL schema_migrations ledger."""
    info: dict = {
        "bundle_versions": [],
        "missing_rollbacks": [],
        "bundle_gaps": [],
        "bundle_duplicates": [],
        "db_status": "not-checked",
        "applied": None,
        "pending": None,
        "unknown_applied": None,
        "gaps": None,
    }

    mig_dir = bundle / "migrations"
    rb_dir = mig_dir / "rollback"
    if not mig_dir.is_dir():
        add_error(errors, "PREFLIGHT-MIGRATION-EMPTY", "migration_ledger", "Bundle is missing migrations/ directory.")
        return info

    mig_files = sorted(f.name for f in mig_dir.iterdir() if f.is_file() and MIGRATION_FILE_RE.match(f.name))
    if not mig_files:
        add_error(errors, "PREFLIGHT-MIGRATION-EMPTY", "migration_ledger", "No numbered migration SQL files found in bundle.")
        return info

    seen_versions: dict[str, list[str]] = {}
    seen_nums: dict[int, list[str]] = {}
    for fname in mig_files:
        ver = MIGRATION_FILE_RE.match(fname).group(1)  # type: ignore[union-attr]
        seen_versions.setdefault(ver, []).append(fname)
        seen_nums.setdefault(int(ver), []).append(fname)

    dup_nums = {n: fs for n, fs in seen_nums.items() if len(fs) > 1}
    if dup_nums:
        info["bundle_duplicates"] = [f"{n:03d}" for n in sorted(dup_nums.keys())]
        add_error(
            errors,
            "PREFLIGHT-MIGRATION-DUPLICATE",
            "migration_ledger",
            f"Duplicate migration version number(s) in bundle: {', '.join(info['bundle_duplicates'])}",
        )

    bundle_versions = sorted(seen_versions.keys(), key=lambda v: (int(v), v))
    info["bundle_versions"] = bundle_versions

    # Check contiguous numbering from 1..max (e.g., 001..032), including missing 001.
    nums = sorted(seen_nums.keys())
    if nums:
        width = max(3, len(bundle_versions[0]))
        bundle_gaps = [str(i).zfill(width) for i in range(1, nums[-1] + 1) if i not in seen_nums]
        if bundle_gaps:
            info["bundle_gaps"] = bundle_gaps
            add_error(
                errors,
                "PREFLIGHT-MIGRATION-GAP",
                "migration_ledger",
                f"Gap(s) in bundle migration numbering: {', '.join(bundle_gaps)}",
            )

    # Also verify bundle migrations match BUNDLE-MANIFEST.json even if --skip-bundle-file-hashes was used.
    manifest_path = bundle / "deploy/BUNDLE-MANIFEST.json"
    if manifest_path.is_file() and not manifest_path.is_symlink():
        try:
            manifest_files = json.loads(manifest_path.read_text(encoding="utf-8")).get("files", {})
            if isinstance(manifest_files, dict):
                listed = {n for n in manifest_files if re.fullmatch(r"migrations/\d+[^/]*\.sql", n)}
                present = {"migrations/" + f for f in mig_files}
                if listed != present:
                    add_error(
                        errors,
                        "PREFLIGHT-MIGRATION-MANIFEST-MISMATCH",
                        "migration_ledger",
                        "Bundle migrations/ files do not match BUNDLE-MANIFEST.json.",
                    )
        except (OSError, ValueError):
            pass

    # Check rollback files required from migration 013 onward (OQ-20 / AGENTS.md).
    missing_rb: list[str] = []
    for fname in mig_files:
        ver_num = int(MIGRATION_FILE_RE.match(fname).group(1))  # type: ignore[union-attr]
        if ver_num >= 13 and not (rb_dir / fname).is_file():
            missing_rb.append(fname)
    if missing_rb:
        info["missing_rollbacks"] = missing_rb
        add_error(
            errors,
            "PREFLIGHT-MIGRATION-MISSING-ROLLBACK",
            "migration_ledger",
            f"Missing rollback file(s) under migrations/rollback/: {', '.join(missing_rb)}",
        )

    # Decide whether to query live PostgreSQL ledger.
    db_url = os.environ.get(db_url_env)
    if not db_url and db_url_env == "PREFLIGHT_DATABASE_URL":
        db_url = os.environ.get("MIGRATION_DATABASE_URL")
    has_pg_flags = any(x is not None for x in (pg_host, pg_port, pg_user, pg_db))
    has_pg_env = bool(os.environ.get("PGDATABASE"))

    if skip_db_check:
        info["db_status"] = "skipped"
        return info

    if mode == "install" and not (db_url or has_pg_flags or has_pg_env):
        info["db_status"] = "not-applicable-initial-install"
        return info

    if not (db_url or has_pg_flags or has_pg_env):
        info["db_status"] = "missing-config"
        add_error(
            errors,
            "PREFLIGHT-LEDGER-DB-REQUIRED",
            "migration_ledger",
            f"Database connection is required for ledger check (set {db_url_env} or PG* flags, or pass --skip-db-check).",
        )
        return info

    psql_bin, extra_ld = _resolve_psql(psql_bin_arg)
    if not psql_bin:
        info["db_status"] = "psql-missing"
        add_error(errors, "PREFLIGHT-LEDGER-PSQL-MISSING", "migration_ledger", "psql executable not found for migration ledger check.")
        return info

    pgenv: dict[str, str] = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": os.environ.get("HOME", "/tmp"),
        "LANG": os.environ.get("LANG", "C.UTF-8"),
        "PGCONNECT_TIMEOUT": "10",
    }
    for key in ("PGHOST", "PGPORT", "PGUSER", "PGPASSWORD", "PGDATABASE", "PGSSLMODE", "LD_LIBRARY_PATH"):
        if key in os.environ:
            pgenv[key] = os.environ[key]
    if extra_ld:
        pgenv["LD_LIBRARY_PATH"] = extra_ld + (":" + pgenv["LD_LIBRARY_PATH"] if pgenv.get("LD_LIBRARY_PATH") else "")

    if db_url:
        try:
            pgenv.update(_parse_db_url_to_env(db_url))
        except ValueError:
            info["db_status"] = "invalid-url"
            add_error(errors, "PREFLIGHT-LEDGER-DB-ERROR", "migration_ledger", "Invalid database connection URL format.")
            return info

    if pg_host:
        pgenv["PGHOST"] = pg_host
    if pg_port:
        pgenv["PGPORT"] = pg_port
    if pg_user:
        pgenv["PGUSER"] = pg_user
    if pg_db:
        pgenv["PGDATABASE"] = pg_db

    # Defense-in-depth read-only enforcement.
    existing_opts = os.environ.get("PGOPTIONS", "").strip()
    pgenv["PGOPTIONS"] = (existing_opts + " -c default_transaction_read_only=on").strip()

    try:
        rc1, out1 = _run_psql_readonly(
            psql_bin,
            pgenv,
            "BEGIN READ ONLY;\nSELECT to_regclass('public.schema_migrations') IS NOT NULL;\nCOMMIT;\n",
        )
    except (OSError, subprocess.TimeoutExpired):
        info["db_status"] = "error"
        add_error(errors, "PREFLIGHT-LEDGER-DB-ERROR", "migration_ledger", "Failed to execute psql for migration ledger check.")
        return info

    if rc1 != 0:
        info["db_status"] = "error"
        add_error(errors, "PREFLIGHT-LEDGER-DB-ERROR", "migration_ledger", f"psql failed while checking schema_migrations (exit {rc1}).")
        return info

    table_flag = out1.strip().splitlines()[-1].strip() if out1.strip() else ""
    if table_flag != "t":
        info["db_status"] = "missing-table"
        add_error(errors, "PREFLIGHT-LEDGER-TABLE-MISSING", "migration_ledger", "public.schema_migrations table does not exist in target database.")
        return info

    try:
        rc2, out2 = _run_psql_readonly(
            psql_bin,
            pgenv,
            "BEGIN READ ONLY;\nSELECT version FROM public.schema_migrations ORDER BY version;\nCOMMIT;\n",
        )
    except (OSError, subprocess.TimeoutExpired):
        info["db_status"] = "error"
        add_error(errors, "PREFLIGHT-LEDGER-DB-ERROR", "migration_ledger", "Failed to read applied versions from schema_migrations.")
        return info

    if rc2 != 0:
        info["db_status"] = "error"
        add_error(errors, "PREFLIGHT-LEDGER-DB-ERROR", "migration_ledger", f"psql failed while reading schema_migrations (exit {rc2}).")
        return info

    applied = [line.strip() for line in out2.splitlines() if line.strip()]
    if any(not re.fullmatch(r"\d+", v) for v in applied):
        info["db_status"] = "error"
        add_error(errors, "PREFLIGHT-LEDGER-DB-ERROR", "migration_ledger", "Unexpected non-numeric version row in schema_migrations.")
        return info

    applied = sorted(set(applied), key=lambda v: (int(v), v))
    applied_set = set(applied)
    bundle_set = set(bundle_versions)

    unknown_applied = [v for v in applied if v not in bundle_set]
    pending = [v for v in bundle_versions if v not in applied_set]

    # Gaps: any bundle version earlier than the highest applied bundle version that is missing from applied.
    applied_bundle_indices = [i for i, v in enumerate(bundle_versions) if v in applied_set]
    gaps: list[str] = []
    if applied_bundle_indices:
        max_idx = max(applied_bundle_indices)
        gaps = [v for v in bundle_versions[: max_idx + 1] if v not in applied_set]

    info["db_status"] = "checked"
    info["applied"] = applied
    info["pending"] = pending
    info["unknown_applied"] = unknown_applied
    info["gaps"] = gaps

    if unknown_applied:
        add_error(
            errors,
            "PREFLIGHT-LEDGER-UNKNOWN-APPLIED",
            "migration_ledger",
            f"Database has migration(s) unknown to this bundle: {', '.join(unknown_applied)}",
        )
    if gaps:
        add_error(
            errors,
            "PREFLIGHT-LEDGER-GAP",
            "migration_ledger",
            f"Database schema_migrations has missing gap version(s): {', '.join(gaps)}",
        )
    if expected_schema_max is not None:
        actual_max = applied[-1] if applied else None
        if actual_max != expected_schema_max:
            add_error(
                errors,
                "PREFLIGHT-LEDGER-UNEXPECTED-STATE",
                "migration_ledger",
                f"Expected highest applied migration {expected_schema_max}, observed {actual_max}.",
            )
    if require_current and pending:
        add_error(
            errors,
            "PREFLIGHT-LEDGER-PENDING",
            "migration_ledger",
            f"Pending migration(s) not yet applied: {', '.join(pending)}",
        )

    return info


def _systemd_dropin_dirs(unit_path: Path) -> list[Path]:
    """Return applicable systemd drop-in directories from least-specific to most-specific (systemd.unit(5))."""
    parent = unit_path.parent
    name = unit_path.name
    dirs: list[Path] = []
    if name.endswith(".service"):
        dirs.append(parent / "service.d")
        stem = name[: -len(".service")]
        parts = stem.split("-")
        for i in range(1, len(parts)):
            prefix = "-".join(parts[:i]) + "-"
            dirs.append(parent / f"{prefix}.service.d")
        if "@" in stem and not stem.endswith("@"):
            dirs.append(parent / f"{stem.split('@', 1)[0]}@.service.d")
    dirs.append(Path(str(unit_path) + ".d"))
    return dirs


def _parse_systemd_service(unit_path: Path) -> dict:
    """Parse [Service] User=/Group= including type, prefix, and unit .d/*.conf drop-ins. Fails closed on unreadable files."""
    try:
        unit_lst = os.lstat(unit_path)
    except OSError:
        return {"masked": False, "unreadable": True, "declared_user": None, "declared_group": None, "user_directive_seen": False, "group_directive_seen": False, "dropins": []}
    if stat.S_ISLNK(unit_lst.st_mode) and os.path.realpath(unit_path) == "/dev/null":
        return {"masked": True, "unreadable": False, "declared_user": None, "declared_group": None, "user_directive_seen": False, "group_directive_seen": False, "dropins": []}

    conf_by_name: dict[str, Path] = {}
    for dropin_dir in _systemd_dropin_dirs(unit_path):
        if not os.path.lexists(dropin_dir):
            continue
        try:
            dropin_st = os.stat(dropin_dir)
        except OSError:
            return {"masked": False, "unreadable": True, "declared_user": None, "declared_group": None, "user_directive_seen": False, "group_directive_seen": False, "dropins": []}
        if not stat.S_ISDIR(dropin_st.st_mode):
            return {"masked": False, "unreadable": True, "declared_user": None, "declared_group": None, "user_directive_seen": False, "group_directive_seen": False, "dropins": []}
        try:
            entries = sorted(os.listdir(dropin_dir))
        except OSError:
            return {"masked": False, "unreadable": True, "declared_user": None, "declared_group": None, "user_directive_seen": False, "group_directive_seen": False, "dropins": []}
        for fname in entries:
            if fname.endswith(".conf"):
                conf_by_name[fname] = dropin_dir / fname

    dropin_names = sorted(conf_by_name.keys())
    files = [unit_path] + [conf_by_name[k] for k in dropin_names]

    declared_user: str | None = None
    declared_group: str | None = None
    user_seen = False
    group_seen = False

    for fpath in files:
        section = ""
        try:
            text = fpath.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return {"masked": False, "unreadable": True, "declared_user": None, "declared_group": None, "user_directive_seen": False, "group_directive_seen": False, "dropins": dropin_names}
        for raw in text.splitlines():
            line = raw.strip()
            if not line or line.startswith(("#", ";")):
                continue
            if line.startswith("[") and line.endswith("]"):
                section = line[1:-1].strip()
                continue
            if section != "Service" or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip()
            if key == "User":
                user_seen = True
                declared_user = val if val else None
            elif key == "Group":
                group_seen = True
                declared_group = val if val else None

    return {
        "masked": False,
        "unreadable": False,
        "declared_user": declared_user,
        "declared_group": declared_group,
        "user_directive_seen": user_seen,
        "group_directive_seen": group_seen,
        "dropins": dropin_names,
    }


def _list_unit_dir(unit_dir: Path, *, explicit: bool, scope: str, errors: list[dict]) -> list[Path]:
    """List libetech-*.service files fail-closed: unreadable or explicitly missing directories raise errors."""
    try:
        os.lstat(unit_dir)
    except OSError as exc:
        if exc.errno in (errno.ENOENT, errno.ENOTDIR):
            if explicit:
                add_error(errors, "PREFLIGHT-UNIT-DIR-MISSING", "units", f"Explicit {scope} unit directory does not exist: {unit_dir}")
            return []
        add_error(errors, "PREFLIGHT-UNIT-DIR-UNREADABLE", "units", f"Cannot access {scope} unit directory: {unit_dir}")
        return []
    try:
        unit_dir_st = os.stat(unit_dir)
    except OSError:
        add_error(errors, "PREFLIGHT-UNIT-DIR-UNREADABLE", "units", f"Cannot access {scope} unit directory: {unit_dir}")
        return []
    if not stat.S_ISDIR(unit_dir_st.st_mode):
        add_error(errors, "PREFLIGHT-UNIT-DIR-UNREADABLE", "units", f"Unit path is not a directory ({scope}): {unit_dir}")
        return []
    try:
        entries = sorted(os.listdir(unit_dir))
    except OSError:
        add_error(errors, "PREFLIGHT-UNIT-DIR-UNREADABLE", "units", f"Cannot list {scope} unit directory: {unit_dir}")
        return []
    return [unit_dir / n for n in entries if n.startswith("libetech-") and n.endswith(".service")]


def check_systemd_units(
    bundle: Path,
    *,
    mode: str,
    system_unit_dir: Path,
    user_unit_dir: Path,
    user_unit_owner: str,
    expected_web_user: str | None,
    expected_unit_users: dict[str, str],
    errors: list[dict],
    system_unit_dir_explicit: bool = False,
    user_unit_dir_explicit: bool = False,
) -> dict:
    """Check (d): which user each systemd unit runs as; block root system units, unreadable dirs & dual-scope collisions."""
    info: dict = {
        "system_unit_dir": str(system_unit_dir),
        "user_unit_dir": str(user_unit_dir),
        "user_unit_owner": user_unit_owner,
        "units": [],
    }

    system_found: dict[str, dict] = {}
    user_found: dict[str, dict] = {}

    for unit in _list_unit_dir(system_unit_dir, explicit=system_unit_dir_explicit, scope="system", errors=errors):
        parsed = _parse_systemd_service(unit)
        if parsed["masked"]:
            rec = {"unit": unit.name, "scope": "system", "path": str(unit), "masked": True, "effective_user": None, "status": "masked"}
            system_found[unit.name] = rec
            info["units"].append(rec)
            continue
        if parsed["unreadable"]:
            add_error(errors, "PREFLIGHT-UNIT-UNREADABLE", "units", f"Cannot read system unit or its drop-in(s): {unit}")
            rec = {"unit": unit.name, "scope": "system", "path": str(unit), "effective_user": None, "status": "fail"}
            system_found[unit.name] = rec
            info["units"].append(rec)
            continue
        eff = parsed["declared_user"] or "root"
        status = "ok"
        if eff in ("root", "0"):
            status = "fail"
            add_error(
                errors,
                "PREFLIGHT-UNIT-RUNS-AS-ROOT",
                "units",
                f"System unit {unit.name} runs as '{eff}' (missing or root User= directive).",
            )
        rec = {
            "unit": unit.name,
            "scope": "system",
            "path": str(unit),
            "declared_user": parsed["declared_user"],
            "declared_group": parsed["declared_group"],
            "effective_user": eff,
            "dropins": parsed["dropins"],
            "status": status,
        }
        system_found[unit.name] = rec
        info["units"].append(rec)

    for unit in _list_unit_dir(user_unit_dir, explicit=user_unit_dir_explicit, scope="user", errors=errors):
        parsed = _parse_systemd_service(unit)
        if parsed["masked"]:
            rec = {"unit": unit.name, "scope": "user", "path": str(unit), "masked": True, "effective_user": None, "status": "masked"}
            user_found[unit.name] = rec
            info["units"].append(rec)
            continue
        if parsed["unreadable"]:
            add_error(errors, "PREFLIGHT-UNIT-UNREADABLE", "units", f"Cannot read user unit or its drop-in(s): {unit}")
            rec = {"unit": unit.name, "scope": "user", "path": str(unit), "effective_user": None, "status": "fail"}
            user_found[unit.name] = rec
            info["units"].append(rec)
            continue
        status = "ok"
        if parsed["user_directive_seen"] or parsed["group_directive_seen"]:
            status = "fail"
            add_error(
                errors,
                "PREFLIGHT-USER-UNIT-INVALID-DIRECTIVE",
                "units",
                f"systemd --user unit {unit.name} must not set User= or Group=.",
            )
        if user_unit_owner in ("root", "0"):
            status = "fail"
            add_error(
                errors,
                "PREFLIGHT-UNIT-RUNS-AS-ROOT",
                "units",
                f"User unit {unit.name} cannot run under root owner.",
            )
        rec = {
            "unit": unit.name,
            "scope": "user",
            "path": str(unit),
            "declared_user": parsed["declared_user"],
            "declared_group": parsed["declared_group"],
            "effective_user": user_unit_owner,
            "dropins": parsed["dropins"],
            "status": status,
        }
        user_found[unit.name] = rec
        info["units"].append(rec)

    # Reject same unit name installed in both system and user scopes.
    for dup_name in sorted(set(system_found.keys()) & set(user_found.keys())):
        add_error(
            errors,
            "PREFLIGHT-UNIT-DUPLICATE-SCOPE",
            "units",
            f"Unit {dup_name} exists in both system ({system_unit_dir}) and user ({user_unit_dir}) directories.",
        )

    # Inspect bundle's web service template in install mode (and always validate it is non-root).
    bundle_web_unit = bundle / "deploy/libetech-ai-os.service"
    if mode == "install":
        if not bundle_web_unit.is_file():
            add_error(errors, "PREFLIGHT-UNIT-MISSING", "units", "Bundle is missing deploy/libetech-ai-os.service.")
        else:
            parsed = _parse_systemd_service(bundle_web_unit)
            eff = parsed["declared_user"] or "root"
            status = "ok"
            if eff in ("root", "0"):
                status = "fail"
                add_error(errors, "PREFLIGHT-UNIT-RUNS-AS-ROOT", "units", "Bundle deploy/libetech-ai-os.service runs as root.")
            target_user = expected_web_user or "libetech-os"
            if eff != target_user:
                status = "fail"
                add_error(
                    errors,
                    "PREFLIGHT-UNIT-USER-MISMATCH",
                    "units",
                    f"Bundle deploy/libetech-ai-os.service runs as '{eff}', expected '{target_user}'.",
                )
            info["units"].append({
                "unit": "libetech-ai-os.service",
                "scope": "bundle",
                "path": str(bundle_web_unit),
                "declared_user": parsed["declared_user"],
                "declared_group": parsed["declared_group"],
                "effective_user": eff,
                "status": status,
            })
        if "libetech-ai-os.service" in system_found or "libetech-ai-os.service" in user_found:
            add_error(
                errors,
                "PREFLIGHT-UNIT-ALREADY-EXISTS",
                "units",
                "libetech-ai-os.service already exists on this host; use upgrade mode instead of initial install.",
            )
    else:
        expectations = dict(expected_unit_users)
        if expected_web_user:
            expectations.setdefault("libetech-ai-os.service", expected_web_user)
        active = {**system_found, **user_found}
        for unit_name, want_user in sorted(expectations.items()):
            found = active.get(unit_name)
            if not found or found.get("masked"):
                add_error(errors, "PREFLIGHT-UNIT-MISSING", "units", f"Expected unit {unit_name} is not installed.")
                continue
            if found.get("effective_user") != want_user:
                add_error(
                    errors,
                    "PREFLIGHT-UNIT-USER-MISMATCH",
                    "units",
                    f"Unit {unit_name} runs as '{found.get('effective_user')}', expected '{want_user}'.",
                )

    return info


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="LibeTech AI OS pre-install / pre-upgrade preflight checks.",
        allow_abbrev=False,
    )
    parser.add_argument("--mode", choices=("install", "upgrade"), default="upgrade")
    parser.add_argument("--bundle", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--plugin-scan-dir", action="append", dest="plugin_scan_dirs", default=[])
    parser.add_argument("--project-plugin-dir", action="append", dest="project_plugin_dirs", default=[])
    parser.add_argument("--hermes-root", type=Path, default=DEFAULT_HERMES_ROOT)
    parser.add_argument("--hermes-profile", type=Path, default=None)
    parser.add_argument("--hermes-user", default=None)
    parser.add_argument("--precedence", choices=("last-wins", "first-wins"), default="last-wins")
    parser.add_argument("--release-env", type=Path, default=None)
    parser.add_argument("--expected-digest", default=None)
    parser.add_argument("--expected-version", default=None)
    parser.add_argument("--archive", type=Path, default=None)
    parser.add_argument("--skip-bundle-file-hashes", action="store_true")
    parser.add_argument("--backup-dir", action="append", dest="backup_dirs", default=[])
    parser.add_argument("--system-unit-dir", type=Path, default=None)
    parser.add_argument("--user-unit-dir", type=Path, default=None)
    parser.add_argument("--user-unit-owner", default=DEFAULT_USER_UNIT_OWNER)
    parser.add_argument("--expected-web-user", default=None)
    parser.add_argument("--expected-unit-user", action="append", dest="expected_unit_users", default=[])
    parser.add_argument("--psql-bin", default=None)
    parser.add_argument("--db-url-env", default="PREFLIGHT_DATABASE_URL")
    parser.add_argument("--pg-host", default=None)
    parser.add_argument("--pg-port", default=None)
    parser.add_argument("--pg-user", default=None)
    parser.add_argument("--pg-db", default=None)
    parser.add_argument("--expected-schema-max", default=None)
    parser.add_argument("--require-migrations-current", action="store_true")
    parser.add_argument("--skip-db-check", action="store_true")
    return parser


def _normalize_cli_argv(parser: argparse.ArgumentParser, argv: list[str]) -> list[str]:
    """Allow flag-like or missing `--hermes-user` values (`-iptech`, `-h`, `--mode`, end-of-argv) to reach JSON identity validation."""
    known_actions = parser._option_string_actions
    out: list[str] = []
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok == "--hermes-user":
            if i + 1 >= len(argv):
                out.append("--hermes-user=")
                i += 1
                continue
            nxt = argv[i + 1]
            if nxt.startswith("-"):
                act = known_actions.get(nxt)
                if act is not None and act.nargs != 0 and i + 2 < len(argv) and not argv[i + 2].startswith("-"):
                    out.append("--hermes-user=")
                    i += 1
                    continue
                out.append(f"--hermes-user={nxt}")
                i += 2
                continue
        out.append(tok)
        i += 1
    return out


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    raw_argv = sys.argv[1:] if argv is None else list(argv)
    args = parser.parse_args(_normalize_cli_argv(parser, raw_argv))

    hermes_profile = args.hermes_profile or (args.hermes_root / "profiles/libetech")
    release_env_path = args.release_env
    if release_env_path is None and os.environ.get("LIBETECH_RELEASE_ENV"):
        release_env_path = Path(os.environ["LIBETECH_RELEASE_ENV"])

    backup_dirs = [Path(b) for b in args.backup_dirs]
    if not backup_dirs and os.environ.get("LIBETECH_BACKUP_DIR"):
        backup_dirs = [Path(os.environ["LIBETECH_BACKUP_DIR"])]

    expected_unit_users: dict[str, str] = {}
    for spec in args.expected_unit_users:
        if "=" not in spec:
            parser.error("--expected-unit-user must be UNIT=USER")
        u_name, u_user = spec.split("=", 1)
        expected_unit_users[u_name.strip()] = u_user.strip()

    errors: list[dict] = []
    warnings: list[dict] = []

    release_info = check_bundle_and_release(
        args.bundle,
        mode=args.mode,
        release_env_path=release_env_path,
        expected_digest=args.expected_digest,
        expected_version=args.expected_version,
        archive_path=args.archive,
        verify_files=not args.skip_bundle_file_hashes,
        errors=errors,
    )

    hermes_user = args.hermes_user if args.hermes_user is not None else args.user_unit_owner
    if os.geteuid() == 0:
        scan_specs: list[tuple] = []
        root_hermes_root = Path(_canonicalize_root_path(args.hermes_root))
        root_hermes_profile = Path(_canonicalize_root_path(hermes_profile))
        root_explicit_dirs = [_canonicalize_root_path(d) for d in args.plugin_scan_dirs] if args.plugin_scan_dirs else None
        root_project_dirs = [_canonicalize_root_path(d) for d in args.project_plugin_dirs] if args.project_plugin_dirs else None
        root_backup_dirs = [Path(_canonicalize_root_path(b)) for b in backup_dirs]
        plugin_info, backup_info = check_plugins_and_backups(
            scan_specs,
            mode=args.mode,
            precedence=args.precedence,
            bundle_plugin_name=release_info.get("bundle_plugin_name"),
            backup_dirs=root_backup_dirs,
            hermes_root=root_hermes_root,
            errors=errors,
            warnings=warnings,
            hermes_user=hermes_user,
            explicit_dirs=root_explicit_dirs,
            project_dirs=root_project_dirs,
            hermes_profile=root_hermes_profile,
            use_resolve_in_worker=True,
        )
    else:
        scan_specs = resolve_scan_dirs(
            args.plugin_scan_dirs or None,
            args.hermes_root,
            hermes_profile,
            args.mode,
            project_dirs=args.project_plugin_dirs or None,
        )
        plugin_info, backup_info = check_plugins_and_backups(
            scan_specs,
            mode=args.mode,
            precedence=args.precedence,
            bundle_plugin_name=release_info.get("bundle_plugin_name"),
            backup_dirs=backup_dirs,
            hermes_root=args.hermes_root,
            errors=errors,
            warnings=warnings,
            hermes_user=hermes_user,
        )

    ledger_info = check_migration_ledger(
        args.bundle,
        mode=args.mode,
        psql_bin_arg=args.psql_bin,
        db_url_env=args.db_url_env,
        pg_host=args.pg_host,
        pg_port=args.pg_port,
        pg_user=args.pg_user,
        pg_db=args.pg_db,
        expected_schema_max=args.expected_schema_max,
        require_current=args.require_migrations_current,
        skip_db_check=args.skip_db_check,
        errors=errors,
    )

    system_unit_dir = args.system_unit_dir if args.system_unit_dir is not None else DEFAULT_SYSTEM_UNIT_DIR
    user_unit_dir = args.user_unit_dir if args.user_unit_dir is not None else DEFAULT_USER_UNIT_DIR
    unit_info = check_systemd_units(
        args.bundle,
        mode=args.mode,
        system_unit_dir=system_unit_dir,
        user_unit_dir=user_unit_dir,
        user_unit_owner=args.user_unit_owner,
        expected_web_user=args.expected_web_user,
        expected_unit_users=expected_unit_users,
        errors=errors,
        system_unit_dir_explicit=args.system_unit_dir is not None,
        user_unit_dir_explicit=args.user_unit_dir is not None,
    )

    report = {
        "ok": len(errors) == 0,
        "mode": args.mode,
        "checks": {
            "plugins": plugin_info,
            "release": release_info,
            "migration_ledger": ledger_info,
            "units": unit_info,
            "backups": backup_info,
        },
        "errors": errors,
        "warnings": warnings,
    }
    print(json.dumps(report, indent=2, sort_keys=False))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
