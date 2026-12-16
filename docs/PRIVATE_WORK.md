# A short private job on a machine you control

Use this when the laptop is busy and one other computer needs a few named files. The tool runs offline. It makes a **plaintext ZIP**, so keep it outside synced folders and shared directories. Use a private connection to an account you control. The target is a label checked on restore. It cannot establish who owns a machine, limit who can read a ZIP, or enforce cloud policy.

## Decide what the worker needs

For a code review, send selected source, a question and a small expected result. For a visual regression, include the intended image, the actual image and one note explaining what changed. Keep originals and the restore checksum on the source machine.

- One list entry names one ordinary file relative to the project root. Use forward slashes. No folder recursion, glob expansion, nested archives, hidden paths, linked files or build directories.
- A packet holds at most 10,000 files, 128 MiB per file and 1 GiB total. For a larger source checkout, use its normal private repository and send only the extra inputs separately. Match the source revision before comparing results.
- Review the actual contents. Filename and text checks catch a few common accidental inclusions. A renamed binary or sensitive material in an image can pass. Keep credentials, unrelated conversations, production data and employer material out.
- For authorized game data, add `--include-game-data` to **both** preparation commands. Keep use on an owner-controlled machine. Avoid public repositories, public buckets, model requests and unrelated training datasets.

## Rehearse on a small selection

Run from the repository with Python 3.11 or later. Use a private local working directory with space for the ZIP. Each run below uses a new directory.

~~~sh
tool="$PWD/scripts/private_workspace.py"
job=$(mktemp -d "$HOME/afs-work.XXXXXXXX")
python3 "$tool" plan --root "$PWD" --target mm --hours 2 README.md > "$job/plan.json"
cat "$job/plan.json"
~~~

Check the target, hours, number of files, relative paths, sizes and hashes. If satisfied, use the printed review value. This prevents a changed file, target, lease length or estimate from slipping into a previously reviewed selection.

~~~sh
review=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["review"])' "$job/plan.json")
python3 "$tool" pack --root "$PWD" --target mm --hours 2 README.md \
  --review "$review" --out "$job/work.zip" > "$job/receipt.json"
cat "$job/receipt.json"
~~~

The first digest identifies the **selection**. The second identifies the **actual ZIP**. Keep the second on the source machine and check it at the receiver. For many names, replace `README.md` in both calls with `--list path/to/selected-files.txt`.

## Verify and restore

Transfer only the ZIP and, if needed, a separately checked copy of the Python script. Put both in a private directory outside all web roots. In the example, `tool` is the path to the tool on the worker and `sha` is the ZIP digest read from the source machine.

~~~sh
python3 "$tool" verify work.zip --target mm --sha256 "$sha"
python3 "$tool" restore work.zip --target mm --sha256 "$sha" --to work
~~~

PowerShell uses the same arguments with `python` in place of `python3`. Restore scans the archive before creating a new folder. A folder that already exists is never merged or overwritten. An interrupted write can leave a partial directory. Use a fresh destination after checking the cause. Files are data. Review them before building or running code.

## Bring the work back

~~~sh
python3 "$tool" compare work.zip --target mm --sha256 "$sha" --workspace work
~~~

Review changed, added and missing files. Check any unreviewed entries on the worker. The tool skips hidden directories, links and unrecognized paths and never reads new file contents during comparison. Repeat the plan and pack steps with the workspace as the root and `--target mac` for the selected outputs. Restore to a new folder on the Mac and compare the intended result before changing any originals.

The clock starts at packing. After 1–72 hours the helper refuses another restore, while verify and compare remain available. **Expiry leaves the files and machine in place.** Confirm the returned work first. Then clean up only your job folder and ZIP, check for generated caches or backups, end any billable resources, and confirm the outcome at the provider.

## Estimate a paid run before booking it

For a private VM, choose `--target private-vm` and supply the current hourly estimate, any extra costs and the maximum you are prepared to spend. The following figures illustrate the arithmetic and are not provider prices.

~~~sh
python3 "$tool" plan --root "$PWD" --target private-vm --hours 3 \
  --hourly-usd 0.75 --extra-usd 0.50 --limit-usd 3 README.md
~~~

That plan estimates **$2.75**. Lowering the limit to $2.74 blocks the plan. Storage, network transfer, minimum charges, models and forgotten resources can change the final cost. The local estimate neither creates a VM nor controls provider billing.
