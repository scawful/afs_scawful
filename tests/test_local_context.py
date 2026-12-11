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
