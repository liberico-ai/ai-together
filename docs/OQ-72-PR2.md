# OQ-72 · Option B · offline transfer and independent receipts

This draft builds on [PR 1](OQ-72-PR1.md). Its executable target is the synthetic test harness. The three buckets are in-memory doubles, the receipt port is local and the signing identity is ephemeral. No SDK, account, recipient secret, network destination or automatic installer is included. Passing proves the contract against these doubles. It does not prove AWS permissions, service isolation on a host, recovery readiness or off-site coverage.

## Data and authority

| Actor | Input | Output and limit |
|---|---|---|
| Prepare | Reviewed V4 test fixture, pinned recipient and policy | Emit an immutable encrypted pair and a private preparation record. Strip source and export hashes, held counts and all unrelated fields before handoff. |
| Publisher | Approved local source record and its matching pair | Write-only port. Put ciphertext and its checksum in separate conditional requests. No list, delete, archive read, metadata, lock override or ACL input. |
| Verifier | Independently provisioned inventory, versioned archive reader and signing key | Read both objects, recompute both hashes, inspect versions, encryption and retention, then persist a signed result before release. No archive writes. |
| Status reader | Local source inventory, pinned Ed25519 public key, independent sequence anchor and signed status stream | Verify prior history and new receipts. Persist before retiring the corresponding pending job. No archive access. |

The harness supplies trusted inputs directly. An operator would have to authenticate the inventory handoff separately, protect the source catalog and separate these roles on disk and by identity. A checksum on local JSON protects against torn writes only. The age header is a sanity check. The approved PR 1 digest binds the bytes. Never accept an unauthenticated preparation record, share the cleartext workspace with the publisher or derive the review pin automatically.

## Protocol

- A deployment scope and a random 128-bit lowercase hex identifier form the object prefix. The suffixes are `.age` and `.age.sha256`. The latter is the lowercase SHA-256 of the ciphertext, two spaces, the ciphertext basename and one LF.
- Use the original UTC capture instant for freshness and select daily, Sunday weekly and first-of-month monthly tiers in Asia/Ho_Chi_Minh. Catch-up may add a missed tier to the first valid pair. Preserve the actual capture time. Use a separate budget and private spool. Bound queue length, pair size and checkpoint bytes. A budget is a logical limit. Physical space isolation and an external alert channel remain operator responsibilities.
- A put requires TLS, `If-None-Match: *`, SSE-S3 AES256 and the base64 SHA-256 checksum plus algorithm. The destination applies Compliance retention to each version from its write time for at least 30, 56 or 366 days. These are minimum durations, not expiry or deletion instructions.
- Snapshot both buffers before the first asynchronous operation. Reuse the identical pair on retries. HTTP 409, loss of a response and connectivity failures back off for 15, 30, 60, 180, 360 and 720 minutes. After seven attempts stop automatic writes. Neither 200 nor 412 retires a job. An awaiting job may be retried on its next due tick if still unconfirmed. Reconcile signed status first.
- For new verification require a complete listing for each exact key with one current data version, no marker, matching returned version, protected retention and exact pair content. An independent historical read uses both saved version IDs even under a new version or delete marker. Any real adapter must handle pagination, size bounds and one storage namespace per tier.
- Sign a strict, purpose-bound JSON body with Ed25519 over canonical bytes. The schema allows known ASCII member names, printable ASCII values, booleans and safe integers. Pin the SHA-256 of the DER SPKI public key outside the transport. Status consumes a gap-free sequence per deployment. Reject stale prefixes, conflicting duplicates, changes of identity or previous version, and clocks ahead by more than 60 seconds. An exact replay has no effect. Preserve old version pins on a signed failure.
- Call `checkpoint` with an empty history only for explicit first provisioning. For each serialized role use its own private directory under trusted parents. `verifyAndStore` and `receiveAndStore` replay stored signatures against the trusted catalog and independent sequence watermark. After restart resend saved packets before signing further results. On lost state, bad receipts, disk errors or a missing watermark stop and reconcile. Never reset a cursor automatically. The bounded lab history needs an archival design before sustained use.
- `confirmed` evaluates the expected source and all its required tiers only. It expires above 26 hours or at 11:30 ICT without today's capture. Always include any requested catch-up tiers. Treat missing status, pending required jobs, failed persistence and verification errors as alarms. Do not use this helper as a restore-drill or platform health indicator.

## Reproduce

Follow [the isolated PG16 and age setup](OQ-72-PR1.md) for the image and the two Linux tools. Use a disposable worktree, no service credentials and no existing database. Set `OQ72_TEST_AGE_BIN` to the directory containing those tools. The opt-in integration case runs the PR 1 synthetic worker without networking, then hands its actual encrypted output to the destination double. All other transport cases use synthetic bytes.

```sh
npm run typecheck
OQ72_TEST_AGE_BIN="${OQ72_TEST_AGE_BIN:?isolated test tools required}" npm test -- tests/offhost-prepare.test.ts tests/offhost-transfer.test.ts
```

Check for zero skipped cases. The repository's full PostgreSQL regression also needs the isolated test container and the distinct admin and web test roles from the database harness.

## Schedule contracts only

The eight files under `deploy/libetech-ai-os-offhost*` document separate lab roles. They have no install target. The lab marker and operator-owned adapters under `/usr/local/libexec/oq72-lab/` are deliberately absent. No unit is installed or started. Both flags default to zero, each role has a separate account and network access is disabled. The prepare slot is 09:45 ICT. Publisher ticks every 15 minutes subject to per-job due times. A separate verification host would check at 10:00, 10:20 and 10:40, with status fetched at minute 05 each hour. The tests inspect templates statically. They do not operate systemd.

Any later live adapter, credential provisioning, synthetic destination trial, immutable retention setup, monitoring, decryption drill and deployment require separate review. No V4 unit, script, web endpoint, database, data sheet or production configuration is changed here.
