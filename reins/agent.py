"""An agent: one model + one system prompt + its own conversation memory."""
import re
from dataclasses import dataclass, field


@dataclass
class Agent:
    # CUSTOMIZE: a new per-agent setting is one line here. The config loader picks
    # up every field automatically, so `my_field = ...` in agents.toml just works.
    name: str
    model: str
    system: str = "You are a helpful assistant."
    endpoint: str = "http://localhost:11434/v1"   # any OpenAI-compatible server
    api_key: str = "none"
    think: bool | None = None   # Qwen3 only: False adds /no_think, None leaves the prompt alone
    vision: bool = False        # True = the model accepts screenshots (e.g. Qwen3-VL)
    color: str | None = None    # name ("cyan") or ANSI code ("36"); None = this window's color
    tools: list | None = None   # tool names this agent may use; None = all, [] = chat only
    params: dict = field(default_factory=dict)   # every unknown config key, sent as-is to the server
    history: list = field(default_factory=list)

    def messages(self):
        """The full message list sent to the model for the next turn."""
        system = self.system + (" /no_think" if self.think is False else "")
        return [{"role": "system", "content": system}, *self.history]

    def turn_starts(self):
        """Indexes of messages the user typed (not tool results or screenshots).

        A screenshot message always follows a tool result, so a user message
        that follows an assistant message (or opens the history) is a real turn.
        """
        h = self.history
        return [i for i, m in enumerate(h)
                if m["role"] == "user" and (i == 0 or h[i - 1]["role"] == "assistant")]

    def trim(self, max_turns):
        """Before a new turn: if history is full, drop the oldest half in one go.

        Dropping a big chunk now and then, rather than one turn every time,
        keeps the start of the prompt unchanged for many turns in a row. The
        server can then reuse its cache instead of re-reading the whole history.
        """
        starts = self.turn_starts()
        if not max_turns or len(starts) < max_turns:
            return
        keep = max_turns // 2
        del self.history[: starts[-keep] if keep else len(self.history)]


THINK_RE = re.compile(r"<think>.*?(?:</think>|$)\s*", re.S)
CALL_RE = re.compile(r"<tool_call>.*?(?:</tool_call>|$)\s*", re.S)


def strip_think(text):
    """Remove Qwen3 reasoning blocks, including one that is still streaming."""
    return THINK_RE.sub("", text).strip()


def clean(text):
    """What the user sees: no reasoning and no raw tool-call markup."""
    return CALL_RE.sub("", strip_think(text)).strip()
