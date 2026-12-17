#!/bin/sh
# Deliberately independent of the live V4 backup service and its environment.
set -eu
umask 077
[ "${LIBETECH_OFFHOST_PREPARE:-0}" = 1 ] && [ "${LIBETECH_OFFHOST_SEND:-0}" = 0 ] || {
  echo '{"ok":false,"stage":"disabled"}' >&2
  exit 1
}
exec /usr/bin/env -i LIBETECH_OFFHOST_PREPARE=1 PATH=/usr/lib/postgresql/16/bin:/usr/local/bin:/usr/bin:/bin LC_ALL=C.UTF-8 \
  python3 -IB "$(dirname "$0")/offhost-prepare.py" "$@"
