---
name: yaze-imgui-ux
description: ImGui UI/UX rules and audit recipes for yaze editors. Use when building, reviewing, or refactoring a yaze editor panel, toolbar, popup, canvas, or settings page; when adding colors, empty states, disabled controls, keyboard shortcuts, toasts, confirmations, or save feedback; or when auditing an editor for UX debt. Pairs with yaze-editor-dev (editor internals) and personal-ui-ux (taste).
---

# yaze ImGui UX

Behavior rules for yaze panels. Structure rules (module layout, panel admission,
responsive toolbars) live in `docs/internal/architecture/editor-ui-module-pattern.md`;
the widget index is `src/app/gui/widgets/README.md`. Read both before adding a widget.
Paths below are relative to the yaze repo.

## Workflow

1. Read the panel's draw function and every key handler for its editor.
2. Run the recipes below on the editor's directory.
3. Fix violations in code you touch. Log the rest in the dated audit under
   `docs/internal/plans/` (latest: `editor-ux-audit-2026-10-31.md`).
4. Verify with a focused test or a screenshot of the running app. A local
   `mac-ai` build alone is weak evidence.

## Layout changes: mock first

A change to where panes, modes or navigation sit is a design choice, not a
fix. Before writing code:

1. List what the user does on the surface and which concepts the current
   layout mixes (for example: a placement library, the current selection,
   container properties, canvas tool modes).
2. Compare 2-3 editor references and the app's own existing patterns.
3. Show a mockup with your pick first and 1-3 alternatives, then verify ImGui can
   actually draw it (dock splits, saved `.ini`, minimum pane widths, UI scale,
   labeling docking presets) before building only the picked one.

Do not replace navigation with a row or wrapping strip of buttons, and do
not add a second navigation level (tabs that reveal a rail). Prefer one
level of the app's existing pane tabs, panels that follow the selection, or
an existing menu. Delete duplicate entry points instead of restyling them.

Do not force one panel template on every editor. Canvas-first editors keep
the canvas large: at most one side bar, overlays on the canvas (a minimap),
and rarely used catalogs reached through an action ("Insert item" opens a
picker) instead of a standing section. Property-heavy work (dungeon rooms)
can keep views open on both sides.

Change only what the user asked about. Keep panels they like as they are,
and keep ZScream's flows (field order, labels, shortcuts, dialog flow) where
users have muscle memory for them, such as entrance setup.

## Rules

### Look

1. Colors come from the theme: `gui::Get{Success,Warning,Error,Info}Color()`
   (`src/app/gui/core/ui_helpers.h`), `gui::GetTextSecondaryVec4()`,
   `ThemeManager::Get()`. Add no `ImVec4(` or `IM_COL32(` literals under
   `src/app/editor`.
2. Scope style pushes with `gui::StyleColorGuard` / `gui::StyleVarGuard`
   (`src/app/gui/core/style_guard.h`). The raw `ImGui::PushStyleColor` budget
   in `src/app/editor` is 0.
3. Empty panels say what is missing and offer the fix: `gui::DrawEmptyState`
   with `EmptyNoRom`, `EmptyNoSelection`, `EmptySelectInCanvas`,
   `EmptyNoProject`, `EmptyLoading` (`src/app/gui/widgets/empty_state.h`).

### Feedback

4. A disabled control says why. After `ImGui::EndDisabled()`, check
   `ImGui::IsItemHovered(ImGuiHoveredFlags_AllowWhenDisabled)` and set a
   tooltip with the missing precondition. Remove a control that can never be
   enabled instead of greying it out.
5. Destructive actions (Delete, Clear, Reset All, Remove) confirm or undo.
   Use `gui::ConfirmationDialog(id, title, message, confirm, cancel)` after
   `ImGui::OpenPopup(id)`, or a `PopupManager` popup
   (`src/app/editor/shell/feedback/popup_manager.h`).
6. Every user action reports its outcome: `ToastManager::Show(message, type,
   ttl, action_label, on_action)` (`src/app/editor/shell/feedback/toast_manager.h`)
   or an inline status line. Never only `LOG_*`. Never `.IgnoreError()` on a
   status the user caused.
7. Save scope is visible: name what a save writes (ROM, project, settings,
   sidecar) and what is pending. A control that writes data ZScream cannot
   read says so at the control, before the write.
8. Do not ask the same question on every open. Remember the answer per ROM or
   project, announce the remembered choice with a toast that offers "Change…",
   and never let a skipped dialog modify data. Example: the ROM load-options
   flow in `src/app/editor/editor_manager_project_io.cc`.

### Input

9. Editor keys fire only for that editor: gate on
   `ImGui::IsWindowFocused(ImGuiFocusedFlags_RootAndChildWindows)` or canvas
   hover, skip when `ImGui::GetIO().WantTextInput`, and check modifiers so
   Ctrl+Z is not also Z. A key handled in two places fires twice.
10. Do not rebind global keys inside a panel (Ctrl+S, Ctrl+O, Ctrl+Z, Ctrl+Y,
    Ctrl+B, Ctrl+R, Ctrl+Tab, F1; the full list is in
    `src/app/editor/system/commands/shortcut_configurator.cc`). Show shortcut
    text with `ShortcutLabelForAction` (`src/app/editor/menu/menu_shortcut_labels.h`).
11. Popups copy model state into edit buffers only under
    `ImGui::IsWindowAppearing()` and write back on OK. Seeding every frame
    discards typing.
12. Lists that can exceed a few hundred rows use `ImGuiListClipper`.

### Reach

13. Register editor commands for the command palette with
    `ContentRegistry::WorkflowActions::Register(ActionDef{...})`
    (`src/app/editor/registry/content_registry.h`); `enabled` matches the
    button's disabled state.
14. New user-facing strings go through `tr()` (`src/util/i18n/translator.h`).

## Recipes

Replace `DIR` with the editor directory, for example `src/app/editor/music`.

```bash
scripts/agents/imgui-literal-audit.sh          # color budget; counts must not rise
scripts/dev/editor-guardrails.sh               # module layout rules
rg -n 'ImVec4\(|IM_COL32\(' DIR                # literals to migrate
rg -n 'BeginDisabled' DIR; rg -c 'AllowWhenDisabled' DIR       # rule 4
rg -ni 'Button\(.*(delete|clear|reset|remove)' DIR             # rule 5
rg -n 'ConfirmationDialog|OpenPopup' DIR                       # rule 5
rg -n '\.IgnoreError\(\)|LOG_ERROR' DIR                        # rule 6
rg -n 'IsKeyPressed|IsKeyChordPressed|Shortcut\(' DIR          # rules 9-10
rg -n 'IsWindowFocused|IsWindowHovered|WantTextInput' DIR      # rule 9
rg -n 'BeginPopup(Modal)?\(' DIR; rg -n 'IsWindowAppearing' DIR # rule 11
```

## Related

- `yaze-editor-dev`: editor lifecycle, undo commands, `EditorDependencies`.
- `personal-ui-ux`: content-first layout and copy preferences.
