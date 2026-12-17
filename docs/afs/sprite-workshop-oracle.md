# Sprite Workshop for Oracle and Christmas

Open **Sprite Editor → Sprite Workshop** to make detached indexed art. Choose
`oracle-oos168` in the current reference library to work from Oracle graphics.
Export a new asset folder; no ROM, sprite ID or graphics allocation is changed.

## 1. Shared tools and the current candidate

```sh
yaze_root="/Users/scawful/src/hobby/yaze-worktrees/christmas-zscream-compat-20261020"
christmas_root="/Users/scawful/Zelda/Projects/Community/Christmas-Hack"
workshop="$yaze_root/scripts/sprite_workshop/sprite-workshop"
references="$christmas_root/Working/Assets/SpriteReferences"
"$workshop" --help
```

The shared launcher works from any hack folder; relative inputs and outputs use
that folder. The Christmas `Tools/sprite-workshop` launcher calls the same code.
Python operations need Python 3 and Pillow; they do not need a build or GUI.

For an ordinary **user-owned** native session, this existing launcher opens the
read-only Christmas descriptor, with Oracle references available in its library:

```sh
"$christmas_root/Tools/open-sprite-workshop"
```

Its executable is
`$yaze_root/build/presets/mac-ai-sprite-workshop/bin/Debug/yaze.app/Contents/MacOS/yaze`.
This is an isolated development candidate, not an installed-app upgrade.
Use **Export new copy** for art. File Save/Ctrl+S does not export the draft.

## 2. Use a separate Oracle art project

Use the complete [Oracle art descriptor](/Users/scawful/Zelda/Projects/Community/Christmas-Hack/Working/Workshop/Oracle-Sprite-Workshop.yaze).
It leaves the shared Oracle descriptor and `Roms/oos168.sfc` unchanged. Its
reference ROM SHA-256 is `e75690add9200a8db00a44772b5aaf05c04284616ec8aaf9aa02919096ed14ac`,
matching the library snapshot; this is not a current built-ROM qualification.
[Input identity](/Users/scawful/Zelda/Projects/Community/Christmas-Hack/Notes/Verification/medallion-studies-20261020/input-identity.json)
records the original and separate descriptor hashes. Recommended user launch:

```sh
oracle_project="$christmas_root/Working/Workshop/Oracle-Sprite-Workshop.yaze"
"$christmas_root/Tools/open-sprite-workshop" --project "$oracle_project" --check
"$christmas_root/Tools/open-sprite-workshop" --project "$oracle_project"
```

`--check` validates without launching; the launcher gives each custom project
separate preferences. Equivalent direct candidate call with explicit preferences:

```sh
oracle_preferences="$christmas_root/Working/Yaze/oracle-user"
candidate="$yaze_root/build/presets/mac-ai-sprite-workshop/bin/Debug/yaze.app/Contents/MacOS/yaze"
YAZE_APP_DATA_DIR="$oracle_preferences/app-data" \
YAZE_USER_DOCUMENTS_DIR="$oracle_preferences/documents" \
"$candidate" --rom_file="$oracle_project" --editor=Sprite \
  --open_panels=sprite.workshop --startup_welcome=hide \
  --startup_dashboard=hide --asset_mode=lazy
```

The complete descriptor sets `write_policy=read_only`, **every canonical**
`save_` switch false and autosave off. Its `[files]` reference-library and
art-directory settings are independent of the shared Oracle project. Do not
replace it with a minimal settings excerpt: omitted save flags can default true.
Export new children under `Working/Assets/OracleSpriteDrafts`.

For Christmas, retain `Christmas-Hack.yaze` at `read_only`, every domain save
switch off, autosave off, and reference127's `uchg` protection. Do not remove
protection or enable a writer to export detached art.

## 3. Make a procedural draft

The [comparison sheet](/Users/scawful/Zelda/Projects/Community/Christmas-Hack/Working/Assets/SpriteDrafts/medallion-studies/comparison.png)
contains three original item-art studies, each with three timed 16×16 frames:

| Study | Editable asset | Procedural recipe |
|---|---|---|
| Christmas cracker | [asset.json](/Users/scawful/Zelda/Projects/Community/Christmas-Hack/Working/Assets/SpriteDrafts/medallion-studies/christmas-cracker/asset.json) | [recipe](/Users/scawful/Zelda/Projects/Community/Christmas-Hack/Working/Assets/SpriteRecipes/medallion-studies/christmas-cracker.recipe.json) |
| Jingle bell | [asset.json](/Users/scawful/Zelda/Projects/Community/Christmas-Hack/Working/Assets/SpriteDrafts/medallion-studies/jingle-bell/asset.json) | [recipe](/Users/scawful/Zelda/Projects/Community/Christmas-Hack/Working/Assets/SpriteRecipes/medallion-studies/jingle-bell.recipe.json) |
| Carol box | [asset.json](/Users/scawful/Zelda/Projects/Community/Christmas-Hack/Working/Assets/SpriteDrafts/medallion-studies/carol-box/asset.json) | [recipe](/Users/scawful/Zelda/Projects/Community/Christmas-Hack/Working/Assets/SpriteRecipes/medallion-studies/carol-box.recipe.json) |

The studies do not select a medallion slot or implement an item mechanic.
[Native art acceptance](/Users/scawful/Zelda/Projects/Community/Christmas-Hack/Notes/Verification/medallion-studies-20261020/native-acceptance.json)
passed: Oracle project/references, all three 48×16 studies, Carol playback start,
and a 288-byte cracker export matching pixels, palette, frames and metadata.
Normal Quit returned 0; owned processes, windows, rule and Space were removed.
Oracle game integration and item mechanics remain unrun.
To make a reproducible variation in a new output folder:

```sh
studies="$christmas_root/Working/Assets/SpriteDrafts/medallion-studies"
recipes="$christmas_root/Working/Assets/SpriteRecipes/medallion-studies"
oracle_drafts="$christmas_root/Working/Assets/OracleSpriteDrafts"
"$workshop" generate "$recipes/jingle-bell.recipe.json" \
  "$oracle_drafts/new-jingle-bell" --variant 3 --bpp 3 --max-tiles 12
```

Open the new folder's `asset.json` in the native panel. Edit pixels, palette
entries and frame rectangles; apply frame changes before previewing timing.
The recipe seed and `--variant` make declared variations reproducible. A recipe
does not execute arbitrary ASM or install a game item.

For independently moving 8×8 pieces, use the Cracker's existing particle recipe:

```sh
"$workshop" particles "$christmas_root/Working/Assets/SpriteRecipes/cracker-confetti-drift-v2.recipe.json" \
  "$oracle_drafts/new-particle-study"
```

The recipe supplies per-piece velocity, drag, gravity, terminal speed, flutter,
phase, period and two poses. Output adds `motion.json`, `motion.asm` and
`preview/asset.json`; open the latter with **Open asset → Play preview**.

## 4. Bring in PNG art without losing indices

For an already indexed PNG, native **Import indexed PNG** and this command keep
its indices. Select 3bpp or 4bpp before importing. Animated PNG and RGB input are
rejected by indexed import; frame timing remains explicit metadata.
The compile example expects an edited 48×16 atlas matching the jingle-bell frames.

```sh
"$workshop" compile ./edited-indexed.png "$oracle_drafts/new-indexed" \
  --bpp 3 --max-tiles 12 --frames "$studies/jingle-bell/asset.json"
```

For an RGB/AI concept, explicitly choose the palette and resize. This conversion
uses nearest RGB colors without dithering; opaque pixels cannot select index 0.

```sh
"$workshop" import-concept ./concept.png \
  "$references/oracle-oos168/palettes.json" "$oracle_drafts/new-concept" \
  --palette-row sprites_aux1:0:0 --size 16 16 --bpp 3 --max-tiles 4
```

Inspect the indexed PNG and contact sheet before continuing. The selected row is
a preview choice, not a recovered game palette assignment. These tools do not
call an image service, upload references or train a model.

## 5. Export and integrate deliberately

1. Export to a new directory and reopen `asset.json`; retain provenance and frames.
2. Check index 0 transparency. 3bpp has at most 8 palette entries and 24 bytes per
   8×8 tile; 4bpp has at most 16 entries and 32 bytes per tile.
3. Confirm the intended game's palette/CGRAM, sheet footprint and OAM layout.
   The bytes are row-major 8×8 planar data, not assigned OAM characters or VRAM.
4. Obtain the actual game slot and integration contract before ASM or ROM edits.
   Workshop frames do not implement sprite behavior or reserve resources.

Use the [native workflow](/Users/scawful/src/hobby/yaze-worktrees/christmas-zscream-compat-20261020/docs/public/usage/sprite-workshop.md),
[command guide](/Users/scawful/src/hobby/yaze-worktrees/christmas-zscream-compat-20261020/scripts/sprite_workshop/README.md)
and [architecture contract](/Users/scawful/src/hobby/yaze-worktrees/christmas-zscream-compat-20261020/docs/internal/architecture/sprite-workshop.md)
for format details and the current verification boundary.

## 6. Runtime graphics need game adapters

The [local Cracker demo](/Users/scawful/Zelda/Projects/Community/Christmas-Hack/Contributions/2026-10-20-christmas-cracker/README.md)
uses four 16×16 frames plus nine independent pieces with two 8×8 poses each:
16 + 18 = 34 4bpp tiles / 1,088 bytes. Each piece moves independently for 60 ticks;
the particle stage uses nine small OAM objects. The separate menu adapter remains
2bpp / 64 bytes.
These adapters choose VRAM characters, CGRAM and game hooks; a Workshop export
does not assign them. Palette 7 belongs to Link in this prototype; palette 5 was
checked against its fixture, not reserved globally. Reuse the indexed art and
conversion workflow for Oracle, then establish Oracle's own slot, palette/OAM
and behavior contract. The Christmas Ether replacement is not an Oracle ASM port.

Overworld 4bpp is a separate [compatibility scope](/Users/scawful/Zelda/Projects/Community/Christmas-Hack/Notes/4BPP_SUPPORT_AUDIT.md):
the source fix handles preview transparency, not 4bpp ROM persistence or a
full-row palette contract for opaque color 8. The [upstream branch review](/Users/scawful/Zelda/Projects/Community/Christmas-Hack/Notes/ZS4BPP_BRANCH_REVIEW.md) identifies Zarby’s existing raw-pointer and per-map palette paths; the [address proposal](/Users/scawful/Zelda/Projects/Community/Christmas-Hack/Notes/4BPP_ADDRESS_PROPOSAL.md) avoids duplicate flags where that loader is qualified.

Agent-run native work must use the
[isolated Space and teardown policy](/Users/scawful/src/hobby/yaze-worktrees/christmas-zscream-compat-20261020/docs/internal/testing/remote-native-testing.md).
Refresh shared coordination and `/tmp/oos-heavy.lock/owner` before authorized
C++/native work; use owner `Codex-Christmas-Support` and the reviewed helper linked
from [NEXT_AGENT.md](/Users/scawful/Zelda/Projects/Community/Christmas-Hack/Notes/NEXT_AGENT.md).
Preserve foreign locks/processes. Python art generation alone does not start a
build, launch an app, qualify a ROM writer or require a new testing program.
