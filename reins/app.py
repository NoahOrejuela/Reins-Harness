"""The main loop: read input, ask the model, run its tools, repeat."""
import argparse
import base64
import json
import re
import sys
import threading
import time

from . import __version__, fallback, shortcuts
from .agent import clean, strip_think
from .backend import stream_chat, text_calls, warm_up
from .commands import COMMANDS
from .config import ConfigError, find_config, init_config, load_config
from .coord import CONTEXT, INPUT, Instance, ansi, log_event
from .tools import NOT_LISTED, QUICK, SETTINGS, TOOLS, ToolResult, run_tool
from .ui import Box

READY = "/help for commands"
# A message that asks for more than one thing. Quick finish would end the turn after
# the first simple action ("open the browser" of "open the browser and go to github"),
# so for these the model gets its next call to do the rest.
MULTI = re.compile(r"\b(and|then|after that|afterwards|also|plus)\b|;", re.I)


def sentence(text):
    """'opened calculator' -> 'Opened calculator.'"""
    text = text.strip()
    return text[:1].upper() + text[1:] + ("" if text.endswith((".", "!", "?")) else ".")


class App:
    def __init__(self, config_path, start_agent=None, color=None):
        self.config_path = config_path
        self.agents = load_config(config_path)
        if start_agent and start_agent not in self.agents:
            raise ConfigError(f"no agent named '{start_agent}'. Have: {', '.join(self.agents)}")
        self.current = start_agent or next(iter(self.agents))
        self.transcript = []            # (speaker, text, ansi color) - display only, never sent to models
        self.box = Box()
        self.status = READY
        self.instance = Instance().register(self.current, color or SETTINGS.get("color"))
        CONTEXT.update(instance=self.instance.n, color=self.instance.color)
        INPUT.on_wait = self._waiting_for_input
        self.stats = {}                 # timing for the current turn (see timing())
        self.warm_thread = None
        self.warm(self.agent)

    # ── small helpers ────────────────────────────────────────────────────────
    @property
    def agent(self):
        return self.agents[self.current]

    @staticmethod
    def tool_names(agent):
        return list(TOOLS) if agent.tools is None else agent.tools

    def color_of(self, agent):
        return ansi(agent.color or self.instance.color)

    def note(self, text):
        self.transcript.append(("·", text, "90"))

    def draw(self):
        a = self.agent
        others = len(self.instance.peers())
        status = self.status + (f" · {others} other window{'s' * (others > 1)}" if others else "")
        self.box.draw(f"Reins {self.instance.n} · {a.name} ({a.model})", self.transcript,
                      status, frame=ansi(self.instance.color))

    def _waiting_for_input(self, holder):
        self.status = f"waiting: {holder}"
        self.instance.update(status="waiting for mouse")
        self.draw()

    # ── speed helpers (docs/performance.md) ──────────────────────────────────
    def warm(self, agent):
        """Load the agent's model in the background so the first reply is fast."""
        if not SETTINGS["warm_up"]:
            return

        def run():
            try:
                warm_up(agent, self.tool_names(agent))
            except Exception:
                pass                    # no server yet? the first real message will say so
        self.warm_thread = threading.Thread(target=run, daemon=True)
        self.warm_thread.start()

    def timing(self, started):
        """'2.1s · first token 0.8s · ~38 tok/s'. Tokens are counted as streamed pieces,
        which is one token per piece on Ollama and llama.cpp, hence the '~'."""
        s = self.stats
        parts = [f"{time.monotonic() - started:.1f}s"]
        if s.get("first"):
            parts.append(f"first token {s['first'] - started:.1f}s")
        if s.get("pieces", 0) > 1 and s.get("gen", 0) > 0:
            parts.append(f"~{s['pieces'] / s['gen']:.0f} tok/s")
        return " · ".join(parts)

    # ── one model turn ───────────────────────────────────────────────────────
    def stream_reply(self, agent):
        """Stream one reply into the box. Returns (raw_text, tool_calls)."""
        color = self.color_of(agent)
        self.transcript.append((agent.name, "…", color))
        reply, calls, last_draw, first, latest, pieces = "", [], 0.0, None, None, 0
        for kind, value in stream_chat(agent, self.tool_names(agent)):
            if kind == "done":
                calls = value
                break
            latest = time.monotonic()
            first = first or latest
            pieces += 1
            if kind == "text":
                reply += value
                if latest - last_draw > 0.05:             # throttle redraws
                    self.transcript[-1] = (agent.name, clean(reply) or "…", color)
                    self.draw()
                    last_draw = latest
        if first:                                         # feed the timing readout
            self.stats.setdefault("first", first)
            self.stats["pieces"] = self.stats.get("pieces", 0) + pieces
            self.stats["gen"] = self.stats.get("gen", 0.0) + (latest - first)
        calls = calls or text_calls(reply)
        if shown := clean(reply):
            self.transcript[-1] = (agent.name, shown, color)
        else:
            self.transcript.pop()                         # tool-only turn: no empty bubble
        return reply, calls

    def run_call(self, agent, name, args):
        """Run one tool, asking first if confirm is on. Returns (ToolResult, succeeded)."""
        shown = f"{name}({', '.join(map(str, args.values()))})"
        self.instance.update(status=f"running {name}")
        if SETTINGS["confirm"]:
            self.draw()
            if input(f"run {shown}? [y/N] ").strip().lower() != "y":
                result = ToolResult("the user declined")
                self.transcript.append(("⚙", f"{shown} → {result.text}", "90"))
                return result, False
        result = run_tool(name, args)
        self.transcript.append(("⚙", f"{shown} → {result.text}", "90"))
        log_event(self.instance, agent.name, f"{shown} -> {result.text[:80]}")
        return result, not result.text.startswith("error")

    def call_tool(self, agent, call, n):
        """Run a tool call from the model. Returns (tool message, images, succeeded, text)."""
        try:
            args = json.loads(call["args"] or "{}")
            args = args if isinstance(args, dict) else {}
        except json.JSONDecodeError:
            args = {}
        result, ok = self.run_call(agent, call["name"], args)
        text, images = result.text, result.images
        if images and not agent.vision:
            text += " (image not shown: this agent has vision = false)"
            images = []
        message = {"role": "tool", "tool_call_id": call["id"] or f"call_{n}",
                   "name": call["name"], "content": text}
        return message, images, ok, result.text

    @staticmethod
    def attach_images(agent, images):
        """Show the model the newest screenshot(s); drop older ones to save memory."""
        for m in agent.history:
            if m["role"] == "user" and isinstance(m["content"], list):
                m["content"] = "[an older screenshot was removed to save memory]"
        parts = [{"type": "text", "text": "Here is what the tool returned:"}]
        parts += [{"type": "image_url", "image_url": {
            "url": "data:image/png;base64," + base64.b64encode(img).decode()}} for img in images]
        agent.history.append({"role": "user", "content": parts})

    def ask(self, agent, text):
        """Send one user message and run tool calls until the agent is done."""
        agent.trim(SETTINGS["max_turns"])
        start = len(agent.history)
        started, self.stats = time.monotonic(), {}
        CONTEXT["agent"] = agent.name
        agent.history.append({"role": "user", "content": text})
        self.transcript.append(("you", text, "1"))
        self.instance.update(agent=agent.name, status="thinking")
        try:
            finished, tried_open = False, False
            for _ in range(SETTINGS["max_tool_rounds"] + 1):
                reply, calls = self.stream_reply(agent)
                msg = {"role": "assistant", "content": strip_think(reply)}
                if calls:
                    msg["tool_calls"] = [{"id": c["id"] or f"call_{i}", "type": "function",
                                          "function": {"name": c["name"], "arguments": c["args"] or "{}"}}
                                         for i, c in enumerate(calls)]
                agent.history.append(msg)
                if not calls:
                    finished = True
                    break
                images, outcomes = [], []
                for i, c in enumerate(calls):
                    self.resolve_other(c, text)
                    message, imgs, ok, result_text = self.call_tool(agent, c, i)
                    agent.history.append(message)
                    images += imgs
                    outcomes.append((c["name"] in QUICK and ok, result_text))
                    tried_open = tried_open or c["name"] == "open_app"
                if images:
                    self.attach_images(agent, images)
                if SETTINGS["quick_finish"] and not MULTI.search(text) and all(q for q, _ in outcomes):
                    # Simple actions that worked: the results ARE the answer, so
                    # skip a whole model call that would only say "Done!".
                    done = " ".join(sentence(t) for _, t in outcomes)
                    agent.history.append({"role": "assistant", "content": done})
                    self.transcript.append((agent.name, done, self.color_of(agent)))
                    finished = True
                    break
                self.instance.update(status="thinking")
                self.draw()
            if finished and not tried_open:   # if it tried, open_app's own fallback already ran
                self.rescue(agent, text)
            if not finished:
                self.status = "stopped: too many tool calls in a row"
            elif SETTINGS["show_timing"]:
                self.status = self.timing(started)
        except KeyboardInterrupt:
            del agent.history[start:]           # a half-finished turn would confuse the model
            self.status = "interrupted"
        except Exception as e:                  # network / server errors
            del agent.history[start:]
            if self.transcript and self.transcript[-1][1] == "…":
                self.transcript.pop()
            self.transcript.append(("error", str(e), "31"))
        finally:
            INPUT.release()                     # the mouse is free for other windows again
            self.instance.update(status="idle")

    @staticmethod
    def resolve_other(call, text):
        """The model picked "other" (not in the list), but the user's words name a listed
        program another way ("start notepad" -> editor). Open that one instead."""
        if call["name"] != "open_app" or not SETTINGS["rescue"]:
            return
        try:
            name = json.loads(call["args"] or "{}").get("name")
        except (json.JSONDecodeError, AttributeError):
            return
        if name == NOT_LISTED and (key := fallback.intent(text)):
            call["args"] = json.dumps({"name": key})

    def rescue(self, agent, text):
        """The user plainly asked to open a listed program and the model never called
        open_app (it chatted, or picked another tool). Call it for the model, through
        run_call so confirm, the transcript and the activity log still apply."""
        if not SETTINGS["rescue"] or "open_app" not in self.tool_names(agent):
            return
        key = fallback.intent(text)
        if not key:
            return
        result, ok = self.run_call(agent, "open_app", {"name": key})
        if ok:
            done = sentence(result.text)
            agent.history.append({"role": "assistant", "content": done})
            self.transcript.append((agent.name, done, self.color_of(agent)))

    def shortcut(self, agent, text):
        """Run an exact-phrase command without the model. Returns True if it did."""
        hit = shortcuts.match(text, self.tool_names(agent))
        if not hit:
            return False
        started = time.monotonic()
        CONTEXT["agent"] = agent.name
        self.transcript.append(("you", text, "1"))
        result, ok = self.run_call(agent, *hit)
        # Record it so the agent knows what happened if you mention it later.
        agent.trim(SETTINGS["max_turns"])
        agent.history += [{"role": "user", "content": text},
                          {"role": "assistant", "content": sentence(result.text)}]
        self.instance.update(status="idle")
        self.status = f"shortcut, no model · {time.monotonic() - started:.1f}s"
        return True

    # ── input handling ───────────────────────────────────────────────────────
    def handle(self, text):
        if text.startswith("/"):
            name, _, arg = text[1:].partition(" ")
            if name not in COMMANDS:
                return f"unknown command /{name}"
            return COMMANDS[name][0](self, arg.strip())
        target = self.agent
        if text.startswith("@"):
            name, _, rest = text[1:].partition(" ")
            if name not in self.agents:
                return f"unknown agent '{name}'"
            target, text = self.agents[name], rest.strip()
            if not text:
                self.current = name
                self.instance.update(agent=name)
                self.warm(self.agent)
                return
        if SETTINGS["shortcuts"] and self.shortcut(target, text):
            return
        self.ask(target, text)

    def run(self):
        sys.stdout.write("\x1b[2J")
        try:
            while True:
                self.draw()
                self.status = READY
                try:
                    text = input("› ").strip()
                except (EOFError, KeyboardInterrupt):
                    break
                if text:
                    try:
                        self.status = self.handle(text) or self.status
                    except SystemExit:
                        break
        finally:
            INPUT.release()
            self.instance.close()
            print()


def main(argv=None):
    p = argparse.ArgumentParser(prog="reins", description="A tiny desktop-assistant harness for small local models.")
    p.add_argument("config", nargs="?", help="path to agents.toml (default: ./agents.toml, then your user config)")
    p.add_argument("--agent", help="agent to start with")
    p.add_argument("--color", help="this window's color: cyan, magenta, yellow, green, blue or red")
    p.add_argument("--init", action="store_true", help="write a starter agents.toml here and exit")
    p.add_argument("--unattended", metavar="TASK", help="experimental: work on TASK with nobody to answer, then exit")
    p.add_argument("--max-steps", type=int, help="step limit for --unattended (default: max_steps)")
    p.add_argument("--runs", nargs="*", metavar="ARG",
                   help="unattended run logs: list, or show ID, pin ID, unpin ID")
    p.add_argument("--full", action="store_true", help="with --runs show: print every prompt sent")
    p.add_argument("--version", action="version", version=f"reins {__version__}")
    args = p.parse_args(argv)
    try:
        if args.init:
            print(f"wrote {init_config()} - edit [apps] to match your programs, then run: reins")
            return
        if args.runs is not None:              # reading logs needs settings, not a window
            from . import unattended
            try:
                load_config(find_config(args.config))
            except ConfigError:
                pass                            # no config: the defaults are fine for reading
            print(unattended.runs_command(args.runs + (["--full"] if args.full else [])))
            return
        if args.unattended:
            from . import unattended
            app = App(find_config(args.config), args.agent, args.color)
            try:
                if args.max_steps:
                    SETTINGS["max_steps"] = args.max_steps
                sys.exit(unattended.start(app, args.unattended))
            finally:
                app.instance.close()
        App(find_config(args.config), args.agent, args.color).run()
    except ConfigError as e:
        sys.exit(f"reins: {e}")
