"""Shared test fixtures: a fake model server and a throwaway state folder."""
import contextlib
import http.server
import io
import json
import os
import tempfile
import threading
import unittest


class FakeModel(http.server.BaseHTTPRequestHandler):
    """Streams canned replies in OpenAI format. `script` decides what to send."""
    script = staticmethod(lambda body: [{"content": "hi"}])
    requests = []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeModel.requests.append(body)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for delta in FakeModel.script(body):
            self.wfile.write(f"data: {json.dumps({'choices': [{'delta': delta}]})}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")

    def log_message(self, *args):
        pass


class ReinsTestCase(unittest.TestCase):
    """Each test gets its own REINS_HOME, so tests never see each other's windows."""

    def setUp(self):
        # Registered first, so it runs LAST (cleanups run in reverse). On Windows
        # the folder can't be deleted while a test's lock files are still open.
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        old_home = os.environ.get("REINS_HOME")
        self.addCleanup(lambda: os.environ.pop("REINS_HOME", None) if old_home is None
                        else os.environ.__setitem__("REINS_HOME", old_home))
        os.environ["REINS_HOME"] = tmp.name
        self.tmp = tmp.name

    def start_server(self, script):
        FakeModel.script = staticmethod(script)
        FakeModel.requests = []
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeModel)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}/v1"

    def write_config(self, text):
        path = os.path.join(self.tmp, "agents.toml")
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path


def tool_then_answer(body):
    """Ask for open_app (split into pieces like a real stream), then answer."""
    last = body["messages"][-1]
    if last["role"] == "user" and "open" in str(last["content"]):
        return [{"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "open_", "arguments": ""}}]},
                {"tool_calls": [{"index": 0, "function": {"name": "app", "arguments": '{"name": "brow'}}]},
                {"tool_calls": [{"index": 0, "function": {"arguments": 'ser"}'}}]}]
    if last["role"] == "tool":
        return [{"content": f"Done ({last['content']})"}]
    return [{"content": "<think>x</think>Hello!"}]


class AppHarness:
    """Builds a real App against the fake model server."""

    def make_app(self, script, extra="", reins="warm_up = false"):
        url = self.start_server(script)
        path = self.write_config(f"""
[reins]
{reins}
[apps]
browser = "firefox"
[defaults]
endpoint = "{url}"
[agents.helper]
model = "qwen3:1.7b"
think = false
[agents.chat]
model = "qwen3:0.6b"
tools = []
{extra}
""")
        from reins.app import App
        app = App(path)
        self.addCleanup(app.instance.close)
        return app

    def quiet(self):
        return contextlib.redirect_stdout(io.StringIO())
