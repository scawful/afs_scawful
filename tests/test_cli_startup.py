"""Read local metadata only. Use synthetic responses in every test."""

from __future__ import annotations

import json
from unittest.mock import Mock

import pytest

from afs_scawful import cli, model_inventory


def test_only_catalog_and_memory_are_requested(monkeypatch, capsys):
    first = {
        "name": "demo:1b",
        "size": 1 << 30,
        "digest": "new",
        "details": {"private": "must-not-appear"},
    }
    other = {"name": "unused:3b", "size": 3 << 30}
    earlier = {"name": first["name"], "digest": "old", "size": 123}
    catalog, memory = Mock(), Mock()
    for connection, rows in ((catalog, [first, other]), (memory, [earlier])):
        response = connection.getresponse.return_value
        response.status = 200
        response.read.return_value = json.dumps({"models": rows}).encode()
    create = Mock(side_effect=[catalog, memory])
    monkeypatch.setattr(model_inventory.http.client, "HTTPConnection", create)
    assert cli.main(["models", "list", "--json"]) == 0
    raw = capsys.readouterr().out
    assert "must-not-appear" not in raw
    report = json.loads(raw)
    assert report["models"][0] == {
        "name": "demo:1b",
        "loaded": True,
        "listed": True,
        "loaded_bytes": 123,
        "disk_bytes": 1 << 30,
        "same_version": False,
    }
    assert "loaded revision differs" in model_inventory.describe(report)
    assert report["models"][1]["loaded"] is False
    assert len(create.call_args_list) == 2
    assert all(call.args == ("127.0.0.1", 11434) for call in create.call_args_list)
    catalog.request.assert_called_once_with("GET", "/api/tags")
    memory.request.assert_called_once_with("GET", "/api/ps")
    catalog.close.assert_called_once()
    memory.close.assert_called_once()


def test_missing_reading_is_unknown_and_a_tag_is_exact(monkeypatch, capsys):
    def stub(path):
        if path == "/api/ps":
            raise RuntimeError("private path")
        return {"example:1": {"size": 9}, "example:10": {"size": 20}}

    monkeypatch.setattr(model_inventory, "_models", stub)
    assert cli.main(["models", "status", "example:1", "--json"]) == 1
    out = json.loads(capsys.readouterr().out)
    assert out["loaded_state_available"] is False
    assert len(out["models"]) == 1 and out["models"][0]["loaded"] is None
    assert "idle" not in model_inventory.describe(out)
    assert cli.main(["models", "status", "example", "--json"]) == 1
    assert "exact tag" in json.loads(capsys.readouterr().out)["error"]


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"models": True},
        {"models": [{"name": "foo\nbad"}]},
        {"models": [{"name": "a"}, {"model": "a"}]},
    ],
)
def test_bad_catalog_never_suggests_the_host_is_empty(body, monkeypatch, capsys):
    backend = Mock()
    reply = backend.return_value.getresponse.return_value
    reply.status = 200
    reply.read.return_value = json.dumps(body).encode()
    monkeypatch.setattr(model_inventory.http.client, "HTTPConnection", backend)
    assert cli.main(["models", "list", "--json"]) == 1
    assert json.loads(capsys.readouterr().out) == {
        "error": "Local Ollama /api/tags unavailable."
    }


@pytest.mark.parametrize("command", ["deploy", "backup", "verify", "test", "chat"])
def test_missing_infra_scripts_recommend_supported_entry_points(
    command, monkeypatch, capsys
):
    def no_model(*args, **kwargs):
        pytest.fail("An obsolete command must never run a model")

    monkeypatch.setattr(model_inventory, "inventory", no_model)
    assert cli.main(["models", command, "old-demo"]) == 2
    assert "retired" in capsys.readouterr().out


def test_real_document_command_accepts_a_small_fixture(tmp_path):
    root = tmp_path / "source"
    root.mkdir()
    (root / "note.md").write_text(
        "# Experiment\n\nThe warm sample cooled in six minutes.\n"
    )
    output = tmp_path / "examples.jsonl"
    assert (
        cli.main(
            [
                "generators",
                "doc-sections",
                "--root",
                str(root),
                "--min-chars",
                "8",
                "--output",
                str(output),
            ]
        )
        == 0
    )
    assert json.loads(output.read_text().splitlines()[0])["domain"] == "docs"
