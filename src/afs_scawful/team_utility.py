"""Two real Yaze utility contracts tested on unmodified, pinned source inputs."""

from __future__ import annotations

from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re
import shlex
import subprocess
import tempfile

from . import team_native as n
from .local_patch import require

YAZE = n.YAZE
SNAP = "src/app/editor/dungeon/dungeon_snapping.h"
COORDS = "src/app/editor/dungeon/dungeon_coordinates.h"
ACTIONS = "src/app/editor/overworld/tile16/tile16_editor_action_state.h"
SHEET = "src/app/gui/layout/adaptive_sheet_layout.h"
BLOBS = {
    SNAP: "cdde2919ef50c141017b5979e5263bd43219ebaa",
    COORDS: "1c13aac4d45049ceb459cbe245d3225a629c48fd",
    ACTIONS: "083c97425120301ce67ab420feff19617c0e2148",
    SHEET: "261657963ea168e96e1e25f4378cac8a6cc25267",
    ".clang-format": n.BLOBS[".clang-format"],
}
IMGUI = {
    "commit": "b916186e66aa3c02b72c6ca17455516512ed8049",
    "imgui.h": "ee147a1c5eb818c5a524ec8b08bc8ff83129be14",
    "imconfig.h": "d9c05692faa1402d928029af4c4ecea7d8744838",
}
HEADERS = (SNAP, COORDS, ACTIONS, SHEET)
CASES = {
    "Y1": dict(
        prompt=(
            "Dungeon drags just left or above the origin land in the wrong grid cell. "
            "Snap integer pixels to the start of the containing cell, consistent with "
            "the canvas mapper, both for eight-pixel tiles and configurable positive "
            "grid sizes. Keep exact multiples unchanged and nonpositive grid sizes disabled."
        ),
        fails=["SnapToGrid", "SnapToTile"],
        domain="Each input is an integer pixel coordinate from -65535 through 65535 inclusive. Include signed values near grid boundaries.",
        minimum=-65535,
        maximum=65535,
    ),
    "Y2": dict(
        prompt=(
            "The tile action toolbar and adaptive sheet grid can report negative or "
            "incorrect row counts near the signed 32-bit item limit. Count every partial "
            "row and avoid overflowing intermediate arithmetic. Preserve empty counts, "
            "existing column selection and the one-column fallback."
        ),
        fails=["ComputeTile16ActionRowCount", "ResolveAdaptiveSheetGridLayout"],
        domain="Each input is a single integer item count between 0 and 2147483647 inclusive. Include values near the upper limit and partial rows.",
        minimum=0,
        maximum=2147483647,
    ),
}
# Inputs visible at each site. The editor sizes the sheet before assigning rows.
SITES = {
    "SnapToTile": (SNAP, ["pixel"], "Eight pixels per tile."),
    "SnapToGrid": (
        SNAP,
        ["pixel", "grid_size"],
        "A nonpositive grid size already returns the input pixel.",
    ),
    "ComputeTile16ActionRowCount": (
        ACTIONS,
        ["action_count", "column_count"],
        "The count is positive and the column count has already been clamped to at least one.",
    ),
    "ResolveAdaptiveSheetGridLayout": (
        SHEET,
        ["item_count", "columns"],
        "Initializer for the integer row count. The local columns variable is the selected positive column count. Empty sheets already returned.",
    ),
    "IsValidRoomId": (COORDS, ["room_id", "kRoomCount"], "There are 296 legacy rooms."),
    "IsWithinBounds": (
        COORDS,
        ["canvas_x", "canvas_y", "margin", "kRoomPixelWidth", "kRoomPixelHeight"],
        "Canvas dimensions are 512 by 512 pixels.",
    ),
}


def _git(repo, *args):
    return subprocess.check_output(
        ["/usr/bin/git", "--no-replace-objects", *args],
        cwd=repo,
        env={"PATH": "/usr/bin:/bin"},
        timeout=10,
    )


@lru_cache(maxsize=7)
def _blob(path):
    repo, oid = (
        (YAZE / "ext/imgui", IMGUI[path])
        if path in ("imgui.h", "imconfig.h")
        else (YAZE, BLOBS[path])
    )
    data = _git(repo, "cat-file", "blob", oid)
    digest = hashlib.sha1(
        f"blob {len(data)}\0".encode() + data, usedforsecurity=False
    ).hexdigest()
    require(digest == oid, "wrong utility blob")
    return data.decode("utf-8")


def check_imgui(live=True):
    repo = YAZE / "ext/imgui"
    if live:
        require(
            repo.resolve() == repo
            and _git(repo, "rev-parse", "HEAD").decode().strip() == IMGUI["commit"],
            "ImGui checkout changed",
        )
    for name in ("imgui.h", "imconfig.h"):
        require(
            _git(repo, "rev-parse", IMGUI["commit"] + ":" + name).decode().strip()
            == IMGUI[name],
            "wrong ImGui input",
        )
        if live:
            path = repo / name
            require(
                path.resolve() == path and path.read_bytes() == _blob(name).encode(),
                "dirty ImGui input",
            )


# Integer expressions only. Never interpret includes, project settings or commands.
_TOKEN = re.compile(
    r"[ \t\r\n]+|0[xX][0-9a-fA-F]+|0|[1-9][0-9]*|[a-zA-Z_][a-zA-Z_0-9]*|==|!=|>=|<=|&&|\|\||[()!~+*/%<>&^|?:-]"
)
_BINARY = frozenset("== != >= <= && || < > + - * / % & ^ | ? :".split())


def validate_expression(expression, parameter):
    error = "invalid expression"
    names = [parameter] if isinstance(parameter, str) else parameter
    require(any(names == values[1] for values in SITES.values()), error)
    require(
        isinstance(expression, str)
        and 0 < len(expression) <= 400
        and not re.search(r"\+\+|--|//|/\*|\*/|::", expression),
        error,
    )
    parts = _TOKEN.findall(expression)
    require("".join(parts) == expression and len(parts) <= 160, error)
    operand = True
    levels = [0]
    for token in parts:
        if token.isspace():
            continue
        if operand:
            if token == "(":
                require(len(levels) <= 16, error)
                levels.append(0)
            elif token not in ("+", "-", "~", "!"):
                require(
                    token in names
                    or token[0].isdigit()
                    and int(token, 0) <= 2147483647,
                    error,
                )
                operand = False
        elif token == ")":
            require(len(levels) > 1 and levels.pop() == 0, error)
        else:
            require(token in _BINARY, error)
            if token == "?":
                levels[-1] += 1
            if token == ":":
                levels[-1] -= 1
                require(levels[-1] >= 0, error)
            operand = True
    require(not operand and levels == [0], error)


def _configure(root, files, *, wrap_original=False):
    (root / "imgui").mkdir()
    for path in ("imgui.h", "imconfig.h"):
        (root / "imgui" / path).write_text(_blob(path))
    for path in HEADERS:
        (root / Path(path).name).write_text(files[path])
    (root / ".clang-format").write_text(_blob(".clang-format"))
    (root / "index.cc").write_text(
        "".join(f'#include "{Path(path).name}"\n' for path in HEADERS)
    )
    (root / "verify.cc").touch()
    (root / "CMakeLists.txt").write_text("""cmake_minimum_required(VERSION 3.20)
project(afs_utilities LANGUAGES CXX)
set(CMAKE_EXPORT_COMPILE_COMMANDS ON)
set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_EXTENSIONS OFF)
add_library(header_index OBJECT index.cc)
add_executable(verify verify.cc)
target_include_directories(verify SYSTEM PRIVATE "${GTEST_INCLUDE}")
target_compile_options(verify PRIVATE -fsanitize=undefined -fsanitize-trap=undefined)
if(WRAP_ORIGINAL)
  target_compile_options(verify PRIVATE -fwrapv)
endif()
target_link_libraries(verify PRIVATE /usr/local/lib/libgtest_main.a /usr/local/lib/libgtest.a)
""")
    n._run(
        root,
        [
            n.CMAKE,
            "-G",
            "Ninja",
            "-S",
            ".",
            "-B",
            "build",
            f"-DCMAKE_CXX_COMPILER={n.CLANG}",
            f"-DGTEST_INCLUDE={n.GTEST}",
            f"-DWRAP_ORIGINAL={int(wrap_original)}",
        ],
    )


def _decls(node):
    if node["kind"] == "NamespaceDecl":
        for child in node.get("inner", []):
            yield from _decls(child)
    elif node["kind"] == "FunctionDecl" and node["name"] in SITES:
        yield node


def _site(fn):
    name = fn["name"]
    path, args, context = SITES[name]
    src = _blob(path)
    (block,) = [node for node in fn["inner"] if node["kind"] == "CompoundStmt"]
    if name == "ResolveAdaptiveSheetGridLayout":
        (item,) = [
            v
            for line in block["inner"]
            if line["kind"] == "DeclStmt"
            for v in line["inner"]
            if v.get("name") == "rows"
        ]
    else:
        item = block["inner"][-1]
        require(item["kind"] == "ReturnStmt", "unexpected return site")
    span = item["inner"][0]["range"]
    start = span["begin"]["offset"]
    end = span["end"]["offset"] + span["end"]["tokLen"]
    require(src.isascii() and src[end] == ";", "unexpected expression span")
    signature = src[fn["range"]["begin"]["offset"] : block["range"]["begin"]["offset"]]
    return dict(
        name=name,
        path=path,
        parameter=list(args),
        context=context,
        signature=" ".join(signature.split()),
        start=start,
        end=end,
        expression=src[start:end],
    )


@lru_cache(maxsize=1)
def _index():
    with tempfile.TemporaryDirectory(prefix="afs-utility-index-") as d:
        root = Path(d).resolve()
        _configure(root, {path: _blob(path) for path in HEADERS})
        commands = json.loads((root / "build/compile_commands.json").read_text())
        (entry,) = [c for c in commands if Path(c["file"]) == root / "index.cc"]
        args = shlex.split(entry["command"])
        require(
            args[0] == n.CLANG and Path(entry["directory"]) == root / "build",
            "unexpected compiler",
        )
        index = args.index("-o")
        del args[index : index + 2]
        args.remove("-c")
        stream = n._run(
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
    sites = {}
    while stream:
        tree, consumed = json.JSONDecoder().raw_decode(stream)
        stream = stream[consumed:].strip()
        for fn in _decls(tree):
            site = _site(fn)
            require(
                Path(tree["loc"]["file"]).name == Path(site["path"]).name,
                "wrong AST source",
            )
            sites[fn["name"]] = site
    require(set(sites) == set(SITES), "wrong utility catalog")
    return sites


def catalog(files, style):
    require(
        style == _blob(".clang-format") and set(files) == set(HEADERS),
        "wrong utility inputs",
    )
    result = {}
    for path in HEADERS:
        clean, candidate = _blob(path), files[path]
        require(
            isinstance(candidate, str) and len(candidate) < 16384,
            "invalid utility header",
        )
        before = after = 0
        for name, site in _index().items():
            if site["path"] != path:
                continue
            fixed = clean[before : site["start"]]
            require(candidate.startswith(fixed, after), "non-expression change")
            start = after + len(fixed)
            end = candidate.find(";", start)
            require(end >= start, "invalid expression")
            expression = candidate[start:end]
            validate_expression(expression, site["parameter"])
            result[name] = dict(
                site,
                start=start,
                end=end,
                expression=expression,
                parameter=list(site["parameter"]),
            )
            before, after = site["end"], end
        require(candidate[after:] == clean[before:], "non-expression change")
    return result


def _driver(exercise, probes):
    return (
        "#include <array>\n#include <cmath>\n#include <cstdint>\n"
        '#include <cstdio>\n#include <gtest/gtest.h>\n#include "index.cc"\n'
        f"constexpr bool kSnap = {str(exercise == 'Y1').lower()};\n"
        f"constexpr std::array<int,{len(probes)}> kProbes = {{{','.join(map(str, probes))}}};\n"
        + r"""
namespace {
using namespace yaze::editor;
namespace gui = yaze::gui;

void Report(const char* name, int failures) {
  std::printf("AFS_CHECK %s %d\n", name, failures);
  EXPECT_EQ(0, failures);
}

template<class Match>
void Check(const char* name, bool snap, Match matches) {
  int failures = 0;
  if (snap) {
    for (int p=kSnap ? -65535 : 0; p<=65535; ++p) failures+=!matches(p);
  } else {
    for (int n=-2; n<=512; ++n) failures+=!matches(n);
    if (!kSnap) for (int i=0; i<256; ++i) failures+=!matches(INT32_MAX-i);
  }
  if (snap==kSnap) {
    for(int p:kProbes) if(!matches(p)){
      ++failures;
      std::printf("AFS_PROBE %d\n",p);
    }
  }
  Report(name,failures);
}

int Cell(int p,int g) {
  return g>0 ? static_cast<int>(std::floor(double(p)/g))*g : p;
}
TEST(YazeUtility,SnapToTile) {
  Check("SnapToTile", true, [](int p) {
    return snapping::SnapToTile(p)==Cell(p,8)
        && snapping::SnapToTileGrid(ImVec2(p,p)).y==Cell(p,8);
  });
}
TEST(YazeUtility,SnapToGrid) {
  Check("SnapToGrid",true, [](int p) {
    for(int g:{-2,0,1,3,4,7,8,16,31,257}) {
      if(snapping::SnapToGrid(p,g)!=Cell(p,g))return false;
    }
    auto item=snapping::SnapToItemGrid(ImVec2(p,p));
    return item.x==Cell(p,4) && item.y==Cell(p,16);
  });
}

int Rows(int n,int columns) {
  int64_t c=std::max(1,columns);
  return n>0 ? int((n+c-1)/c) : 0;
}
TEST(YazeUtility,ComputeTile16ActionRowCount) {
  Check("ComputeTile16ActionRowCount",false,[](int n) {
    for(int c:{-5,0,1,2,3,7,16,31,128}) {
      if (ComputeTile16ActionRowCount(n,c)!=Rows(n,c)) return false;
    }
    return true;
  });
}
TEST(YazeUtility,ResolveAdaptiveSheetGridLayout) {
  Check("ResolveAdaptiveSheetGridLayout",false,[](int n) {
    for(int c:{-5,0,1,2,3,7,16,31,128}) {
      auto grid=gui::ResolveAdaptiveSheetGridLayout(8.0f*c,8,8,n,c,
            gui::AdaptiveSheetScaleMode::k1x,1.0f,1.0f,0.0f,0.0f);
      if (grid.columns!=std::max(1,std::min(c,n)) || grid.rows!=Rows(n,c)) return false;
    }
    return true;
  });
}

TEST(YazeUtility,IsWithinBounds) {
  int failures = 0;
  for (int m : {0,1,3,8}) {
    for (int x=-10;x<=522;++x) {
      for (int y : {-8,-1,0,511,512,519,520}) {
        bool inside=std::min(x,y)>=-m && std::max(x,y)<512+m;
        failures+=(dungeon_coords::IsWithinBounds(x,y,m)!=inside);
      }
    }
  }
  Report("IsWithinBounds",failures);
}
TEST(YazeUtility,IsValidRoomId) {
  int failures=0;
  for (int id=-4;id<=511;++id) failures+=(dungeon_coords::IsValidRoomId(id)!=(id>=0 && id<=295));
  Report("IsValidRoomId",failures);
}
}  // namespace
"""
    )


_HINTS = {
    "SnapToTile": "A pixel can land outside its eight-pixel cell.",
    "SnapToGrid": "Check signed cell boundaries, exact multiples and disabled grids.",
    "ComputeTile16ActionRowCount": "Check partial rows and large counts for the toolbar.",
    "ResolveAdaptiveSheetGridLayout": "Check large counts and the selected column count for the sheet.",
    "IsWithinBounds": "The room edge or its margin changed.",
    "IsValidRoomId": "A room ID changed validity.",
}


def verify(
    original: dict[str, str],
    candidate: dict[str, str],
    style: str,
    probes: list[int],
    exercise: str,
) -> dict:
    """Check both targets plus ordinary cases for the other four symbols."""
    require(
        original == {path: _blob(path) for path in HEADERS}, "wrong reference headers"
    )
    require(exercise in CASES, "invalid exercise")
    spec = CASES[exercise]
    require(
        isinstance(probes, list)
        and len(probes) <= 256
        and all(
            type(v) is int and spec["minimum"] <= v <= spec["maximum"] for v in probes
        ),
        "invalid probes",
    )
    symbols = catalog(candidate, style)
    # Original Y2 overflows signed int. Use deterministic wrap only while a
    # known bad expression remains. A passing candidate must run under strict
    # undefined-behavior traps, including signed overflow, on every test.
    unchanged = [
        name
        for name in spec["fails"]
        if symbols[name]["expression"] == _index()[name]["expression"]
    ]
    wrap_original = exercise == "Y2" and bool(unchanged)
    with tempfile.TemporaryDirectory(prefix="afs-utility-check-") as temp:
        root = Path(temp).resolve()
        _configure(root, candidate, wrap_original=wrap_original)
        driver = n._run(
            root,
            [n.FORMAT, "--style=file", "--assume-filename=verify.cc"],
            text=_driver(exercise, probes),
        )
        (root / "verify.cc").write_text(driver.stdout)
        build = n._run(
            root,
            [n.CMAKE, "--build", "build", "--target", "verify", "--parallel", "1"],
            check=False,
        )
        if build.returncode:
            message = build.stdout + build.stderr
            if "error:" in message and any(Path(h).name in message for h in HEADERS):
                raise ValueError("invalid expression")
            build.check_returncode()
        exe = str(root / "build/verify")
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
    if result.returncode < 0:
        raise ValueError("invalid expression")
    checks = re.findall(r"^AFS_CHECK (\w+) (\d+)$", result.stdout, re.M)
    names = sorted(symbols)
    failed = sorted(name for name, count in checks if int(count))
    bad = {int(x) for x in re.findall(r"^AFS_PROBE (-?\d+)$", result.stdout, re.M)}
    require(
        sorted(name for name, _ in checks) == names
        and bad.issubset(probes)
        and result.returncode == int(bool(failed)),
        "incomplete sandboxed GoogleTest verification",
    )
    require(
        not wrap_original or set(unchanged).issubset(failed),
        "invalid signed overflow control",
    )
    return dict(
        names=names,
        failed=failed,
        probes=sorted(bad),
        status="failed" if failed else "passed",
        returncode=result.returncode,
        hints={key: _HINTS[key] for key in failed},
    )
