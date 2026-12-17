import json
import pytest
from scripts.storage_inventory import archives, discover, mm_status, MM_ROOTS


def test_archive_integrity(tmp_path):
    sha = "a" * 64
    (tmp_path / "SHA256SUMS").write_text(f"{sha}  model-1\n")
    receipt = tmp_path / "model-1.ok"
    row = {"sha256": sha, "source": "/mac/model-1", "bytes": 42, "verified": ["D", "F"]}
    receipt.write_text(json.dumps(row))
    assert len(list(archives(tmp_path, "20261211-b"))[0]["copies"]) == 2
    for bad in ({"verified": ["D"]}, {"sha256": "b" * 64}):
        receipt.write_text(json.dumps({**row, **bad}))
        with pytest.raises(ValueError):
            list(archives(tmp_path, "20261211-b"))


def test_mm_receipt_is_not_download_progress():
    rows = list(
        mm_status(
            MM_ROOTS[0]
            + "\ncoder     partial    3.000 /    3.000 GB\nmodel    verified    1.000 /  1.000 GB"
        )
    )
    assert rows[0]["receipt"] is None
    assert rows[1]["receipt"].endswith("/model.sha256")


def test_never_traverse_linked_run(tmp_path):
    root = tmp_path.resolve()
    folder = root / "src/training/runs"
    folder.mkdir(parents=True)
    (folder / "loop").symlink_to(root)
    (folder / "real").mkdir()
    assert [r["path"] for r in discover(root)] == [str(folder / "real")]


def test_project_from_retained_model_name(tmp_path):
    (tmp_path / "models").mkdir()
    (tmp_path / "models/model-retention.toml").write_text(
        '[[artifacts]]\npath = "~/models/mlx/oracle-campaign-4b"\n'
        'decision = "keep"\nbecause = "Campaign fallback"\n'
    )
    assert next(discover(tmp_path))["project"] == "oracle-of-secrets"


def test_dated_archive_batches_recheck_metadata(tmp_path):
    import hashlib
    from scripts.storage_inventory import archive_rows, archive_batches

    scratch = tmp_path / "src/scratch"
    old = scratch / "mac-offload-20261211"
    latest = scratch / "mac-offload-20261216"
    for path in (old, old / "pass2", latest):
        path.mkdir(parents=True)
        (path / "SHA256SUMS").write_text("")
    (scratch / "mac-offload-20261212").symlink_to(latest)
    (latest / "pass2").symlink_to(old)
    assert [k for _, k in archive_batches(tmp_path)] == [
        "20261211",
        "20261211-b",
        "20261216",
    ]
    item = "test-finder-6ad04e19.tar.zst"
    side = latest / "test-finder-6ad04e19.json"
    sha = "3" * 64
    side.write_text(
        json.dumps(
            {
                "project": "oracle-of-secrets",
                "original": {"src": "/original/test"},
                "archive": item,
                "sha256": sha,
            }
        )
    )
    manifest = ""
    for name, h in [
        (item, sha),
        (side.name, hashlib.sha256(side.read_bytes()).hexdigest()),
    ]:
        manifest += f"{h}  {name}\n"
        (latest / (name + ".ok")).write_text(
            json.dumps(
                {
                    "sha256": h,
                    "verified": ["D", "F"],
                    "bytes": 20,
                    "source": str(latest / name),
                    "folder": "20261216",
                }
            )
        )
    (latest / "SHA256SUMS").write_text(manifest)
    data = list(archive_rows(tmp_path))
    assert (
        data[0]["source"] == "/original/test"
        and data[0]["project"] == "oracle-of-secrets"
    )
    assert data[0]["copies"] == [f"{d}:/MacOffload/20261216/{item}" for d in "DF"]
    side.write_text("{}")
    with pytest.raises(ValueError, match="Changed archive record"):
        list(archive_rows(tmp_path))
    (latest / "SHA256SUMS").write_text(manifest * 2)
    with pytest.raises(ValueError, match="Duplicate archive"):
        list(archive_rows(tmp_path))
