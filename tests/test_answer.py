import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from reposcope import answer, cli
from reposcope.models import CodeChunk, SearchResult

RESULTS = [
    SearchResult(
        chunk=CodeChunk("1", "/repo", "app.py", "python", "function", "login", 1, 2, "def login(): ..."),
        score=1.0,
    )
]


@pytest.fixture(autouse=True)
def local_model_with_a_key_present(monkeypatch):
    monkeypatch.setattr(answer, "_dotenv_loaded", True)  # ignore the developer's own .env
    monkeypatch.setenv("REPOSCOPE_LOCAL_MODEL", "tiny")
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    monkeypatch.setattr(answer, "_try_gemini_answer", lambda *a: pytest.fail("code left the computer"))


def test_local_model_answers(monkeypatch):
    seen = {}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            seen["path"] = self.path
            seen["body"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            reply = json.dumps({"choices": [{"message": {"content": " It is in app.py:1-2. "}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(reply)))
            self.end_headers()
            self.wfile.write(reply)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("REPOSCOPE_LOCAL_URL", f"http://127.0.0.1:{server.server_port}/v1/")
    try:
        assert answer.answer_from_results("where is login?", RESULTS) == (
            "It is in app.py:1-2.\n\nClosest matches:\n  app.py:1-2"
        )
    finally:
        server.shutdown()
        server.server_close()
    assert seen["path"] == "/v1/chat/completions"
    assert seen["body"]["model"] == "tiny"
    assert "def login()" in seen["body"]["messages"][1]["content"]


def test_local_server_down_lists_matches_and_stays_offline(monkeypatch):
    monkeypatch.setenv("REPOSCOPE_LOCAL_URL", "http://127.0.0.1:1/v1")
    out = answer.answer_from_results("where is login?", RESULTS)
    assert "did not answer" in out
    assert "app.py:1-2" in out


def test_configure_switches_between_local_and_key(monkeypatch, tmp_path):
    env = tmp_path / ".env"
    monkeypatch.setattr(answer, "USER_CONFIG_DIR", tmp_path)
    monkeypatch.setattr(answer, "USER_CONFIG_ENV", env)
    replies = iter(["4", "tiny", "2"])
    monkeypatch.setattr("builtins.input", lambda *a: next(replies))
    monkeypatch.setattr("getpass.getpass", lambda *a: "test-key")
    cli.main(["configure"])
    assert "REPOSCOPE_LOCAL_MODEL=tiny" in env.read_text()
    cli.main(["configure"])
    assert env.read_text() == "GEMINI_API_KEY=test-key\n"


def test_best_match_survives_the_cut_and_goes_last():
    def result(name):
        return SearchResult(CodeChunk(name, "/repo", "a.py", "python", "function", name, 1, 2, f"{name} " * 600), 1.0)

    context = answer.build_context([result("best"), result("second"), result("third")], max_chars=5_000, best_last=True)
    assert context.count("best") >= 600 and "third" not in context
    assert context.index("second") < context.index("best")
