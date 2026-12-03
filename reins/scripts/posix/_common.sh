# Shared by every POSIX template. Exit codes: 0 launched, 10 not found, 20 failed.
OK=0; NOT_FOUND=10; FAILED=20
TARGET="${1:-}"
[ -n "$TARGET" ] || exit $NOT_FOUND

# Start a command fully detached from Reins (own session, no stdio), so it
# outlives the script and never writes into the chat box.
detach() {
    if command -v setsid >/dev/null 2>&1; then
        setsid -f "$@" </dev/null >/dev/null 2>&1 || return 1
    else
        nohup "$@" </dev/null >/dev/null 2>&1 &
    fi
}
