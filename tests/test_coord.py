import os
import subprocess
import sys
import textwrap
import time

from helpers import ReinsTestCase

from reins import coord


class CoordinationTests(ReinsTestCase):
    def test_windows_get_unique_numbers_and_colors(self):
        a = coord.Instance().register("helper")
        b = coord.Instance().register("mini")
        c = coord.Instance().register("plus", color="red")
        self.addCleanup(lambda: [i.close() for i in (a, b, c)])
        self.assertEqual((a.n, b.n, c.n), (1, 2, 3))
        self.assertEqual((a.color, b.color, c.color), ("cyan", "magenta", "red"))
        self.assertEqual({p["agent"] for p in a.peers()}, {"mini", "plus"})

    def test_closed_window_frees_its_number_and_color(self):
        a = coord.Instance().register("helper")
        b = coord.Instance().register("mini")
        a.close()
        c = coord.Instance().register("plus")
        self.addCleanup(lambda: (b.close(), c.close()))
        self.assertEqual((c.n, c.color), (1, "cyan"))

    def test_crashed_window_is_cleaned_up(self):
        """A process that dies without closing must not block anything."""
        code = textwrap.dedent("""
            import os, sys
            sys.path.insert(0, sys.argv[1])
            from reins import coord
            coord.Instance().register("ghost")
            coord.INPUT.acquire({"instance": 1, "agent": "ghost"}, 1)
            os._exit(1)                      # crash: no close(), no release()
        """)
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        subprocess.run([sys.executable, "-c", code, root], check=False, env=os.environ.copy())
        me = coord.Instance().register("helper")
        self.addCleanup(me.close)
        self.assertEqual(me.n, 1)                            # took the dead window's slot
        self.assertEqual(me.peers(), [])
        lease = coord.InputLease()
        lease.acquire({"instance": 1, "agent": "helper"}, timeout=1)   # not stuck
        lease.release()

    def test_input_lease_is_exclusive_and_names_the_holder(self):
        first, second = coord.InputLease(), coord.InputLease()
        first.acquire({"instance": 1, "agent": "helper"}, timeout=1)
        waits = []
        second.on_wait = waits.append
        start = time.monotonic()
        with self.assertRaisesRegex(TimeoutError, "Reins 1 \\(helper\\)"):
            second.acquire({"instance": 2, "agent": "mini"}, timeout=0.3)
        self.assertGreaterEqual(time.monotonic() - start, 0.3)
        self.assertEqual(waits, ["Reins 1 (helper) is using them"])
        first.release()
        second.acquire({"instance": 2, "agent": "mini"}, timeout=1)
        self.assertTrue(second.held)
        second.release()

    def test_lease_works_across_processes(self):
        code = textwrap.dedent("""
            import sys, time
            sys.path.insert(0, sys.argv[1])
            from reins import coord
            lease = coord.InputLease()
            lease.acquire({"instance": 9, "agent": "other"}, 5)
            print("held", flush=True)
            time.sleep(1.0)
            lease.release()
        """)
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        proc = subprocess.Popen([sys.executable, "-c", code, root], stdout=subprocess.PIPE, text=True)
        self.addCleanup(proc.wait)
        self.assertEqual(proc.stdout.readline().strip(), "held")
        mine = coord.InputLease()
        start = time.monotonic()
        mine.acquire({"instance": 1, "agent": "helper"}, timeout=5)   # waits for the other process
        self.assertGreater(time.monotonic() - start, 0.5)
        mine.release()

    def test_activity_log_is_shared(self):
        a = coord.Instance().register("helper")
        b = coord.Instance().register("mini")
        coord.log_event(a, "helper", "open_app(browser) -> opened browser")
        coord.log_event(b, "mini", "open_url(x.com) -> opened\nhttps://x.com")
        a.close()
        b.close()
        log = coord.read_log(10)
        self.assertTrue(any("Reins 1" in line and "open_app" in line for line in log))
        self.assertTrue(all("\n" not in line for line in log))
        self.assertTrue(any("stopped" in line for line in log))

    def test_color_helpers(self):
        self.assertEqual(coord.ansi("green"), "32")
        self.assertEqual(coord.ansi("1;35"), "1;35")
        self.assertEqual(coord.hex_color("red"), "#ff1744")
