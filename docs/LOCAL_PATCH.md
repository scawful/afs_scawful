# Verify a Gemma patch with AFS

Use this for one small Python bug with a known failing assertion. An owner chooses the file and writes the regression. Gemma 12B on Medical-Mechanica proposes one edit. AFS on the Mac runs the original and the proposed code in separate temporary directories. A successful job leaves a reviewed diff and a test receipt. The project owner decides whether to land it.

## 1. Prepare the project and claim a job

Use a shell at the Git root of a project with its own `.context`, a trusted `.venv/bin/python` with pytest, and the Mac AFS runtime. Scawfulbot at `~/src/lab/scawfulbot` inherits the lab context when its own is absent. Oracle at `~/src/hobby/oracle-of-secrets` can use its registered link to `~/.context/projects/oracle-of-secrets` and uses the afs-scawful pytest environment. The verifier uses `/usr/bin/sandbox-exec` and supports the Homebrew Python installation on ORACLE. Confirm ownership before creating the job. Use these settings in the current shell to load the personal extension.

```sh
export AFS_EXTENSION_DIRS="$HOME/src/lab/afs-scawful"
export AFS_ENABLED_EXTENSIONS=afs_scawful
afs local-patch --help
```

The example below uses the original `afs-scawful` local answer parser. For another task, change the prompt, file, ranges, dependencies and test names together. Set `REGRESSION` to a trusted standalone pytest file outside the checkout. Write the assertions before dispatch. It will run as `tests/test_patch_regression.py`.

```sh
JOB=$(afs jobs create 'Validate the local answer field set' --path "$PWD" \
  --created-by "$USER" --scope scripts/local_answer.py \
  --prompt 'In ask(), reject extra or missing fields as invalid_response before testing for an empty answer. Keep valid answers and citations working. Use the existing FORMAT schema.' \
  --expected-output 'One proposed edit for independent review.')
afs jobs claim "$JOB" --agent gemma12-medical-mechanica \
  --lease-seconds 5400 --path "$PWD" --json
RUN="$HOME/.local/state/afs/local-patches/$JOB"
```

## 2. Reproduce the failure offline

Use tracked Python files that match HEAD. Include only the dependencies needed to import the code and run the tests. Native test modules can be nested inside a `tests` or `Tests` directory and may contain unittest classes. Line ranges are one-based and inclusive. The editable range is at most 20 LF-terminated lines. Prefer one unique editable line. Include surrounding code as read-only context and explain that adjacent statements remain in the file.

```sh
afs local-patch --project "$PWD" --job "$JOB" prepare \
  --lines 139:141 --context 13:21 --context 99:109 --context 142:152 \
  --test tests/test_local_context.py --include scripts/local_context.py \
  --include tests/conftest.py --regression "${REGRESSION:?Set REGRESSION first}" \
  --fails test_reject_unexpected_keys --fails test_validate_before_abstaining
cat "$RUN/prompt.txt"
```

Only the named regression assertions may fail. Inspect the exact prompt for sensitive data and scope. The prompt contains the task, file name, selected lines and response format. The verifier keeps tests and results on the Mac. Save the returned `packet_sha256` as `PACKET` after review.

## 3. Choose a single request or a bounded loop

This is the only GPU step. Confirm MM availability and authorization. The SSH alias `medical-mechanica` must already work with a known host key. The private gateway from `scripts/local_inference.py` must serve `POST /patch` on MM loopback port 18766. It accepts one Gemma request with the AFS chat and patch headers, refuses browser origins and uses a strict JSON response format. The client checks the 400 W ceiling, temperature, memory and competing profiles. It checks the loaded LM Studio instance against `gemma-4-12b-it-qat` on port 18767. That identifies the serving model by key only.

### Single request

```sh
afs lease run --owner "$USER" --task "$JOB" --wait 20 mm-gpu -- \
  "$HOME/src/runtime/afs/scripts/afs" local-patch --project "$PWD" --job "$JOB" propose \
  --packet-sha256 "${PACKET:?Review the prepared prompt first}" --confirm-mm-gpu
cat "$RUN/proposal.diff"
shasum -a 256 "$RUN/proposal.diff"
```

Gemma supplies a unique matching line and up to six replacement lines. AFS constructs the diff. Read the code before execution, including possible side effects. Compare its digest with `patch_sha256` and set `DIFF` to the reviewed value. Never pipe a model reply into a shell. Each job allows one dispatch attempt. This command stops after a single request.

### Automatic feedback and retries

Use this route only for a trusted, small Python task where the owner authorizes sandboxed pytest before final diff review. Start from the reviewed packet in step 2. Use a fresh job if you already ran `propose`. The loop acquires and releases the Mac `mm-gpu` lease itself on every request. Other machines and programs can still use the GPU, so coordinate with the other owners.

```sh
afs local-patch --project "$PWD" --job "$JOB" loop \
  --packet-sha256 "${PACKET:?Review the prepared prompt first}" \
  --max-attempts 3 --confirm-mm-gpu --allow-sandbox-checks
```

The budget includes the first dispatch. Three is the default and the supported range is one to four. The loop has no hosted fallback. It screens the source change for syntax, scope, new calls, unsafe statements and repeated or duplicated edits. It then runs the same original and candidate checks as step 4. This filter is a precaution for small reviewed tasks. Use the single-request route for sensitive projects, untrusted repositories or operations needing manual approval before execution.

For a rejected edit, AFS records the reason, closes that attempt as failed, releases the claim and creates a new job. It checks the original Git revision, input digests, test selection and expected failures before dispatch. Feedback includes a fixed diagnostic or counts of remaining and new failures, plus a bounded copy of the prior replacement. The loop withholds the private tests, their names, assertions and console output.

| Outcome | Next action |
|---|---|
| Exit 0, `needs_review` | Read the exact diff at `patch`. Use the **returned** `job`, `packet_sha256` and reviewed `patch_sha256` for `JOB`, `PACKET` and `DIFF` in step 4. A passing screen leaves the job running. |
| Exit 2, `exhausted` | Review `feedback.json` under each attempt. Keep the failure on the scorecard. |
| Exit 1, stopped | Check the lease, job and evidence before any new request. A transport error, model mismatch, stale input or broken verifier stops automatic retry. Never resend an uncertain submission. |

The first job’s `loop.json` records the ordered `jobs` array after a completed loop. Each retry has a `parent.json` record. `screened.json` documents a provisional pass. Only a separate verification with the reviewed digest and `--close` can publish the final verified proposal. No stage lands the code.

## 4. Verify and record the decision

```sh
afs local-patch --project "$PWD" --job "$JOB" verify \
  --packet-sha256 "$PACKET" --reviewed-sha256 "${DIFF:?Review the diff first}" --close
afs jobs review "$JOB" --path "$PWD" --json
```

AFS reproduces the original failures again, applies the reviewed diff to a temporary file with Git and checks the resulting bytes. The execution broker runs pytest with networking and source writes denied. Both runs must collect the same test IDs with no errors or skips. Every candidate test must pass. This checks the selected behavior only. The sandbox is an additional precaution for reviewed code.

Omit `--close` for an offline rehearsal while the claim is active. With `--close`, success records `verified_proposal` and `applied=false` in the job and releases its claim. Inspect the receipt's `verification` directory under `$RUN` for `reproduced.json`, `candidate.json` and `verified.json`. Keep artifacts on the owner machine. Before landing, check the source again and include the regression in the project's own tests.

If a step stops, keep the evidence. For a failed dispatch, record the reason with `afs jobs move "$JOB" failed --path "$PWD" --result "$REASON"`. Check the work claim separately. A changed commit, input, job or expired claim requires a fresh review. Use a new job for another attempt. Never remove the dispatch marker to resend a request.

## 5. Keep an engineering scorecard

Keep a private JSON array outside the checkout. Give each assignment a stable ID, its absolute project root and every dispatched AFS job ID in chronological order. Use the complete ordered list from `loop.json` for an automatic run. Include failed attempts. Record a review hold when a passing proposal needs revision. For example, a later check may reveal a regression in a case outside the original suite.

```json
[
  {
    "id": "A1",
    "project": "/absolute/path/to/project",
    "jobs": ["first-job-id", "revision-job-id"],
    "holds": {"first-job-id": "The diff added an unreachable return."}
  }
]
```

```sh
afs local-patch scorecard --cohort "$COHORT"
```

This command reads recorded evidence offline. Keep each original test selection, regression file, source and Git revision fixed across attempts. A retry requires a failed job or a documented review hold. Record additional probes separately and retain their findings in the holds. The operator supplies the assignment list and review notes. AFS checks the listed jobs, dispatches, reviewed diff hashes, successful receipts and test identities. It rejects duplicate attempts and inconsistent groups. Save reports with private permissions.

Compare `verified_first` with `first_without_hold` and `latest_without_hold`. The test count covers the latest successful candidates once per assignment. Request times include SSH and inference, excluding preflight, operator review and pytest. Missing timings stay unknown. Before adopting a proposal, recheck the live files and inspect lint changes and behavioral edge cases. A passing score never applies the proposal.

## 6. Ask Gemma to locate a defect

Use discovery for a behavioral report that spans multiple Python functions. Keep the preceding one-line workflow for a known edit location. In discovery one AFS job covers the entire exchange, with an immutable folder for each model turn. AFS holds the job claim through review. The GPU lease lasts only for a single inference request.

### Author the case

Choose a clean, tracked implementation scope of 3–20 Python files, including plausible alternatives. Review the **entire** scope for sensitive material. Any function body in these files can reach MM. The Mac builds a sorted index of top-level functions and class methods. The model can search for literal strings in this index and its function bodies, and read up to four sections per request. Sections contain at most 60 lines and use session-wide line numbers. Only visible lines can be replaced. No shell, arbitrary filenames, network tools, personal records, test modules or owner diagnoses are provided to the model.

Write a private JSON specification in `SPEC` and a trusted standalone pytest file in `REGRESSION`. AFS needs absolute project and exact Git revision, a symptom-only prompt, source paths, any import dependencies, zero or one native pytest module, and exact failing test names. Supply passing controls too. The following illustrates the fields for a three-module project.

```json
{
  "root": "/absolute/path/to/project",
  "head": "full Git commit ID",
  "prompt": "A successfully retried operation still appears failed. The reverse transition retains the previous completion time. Preserve unrelated metadata.",
  "sources": ["jobs.py", "records.py", "status.py"],
  "include": [],
  "tests": ["tests/test_records.py"],
  "fails": ["test_retry", "test_invalidation"]
}
```

```sh
JOB=$(afs jobs create 'Diagnose inconsistent status' --path "$PWD" \
  --scope python-discovery --created-by "$USER" \
  --prompt "$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["prompt"])' "$SPEC")" \
  --expected-output 'One reviewed proposal, no checkout writes.')
afs jobs claim "$JOB" --agent gemma12-medical-mechanica --lease-seconds 7200 --path "$PWD" --json
RUN="$HOME/.local/state/afs/local-patches/$JOB"
afs local-patch --project "$PWD" --job "$JOB" survey --spec "$SPEC" --regression "$REGRESSION"
cat "$RUN/prompt.txt"
```

Review the manifest, expected failures, approved files and exact initial prompt. Set `PACKET` to the returned `packet_sha256`. Only the following step uses the GPU. It requires the same private gateway, project trust, compute coordination and sandbox authorization as the earlier loop.

```sh
afs local-patch --project "$PWD" --job "$JOB" explore \
  --packet-sha256 "${PACKET:?Review survey first}" --confirm-mm-gpu --allow-sandbox-checks
```

The first request asks for two exact function names. AFS resolves these against the approved index. Gemma can request more code by symbol, section or literal search. The next prompt shows only selected bodies and asks for numbered replacements. The scorecard replays the original protocol for older jobs.

The model has eight total requests, including at most three edit proposals. It must inspect two distinct functions before editing. A single proposal may replace up to eight visible source lines in one or more modules. AFS adds indentation, validates each replacement, checks the combined diff in a temporary directory and compares pytest identities. Structural checks deliberately restrict new calls and syntax. AFS reports bounded diagnostics and counts to Gemma. Assertions, test names and raw logs stay local.

### Decide and reproduce

At `needs_review`, read the actual diff in the returned `proposal` file. Review neighboring code and probe any uncovered edge cases independently. Set `DIFF` to the reviewed SHA-256. Add `--hold 'specific reason'` if it passes tests but needs revision.

```sh
afs local-patch --project "$PWD" --job "$JOB" review \
  --packet-sha256 "$PACKET" --reviewed-sha256 "${DIFF:?Review the diff first}"
```

Review reconstructs the transcript, reproduces the failing baseline and tests the exact patch again. Review and exhaustion close the job and release its claim. No command in this workflow applies a patch to a project. An interrupted request is separate from a failed proposal. Inspect its last receipt and ownership before preparing a fresh job. Never clear a dispatch marker to repeat an uncertain submission.

Use a cohort of objects with `id`, absolute `project` and a single `job` per assignment. Preserve the Git objects and job folders for offline replay. The scorecard counts a first pass from the first **edit**, after any discovery turns. Compare searched sections, functions actually read, proposed edits, tests and review holds separately.

```sh
afs local-patch explore-scorecard --cohort "$COHORT"
```

The ordinary `afs local-patch scorecard --cohort "$COHORT"` entry point also detects this single-job format. Keep both the interrupted job and any later recovery in the evidence. If a long response coincided with a gateway failure, first check the gateway health, lease and last response. On a new job only, `survey --compact` keeps the initial symbol-selection request and asks for shorter edits, with a 900-character replacement limit. Compare the inputs before dispatch. Label a compact recovery separately. Do not count an interrupted request as a tested patch.
