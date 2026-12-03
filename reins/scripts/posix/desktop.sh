#!/usr/bin/env bash
# Strategy: find a .desktop entry by file name or Name= and launch it.
. "$(dirname "$0")/_common.sh"
dirs="${XDG_DATA_HOME:-$HOME/.local/share}:${XDG_DATA_DIRS:-/usr/local/share:/usr/share}:/var/lib/flatpak/exports/share:$HOME/.local/share/flatpak/exports/share"
want="$(printf '%s' "$TARGET" | tr '[:upper:]' '[:lower:]')"
match=""
IFS=:
for d in $dirs; do
    [ -d "$d/applications" ] || continue
    for f in "$d"/applications/*.desktop; do
        [ -f "$f" ] || continue
        base="$(basename "$f" .desktop | tr '[:upper:]' '[:lower:]')"
        name="$(grep -m1 '^Name=' "$f" | cut -d= -f2- | tr '[:upper:]' '[:lower:]')"
        case "$base" in "$want"|*."$want") match="$f"; break 2 ;; esac
        [ "$name" = "$want" ] && { match="$f"; break 2; }
    done
done
unset IFS
[ -n "$match" ] || exit $NOT_FOUND
grep -q '^NoDisplay=true' "$match" && exit $NOT_FOUND
id="$(basename "$match" .desktop)"
if command -v gtk-launch >/dev/null 2>&1; then
    detach gtk-launch "$id" && exit $OK
fi
if command -v gio >/dev/null 2>&1; then
    detach gio launch "$match" && exit $OK
fi
exit $FAILED
