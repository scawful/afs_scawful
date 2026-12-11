from scripts.local_context import command


def test_task_is_data_and_stays_in_one_project(tmp_path):
    args = command(tmp_path, "scawfulbot", "--all-projects")
    assert args[-2:] == ["--", "--all-projects"]
    assert "--local-qwen" not in args
    assert str(tmp_path / "lab/scawfulbot") in args
    assert "--source" not in args


def test_hobby_scope(tmp_path):
    args = command(tmp_path, "yaze", "room", qwen=True, example=True)
    assert args[args.index("--source") + 1] == "src/app/editor/dungeon"
    assert "--local-qwen" in args


def test_regular_requests_escape_example_scope(tmp_path):
    args = command(tmp_path, "yaze", "UI screenshot", auto=True)
    assert "--auto" in args and "scripts/agents" in args
    assert "src/app/editor/dungeon" not in args
    args = command(tmp_path, "oracle-of-secrets", "CI", sources=["Scripts/Build"])
    assert (
        args.count("--source") == 1 and "Scripts/Build" in args and "Items" not in args
    )


def test_plan_never_includes_source_or_dispatches():
    from scripts.local_context import plan

    data = {
        "mode": "files",
        "routing": {"reason": "strong-file-match"},
        "entries": [
            {"path": "code.py", "start": 3, "end": 5, "excerpt": "personal text"}
        ],
    }
    for kind, worker in (
        ("lookup", "mac"),
        ("large-review", "mm"),
        ("public-ci", "cloud-codex"),
    ):
        result = plan(data, kind)
        assert result["next_worker"] == worker and result["dispatched"] is False
        assert "personal text" not in str(result)
    assert plan({**data, "entries": []}, "public-ci")["next_worker"] == "mac"


def test_cross_project_checkout_declined(monkeypatch, tmp_path):
    import pytest
    from scripts import local_context

    monkeypatch.setattr(local_context, "git_common", lambda folder: folder)
    with pytest.raises(ValueError):
        command(tmp_path, "yaze", "UI", checkout=tmp_path / "different")


def test_only_canonical_project_profiles_are_cached(tmp_path):
    assert "--incremental" in command(tmp_path, "yaze", "test")
    assert "--incremental" not in command(tmp_path, "afs", "test", sources=["src"])
    assert "--incremental" not in command(tmp_path, "afs", "test", example=True)


def test_workspace_project_scopes(tmp_path):
    for project, folder, source in [
        ("relay", "lab/relay", "Sources/Relay"),
        ("barista", "lab/barista", "modules"),
        ("yams", "hobby/yams", "src/yams"),
        ("emacs", "config", "emacs/modules"),
    ]:
        args = command(tmp_path, project, "lookup")
        assert args[args.index("--path") + 1] == str(tmp_path / folder)
        assert source in args and "--incremental" in args


def test_project_profile_overrides_defaults(tmp_path):
    docs = tmp_path / "lab/relay/Docs"
    docs.mkdir(parents=True)
    (docs / "local-context.json").write_text('{"source":["Sources/Relay"]}')
    assert "--source" not in command(tmp_path, "relay", "lookup")


def test_ask_local_exclusive(monkeypatch):
    import sys

    import pytest

    from scripts import local_context

    for flag in (["--check"], ["--plan", "lookup"]):
        monkeypatch.setattr(sys, "argv", ["lookup", "--ask-local", "gemma3:4b", *flag])
        with pytest.raises(SystemExit) as failure:
            local_context.main()
        assert failure.value.code == 2


def _answer_fixture(tmp_path, monkeypatch):
    import hashlib
    import json

    from scripts import local_answer

    source = tmp_path / "sample.py"
    source.write_text('# example\napi = "/api/tags"\n')
    data = {
        "mode": "files",
        "packet": 'api = "/api/tags"',
        "entries": [
            {
                "path": "sample.py",
                "start": 2,
                "excerpt": 'api = "/api/tags"',
                "sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
            }
        ],
    }
    item = {
        "name": "test:1",
        "model": "test:1",
        "digest": "a" * 64,
        "details": {"format": "gguf"},
    }
    reply = {
        "model": "test:1",
        "done": True,
        "done_reason": "stop",
        "message": {
            "content": json.dumps({"answer": "GET /api/tags", "quotes": ["/api/tags"]})
        },
    }
    calls = []

    def request(path, body=None):
        calls.append(path)
        if path == "/api/tags":
            return {"models": [item]}
        assert path == "/api/chat" and body["model"] == item["model"]
        assert "tools" not in body and body["stream"] is False
        assert data["packet"] in body["messages"][-1]["content"]
        return reply

    monkeypatch.setattr(local_answer, "request", request)
    monkeypatch.setattr(
        local_answer.subprocess, "check_output", lambda *a, **kw: "head"
    )
    return (
        lambda model="test:1": local_answer.ask(tmp_path, data, "List models?", model),
        data,
        item,
        reply,
        calls,
    )


def test_ask_only_installed_local_model(tmp_path, monkeypatch):
    ask, data, item, _, calls = _answer_fixture(tmp_path, monkeypatch)
    assert ask("remote:cloud")["status"] == "model_unavailable"
    assert not calls
    assert ask("other:1")["status"] == "model_unavailable"
    item["remote_host"] = "example.org"
    assert ask()["status"] == "model_unavailable"
    item.pop("remote_host")
    item["details"]["format"] = "unknown"
    assert ask()["status"] == "model_unavailable"
    assert calls == ["/api/tags"] * 3
    calls.clear()
    data["entries"].clear()
    assert ask()["status"] == "insufficient_evidence"
    assert not calls


def test_ask_rechecks_source_and_model(tmp_path, monkeypatch):
    ask, data, _, reply, calls = _answer_fixture(tmp_path, monkeypatch)
    result = ask()
    assert result["requires_review"] and result["status"] == "cited"
    assert result["model_digest"] == "a" * 64 and result["head"] == "head"
    assert calls == ["/api/tags", "/api/chat", "/api/tags"]
    assert result["citations"] == [
        dict(
            path="sample.py",
            line=2,
            quote="/api/tags",
            sha256=data["entries"][0]["sha256"],
        )
    ]
    (tmp_path / "sample.py").write_text("# changed")
    result = ask()
    assert result["status"] == "source_changed" and "answer" not in result
    reply["model"] = "substitute:1"
    assert ask()["status"] == "model_changed"


def test_ask_withholds_unsupported_or_partial_output(tmp_path, monkeypatch):
    ask, _, _, reply, _ = _answer_fixture(tmp_path, monkeypatch)
    for content, status in [
        ('{"answer":"bad","quotes":["/invented"]}', "invalid_citation"),
        ('{"answer":"bad","quotes":["/api/tags","not in file"]}', "invalid_citation"),
        ('{"answer":"bad","quotes":[]}', "invalid_citation"),
        ('{"answer":"","quotes":[]}', "insufficient_evidence"),
        ("no JSON", "invalid_response"),
    ]:
        reply["message"]["content"] = content
        result = ask()
        assert result["status"] == status and "answer" not in result
    reply["done_reason"] = "length"
    assert ask()["status"] == "incomplete"


def test_ask_unreachable_and_redirect(monkeypatch, tmp_path):
    from scripts import local_answer

    real_request = local_answer.request
    ask, _, _, _, _ = _answer_fixture(tmp_path, monkeypatch)
    monkeypatch.setattr(local_answer, "request", real_request)
    requests = []

    class Loopback:
        status = 302

        def __init__(self, host, port, timeout):
            assert (host, port) == ("127.0.0.1", 11434)

        def request(self, method, path, *args):
            requests.append((method, path))

        def getresponse(self):
            return self

        def close(self):
            pass

    monkeypatch.setattr(local_answer.http.client, "HTTPConnection", Loopback)
    assert ask()["status"] == "unavailable"
    assert requests == [("GET", "/api/tags")]


def test_ask_refuses_ambiguous_quote(tmp_path, monkeypatch):
    import hashlib

    ask, data, _, _, _ = _answer_fixture(tmp_path, monkeypatch)
    entry = data["entries"][0]
    source = tmp_path / "sample.py"
    source.write_text(source.read_text() + 'second = "/api/tags"\n')
    entry["excerpt"] += '\nsecond = "/api/tags"'
    entry["sha256"] = hashlib.sha256(source.read_bytes()).hexdigest()
    result = ask()
    assert result["status"] == "invalid_citation" and "answer" not in result


def test_relay_can_load_standalone_policy(tmp_path):
    # Relay bundles just local_context.py and imports command via runpy in isolated mode.
    import shutil
    import subprocess
    import sys
    from pathlib import Path

    policy = Path(__file__).resolve().parents[1] / "scripts/local_context.py"
    shutil.copy2(policy, tmp_path)
    subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            "import runpy; assert callable(runpy.run_path('local_context.py')['command'])",
        ],
        cwd=tmp_path,
        check=True,
    )
