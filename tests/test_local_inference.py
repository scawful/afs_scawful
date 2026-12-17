from types import SimpleNamespace
import json
import pytest
from scripts import local_inference as chat


def test_safe_presets(tmp_path):
    chat.presets(tmp_path)
    chat.presets(tmp_path)
    paths = list(tmp_path.glob("*.preset.json"))
    assert len(paths) == 7
    for path in paths:
        data = json.loads(path.read_text())
        assert data["operation"]["fields"][-1]["value"] == {"type": "none"}
        assert data["load"]["fields"][0]["value"] in (8192, 16384)
    paths[0].write_text("{}")
    with pytest.raises(ValueError):
        chat.presets(tmp_path)


@pytest.mark.parametrize(
    "extra",
    [{"role": "system"}, {"tool_calls": []}, {"content": ""}, {"content": "x" * 18001}],
)
def test_refuses_tools_system_prompts_and_oversize(extra):
    with pytest.raises(ValueError):
        chat.validate(
            {
                "model": "gemma12",
                "messages": [dict({"role": "user", "content": "hello"}, **extra)],
            }
        )


def test_non_gateway_session_protected(monkeypatch):
    monkeypatch.setattr(
        chat,
        "api",
        lambda _: {
            "models": [
                {
                    "key": chat.PROFILES["gemma12"][2],
                    "loaded_instances": [{"id": "my-editor"}],
                }
            ]
        },
    )
    with pytest.raises(RuntimeError, match="active"):
        chat.prepare("gemma12")


def test_private_hosts_and_peer():
    req = SimpleNamespace(
        server=SimpleNamespace(server_address=("100.64.0.2", 18766), peer="100.64.0.3"),
        client_address=("100.64.0.3", 45111),
        headers={"Host": "100.64.0.2:18766"},
    )
    assert chat.Handler.allowed(req)
    req.headers["Origin"] = "https://example.com"
    assert not chat.Handler.allowed(req)
    req.headers.pop("Origin")
    req.client_address = ("100.64.0.4", 45111)
    assert not chat.Handler.allowed(req)


def test_vision_rejects_unreviewed_inputs():
    import base64

    bogus = base64.b64encode(b"not a JPEG").decode()
    data = dict(model="gemma12", question="Describe", jpeg=bogus)
    for change in [
        dict(model="coder"),
        dict(jpeg="http://localhost"),
        dict(question=" "),
        dict(question="x" * 4001),
        dict(tools=[]),
        dict(model=[]),
    ]:
        with pytest.raises(ValueError):
            chat.validate_vision(dict(data, **change))


def test_vision_accepts_only_bounded_jpeg():
    import base64
    import io

    Image = pytest.importorskip("PIL.Image")
    for kind, size, ok in [
        ("JPEG", 64, True),
        ("JPEG", 1537, False),
        ("PNG", 64, False),
    ]:
        buf = io.BytesIO()
        Image.new("RGB", (size, 32)).save(buf, kind)
        data = dict(
            model="gemma12",
            question="Count",
            jpeg=base64.b64encode(buf.getvalue()).decode(),
        )
        if ok:
            _, messages = chat.validate_vision(data)
            assert messages[0]["content"][1]["image_url"]["url"].startswith(
                "data:image/jpeg;base64,"
            )
        else:
            with pytest.raises(ValueError):
                chat.validate_vision(data)


def test_phone_cannot_call_vision():
    answers = []
    req = SimpleNamespace(
        server=SimpleNamespace(server_address=("100.64.0.2", 18766)),
        headers={
            "X-AFS-Chat": "1",
            "Content-Type": "application/json",
            "X-Relay-Vision": "1",
        },
        allowed=lambda: True,
        path="/vision",
        reply=lambda status, payload: answers.append(status),
    )
    from email.message import Message

    fields = Message()
    for k, v in req.headers.items():
        fields[k] = v
    req.headers = fields
    chat.Handler.do_POST(req)
    assert answers == [403]


def test_tool_continuation_and_mismatched_result():
    tools = [{
        "type": "function",
        "function": {"name": "calculate", "description": "Multiply", "parameters": {}},
    }]
    user = {"role": "user", "content": "Multiply"}
    assistant = {"role": "assistant", "tool_calls": [{
        "id": "call_1", "type": "function",
        "function": {"name": "calculate", "arguments": "{}"},
    }]}
    result = {"role": "tool", "tool_call_id": "call_1", "content": "156"}
    data = {"model": "gemma12", "messages": [user, assistant, result], "tools": tools}
    assert chat.validate_tools(data) == ("gemma12", data["messages"], tools)
    with pytest.raises(ValueError):
        chat.validate_tools(dict(data, messages=[user, assistant]))
    with pytest.raises(ValueError):
        chat.validate_tools(dict(data, messages=[user, assistant, dict(result, tool_call_id="wrong")]))


@pytest.mark.parametrize("server_ip,origin", [("100.64.0.2", None), ("127.0.0.1", "http://127.0.0.1:18766")])
def test_tools_reject_phone_and_browser(server_ip, origin):
    from email.message import Message

    answers = []
    headers = Message()
    headers["X-AFS-Chat"] = "1"
    headers["X-Relay-Tools"] = "1"
    headers["Content-Type"] = "application/json"
    if origin:
        headers["Origin"] = origin
    req = SimpleNamespace(
        headers=headers, server=SimpleNamespace(server_address=(server_ip, 18766)),
        allowed=lambda: True, path="/tool-chat", reply=lambda status, _: answers.append(status),
    )
    chat.Handler.do_POST(req)
    assert answers == [403]


def test_wrong_model_cannot_claim_gateway_identifier(monkeypatch):
    models = [
        {"key": chat.PROFILES["gemma12"][2]},
        {"key": "other", "loaded_instances": [{"id": "afs-gemma12"}]},
    ]
    monkeypatch.setattr(chat.subprocess, "run", lambda *a, **kw: pytest.fail("unload"))
    assert not chat.profiles(models)["gemma12"]["loaded"]
    with pytest.raises(RuntimeError, match="active"):
        chat.prepare("gemma12", models)


def test_prepare_rechecks_identity_after_loading(monkeypatch):
    models = [{"key": chat.PROFILES["gemma12"][2]}]
    monkeypatch.setattr(chat.subprocess, "run", lambda *a, **kw: None)
    monkeypatch.setattr(chat, "api", lambda _: {"models": [
        *models, {"key": "other", "loaded_instances": [{"id": "afs-gemma12"}]},
    ]})
    with pytest.raises(RuntimeError, match="Load did not finish"):
        chat.prepare("gemma12", models)


@pytest.mark.parametrize("endpoint", ["vision", "tool-chat"])
def test_loaded_request_reads_catalog_once(monkeypatch, endpoint):
    import io
    from email.message import Message

    calls = []
    def backend(path, payload=None):
        calls.append(path)
        if path == "api/v1/models":
            return {"models": [{
                "key": chat.PROFILES["gemma12"][2],
                "capabilities": {"vision": True, "trained_for_tool_use": True},
                "loaded_instances": [{"id": "afs-gemma12"}],
            }]}
        assert payload["model"] == "afs-gemma12"
        return {"choices": [{"message": {"content": "ok"}}]}

    monkeypatch.setattr(chat, "api", backend)
    monkeypatch.setattr(chat, "validate_vision", lambda _: ("gemma12", []))
    monkeypatch.setattr(chat, "validate_tools", lambda _: ("gemma12", [], []))
    headers = Message()
    headers["Content-Type"] = "application/json"
    headers["Content-Length"] = "2"
    headers["X-AFS-Chat"] = headers["X-Relay-Tools"] = headers["X-Relay-Vision"] = "1"
    replies = []
    req = SimpleNamespace(
        headers=headers, allowed=lambda: True, path="/" + endpoint,
        server=SimpleNamespace(server_address=("127.0.0.1", chat.PORT)),
        rfile=io.BytesIO(b"{}"), reply=lambda status, body: replies.append(status),
    )
    chat.Handler.do_POST(req)
    assert replies == [200]
    assert calls == ["api/v1/models", "v1/chat/completions"]


@pytest.mark.parametrize("profile,endpoint,visible,status", [
    ("granite", "chat", "ok", 200),
    ("granite", "chat", "", 502),
    ("granite", "tool-chat", "ok", 200),
    ("devstral", "chat", "ok", 200),
])
def test_granite_text_budget(monkeypatch, profile, endpoint, visible, status):
    import io
    from email.message import Message

    def backend(path, payload=None):
        if path == "api/v1/models":
            return {"models": [{
                "key": chat.PROFILES[profile][2],
                "capabilities": {"trained_for_tool_use": True},
                "loaded_instances": [{"id": "afs-" + profile}],
            }]}
        assert path == "v1/chat/completions"
        assert payload["model"] == "afs-" + profile
        assert payload["max_tokens"] == 1536
        if profile == "granite" and endpoint == "chat":
            assert payload.get("reasoning_effort") == "none"
        else:
            assert "reasoning_effort" not in payload
        return {"choices": [{"message": {"content": visible, "reasoning_content": "internal"}}]}

    monkeypatch.setattr(chat, "api", backend)
    monkeypatch.setattr(chat, "validate_tools", lambda _: (profile, [], []))
    payload = json.dumps({"model": profile, "messages": [{"role": "user", "content": "ping"}]}).encode()
    headers = Message()
    headers["Content-Type"] = "application/json"
    headers["Content-Length"] = str(len(payload))
    headers["X-AFS-Chat"] = headers["X-Relay-Tools"] = "1"
    replies = []
    req = SimpleNamespace(
        headers=headers, allowed=lambda: True, path="/" + endpoint,
        server=SimpleNamespace(server_address=("127.0.0.1", chat.PORT)),
        rfile=io.BytesIO(payload), reply=lambda code, data: replies.append((code, data)),
    )
    chat.Handler.do_POST(req)
    assert [code for code, data in replies] == [status]
    if endpoint == "chat":
        assert "internal" not in str(replies)


@pytest.mark.parametrize("case, status", [
    ("success", 200), ("phone", 403), ("browser", 403), ("no-opt-in", 403),
    ("tools", 400), ("profile", 400), ("busy", 409), ("truncated", 502),
    ("wrong-model", 502), ("ordinary", 200),
])
def test_private_patch_mode(monkeypatch, case, status):
    import io
    from email.message import Message

    def backend(path, payload=None):
        if path == "api/v1/models":
            return {"models": [{
                "key": chat.PROFILES["gemma12"][2],
                "loaded_instances": [{"id": "other" if case == "busy" else "afs-gemma12"}],
            }]}
        assert path == "v1/chat/completions" and payload["model"] == "afs-gemma12"
        assert "tools" not in payload
        if case == "ordinary":
            assert "reasoning_effort" not in payload and "response_format" not in payload
        else:
            assert payload["reasoning_effort"] == "none" and payload["temperature"] == 0
            assert payload["response_format"]["json_schema"]["schema"]["required"] == ["old", "new"]
        return {"model": "other" if case == "wrong-model" else payload["model"],
                "choices": [{"finish_reason": "length" if case == "truncated" else "stop",
                             "message": {"content": "ok", "reasoning_content": "hidden"}}]}

    monkeypatch.setattr(chat, "api", backend)
    payload = dict(model="granite" if case == "profile" else "gemma12",
                   messages=[dict(role="user", content="change one line")])
    if case == "tools":
        payload["tools"] = []
    raw = json.dumps(payload).encode()
    headers = Message()
    headers["Content-Type"] = "application/json"
    headers["Content-Length"] = str(len(raw))
    headers["X-AFS-Chat"] = "1"
    if case != "no-opt-in":
        headers["X-AFS-Patch"] = "1"
    if case == "browser":
        headers["Origin"] = "http://localhost:18766"
    replies = []
    chat.Handler.do_POST(SimpleNamespace(
        headers=headers, allowed=lambda: True, path="/chat" if case == "ordinary" else "/patch",
        server=SimpleNamespace(server_address=("100.64.0.2" if case == "phone" else "127.0.0.1", chat.PORT)),
        rfile=io.BytesIO(raw), reply=lambda code, data: replies.append((code, data)),
    ))
    assert [code for code, _ in replies] == [status]
    assert "hidden" not in str(replies)
