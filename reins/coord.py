"""Coordination between Reins windows running at the same time.

Every Reins process on the machine shares one state folder (see state_dir()).
Inside it:

    instances/<n>.json   who is running: number, color, active agent, status
    instances/<n>.lock   held for the lifetime of window <n>; if it can be
                         locked, that window is gone and its files are stale
    input.lock           the mouse/keyboard: one window at a time
    input.owner          who holds input.lock right now (for "waiting for ..." messages)
    activity.log         one line per tool call, from every window

All locks are OS file locks (flock on Linux/macOS, msvcrt on Windows). The OS
drops them when a process exits or crashes, so a killed window never leaves
the mouse locked forever and no cleanup daemon is needed.
"""
import json
import os
import time
from contextlib import contextmanager
from pathlib import Path

# What the current tool call is running on behalf of. The app fills this in;
# plugins read it (e.g. the desktop plugin labels its on-screen marker with it).
CONTEXT = {"instance": 0, "agent": "", "color": "cyan"}

# CUSTOMIZE: window colors, in the order they are handed out. ANSI code + hex.
COLORS = {
    "cyan":    ("36", "#00b8d4"),
    "magenta": ("35", "#d500f9"),
    "yellow":  ("33", "#ffd600"),
    "green":   ("32", "#00c853"),
    "blue":    ("34", "#2979ff"),
    "red":     ("31", "#ff1744"),
}


def ansi(color):
    """'cyan' -> '36'; raw ANSI codes like '1;35' pass through unchanged."""
    return COLORS.get(color, (color, ""))[0]


def hex_color(color):
    return COLORS.get(color, ("", "#00b8d4"))[1]


def state_dir():
    """Shared folder for all Reins windows. Override with REINS_HOME."""
    if env := os.environ.get("REINS_HOME"):
        base = Path(env)
    elif os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "reins"
    else:
        base = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state")) / "reins"
    (base / "instances").mkdir(parents=True, exist_ok=True)
    return base


# ── portable non-blocking file lock ─────────────────────────────────────────
if os.name == "nt":
    import msvcrt

    def try_lock(f):
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)   # raises OSError if taken

    def unlock(f):
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def try_lock(f):
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)     # raises OSError if taken

    def unlock(f):
        fcntl.flock(f, fcntl.LOCK_UN)


@contextmanager
def short_lock(name, timeout=5.0):
    """Hold a named lock for a moment, e.g. while picking a free window number."""
    with open(state_dir() / name, "a+") as f:
        deadline = time.monotonic() + timeout
        while True:
            try:
                try_lock(f)
                break
            except OSError:
                if time.monotonic() > deadline:
                    raise TimeoutError(f"could not lock {name}") from None
                time.sleep(0.05)
        try:
            yield
        finally:
            unlock(f)


# ── who is running ──────────────────────────────────────────────────────────
def live_instances(cleanup=False):
    """Info dicts for every running window.

    cleanup=True also deletes files left by crashed windows. Only do that while
    holding registry.lock, or you might delete a window that is registering.
    """
    found = []
    for info_path in sorted((state_dir() / "instances").glob("*.json")):
        lock_path = info_path.with_suffix(".lock")
        with open(lock_path, "a+") as f:
            try:
                try_lock(f)                 # we got it, so its owner is gone
                unlock(f)
                alive = False
            except OSError:                 # still held: that window is alive
                alive = True
        if alive:
            try:
                found.append(json.loads(info_path.read_text()))
            except (OSError, json.JSONDecodeError):
                pass                        # mid-write; it will be there next time
        elif cleanup:                       # delete after closing (Windows needs that)
            _remove(info_path)
            _remove(lock_path)
    return found


def _remove(path):
    """Delete a file, retrying briefly: Windows refuses while another process has it open."""
    for _ in range(20):
        try:
            path.unlink(missing_ok=True)
            return
        except PermissionError:
            time.sleep(0.01)
        except OSError:
            return
    # still in use: leave it; the next window to start cleans up stale files


class Instance:
    """This window's entry in the shared registry."""

    def __init__(self):
        self.n, self.color, self._lock_file, self.info = 0, "cyan", None, {}

    def register(self, agent, color=None):
        """Claim the lowest free window number and the first unused color."""
        with short_lock("registry.lock"):
            peers = live_instances(cleanup=True)
            used_n = {p["n"] for p in peers}
            used_c = [p["color"] for p in peers]
            self.n = next(i for i in range(1, 10_000) if i not in used_n)
            free = [c for c in COLORS if c not in used_c]
            self.color = color or (free[0] if free else list(COLORS)[(self.n - 1) % len(COLORS)])
            path = state_dir() / "instances" / f"{self.n}.lock"
            self._lock_file = open(path, "a+")
            try_lock(self._lock_file)       # held until this process exits
            self.info = {"n": self.n, "pid": os.getpid(), "color": self.color,
                         "agent": agent, "status": "idle", "since": time.time()}
            self._write()
        log_event(self, agent, "started")
        return self

    def update(self, **changes):
        if self._lock_file and any(self.info.get(k) != v for k, v in changes.items()):
            self.info.update(changes)
            self._write()

    def peers(self):
        return [p for p in live_instances() if p["n"] != self.n]

    def close(self):
        if not self._lock_file:
            return
        log_event(self, self.info.get("agent", ""), "stopped")
        base = state_dir() / "instances" / str(self.n)
        _remove(Path(f"{base}.json"))           # info first, so peers stop listing us
        unlock(self._lock_file)
        self._lock_file.close()
        self._lock_file = None
        _remove(Path(f"{base}.lock"))

    def _write(self):
        path = state_dir() / "instances" / f"{self.n}.json"
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.info))
        for _ in range(20):                 # Windows refuses while a peer is reading it
            try:
                os.replace(tmp, path)       # atomic: readers never see half a file
                return
            except PermissionError:
                time.sleep(0.01)


# ── the mouse and keyboard ──────────────────────────────────────────────────
class InputLease:
    """Exclusive use of the mouse and keyboard, held for a whole agent turn.

    Why a whole turn and not one click: "click the search box, then type" only
    works if nobody else clicks in between and steals focus, and a screenshot
    is only accurate until someone else moves something. So the first input
    tool in a turn takes the lease and the app releases it when the turn ends.
    """

    def __init__(self):
        self._file = None
        self.on_wait = None                 # app sets this to show "waiting for ..."

    @property
    def held(self):
        return self._file is not None

    def acquire(self, owner, timeout):
        if self.held:
            return
        f = open(state_dir() / "input.lock", "a+")
        deadline, told = time.monotonic() + timeout, False
        while True:
            try:
                try_lock(f)
                break
            except OSError:
                if time.monotonic() > deadline:
                    f.close()
                    raise TimeoutError(f"the mouse and keyboard are busy ({input_holder()})") from None
                if self.on_wait and not told:
                    self.on_wait(input_holder())
                    told = True
                time.sleep(0.1)
        self._file = f
        (state_dir() / "input.owner").write_text(json.dumps(owner))

    def release(self):
        if self._file:
            (state_dir() / "input.owner").write_text("")
            unlock(self._file)
            self._file.close()
            self._file = None


def input_holder():
    try:
        o = json.loads((state_dir() / "input.owner").read_text() or "{}")
        return f"Reins {o['instance']} ({o['agent']}) is using them" if o else "another window"
    except (OSError, json.JSONDecodeError, KeyError):
        return "another window"


INPUT = InputLease()


def require_input():
    """Call at the top of any tool that moves the mouse, types, or reads the screen."""
    from .tools import SETTINGS  # late import avoids a cycle
    INPUT.acquire({"instance": CONTEXT["instance"], "agent": CONTEXT["agent"]},
                  SETTINGS["input_timeout"])


# ── shared activity log ─────────────────────────────────────────────────────
def log_event(instance, agent, text):
    """Append one line to the log every window shares.

    A short lock is held while writing: appends are atomic on Linux and macOS,
    but on Windows two processes appending at once can overwrite each other.
    Only actions are logged (tool calls, start/stop), never chat content.
    """
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')}  Reins {instance.n:<2} {agent:<10} {text}"
    try:
        with short_lock("log.lock", timeout=1.0), \
                open(state_dir() / "activity.log", "a", encoding="utf-8") as f:
            f.write(line.replace("\n", " ").rstrip() + "\n")
    except (OSError, TimeoutError):
        pass                                # logging must never break a turn


def read_log(lines=15):
    try:
        return (state_dir() / "activity.log").read_text(encoding="utf-8").splitlines()[-lines:]
    except OSError:
        return []
