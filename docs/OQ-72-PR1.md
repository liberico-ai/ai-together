# OQ-72 · Prepare a Liberico recovery archive

This opt-in worker prepares one encrypted recovery archive on local storage. It has no transport, destination credentials, schedule or production integration. The existing V4 job, retention, recovery drill and status page remain unchanged. Never replace a V4 backup with a scoped export. A recovery from this export deliberately cannot recover the held notes.

## Contract

Run the worker in a disposable Linux container as a dedicated non-root UID. Provide PostgreSQL 16, Python 3.11 or later and age. Require a read-only root, no network, no service secrets, no private identity and a private, adequately sized tmpfs mounted at `/tmp`. Grant read-only access to the trusted V4 input and public recipient directories. Grant write access only to a separate encrypted staging directory. Run one job per container and discard the container even on cancellation. The worker checks for a tmpfs and rejects active non-loopback interfaces. The container boundary and trusted tooling are operator responsibilities.

Use only a trusted V4 archive. The SHA sidecar detects corruption and does not authenticate a dump. PostgreSQL restore runs with superuser privileges inside the disposable cluster. Arbitrary third-party archives are out of scope. The worker accepts no database URL and creates its own Unix socket with TCP disabled.

- Preparation is disabled unless `LIBETECH_OFFHOST_PREPARE=1`. Sending must remain disabled. No environment file is sourced.
- `--archive` names one absolute V4 path. `--snapshot-utc` is the expected UTC capture stamp in `YYYYMMDDTHHMMSSZ` format. The basename must match the stamp. Optional V4 collision suffixes run from `-01` to `-99`. The existing sibling lock and sidecar are required. The input cap is 512 MiB. The shared lock covers only the local copy and sidecar read.
- `--tenant` is a canonical UUID from the trusted scope configuration. Validate all application tables, including tables without a project. A business unit label alone cannot select the tenant.
- `--recipient-file` contains exactly one native age public recipient followed by LF. `--recipient-sha256` pins those exact bytes from an independent source. The worker passes the verified string to age once. No private key, recipient list, agent or plugin is needed.
- `--review-sha256` pins the authorized projection. The reviewer must use an independently classified set of permitted rows. Never derive approval by hashing every incoming row automatically. A changed projection requires a matching review. The test supplies its own reference calculation from known synthetic rows. This PR does not approve real data or implement unattended classification.
- `--output-dir` holds a directory per random object reference. Input, recipient and output directories must be separate, private (0700) and owned by the worker UID. Inputs are single-link regular files (0600). Do not mount the whole user home or run against a shared temporary directory.

## Scope and comparison

Apply the pinned migrations to a clean PG16 template. Compare the exact data table set, the three sequence entries and each COPY column list with the template. Reuse the V4 restore plan and both SQL guards on the input and the exported dump. Reject unknown tables, row scopes, unsupported project labels, large objects and inconsistent tenancy. The archive omits migration bookkeeping as V4 does.

The only intentionally empty table is `analytics.tech_source_notes_held`. It must be present in both archives. Only the disposable projection database is changed. The source archive, restored original and source systems stay untouched. Pointers, hashes and approved Tech work metadata may remain. The project predicate from migration 029 covers both labels and current mappings. Reject non-empty protected notes, duplicated held text in retained rows and unclassified project history. A literal match can conservatively stop an export. It cannot authorize a row. Treat project names, task titles, mappings, attachments, nested JSON, free text, revisions, outbox and logs as sensitive during review. If classification is uncertain, withhold the review digest.

To calculate a reference digest on **already approved** data, use PG16 in UTC, UTF-8 and the same column types. For each table, take the lowercase SHA-256 of each row's `to_jsonb(t)::text` bytes. Sort these hex strings in C order, concatenate without delimiters and hash again. Include duplicate rows and use the hash of empty bytes for empty tables. Encode one line per table as `schema.name|count|digest`. Add sequence lines as `schema.name|last_value|true` or `schema.name|last_value|false`. Sort by object name only in C order. Join the 84 lines with LF, without a final LF, and hash the resulting bytes. The worker checks the approved digest before export and compares the full per-object summaries again after reload. It separately verifies the held table is empty after reload.

The internal workspace is recognized only by the exact BU and name seeded by migration 008, in the selected tenant, without an IBS mapping. For IBS projects the metadata exception permits only approved viewer and manager bindings without additional report or document permissions, as in migration 011 and the catalog read grants. The 011 platform inventory may retain a reviewed display name, a bounded source ID and an HTTPS Google document or Drive pointer on the exact IBS HI Team Tech project. Unsupported locations, extra query parameters and control characters fail closed. Unclassified business records still fail closed. All retained metadata is covered by the review digest.

The validation restore, tar member and age input share a single immutable dump snapshot. The worker checks the on-disk file identity and digest again around sealing and verifies the archived member before passing the tar to age on stdin. Provide memory for the snapshot, tar buffer and the disposable database in tmpfs. Both source and export have a 512 MiB cap. An interrupted or memory-limited worker must not be treated as successful.

## Output and failure handling

Only `<id>/<id>.age` and `<id>/<id>.age.sha256` become visible as a completed pair. The sidecar covers ciphertext. The encrypted tar contains exactly `manifest.json` and `liberico.dump`. The manifest binds the object, snapshot stamp, policy, release, restoration assets, table count, export size and SHA-256. No source filename or input checksum is placed in it.

Keep the JSON success receipt local. It links the source, projection and ciphertext hashes and records the omitted count. Require both exit code zero and a valid receipt. Never send receipts, hidden staging directories, partial pairs or raw logs. Failures report a stage only. On interruption, discard the disposable worker and reconcile any local orphaned ciphertext before retrying. No object is eligible for transfer in this PR.

## Reproduce with synthetic data

Use a Linux Docker engine with the two base images in `tests/offhost.Dockerfile`. Supply verified Linux executables `age` and `age-keygen` for the container architecture in a dedicated local tools directory. The test uses only these executable files and read-only repository paths. It creates throwaway identities in tmpfs.

```sh
npm ci --ignore-scripts
docker build --network=none -t libetech-oq72-pr1:isolated - < tests/offhost.Dockerfile
OQ72_TEST_AGE_BIN="$TOOLS_DIR" ./node_modules/.bin/vitest run tests/offhost-prepare.test.ts
```

The Docker test is explicitly skipped without `OQ72_TEST_AGE_BIN`. Require all three Vitest cases for acceptance. The fixture exercises the internal workspace, both bindings on one project, a 17-entry inventory with four pointer-only entries and migration 029 with nine synthetic notes and preserves a separate permitted note, nested audit JSON and a non-default sequence. The independent restore checks 81 tables, nine retained pointers, zero held notes, source byte equality and the reference digest. Negative cases include wrong identity, truncated ciphertext, wrong tenant, nested copies, mismatched approval, changed sequence, missing or substituted table, invalid sidecar, conflicting lock, replacement, symlinks, multiple recipients and an invalid key. No live server or remote storage is involved.
