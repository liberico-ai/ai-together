#!/bin/bash
set -eu
umask 077
[ "$#" -eq 0 ] || exit 1
here="$(cd -- "$(dirname -- "$0")" && pwd -P)"
export PATH=/usr/bin:/usr/local/bin:/bin
exec python3 -IB "$here/offhost.py" publish
