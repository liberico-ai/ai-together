# OQ-72 A1 · Private encrypted pull

Disabled by default. Only the owner-controlled destination may receive this full V4 archive including held notes. The client never requests deletion. Any external destination requires a separate data-scope decision. Do not activate before the companion Mac runbook, identity restrictions, independent pins and recovery checks are approved.

Use the service account's standard V4 paths, prefix and private directories. The two wrappers use isolated Python 3.9+ on Linux. Set only literal, unquoted off-host assignments once in the private backup configuration. Pin the verified architecture-specific age 1.4.0 executable under `~/.local/libexec/libetech/age/1.4.0/age` and the one-line public recipient under `config/recipient.pub`. Do not store the age identity on either machine. The archive name retains the UTC capture stamp including the optional V4 collision sequence. Only the publisher can age out ciphertext. A daily timer cannot guarantee deletion while the host is down. The server refuses retrieval after 72 hours even before cleanup.

Use a dedicated SSH key under operator control, prohibit writable environment configuration, and ensure sshd does not accept user-supplied HOME, shell startup variables or command overrides. Replace the two placeholders out of band. This is one line in authorized_keys.

```text
restrict,command="/ABSOLUTE/REVIEWED/scripts/offhost-serve.sh" ssh-ed25519 <MAC_PULL_PUBLIC_KEY>
```

The forced command accepts exactly `list`, `get NAME`, `ack NAME SHA256`, and `ack-drill NAME COUNT true|false`. Lists contain space-separated name, byte count and lowercase ciphertext checksum. ACK returns one line `OK`. The receipt time comes from the server, the freshness clock from the original V4 UTC stamp. The observer includes only the check results and dates in the existing backup observation. Receipt authentication relies on the separate restricted SSH credential. Possession of that key can falsely acknowledge a transfer or exercise. It does not grant decryption. Revoke the line and invalidate suspect receipts on compromise.

The offline tests require a disposable Linux image with Python 3, bash, PostgreSQL 16 and temporary space. Set OQ72_TEST_AGE_BIN to the directory containing the two verified Linux age 1.4.0 tools, and OQ72_TEST_IMAGE to the local image name. The image must already exist. The test uses the unprivileged postgres user, tmpfs and no network. Run Vitest and check for zero skipped cases.
