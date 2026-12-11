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
