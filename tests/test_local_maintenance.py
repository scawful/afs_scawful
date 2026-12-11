import os
from types import SimpleNamespace
import pytest
from scripts import local_maintenance as m


def test_duplicate_hashes_are_incremental_and_skip_links(tmp_path):
    root = tmp_path / "weights"
    root.mkdir()
    a, b = root / "a.gguf", root / "b.gguf"
    a.write_bytes(b"first")
    b.write_bytes(a.read_bytes())
    (root / "c.gguf").symlink_to(a)
    os.link(a, root / "d.gguf")

    def run():
        return m.duplicates([root], tmp_path / "hashes", minimum=1)

    report = run()
    assert report["hashed"] == 2 and len(report["groups"]) == 1
    assert run()["reused"] == 2
    b.write_bytes(b"other")
    report = run()
    assert report["hashed"] == 1 and report["reused"] == 1 and not report["groups"]


def test_audit_rejects_incomplete_readback(monkeypatch):
    monkeypatch.setattr(
        m.subprocess,
        "run",
        lambda *a, **k: SimpleNamespace(returncode=0, stdout='{"copies":2,"hashes":1}'),
    )
    with pytest.raises(RuntimeError, match="Incomplete"):
        m.audit(
            [dict(path="mm://MacOffload/20261211/model", bytes=1, sha256="a" * 64)],
            True,
        )


def test_preflight_counts_requested_space_and_flags_missing_reports(tmp_path):
    data = m.preflight(20, 160 * 2**30, tmp_path)
    assert data["shortfall_gib"] == 10 and data["full"] is None
