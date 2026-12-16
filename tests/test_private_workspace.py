"""All examples are synthetic, including the short game-data marker."""

import json
import os
import stat
import zipfile

import pytest

from scripts import private_workspace as workspace


@pytest.fixture
def setup(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    (root / "art").mkdir()
    (root / "art/Map.png").write_bytes(b"synthetic binary\0")
    (root / "QA notes.md").write_text("Draw a square.\n")
    names = ["art/Map.png", "QA notes.md"]
    p = workspace.plan(root, names, workspace.policy("mm", 2))
    return root, names, p, tmp_path / "work.zip"


def reviewed(p):
    return workspace.digest(workspace.encode(p))


def test_review_restore_new_only_and_expiry(setup, monkeypatch, tmp_path):
    root, names, p, out = setup
    assert str(root) not in json.dumps(p)
    assert reviewed(p) == reviewed(workspace.plan(root, names[::-1], p["policy"]))
    receipt = workspace.pack(root, p, reviewed(p), out)
    check = receipt["sha256"]
    assert not receipt["uploaded"] and not receipt["encrypted"]
    with pytest.raises(FileExistsError):
        workspace.pack(root, p, reviewed(p), out)
    assert workspace.inspect_zip(out, check, "mm") == receipt
    dest = tmp_path / "worker"
    restored = workspace.inspect_zip(out, check, "mm", dest)
    assert restored["restored"] == len(names)
    for name in names:
        assert (dest / name).read_bytes() == (root / name).read_bytes()
    with pytest.raises(FileExistsError):
        workspace.inspect_zip(out, check, "mm", dest)
    if os.name != "nt":
        assert not (stat.S_IMODE(out.stat().st_mode) & 0o077)
        assert not (stat.S_IMODE(dest.stat().st_mode) & 0o077)
    later = workspace.time.time() + 2 * 3600
    monkeypatch.setattr(workspace.time, "time", lambda: later)
    assert workspace.inspect_zip(out, check, "mm")["expired"]
    with pytest.raises(ValueError, match="expired"):
        workspace.inspect_zip(out, check, "mm", tmp_path / "late")
    assert not (tmp_path / "late").exists()


@pytest.mark.parametrize(
    "name",
    [
        ".env",
        "folder/.git/config",
        "folder/../out.py",
        "/tmp/file.h",
        "x\\..\\a.txt",
        "x:zone.h",
        "D:/out.py",
        "a//b.md",
        "a/CON.md",
        "a/ L.md",
        "z. /test.h",
        "config/private-key.pem",
        "creDentials.json",
        "token.json",
        "service-account.json",
        "config/companion_life_facts.json",
        "config/active_runs.json",
        "config/local_paths.json",
        "client_secret.json",
        "private.zip",
        "build/game.c",
        "site/node_modules/sample.js",
        "x\n.md",
        "..",
        "notes.md.",
    ],
)
def test_portable_paths(name):
    with pytest.raises(ValueError):
        workspace.validate_name(name, True)


def test_sensitive_files_links_and_casing(setup):
    root, names, p, _ = setup
    path = root / "sensitive.json"
    path.write_text('{"client_secret": "SYNTHETIC-EXAMPLE"}')
    with pytest.raises(ValueError, match="embedded"):
        workspace.plan(root, [path.name], p["policy"])
    fields = p["files"]
    for other in (
        dict(fields[0], path=fields[0]["path"].lower()),
        dict(fields[0], path=fields[0]["path"] + "/child.txt"),
    ):
        with pytest.raises(ValueError, match="duplicate"):
            workspace.check_rows(fields + [other], p["policy"])
    (root / "redirect").symlink_to(root / "art", target_is_directory=True)
    with pytest.raises(ValueError, match="linked"):
        workspace.plan(root, ["redirect/Map.png"], p["policy"])
    (root / "linked.png").symlink_to(root / names[0])
    os.link(root / names[0], root / "shared.png")
    for name in ("linked.png", "shared.png"):
        with pytest.raises(ValueError, match="single-link"):
            workspace.plan(root, [name], p["policy"])


def test_game_data_has_specific_permission(setup):
    root, _, p, out = setup
    (root / "sample.SFC").write_bytes(b"synthetic test data")
    with pytest.raises(ValueError, match="include-game-data"):
        workspace.plan(root, ["sample.SFC"], p["policy"])
    approved = workspace.plan(root, ["sample.SFC"], workspace.policy("mm", 1, True))
    receipt = workspace.pack(root, approved, reviewed(approved), out)
    with pytest.raises(ValueError, match="another target"):
        workspace.inspect_zip(out, receipt["sha256"], "nexus")
    with pytest.raises(ValueError):
        workspace.policy("public", 1, True)


def test_changed_files_and_change_of_target_need_fresh_review(setup):
    root, names, p, out = setup
    with pytest.raises(ValueError, match="changed"):
        workspace.pack(
            root, dict(p, policy=workspace.policy("nexus", 2)), reviewed(p), out
        )
    with pytest.raises(ValueError, match="outside"):
        workspace.pack(root, p, reviewed(p), root / "work.zip")
    (root / names[0]).write_bytes(b"newer")
    with pytest.raises(ValueError, match="changed"):
        workspace.pack(root, p, reviewed(p), out)
    assert not out.exists()


def test_bound_and_round_costs():
    ok = workspace.policy("private-vm", 3, False, "0.2501", "0.50", "1.26")
    assert ok["estimated_usd"] == "1.26"
    for rate, extra, cap in [
        ("0.2501", "0.5", "1.25"),
        ("0", "0", "1"),
        ("0.01", "-1", "1"),
        ("NaN", "0", "1"),
        ("1", "0", None),
    ]:
        with pytest.raises(ValueError):
            workspace.policy("private-vm", 3, False, rate, extra, cap)
    for h in (0, -1, 73, 1.5):
        with pytest.raises(ValueError):
            workspace.policy("nexus", h)


@pytest.mark.parametrize(
    "change",
    ["modified", "extra", "indirect", "path", "expiry", "wrong digest", "limits"],
)
def test_no_partial_restore_of_unexpected_input(setup, change, tmp_path, monkeypatch):
    root, _, p, out = setup
    receipt = workspace.pack(root, p, reviewed(p), out)
    with zipfile.ZipFile(out) as z:
        entries = [(i, z.read(i)) for i in z.infolist()]
    if change == "extra":
        entries.append(("data/../unsafe.md", b"fixture"))
    if change == "modified":
        i, data = entries[-1]
        entries[-1] = (i, bytes(len(data)))
    if change == "indirect":
        entries[-1][0].external_attr = (stat.S_IFLNK | 0o777) << 16
    if change in ("path", "expiry"):
        i, data = entries[0]
        m = json.loads(data)
        if change == "path":
            m["selection"]["files"][0]["path"] = "../unsafe.md"
        else:
            m["expires"] += 86400
        entries[0] = (i, workspace.encode(m))
    if change == "limits":
        monkeypatch.setattr(workspace, "MAX_FILE", 1)
    with zipfile.ZipFile(out, "w") as z:
        for i, data in entries:
            z.writestr(i, data)
    check = workspace.digest(out.read_bytes()) if change != "wrong digest" else "0" * 64
    assert receipt["sha256"] != "0" * 64
    with pytest.raises(ValueError):
        workspace.inspect_zip(out, check, "mm", tmp_path / "bad")
    assert not (tmp_path / "bad").exists() and not (tmp_path / "unsafe.md").exists()


def test_cli_round_trip_with_selection_list(setup, capsys, tmp_path):
    root, names, p, out = setup
    listing = tmp_path / "paths.txt"
    listing.write_text("\n".join(names))
    options = [
        "--target",
        "mm",
        "--root",
        str(root),
        "--list",
        str(listing),
        "--hours",
        "2",
    ]
    assert workspace.main(["plan", *options]) == 0
    preview = json.loads(capsys.readouterr().out)
    assert preview["review"] == reviewed(p)
    assert (
        workspace.main(
            ["pack", *options, "--review", preview["review"], "--out", str(out)]
        )
        == 0
    )
    digest = json.loads(capsys.readouterr().out)["sha256"]
    args = [str(out), "--sha256", digest, "--target", "mm"]
    assert workspace.main(["verify", *args]) == 0
    assert workspace.main(["restore", *args, "--to", str(tmp_path / "new")]) == 0
    assert workspace.main(["restore", *args, "--to", str(tmp_path / "new")]) == 2


def test_return_review_and_private_return(setup, tmp_path, monkeypatch):
    root, names, p, out = setup
    receipt = workspace.pack(root, p, reviewed(p), out)
    dest = tmp_path / "job"
    workspace.inspect_zip(out, receipt["sha256"], "mm", dest)
    (dest / names[0]).unlink()
    (dest / names[1]).write_text("new work")
    (dest / "Summary.md").write_text("ready")
    (dest / "credentials.json").write_text("excluded")
    (dest / "alias").symlink_to(root, target_is_directory=True)
    later = workspace.time.time() + 4 * 3600
    monkeypatch.setattr(workspace.time, "time", lambda: later)
    result = workspace.inspect_zip(out, receipt["sha256"], "mm", compare_to=dest)
    assert result["expired"]
    review = result["return_review"]
    assert review["changed"] == [names[1]]
    assert review["missing"] == [names[0]]
    assert review["added"] == ["Summary.md"]
    assert review["unreviewed_entries"] == 2
    assert "credentials" not in json.dumps(review)
    approved = workspace.plan(dest, ["Summary.md"], workspace.policy("mac", 1))
    bundle = tmp_path / "return.zip"
    ready = workspace.pack(dest, approved, reviewed(approved), bundle)
    workspace.inspect_zip(bundle, ready["sha256"], "mac", tmp_path / "returned")
    assert (tmp_path / "returned/Summary.md").read_text() == "ready"
