"""Native checks on exact free-function slices from pinned Yaze source files.

Compile only the selected definitions with their local constants. These checks
establish utility-level behavior on synthetic boundaries, not editor behavior.
"""

from __future__ import annotations

from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile

from . import team_native as n, team_utility as u
from .local_patch import require

YAZE = n.YAZE
SPRITE = "src/app/editor/sprite/sprite_editor_internal.h"
SCRATCH = "src/app/editor/overworld/ui/tiles/scratch_space.cc"
ROOM = "src/zelda3/dungeon/room.cc"
SHEETS = "src/zelda3/gfx_sheet_storage.cc"
PATTERNS = "src/zelda3/dungeon/dungeon_tile_patterns.cc"
ENTITY = "src/zelda3/dungeon/expanded_entity_catalog.cc"
SLOTS = "src/zelda3/sprite/sprite_sheet_slots.h"
HEADER = "src/zelda3/dungeon/room_header_destination.h"

# d6786835782cd3e3ca48f05adc8f76c1f2e26c16. No user-supplied source paths.
BLOBS = {
    SPRITE: "7318aa8a733d3285d074786c1f10abd889dc157d",
    SCRATCH: "d492f307db6d690326c0748472e297ef0ee21fdb",
    ROOM: "d9516884173ba2ef19704527254b7fab401d88f0",
    SHEETS: "296bb728aea6654d9f8df4ff8a8394f4827eb827",
    PATTERNS: "2764ee7e60589f05286e76a36211cada4f960f6e",
    ENTITY: "32e68b9b31a0c1a5f0ebea531c168281f7073dc4",
    SLOTS: "a68f42a88a1826106149fba7e83f25b6fa8bc7d8",
    HEADER: "1aa53ace56ed145cde1d159b0ddbc125fa3c3ea3",
    ".clang-format": "df2202e500772865061a3406d068cb63768813d0",
}
HEADERS = tuple(p for p in BLOBS if p != ".clang-format")

CASES = {
    "Y3": dict(
        prompt=(
            "Large signed steps in the sprite frame and overworld scratch page navigators "
            "can jump to the wrong end. Clamp the mathematical sum to the valid index range "
            "without signed overflow for any two 32-bit inputs. Preserve the empty-list guards."
        ),
        fails=["StepFrameIndex", "StepScratchPageIndex"],
        minimum=-2147483648,
        maximum=2147483647,
        domain="Signed 32-bit navigation deltas near overflow and ordinary values",
    ),
    "Y4": dict(
        prompt=(
            "Room block and graphics sheet checks report a collision with an empty byte range "
            "nested inside another range. A half-open span owns its start but excludes its end. "
            "Two spans overlap only when they share at least one byte. Preserve adjacent and "
            "ordinary nonempty cases in both utilities."
        ),
        fails=["HalfOpenRangesOverlap", "Overlaps"],
        minimum=0,
        maximum=4194303,
        domain="Nonnegative byte offsets, including the first and last address",
    ),
    "Y5": dict(
        prompt=(
            "Two unsigned address checks accept invalid high addresses. Bank 00 pattern words "
            "must be even and fit entirely between the first pattern and the exclusive bank end "
            "without wrapping. Expanded-entity LoROM addresses must fit in 24 bits, retain the "
            "existing normalized bank exclusions and require the high half of each bank."
        ),
        fails=["IsValidBank00PatternPc", "IsValidLoRomAddress"],
        minimum=0,
        maximum=4294967295,
        domain="Unsigned 32-bit addresses at word, 24-bit and 32-bit boundaries",
    ),
    "Y6": dict(
        prompt=(
            "Oversized dungeon metadata can look valid after masking. A dungeon spriteset is "
            "in the documented inclusive range 0x40 through 0x8F. A header destination byte "
            "must decode to the exact requested room on the source's 16-bit page. Return -1 "
            "for an unrepresentable destination. Preserve valid entries and cross-page rejection."
        ),
        fails=["EncodeHeaderDestinationRoom", "IsUnderworldSpriteset"],
        minimum=-65536,
        maximum=2147483647,
        domain="Integer spriteset or destination identifiers near byte and word limits",
    ),
}

SITES = {
    "StepFrameIndex": (
        SPRITE,
        ["current", "delta", "frame_count"],
        "First operand of std::clamp(..., 0, frame_count - 1). frame_count is positive.",
    ),
    "StepScratchPageIndex": (
        SCRATCH,
        ["current_idx", "delta", "page_count"],
        "First operand of std::clamp(..., 0, page_count - 1). page_count is positive.",
    ),
    "HalfOpenRangesOverlap": (
        ROOM,
        ["first_begin", "first_end", "second_begin", "second_end"],
        "Return value for two signed half-open PC intervals.",
    ),
    "Overlaps": (
        SHEETS,
        ["a_begin", "a_end", "b_begin", "b_end"],
        "Return value for two unsigned half-open graphics intervals.",
    ),
    "IsValidBank00PatternPc": (
        PATTERNS,
        ["pc", "kFirstPatternPc", "kPatternBankEnd"],
        "kFirstPatternPc = 0x1B52, kPatternBankEnd = 0x8000. pc is unsigned.",
    ),
    "IsValidLoRomAddress": (
        ENTITY,
        ["snes_addr", "bank"],
        "Final return. The existing guard already rejected normalized banks 0x7E and 0x7F.",
    ),
    "EncodeHeaderDestinationRoom": (
        HEADER,
        ["source_room_id", "destination_room_id"],
        "Final return. Existing guard rejects negative destinations and unequal bits 8 through 15.",
    ),
    "IsUnderworldSpriteset": (
        SLOTS,
        ["spriteset"],
        "Return whether this integer indexes a dungeon sprite set.",
    ),
}
_HINTS = {
    "StepFrameIndex": "Frame stepping wraps before clamping. Preserve both signed extremes.",
    "StepScratchPageIndex": "Page navigation can reverse near the signed limits. Check the sum before clamping.",
    "HalfOpenRangesOverlap": "Room ranges can be empty in either argument.",
    "Overlaps": "Check zero length graphics ranges in both positions.",
    "IsValidBank00PatternPc": "The address of a full word near the unsigned maximum can wrap.",
    "IsValidLoRomAddress": "Bits above the 24-bit entity address are being ignored.",
    "EncodeHeaderDestinationRoom": "A large destination aliases a lower room on the same page.",
    "IsUnderworldSpriteset": "The spriteset range has both a lower and an upper bound.",
}


@lru_cache(maxsize=len(BLOBS))
def _blob(path):
    data = u._git(YAZE, "cat-file", "blob", BLOBS[path])
    digest = hashlib.sha1(f"blob {len(data)}\0".encode() + data, usedforsecurity=False)
    require(digest.hexdigest() == BLOBS[path], "wrong source blob")
    return data.decode("utf-8")


# The compiler receives only pure expressions. No calls, includes, casts,
# statements, comments, increment or assignment operators are permitted.
_TOKEN = re.compile(
    r"<<|>>|(?:0[xX][\da-fA-F]+|[1-9][0-9]*|0)[uU]?|" + u._TOKEN.pattern
)


def validate_expression(expression, parameter):
    error = "invalid expression"
    require(any(parameter == args for _, args, _ in SITES.values()), error)
    require(
        isinstance(expression, str)
        and expression.isascii()
        and 0 < len(expression) <= 400
        and not re.search(r"\+\+|--|//|/\*|\*/|::|[\r\n]", expression),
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
            elif token not in {"+", "-", "~", "!"}:
                require(
                    token in parameter
                    or token[0].isdigit()
                    and int(token.rstrip("uU"), 0) <= 4294967295,
                    error,
                )
                operand = False
        elif token == ")":
            require(len(levels) > 1 and levels.pop() == 0, error)
        else:
            require(token in u._BINARY or token in {"<<", ">>"}, error)
            if token == "?":
                levels[-1] += 1
            if token == ":":
                levels[-1] -= 1
                require(levels[-1] >= 0, error)
            operand = True
    require(not operand and levels == [0], error)


def _function(path, name):
    # The pinned definitions are ASCII. Whole files can contain non-ASCII
    # comments, so map the extracted byte ranges back to character offsets.
    source = _blob(path)
    matches = list(
        re.finditer(
            r"^(?:inline |constexpr )?(?:bool|int) " + name + r"\(", source, re.M
        )
    )
    require(len(matches) == 1, "unexpected function count")
    start = matches[0].start()
    end = source.index("\n}", start) + 2
    require(source[start:end].isascii(), "unexpected function encoding")
    return start, end


def _translation(files):
    src = "#include <algorithm>\n#include <cstdint>\nnamespace yaze {\n"
    for constant in ("kFirstPatternPc", "kPatternBankEnd"):
        (line,) = [
            s
            for s in _blob(PATTERNS).splitlines()
            if s.startswith("constexpr uint32_t " + constant + " = ")
        ]
        src += line + "\n"
    offsets = {}
    for name, (path, _, _) in SITES.items():
        start, end = _function(path, name)
        offsets[name] = (start, len(src))
        src += files[path][start : end + len(files[path]) - len(_blob(path))] + "\n"
    return src + "}\n", offsets


def _nodes(tree):
    yield tree
    for node in tree.get("inner", ()):
        yield from _nodes(node)


@lru_cache(maxsize=1)
def _index():
    source, offsets = _translation({k: _blob(k) for k in HEADERS})
    with tempfile.TemporaryDirectory(prefix="afs-slice-index-") as tmp:
        root = Path(tmp).resolve()
        (root / "selected.h").write_text(source)
        ast = json.loads(
            n._run(
                root,
                [
                    n.CLANG,
                    "-std=c++20",
                    "-x",
                    "c++",
                    "-fsyntax-only",
                    "-Xclang",
                    "-ast-dump=json",
                    "-Xclang",
                    "-ast-dump-filter=yaze",
                    "selected.h",
                ],
            ).stdout
        )
    sites = {}
    for fn in ast["inner"]:
        if fn["kind"] != "FunctionDecl":
            continue
        name = fn["name"]
        path, args, context = SITES[name]
        block = fn["inner"][-1]
        last = block["inner"][-1]
        require(
            block["kind"] == "CompoundStmt" and last["kind"] == "ReturnStmt",
            "unexpected final return",
        )
        expression = last["inner"][0]
        if name.startswith("Step"):
            (expression,) = [
                node for node in _nodes(expression) if node.get("opcode") == "+"
            ]
        span = expression["range"]
        left = span["begin"]["offset"]
        right = span["end"]["offset"] + span["end"]["tokLen"]
        start, offset = offsets[name]
        signature = source[offset : block["range"]["begin"]["offset"]]
        require(
            offset == fn["range"]["begin"]["offset"]
            and left >= offset
            and name not in sites,
            "unexpected AST span",
        )
        sites[name] = dict(
            name=name,
            path=path,
            parameter=list(args),
            context=context,
            signature=" ".join(signature.split()),
            start=start + left - offset,
            end=start + right - offset,
            expression=source[left:right],
        )
    require(set(sites) == set(SITES), "wrong utility catalog")
    return sites


def catalog(files, style):
    require(
        set(files) == set(HEADERS) and style == _blob(".clang-format"),
        "wrong utility inputs",
    )
    result = {}
    for name, site in _index().items():
        path = site["path"]
        clean, candidate = _blob(path), files[path]
        start = site["start"]
        end = site["end"] + len(candidate) - len(clean)
        require(
            end > start
            and candidate[:start] == clean[:start]
            and candidate[end:] == clean[site["end"] :],
            "non-expression change",
        )
        expression = candidate[start:end]
        validate_expression(expression, site["parameter"])
        result[name] = dict(
            site, expression=expression, end=end, parameter=list(site["parameter"])
        )
    return result


def _driver(exercise, probes):
    return (
        '#include <gtest/gtest.h>\n#include <array>\n#include <climits>\n#include <cstdio>\n#include "selected.h"\n'
        f"constexpr int kCase={int(exercise[1:])};\n"
        f"constexpr std::array<int64_t,{len(probes)}> kProbes={{{','.join(map(str, probes))}}};\n"
        + r"""
namespace {
using namespace yaze;

template<class Check>
void Report(const char* name, int group, int failures, Check check) {
  if(group==kCase) {
    for(int64_t p:kProbes) {
      if(!check(p)) {
        std::printf("AFS_PROBE %lld\n", static_cast<long long>(p));
        ++failures;
      }
    }
  }
  std::printf("AFS_CHECK %s %d\n", name, failures);
  EXPECT_EQ(0,failures);
}

template<class Step>
void Steps(const char* name, Step step, bool preserve) {
  auto check=[&](int delta){
    for(int count:{-2,0,1,2,7,64,255,INT_MAX}) {
      for(int cur:{INT_MIN,-1,0,1,5,63,254,INT_MAX-1,INT_MAX}) {
        if(kCase!=3 && (cur<0 || cur>254))continue;
        int64_t sum=int64_t(cur)+delta;
        int64_t expected=count>0?std::clamp<int64_t>(sum,0,count-1):(preserve?cur:0);
        if(step(cur,delta,count)!=expected)return false;
      }
    }
    return true;
  };
  int failures=0;
  for(int p=-256;p<=256;++p)failures+=!check(p);
  if(kCase==3)for(int i=0;i<=256;++i) {
    failures+=!check(INT_MIN+i);
    failures+=!check(INT_MAX-i);
  }
  Report(name,3,failures,check);
}
TEST(Utility,Frames) {
  Steps("StepFrameIndex",StepFrameIndex,true);
}
TEST(Utility,Pages) {
  Steps("StepScratchPageIndex",[](int cur,int delta,int count){
    return StepScratchPageIndex(cur,count,delta);
  },false);
}

template<class Overlap>
void Ranges(const char* name,Overlap overlap) {
  auto check=[&](int p){
    int minimum=kCase==4?0:1;
    for(int a=0;a<8;++a)for(int b=0;b<8;++b)
      for(int u=minimum;u<=8;++u)for(int v=minimum;v<=8;++v){
        int x=p+a,y=p+b;
        bool expected=std::max(x,y)<std::min(x+u,y+v);
        if(overlap(x,x+u,y,y+v)!=expected)return false;
      }
    return true;
  };
  int failures=0;
  for(int p:{0,1,15,257,0x7fff,0x10000,0x3fffff}) failures+=!check(p);
  Report(name,4,failures,check);
}
TEST(Utility,Blocks) {
  Ranges("HalfOpenRangesOverlap",HalfOpenRangesOverlap);
}
TEST(Utility,Graphics) {
  Ranges("Overlaps",Overlaps);
}

TEST(Utility,Pattern) {
  auto check=[](uint32_t p) {
    bool expected=p>=0x1b52 && (uint64_t(p)+2)<=0x8000 && p%2==0;
    return IsValidBank00PatternPc(p)==expected;
  };
  int failures=0;
  for(uint32_t p=0;p<=0x10000;++p)failures+=!check(p);
  if(kCase==5)for(uint32_t i=0;i<1024;++i)failures+=!check(UINT32_MAX-i);
  Report("IsValidBank00PatternPc",5,failures,check);
}
TEST(Utility,LoRom) {
  auto check=[](uint32_t p){
    bool expected=p<0x1000000 && (p/65536)%128 < 126 && p%65536>=32768;
    return IsValidLoRomAddress(p)==expected;
  };
  int failures=0;
  for(uint32_t bank=0;bank<256;++bank)for(uint32_t off:{0,0x7fff,0x8000,0x8001,0xffff}){
    uint32_t value=(bank<<16)|off;
    failures+=!check(value);
    if(kCase==5)for(uint32_t tag:{1,2,127,128,255})failures+=!check((tag<<24)|value);
  }
  Report("IsValidLoRomAddress",5,failures,check);
}
TEST(Utility,Destination) {
  auto check=[](int value) {
    for(int room:{0,0x34,0xff,0x100,0x140,0x1ff,0xfeab,0xffff}) {
      int base=(room/256)*256;
      int expected=(value>=base && value<base+256)?value-base:-1;
      if(EncodeHeaderDestinationRoom(room,value)!=expected)return false;
    }
    return true;
  };
  int failures=0;
  for(int p=-256;p<=65535;++p){
    failures+=!check(p);
    if(kCase==6){
      failures+=!check(65536+p);
      failures+=!check(INT_MAX-256-p);
    }
  }
  Report("EncodeHeaderDestinationRoom",6,failures,check);
}
TEST(Utility,Spritesets) {
  auto check=[](int p){
    return IsUnderworldSpriteset(p)==(p>=64 && p<144);
  };
  int failures=0;
  for(int p=-256;p<=(kCase==6?65535:143);++p) failures+=!check(p);
  if(kCase==6)failures+=!check(INT_MAX);
  Report("IsUnderworldSpriteset",6,failures,check);
}
}  // namespace
"""
    )


def _run_sandbox(root, wrap):
    exe = str(root / "verify")
    flags = ["-std=c++20", "-fsanitize=undefined", "-fsanitize-trap=undefined"]
    if wrap:
        flags.append("-fwrapv")
    build = n._run(
        root,
        [
            n.CLANG,
            *flags,
            "-isystem",
            str(n.GTEST),
            "verify.cc",
            "/usr/local/lib/libgtest_main.a",
            "/usr/local/lib/libgtest.a",
            "-o",
            exe,
        ],
        check=False,
    )
    if build.returncode:
        if "selected.h:" in build.stderr and "error:" in build.stderr:
            raise ValueError("invalid expression")
        build.check_returncode()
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
    return result


def verify(original, candidate, style, probes, exercise):
    """Run eight named checks on the exact extracted source definitions."""
    require(
        original == {path: _blob(path) for path in HEADERS}, "wrong reference files"
    )
    require(exercise in CASES, "invalid exercise")
    case = CASES[exercise]
    require(
        isinstance(probes, list)
        and len(probes) <= 256
        and all(
            type(p) is int and case["minimum"] <= p <= case["maximum"] for p in probes
        ),
        "invalid probes",
    )
    sites = catalog(candidate, style)
    # Only Y3's original signed additions need reproducible wrap semantics.
    # An eligible candidate must pass with strict arithmetic traps.
    unchanged = {
        k for k in case["fails"] if sites[k]["expression"] == _index()[k]["expression"]
    }
    wrap = exercise == "Y3" and bool(unchanged)
    with tempfile.TemporaryDirectory(prefix="afs-slice-test-") as tmp:
        root = Path(tmp).resolve()
        (root / ".clang-format").write_text(style)
        (root / "selected.h").write_text(_translation(candidate)[0])
        driver = n._run(
            root,
            [n.FORMAT, "--style=file", "--assume-filename=verify.cc"],
            text=_driver(exercise, probes),
        )
        (root / "verify.cc").write_text(driver.stdout)
        result = _run_sandbox(root, wrap)
    checks = re.findall(r"^AFS_CHECK (\w+) (\d+)$", result.stdout, re.M)
    names = sorted(sites)
    failed = sorted(key for key, count in checks if int(count))
    bad = {int(x) for x in re.findall(r"^AFS_PROBE (-?\d+)$", result.stdout, re.M)}
    require(
        sorted(k for k, _ in checks) == names
        and bad.issubset(probes)
        and result.returncode == int(bool(failed)),
        "incomplete sandboxed GoogleTest verification",
    )
    require(unchanged.issubset(failed), "undetected original failure")
    return dict(
        names=names,
        failed=failed,
        probes=sorted(bad),
        status="failed" if failed else "passed",
        returncode=result.returncode,
        hints={k: _HINTS[k] for k in failed},
    )
