import os
from scripts.storage_review import scan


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
