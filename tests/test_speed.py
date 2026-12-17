"""The speed features: quick finish, warm-up, history cap, shortcuts, timing."""
import itertools
from unittest import mock

from helpers import AppHarness, FakeModel, ReinsTestCase, tool_then_answer

from reins import shortcuts, tools
from reins.agent import Agent


class SpeedTests(AppHarness, ReinsTestCase):
    # ── quick finish ─────────────────────────────────────────────────────────
    def test_speed_quick_finish_skips_the_second_model_call(self):
        app = self.make_app(tool_then_answer)
        with self.quiet(), mock.patch("subprocess.Popen"):
            app.handle("open the browser")
        self.assertEqual(len(FakeModel.requests), 1)                   # not 2
        self.assertEqual(app.agent.history[-1], {"role": "assistant", "content": "Opened browser."})
        self.assertEqual(app.transcript[-1][:2], ("helper", "Opened browser."))

    def test_speed_quick_finish_off_asks_the_model_again(self):
        app = self.make_app(tool_then_answer, reins="warm_up = false\nquick_finish = false")
        with self.quiet(), mock.patch("subprocess.Popen"):
            app.handle("open the browser")
        self.assertEqual(len(FakeModel.requests), 2)
        self.assertEqual(app.agent.history[-1]["content"], "Done (opened browser)")

    def test_speed_failed_or_slow_tools_still_get_a_model_reply(self):
        def script(body):
            last = body["messages"][-1]
            if last["role"] == "user":
                return [{"tool_calls": [{"index": 0, "id": "x", "function": {
                    "name": "open_app", "arguments": '{"name": "photoshop"}'}}]}]
            return [{"content": "Sorry, I can't open that."}]
        app = self.make_app(script)
        with self.quiet():
            app.handle("open photoshop")
        self.assertEqual(len(FakeModel.requests), 2)                   # error -> model explains
        self.assertEqual(app.agent.history[-1]["content"], "Sorry, I can't open that.")

    def test_speed_only_builtin_launchers_are_quick(self):
        self.assertEqual({"open_app", "open_url", "web_search"} <= tools.QUICK, True)

        @tools.tool
        def _reader():
            """Reads something the model must see."""
        self.addCleanup(tools.TOOLS.pop, "_reader")
        self.assertNotIn("_reader", tools.QUICK)

    # ── warm-up ──────────────────────────────────────────────────────────────
    def test_speed_warm_up_loads_model_with_system_and_tools(self):
        app = self.make_app(tool_then_answer, reins="warm_up = true")
        app.warm_thread.join(timeout=5)
        warm = FakeModel.requests[0]
        self.assertEqual(warm["max_tokens"], 1)
        self.assertFalse(warm["stream"])
        self.assertEqual(warm["messages"][0]["role"], "system")
        self.assertEqual(len(warm["tools"]), 3)
        self.assertEqual(app.agent.history, [])                        # warm-up leaves no trace

    def test_speed_warm_up_failure_is_silent(self):
        app = self.make_app(tool_then_answer)
        app.agent.endpoint = "http://127.0.0.1:9/v1"
        tools.SETTINGS["warm_up"] = True
        self.addCleanup(tools.SETTINGS.update, {"warm_up": False})
        app.warm(app.agent)
        app.warm_thread.join(timeout=10)                               # no exception escapes

    # ── history cap ──────────────────────────────────────────────────────────
    def test_speed_history_drops_oldest_half_in_one_chunk(self):
        a = Agent("a", "m")
        for i in range(6):
            a.history += [{"role": "user", "content": f"q{i}"}, {"role": "assistant", "content": f"a{i}"}]
        a.trim(6)
        self.assertEqual(a.history[0]["content"], "q3")                # kept the newest 3 turns
        self.assertEqual(len(a.turn_starts()), 3)
        before = list(a.history)
        a.trim(6)                                                      # under the cap: untouched,
        self.assertEqual(a.history, before)                            # so the server cache survives

    def test_speed_history_cut_never_orphans_tool_messages(self):
        a = Agent("a", "m")
        for i in range(4):
            a.history += [
                {"role": "user", "content": f"q{i}"},
                {"role": "assistant", "content": "", "tool_calls": [{"id": "c"}]},
                {"role": "tool", "tool_call_id": "c", "content": "ok"},
                {"role": "user", "content": [{"type": "text", "text": "screenshot"}]},   # not a turn
                {"role": "assistant", "content": f"a{i}"},
            ]
        self.assertEqual(len(a.turn_starts()), 4)
        a.trim(4)
        self.assertEqual(a.history[0], {"role": "user", "content": "q2"})

    def test_speed_history_cap_applies_in_the_app(self):
        app = self.make_app(lambda body: [{"content": "ok"}], reins="warm_up = false\nmax_turns = 4")
        with self.quiet():
            for i in range(9):
                app.handle(f"message {i}")
        sent = FakeModel.requests[-1]["messages"]
        self.assertLessEqual(len([m for m in sent if m["role"] == "user"]), 4)
        self.assertEqual(sent[-1]["content"], "message 8")

    # ── shortcuts ────────────────────────────────────────────────────────────
    def test_speed_shortcut_matching_is_strict(self):
        tools.SETTINGS["apps"] = {"calculator": "calc", "browser": "firefox"}
        allowed = ["open_app", "open_url", "web_search"]
        cases = {
            "open calculator": ("open_app", {"name": "calculator"}),
            "Launch the Calculator app.": ("open_app", {"name": "Calculator"}),
            "go to github.com": ("open_url", {"url": "github.com"}),
            "open example.org/page": ("open_url", {"url": "example.org/page"}),
            "search for qwen3 benchmarks": ("web_search", {"query": "qwen3 benchmarks"}),
            "open a discussion about cats": None,       # not a listed app, not a URL
            "open photoshop": None,                     # not in [apps]
            "can you open calculator?": None,           # not the whole message
            "what is 2+2": None,
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(shortcuts.match(text, allowed), expected)
        self.assertIsNone(shortcuts.match("open calculator", ["open_url"]))   # agent lacks the tool

    def test_speed_shortcut_runs_without_the_model_and_is_remembered(self):
        app = self.make_app(tool_then_answer, reins="warm_up = false\nshortcuts = true")
        with self.quiet(), mock.patch("subprocess.Popen") as popen:
            app.handle("open browser")
        popen.assert_called_once()
        self.assertEqual(FakeModel.requests, [])
        self.assertEqual(app.agent.history, [{"role": "user", "content": "open browser"},
                                             {"role": "assistant", "content": "Opened browser."}])
        self.assertIn("no model", app.status)

    def test_speed_shortcuts_off_by_default(self):
        app = self.make_app(tool_then_answer)
        with self.quiet(), mock.patch("subprocess.Popen"):
            app.handle("open browser")
        self.assertEqual(len(FakeModel.requests), 1)

    # ── timing readout ───────────────────────────────────────────────────────
    def test_speed_timing_in_status_bar(self):
        app = self.make_app(lambda body: [{"content": w} for w in ["Hel", "lo", " the", "re"]])
        # A clock that ticks 50 ms per reading: Windows' clock is too coarse (~15 ms) to
        # see a fake server's instant stream, and then no tok/s can be measured.
        ticks = itertools.count()
        with self.quiet(), mock.patch("reins.app.time.monotonic", lambda: next(ticks) * 0.05):
            app.handle("hi")
        self.assertRegex(app.status, r"^\d+\.\ds · first token \d+\.\ds · ~\d+ tok/s$")
        app2 = self.make_app(lambda body: [{"content": "x"}], reins="warm_up = false\nshow_timing = false")
        with self.quiet():
            self.assertIsNone(app2.handle("hi"))
        self.assertNotIn("tok/s", app2.status)
