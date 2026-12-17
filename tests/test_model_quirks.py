"""Fixes for things real small models did in the evals (docs/evals.md)."""
import json
from unittest import mock

from helpers import AppHarness, FakeModel, ReinsTestCase

from reins import tools


def call(*pairs):
    return [{"tool_calls": [{"index": i, "id": f"c{i}", "function": {"name": n, "arguments": json.dumps(a)}}
                            for i, (n, a) in enumerate(pairs)]}]


class QuirkTests(AppHarness, ReinsTestCase):
    def popen(self):
        p = mock.patch("subprocess.Popen")
        popen = p.start()
        self.addCleanup(p.stop)
        popen.return_value.wait.side_effect = tools.subprocess.TimeoutExpired("x", 1)
        return popen

    # 1. "open steam": the model needs a way to say "not in the list"
    def test_other_opens_nothing_and_the_model_gets_to_say_so(self):
        def model(body):
            last = body["messages"][-1]
            if last["role"] == "tool":
                return [{"content": "Sorry, Steam isn't set up."}]
            return call(("open_app", {"name": "other"}))
        app = self.make_app(model)
        popen = self.popen()
        with self.quiet():
            app.ask(app.agent, "open steam")
        popen.assert_not_called()
        self.assertIn("isn't set up", app.agent.history[-2]["content"])     # the tool result
        self.assertEqual(app.agent.history[-1]["content"], "Sorry, Steam isn't set up.")

    def test_other_for_a_synonym_of_a_listed_program_opens_it(self):
        app = self.make_app(lambda body: call(("open_app", {"name": "other"})), extra="")
        tools.SETTINGS["apps"]["editor"] = "gedit"
        popen = self.popen()
        with self.quiet():
            app.ask(app.agent, "start notepad")
        self.assertEqual(popen.call_args[0][0], ["gedit"])
        self.assertEqual(app.agent.history[-1]["content"], "Opened editor.")

    def test_other_is_offered_in_the_schema_and_rescue_ignores_it(self):
        from reins import fallback
        tools.SETTINGS["apps"] = {"browser": "firefox"}
        self.assertIn("other", tools.schema(tools.open_app)["function"]["parameters"]["properties"]["name"]["enum"])
        self.assertIsNone(fallback.intent("open other"))

    # 2. llama.cpp puts a tool call written inside <think> into reasoning_content
    def test_tool_call_in_reasoning_content_is_not_lost(self):
        def model(body):
            if body["messages"][-1]["role"] == "user":
                return [{"reasoning_content": "\n<tool_call>\n"},
                        {"reasoning_content": '{"name": "open_app", "arguments": {"name": "browser"}}'},
                        {"reasoning_content": "\n</tool_call>"}]
            return [{"content": "unused"}]
        app = self.make_app(model)
        popen = self.popen()
        with self.quiet():
            app.ask(app.agent, "please get me the browser")
        self.assertEqual(popen.call_args[0][0], ["firefox"])
        self.assertEqual(app.agent.history[-1]["content"], "Opened browser.")

    def test_reasoning_without_a_tool_call_changes_nothing(self):
        app = self.make_app(lambda body: [{"reasoning_content": "thinking about it"}, {"content": "Hello!"}])
        popen = self.popen()
        with self.quiet():
            app.ask(app.agent, "hi")
        popen.assert_not_called()
        self.assertEqual(app.agent.history[-1]["content"], "Hello!")

    # 3. "open the browser and go to github.com": quick finish must not end the turn early
    def test_multi_step_message_gets_another_model_call(self):
        def model(body):
            tool_msgs = [m for m in body["messages"] if m["role"] == "tool"]
            if not tool_msgs:
                return call(("open_app", {"name": "browser"}))
            if len(tool_msgs) == 1:
                return call(("open_url", {"url": "github.com"}))
            return [{"content": "Done."}]
        app = self.make_app(model)
        self.popen()
        FakeModel.requests.clear()
        with self.quiet(), mock.patch("webbrowser.open") as web:
            app.ask(app.agent, "open the browser and go to github.com")
        web.assert_called_once_with("https://github.com")
        self.assertEqual(len(FakeModel.requests), 3)

    def test_single_request_still_finishes_quickly(self):
        app = self.make_app(lambda body: call(("open_app", {"name": "browser"})))
        self.popen()
        FakeModel.requests.clear()
        with self.quiet():
            app.ask(app.agent, "open the browser")
        self.assertEqual(len(FakeModel.requests), 1)
