#!/usr/bin/env bash
# Strategy: an installed Flatpak whose app ID or display name matches.
. "$(dirname "$0")/_common.sh"
command -v flatpak >/dev/null 2>&1 || exit $NOT_FOUND
want="$(printf '%s' "$TARGET" | tr '[:upper:]' '[:lower:]')"
tab="$(printf '\t')"
id="$(flatpak list --app --columns=application,name 2>/dev/null | while IFS="$tab" read -r app name; do
    a="$(printf '%s' "$app" | tr '[:upper:]' '[:lower:]')"
    n="$(printf '%s' "$name" | tr '[:upper:]' '[:lower:]')"
    case "$a" in *."$want") echo "$app"; break ;; esac
    [ "$n" = "$want" ] && { echo "$app"; break; }
done)"
[ -n "$id" ] || exit $NOT_FOUND
detach flatpak run "$id" && exit $OK || exit $FAILED
