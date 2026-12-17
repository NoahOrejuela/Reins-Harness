from typing import Annotated
from unittest import mock

from helpers import ReinsTestCase

from reins import tools
from reins.agent import clean
from reins.backend import text_calls


class ToolTests(ReinsTestCase):
    def test_schema_types_descriptions_and_optional_params(self):
        def demo(name: Annotated[str, "who"], count: int, loud: bool = False):
            """Demo tool."""
        fn = tools.schema(demo)["function"]
        props = fn["parameters"]["properties"]
        self.assertEqual(fn["description"], "Demo tool.")
        self.assertEqual(props["name"], {"type": "string", "description": "who"})
        self.assertEqual(props["count"]["type"], "integer")
        self.assertEqual(props["loud"]["type"], "boolean")
        self.assertEqual(fn["parameters"]["required"], ["name", "count"])

    def test_open_app_enum_comes_from_config(self):
        tools.SETTINGS["apps"] = {"browser": "firefox", "calculator": "calc"}
        props = tools.schema(tools.open_app)["function"]["parameters"]["properties"]
        self.assertEqual(props["name"]["enum"], ["browser", "calculator", "other"])

    def test_open_app_only_runs_listed_programs(self):
        tools.SETTINGS["apps"] = {"browser": "firefox --new-window"}
        with mock.patch("subprocess.Popen") as popen:
            self.assertEqual(tools.run_tool("open_app", {"name": "Browser"}).text, "opened Browser")
            self.assertEqual(popen.call_args[0][0][0], "firefox")
            self.assertIn("unknown program", tools.run_tool("open_app", {"name": "rm -rf /"}).text)
            self.assertEqual(popen.call_count, 1)

    def test_open_url_adds_https_and_rejects_other_schemes(self):
        with mock.patch("webbrowser.open") as browser:
            self.assertEqual(tools.run_tool("open_url", {"url": "example.com"}).text, "opened https://example.com")
            self.assertIn("only http", tools.run_tool("open_url", {"url": "file:///etc/passwd"}).text)
            browser.assert_called_once_with("https://example.com")

    def test_run_tool_coerces_strings_and_ignores_junk_args(self):
        seen = {}

        @tools.tool
        def _probe(n: int, flag: bool = False):
            """probe"""
            seen.update(n=n, flag=flag)
            return "ok"
        try:
            self.assertEqual(tools.run_tool("_probe", {"n": "12", "flag": "true", "junk": 1}).text, "ok")
            self.assertEqual(seen, {"n": 12, "flag": True})
            self.assertIn("no tool named", tools.run_tool("nope", {}).text)
        finally:
            tools.TOOLS.pop("_probe")

    def test_tool_errors_become_text_for_the_model(self):
        @tools.tool
        def _boom():
            """boom"""
            raise RuntimeError("kaput")
        try:
            self.assertEqual(tools.run_tool("_boom", {}).text, "error: kaput")
        finally:
            tools.TOOLS.pop("_boom")

    def test_clean_hides_think_and_tool_markup(self):
        self.assertEqual(clean("<think>hmm</think>Hello"), "Hello")
        self.assertEqual(clean("<think>still going"), "")
        self.assertEqual(clean('Sure <tool_call>{"name": "x"}</tool_call>'), "Sure")

    def test_text_tool_call_fallback(self):
        calls = text_calls('<tool_call>\n{"name": "open_url", "arguments": {"url": "a.com"}}\n</tool_call>')
        self.assertEqual(calls[0]["name"], "open_url")
        self.assertEqual(calls[0]["args"], '{"url": "a.com"}')
        self.assertEqual(text_calls("<tool_call>{broken</tool_call>"), [])
