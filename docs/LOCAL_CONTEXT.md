# Local development context

Use the existing AFS runtime to answer a specific implementation question. The following commands run from the afs-scawful root.

For a reproducible bug with a failing test, [ask Gemma 12B for a patch and have AFS verify it](LOCAL_PATCH.md).

```sh
python3 scripts/local_context.py scawfulbot 'How are Markdown tasks extracted?'
python3 scripts/local_context.py halext-org 'Where can an owner revoke a task share?'
python3 scripts/local_context.py --local-qwen afs-scawful 'How is the model registry synchronized?'
python3 scripts/local_context.py --files-only --plan lookup relay 'How does MacModels discover the Ollama catalog?'
python3 scripts/local_context.py --check
python3 scripts/storage_review.py
```

The first three commands print a short packet. The check prints only the expected files and their ranks for the configured project questions. The original Oracle and Yaze examples use narrower scopes. These are regression examples used in tuning. They do not establish general retrieval accuracy or a reduction in development time. To check another workspace, pass `--workspace` with its src directory.

## Ask a local model on ORACLE

Start with the question as asked. Narrow the source only after recording a miss.

```sh
python3 scripts/local_context.py --ask-local gemma3:4b relay 'Which API lists local Ollama models?'
python3 scripts/local_context.py --ask-local gemma3:4b --source Scripts/Agents/gameplay_cartridge.py oracle-of-secrets 'What error is raised if the pinned SHA is not a recorded verified playable cartridge?'
```

`--ask-local` takes an explicit installed Ollama tag. It uses file retrieval by default and sends a single project packet of up to 4,000 characters and your question to `127.0.0.1:11434`. It checks the local GGUF catalog digest before and after generation, ignores proxies, refuses redirects and has no other provider or download path. An installed model may load on this Mac. Keep private inputs on their authorized hosts. Model output is data and has no tools. The command never executes it.

Exit 0 with `status=cited` means every supplied quote maps to one packet line and matches the cited file on disk by SHA-256. The JSON includes the checkout, current Git HEAD, model digest and time spent after retrieval. Working files can differ from HEAD. **Read the cited lines and the caller before relying on the answer.** A real quote can support only part of a claim or refer to a different branch. `requires_review` stays true. The command withholds the answer and exits nonzero on missing evidence, ambiguous or invented quotes, changed source, a partial response or an unavailable model. An empty search skips inference.

For a read-only worker without networking, use `--files-only --plan lookup` for references or omit `--plan lookup` for excerpts. A current AFS runtime can search in memory when cache writes are denied. A host coordinator with loopback access can run the same question and return the citation for independent review. Keep the roles and the first unsuccessful attempt in the handoff.

## Ownership

| Component | Owns | Kept separate |
|---|---|---|
| AFS | Search, packet formatting, sensitivity filters, optional CPU reranking | Personal profiles and model registries |
| afs-scawful | Project selection, local regression cases, storage review and personal routing | Service credentials and task records |
| scawfulbot | Model release metadata, integrity checks and app code | Private training examples and weights |
| halext-org | Shared task permissions and service routes | Live databases and operations |

A repository can supply `docs/local-context.json` or `Docs/local-context.json`. Relay defaults to its Swift sources and scripts, Barista to modules, components and its verifier, YAMS to workstation sources, and Emacs to the modules in the config repository. AFS reads current working copies of tracked files. A document can provide prior decisions when relevant. A packet never imports personal conversations or makes a hosted request on its own. Keep the output on your machines. Review specific excerpts and authorize their destination separately if a hosted agent needs them. For a source-only search use `afs context packet --source src/afs_scawful 'question'`.

## Storage routine

Run `python3 scripts/storage_review.py --apfs` before training, converting a model or staging a large download. The report shows the gap to 150 GiB free. Use `--target-gib 200` for a bigger reserve, `--include-scratch` for the slower Oracle scan, or `--json` to compare snapshots. The target is informational. This command never moves or deletes files.

The first column counts allocated blocks, skipping symlinks and counting hard links once. On macOS, the private column measures blocks that APFS attributes exclusively to each file. Identical clones may both have zero private bytes. Compressed files and unavailable measurements go in the unknown column. Snapshots, other references and concurrent writes can affect how much space actually comes back. Check free space again after cleanup. A partial file may still be in use.

Keep active weights on fast storage. For archived runs, record their paths, revision, config, license and SHA-256. Keep complete copies on separate volumes. Validate the drive identity, hash the readback and restore a sample before releasing a local copy. Check active registrations, symlinks, process use, pending reviews and owner holds. Never infer disposal permission from the report. Keep authentication data, personal histories and live databases out of routine transfers.

## Local routing and worktrees

For ordinary questions the wrapper searches tracked files first. If the best result covers fewer than two thirds of the query terms and there are multiple candidates, it tries offline CPU Qwen embedding and reranking. If the models are unavailable, automatic mode retains file results. Use `--files-only` for predictable latency or `--local-qwen` to require the models. Regression cases use file search by default.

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

## Incremental indexing and maintenance

The local wrapper passes `--incremental` for the primary project profiles. It reads tracked, permitted source bytes again for each question, including working-copy edits. It chunks and reindexes only changed files, removes deleted and newly excluded sources, then reruns local search. Private SQLite files under `~/.local/state/afs/packets` contain source excerpts. Keep them off shared storage and out of commits. Ad hoc scopes, linked worktrees and regression examples use disposable indexes. For a disposable lookup anywhere use `afs context packet` without `--incremental`.

```sh
py="$HOME/src/runtime/afs/.venv/bin/python"
maint="$HOME/src/lab/afs-scawful/scripts/local_maintenance.py"
"$py" "$maint" --preflight 20
"$py" "$maint"
"$py" "$maint" --mm
"$py" "$maint" --mm --full
```

Use the first command before a large job, replacing 20 with estimated additional GiB. It compares current free space with the existing 150 GiB reserve and shows the dates of prior checks. The second warms the profiles, refreshes the catalog and compares same-size model and archive candidates of at least 64 MiB by SHA-256. It skips symlinks and counts each inode once. The private-byte figures help distinguish APFS clones from independent disk allocations. Equal bytes can serve different owners. No report authorizes removal.

The weekly Mac maintenance job runs the third command. It checks volume serials, file presence and lengths on both MM drives and rotates one full readback through the validated archive receipts each week. The last command hashes all receipt payloads on both drives. Results go to `~/.local/state/afs/maintenance/{local,mm,full}.json`. Check the errors field and observation time. A readback verifies bytes. An actual restore still requires extracting and checking the required files. A missing Mac-attached LaCie defers its separate history backup.

## MM chat

Open **Agents → Local → Presets → Chat with MM** on the Mac. The paired phone reaches the same page over Tailscale. The Mac uses a loopback SSH forward. The backend accepts only the Mac tunnel and the configured phone peer. Keep the LM Studio API bound to MM loopback and separate from the legacy Halext forward. No cloud fallback, external assets, plugin calls or remote shell controls are available in the page.

The profile list in `config/local_inference.json` supplies the display name, task label, LM Studio model key, context length, temperature and instruction. `python scripts/local_inference.py --presets` writes additive native presets and refuses conflicting local edits. Verify the matching model keys in LM Studio before launch. The server expects its deployment root to contain `scripts/local_inference.py`, `scripts/mm_chat.html` and `config/local_inference.json`. Deployment addresses and rollback copies stay on the machines.

Sending a message runs the chosen model. Opening the page and choosing a profile only read availability. The gateway serializes requests, switches its own model instances and leaves unrelated sessions alone. Its models expire after five idle minutes. Chats and drafts are in tab memory. Refreshing clears them. The selected Barista palette persists locally. LM Studio may retain its own local API history. Use the appearance button for the seven palettes, the model pill for selection, and the code button for a fenced block. Use Shift-Enter for a new line on desktop and Command-Shift-O for a new chat.

### Relay image previews

Relay uses the same private gateway through the Mac SSH tunnel. Install Pillow in the gateway interpreter to decode and validate JPEGs. The health response lists vision support when both the profile and the installed LM Studio model support it. Relay offers Gemma 4 12B, Devstral Small 2 and Muse Glimmer 30B where available.

The loopback-only `POST /vision` handler requires `X-AFS-Chat: 1`, `X-Relay-Vision: 1`, JSON and no Origin header. The fields are `model`, `question` and a base64 `jpeg`. The request is limited to 3 MB, the question to 4,000 characters and the decoded JPEG to 1,536 pixels on the longest edge. Relay redraws the selected area at up to 1,280 pixels. The phone and browser page use text chat only. The gateway shares the existing lock and model expiry across both endpoints. Keep the tunnel private. The extra headers alone do not authenticate a local process.

### Relay tool messages

Relay reads native function support from the LM Studio catalog through the profile health response. Its loopback-only **POST /tool-chat** endpoint forwards function definitions and paired results to LM Studio. It requires the existing **X-AFS-Chat** header plus **X-Relay-Tools: 1**, and accepts requests without a browser Origin. MM streams no tool execution or file access to Relay. Relay executes the built-in read-only functions on the Mac and sends the selected model their results. The phone page uses the text-only **POST /chat** endpoint.
