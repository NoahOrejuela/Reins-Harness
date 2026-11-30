"""Shortcuts: exact phrases that run a tool instantly, without asking the model.

Off by default. Turn on with `shortcuts = true` under [reins].

Matching is strict on purpose: the WHOLE message must fit a pattern, and
"open X" only fires when X is one of the names under [apps]. So
"open the calculator" runs instantly, while "open a discussion about cats"
still goes to the model.
"""
import re

from .tools import SETTINGS

# CUSTOMIZE: (pattern, tool, argument name). Tried in order; group 1 is the argument.
SHORTCUTS = [
    (r"(?:open|launch|start|run)\s+(?:the\s+|my\s+)?(.+?)(?:\s+app)?", "open_app", "name"),
    (r"(?:go\s+to|open|visit)\s+(\S+\.[a-z]{2,}\S*)", "open_url", "url"),
    (r"(?:search(?:\s+the\s+web)?|google)(?:\s+for)?\s+(.+)", "web_search", "query"),
]
_COMPILED = [(re.compile(p, re.I), t, a) for p, t, a in SHORTCUTS]


def match(text, allowed_tools):
    """Return (tool_name, args) if the whole message is a shortcut, else None."""
    text = text.strip().rstrip(".!")
    for pattern, tool_name, arg in _COMPILED:
        m = pattern.fullmatch(text)
        if not m or tool_name not in allowed_tools:
            continue
        value = m.group(1).strip()
        if tool_name == "open_app" and value.lower() not in SETTINGS["apps"]:
            continue                        # not a listed program: maybe it's a website
        return tool_name, {arg: value}
    return None
