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
