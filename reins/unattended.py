"""Unattended mode (experimental): work on one task with nobody to answer.

    reins --unattended "open the editor, then search the web for markdown tables"

Small models have small context windows, so a long task can't keep its whole
conversation. Each step sends only:

    system prompt + unattended rules
    TASK + MEM block      what the model needs to know about everything before
    the last few steps    in full

The MEM block is written for the model, not for people: the model's own notes
(saved with note()) and one short line per past action. See docs/unattended.md.

Every run is logged to <state folder>/runs/<id>/ so a run that went wrong can be
looked at afterwards: the exact messages sent at each step (trace.jsonl), the
memory after each step (memory.jsonl) and a summary (meta.json). Only the newest
`keep_runs` runs are kept, plus any you pin:

    reins --runs                 list runs
    reins --runs show ID         step-by-step timeline (add --full for every prompt)
    reins --runs pin ID          keep a run past the limit (unpin ID undoes it)
"""
import json
import os
import secrets
import shutil
import time

from .agent import strip_think
from .backend import stream_chat, text_calls
from .coord import INPUT, log_event, state_dir
from .tools import SETTINGS

RULES = (
    "You are running UNATTENDED: nobody will read your messages or answer questions until you finish. "
    "Work toward the TASK one step at a time using tools. Older messages are deleted; the MEM block is "
    "all you keep. MEM lines: N = your notes, L = what you already did (step:call>result). Before "
    "anything you'll need later scrolls away, save it with note(). Don't repeat steps L shows as done. "
    "When the whole task is done, call done(summary). If it can't be done, call give_up(reason)."
)

# The harness's own tools. They aren't in the registry, so interactive agents never see them.
OWN_TOOLS = [
    {"type": "function", "function": {
        "name": "note", "description": "Save a short fact to your memory for later steps.",
        "parameters": {"type": "object", "properties": {"text": {"type": "string", "description": "the fact"}},
                       "required": ["text"]}}},
    {"type": "function", "function": {
        "name": "done", "description": "The whole task is finished. Ends the run.",
        "parameters": {"type": "object", "properties": {"summary": {"type": "string",
                       "description": "what you did, and the answer if the task asked for one"}},
                       "required": ["summary"]}}},
    {"type": "function", "function": {
        "name": "give_up", "description": "The task can't be done. Ends the run.",
        "parameters": {"type": "object", "properties": {"reason": {"type": "string"}}, "required": ["reason"]}}},
]
NUDGE = "Continue the TASK with a tool. Call done(summary) if it's finished."
NOTE_CAP, NOTE_LEN, LOG_CAP, RESULT_LEN = 12, 120, 10, 40


# ── memory ──────────────────────────────────────────────────────────────────
class Memory:
    """What survives between steps when the messages don't. Deliberately terse:
    every token here is a token the model can't spend on the task."""

    def __init__(self, task, max_steps):
        self.task, self.max_steps = task, max_steps
        self.step, self.notes, self.log = 0, [], []
        self.dropped_notes = self.folded_log = 0

    def add_note(self, text):
        text = " ".join(str(text).split())[:NOTE_LEN]
        if not text or text in self.notes:
            return "already noted" if text else "error: empty note"
        self.notes.append(text)
        if len(self.notes) > NOTE_CAP:
            self.notes.pop(0)
            self.dropped_notes += 1
        return "noted"

    def add_log(self, name, args, result):
        arg = ",".join(" ".join(str(v).split())[:30] for v in args.values())
        res = " ".join(result.split())[:RESULT_LEN]
        self.log.append(f"{self.step}:{name}({arg})>{res}")
        if len(self.log) > LOG_CAP:
            self.log.pop(0)
            self.folded_log += 1

    def render(self, elapsed):
        lines = [f"TASK: {self.task}", f"MEM s={self.step}/{self.max_steps} t={elapsed:.0f}s"]
        if self.notes:
            lines.append("N: " + " ".join(f"{i}|{n}" for i, n in enumerate(self.notes, 1)))
        if self.dropped_notes:
            lines.append(f"N-dropped: {self.dropped_notes} oldest")
        if self.log:
            lines.append("L: " + " ; ".join(self.log))
        if self.folded_log:
            lines.append(f"L-folded: {self.folded_log} older actions")
        return "\n".join(lines)

    def snapshot(self):
        return {"step": self.step, "notes": list(self.notes), "log": list(self.log),
                "dropped_notes": self.dropped_notes, "folded_log": self.folded_log}


# ── the run log (transient: only the newest keep_runs survive) ──────────────
def runs_dir():
    d = state_dir() / "runs"
    d.mkdir(exist_ok=True)
    return d


def all_runs():
    """Run folders, oldest first. Names start with the time, so name order is time order."""
    return sorted((p for p in runs_dir().iterdir() if (p / "meta.json").exists()), key=lambda p: p.name)


def prune(keep):
    """Delete the oldest runs beyond `keep`. Pinned runs don't count and are never deleted."""
    unpinned = [p for p in all_runs() if not (p / "pinned").exists()]
    for p in unpinned[:max(0, len(unpinned) - keep)]:
        shutil.rmtree(p, ignore_errors=True)


def scrub(messages):
    """Screenshots would make the log huge; keep only their size."""
    out = []
    for m in messages:
        if isinstance(m.get("content"), list):
            parts = [p if p.get("type") != "image_url" else
                     {"type": "image", "bytes": len(p["image_url"]["url"]) * 3 // 4} for p in m["content"]]
            m = {**m, "content": parts}
        out.append(m)
    return out


class RunLog:
    def __init__(self, task, agent):
        prune(max(0, SETTINGS["keep_runs"] - 1))        # make room for this one
        self.id = time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(2)
        self.dir = runs_dir() / self.id
        self.dir.mkdir()
        self.meta = {"id": self.id, "task": task, "agent": agent.name, "model": agent.model,
                     "started": time.time(), "settings": {k: SETTINGS[k] for k in (
                         "max_steps", "context_steps", "unattended_timeout", "fallback", "rescue")},
                     "outcome": "running", "steps": 0}
        self.write_meta()

    def write_meta(self):
        tmp = self.dir / "meta.json.tmp"
        tmp.write_text(json.dumps(self.meta, indent=1), encoding="utf-8")
        os.replace(tmp, self.dir / "meta.json")

    def event(self, kind, step, **data):
        with open(self.dir / "trace.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps({"t": round(time.time(), 3), "s": step, "k": kind, **data}) + "\n")

    def memory(self, mem):
        with open(self.dir / "memory.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(mem.snapshot()) + "\n")

    def finish(self, outcome, summary, steps):
        self.meta.update(outcome=outcome, summary=summary, steps=steps, ended=time.time())
        self.write_meta()


# ── the loop ────────────────────────────────────────────────────────────────
def window(steps, n):
    """The last n steps' messages. Cutting at step boundaries keeps every tool result
    next to the call that asked for it, which servers require."""
    return [m for step in steps[-n:] for m in step] if n > 0 else []


def call_signature(calls):
    return json.dumps([(c["name"], c["args"]) for c in calls], sort_keys=True)


class Unattended:
    def __init__(self, app, agent, task, say=print):
        self.app, self.agent, self.task, self.say = app, agent, task, say
        self.max_steps = SETTINGS["max_steps"]
        self.mem = Memory(task, self.max_steps)
        self.steps = []                                  # each step: list of messages
        self.log = RunLog(task, agent)

    def tool_names(self):
        return [t for t in self.app.tool_names(self.agent) if t not in ("note", "done", "give_up")]

    def messages(self, elapsed):
        system = self.agent.messages()[0]
        system = {**system, "content": system["content"].replace(" /no_think", "") + "\n\n" + RULES +
                  (" /no_think" if self.agent.think is False else "")}
        msgs = [system, {"role": "user", "content": self.mem.render(elapsed)}]
        msgs += window(self.steps, SETTINGS["context_steps"])
        if msgs[-1]["role"] == "assistant":             # the model just talked; prompt it on
            msgs.append({"role": "user", "content": NUDGE})
        return msgs

    def ask_model(self, msgs):
        reply, calls = "", []
        for kind, value in stream_chat(self.agent, self.tool_names(), msgs, OWN_TOOLS):
            if kind == "text":
                reply += value
            elif kind == "done":
                calls = value
        return reply, calls or text_calls(reply)

    def run_tool(self, call):
        try:
            args = json.loads(call["args"] or "{}")
            args = args if isinstance(args, dict) else {}
        except json.JSONDecodeError:
            args = {}
        name = call["name"]
        if name == "note":
            return name, args, self.mem.add_note(args.get("text", ""))
        if name in ("done", "give_up"):
            return name, args, "ok"
        if name not in self.tool_names():
            return name, args, f"error: no tool named '{name}'"
        result, _ = self.app.run_call(self.agent, name, args)
        return name, args, result.text

    def run(self):
        """Returns (outcome, summary). outcome: done, gave_up, stalled, looping, max_steps, timeout, error."""
        started, idle, repeats, last_sig = time.monotonic(), 0, 0, None
        log_event(self.app.instance, self.agent.name, f"unattended start {self.log.id}")
        outcome, summary = "max_steps", ""
        try:
            while self.mem.step < self.max_steps:
                elapsed = time.monotonic() - started
                if elapsed > SETTINGS["unattended_timeout"]:
                    outcome = "timeout"
                    break
                self.mem.step += 1
                n = self.mem.step
                self.app.instance.update(status=f"unattended step {n}/{self.max_steps}")
                msgs = self.messages(elapsed)
                self.log.event("request", n, messages=scrub(msgs), tools=self.tool_names())
                t0 = time.monotonic()
                reply, calls = self.ask_model(msgs)
                self.log.event("reply", n, text=reply, calls=calls, seconds=round(time.monotonic() - t0, 2))
                msg = {"role": "assistant", "content": strip_think(reply)}
                if calls:
                    msg["tool_calls"] = [{"id": c["id"] or f"s{n}c{i}", "type": "function",
                                          "function": {"name": c["name"], "arguments": c["args"] or "{}"}}
                                         for i, c in enumerate(calls)]
                step = [msg]
                if not calls:
                    idle += 1
                    self.mem.add_log("-", {}, "text: " + strip_think(reply))
                    self.say(f"  {n:>3}  (no tool) {strip_think(reply)[:70]}")
                    self.steps.append(step)
                    self.log.memory(self.mem)
                    if idle >= 3:
                        outcome = "stalled"
                        break
                    continue
                idle = 0
                sig = call_signature(calls)
                repeats = repeats + 1 if sig == last_sig else 0
                last_sig = sig
                finished = None
                try:
                    for i, c in enumerate(calls):
                        name, args, result = self.run_tool(c)
                        self.log.event("tool", n, name=name, args=args, result=result)
                        step.append({"role": "tool", "tool_call_id": msg["tool_calls"][i]["id"],
                                     "name": name, "content": result})
                        self.say(f"  {n:>3}  {name}({', '.join(map(str, args.values()))[:50]}) -> {result[:60]}")
                        if name in ("done", "give_up"):
                            finished = (name, args.get("summary") or args.get("reason") or "")
                            break
                        if name != "note":
                            self.mem.add_log(name, args, result)
                finally:
                    INPUT.release()                      # the mouse is leased per step, like a turn
                self.steps.append(step)
                self.log.memory(self.mem)
                if finished:
                    outcome = "done" if finished[0] == "done" else "gave_up"
                    summary = finished[1]
                    break
                if repeats >= 2:                         # the same calls three steps running
                    outcome = "looping"
                    break
        except KeyboardInterrupt:
            outcome, summary = "interrupted", ""
        except Exception as e:                           # server errors and the like
            outcome, summary = "error", str(e)
            self.log.event("error", self.mem.step, error=str(e))
        finally:
            INPUT.release()
        self.log.finish(outcome, summary, self.mem.step)
        log_event(self.app.instance, self.agent.name, f"unattended {outcome} {self.log.id} after {self.mem.step}")
        self.app.instance.update(status="idle")
        return outcome, summary


def start(app, task):
    """Run one unattended task from the command line. Returns the process exit code."""
    if SETTINGS["confirm"]:
        print("reins: confirm = true asks before every tool call, and unattended mode has nobody to ask.\n"
              "Set confirm = false for unattended runs (or use a separate config).")
        return 2
    agent = app.agent
    runner = Unattended(app, agent, task)
    print(f"unattended run {runner.log.id} · {agent.name} ({agent.model}) · up to {runner.max_steps} steps")
    outcome, summary = runner.run()
    print(f"{outcome} after {runner.mem.step} steps" + (f": {summary}" if summary else ""))
    print(f"log: {runner.log.dir}   (reins --runs show {runner.log.id})")
    return 0 if outcome == "done" else 1


# ── reins --runs ────────────────────────────────────────────────────────────
def find(run_id):
    hits = [p for p in all_runs() if p.name == run_id or p.name.endswith(run_id) or p.name.startswith(run_id)]
    if len(hits) != 1:
        raise SystemExit(f"reins: {'no run' if not hits else 'more than one run'} matches '{run_id}'")
    return hits[0]


def read_jsonl(path):
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def list_runs():
    runs = all_runs()
    if not runs:
        return "no unattended runs yet"
    rows = []
    for p in reversed(runs):
        m = json.loads((p / "meta.json").read_text(encoding="utf-8"))
        pin = " pinned" if (p / "pinned").exists() else ""
        rows.append(f"{m['id']}  {m['outcome']:<10} {m['steps']:>3} steps  {m['model']:<14} {m['task'][:50]}{pin}")
    return "\n".join(rows) + f"\n\nkept: newest {SETTINGS['keep_runs']} + pinned · folder: {runs_dir()}"


def show(run_id, full=False):
    p = find(run_id)
    meta = json.loads((p / "meta.json").read_text(encoding="utf-8"))
    mems = {m["step"]: m for m in read_jsonl(p / "memory.jsonl")}
    out = [f"run {meta['id']} · {meta['agent']} ({meta['model']}) · {meta['outcome']} after {meta['steps']} steps",
           f"task: {meta['task']}"]
    if meta.get("summary"):
        out.append(f"result: {meta['summary']}")
    prev_notes = []
    for e in read_jsonl(p / "trace.jsonl"):
        if e["k"] == "request":
            out.append(f"\n── step {e['s']} · sent {len(e['messages'])} messages, "
                       f"~{len(json.dumps(e['messages'])) // 4} tokens")
            if full:
                for m in e["messages"]:
                    out.append(f"   [{m['role']}] {str(m.get('content'))[:2000]}")
        elif e["k"] == "reply":
            if text := strip_think(e["text"]):
                out.append(f"   model: {text[:300]}")
            for c in e["calls"]:
                out.append(f"   call:  {c['name']}({c['args']})")
            out.append(f"   ({e['seconds']}s)")
        elif e["k"] == "tool":
            out.append(f"   → {e['name']}: {e['result'][:200]}")
            if e["s"] in mems:
                notes = mems[e["s"]]["notes"]
                for n in notes:
                    if n not in prev_notes:
                        out.append(f"   + memory note: {n}")
                prev_notes = list(notes)
        elif e["k"] == "error":
            out.append(f"   ERROR: {e['error']}")
    if mems:
        last = mems[max(mems)]
        out.append(f"\nfinal memory: {len(last['notes'])} notes, {len(last['log'])} log lines "
                   f"({last['dropped_notes']} notes dropped, {last['folded_log']} log lines folded)")
    return "\n".join(out)


def runs_command(args):
    """reins --runs [show ID [--full] | pin ID | unpin ID]"""
    if not args:
        return list_runs()
    cmd, rest = args[0], args[1:]
    if cmd == "show" and rest:
        return show(rest[0], full="--full" in rest)
    if cmd in ("pin", "unpin") and rest:
        p = find(rest[0])
        if cmd == "pin":
            (p / "pinned").touch()
        else:
            (p / "pinned").unlink(missing_ok=True)
        return f"{cmd}ned {p.name}"
    raise SystemExit("usage: reins --runs [show ID [--full] | pin ID | unpin ID]")
