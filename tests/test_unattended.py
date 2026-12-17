"""Unattended mode against a scripted fake model (docs/unattended.md)."""
import io
import json
import os
from contextlib import redirect_stdout
from unittest import mock

from helpers import AppHarness, FakeModel, ReinsTestCase

from reins import tools, unattended


def call(tool, **args):
    return [{"tool_calls": [{"index": 0, "id": "", "function": {"name": tool, "arguments": json.dumps(args)}}]}]


def mem_block(body):
    return body["messages"][1]["content"]


class UnattendedTests(AppHarness, ReinsTestCase):
    def setUp(self):
        super().setUp()
        p = mock.patch("subprocess.Popen")
        popen = p.start()
        self.addCleanup(p.stop)
        popen.return_value.wait.side_effect = tools.subprocess.TimeoutExpired("x", 1)
        self.popen = popen
        w = mock.patch("webbrowser.open")
        w.start()
        self.addCleanup(w.stop)

    def run_task(self, script, task="do the thing", extra_reins="", **settings):
        app = self.make_app(script, reins="warm_up = false\n" + extra_reins)
        tools.SETTINGS.update(settings)
        FakeModel.requests.clear()
        runner = unattended.Unattended(app, app.agent, task, say=lambda *_: None)
        outcome, summary = runner.run()
        return runner, outcome, summary

    def test_a_task_runs_to_done_and_everything_is_logged(self):
        def model(body):
            mem = mem_block(body)
            if "L:" not in mem:
                return call("open_app", name="browser")
            if "N:" not in mem:
                return call("note", text="browser is open")
            return call("done", summary="opened the browser")
        runner, outcome, summary = self.run_task(model)
        self.assertEqual((outcome, summary), ("done", "opened the browser"))
        self.assertEqual(self.popen.call_args[0][0], ["firefox"])
        d = runner.log.dir
        meta = json.loads((d / "meta.json").read_text())
        self.assertEqual((meta["outcome"], meta["steps"]), ("done", 3))
        kinds = [json.loads(line)["k"] for line in (d / "trace.jsonl").read_text().splitlines()]
        self.assertEqual(kinds.count("request"), 3)
        mems = [json.loads(line) for line in (d / "memory.jsonl").read_text().splitlines()]
        self.assertEqual(mems[-1]["notes"], ["browser is open"])

    def test_old_steps_leave_the_prompt_but_stay_in_memory(self):
        def model(body):
            steps = mem_block(body).count(":web_search(")
            if ":open_app(" not in mem_block(body) and steps == 0:
                return call("open_app", name="browser")
            return call("done", summary="ok") if steps >= 6 else call("web_search", query=f"q{steps}")
        runner, outcome, _ = self.run_task(model, context_steps=2)
        first, last = FakeModel.requests[0], FakeModel.requests[-1]
        self.assertEqual(outcome, "done")
        # at most 2 steps of messages are sent: each is one assistant message + one tool result
        self.assertLessEqual(len(last["messages"]) - 2, 4)
        self.assertIn("1:open_app(browser)>opened browser", mem_block(last))
        self.assertEqual(first["messages"][-1]["role"], "user")      # step 1 ends with the MEM block

    def test_the_window_never_starts_with_an_orphan_tool_result(self):
        def model(body):
            msgs = body["messages"][2:]
            ids = {tc["id"] for m in msgs if m["role"] == "assistant" for tc in m.get("tool_calls", [])}
            for m in msgs:
                if m["role"] == "tool":
                    assert m["tool_call_id"] in ids, "tool result without its call"
            n = len(FakeModel.requests)
            return call("done", summary="ok") if n > 5 else call("web_search", query=f"q{n}")
        _, outcome, _ = self.run_task(model, context_steps=1)
        self.assertEqual(outcome, "done")

    def test_memory_is_capped(self):
        m = unattended.Memory("t", 10)
        for i in range(20):
            m.add_note(f"fact {i}")
            m.step = i
            m.add_log("open_app", {"name": "x"}, "opened x")
        self.assertEqual(len(m.notes), unattended.NOTE_CAP)
        self.assertEqual(m.notes[0], "fact 8")
        self.assertIn("N-dropped: 8 oldest", m.render(0))
        self.assertIn("L-folded: 10 older actions", m.render(0))
        self.assertEqual(m.add_note("fact 19"), "already noted")

    def test_talking_without_tools_three_times_stalls(self):
        _, outcome, _ = self.run_task(lambda body: [{"content": "I am thinking about it."}])
        self.assertEqual(outcome, "stalled")
        self.assertEqual(FakeModel.requests[1]["messages"][-1]["content"], unattended.NUDGE)

    def test_the_same_call_three_times_is_a_loop(self):
        _, outcome, _ = self.run_task(lambda body: call("open_app", name="browser"))
        self.assertEqual(outcome, "looping")
        self.assertEqual(len(FakeModel.requests), 3)

    def test_step_limit_and_give_up(self):
        n = iter(range(100))
        _, outcome, _ = self.run_task(lambda body: call("open_app", name="browser" if next(n) % 2 else "other"),
                                      max_steps=4)
        self.assertEqual(outcome, "max_steps")
        _, outcome, why = self.run_task(lambda body: call("give_up", reason="no such program"))
        self.assertEqual((outcome, why), ("gave_up", "no such program"))

    def test_server_error_is_logged_not_raised(self):
        app = self.make_app(lambda body: [])
        app.agent.endpoint = "http://127.0.0.1:9/v1"               # nothing listens there
        runner = unattended.Unattended(app, app.agent, "x", say=lambda *_: None)
        outcome, summary = runner.run()
        self.assertEqual(outcome, "error")
        self.assertIn('"k": "error"', (runner.log.dir / "trace.jsonl").read_text())

    def test_harness_tools_are_offered_only_in_unattended_mode(self):
        self.run_task(lambda body: call("done", summary="x"))
        names = [t["function"]["name"] for t in FakeModel.requests[0]["tools"]]
        self.assertTrue({"note", "done", "give_up", "open_app"} <= set(names))
        self.assertNotIn("note", tools.TOOLS)

    def test_confirm_on_refuses_to_start(self):
        app = self.make_app(lambda body: call("done", summary="x"))
        tools.SETTINGS["confirm"] = True
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(unattended.start(app, "x"), 2)
        self.assertIn("nobody to ask", out.getvalue())
        self.assertFalse(unattended.all_runs())

    def test_only_the_newest_runs_are_kept_and_pins_survive(self):
        for _ in range(3):
            self.run_task(lambda body: call("done", summary="x"), keep_runs=3)
        first = unattended.all_runs()[0]
        unattended.runs_command(["pin", first.name])
        for _ in range(4):
            self.run_task(lambda body: call("done", summary="x"), keep_runs=3)
        runs = unattended.all_runs()
        self.assertIn(first, runs)
        self.assertEqual(sum(not (p / "pinned").exists() for p in runs), 3)

    def test_show_and_list(self):
        def model(body):
            if "N:" not in mem_block(body):
                return call("note", text="remember 42")
            return call("done", summary="the answer is 42")
        runner, _, _ = self.run_task(model, task="find the answer")
        text = unattended.show(runner.log.id[-4:])
        self.assertIn("result: the answer is 42", text)
        self.assertIn("+ memory note: remember 42", text)
        self.assertIn("── step 2", text)
        self.assertIn("[system]", unattended.show(runner.log.id, full=True))
        self.assertIn("find the answer", unattended.list_runs())

    def test_screenshots_are_not_stored_in_the_log(self):
        image = {"type": "image_url", "image_url": {"url": "data:x;base64," + "A" * 400}}
        msgs = [{"role": "user", "content": [image]}]
        self.assertEqual(unattended.scrub(msgs)[0]["content"][0]["type"], "image")
        self.assertNotIn("AAAA", json.dumps(unattended.scrub(msgs)))

    def test_cli(self):
        path = self.make_app(lambda body: call("done", summary="cli ok")).config_path
        from reins.app import main
        with redirect_stdout(io.StringIO()) as out, self.assertRaises(SystemExit) as code:
            main([str(path), "--unattended", "say ok", "--max-steps", "3"])
        self.assertEqual(code.exception.code, 0)
        self.assertIn("done after 1 steps: cli ok", out.getvalue())
        with redirect_stdout(io.StringIO()) as out:
            main([str(path), "--runs"])
        self.assertIn("say ok", out.getvalue())
        self.assertTrue(os.environ["REINS_HOME"])
