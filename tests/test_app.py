from unittest import mock

from helpers import AppHarness, ReinsTestCase, tool_then_answer

from reins import tools
from reins.coord import INPUT


class AppTests(AppHarness, ReinsTestCase):
    def test_chat_tool_call_and_history(self):
        app = self.make_app(tool_then_answer)
        with self.quiet(), mock.patch("subprocess.Popen") as popen:
            app.handle("hello")
            app.handle("open the browser")
        popen.assert_called_once()
        roles = [m["role"] for m in app.agent.history]
        self.assertEqual(roles, ["user", "assistant", "user", "assistant", "tool", "assistant"])
        self.assertEqual(app.agent.history[1]["content"], "Hello!")            # <think> stripped
        self.assertEqual(app.agent.history[3]["tool_calls"][0]["function"]["name"], "open_app")
        self.assertIn(("⚙", "open_app(browser) → opened browser", "90"), app.transcript)
        self.assertEqual(app.instance.info["status"], "idle")

    def test_chat_only_agent_sends_no_tools_and_at_mention_routes(self):
        app = self.make_app(tool_then_answer)
        from helpers import FakeModel
        with self.quiet():
            app.handle("@chat hi")
        self.assertNotIn("tools", FakeModel.requests[-1])
        self.assertEqual(FakeModel.requests[-1]["model"], "qwen3:0.6b")
        self.assertEqual(app.current, "helper")                                # @name alone would switch

    def test_server_down_rolls_back_history(self):
        app = self.make_app(tool_then_answer)
        app.agent.endpoint = "http://127.0.0.1:9/v1"
        with self.quiet():
            app.handle("hello")
        self.assertEqual(app.agent.history, [])
        self.assertEqual(app.transcript[-1][0], "error")
        self.assertNotIn("…", [t[1] for t in app.transcript])

    def test_images_reach_vision_agents_only_and_old_ones_are_dropped(self):
        @tools.tool
        def snap():
            """Take a picture."""
            return tools.ToolResult("took a picture", [b"\x89PNG fake"])
        self.addCleanup(tools.TOOLS.pop, "snap")

        def script(body):
            last = body["messages"][-1]
            if last["role"] == "user" and isinstance(last["content"], str):
                return [{"tool_calls": [{"index": 0, "id": "s", "function": {"name": "snap", "arguments": "{}"}}]}]
            return [{"content": "I see it."}]

        app = self.make_app(script, '[agents.eye]\nmodel = "qwen3-vl:2b-instruct"\nvision = true\n')
        with self.quiet():
            app.handle("@eye look")
            app.handle("@eye look again")
            app.handle("look")                                                  # helper: vision = false
        eye = app.agents["eye"].history
        image_msgs = [m for m in eye if m["role"] == "user" and isinstance(m["content"], list)]
        self.assertEqual(len(image_msgs), 1)                                    # only the newest kept
        self.assertTrue(image_msgs[0]["content"][1]["image_url"]["url"].startswith("data:image/png;base64,"))
        self.assertIn("older screenshot was removed", str(eye))
        helper_tool = [m for m in app.agents["helper"].history if m["role"] == "tool"][0]
        self.assertIn("vision = false", helper_tool["content"])

    def test_input_lease_released_after_turn(self):
        @tools.tool
        def grab():
            """Use the mouse."""
            from reins import require_input
            require_input()
            return "grabbed"
        self.addCleanup(tools.TOOLS.pop, "grab")

        def script(body):
            if body["messages"][-1]["role"] == "user":
                return [{"tool_calls": [{"index": 0, "id": "g", "function": {"name": "grab", "arguments": "{}"}}]}]
            return [{"content": "done"}]

        app = self.make_app(script)
        with self.quiet():
            app.handle("grab it")
        self.assertFalse(INPUT.held)

    def test_confirm_declined(self):
        app = self.make_app(tool_then_answer, "[tools]\nconfirm = true\n")
        self.addCleanup(tools.SETTINGS.update, {"confirm": False})
        with self.quiet(), mock.patch("builtins.input", return_value="n"), mock.patch("subprocess.Popen") as popen:
            app.handle("open the browser")
        popen.assert_not_called()
        self.assertIn("declined", [m for m in app.agent.history if m["role"] == "tool"][0]["content"])
