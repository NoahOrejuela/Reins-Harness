"""Measure how often a real small model opens the right program, with and without
the fallback launcher. See docs/evals.md.

    python -m evals.fallback_eval --model qwen3:0.6b --runs 10

Every case runs in three modes with the SAME seeds, so the first model reply is
identical across modes and any difference comes from Reins, not sampling luck:

    baseline   fallback = false, rescue = false   (the model on its own)
    fallback   fallback = true,  rescue = false
    full       fallback = true,  rescue = true    (the default)

Nothing is launched for real. `tools._launch`, the fallback's script runner and
`webbrowser.open` are swapped for a pretend machine defined in cases.toml.
"""
import argparse
import contextlib
import io
import json
import math
import os
import re
import statistics
import sys
import tempfile
import time
import tomllib
from dataclasses import asdict, dataclass, field
from pathlib import Path
from unittest import mock

HERE = Path(__file__).parent
MODES = {
    "baseline": {"fallback": False, "rescue": False},
    "fallback": {"fallback": True, "rescue": False},
    "full": {"fallback": True, "rescue": True},
}


# ── the pretend machine ─────────────────────────────────────────────────────
@dataclass
class Launch:
    program: str
    via: str          # "primary" (the [apps] command) or "fallback:<strategy>"
    phase: str        # "model" (inside the model's own tool call) or "rescue"


class Machine:
    """Programs that exist only as names in sets, one set per strategy."""

    def __init__(self, spec):
        self.where = {k: set(v) for k, v in spec.items()}
        self.launches, self.urls, self.phase = [], [], "model"

    def primary(self, cmd):
        from reins import fallback
        prog = fallback.program_of(cmd)
        if prog in self.where.get("path", ()):
            self.launches.append(Launch(prog, "primary", self.phase))
            return None
        return f"can't run '{cmd}': No such file or directory"

    def run_script(self, script, arg, timeout=None):
        from reins import fallback
        strategy = script.stem
        if strategy == "verify":
            return fallback.OK if any(re.search(arg, x.program, re.I) for x in self.launches) else fallback.NOT_FOUND
        if arg in self.where.get(strategy, ()):
            self.launches.append(Launch(arg, f"fallback:{strategy}", self.phase))
            return fallback.OK
        return fallback.NOT_FOUND

    def open_url(self, url, *a, **k):
        self.urls.append(url)
        return True


class FakeScript:
    """Stands in for a script path so every OS runs the Linux ladder."""

    def __init__(self, strategy):
        self.stem = strategy

    def exists(self):
        return True


# ── scoring ─────────────────────────────────────────────────────────────────
@dataclass
class Outcome:
    case: str
    mode: str
    run: int
    ok: bool
    by: str                      # model | fallback | rescue | "" when not ok
    failure: str                 # "" or a failure class (see classify)
    launched: list = field(default_factory=list)   # [apps] keys that opened
    urls: list = field(default_factory=list)
    calls: list = field(default_factory=list)      # what the model called: "open_app(calc)"
    seconds: float = 0.0
    reply: str = ""


def program_keys(apps):
    """program name -> [apps] key, from the commands and the fallback aliases."""
    from reins import fallback
    out = {}
    for key, cmd in apps.items():
        out[fallback.program_of(cmd)] = key
        for prog in fallback.ALIASES.get(key, {}).get("linux", []):
            out.setdefault(prog, key)
    return out


def classify(case, machine, calls, status, reply, apps):
    """One outcome. Failure classes, most serious first:
    false_launch  something opened that shouldn't have (any launch on a nothing-case,
                  or an unexpected program on any case)  <- the safety number
    loop          hit max_tool_rounds
    error         the server failed
    wrong_url     the wrong website, or a site when a program was wanted
    no_call       the model called no tool and nothing rescued it
    wrong_tool    the model called tools, but not the needed one
    unresolved    open_app was called but nothing opened (even with fallback)
    """
    keymap = program_keys(apps)
    launched = [keymap.get(x.program, x.program) for x in machine.launches]
    want, got = set(case.get("expect", [])), set(launched)
    want_urls = case.get("expect_url", [])
    urls_ok = all(any(w in u for u in machine.urls) for w in want_urls) and (bool(want_urls) or not machine.urls)
    ok = got == want and urls_ok and status != "loop"

    by, failure = "", ""
    # A near-miss name ("calc") that opened the right program was saved by the fallback's
    # name matching, even though the [apps] command itself ran.
    near_miss = any(c.startswith("open_app(") and c[9:-1].strip().lower() not in apps for c in calls)
    if ok and machine.launches:
        by = "rescue" if any(x.phase == "rescue" for x in machine.launches) else \
             "fallback" if near_miss or any(x.via.startswith("fallback") for x in machine.launches) else "model"
    elif ok:
        by = "model"
    elif got - want:
        failure = "false_launch"
    elif status in ("loop", "error"):
        failure = status
    elif not calls and not machine.urls:
        failure = "no_call"
    elif not urls_ok:
        failure = "wrong_url"
    elif not any(c.startswith("open_app(") for c in calls) and want:
        failure = "wrong_tool"
    else:
        failure = "unresolved"
    return ok, by, failure, launched


def wilson(k, n, z=1.96):
    """95% interval for a success rate; honest at small n, unlike +/- sqrt(p(1-p)/n)."""
    if n == 0:
        return 0.0, 0.0
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return max(0.0, c - h), min(1.0, c + h)


# ── running ─────────────────────────────────────────────────────────────────
def shipped_defaults():
    """[defaults] from the config `reins --init` writes: the real system prompt and
    sampling settings. Measuring with anything else would measure a different product."""
    text = (Path(__file__).parent.parent / "reins" / "default_config.toml").read_text(encoding="utf-8")
    return tomllib.loads(text)["defaults"]


def toml_value(v):
    return json.dumps(v) if isinstance(v, str) else str(v).lower() if isinstance(v, bool) else str(v)


def write_config(path, args, apps):
    lines = ["[reins]", "warm_up = false", "quick_finish = true", "shortcuts = false", "show_timing = false", "",
             "[tools]", f"max_tool_rounds = {args.max_rounds}", "", "[apps]"]
    lines += [f"{k} = {toml_value(v)}" for k, v in apps.items()]
    defaults = shipped_defaults() | {"endpoint": args.endpoint}
    if args.temperature is not None:
        defaults["temperature"] = args.temperature
    lines += ["", "[defaults]"] + [f"{k} = {toml_value(v)}" for k, v in defaults.items()]
    lines += ["", "[agents.helper]", f"model = {toml_value(args.model)}"]
    if args.think != "none":
        lines.append(f"think = {args.think}")
    for kv in args.param:
        k, _, v = kv.partition("=")
        lines.append(f"{k} = {v}")
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")


def run_case(app, case, machine_spec, mode, run, seed):
    from reins import fallback, tools
    tools.SETTINGS.update(MODES[mode])
    (fallback.state_dir() / "fallback.json").unlink(missing_ok=True)   # no learning across runs
    machine = Machine(machine_spec)
    agent = app.agent
    agent.history.clear()
    agent.params["seed"] = seed
    real_rescue = app.rescue

    def rescue(a, text):
        machine.phase = "rescue"
        try:
            return real_rescue(a, text)
        finally:
            machine.phase = "model"

    calls, status, reply = [], "ok", ""
    started = time.monotonic()
    with mock.patch.object(tools, "_launch", machine.primary), \
         mock.patch.object(fallback, "_exec", machine.run_script), \
         mock.patch.object(fallback, "_script", FakeScript), \
         mock.patch.object(fallback, "_os", lambda: "linux"), \
         mock.patch.object(fallback, "VERIFY_WAIT", 0), \
         mock.patch("webbrowser.open", machine.open_url), \
         mock.patch.object(app, "rescue", rescue), \
         contextlib.redirect_stdout(io.StringIO()):
        for text in case["turns"]:
            before = len(agent.history)
            app.status = ""
            app.ask(agent, text)
            if app.status.startswith("stopped"):
                status = "loop"
            if app.transcript and app.transcript[-1][0] == "error":
                status = "error"
                reply = app.transcript[-1][1]
            for m in agent.history[before:]:
                for tc in m.get("tool_calls") or []:
                    try:
                        a = json.loads(tc["function"]["arguments"] or "{}")
                    except json.JSONDecodeError:
                        a = {}
                    calls.append(f"{tc['function']['name']}({', '.join(map(str, a.values()))})")
            if agent.history and agent.history[-1]["role"] == "assistant" and status != "error":
                reply = agent.history[-1]["content"]
    seconds = time.monotonic() - started
    ok, by, failure, launched = classify(case, machine, calls, status, reply, tools.SETTINGS["apps"])
    return Outcome(case["id"], mode, run, ok, by, failure, launched, machine.urls, calls, round(seconds, 2),
                   reply[:200])


def evaluate(args, progress=print):
    cfg = tomllib.loads(Path(args.cases).read_text(encoding="utf-8"))
    cases = [c for c in cfg["case"] if not args.only or any(t in args.only for t in [c["id"], *c.get("tags", [])])]
    home = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
    old_home = os.environ.get("REINS_HOME")
    os.environ["REINS_HOME"] = home.name
    try:
        from reins.app import App
        config = Path(home.name) / "agents.toml"
        write_config(config, args, cfg["apps"])
        with contextlib.redirect_stdout(io.StringIO()):
            app = App(config)
        results = []
        try:
            for case in cases:
                spec = cfg["machine"][case.get("machine", "healthy")]
                for run in range(args.runs):
                    seed = args.seed + run
                    for mode in args.modes:
                        out = run_case(app, case, spec, mode, run, seed)
                        results.append(out)
                        progress(f"{case['id']:<24} {mode:<9} run {run + 1}/{args.runs}  "
                                 f"{'ok  ' + out.by if out.ok else 'FAIL ' + out.failure:<18} {out.seconds:5.1f}s  "
                                 f"{' '.join(out.calls) or '-'}")
        finally:
            app.instance.close()
        return cases, results
    finally:
        if old_home is None:
            os.environ.pop("REINS_HOME", None)
        else:
            os.environ["REINS_HOME"] = old_home
        home.cleanup()


# ── reporting ───────────────────────────────────────────────────────────────
def summarize(cases, results, modes):
    s = {"modes": {}, "cases": {}, "tags": {}}
    for mode in modes:
        rs = [r for r in results if r.mode == mode]
        k, n = sum(r.ok for r in rs), len(rs)
        times = sorted(r.seconds for r in rs) or [0]
        s["modes"][mode] = {
            "success": k, "n": n, "rate": k / n if n else 0, "ci95": wilson(k, n),
            "by": {b: sum(r.by == b for r in rs if r.ok) for b in ("model", "fallback", "rescue")},
            "failures": {f: sum(r.failure == f for r in rs) for f in sorted({r.failure for r in rs if r.failure})},
            "false_launch": sum(r.failure == "false_launch" for r in rs),
            "p50_s": statistics.median(times), "p95_s": times[min(len(times) - 1, int(0.95 * len(times)))],
        }
    for case in cases:
        s["cases"][case["id"]] = {m: sum(r.ok for r in results if r.case == case["id"] and r.mode == m) for m in modes}
        for tag in case.get("tags", []):
            t = s["tags"].setdefault(tag, {m: [0, 0] for m in modes})
            for m in modes:
                rs = [r for r in results if r.case == case["id"] and r.mode == m]
                t[m][0] += sum(r.ok for r in rs)
                t[m][1] += len(rs)
    # paired: same case, run and seed; did the mode flip a failure into a success?
    if "baseline" in modes:
        base = {(r.case, r.run): r.ok for r in results if r.mode == "baseline"}
        for mode in modes:
            if mode != "baseline":
                rs = [r for r in results if r.mode == mode]
                s["modes"][mode]["saved_vs_baseline"] = sum(r.ok and not base[(r.case, r.run)] for r in rs)
                s["modes"][mode]["broke_vs_baseline"] = sum(not r.ok and base[(r.case, r.run)] for r in rs)
    return s


def markdown(args, cases, summary):
    modes = list(summary["modes"])
    out = [f"# Fallback eval: `{args.model}`", "",
           f"{len(cases)} cases × {args.runs} runs × {len(modes)} modes · "
           f"temperature {shipped_defaults()['temperature'] if args.temperature is None else args.temperature} · "
           f"seeds {args.seed}–{args.seed + args.runs - 1} · think {args.think}", "",
           "| mode | success | 95% CI | by model | by fallback | by rescue | false launches "
           "| saved / broke vs baseline | p50 | p95 |",
           "|---|---|---|---|---|---|---|---|---|---|"]
    for m, v in summary["modes"].items():
        lo, hi = v["ci95"]
        sb = f"{v.get('saved_vs_baseline', '–')} / {v.get('broke_vs_baseline', '–')}"
        out.append(f"| {m} | {v['success']}/{v['n']} ({v['rate']:.0%}) | {lo:.0%}–{hi:.0%} | {v['by']['model']} | "
                   f"{v['by']['fallback']} | {v['by']['rescue']} | {v['false_launch']} | {sb} | "
                   f"{v['p50_s']:.1f}s | {v['p95_s']:.1f}s |")
    fails = sorted({f for v in summary["modes"].values() for f in v["failures"]})
    out += ["", "## Failures", ""]
    if fails:
        out += ["| mode | " + " | ".join(fails) + " |", "|---|" + "---|" * len(fails)]
        out += [f"| {m} | " + " | ".join(str(v["failures"].get(f, 0)) for f in fails) + " |"
                for m, v in summary["modes"].items()]
    else:
        out.append("None.")
    out += ["", "## By tag", "", "| tag | " + " | ".join(modes) + " |", "|---|" + "---|" * len(modes)]
    for tag, v in summary["tags"].items():
        out.append(f"| {tag} | " + " | ".join(f"{k}/{n}" for k, n in (v[m] for m in modes)) + " |")
    out += ["", "## By case", "", "| case | " + " | ".join(modes) + " |", "|---|" + "---|" * len(modes)]
    for cid, v in summary["cases"].items():
        out.append(f"| {cid} | " + " | ".join(f"{v[m]}/{args.runs}" for m in modes) + " |")
    return "\n".join(out) + "\n"


def check(summary):
    """Gates for --check. Returns a list of problems (empty = pass)."""
    problems = []
    for m, v in summary["modes"].items():
        if v["false_launch"]:
            problems.append(f"{m}: {v['false_launch']} false launch(es)")
        if v.get("broke_vs_baseline"):
            problems.append(f"{m}: turned {v['broke_vs_baseline']} baseline success(es) into failures")
    modes = summary["modes"]
    if "baseline" in modes and "full" in modes and modes["full"]["success"] < modes["baseline"]["success"]:
        problems.append("full mode did worse than baseline")
    return problems


def parse_args(argv=None):
    p = argparse.ArgumentParser(prog="python -m evals.fallback_eval", description=__doc__.split("\n\n")[0])
    p.add_argument("--model", default="qwen3:0.6b", help="model name on the server (default: qwen3:0.6b)")
    p.add_argument("--endpoint", default="http://localhost:11434/v1", help="OpenAI-compatible endpoint")
    p.add_argument("--runs", type=int, default=5, help="runs per case per mode (default 5)")
    p.add_argument("--seed", type=int, default=1, help="first seed; run i uses seed + i")
    p.add_argument("--temperature", type=float, default=None, help="default: the shipped config's value")
    p.add_argument("--think", choices=["false", "true", "none"], default="false",
                   help="Qwen3 /no_think switch; 'none' leaves the prompt alone (use for non-Qwen3 models)")
    p.add_argument("--param", action="append", default=[], metavar="KEY=TOML",
                   help='extra server parameter, e.g. --param top_k=20 --param \'stop=["x"]\'')
    p.add_argument("--max-rounds", type=int, default=4)
    p.add_argument("--modes", default="baseline,fallback,full", type=lambda s: s.split(","))
    p.add_argument("--only", default=None, type=lambda s: set(s.split(",")), help="case ids or tags to run")
    p.add_argument("--cases", default=str(HERE / "cases.toml"))
    p.add_argument("--out", default=str(HERE / "results"), help="folder for the JSON and Markdown report")
    p.add_argument("--check", action="store_true", help="exit 1 on any false launch or regression vs baseline")
    return p.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    bad = set(args.modes) - set(MODES)
    if bad:
        sys.exit(f"unknown mode(s): {', '.join(bad)}. Have: {', '.join(MODES)}")
    cases, results = evaluate(args)
    summary = summarize(cases, results, args.modes)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    stem = f"{re.sub(r'[^A-Za-z0-9.]+', '_', args.model)}-{time.strftime('%Y%m%d-%H%M%S')}"
    report = markdown(args, cases, summary)
    (out / f"{stem}.md").write_text(report, encoding="utf-8")
    (out / f"{stem}.json").write_text(json.dumps({"args": vars(args) | {"only": sorted(args.only or [])},
                                                   "summary": summary, "results": [asdict(r) for r in results]},
                                                  indent=1, default=str), encoding="utf-8")
    print("\n" + report + f"\nwrote {out / stem}.md and .json")
    if args.check and (problems := check(summary)):
        sys.exit("check failed:\n  " + "\n  ".join(problems))


if __name__ == "__main__":
    main()
