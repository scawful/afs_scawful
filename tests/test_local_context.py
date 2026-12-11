from scripts.local_context import command


def test_task_is_data_and_stays_in_one_project(tmp_path):
    args = command(tmp_path, "scawfulbot", "--all-projects")
    assert args[-2:] == ["--", "--all-projects"]
    assert "--local-qwen" not in args
    assert str(tmp_path / "lab/scawfulbot") in args
    assert "--source" not in args


def test_hobby_scope(tmp_path):
    args = command(tmp_path, "yaze", "room", qwen=True)
    assert args[args.index("--source") + 1] == "src/app/editor/dungeon"
    assert "--local-qwen" in args
