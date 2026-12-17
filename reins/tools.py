"""Tools the model can call, and the three built-in ones.

Adding a tool is one decorated function. Its docstring becomes the description
the model reads, and its type hints become the parameter schema:

    @tool
    def greet(name: Annotated[str, "who to greet"], loud: bool = False):
        '''Say hello to someone.'''
        return f"HELLO {name}!" if loud else f"hello {name}"

Put your own tools in a plugin file (see docs/plugins.md) instead of here, so
upgrading Reins never overwrites them.
"""
import inspect
import os
import shlex
import subprocess
import urllib.parse
import webbrowser
from dataclasses import dataclass, field
from typing import Annotated, get_type_hints

# CUSTOMIZE: defaults for new settings go here. The config's [reins] and
# [tools] tables are layered on top of these every time it is (re)loaded.
DEFAULT_SETTINGS = {
    "plugins": [],                                # plugin files or modules to import
    "color": None,                                # this window's color; None = pick a free one
    "apps": {},                                   # name -> command that open_app may run
    "search_url": "https://duckduckgo.com/?q={}",
    "confirm": False,                             # ask y/N before every tool call
    "max_tool_rounds": 4,                         # stops a small model looping on tools
    "input_timeout": 120,                         # seconds to wait for another window's mouse turn
    # fallback launcher (see docs/fallback.md)
    "fallback": True,                             # if an [apps] command fails, try template scripts
    "fallback_any": False,                        # true = fallback may open programs NOT under [apps]
    "rescue": True,                               # "open X" but the model didn't call open_app: do it
    "launch_check": 0.25,                         # seconds to watch a launch for an instant crash; 0 = off
    # unattended mode (experimental, see docs/unattended.md)
    "max_steps": 30,                              # steps before an unattended run stops
    "context_steps": 3,                           # past steps sent in full; older ones live in MEM only
    "unattended_timeout": 900,                    # seconds before an unattended run stops
    "keep_runs": 5,                               # run logs kept (plus pinned ones); older are deleted
    # speed (see docs/performance.md)
    "warm_up": True,                              # load the model in the background at startup
    "quick_finish": True,                         # after simple actions, skip the model's "Done!" reply
    "max_turns": 20,                              # past this, drop the oldest half of the history
    "shortcuts": False,                           # "open calculator" runs instantly, no model (exact phrases)
    "show_timing": True,                          # "1.8s · first token 0.9s · ~40 tok/s" in the status bar
}
SETTINGS = dict(DEFAULT_SETTINGS)

TOOLS = {}
QUICK = set()     # tools whose result is a complete answer (see quick_finish)


@dataclass
class ToolResult:
    """Return this instead of a string when a tool produces images (e.g. a screenshot)."""
    text: str
    images: list = field(default_factory=list)    # PNG bytes; shown to agents with vision = true


def tool(fn=None, *, quick=False):
    """Register a function as a tool the model can call.

    quick=True marks a fire-and-forget action (launch something, open a page).
    When every tool in a round is quick and succeeds, Reins shows the result
    itself instead of asking the model to write "Done!" (quick_finish).
    Don't mark tools whose result the model needs to read, like a screenshot.

        @tool                 # normal tool
        @tool(quick=True)     # fire-and-forget action
    """
    def register(f):
        TOOLS[f.__name__] = f
        (QUICK.add if quick else QUICK.discard)(f.__name__)
        return f
    return register(fn) if fn else register


# ── schema building ─────────────────────────────────────────────────────────
JSON_TYPES = {str: "string", int: "integer", float: "number", bool: "boolean"}


def schema(fn):
    """Build the OpenAI tool schema from a function's signature and docstring.

    Annotated[type, "description", extra_fn] -> extra_fn() returns schema extras
    computed at call time, e.g. {"enum": [...]} from the config.
    """
    sig = inspect.signature(fn)
    props, required = {}, []
    for name, hint in get_type_hints(fn, include_extras=True).items():
        if name == "return":
            continue
        base = getattr(hint, "__origin__", hint) if hasattr(hint, "__metadata__") else hint
        prop = {"type": JSON_TYPES.get(base, "string")}
        for meta in getattr(hint, "__metadata__", ()):
            if isinstance(meta, str):
                prop["description"] = meta
            elif callable(meta):
                prop.update(meta())
        props[name] = prop
        if sig.parameters[name].default is inspect.Parameter.empty:
            required.append(name)
    return {"type": "function", "function": {
        "name": fn.__name__, "description": inspect.getdoc(fn),
        "parameters": {"type": "object", "properties": props, "required": required}}}


def _coerce(fn, args):
    """Small models often send "12" for 12 or "true" for True. Fix what we can."""
    hints = get_type_hints(fn)
    out = {}
    for key, value in args.items():
        kind = hints.get(key)
        try:
            if kind is bool and isinstance(value, str):
                value = value.strip().lower() in ("1", "true", "yes", "on")
            elif kind in (int, float) and not isinstance(value, bool):
                value = kind(float(value)) if kind is int else float(value)
        except (TypeError, ValueError):
            pass
        out[key] = value
    return out


def run_tool(name, args):
    """Run a tool and always return a ToolResult. Errors go back to the model as text."""
    if name not in TOOLS:
        return ToolResult(f"error: no tool named {name}")
    fn = TOOLS[name]
    try:
        allowed = inspect.signature(fn).parameters
        result = fn(**_coerce(fn, {k: v for k, v in args.items() if k in allowed}))
    except Exception as e:
        return ToolResult(f"error: {e}")
    return result if isinstance(result, ToolResult) else ToolResult(str(result))


# ── built-in tools ──────────────────────────────────────────────────────────
NOT_LISTED = "other"


def app_names():
    """The model may only pick program names listed under [apps] in the config, or
    "other". Without a way to say "not in the list", small models asked for an unlisted
    program (steam, vlc) pick the closest listed one and open the wrong thing."""
    return {"enum": sorted(SETTINGS["apps"]) + [NOT_LISTED]}


@tool(quick=True)
def open_app(name: Annotated[str, "the program to open", app_names]):
    """Open a program on the user's computer. Use "other" if they ask for one not in the list."""
    key = name.strip().lower()
    if key == NOT_LISTED and NOT_LISTED not in SETTINGS["apps"]:
        return (f"error: that program isn't set up. Tell the user it can't be opened; "
                f"available: {', '.join(SETTINGS['apps']) or 'none'}")
    if key not in SETTINGS["apps"] and SETTINGS["fallback"]:
        # imported here, not at the top: fallback.py imports this module
        from . import fallback
        key = fallback.resolve(name)        # "calc", "firefox", "calculater" -> the [apps] name
    cmd = SETTINGS["apps"].get(key)
    err = _launch(cmd) if cmd else f"unknown program '{name}'. Available: {', '.join(SETTINGS['apps']) or 'none'}"
    if err is None:
        return f"opened {key if key != name.strip().lower() else name}"
    if SETTINGS["fallback"]:
        from . import fallback
        # The [apps] program just failed by that exact name on PATH; don't run it again.
        res = fallback.launch(key, skip={("path", fallback.program_of(cmd))} if cmd else ())
        if res.ok:
            return res.message()
        err += f"; {res.message()}"
    return f"error: {err}"


def _launch(cmd):
    """Start an [apps] command. Returns None if it started, else what went wrong."""
    quiet = subprocess.DEVNULL
    try:
        proc = subprocess.Popen(shlex.split(cmd, posix=os.name != "nt"), stdin=quiet, stdout=quiet,
                                stderr=quiet, start_new_session=True)
    except (OSError, ValueError) as e:      # not installed, bad quoting, ...
        return f"can't run '{cmd}': {getattr(e, 'strerror', None) or e}"
    # A program that isn't really there often "starts" and dies at once (a wrapper
    # script, `flatpak run` of a removed app). Watch briefly for that. Launchers that
    # hand off and exit 0 (gtk single-instance apps, `open -a`) still count as opened.
    if wait := SETTINGS["launch_check"]:
        try:
            code = proc.wait(timeout=wait)
        except subprocess.TimeoutExpired:
            return None
        if isinstance(code, int) and code != 0:
            return f"'{cmd}' exited right away (code {code})"
    return None


@tool(quick=True)
def open_url(url: Annotated[str, "the web address, e.g. https://example.com"]):
    """Open a website in the user's web browser."""
    url = url.strip()
    if "://" not in url:
        url = "https://" + url
    if urllib.parse.urlparse(url).scheme not in ("http", "https"):
        return "error: only http and https addresses are allowed"
    webbrowser.open(url)
    return f"opened {url}"


@tool(quick=True)
def web_search(query: Annotated[str, "what to search for"]):
    """Search the web in the user's web browser."""
    webbrowser.open(SETTINGS["search_url"].format(urllib.parse.quote_plus(query)))
    return f"searched the web for {query}"
