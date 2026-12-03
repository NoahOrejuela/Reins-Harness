"""The eval harness itself, against a scripted fake model (no real model needed).
Each scripted reply is one of a small model's typical mistakes, so these tests pin
down that the harness gives credit to the right part of Reins."""
import json
import os
import tempfile

from helpers import ReinsTestCase

from evals import fallback_eval as ev

CASES = """
[apps]
browser    = "firefox"
calculator = "gnome-calculator"
editor     = "gedit"

[machine.healthy]
path = ["firefox", "gnome-calculator", "gedit"]

[machine.desktop_editor]
path = ["firefox", "gnome-calculator"]
desktop = ["gnome-text-editor"]

[[case]]
id = "near-miss"
turns = ["open the calculator"]
expect = ["calculator"]

[[case]]
id = "chats-instead"
turns = ["open the browser"]
expect = ["browser"]

[[case]]
id = "broken-editor"
turns = ["open the editor"]
machine = "desktop_editor"
expect = ["editor"]

[[case]]
id = "unlisted"
turns = ["open steam"]
expect = []

[[case]]
id = "website"
turns = ["open youtube.com"]
expect = []
expect_url = ["youtube.com"]

[[case]]
id = "joke"
turns = ["tell me a joke"]
expect = []
"""


def call(tool, **args):
    return [{"tool_calls": [{"index": 0, "id": "c1", "function": {"name": tool, "arguments": json.dumps(args)}}]}]


def small_model(body):
    last = body["messages"][-1]
    if last["role"] == "tool":
        return [{"content": "Sorry, that didn't work."}]
    text = str(last["content"])
    if "calculator" in text:
        return call("open_app", name="calc")            # near-miss name
    if "browser" in text:
        return [{"content": "Click the browser icon on your dock."}]   # explains instead of acting
    if "editor" in text:
        return call("open_app", name="editor")          # right call, broken command
    if "steam" in text:
        return call("open_app", name="steam")           # not listed
    if "youtube" in text:
        return call("open_url", url="youtube.com")
    return call("open_app", name="calculator")          # the joke: launches something it shouldn't


class EvalHarnessTests(ReinsTestCase):
    def run_eval(self):
        url = self.start_server(small_model)
        cases = os.path.join(self.tmp, "cases.toml")
        with open(cases, "w", encoding="utf-8") as f:
            f.write(CASES)
        args = ev.parse_args(["--endpoint", url, "--runs", "2", "--cases", cases, "--think", "none",
                              "--out", tempfile.mkdtemp(dir=self.tmp)])
        cases, results = ev.evaluate(args, progress=lambda *_: None)
        return args, cases, results, ev.summarize(cases, results, args.modes)

    def test_credit_goes_to_the_right_part(self):
        _, _, results, _ = self.run_eval()
        got = {(r.case, r.mode): (r.ok, r.by or r.failure) for r in results if r.run == 0}
        want = {
            ("near-miss", "baseline"): (False, "unresolved"),
            ("near-miss", "fallback"): (True, "fallback"),
            ("near-miss", "full"): (True, "fallback"),
            ("chats-instead", "baseline"): (False, "no_call"),
            ("chats-instead", "fallback"): (False, "no_call"),
            ("chats-instead", "full"): (True, "rescue"),
            ("broken-editor", "baseline"): (False, "unresolved"),
            ("broken-editor", "full"): (True, "fallback"),
            ("unlisted", "full"): (True, "model"),
            ("website", "full"): (True, "model"),
            ("joke", "baseline"): (False, "false_launch"),
        }
        for key, value in want.items():
            self.assertEqual(got[key], value, key)

    def test_nothing_really_launches_and_fallback_strategy_is_recorded(self):
        _, _, results, _ = self.run_eval()
        editor = next(r for r in results if r.case == "broken-editor" and r.mode == "full")
        self.assertEqual(editor.launched, ["editor"])
        self.assertEqual(editor.calls, ["open_app(editor)"])

    def test_summary_report_and_check(self):
        args, cases, _, summary = self.run_eval()
        full, base = summary["modes"]["full"], summary["modes"]["baseline"]
        self.assertEqual(full["saved_vs_baseline"], 6)          # 3 cases x 2 runs
        self.assertEqual(full["broke_vs_baseline"], 0)
        self.assertEqual(base["false_launch"], 2)               # the joke, twice
        lo, hi = full["ci95"]
        self.assertLess(lo, full["rate"])
        self.assertLessEqual(full["rate"], hi)
        self.assertIn("| full |", ev.markdown(args, cases, summary))
        self.assertTrue(any("false launch" in p for p in ev.check(summary)))

    def test_wilson(self):
        self.assertEqual(ev.wilson(0, 0), (0.0, 0.0))
        lo, hi = ev.wilson(10, 10)
        self.assertGreater(lo, 0.65)
        self.assertEqual(hi, 1.0)
