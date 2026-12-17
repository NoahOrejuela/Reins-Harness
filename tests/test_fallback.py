"""The fallback launcher. The launch tests run the real template scripts against
fake programs put on PATH, so they cover bash on Linux/macOS and PowerShell on Windows."""
import os
import shutil
import stat
import subprocess
import sys
import time
import unittest
from unittest import mock

from helpers import AppHarness, ReinsTestCase

from reins import fallback, tools

WIN = os.name == "nt"


def chat_only(body):
    """A model that talks about opening things instead of calling the tool."""
    return [{"content": "Sure! Click the menu and pick the program."}]


class FallbackCase(ReinsTestCase):
    def setUp(self):
        super().setUp()
        saved = dict(tools.SETTINGS)
        self.addCleanup(lambda: (tools.SETTINGS.clear(), tools.SETTINGS.update(saved)))
        tools.SETTINGS.clear()
        tools.SETTINGS.update(tools.DEFAULT_SETTINGS)
        self.addCleanup(setattr, fallback, "VERIFY_WAIT", fallback.VERIFY_WAIT)
        fallback.VERIFY_WAIT = 1.5
        self.bindir = os.path.join(self.tmp, "bin")
        os.makedirs(self.bindir)
        path = os.environ["PATH"]
        self.addCleanup(os.environ.__setitem__, "PATH", path)
        os.environ["PATH"] = self.bindir + os.pathsep + path

    def fake_program(self, name):
        """A 'program' that proves it ran by writing a marker file. Returns the marker path."""
        marker = os.path.join(self.tmp, name + ".ran")
        if WIN:
            with open(os.path.join(self.bindir, name + ".cmd"), "w") as f:
                f.write(f'@echo ran> "{marker}"\r\n')
        else:
            exe = os.path.join(self.bindir, name)
            with open(exe, "w") as f:
                f.write(f"#!/bin/sh\necho ran > '{marker}'\nsleep 2\n")
            os.chmod(exe, os.stat(exe).st_mode | stat.S_IEXEC)
        return marker

    def ran(self, marker, secs=8):
        end = time.time() + secs
        while time.time() < end:
            if os.path.exists(marker):
                return True
            time.sleep(0.05)
        return False


class DecideTests(FallbackCase):
    def test_close_names_resolve_to_the_apps_key(self):
        tools.SETTINGS["apps"] = {"calculator": "gnome-calculator", "editor": "gedit --new-window",
                                  "browser": "firefox", "terminal": "gnome-terminal", "files": "nautilus"}
        cases = {"calculator": "calculator", "the calculator app": "calculator", "calc": "calculator",
                 "Calculater": "calculator", "text editor": "editor", "notepad": "editor",
                 "gedit": "editor", "firefox": "browser", "browsers": "browser"}
        if fallback._os() == "linux":
            cases["kcalc"] = "calculator"          # another program from the same alias list
        for said, want in cases.items():
            self.assertEqual(fallback.resolve(said), want, said)

    def test_different_programs_are_not_close_enough(self):
        tools.SETTINGS["apps"] = {"terminal": "gnome-terminal", "files": "nautilus", "calculator": "calc"}
        for said in ["terminator", "tiles", "fires", "calendar", "calculus", "term"]:
            self.assertFalse(fallback.allowed(fallback.resolve(said)), said)

    def test_only_apps_names_by_default(self):
        tools.SETTINGS["apps"] = {"browser": "firefox"}
        res = fallback.decide("obs studio")
        self.assertIsInstance(res, fallback.Result)
        self.assertIn("not under [apps]", res.message())
        tools.SETTINGS["fallback_any"] = True
        plan = fallback.decide("obs studio")
        self.assertEqual(plan.candidates, ["obs studio", "obs-studio", "obsstudio"])
        self.assertNotIn("path", plan.strategies)

    def test_unlisted_names_never_run_a_bare_executable(self):
        # With fallback_any, `reboot`/`shutdown`/`logoff` with no arguments would do just that.
        tools.SETTINGS["fallback_any"] = True
        for name in ["reboot", "shutdown", "logoff", "rm"]:
            self.assertNotIn("path", fallback.decide(name).strategies, name)

    def test_shell_tricks_never_reach_a_script(self):
        tools.SETTINGS["fallback_any"] = True
        for evil in ["calc; rm -rf ~", "$(reboot)", "a`id`", "x|y", "../../bin/sh", "-rf", "a&b"]:
            plan = fallback.decide(evil)
            if isinstance(plan, fallback.Plan):
                for c in plan.candidates:
                    self.assertRegex(c, fallback.SAFE_NAME)
                    self.assertFalse(set(c) & set(";$`|/&\\"), c)

    def test_configured_program_is_tried_first(self):
        tools.SETTINGS["apps"] = {"browser": "cmd /c start msedge", "files": "open -a Finder",
                                  "editor": "gedit --new-window"}
        self.assertEqual(fallback.program_of("cmd /c start msedge"), "msedge")
        self.assertEqual(fallback.program_of("open -a Finder"), "Finder")
        self.assertEqual(fallback.program_of('cmd /c start "" msedge'), "msedge")
        self.assertEqual(fallback.program_of('"C:\\Program Files\\App\\app.exe" --x'), "app")
        self.assertEqual(fallback.program_of("/usr/bin/gnome-calculator"), "gnome-calculator")
        self.assertEqual(fallback.decide("editor").candidates[0], "gedit")

    def test_last_winner_goes_first(self):
        tools.SETTINGS["apps"] = {"calculator": "gnome-calculator"}
        for os_name in ("linux", "mac", "win"):           # each OS has its own ladder and aliases
            with self.subTest(os=os_name), mock.patch.object(fallback, "_os", lambda o=os_name: o):
                ladder = fallback.STRATEGIES[os_name]
                fallback._remember("calculator", ladder[-1], "calculator")
                plan = fallback.decide("calculator")
                self.assertEqual(plan.strategies[0], ladder[-1])
                self.assertEqual(plan.candidates[0].lower(), "calculator")

    def test_intent(self):
        tools.SETTINGS["apps"] = {"calculator": "calc", "browser": "firefox"}
        cases = {"open the calculator": "calculator", "Please launch the browser!": "browser",
                 "can you start calc for me": "calculator", "open youtube.com": None,
                 "could you please launch the web browser for me": "browser",
                 "please can you open the calculator?": "calculator", "open firefox": "browser",
                 "don't open the calculator": None, "open the calculator, then the browser": None,
                 "open the browser and go to github": None, "open steam": None, "what time is it": None}
        for text, want in cases.items():
            self.assertEqual(fallback.intent(text), want, text)


class ScriptContractTests(FallbackCase):
    """Every template must exit with exactly 10 when it finds nothing. A script that
    crashes (a typo, a missing cmdlet) exits 1 instead, which the ladder would
    silently treat as "not found", so this is what catches broken scripts."""

    def shells(self):
        if WIN:     # both PowerShells Reins may use: pwsh 7 and Windows PowerShell 5.1
            return [exe for exe in ("pwsh", "powershell") if shutil.which(exe)]
        return [sh for sh in ("bash", "sh") if shutil.which(sh)]

    def command(self, shell, script, arg):
        if WIN:
            return [shell, "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                    "-File", str(script), arg]
        return [shell, str(script), arg]

    def test_every_script_says_not_found_cleanly(self):
        folder = fallback.SCRIPTS / ("windows" if WIN else "posix")
        scripts = sorted(p for p in folder.iterdir() if not p.name.startswith("_"))
        self.assertGreaterEqual(len(scripts), 4)
        shells = self.shells()
        self.assertTrue(shells, "no shell to run the templates with")
        for shell in shells:
            for script in scripts:
                arg = "zzReinsNothingMatches" if script.stem == "verify" else "zz-reins-not-installed"
                with self.subTest(shell=shell, script=script.name):
                    p = subprocess.run(self.command(shell, script, arg), capture_output=True, text=True,
                                       timeout=60, stdin=subprocess.DEVNULL)
                    self.assertEqual(p.returncode, fallback.NOT_FOUND, p.stderr[-500:])


class LaunchTests(FallbackCase):
    def test_missing_command_falls_back_to_a_real_program(self):
        marker = self.fake_program("reinsfake")
        tools.SETTINGS["apps"] = {"reinsfake": "definitely-not-installed-xyz"}
        text = tools.run_tool("open_app", {"name": "reinsfake"}).text
        self.assertTrue(text.startswith("opened reinsfake ("), text)
        self.assertIn("via path", text)
        self.assertTrue(self.ran(marker), "the program never ran")
        self.assertEqual(fallback._cache()["reinsfake"]["strategy"], "path")

    def test_nothing_installed_reports_an_error_for_the_model(self):
        tools.SETTINGS["apps"] = {"zzqq": "definitely-not-installed-xyz"}
        text = tools.run_tool("open_app", {"name": "zzqq"}).text
        self.assertTrue(text.startswith("error: can't run"), text)
        self.assertIn("fallback: nothing worked", text)

    def test_fallback_off_means_plain_error(self):
        tools.SETTINGS.update(apps={"reinsfake": "definitely-not-installed-xyz"}, fallback=False)
        self.fake_program("reinsfake")
        text = tools.run_tool("open_app", {"name": "reinsfake"}).text
        self.assertTrue(text.startswith("error: can't run"), text)
        self.assertNotIn("fallback", text)

    def test_instant_crash_counts_as_a_failure(self):
        tools.SETTINGS.update(fallback=False, launch_check=3,
                              apps={"crashy": "cmd /c exit 3" if WIN else "sh -c 'exit 3'"})
        self.assertIn("exited right away (code 3)", tools.run_tool("open_app", {"name": "crashy"}).text)

    def test_near_miss_name_runs_the_configured_command_with_its_arguments(self):
        tools.SETTINGS["apps"] = {"editor": "gedit --new-window"}
        with mock.patch("subprocess.Popen") as popen:
            popen.return_value.wait.side_effect = tools.subprocess.TimeoutExpired("x", 1)
            self.assertEqual(tools.run_tool("open_app", {"name": "gedit"}).text, "opened editor")
        self.assertEqual(popen.call_args[0][0], ["gedit", "--new-window"])

    def test_a_crashed_program_is_not_retried_by_the_same_name(self):
        tools.SETTINGS.update(apps={"reinsfake": "reinsfake"}, launch_check=3)
        self.fake_program("reinsfake")
        with mock.patch.object(tools, "_launch", return_value="'reinsfake' exited right away (code 1)"), \
             mock.patch.object(fallback, "_exec", wraps=fallback._exec) as ex:
            tools.run_tool("open_app", {"name": "reinsfake"})
        tried = [(c.args[0].stem, c.args[1]) for c in ex.call_args_list]
        self.assertNotIn(("path", "reinsfake"), tried)

    @unittest.skipUnless(sys.platform.startswith("linux"), "only Linux names a script's process after the script")
    def test_verify_sees_the_process(self):
        self.fake_program("reinsverifyme")
        res = fallback.run(fallback.Plan("x", ["reinsverifyme"], ["path"], proc="reinsverif"))
        self.assertTrue(res.ok and res.verified, res)

    @unittest.skipUnless(sys.platform.startswith("linux"), ".desktop entries are Linux only")
    def test_desktop_entry_found_by_display_name(self):
        marker = self.fake_program("hidden-binary-name")
        share = os.path.join(self.tmp, "share")
        os.makedirs(os.path.join(share, "applications"))
        with open(os.path.join(share, "applications", "org.example.Paint.desktop"), "w") as f:
            f.write("[Desktop Entry]\nType=Application\nName=Fake Paint\nExec=hidden-binary-name\n")
        gtk = os.path.join(self.bindir, "gtk-launch")           # no desktop session in CI
        with open(gtk, "w") as f:
            f.write("#!/bin/sh\nexec hidden-binary-name\n")
        os.chmod(gtk, 0o755)
        with mock.patch.dict(os.environ, {"XDG_DATA_HOME": share}):
            tools.SETTINGS["fallback_any"] = True
            res = fallback.launch("fake paint")
        self.assertEqual((res.ok, res.strategy), (True, "desktop"), res.tried)
        self.assertTrue(self.ran(marker))


    @unittest.skipUnless(sys.platform.startswith("linux"), "Flatpak is Linux only")
    def test_flatpak_found_by_app_id_under_bash_and_sh(self):
        marker = self.fake_program("reinsflatpakapp")
        stub = os.path.join(self.bindir, "flatpak")             # prints like `flatpak list --columns=...`
        with open(stub, "w") as f:
            f.write('#!/bin/sh\nif [ "$1" = list ]; then printf "org.example.Other\\tOther\\n'
                    'org.gnome.Calculator\\tCalculator\\n"; else exec reinsflatpakapp; fi\n')
        os.chmod(stub, 0o755)
        tools.SETTINGS["apps"] = {"calculator": "definitely-not-installed-xyz"}
        for shell in ("bash", "sh"):
            fallback._cache_path().unlink(missing_ok=True)
            with mock.patch.object(fallback, "_command", lambda s, a, sh=shell: [sh, str(s), a]):
                res = fallback.run(fallback.Plan("calculator", ["calculator"], ["flatpak"]))
            self.assertTrue(res.ok, (shell, res.tried))
            self.assertTrue(self.ran(marker), shell)
            os.remove(marker)


class RescueTests(FallbackCase, AppHarness):
    def test_model_only_chats_so_reins_opens_it(self):
        app = self.make_app(chat_only)
        with mock.patch("subprocess.Popen") as popen, self.quiet():
            popen.return_value.wait.side_effect = tools.subprocess.TimeoutExpired("x", 1)
            app.ask(app.agent, "open the browser")
        self.assertEqual(popen.call_args[0][0][0], "firefox")
        self.assertEqual(app.agent.history[-1], {"role": "assistant", "content": "Opened browser."})

    def test_no_rescue_when_the_model_did_it(self):
        from helpers import tool_then_answer
        app = self.make_app(tool_then_answer)
        with mock.patch("subprocess.Popen") as popen, self.quiet():
            popen.return_value.wait.side_effect = tools.subprocess.TimeoutExpired("x", 1)
            app.ask(app.agent, "open the browser")
        self.assertEqual(popen.call_count, 1)

    def test_no_second_ladder_when_the_model_tried_and_failed(self):
        def tries_then_apologizes(body):
            if body["messages"][-1]["role"] == "tool":
                return [{"content": "Sorry, I couldn't."}]
            return [{"tool_calls": [{"index": 0, "id": "c1",
                                     "function": {"name": "open_app", "arguments": '{"name": "browser"}'}}]}]
        app = self.make_app(tries_then_apologizes)
        with mock.patch.object(tools, "_launch", return_value="can't run 'firefox'") as launch, \
             mock.patch.object(fallback, "launch", return_value=fallback.Result(False, "browser")) as fb, \
             self.quiet():
            app.ask(app.agent, "open the browser")
        self.assertEqual((launch.call_count, fb.call_count), (1, 1))

    def test_no_rescue_for_chat_only_agents_or_when_off(self):
        app = self.make_app(chat_only)
        with mock.patch("subprocess.Popen") as popen, self.quiet():
            app.ask(app.agents["chat"], "open the browser")
            tools.SETTINGS["rescue"] = False
            app.ask(app.agent, "open the browser")
        popen.assert_not_called()


if __name__ == "__main__":
    unittest.main()
