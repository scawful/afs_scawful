# Local development context

Use the existing AFS runtime to answer a specific implementation question. The following commands run from the afs-scawful root.

```sh
python3 scripts/local_context.py scawfulbot 'How are Markdown tasks extracted?'
python3 scripts/local_context.py halext-org 'Where can an owner revoke a task share?'
python3 scripts/local_context.py --local-qwen afs-scawful 'How is the model registry synchronized?'
python3 scripts/local_context.py --check
python3 scripts/storage_review.py
```

The first three commands print a short packet. The check prints only the expected files and their ranks for six local questions. It includes two narrowly scoped hobby examples. These are regression examples used in tuning. They do not establish general retrieval accuracy or a reduction in development time. To check another workspace, pass `--workspace` with its src directory.

## Ownership

| Component | Owns | Kept separate |
|---|---|---|
| AFS | Search, packet formatting, sensitivity filters, optional CPU reranking | Personal profiles and model registries |
| afs-scawful | Project selection, local regression cases, storage review and personal routing | Service credentials and task records |
| scawfulbot | Model release metadata, integrity checks and app code | Private training examples and weights |
| halext-org | Shared task permissions and service routes | Live databases and operations |

Each repo has a small `docs/local-context.json` selection. AFS reads current working copies of tracked files. A document can provide prior decisions when relevant. A packet never imports personal conversations or makes a hosted request on its own. Keep the output on your machines. Review specific excerpts and authorize their destination separately if a hosted agent needs them. For a source-only search use `afs context packet --source src/afs_scawful 'question'`.

## Storage routine

Run `python3 scripts/storage_review.py --apfs` before training, converting a model or staging a large download. The report shows the gap to 150 GiB free. Use `--target-gib 200` for a bigger reserve, `--include-scratch` for the slower Oracle scan, or `--json` to compare snapshots. The target is informational. This command never moves or deletes files.

The first column counts allocated blocks, skipping symlinks and counting hard links once. On macOS, the private column measures blocks that APFS attributes exclusively to each file. Identical clones may both have zero private bytes. Compressed files and unavailable measurements go in the unknown column. Snapshots, other references and concurrent writes can affect how much space actually comes back. Check free space again after cleanup. A partial file may still be in use.

Keep active weights on fast storage. For archived runs, record their paths, revision, config, license and SHA-256. Keep complete copies on separate volumes. Validate the drive identity, hash the readback and restore a sample before releasing a local copy. Check active registrations, symlinks, process use, pending reviews and owner holds. Never infer disposal permission from the report. Keep authentication data, personal histories and live databases out of routine transfers.

## Local routing and worktrees

For ordinary questions the wrapper searches tracked files first. If the best result covers fewer than two thirds of the query terms and there are multiple candidates, it tries offline CPU Qwen embedding and reranking. If the models are unavailable, automatic mode retains file results. Use `--files-only` for predictable latency or `--local-qwen` to require the models. The six regression cases keep their original scopes and use file search by default.

From a project root, use `--checkout "$PWD"` to read a linked worktree of the selected repository. A repeated `--source` overrides the profile. Oracle uses `Docs/local-context.json` and Yaze uses `docs/local-context.json`. Older checkouts without a profile use the wrapper's project defaults.

```sh
ctx="$HOME/src/lab/afs-scawful/scripts/local_context.py"
python3 "$ctx" --checkout "$PWD" oracle-of-secrets 'Which job materializes the local CI workspace?'
python3 "$ctx" --plan lookup yaze 'Where is the project copied for a UI snapshot?'
```

Plans contain file and line references without excerpts. Choose `lookup` for this Mac, `large-review` to consider MM, or `public-ci` for public cloud work. No plan dispatches a job. Verify the model and get explicit approval for each MM GPU job. Review public scope and obtain dispatch approval before any cloud handoff. Keep ROMs, project bundles, private notes and training data local.

## Recording and locating artifacts

```sh
afs="$HOME/src/runtime/afs/scripts/afs"
"$HOME/src/runtime/afs/.venv/bin/python" "$HOME/src/lab/afs-scawful/scripts/storage_inventory.py" --mm
"$afs" storage catalog --project oracle-of-secrets --kind snapshot
"$afs" storage catalog --kind archive --json
"$afs" storage snapshot "$source" "$new_destination" --project yaze --owner "$agent" --require-clone
"$afs" storage record "$run" --kind run --project afs --owner "$agent" --uses "$source" --hold "Awaiting review"
```

Omit `--mm` for a Mac-only refresh. Add `--dry-run` to preview counts. The private SQLite catalog at `~/.local/state/afs/artifacts.sqlite3` retains the latest observation per path and origin. Check timestamps, local presence, owner holds and recorded dependencies. Missing observations can be stale. The scanner reads earlier dual-drive verification receipts and MM download status without rehashing remote bytes. It never infers permission to remove an artifact. Refresh after a download or move.

Use snapshots only for approved stable inputs. Choose a fresh path outside the source, exclude exact names with repeated `--exclude` and keep the successful receipt. Links and special files are rejected. Without `--require-clone`, unavailable cloning permits a full copy. Failed copies may leave an incomplete destination. Independent APFS clones share physical storage and do not protect against drive failure. Keep the native Oracle and Yaze workflows for project, cartridge and save handling.
