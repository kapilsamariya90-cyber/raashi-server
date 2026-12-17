"""Tests for the Raashi answer server (cloud version).

Run from the folder that holds server.py:
  python3 -I -m unittest test_server -v
"""

import json
import os
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# Local test servers must not go through a web proxy.
for _name in ("NO_PROXY", "no_proxy"):
    os.environ[_name] = "127.0.0.1,localhost"

import server  # noqa: E402

FAKE_KEY = "unit-test-placeholder-key"
FAKE_SECRET = "unit-test-placeholder-secret"


class FakeUpstream(BaseHTTPRequestHandler):
    """Stands in for the AI service. Records what it received; never talks to the internet."""
    seen = {}
    calls = 0
    reply_content = "यह जवाब है।"
    reply_status = 200

    def log_message(self, fmt, *args):
        pass

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        FakeUpstream.calls += 1
        FakeUpstream.seen = {
            "path": self.path,
            "auth": self.headers.get("Authorization"),
            "ctype": self.headers.get("Content-Type"),
            "model": body.get("model"),
            "roles": [m.get("role") for m in body.get("messages", [])],
            "system": body["messages"][0]["content"],
            "user": body["messages"][-1]["content"],
        }
        if FakeUpstream.reply_status != 200:
            data = b'{"error": {"message": "fake failure"}}'
            self.send_response(FakeUpstream.reply_status)
        else:
            content = FakeUpstream.reply_content
            data = json.dumps({"choices": [{"index": 0, "message": {"role": "assistant",
                                                                    "content": content}}]},
                              ensure_ascii=False).encode("utf-8")
            self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def start(config):
    srv = server.build_server(config)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, "http://127.0.0.1:%d" % srv.server_address[1]


def stop(srv):
    srv.shutdown()
    srv.server_close()


def request(base, path, obj=None, headers=None, method=None):
    data = json.dumps(obj).encode("utf-8") if obj is not None else None
    h = {"Content-Type": "application/json"}
    h.update(headers or {})
    req = urllib.request.Request(base + path, data=data, method=method or ("POST" if data else "GET"),
                                 headers=h)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8")


class ConfigTests(unittest.TestCase):

    def test_default_bind_is_all_interfaces(self):
        c = server.load_config({})
        self.assertEqual(c["host"], "0.0.0.0")

    def test_default_port_is_8080(self):
        self.assertEqual(server.load_config({})["port"], 8080)

    def test_port_env_is_used_first(self):
        c = server.load_config({"PORT": "10000", "RAASHI_PORT": "9001"})
        self.assertEqual(c["port"], 10000)

    def test_raashi_port_is_second_choice(self):
        self.assertEqual(server.load_config({"RAASHI_PORT": "9001"})["port"], 9001)

    def test_blank_port_falls_back(self):
        self.assertEqual(server.load_config({"PORT": " ", "RAASHI_PORT": ""})["port"], 8080)

    def test_default_ai_url_and_model_are_gemini(self):
        c = server.load_config({})
        self.assertEqual(c["api_url"],
                         "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions")
        self.assertEqual(c["model"], "gemini-3.5-flash-lite")

    def test_env_overrides_ai_url_and_model(self):
        c = server.load_config({"RAASHI_AI_API_URL": "http://x/y", "RAASHI_AI_MODEL": "m2"})
        self.assertEqual(c["api_url"], "http://x/y")
        self.assertEqual(c["model"], "m2")

    def test_no_key_is_placeholder(self):
        self.assertEqual(server.mode_of(server.load_config({})), "placeholder")

    def test_key_alone_is_live_with_defaults(self):
        c = server.load_config({"RAASHI_AI_API_KEY": FAKE_KEY})
        self.assertEqual(server.mode_of(c), "live")

    def test_no_key_in_code(self):
        here = os.path.dirname(os.path.abspath(__file__))
        for name in ("server.py", "render.yaml", "README.md"):
            path = os.path.join(here, name)
            if os.path.exists(path):
                with open(path, encoding="utf-8") as f:
                    self.assertNotIn("AIza", f.read(), name)


class SecretTests(unittest.TestCase):

    def test_no_secret_set_allows_everything(self):
        c = server.load_config({})
        self.assertTrue(server.secret_ok(c, None))

    def test_secret_must_match_exactly(self):
        c = server.load_config({"RAASHI_APP_SECRET": FAKE_SECRET})
        self.assertTrue(server.secret_ok(c, FAKE_SECRET))
        self.assertFalse(server.secret_ok(c, None))
        self.assertFalse(server.secret_ok(c, ""))
        self.assertFalse(server.secret_ok(c, FAKE_SECRET + "x"))
        self.assertFalse(server.secret_ok(c, FAKE_SECRET.upper()))


class ServerTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.upstream = ThreadingHTTPServer(("127.0.0.1", 0), FakeUpstream)
        threading.Thread(target=cls.upstream.serve_forever, daemon=True).start()
        cls.upstream_url = "http://127.0.0.1:%d/v1beta/openai/chat/completions" % \
            cls.upstream.server_address[1]

    @classmethod
    def tearDownClass(cls):
        cls.upstream.shutdown()
        cls.upstream.server_close()

    def setUp(self):
        FakeUpstream.calls = 0
        FakeUpstream.reply_content = "यह जवाब है।"
        FakeUpstream.reply_status = 200

    def cfg(self, **over):
        c = {"api_key": "", "api_url": server.DEFAULT_AI_API_URL, "model": server.DEFAULT_AI_MODEL,
             "host": "127.0.0.1", "port": 0, "app_secret": ""}
        c.update(over)
        return c

    def test_health_is_open_and_fast_without_calling_ai(self):
        srv, base = start(self.cfg(api_key=FAKE_KEY, api_url=self.upstream_url,
                                   app_secret=FAKE_SECRET))
        try:
            t0 = time.time()
            status, text = request(base, "/health")
            elapsed = time.time() - t0
            self.assertEqual(status, 200)
            body = json.loads(text)
            self.assertTrue(body["ok"])
            self.assertEqual(body["mode"], "live")
            self.assertLess(elapsed, 2.0)
            self.assertEqual(FakeUpstream.calls, 0)
            self.assertNotIn(FAKE_KEY, text)
        finally:
            stop(srv)

    def test_health_placeholder_mode(self):
        srv, base = start(self.cfg())
        try:
            status, text = request(base, "/health")
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(text)["mode"], "placeholder")
        finally:
            stop(srv)

    def test_unknown_path_is_404(self):
        srv, base = start(self.cfg())
        try:
            self.assertEqual(request(base, "/nope")[0], 404)
        finally:
            stop(srv)

    def test_placeholder_answers_in_hindi_and_echoes_question(self):
        srv, base = start(self.cfg())
        try:
            status, text = request(base, "/ask", {"question": "भारत की राजधानी क्या है"})
            self.assertEqual(status, 200)
            body = json.loads(text)
            self.assertEqual(body["mode"], "placeholder")
            self.assertIn("भारत की राजधानी क्या है", body["answer"])
        finally:
            stop(srv)

    def test_live_path_sends_expected_request_and_returns_answer(self):
        srv, base = start(self.cfg(api_key=FAKE_KEY, api_url=self.upstream_url, model="model-x"))
        try:
            status, text = request(base, "/ask", {"question": "नमस्ते"})
            self.assertEqual(status, 200)
            body = json.loads(text)
            self.assertEqual(body["answer"], "यह जवाब है।")
            self.assertEqual(body["mode"], "live")
            self.assertNotIn(FAKE_KEY, text)
            seen = FakeUpstream.seen
            self.assertEqual(seen["path"], "/v1beta/openai/chat/completions")
            self.assertEqual(seen["auth"], "Bearer " + FAKE_KEY)
            self.assertEqual(seen["ctype"], "application/json")
            self.assertEqual(seen["model"], "model-x")
            self.assertEqual(seen["roles"], ["system", "user"])
            self.assertEqual(seen["user"], "नमस्ते")
            self.assertIn("रासी", seen["system"])
            self.assertIn("कपिल", seen["system"])
        finally:
            stop(srv)

    def test_system_prompt_is_hindi_and_short_and_hides_vendor(self):
        self.assertIn("1 से 3", server.SYSTEM_PROMPT)
        self.assertIn("महिला", server.SYSTEM_PROMPT)
        for word in ("Gemini", "Google", "OpenAI", "Claude", "Anthropic", "Gemma", "LLM"):
            self.assertNotIn(word, server.SYSTEM_PROMPT)

    def test_live_path_uses_defaults_when_only_key_is_set(self):
        # Default URL is Google's endpoint; here we only check the built config, no network call.
        c = server.load_config({"RAASHI_AI_API_KEY": FAKE_KEY})
        self.assertTrue(c["api_url"].startswith("https://generativelanguage.googleapis.com/"))
        self.assertTrue(c["api_url"].endswith("/chat/completions"))

    def test_upstream_error_returns_hindi_message_without_details(self):
        FakeUpstream.reply_status = 500
        srv, base = start(self.cfg(api_key=FAKE_KEY, api_url=self.upstream_url, model="m"))
        try:
            status, text = request(base, "/ask", {"question": "नमस्ते"})
            self.assertEqual(status, 502)
            self.assertEqual(json.loads(text)["error"], server.REPLY_UNAVAILABLE)
            self.assertNotIn(FAKE_KEY, text)
            self.assertNotIn("fake failure", text)
        finally:
            stop(srv)

    def test_connection_failure_returns_hindi_message(self):
        srv, base = start(self.cfg(api_key=FAKE_KEY, api_url="http://127.0.0.1:1/none", model="m"))
        try:
            status, text = request(base, "/ask", {"question": "नमस्ते"})
            self.assertEqual(status, 502)
            self.assertEqual(json.loads(text)["error"], server.REPLY_UNAVAILABLE)
            self.assertNotIn(FAKE_KEY, text)
        finally:
            stop(srv)

    def test_reply_without_text_returns_hindi_message(self):
        FakeUpstream.reply_content = None
        srv, base = start(self.cfg(api_key=FAKE_KEY, api_url=self.upstream_url, model="m"))
        try:
            status, text = request(base, "/ask", {"question": "नमस्ते"})
            self.assertEqual(status, 502)
            self.assertEqual(json.loads(text)["error"], server.REPLY_UNAVAILABLE)
        finally:
            stop(srv)

    def test_secret_required_when_set(self):
        srv, base = start(self.cfg(app_secret=FAKE_SECRET))
        try:
            self.assertEqual(request(base, "/ask", {"question": "नमस्ते"})[0], 401)
            self.assertEqual(request(base, "/ask", {"question": "नमस्ते"},
                                     headers={"X-Raashi-Secret": "wrong"})[0], 401)
            status, text = request(base, "/ask", {"question": "नमस्ते"},
                                   headers={"X-Raashi-Secret": FAKE_SECRET})
            self.assertEqual(status, 200)
            self.assertNotIn(FAKE_SECRET, text)
        finally:
            stop(srv)

    def test_secret_not_needed_when_not_set(self):
        srv, base = start(self.cfg())
        try:
            self.assertEqual(request(base, "/ask", {"question": "नमस्ते"})[0], 200)
        finally:
            stop(srv)

    def test_secret_check_happens_before_upstream_call(self):
        srv, base = start(self.cfg(api_key=FAKE_KEY, api_url=self.upstream_url, model="m",
                                   app_secret=FAKE_SECRET))
        try:
            self.assertEqual(request(base, "/ask", {"question": "नमस्ते"})[0], 401)
            self.assertEqual(FakeUpstream.calls, 0)
        finally:
            stop(srv)

    def test_empty_or_missing_question_is_rejected(self):
        srv, base = start(self.cfg())
        try:
            self.assertEqual(request(base, "/ask", {"question": "   "})[0], 400)
            self.assertEqual(request(base, "/ask", {})[0], 400)
            self.assertEqual(request(base, "/ask", {"question": 5})[0], 400)
        finally:
            stop(srv)

    def test_long_question_is_cut(self):
        srv, base = start(self.cfg())
        try:
            status, text = request(base, "/ask", {"question": "अ" * 5000})
            self.assertEqual(status, 200)
            self.assertLess(len(json.loads(text)["answer"]), 1500)
        finally:
            stop(srv)


if __name__ == "__main__":
    unittest.main()
