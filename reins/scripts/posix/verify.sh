#!/usr/bin/env bash
# Is a process whose NAME matches the regex running? 0 yes, 10 no.
# (Not -f: that would match this script's own command line.)
. "$(dirname "$0")/_common.sh"
pgrep -i -- "$TARGET" >/dev/null 2>&1 && exit $OK || exit $NOT_FOUND
