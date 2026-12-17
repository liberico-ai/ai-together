# OQ-72 A1 · Private encrypted pull

Disabled by default. Only the owner-controlled destination may receive this full V4 archive including held notes. The client never requests deletion. Any external destination requires a separate data-scope decision. Do not activate before the companion Mac runbook, identity restrictions, independent pins and recovery checks are approved.

Use the service account's standard V4 paths, prefix and private directories. The two wrappers use isolated Python 3.9+ on Linux. Set only literal, unquoted off-host assignments once in the private backup configuration. Pin the verified architecture-specific age 1.4.0 executable under `~/.local/libexec/libetech/age/1.4.0/age` and the one-line public recipient under `config/recipient.pub`. Do not store the age identity on either machine. The archive name retains the UTC capture stamp including the optional V4 collision sequence. Only the publisher can age out ciphertext. A daily timer cannot guarantee deletion while the host is down. The server refuses retrieval after 72 hours even before cleanup.

Use a dedicated SSH key under operator control, prohibit writable environment configuration, and ensure sshd does not accept user-supplied HOME, shell startup variables or command overrides. Replace the two placeholders out of band. This is one line in authorized_keys.

```text
restrict,command="/ABSOLUTE/REVIEWED/scripts/offhost-serve.sh" ssh-ed25519 <MAC_PULL_PUBLIC_KEY>
```

The forced command accepts exactly `list`, `get NAME`, `ack NAME SHA256`, and `ack-drill NAME COUNT true|false RUN_ID`. Lists contain space-separated name, byte count and lowercase ciphertext checksum. ACK returns one line `OK`. The receipt time comes from the server, the freshness clock from the original V4 UTC stamp. The observer includes only the check results and dates in the existing backup observation. Receipt authentication relies on the separate restricted SSH credential. Possession of that key can falsely acknowledge a transfer or exercise. It does not grant decryption. Revoke the line and invalidate suspect receipts on compromise.

The offline tests require a disposable Linux image with Python 3, bash, PostgreSQL 16 and temporary space. Set OQ72_TEST_AGE_BIN to the directory containing the two verified Linux age 1.4.0 tools, and OQ72_TEST_IMAGE to the local image name. The image must already exist. The test uses the unprivileged postgres user, tmpfs and no network. Run Vitest and check for zero skipped cases.

## Round 2 operational contract

Before enabling, require UTC on the server (`timedatectl show -p Timezone --value` and `date +%z` must show UTC and +0000), synchronized clocks, and a trusted Mac SSH key. The 09:45 timer uses Asia/Ho_Chi_Minh. Never start the new sender against a pre-round-2 client. The protocol and metadata are paired changes. Use a fresh, private off-host directory at first activation. Preserve any old receipts separately.

The run identifier is the UTC completion time in microseconds (16 digits), a hyphen and 16 lowercase random hex digits. A retry reuses all five words. The immutable per-run receipt keeps both the original result time and its first server arrival. Delayed results cannot roll the dashboard back. A new exercise, even on the same archive, gets a new identifier. The 35-day window starts at the exercise, not at retransmission. A failed latest exercise is red. Keep the V4 matched table count in `deploy/offhost-policy.json` aligned with a verified V4 restore for the active schema.

The publisher pins both input descriptors under a shared V4 lock (three attempts, five minutes apart). Encryption and checksums run after unlock. GET pins its descriptor and checks its metadata before unlocking, then hashes and sends under a ten-minute ceiling. The observer only compares bounded receipts, sidecar and the publisher's checked inode identity. It never streams the ciphertext. An observation timeout marks only this check invalid. V4 and the off-host line contribute independently to the overall status.

Treat OFFHOST_PRUNE_INCOMPLETE as a separate cleanup alert even on successful publication. Check interrupted files and permissions locally. Do not delete receipts to clear an alert. For OFFHOST_V4_LOCK, V4_PAIR or V4_DIGEST, verify the original V4 operation. For RECIPIENT or AGE_PIN, stop and recheck the approved fingerprints. For DISK_SPACE, AGE_STREAM, CIPHER_VERIFY or PUBLISH, inspect storage and the unit journal. ACK and DRILL_RECEIPT failures require checking exact receipt fields and the restricted credential. Never replay a drill with a new ID to make it current. The service memory limit is 256 MiB.
