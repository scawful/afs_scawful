#!/usr/bin/env python3
"""Review specific files for temporary work on an owned machine.

Offline only. The ZIP is plaintext. No copying, provisioning, inference,
scheduling, or deletion happens on a remote host. Use a private transport.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from decimal import Decimal, ROUND_CEILING
import hashlib
import json
import ntpath
import os
from pathlib import Path, PureWindowsPath
import re
import stat
import sys
import time
import unicodedata
import zipfile

MAX_FILE = 128 * 2**20
MAX_TOTAL = 1024 * 2**20
MAX_FILES = 10_000
MAX_MANIFEST = 8 * 2**20
TARGETS = ("mac", "mm", "nexus", "private-vm")
GAME_DATA = set(
    "sfc smc srm sav state zst bps ips ups rom nes gb gba gbc bin dat chr 2bpp 3bpp 4bpp oos mss".split()
)
FILES = set(
    "txt md rst json jsonl yaml yml toml csv xml asm inc s h hpp m mm c cc cpp "
    "cxx cs cmake sln vcxproj py sh ps1 swift rs ts js html css lua go tsx jsx "
    "png jpg jpeg webp gif ase aseprite psd tmx tsx pal gpl svg wav flac ogg fx shader".split()
)
SKIP = {
    "__pycache__",
    "node_modules",
    "deriveddata",
    "venv",
    "build",
    "dist",
    "target",
    "local state",
    "mobile documents",
    "credentials",
    "secrets",
    "private keys",
}
SENSITIVE = re.compile(
    r"(^|[._ -])(keyfile|secrets?|tokens?|credentials?|passwords?|cookies?|auth|"
    r"session|id_rsa|id_ed25519|oauth|kubeconfig|keychain|service[-_]?account|"
    r"client[-_]?secret|application[-_]?default[-_]?credentials|companion[-_]?life[-_]?facts|"
    r"local[-_]?paths|active[-_]?runs)([._ -]|$)",
    re.I,
)
HEX = re.compile(r"[0-9a-f]{64}")


def require(condition, why):
    if not condition:
        raise ValueError(why)


def encode(value) -> bytes:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def stamp(epoch):
    return (
        datetime.fromtimestamp(epoch, tz=timezone.utc)
        .isoformat()
        .replace("+00:00", "Z")
    )


def policy(
    target, hours, include_game_data=False, hourly=None, extra="0", ceiling=None
):
    require(target in TARGETS, "Choose mac, mm, nexus or a private-vm you control.")
    require(type(hours) is int and 1 <= hours <= 72, "Choose between 1 and 72 hours.")
    require(type(include_game_data) is bool, "Invalid game data permission.")
    info = dict(target=target, hours=hours, include_game_data=include_game_data)
    if target != "private-vm":
        require(
            hourly is None and extra == "0" and ceiling is None,
            "Use a private-vm for billed work.",
        )
        return info
    for value in (hourly, extra, ceiling):
        require(
            isinstance(value, str)
            and re.fullmatch(r"[0-9]{1,7}(?:\.[0-9]{1,8})?", value),
            "Supply an hourly USD estimate, optional extras and an explicit USD limit.",
        )
    estimate = (Decimal(hourly) * hours + Decimal(extra)).quantize(
        Decimal("0.01"), rounding=ROUND_CEILING
    )
    require(
        Decimal(hourly) > 0 and estimate <= Decimal(ceiling),
        "Check the rate or shorten the job. Estimate exceeds the limit.",
    )
    info.update(
        hourly=hourly, extra=extra, ceiling=ceiling, estimated_usd=str(estimate)
    )
    return info


def validate_name(name, game_data):
    require(
        isinstance(name, str)
        and 0 < len(name.encode("utf-8")) <= 512
        and unicodedata.normalize("NFC", name) == name,
        "Use a short, normalized relative path.",
    )
    for part in name.split("/"):
        require(
            part
            and not part.startswith(".")
            and part == part.strip()
            and not part.endswith(".")
            and not re.search(r'[\\:*?"<>|]', part)
            and not any(unicodedata.category(c).startswith("C") for c in part)
            and part.casefold() not in SKIP
            and not (
                ntpath.isreserved(part)
                if hasattr(ntpath, "isreserved")
                else PureWindowsPath(part).is_reserved()
            )
            and not SENSITIVE.search(part),
            "Review a hidden, sensitive, generated or unsafe path.",
        )
    ext = Path(name).suffix.lstrip(".").lower()
    if ext in GAME_DATA:
        require(
            game_data,
            "Game data requires --include-game-data and an owned private target.",
        )
    else:
        require(
            ext in FILES or Path(name).name in {"Makefile", "LICENSE", "README"},
            "Choose source, art or a reviewed data file. Nested archives are excluded.",
        )
    return name.casefold()


def check_rows(rows, config):
    require(
        isinstance(rows, list) and 0 < len(rows) <= MAX_FILES,
        "Select 1 to 10,000 files.",
    )
    files, dirs, total = set(), set(), 0
    for r in rows:
        require(
            isinstance(r, dict)
            and set(r) == {"path", "size", "sha256"}
            and type(r["size"]) is int
            and 0 <= r["size"] <= MAX_FILE
            and isinstance(r["sha256"], str)
            and HEX.fullmatch(r["sha256"]),
            "Invalid file record.",
        )
        key = validate_name(r["path"], config["include_game_data"])
        components = key.split("/")
        parents = {"/".join(components[:i]) for i in range(1, len(components))}
        require(
            key not in files and key not in dirs and not parents & files,
            "Overlapping or duplicate paths.",
        )
        dirs.update(parents)
        files.add(key)
        total += r["size"]
        require(total <= MAX_TOTAL, "Choose at most 1 GiB per packet.")
    return total


def indirect(s):
    return stat.S_ISLNK(s.st_mode) or getattr(s, "st_file_attributes", 0) & 0x400


def regular(path):
    s = path.lstat()
    require(
        stat.S_ISREG(s.st_mode) and not indirect(s) and s.st_nlink == 1,
        "Select direct, single-link files only.",
    )
    return s


def source(root, name):
    p = root
    for part in name.split("/")[:-1]:
        p = p / part
        s = p.lstat()
        require(
            stat.S_ISDIR(s.st_mode) and not indirect(s), "Skip linked source folders."
        )
    p = root / name
    s = regular(p)
    require(
        p.resolve(strict=True) == p and s.st_size <= MAX_FILE,
        "File is indirect or too large.",
    )
    with p.open("rb") as f:
        require(os.path.samestat(s, os.fstat(f.fileno())), "File identity changed.")
        data = f.read(MAX_FILE + 1)
        end = os.fstat(f.fileno())
        require(
            os.path.samestat(s, regular(p))
            and len(data) == s.st_size == end.st_size
            and s.st_mtime_ns == end.st_mtime_ns,
            "Selection changed while reading.",
        )
    # This is a small guardrail for common accidental inclusions. The owner
    # must still review all content, including source, metadata and images.
    text_like = (
        Path(name).suffix[1:].lower() not in GAME_DATA and b"\0" not in data[:4096]
    )
    require(
        not text_like
        or not re.search(
            rb"-----BEGIN [^\n]{0,32}PRIVATE KEY-----|(?i:[\"']?(?:client_secret|private_key|access_token|refresh_token|api_key)[\"']?\s*[:=]\s*[\"'][^\"'\r\n]{8,})",
            data,
        ),
        "Remove embedded private values before packing.",
    )
    return data


def row(name, data):
    return dict(path=name, size=len(data), sha256=digest(data))


def plan(root, names, config):
    root = Path(root).expanduser()
    require(not indirect(root.lstat()), "Choose a direct project folder.")
    root = root.resolve(strict=True)
    require(
        root.is_dir() and 0 < len(names) <= MAX_FILES,
        "Select 1 to 10,000 individual files.",
    )
    rows = []
    total = 0
    for name in sorted(names):
        validate_name(name, config["include_game_data"])
        data = source(root, name)
        total += len(data)
        require(total <= MAX_TOTAL, "Choose at most 1 GiB per packet.")
        rows.append(row(name, data))
    check_rows(rows, config)
    return dict(version=1, policy=config, files=rows, bytes=total)


def archive_digest(handle):
    handle.seek(0)
    value = hashlib.sha256()
    for chunk in iter(lambda: handle.read(1024 * 1024), b""):
        value.update(chunk)
    handle.seek(0)
    return value.hexdigest()


def public_summary(manifest, checksum):
    plan = manifest["selection"]
    return dict(
        sha256=checksum,
        target=plan["policy"]["target"],
        files=len(plan["files"]),
        bytes=plan["bytes"],
        review=digest(encode(plan)),
        expires_utc=stamp(manifest["expires"]),
        expired=time.time() >= manifest["expires"],
        encrypted=False,
        uploaded=False,
    )


def pack(root, selection, review, out):
    check_rows(selection["files"], selection["policy"])
    require(
        digest(encode(selection)) == review,
        "Files, costs or destination changed. Review the new plan before packing.",
    )
    root = Path(root).expanduser().resolve(strict=True)
    out = Path(out).expanduser()
    require(
        out.suffix == ".zip"
        and out.parent.is_dir()
        and not out.resolve().is_relative_to(root),
        "Use a new ZIP outside the project in an existing private directory.",
    )
    created = int(time.time())
    manifest = dict(
        selection=selection,
        created=created,
        expires=created + 3600 * selection["policy"]["hours"],
    )
    require(len(encode(manifest)) <= MAX_MANIFEST, "Select fewer files.")
    fd = os.open(
        out, os.O_CREAT | os.O_EXCL | os.O_RDWR | getattr(os, "O_BINARY", 0), 0o600
    )
    identity = os.fstat(fd)
    try:
        with os.fdopen(fd, "w+b") as fp:
            with zipfile.ZipFile(fp, "w", compression=zipfile.ZIP_STORED) as z:
                z.writestr("selection.json", encode(manifest))
                for r in selection["files"]:
                    name = r["path"]
                    content = source(root, name)
                    require(
                        row(name, content) == r, "Selected file changed while packing."
                    )
                    z.writestr("data/" + name, content)
            fp.flush()
            os.fsync(fp.fileno())
            result = archive_digest(fp)
        return inspect_zip(out, result, selection["policy"]["target"])
    except BaseException:
        if out.exists() and os.path.samestat(identity, out.lstat()):
            out.unlink()
        raise


def parse_manifest(archive, target):
    entries = archive.infolist()
    require(
        2 <= len(entries) <= MAX_FILES + 1
        and entries[0].filename == "selection.json"
        and entries[0].file_size <= MAX_MANIFEST,
        "Unexpected packet layout.",
    )
    for e in entries:
        require(
            e.orig_filename == e.filename
            and not e.is_dir()
            and not (e.flag_bits & 1)
            and e.compress_type == zipfile.ZIP_STORED
            and e.file_size == e.compress_size
            and stat.S_IFMT(e.external_attr >> 16) in (0, stat.S_IFREG),
            "Only direct stored files are allowed.",
        )
    data = archive.read(entries[0])
    m = json.loads(data)
    require(
        encode(m) == data and set(m) == {"selection", "created", "expires"},
        "Unexpected manifest.",
    )
    p = m["selection"]
    require(
        set(p) == {"version", "policy", "files", "bytes"} and p["version"] == 1,
        "Unknown packet version.",
    )
    c = p["policy"]
    require(
        isinstance(c, dict) and c.get("target") == target,
        "This packet belongs on another target.",
    )
    expected = policy(
        target,
        c["hours"],
        c["include_game_data"],
        c.get("hourly"),
        c.get("extra", "0"),
        c.get("ceiling"),
    )
    require(
        c == expected
        and type(m["created"]) is int
        and type(m["expires"]) is int
        and m["created"] > 0
        and m["created"] <= time.time() + 300
        and m["expires"] == m["created"] + c["hours"] * 3600,
        "Wrong time limit, clock or cost estimate.",
    )
    require(check_rows(p["files"], c) == p["bytes"], "Inconsistent byte count.")
    require(
        [(e.filename, e.file_size) for e in entries[1:]]
        == [("data/" + r["path"], r["size"]) for r in p["files"]],
        "Unexpected packet entry.",
    )
    return m


def checked_data(z, r):
    content = z.read("data/" + r["path"])
    require(row(r["path"], content) == r, "Packet contents changed.")
    return content


def compare(folder, rows):
    """Report work to bring back. Never follow links or read new file contents."""
    folder = Path(folder).expanduser()
    require(
        not indirect(folder.lstat()) and folder.is_dir(),
        "Choose the restored directory.",
    )
    folder = folder.resolve(strict=True)
    pending = [folder]
    original = {r["path"]: r for r in rows}
    changed, added, unreviewed = [], [], 0
    visits = 0
    while pending:
        with os.scandir(pending.pop()) as entries:
            for entry in entries:
                visits += 1
                require(visits <= 5 * MAX_FILES, "Review this large workspace locally.")
                s = entry.stat(follow_symlinks=False)
                path = Path(entry.path)
                name = path.relative_to(folder).as_posix()
                if indirect(s):
                    unreviewed += 1
                elif stat.S_ISDIR(s.st_mode):
                    if entry.name.startswith(".") or entry.name.casefold() in SKIP:
                        unreviewed += 1
                    else:
                        pending.append(path)
                elif not stat.S_ISREG(s.st_mode):
                    unreviewed += 1
                elif name in original:
                    previous = original.pop(name)
                    if (
                        s.st_size != previous["size"]
                        or row(name, source(folder, name)) != previous
                    ):
                        changed.append(name)
                else:
                    try:
                        validate_name(name, True)
                        added.append(name)
                    except ValueError:
                        unreviewed += 1
    return {
        "changed": sorted(changed),
        "added": sorted(added),
        "missing": sorted(original),
        "unreviewed_entries": unreviewed,
        "next": "Review additions and edits locally. Pack chosen outputs for mac before retiring this worker.",
    }


def inspect_zip(archive, checksum, target, destination=None, *, compare_to=None):
    archive = Path(archive)
    s = regular(archive)
    require(s.st_size <= MAX_TOTAL + MAX_MANIFEST + 16 * 2**20, "Packet too large.")
    with archive.open("rb") as f:
        require(
            os.path.samestat(s, os.fstat(f.fileno()))
            and HEX.fullmatch(checksum)
            and archive_digest(f) == checksum,
            "Compare with the original SHA-256 on the Mac.",
        )
        with zipfile.ZipFile(f) as z:
            m = parse_manifest(z, target)
            rows = m["selection"]["files"]
            for r in rows:
                checked_data(z, r)
            summary = public_summary(m, checksum)
            if compare_to is not None:
                summary["return_review"] = compare(compare_to, rows)
            if destination is not None:
                require(
                    not summary["expired"],
                    "This lease has expired. Review a new selection.",
                )
                requested = Path(destination).expanduser()
                require(
                    requested.name not in ("", ".", "..")
                    and not indirect(requested.parent.lstat()),
                    "Use a direct, existing parent folder.",
                )
                dest = requested.parent.resolve(strict=True) / requested.name
                # One new directory. Never merge a packet into an active checkout.
                dest.mkdir(mode=0o700)
                for r in rows:
                    name = r["path"]
                    path = dest / name
                    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                    require(
                        path.parent.resolve(strict=True) == path.parent,
                        "Linked destination.",
                    )
                    with path.open("xb") as fp:
                        fp.write(checked_data(z, r))
                    require(
                        row(name, source(dest, name)) == r,
                        "Restored content did not match.",
                    )
                summary["restored"] = len(rows)
            return summary


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="action", required=True)
    for name in ("plan", "pack", "verify", "restore", "compare"):
        cmd = sub.add_parser(name)
        cmd.add_argument("--target", required=True, choices=TARGETS)
        if name in ("plan", "pack"):
            cmd.add_argument("--root", required=True, type=Path)
            cmd.add_argument("--hours", type=int, default=4)
            cmd.add_argument("--hourly-usd", metavar="RATE")
            cmd.add_argument(
                "--extra-usd",
                default="0",
                help="Allowance for storage, data transfer and API calls.",
            )
            cmd.add_argument("--limit-usd", metavar="LIMIT")
            cmd.add_argument("--include-game-data", action="store_true")
            cmd.add_argument(
                "--list",
                type=Path,
                help="UTF-8 file of reviewed relative paths, one per line.",
            )
            if name == "pack":
                cmd.add_argument(
                    "--review", required=True, help="Selection digest printed by plan."
                )
                cmd.add_argument("--out", type=Path, required=True)
            cmd.add_argument("files", nargs="*")
        else:
            cmd.add_argument("archive", type=Path)
            cmd.add_argument(
                "--sha256", required=True, help="Digest returned on the source machine."
            )
            if name == "compare":
                cmd.add_argument(
                    "--workspace",
                    type=Path,
                    required=True,
                    help="Restored directory to check for new work.",
                )
            if name == "restore":
                cmd.add_argument(
                    "--to",
                    type=Path,
                    required=True,
                    help="New folder in a private location.",
                )
    args = cli.parse_args(argv)
    try:
        if args.action in {"plan", "pack"}:
            rules = policy(
                args.target,
                args.hours,
                args.include_game_data,
                args.hourly_usd,
                args.extra_usd,
                args.limit_usd,
            )
            names = list(args.files)
            if args.list:
                require(regular(args.list).st_size <= MAX_MANIFEST, "List too large.")
                names.extend(
                    x for x in args.list.read_text(encoding="utf-8").splitlines() if x
                )
            selection = plan(args.root, names, rules)
            if args.action == "plan":
                result = dict(
                    selection=selection,
                    review=digest(encode(selection)),
                    encrypted=False,
                    uploaded=False,
                )
            else:
                result = pack(args.root, selection, args.review, args.out)
        else:
            result = inspect_zip(
                args.archive,
                args.sha256,
                args.target,
                getattr(args, "to", None),
                compare_to=getattr(args, "workspace", None),
            )
        print(json.dumps(result, indent=2))
        return 0
    except (
        ValueError,
        KeyError,
        TypeError,
        OSError,
        zipfile.BadZipFile,
        OverflowError,
        RecursionError,
    ) as e:
        print("No transfer. " + str(e), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
