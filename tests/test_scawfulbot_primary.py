import hashlib
import http.client
import json
import threading
import time
from unittest.mock import Mock

import pytest

from scripts.windows import scawfulbot_primary as primary


@pytest.fixture
def instance(monkeypatch, tmp_path):
    file = tmp_path / "test.bin"
    file.write_bytes(b"approved")
    monkeypatch.setattr(primary, "WEIGHTS", file)
    monkeypatch.setattr(primary, "EXE", file)
    monkeypatch.setattr(
        primary, "DIGEST", hashlib.sha256(file.read_bytes()).hexdigest()
    )
    engine = primary.Engine(primary.verify())
    monkeypatch.setattr(primary, "engine", engine, raising=False)
    monkeypatch.setattr(primary, "gpu_available", lambda cold: True)
    monkeypatch.setattr(engine, "start", Mock())
    monkeypatch.setattr(
        engine,
        "call",
        Mock(
            return_value={
                "model": primary.MODEL,
                "choices": [{"message": {"content": "hi"}}],
            }
        ),
    )
    with primary.Primary(("127.0.0.1", 0), primary.Upstream) as server:
        t = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        t.start()

        def request(path="/v1/models", body=None, **headers):
            conn = http.client.HTTPConnection(*server.server_address, timeout=3)
            try:
                conn.request(
                    "POST" if body else "GET",
                    path,
                    json.dumps(body) if body else None,
                    {
                        "Host": "127.0.0.1:4124",
                        "Content-Type": "application/json",
                        **headers,
                    },
                )
                response = conn.getresponse()
                return response.status, json.load(response)
            finally:
                conn.close()

        yield request, engine
        server.shutdown()
        t.join(2)


CHAT = "/v1/chat/completions"
BODY = {"model": primary.MODEL, "messages": [{"role": "user", "content": "hi"}]}


def test_only_pinned_model_and_no_inference_on_probe(instance):
    request, engine = instance
    assert [m["id"] for m in request()[1]["data"]] == [primary.MODEL]
    assert request("/api/v0/models/" + primary.MODEL)[1]["state"] == "not-loaded"
    assert request("/api/v1/models")[0] == 404
    assert request(Host="example.org")[0] == 403
    assert request(Origin="http://127.0.0.1:1234")[0] == 403
    assert request("/v1/embeddings", BODY)[0] == 404
    assert request(CHAT, {**BODY, "model": "gemma12"})[0] == 400
    assert request(CHAT, {**BODY, "messages": []})[0] == 400
    assert request(CHAT, {**BODY, "max_tokens": -1})[0] == 400
    engine.start.assert_not_called()


def test_native_contract_and_changed_weights(instance):
    request, engine = instance
    assert (
        request(CHAT, {**BODY, "tools": ["ignore"], "chat_template": "ignore"})[0]
        == 200
    )
    assert set(engine.call.call_args.args[-1]) == {
        "model",
        "messages",
        "stream",
        "max_tokens",
    }
    primary.WEIGHTS.write_bytes(b"changed")
    with pytest.raises(ValueError):
        primary.verify()
    assert request()[0] == 503
    assert request(CHAT, BODY)[0] == 503
    assert engine.start.call_count == 1


@pytest.mark.parametrize(
    "row,allow",
    [
        ("400, 70, 22000", True),
        ("425, 60, 25000", False),
        ("400, 80, 15000", False),
        ("400, 50, 10000", False),
    ],
)
def test_gpu_gate(row, allow, monkeypatch):
    monkeypatch.setattr(primary.subprocess, "check_output", lambda *a, **kw: row)
    assert primary.gpu_available(True) == allow


def test_failed_or_wrong_reply(instance, monkeypatch):
    request, engine = instance
    engine.call.return_value = {
        "model": "wrong",
        "choices": [{"message": {"content": "hi"}}],
    }
    assert request(CHAT, BODY)[0] == 503
    engine.call.side_effect = TimeoutError
    assert request(CHAT, BODY)[0] == 503
    monkeypatch.setattr(primary, "gpu_available", lambda cold: False)
    assert request(CHAT, BODY)[0] == 503
    assert engine.start.call_count == 2


def test_idle_releases_only_owned_child(instance):
    _, engine = instance
    proc = Mock()
    proc.poll.return_value = None
    engine.proc = proc
    engine.last = time.monotonic() - primary.IDLE_SECONDS - 1
    for _ in range(100):
        if engine.proc is None:
            break
        time.sleep(0.01)
    proc.terminate.assert_called_once()
    assert engine.proc is None
