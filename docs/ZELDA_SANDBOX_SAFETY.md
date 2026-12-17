# Zelda worktree file helpers and exit safety

`WorktreeManager.file_path` now owns file-path checks for `apply_patch` and
`get_file`. The orchestrator's `read_sandbox_file` uses that same guarded reader.
Supported paths are relative, episode-local regular files. The helpers refuse
absolute/drive paths, traversal/alias components, Git metadata, symlinks,
hard-linked files, directory targets, and backup links. Unknown write episodes
fail. A missing file still returns `None` from the reader.

The manager registry/configuration is trusted host state. Give each worker its
own manager or enforce caller-to-episode authorization in the trusted host.
These guards do not authorize an agent to choose another registered episode ID.
Resolved-path checks are not an OS sandbox. Concurrent ancestor replacement and
filesystem races remain possible; no malicious-same-user containment is claimed.
Assembler includes, subprocess execution, arbitrary model code, and native
emulator sockets need their own enforcement boundary.

Legacy `cleanup_sandbox` now refuses disposal and returns `False`.
`cleanup_stale` returns zero. Neither runs Git, force-deletes a branch, removes a
directory, or forgets the registry after an error. This intentionally changes
automatic cleanup behavior: age and an error result never grant discard rights.
The tool/CLI caller receives failure rather than a false cleanup-success receipt.

Use the existing core AFS `worktrees report --all` surface for review planning.
Its enhanced mission-backed exit contract is documented in core
`docs/WORKTREE_EXITS.md`. Retain artifacts outside a disposable checkout and bind
checks to exact target/head commits. Review adoption and cleanup separately.
This patch adds no merge/delete command or new lifecycle store.

Focused validation:

```sh
python -m pytest -q tests/test_zelda_sandbox_paths.py
```

Tests create only synthetic temporary files and never read user-private data.
