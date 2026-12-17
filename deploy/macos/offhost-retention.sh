#!/bin/bash
set -eu
umask 077
export PATH=/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin
here="$(cd -- "$(dirname -- "$0")" && pwd -P)"
exec python3 -IB "$here/offhost_mac.py" retention "$@"
