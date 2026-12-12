"""Mac-only, isolated C++ qualification of two pinned Yaze header fixtures."""

from __future__ import annotations

from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re
import shlex
import subprocess
import tempfile

from .local_patch import require

YAZE = Path.home() / "src/hobby/yaze"
POT = "src/zelda3/dungeon/pot_item_position.h"
ROUTING = "src/zelda3/dungeon/object_render_routing.h"
# Yaze d6786835782c. No model-provided path or flag enters the build.
BLOBS = {
    POT: "754f9c78a23538b29879342b559a2194b4f20a80",
    ROUTING: "1bf16d82b5236bddd7baa47a4ae5be25ca279260",
    ".clang-format": "df2202e500772865061a3406d068cb63768813d0",
}
GTEST = (
    Path.home()
    / ".cpm-cache/googletest/9b33dc2441e2da8f3c6ddb3d202ec097d87a0994/googletest/include"
)
CMAKE = "/opt/homebrew/bin/cmake"
CLANG = "/usr/bin/clang++"
FORMAT = "/opt/homebrew/bin/clang-format"
TOKEN = re.compile(
    r"[ \t\r\n]+|0[xX][0-9a-fA-F]+|0|[1-9][0-9]*|[a-z_]+|"
    r"==|!=|>=|<=|>>|<<|&&|\|\||[()!~+*<>&^|-]"
)


def validate_expression(expression: str, parameter: str):
    """Accept a small, bounded integer grammar. Clang checks types separately."""
    error = "invalid expression"
    require(
        parameter in ("word", "object_id")
        and isinstance(expression, str)
        and 0 < len(expression) <= 400
        and "++" not in expression
        and "--" not in expression,
        error,
    )
    parts = TOKEN.findall(expression)
    require("".join(parts) == expression and len(parts) <= 160, error)
    depth = 0
    need_operand = True
    for token in parts:
        if token.isspace():
            continue
        if need_operand:
            if token == "(":
                depth += 1
                require(depth <= 16, error)
            elif token in {"!", "~", "-", "+"}:
                continue
            else:
                require(
                    token == parameter
                    or (token[0].isdigit() and int(token, 0) <= 65535),
                    error,
                )
                need_operand = False
        elif token == ")":
            depth -= 1
            require(depth >= 0, error)
        else:
            require(
                token
                in {
                    "==",
                    "!=",
                    ">=",
                    "<=",
                    ">>",
                    "<<",
                    "&&",
                    "||",
                    "<",
                    ">",
                    "+",
                    "-",
                    "*",
                    "&",
                    "^",
                    "|",
                },
                error,
            )
            need_operand = True
    require(not need_operand and depth == 0, error)


@lru_cache(maxsize=3)
def _blob(path):
    data = subprocess.check_output(
        ["/usr/bin/git", "--no-replace-objects", "cat-file", "blob", BLOBS[path]],
        cwd=YAZE,
        env={"PATH": "/usr/bin:/bin"},
        timeout=10,
    )
    digest = hashlib.sha1(f"blob {len(data)}\0".encode() + data, usedforsecurity=False)
    require(digest.hexdigest() == BLOBS[path], "wrong Yaze blob")
    # AST byte offsets equal Python character indexes for these pinned ASCII headers.
    return data.decode("ascii")


def _run(root, args, *, text=None, check=True):
    return subprocess.run(
        args,
        cwd=root,
        env={
            "HOME": str(root),
            "TMPDIR": str(root),
            "PATH": "/usr/bin:/bin:/opt/homebrew/bin",
            "LC_ALL": "C",
        },
        input=text,
        text=True,
        capture_output=True,
        timeout=45,
        check=check,
    )


def _configure(root):
    for path in (POT, ROUTING):
        (root / Path(path).name).write_text(_blob(path))
    (root / ".clang-format").write_text(_blob(".clang-format"))
    (root / "index.cc").write_text(
        '#include "pot_item_position.h"\n#include "object_render_routing.h"\n'
    )
    (root / "verify.cc").touch()
    (root / "CMakeLists.txt").write_text(
        """cmake_minimum_required(VERSION 3.20)
project(afs_headers LANGUAGES CXX)
set(CMAKE_EXPORT_COMPILE_COMMANDS ON)
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_EXTENSIONS OFF)
add_library(header_index OBJECT index.cc)
add_executable(verify verify.cc)
target_include_directories(verify SYSTEM PRIVATE "${GTEST_INCLUDE}")
target_compile_options(verify PRIVATE -fsanitize=undefined -fsanitize-trap=undefined)
target_link_libraries(verify PRIVATE /usr/local/lib/libgtest_main.a /usr/local/lib/libgtest.a)
"""
    )
    _run(
        root,
        [
            CMAKE,
            "-G",
            "Ninja",
            "-S",
            ".",
            "-B",
            "build",
            f"-DCMAKE_CXX_COMPILER={CLANG}",
            f"-DGTEST_INCLUDE={GTEST}",
        ],
    )


def _decls(node):
    if node["kind"] == "NamespaceDecl":
        for child in node.get("inner", ()):
            yield from _decls(child)
    elif node["kind"] == "FunctionDecl" and node["type"]["qualType"] in {
        "int (uint16_t)",
        "bool (int)",
    }:
        yield node


@lru_cache(maxsize=1)
def _index():
    """Extract exact editable spans from the clean CMake compilation database once."""
    with tempfile.TemporaryDirectory(prefix="afs-yaze-index-") as temp:
        root = Path(temp).resolve()
        _configure(root)
        commands = json.loads((root / "build/compile_commands.json").read_text())
        (entry,) = [c for c in commands if Path(c["file"]) == root / "index.cc"]
        args = shlex.split(entry["command"])
        require(
            args[0] == CLANG and Path(entry["directory"]) == root / "build",
            "wrong CMake compiler",
        )
        # Keep CMake's SDK, language and architecture settings. Avoid object output.
        del args[args.index("-o") : args.index("-o") + 2]
        args.remove("-c")
        stream = _run(
            root,
            [
                *args,
                "-fsyntax-only",
                "-Xclang",
                "-ast-dump=json",
                "-Xclang",
                "-ast-dump-filter=yaze",
            ],
        ).stdout.strip()
    result = {}
    while stream:
        tree, n = json.JSONDecoder().raw_decode(stream)
        stream = stream[n:].strip()
        (path,) = [
            p for p in (POT, ROUTING) if Path(p).name == Path(tree["loc"]["file"]).name
        ]
        source = _blob(path)
        for fn in _decls(tree):
            arg, block = fn["inner"]
            (stmt,) = block["inner"]
            require(
                arg["kind"] == "ParmVarDecl" and stmt["kind"] == "ReturnStmt",
                "unexpected header AST",
            )
            expr = stmt["inner"][0]["range"]
            start = expr["begin"]["offset"]
            end = expr["end"]["offset"] + expr["end"]["tokLen"]
            signature = source[
                fn["range"]["begin"]["offset"] : block["range"]["begin"]["offset"]
            ].strip()
            result[fn["name"]] = dict(
                path=path,
                signature=signature,
                parameter=arg["name"],
                start=start,
                end=end,
                expression=source[start:end],
            )
    require(len(result) == 7, "expected seven header functions")
    return result


def catalog(files: dict[str, str], style: str) -> dict[str, dict]:
    """Validate every non-editable byte and locate the shifted expression spans."""
    require(
        style == _blob(".clang-format") and set(files) == {POT, ROUTING},
        "unexpected header inputs",
    )
    result = {}
    for path in (POT, ROUTING):
        clean, candidate = _blob(path), files[path]
        require(
            isinstance(candidate, str) and len(candidate) < 8192, "unexpected header"
        )
        before = after = 0
        for name, spec in _index().items():
            if spec["path"] != path:
                continue
            fixed = clean[before : spec["start"]]
            require(candidate.startswith(fixed, after), "non-expression header change")
            start = after + len(fixed)
            end = candidate.find(";", start)
            require(end >= start, "invalid expression")
            expression = candidate[start:end]
            validate_expression(expression, spec["parameter"])
            result[name] = dict(spec, expression=expression, start=start, end=end)
            before, after = spec["end"], end
        require(candidate[after:] == clean[before:], "non-expression header change")
    return result


def _driver(symbols, probes):
    # Rename the namespace while including the exact originals, then reset
    # their include guards for the two candidate headers in this same unit.
    code = """#include <array>
#include <cstdio>
#include <gtest/gtest.h>
#define yaze afs_reference
#include "pot_item_position.h"
#include "object_render_routing.h"
#undef yaze
#undef YAZE_ZELDA3_DUNGEON_POT_ITEM_POSITION_H_
#undef YAZE_ZELDA3_DUNGEON_OBJECT_RENDER_ROUTING_H_
#include "candidate/pot_item_position.h"
#include "candidate/object_render_routing.h"
"""
    code += f"constexpr std::array<unsigned, {len(probes)}> probes = {{{','.join(map(str, probes))}}};\n"
    for name, symbol in symbols.items():
        prefix = "zelda3::"
        if symbol["path"] == ROUTING:
            prefix += "object_render_routing::"
        fn = prefix + name
        code += f"""
TEST(HeaderContract, {name}) {{
    unsigned failures = 0;
    for (unsigned v=0; v<65536; ++v) {{
        if (yaze::{fn}(v) != afs_reference::{fn}(v)) ++failures;
    }}
    for (unsigned v: probes) {{
        if (yaze::{fn}(v) != afs_reference::{fn}(v)) std::printf("AFS_PROBE %u\\n",v);
    }}
    std::printf("AFS_CHECK {name} %u\\n", failures);
    EXPECT_EQ(0u, failures);
}}
"""
    return code


def verify(
    original: dict[str, str], candidate: dict[str, str], style: str, probes: list[int]
) -> dict:
    """Run all seven GoogleTest comparisons, plus the requested independent probes."""
    require(
        original == {path: _blob(path) for path in (POT, ROUTING)},
        "wrong reference headers",
    )
    require(
        isinstance(probes, list)
        and len(probes) <= 256
        and all(type(v) is int and 0 <= v <= 65535 for v in probes),
        "invalid probes",
    )
    symbols = catalog(candidate, style)
    with tempfile.TemporaryDirectory(prefix="afs-yaze-check-") as temp:
        root = Path(temp).resolve()
        _configure(root)
        (root / "candidate").mkdir()
        for path, text in candidate.items():
            (root / "candidate" / Path(path).name).write_text(text)
        driver = _run(
            root,
            [FORMAT, "--style=file", "--assume-filename=verify.cc"],
            text=_driver(symbols, probes),
        )
        (root / "verify.cc").write_text(driver.stdout)
        build = _run(
            root,
            [CMAKE, "--build", "build", "--target", "verify", "--parallel", "1"],
            check=False,
        )
        if build.returncode:
            message = build.stdout + build.stderr
            if "candidate/" in message and "error:" in message:
                raise ValueError("invalid expression")
            build.check_returncode()
        exe = str(root / "build/verify")
        # Only this binary and system libraries. No checkout, home, writes,
        # child processes or network. GoogleTest needs its actual cwd readable.
        policy = f"""(version 1)(deny default)
(allow process-exec (literal {json.dumps(exe)}))
(allow file-read* file-map-executable (subpath "/usr/lib") (subpath "/System")
       (literal "/") (literal {json.dumps(exe)}))
(allow sysctl-read)"""
        result = subprocess.run(
            ["/usr/bin/sandbox-exec", "-p", policy, exe, "--gtest_color=no"],
            cwd="/",
            env={"LC_ALL": "C"},
            text=True,
            capture_output=True,
            timeout=8,
        )
    # Undefined arithmetic traps, rather than being counted as a failed comparison.
    if result.returncode < 0:
        raise ValueError("invalid expression")
    checks = re.findall(r"^AFS_CHECK (\w+) (\d+)$", result.stdout, re.M)
    names = sorted(symbols)
    failed = sorted(name for name, count in checks if int(count))
    bad_probes = {int(n) for n in re.findall(r"^AFS_PROBE (\d+)$", result.stdout, re.M)}
    require(
        sorted(name for name, _ in checks) == names
        and bad_probes.issubset(probes)
        and result.returncode == int(bool(failed)),
        "incomplete sandboxed GoogleTest verification",
    )
    return dict(
        names=names,
        failed=failed,
        probes=sorted(bad_probes),
        status="failed" if failed else "passed",
        returncode=result.returncode,
    )
