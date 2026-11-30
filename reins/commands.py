"""Slash commands typed into the chat box.

    @command("hello", "NAME")
    def _hello(app, arg):
        '''say hello (this docstring is the /help text)'''
        app.note(f"hello {arg}")
        return "said hello"          # optional: shown in the status bar
"""
import time

from .config import ConfigError, load_config
from .coord import read_log
from .tools import SETTINGS

COMMANDS = {}


def command(name, usage=""):
    """Register a /command. The function gets (app, arg) and may return a status string."""
    def wrap(fn):
        COMMANDS[name] = (fn, usage, fn.__doc__ or "")
        return fn
    return wrap


@command("help")
def _help(app, arg):
    """list commands"""
    for name, (_, usage, doc) in COMMANDS.items():
        app.note(f"/{name} {usage}".ljust(18) + doc)
    app.note("@name message".ljust(18) + "send one message to another agent")


@command("agents")
def _agents(app, arg):
    """list this window's agents"""
    for a in app.agents.values():
        app.note(f"{'*' if a.name == app.current else ' '} {a.name:<12} {a.model}")


@command("use", "NAME")
def _use(app, arg):
    """switch the active agent"""
    if arg not in app.agents:
        return f"unknown agent '{arg}'"
    app.current = arg
    app.instance.update(agent=arg)
    app.warm(app.agent)                 # load its model now, not on your first message


@command("tools")
def _tools(app, arg):
    """list the active agent's tools and the programs it can open"""
    for name in app.tool_names(app.agent) or ["(none - chat only)"]:
        app.note(name)
    app.note("programs: " + (", ".join(SETTINGS["apps"]) or "none"))


@command("peers")
def _peers(app, arg):
    """list every Reins window running on this computer"""
    for p in sorted([app.instance.info, *app.instance.peers()], key=lambda p: p["n"]):
        me = " (this window)" if p["n"] == app.instance.n else ""
        age = int(time.time() - p.get("since", time.time())) // 60
        app.note(f"Reins {p['n']:<2} {p['color']:<8} {p['agent']:<10} {p['status']:<22} {age}m{me}")


@command("log")
def _log(app, arg):
    """show recent actions from every window"""
    for line in read_log(int(arg) if arg.isdigit() else 15) or ["(no activity yet)"]:
        app.note(line)


@command("system")
def _system(app, arg):
    """show the active agent's system prompt"""
    app.note(app.agent.system)


@command("reset")
def _reset(app, arg):
    """clear the active agent's memory"""
    app.agent.history.clear()
    return f"{app.current}: history cleared"


@command("clear")
def _clear(app, arg):
    """clear the screen transcript"""
    app.transcript.clear()


@command("reload")
def _reload(app, arg):
    """re-read the config file (clears all agent memory)"""
    try:
        app.agents = load_config(app.config_path)
    except ConfigError as e:
        return f"reload failed: {e}"
    app.current = app.current if app.current in app.agents else next(iter(app.agents))
    return "config reloaded"


@command("quit")
def _quit(app, arg):
    """exit"""
    raise SystemExit
