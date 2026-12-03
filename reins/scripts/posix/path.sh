#!/usr/bin/env bash
# Strategy: the name is an executable on PATH (covers /snap/bin too).
. "$(dirname "$0")/_common.sh"
bin="$(command -v "$TARGET" 2>/dev/null)" || exit $NOT_FOUND
[ -x "$bin" ] || exit $NOT_FOUND
detach "$bin" && exit $OK || exit $FAILED
