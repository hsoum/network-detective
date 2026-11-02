"""The real vendor SDKs against a loopback server: checks that our call shapes are accepted. Skipped unless `uv sync --extra llm`."""
import http.server                                                      # tiny local server standing in for the vendor API
import json                                                             # request and response bodies
import threading                                                        # server runs beside the test

import pytest                                                           # skips and fixtures

from agent import llm                                                   # module under test

TICKET = "inet_ok\n;; communications error to 10.200.0.2#53: connection refused\n---\ncode=000 dns=0.000000 conn=0.000000 total=0.008149"  # tests/test_lab_user_check.py DNS_DOWN
ANTHROPIC_REPLY = {                                                     # Messages API reply shape
    "id": "msg_01", "type": "message", "role": "assistant", "model": "claude-sonnet-4-6",  # identity
    "stop_reason": "end_turn", "stop_sequence": None,                   # why it stopped
    "content": [{"type": "text", "text": '{"A": 0.8, "B": 0.1}'}],      # the verbalised top-2 answer
    "usage": {"input_tokens": 123, "output_tokens": 17},                # token counts we read
}
OPENAI_REPLY = {                                                        # Responses API reply shape
    "id": "resp_01", "object": "response", "created_at": 0, "status": "completed", "model": "gpt-6.1-sol",  # identity
    "parallel_tool_calls": True, "tool_choice": "auto", "tools": [],    # fields the SDK model expects
    "output": [{"type": "message", "id": "msg_01", "status": "completed", "role": "assistant",  # one assistant message
                "content": [{"type": "output_text", "text": '{"A": 0.8, "B": 0.1}', "annotations": []}]}],  # the verbalised top-2 answer
    "usage": {"input_tokens": 200, "input_tokens_details": {"cached_tokens": 0}, "output_tokens": 30,  # token counts we read
              "output_tokens_details": {"reasoning_tokens": 10}, "total_tokens": 230},  # reasoning tokens are inside output_tokens
}


class Handler(http.server.BaseHTTPRequestHandler):                      # plays the vendor API
    def do_POST(self):                                                  # every request is a POST
        raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))  # request body
        self.server.seen.append((self.path, {k.lower(): v for k, v in self.headers.items()}, json.loads(raw)))  # for assertions
        reply = ANTHROPIC_REPLY if self.path.endswith("/messages") else OPENAI_REPLY  # which API was called
        data = json.dumps(reply).encode()                               # response body
        self.send_response(200)                                         # status line
        self.send_header("Content-Type", "application/json")            # body type
        self.send_header("Content-Length", str(len(data)))              # body size
        self.end_headers()                                              # end of headers
        self.wfile.write(data)                                          # body

    def log_message(self, *args):                                       # keep pytest output clean
        pass                                                            # no access log


@pytest.fixture()                                                       # a fresh server per test
def server(monkeypatch):                                                # yields (server, port)
    for name in ("no_proxy", "NO_PROXY"):                               # never route loopback traffic through a proxy
        monkeypatch.setenv(name, "127.0.0.1")                           # the SDKs' HTTP clients honour these
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)    # port 0 = any free port
    srv.seen = []                                                       # requests received
    threading.Thread(target=srv.serve_forever, daemon=True).start()     # serve in the background
    yield srv, srv.server_address[1]                                    # to the test
    srv.shutdown()                                                      # stop serving
    srv.server_close()                                                  # release the port


def anthropic_provider(port, model):                                    # AnthropicProvider on the real SDK, pointed at loopback
    anthropic = pytest.importorskip("anthropic")                        # skip when the optional SDK is absent
    client = anthropic.Anthropic(api_key="test-key", base_url=f"http://127.0.0.1:{port}", max_retries=0)  # no retries: fail fast
    return llm.AnthropicProvider(model, client=client)                  # our provider around the real client


def test_anthropic_sdk_accepts_our_request_for_a_model_that_takes_temperature(server):  # extra_body is the only way to send it
    srv, port = server                                                  # loopback server
    b, t_in, t_out, _ = anthropic_provider(port, "claude-sonnet-4-6").belief(TICKET, [])  # one real SDK call
    path, headers, body = srv.seen[0]                                   # what arrived on the wire
    assert path == "/v1/messages" and headers["x-api-key"] == "test-key"  # endpoint and auth
    assert body["temperature"] == 0 and body["output_config"] == {"effort": "low"}  # decoding pinned, shallow thinking
    assert body["model"] == "claude-sonnet-4-6" and body["system"] == llm.SYSTEM and body["max_tokens"] == llm.DEFAULT_MAX_TOKENS  # required parts
    assert body["messages"] == llm.build_messages(TICKET, [])           # the arm C prompt, unchanged
    assert (t_in, t_out) == (123, 17) and b[0] == pytest.approx(0.8)    # usage fields read from the real response object


def test_anthropic_sdk_request_for_a_model_that_rejects_temperature(server):  # nothing about sampling is sent
    srv, port = server                                                  # loopback server
    anthropic_provider(port, "claude-sonnet-5-5").belief(TICKET, [])    # one real SDK call
    body = srv.seen[0][2]                                               # the request body
    assert "temperature" not in body and body["output_config"] == {"effort": "low"}  # the model would answer 400 otherwise


def test_openai_sdk_accepts_our_request(server):                        # Responses API
    openai = pytest.importorskip("openai")                              # skip when the optional SDK is absent
    srv, port = server                                                  # loopback server
    client = openai.OpenAI(api_key="test-key", base_url=f"http://127.0.0.1:{port}/v1", max_retries=0)  # no retries: fail fast
    b, t_in, t_out, _ = llm.OpenAIProvider("gpt-6.1-sol", client=client).belief(TICKET, [])  # one real SDK call
    path, headers, body = srv.seen[0]                                   # what arrived on the wire
    assert path == "/v1/responses" and headers["authorization"] == "Bearer test-key"  # endpoint and auth
    assert body["reasoning"] == {"effort": "low"} and "temperature" not in body  # reasoning model: effort, no temperature
    assert body["instructions"] == llm.SYSTEM and body["input"] == llm.build_messages(TICKET, []) and body["max_output_tokens"] == llm.DEFAULT_MAX_TOKENS  # prompt parts
    assert (t_in, t_out) == (200, 30) and b[0] == pytest.approx(0.8)    # usage and output_text read from the real response object
