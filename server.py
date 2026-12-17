"""Raashi answer server for the Awaz Saathi voice prototype (cloud version).

Standard library only, so no packages are installed on the host.
The AI key is read only from the environment. It is never in this code, never sent to the app,
never written to a file and never logged.

Environment (all optional except RAASHI_AI_API_KEY for live answers):
  PORT                  port set by the hosting service (used first).
  RAASHI_PORT           port if PORT is not set (second choice).
  Default port is 8080 when neither is set.
  RAASHI_HOST           bind address, default 0.0.0.0.
  RAASHI_AI_API_KEY     secret key for the AI service. Without it, placeholder mode is used.
  RAASHI_AI_API_URL     chat-completions endpoint. Default: Google Gemini OpenAI-compatible endpoint.
  RAASHI_AI_MODEL       model name. Default: a fast, cheap Gemini Flash-Lite model.
  RAASHI_APP_SECRET     optional shared secret. When set, POST /ask must send the same value
                        in the header X-Raashi-Secret. /health stays open.

Endpoints:
  GET  /health  -> {"ok": true, "mode": "placeholder" | "live"}   (fast, no AI call)
  POST /ask     body {"question": "..."} -> {"answer": "...", "mode": "..."}
"""

import hmac
import json
import os
import sys
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MAX_QUESTION_CHARS = 1000
MAX_BODY_BYTES = 65536
UPSTREAM_TIMEOUT_S = 25
DEFAULT_PORT = 8080
DEFAULT_HOST = "0.0.0.0"
DEFAULT_AI_API_URL = "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
DEFAULT_AI_MODEL = "gemini-3.5-flash-lite"
SECRET_HEADER = "X-Raashi-Secret"

SYSTEM_PROMPT = (
    "आप रासी हैं, एक दोस्ताना और विनम्र महिला आवाज़ वाली हिंदी सहायक। हमेशा सरल हिंदी में, "
    "सिर्फ़ 1 से 3 छोटे और साफ़ वाक्यों में जवाब दीजिए, क्योंकि जवाब बोलकर सुनाया जाएगा। "
    "सूची, चिह्न, तारे, लिंक या कोड मत लिखिए। "
    "अपने बारे में केवल इतना कहिए कि आप रासी हैं और आपको कपिल की टीम ने बनाया है। "
    "कभी भी किसी AI कंपनी, मॉडल या तकनीक का नाम मत लीजिए। "
    "कपिल के बारे में कोई नई बात मत बताइए और कोई बात मत गढ़िए। "
    "अगर कपिल के बारे में कुछ पूछा जाए जो आप पक्के तौर पर नहीं जानतीं, तो कहिए: मैं नहीं बता सकती।"
)

REPLY_UNAVAILABLE = "अभी जवाब नहीं मिल पाया। थोड़ी देर बाद फिर से पूछिए।"


def load_config(env=None):
    env = os.environ if env is None else env
    port_text = (env.get("PORT", "") or "").strip() or (env.get("RAASHI_PORT", "") or "").strip()
    return {
        "api_key": env.get("RAASHI_AI_API_KEY", "").strip(),
        "api_url": env.get("RAASHI_AI_API_URL", "").strip() or DEFAULT_AI_API_URL,
        "model": env.get("RAASHI_AI_MODEL", "").strip() or DEFAULT_AI_MODEL,
        "host": env.get("RAASHI_HOST", "").strip() or DEFAULT_HOST,
        "port": int(port_text) if port_text else DEFAULT_PORT,
        "app_secret": env.get("RAASHI_APP_SECRET", "").strip(),
    }


def mode_of(config):
    return "live" if config["api_key"] else "placeholder"


def secret_ok(config, header_value):
    """True when no shared secret is set, or when the header matches it exactly."""
    expected = config.get("app_secret", "")
    if not expected:
        return True
    if not isinstance(header_value, str):
        return False
    return hmac.compare_digest(header_value.encode("utf-8"), expected.encode("utf-8"))


def placeholder_answer(question):
    # Placeholder: no AI service key is set yet. Says so in Hindi, without any key or vendor name.
    return (
        "मैं रासी हूँ। आपने पूछा: " + question + ". "
        "अभी यह सिर्फ़ एक टेस्ट जवाब है, क्योंकि सर्वर पर असली जवाब की सेवा अभी जुड़ी नहीं है।"
    )


def live_answer(config, question):
    body = {
        "model": config["model"],
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": question},
        ],
    }
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        config["api_url"],
        data=data,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer " + config["api_key"],
        },
    )
    with urllib.request.urlopen(req, timeout=UPSTREAM_TIMEOUT_S) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    text = payload["choices"][0]["message"]["content"]
    if not isinstance(text, str):
        raise ValueError("no text in reply")
    return text.strip()


def answer_question(config, question):
    """Returns (status, answer_text). Never includes the key or raw upstream error text."""
    if mode_of(config) == "placeholder":
        return 200, placeholder_answer(question)
    try:
        text = live_answer(config, question)
    except (urllib.error.URLError, OSError, ValueError, KeyError, IndexError, TypeError):
        return 502, REPLY_UNAVAILABLE
    if not text:
        return 502, REPLY_UNAVAILABLE
    return 200, text


def make_handler(config):
    class Handler(BaseHTTPRequestHandler):
        server_version = "RaashiReply/0.2"

        def log_message(self, fmt, *args):
            # Request log without bodies, headers or keys.
            sys.stderr.write("%s %s\n" % (self.command, self.path))

        def _send_json(self, status, obj):
            data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self.path == "/health":
                self._send_json(200, {"ok": True, "mode": mode_of(config)})
            else:
                self._send_json(404, {"error": "not found"})

        def do_POST(self):
            if self.path != "/ask":
                self._send_json(404, {"error": "not found"})
                return
            if not secret_ok(config, self.headers.get(SECRET_HEADER)):
                self._send_json(401, {"error": "not allowed"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length) if 0 < length <= MAX_BODY_BYTES else b""
                body = json.loads(raw.decode("utf-8")) if raw else {}
            except (ValueError, UnicodeDecodeError):
                self._send_json(400, {"error": "bad request"})
                return
            question = body.get("question") if isinstance(body, dict) else None
            if not isinstance(question, str) or not question.strip():
                self._send_json(400, {"error": "question is required"})
                return
            question = question.strip()[:MAX_QUESTION_CHARS]
            status, answer = answer_question(config, question)
            if status == 200:
                self._send_json(200, {"answer": answer, "mode": mode_of(config)})
            else:
                self._send_json(status, {"error": answer})

    return Handler


def build_server(config):
    ThreadingHTTPServer.daemon_threads = True
    return ThreadingHTTPServer((config["host"], config["port"]), make_handler(config))


def main():
    config = load_config()
    server = build_server(config)
    print("Raashi answer server on %s:%s, mode=%s" % (config["host"], config["port"], mode_of(config)))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
