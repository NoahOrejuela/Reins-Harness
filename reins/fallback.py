"""Fallback launcher: what open_app does when the configured command doesn't work.

Small models fail to open programs in a few predictable ways: they send a name
that is close but not listed ("calc"), the command under [apps] isn't installed
on this machine, or they never call open_app at all. The model isn't asked to
fix any of that. This module decides on its own:

    decide(name) -> Plan     which names to try, and which template scripts, in what order
    run(plan)    -> Result   run the scripts until one launches, check the process, remember it

Template scripts live in reins/scripts/posix (bash) and reins/scripts/windows
(PowerShell 5.1+). Each one takes ONE argument, the candidate name, and exits
0 = launched, 10 = not found by this strategy, 20 = found but failed.

Safety: by default only names under [apps] can be rescued, so the rule "the model
can only open listed programs" still holds. `fallback_any = true` lifts that, but
even then an unlisted name is only looked up among REGISTERED apps (.desktop
entries, Flatpak, the Start menu, ...), never as a bare executable on PATH: there,
`reboot`, `shutdown` or `logoff` with no arguments would do exactly what they say.
Names reach the scripts as argv, never as script text, and must match SAFE_NAME.
"""
import difflib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path, PureWindowsPath

from .coord import state_dir
from .tools import SETTINGS

SCRIPTS = Path(__file__).parent / "scripts"
OK, NOT_FOUND, FAILED = 0, 10, 20
SAFE_NAME = re.compile(r"^[A-Za-z0-9][\w .+\-]{0,63}$")
IS_WIN = os.name == "nt"
IS_MAC = sys.platform == "darwin"

STEP_TIMEOUT = 8      # seconds per script run (PowerShell's cold start alone can take ~1s)
TOTAL_BUDGET = 25     # seconds for the whole ladder, so a turn can't hang
VERIFY_WAIT = 3.0     # seconds to wait for the launched process to show up

# CUSTOMIZE: the strategy ladder per OS, in order. A cached winner jumps the queue.
# "path" runs an executable by bare name, so it is only used for names under [apps].
STRATEGIES = {
    "linux": ["path", "desktop", "flatpak"],
    "mac": ["mac_open", "path"],
    "win": ["path", "apppaths", "appsfolder", "shortcut"],
}

# CUSTOMIZE: [apps] names -> other programs that do the same job, per OS, plus a
# process-name regex used to check that something really started.
ALIASES = {
    "calculator": {
        "linux": ["gnome-calculator", "kcalc", "galculator", "qalculate-gtk", "mate-calc"],
        "win": ["calc", "Calculator"], "mac": ["Calculator"],
        "proc": r"calc|qalculate",
    },
    "browser": {
        "linux": ["firefox", "google-chrome", "chromium", "brave-browser"],
        "win": ["msedge", "chrome", "firefox"], "mac": ["Safari", "Firefox", "Google Chrome"],
        "proc": r"firefox|chrome|chromium|brave|msedge|safari",
    },
    "editor": {
        "linux": ["gnome-text-editor", "gedit", "kate", "mousepad", "xed"],
        "win": ["notepad"], "mac": ["TextEdit"],
        "proc": r"text-edit|gedit|kate|mousepad|xed|notepad|textedit",   # Linux cuts names to 15 chars
    },
    "files": {
        "linux": ["nautilus", "dolphin", "thunar", "nemo", "pcmanfm"],
        "win": ["explorer"], "mac": ["Finder"],
        "proc": r"nautilus|dolphin|thunar|nemo|pcmanfm|explorer|finder",
    },
    "terminal": {
        "linux": ["gnome-terminal", "konsole", "xfce4-terminal", "alacritty", "kitty", "xterm"],
        "win": ["wt", "pwsh", "powershell"], "mac": ["Terminal"],
        "proc": r"terminal|konsole|alacritty|kitty|xterm|pwsh|powershell",
    },
    "settings": {
        "linux": ["gnome-control-center", "systemsettings", "xfce4-settings-manager"],
        "win": ["ms-settings"], "mac": ["System Settings"],
    },
}
# CUSTOMIZE: other words people (and models) use for the names above.
SYNONYMS = {
    "calc": "calculator", "web browser": "browser", "internet": "browser",
    "text editor": "editor", "notepad": "editor", "file manager": "files",
    "file explorer": "files", "explorer": "files", "console": "terminal",
    "command prompt": "terminal", "control panel": "settings",
}
FILLER = re.compile(r"\b(the|a|an|my|app|application|program|please|up)\b", re.I)


@dataclass
class Plan:
    key: str                       # the [apps] / alias name this resolved to
    candidates: list
    strategies: list
    proc: str | None = None
    skip: set = field(default_factory=set)   # (strategy, candidate) pairs not worth running


@dataclass
class Result:
    ok: bool
    key: str
    strategy: str | None = None
    candidate: str | None = None
    verified: bool | None = None   # None = no process pattern to check against
    tried: list = field(default_factory=list)
    reason: str = ""

    def message(self):
        if self.ok:
            seen = "" if self.verified is not False else " (no window seen yet)"
            return f"opened {self.key} ({self.candidate} via {self.strategy}){seen}"
        return f"fallback: {self.reason or 'tried ' + ', '.join(self.tried[-6:])}"


# ── decide ──────────────────────────────────────────────────────────────────
def _os():
    return "win" if IS_WIN else "mac" if IS_MAC else "linux"


def normalize(name):
    return re.sub(r"\s+", " ", FILLER.sub(" ", name.lower())).strip(" .")


FUZZY_CUTOFF = 0.85   # 0.75 let "terminator" (a different program) become "terminal"


def resolve(name):
    """Map what was said onto a known name, in this order: an [apps] key or alias,
    a synonym, the program an [apps] entry runs ("firefox" -> browser, a common
    small-model mistake), then a close spelling ("calculater")."""
    n = normalize(name) or name.strip().lower()
    if not n:
        return n
    apps = SETTINGS.get("apps", {})
    for exact in (n, SYNONYMS.get(n)):
        if exact and (exact in apps or exact in ALIASES):
            return exact
    for key, cmd in apps.items():
        if (program_of(cmd) or "").lower() == n:
            return key
    for key in apps:
        if n in (c.lower() for c in ALIASES.get(key, {}).get(_os(), [])):
            return key
    known = list(apps) + list(ALIASES) + list(SYNONYMS)
    hit = difflib.get_close_matches(n, known, n=1, cutoff=FUZZY_CUTOFF)
    return SYNONYMS.get(hit[0], hit[0]) if hit else n


def allowed(key):
    return key in SETTINGS.get("apps", {}) or SETTINGS.get("fallback_any", False)


def program_of(cmd):
    """'firefox --new-window' -> 'firefox', 'open -a Safari' -> 'Safari',
    'cmd /c start msedge' -> 'msedge', 'C:\\x\\app.exe' -> 'app'."""
    try:
        parts = shlex.split(cmd, posix=not IS_WIN)
    except ValueError:
        return None
    if not parts:
        return None
    parts = [p.strip('"') for p in parts]
    low = [p.lower() for p in parts]
    if low[0] == "open" and "-a" in low[:-1]:
        return parts[low.index("-a") + 1]
    if low[0] in ("cmd", "cmd.exe") and "start" in low[:-1]:
        rest = [p for p in parts[low.index("start") + 1:] if p and not p.startswith("/")]
        return rest[0] if rest else None        # skips the "" window title in `start "" app`
    first = parts[0]
    if "\\" in first:
        return PureWindowsPath(first).stem
    if "/" in first:
        return Path(first).stem
    return first.removesuffix(".exe")


def decide(name, skip=()):
    """A plan for opening `name`, or a Result explaining why there is none.
    skip: (strategy, candidate) pairs already known to fail."""
    key = resolve(name)
    if not allowed(key):
        return Result(False, key, reason=f"'{name}' is not under [apps]")
    listed = key in SETTINGS.get("apps", {})
    alias = ALIASES.get(key, {}) if listed else {}
    raw = []
    if cmd := SETTINGS.get("apps", {}).get(key):
        raw.append(program_of(cmd))
    raw += alias.get(_os(), [])
    raw += [key, key.replace(" ", "-"), key.replace(" ", "")]
    candidates, seen = [], set()
    for c in raw:                   # case-insensitive: Windows and macOS don't care, so neither do we
        if c and SAFE_NAME.match(c) and c.lower() not in seen:
            seen.add(c.lower())
            candidates.append(c)
    if not candidates:
        return Result(False, key, reason="no safe name to try")

    strategies = [s for s in STRATEGIES[_os()] if listed or s != "path"]
    plan = Plan(key, candidates, strategies, alias.get("proc"), set(skip))
    won = _cache().get(key, {})               # learned order: last winner first
    for attr, value in (("strategies", won.get("strategy")), ("candidates", won.get("candidate"))):
        items = getattr(plan, attr)
        # case-insensitive, like the de-duplication above ("calculator" vs "Calculator")
        hit = next((x for x in items if value and x.lower() == value.lower()), None)
        if hit:
            items.remove(hit)
            items.insert(0, hit)
    return plan


# ── run ─────────────────────────────────────────────────────────────────────
def _script(strategy):
    return SCRIPTS / ("windows" if IS_WIN else "posix") / (strategy + (".ps1" if IS_WIN else ".sh"))


def _command(script, arg):
    if IS_WIN:
        # pwsh 7 if installed, else Windows PowerShell 5.1, which every Windows 10/11 has.
        exe = shutil.which("pwsh") or shutil.which("powershell") or "powershell"
        return [exe, "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                "-File", str(script), arg]
    return [shutil.which("bash") or "/bin/sh", str(script), arg]


def _exec(script, arg, timeout=STEP_TIMEOUT):
    quiet = subprocess.DEVNULL
    try:
        return subprocess.run(_command(script, arg), stdin=quiet, stdout=quiet, stderr=quiet,
                              timeout=timeout, creationflags=0x08000000 if IS_WIN else 0).returncode
    except subprocess.TimeoutExpired:
        return FAILED
    except OSError:
        return NOT_FOUND


def verify(proc, wait=None):
    """Did a process matching `proc` appear? None if there's nothing to check."""
    if not proc:
        return None
    deadline = time.monotonic() + (VERIFY_WAIT if wait is None else wait)
    while True:
        if _exec(_script("verify"), proc, timeout=5) == OK:
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.4)


def run(plan):
    res = Result(False, plan.key)
    started = time.monotonic()
    for strategy in plan.strategies:
        script = _script(strategy)
        if not script.exists():
            continue
        for cand in plan.candidates:
            if (strategy, cand) in plan.skip:
                continue
            if time.monotonic() - started > TOTAL_BUDGET:
                res.reason = "ran out of time"
                return res
            code = _exec(script, cand)
            res.tried.append(f"{strategy}:{cand}")
            if code != OK:
                continue
            res.ok, res.strategy, res.candidate = True, strategy, cand
            res.verified = verify(plan.proc)
            if res.verified is not False:
                _remember(plan.key, strategy, cand)
            return res
    res.reason = f"nothing worked ({len(res.tried)} tries)"
    return res


def launch(name, skip=()):
    plan = decide(name, skip)
    return plan if isinstance(plan, Result) else run(plan)


# ── rescue: the user asked to open something and the model didn't ──────────
INTENT = re.compile(r"(?:(?:please|pls|can you|could you|would you|will you|go ahead and),?\s+)*"
                    r"(?:open|launch|start|run|bring up|fire up|pull up)\s+(.+?)"
                    r"(?:,?\s+(?:please|pls|for me|now))*", re.I)


def intent(text):
    """'open the calculator please' -> 'calculator'. Plain one-program requests only;
    anything multi-step or web-shaped is left to the model."""
    m = INTENT.fullmatch(text.strip().rstrip(".!?"))
    if not m or re.search(r"\b(and|then|website|site|tab|http)\b|\.\w{2,}", m.group(1), re.I):
        return None
    key = resolve(m.group(1))
    return key if allowed(key) else None


# ── what worked last time (shared by every window) ──────────────────────────
def _cache_path():
    return state_dir() / "fallback.json"


def _cache():
    try:
        return json.loads(_cache_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _remember(key, strategy, candidate):
    data = _cache()
    data[key] = {"strategy": strategy, "candidate": candidate}
    path = _cache_path()
    tmp = path.with_name(f"fallback.{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        os.replace(tmp, path)          # atomic, so another window never reads half a file
    except OSError:
        pass
