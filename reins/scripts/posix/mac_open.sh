#!/usr/bin/env bash
# Strategy (macOS): let LaunchServices find the .app by name.
. "$(dirname "$0")/_common.sh"
command -v open >/dev/null 2>&1 || exit $NOT_FOUND
open -Ra "$TARGET" >/dev/null 2>&1 || exit $NOT_FOUND
open -a "$TARGET" >/dev/null 2>&1 && exit $OK || exit $FAILED
