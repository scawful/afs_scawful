import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from scripts import storage_review
from scripts.storage_review import GIB, headroom, private_size_reader, scan


def test_no_links_or_duplicate_bytes(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    file = root / "model.part"
    file.write_bytes(os.urandom(10000))
    (root / "linked").symlink_to(tmp_path)
    copy = tmp_path / "elsewhere"
    copy.mkdir()
    os.link(file, copy / "alias")
    seen = set()
    result = scan(root, seen)
    assert result["files"] == 1 and result["skipped"] == 1
    assert result["partial"] == result["allocated"] == file.stat().st_blocks * 512
    assert scan(copy, seen)["allocated"] == 0
    assert scan(root / "linked", set())["files"] == 0


def test_headroom_never_negative():
    assert headroom(165 * GIB, 150) == {"target": 150 * GIB, "shortfall": 0}
    assert headroom(100 * GIB, 150)["shortfall"] == 50 * GIB


def test_failed_probe_is_unknown_not_shared(tmp_path):
    file = tmp_path / "data"
    file.write_bytes(os.urandom(8192))
    for value in (None, -1, 2**40):
        result = scan(tmp_path, set(), private_reader=lambda _: value)
        assert result["private"] == 0
        assert result["unclassified"] == result["allocated"] > 0


def test_cli_json_and_slow_roots(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(
        sys, "argv", ["storage_review", "--json", "--target-gib", "200"]
    )
    storage_review.main()
    report = json.loads(capsys.readouterr().out)
    assert report["target"] == 200 * GIB
    assert report["shortfall"] == max(0, report["target"] - report["free"])
    assert "Oracle scratch" not in report["roots"]
    monkeypatch.setattr(sys, "argv", ["storage_review", "--json", "--include-scratch"])
    storage_review.main()
    assert "Oracle scratch" in json.loads(capsys.readouterr().out)["roots"]


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS file attributes")
def test_independent_clones_and_compressed_files(tmp_path):
    # Resolve /var on macOS so that the symlink safety check accepts the fixture.
    root = tmp_path.resolve()
    source = root / "original"
    source.write_bytes(os.urandom(1024 * 1024))
    read = private_size_reader()
    assert read(str(source)) == source.stat().st_blocks * 512
    clone = root / "clone"
    subprocess.run(["/bin/cp", "-c", source, clone], check=True)
    if read(str(clone)) != 0:
        pytest.skip("temporary filesystem did not make an APFS clone")
    pair = scan(root, set(), private_reader=read)
    assert pair["files"] == 2 and pair["allocated"] > 0
    assert pair["private"] == pair["unclassified"] == 0
    clone.write_bytes(b"changed")
    assert source.stat().st_size == 1024 * 1024
    plain = root / "plain"
    plain.write_bytes(b"repeating log line\n" * 100000)
    compressed = root / "compressed"
    subprocess.run(
        ["/usr/bin/ditto", "--hfsCompression", plain, compressed], check=True
    )
    if compressed.stat().st_flags & 0x20:
        result = scan(root, set(), private_reader=read)
        assert result["unclassified"] >= compressed.stat().st_blocks * 512
