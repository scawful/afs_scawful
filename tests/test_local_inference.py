from types import SimpleNamespace
import json
import pytest
from scripts import local_inference as chat


def test_safe_presets(tmp_path):
    chat.presets(tmp_path)
    chat.presets(tmp_path)
    paths = list(tmp_path.glob("*.preset.json"))
    assert len(paths) == 6
    for path in paths:
        data = json.loads(path.read_text())
        assert data["operation"]["fields"][-1]["value"] == {"type": "none"}
        assert data["load"]["fields"][0]["value"] == 8192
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
