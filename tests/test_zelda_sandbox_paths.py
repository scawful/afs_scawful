from datetime import datetime
import os

import pytest

from afs_scawful.zelda_eval.sandbox.worktree import Sandbox, SandboxConfig, WorktreeManager


@pytest.fixture
def manager(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    manager = WorktreeManager(SandboxConfig(oracle_repo=repo, sandbox_base=tmp_path / "episodes"))
    for name in ("one", "two"):
        root = manager.config.sandbox_base / name
        root.mkdir()
        manager._active_sandboxes[name] = Sandbox(name, root, name, datetime.now())
    return manager


def test_read_write_and_backup_stay_local(manager):
    assert manager.get_file("one", "missing.asm") is None
    manager.apply_patch("one", "src/code.asm", "old")
    manager.apply_patch("one", "src/code.asm", "new")
    assert manager.get_file("one", "src/code.asm") == "new"
    assert manager.get_file("one", "src/code.asm.bak") == "old"


@pytest.mark.parametrize("path", ["", ".", "..", "../two/a", "/tmp/a", "a/../../b", "a//b",
    "a/./b", "C:/tmp/a", "C:a", "a\\b", ".git", ".git/config", ".GIT/config", "a\x00b"])
def test_lexical_escapes_denied(manager, path):
    with pytest.raises(ValueError):
        manager.apply_patch("one", path, "no")
    with pytest.raises(ValueError):
        manager.get_file("one", path)


def test_sibling_symlink_and_backup_escape_denied(manager):
    one = manager.get_sandbox("one").worktree_path
    two = manager.get_sandbox("two").worktree_path
    (two / "private.asm").write_text("sentinel")
    (one / "sibling").symlink_to(two, target_is_directory=True)
    (one / "alias.asm").symlink_to(two / "private.asm")
    (one / "missing.asm").symlink_to(two / "not-yet-created.asm")
    for path in ("sibling/private.asm", "alias.asm", "missing.asm"):
        with pytest.raises(ValueError):
            manager.get_file("one", path)
        with pytest.raises(ValueError):
            manager.apply_patch("one", path, "no")
    (one / "safe.asm").write_text("old")
    (one / "safe.asm.bak").symlink_to(two / "private.asm")
    with pytest.raises(ValueError):
        manager.apply_patch("one", "safe.asm", "no")
    assert (one / "safe.asm").read_text() == "old"
    assert (two / "private.asm").read_text() == "sentinel"


def test_hardlink_directory_and_unknown_episode_denied(manager):
    one = manager.get_sandbox("one").worktree_path
    two = manager.get_sandbox("two").worktree_path
    (two / "other.asm").write_text("sentinel")
    os.link(two / "other.asm", one / "shared.asm")
    (one / "directory").mkdir()
    for path in ("shared.asm", "directory"):
        with pytest.raises(ValueError):
            manager.apply_patch("one", path, "no")
        with pytest.raises(ValueError):
            manager.get_file("one", path)
    with pytest.raises(ValueError):
        manager.apply_patch("unknown", "file.asm", "no")


def test_orchestrator_uses_guarded_read(manager):
    import asyncio
    from afs_scawful.zelda_eval.orchestrator.tools import ToolExecutor
    executor = ToolExecutor(sandbox_manager=manager)
    result = asyncio.run(executor._handle_read_sandbox_file({"sandbox_id": "one", "file_path": "../two/a"}))
    assert result["success"] is False


def test_legacy_cleanup_cannot_destroy_dirty_or_old_episodes(manager, monkeypatch):
    from datetime import timedelta
    sandbox = manager.get_sandbox("one")
    sandbox.created_at -= timedelta(days=365)
    sandbox.status = "error"
    (sandbox.worktree_path / "unique.asm").write_text("keep")
    def no_subprocess(*args, **kwargs):
        raise AssertionError("Cleanup must not invoke Git or removal")
    monkeypatch.setattr("subprocess.run", no_subprocess)
    assert manager.cleanup_sandbox("one", keep_on_error=False) is False
    assert manager.cleanup_stale() == 0
    assert manager.get_sandbox("one") is sandbox
    assert (sandbox.worktree_path / "unique.asm").read_text() == "keep"
