import os
import tomllib
from unittest import mock

from helpers import ReinsTestCase

from reins import config, tools
from reins.config import ConfigError, load_config


class ConfigTests(ReinsTestCase):
    def test_defaults_merge_name_placeholder_and_extra_params(self):
        path = self.write_config("""
[defaults]
system = "You are {name}."
top_k = 20
[agents.helper]
model = "qwen3:1.7b"
think = false
[agents.quiet]
model = "qwen3:0.6b"
top_k = 5
tools = []
""")
        agents = load_config(path)
        self.assertEqual(agents["helper"].system, "You are Helper.")
        self.assertEqual(agents["helper"].params, {"top_k": 20})
        self.assertEqual(agents["quiet"].params, {"top_k": 5})
        self.assertEqual(agents["quiet"].tools, [])
        self.assertTrue(agents["helper"].messages()[0]["content"].endswith("/no_think"))

    def test_helpful_errors(self):
        cases = {
            "[agents.a]\nmodel = 'x'\ntools = ['nope']": "unknown tools",
            "[agents.a]\nthink = false": "has no model",
            "[defaults]\n": r"no \[agents",
            "this is = = not toml": "not valid TOML",
        }
        for text, message in cases.items():
            with self.subTest(message=message), self.assertRaisesRegex(ConfigError, message):
                load_config(self.write_config(text))

    def test_plugins_load_relative_to_config(self):
        os.makedirs(os.path.join(self.tmp, "plugins"))
        with open(os.path.join(self.tmp, "plugins", "extra.py"), "w") as f:
            f.write("from reins import tool\n@tool\ndef wave():\n    '''Wave.'''\n    return 'waved'\n")
        path = self.write_config("[reins]\nplugins = ['plugins/extra.py']\n[agents.a]\nmodel = 'x'\ntools = ['wave']\n")
        try:
            load_config(path)
            self.assertEqual(tools.run_tool("wave", {}).text, "waved")
        finally:
            tools.TOOLS.pop("wave", None)

    def test_broken_plugin_is_a_config_error(self):
        with open(os.path.join(self.tmp, "bad.py"), "w") as f:
            f.write("raise ImportError('needs pyautogui')\n")
        with self.assertRaisesRegex(ConfigError, "needs pyautogui"):
            load_config(self.write_config("[reins]\nplugins = ['bad.py']\n[agents.a]\nmodel = 'x'\n"))

    def test_init_writes_valid_config_with_apps_for_this_os(self):
        dest = os.path.join(self.tmp, "new.toml")
        with mock.patch("sys.platform", "win32"):
            config.init_config(dest)
        with open(dest, "rb") as f:
            cfg = tomllib.load(f)
        self.assertEqual(cfg["apps"]["calculator"], "calc")
        self.assertIn("helper", cfg["agents"])
        self.assertTrue(load_config(dest))
        with self.assertRaisesRegex(ConfigError, "already exists"):
            config.init_config(dest)
