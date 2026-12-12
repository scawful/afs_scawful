# Verify local Python repairs with AFS

For a matched two-model investigation, use [section 7](#7-compare-multi-function-repairs). Start here for one small Python bug with a known failing assertion. An owner chooses the file and writes the regression. Gemma 12B on Medical-Mechanica proposes one edit. AFS on the Mac runs the original and the proposed code in separate temporary directories. A successful job leaves a reviewed diff and a test receipt. The project owner decides whether to land it.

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

For a known-line repair, this is the GPU step. Confirm MM availability and authorization. The SSH alias `medical-mechanica` must already work with a known host key. The private gateway from `scripts/local_inference.py` must serve `POST /patch` on MM loopback port 18766. It accepts one Gemma request with the AFS chat and patch headers, refuses browser origins and uses a strict JSON response format. The client checks the 400 W ceiling, temperature, memory and competing profiles. It checks the loaded LM Studio instance against `gemma-4-12b-it-qat` on port 18767. That identifies the serving model by key only.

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

## 7. Compare multi-function repairs

Use this workflow to measure how well two local models diagnose the same issue. AFS keeps each candidate separate and only publishes a proposal. It does not apply edits to the project. The project owner decides whether to land a reviewed proposal.

### Reserve the assignment

Use the Mac runtime and extension settings from section 1. Start at the target Git root. Prepare a case as in section 6, with at least two independent failing tests and a passing control. Add `probe_domain` describing a JSON input that should preserve existing behavior, and a known-valid `probe_seed` value. Supply an independent pytest module in `AUDIT` and a Python module defining `observe(value)` in `PROBE`. They share a module namespace. Reject out-of-domain inputs with `ValueError` and return deterministic JSON for valid inputs. Check narrow bounds before allocation or iteration. All three test files are trusted owner code. Use synthetic fixtures and keep them outside the checkout.

```sh
afs local-patch --project "$PWD" syntax-reserve \
  --spec "$SPEC" --created-by "$USER"
```

Save the returned `id` as `JOB`. The command obtains a two-hour lease and publishes the job directly in the running state for `afs-local-pair`. A generic background worker can take a task between separate create and claim commands. This adapter uses the installed AFS writer and lock. Run the reservation tests after changing the core runtime.

```sh
afs local-patch --project "$PWD" --job "$JOB" syntax-prepare \
  --spec "$SPEC" --regression "$REGRESSION" --audit "$AUDIT" --probe "$PROBE"
RUN="$HOME/.local/state/afs/local-patches/$JOB"
cat "$RUN/initial.txt"
```

Review the scope, all potentially visible bodies, the exact initial prompt and the probe domain before authorizing private MM inference. Save the returned `packet` as `PACKET`. The manifest pins the source revision, input hashes, tests, initial prompt, formatter version, speakers and limits. A changed claim or input stops dispatch.

### Compare on MM

Coordinate the compute window first. Both solvers have the same system instruction, a zero temperature request, reasoning set to none and 1,536 output tokens per turn. The client holds the MM GPU lease for each request. Relay selects an idle private profile on loopback port 18766 with a short readiness request when needed. The client checks the active LM Studio instance on MM before and after each completion on loopback port 18767. The recorded key identifies the serving profile. It cannot attest the weights. Keep private inference available and the 400 W cap intact.

```sh
for PROFILE in gemma12 devstral
do
  afs local-patch --project "$PWD" --job "$JOB" syntax-run \
    --profile "$PROFILE" --packet-sha256 "$PACKET" \
    --confirm-mm-gpu --allow-sandbox-checks || break
done
```

Both models start from the same index. They can open two to four functions per read. Each gets six turns, including reads, and at most four edit attempts. A turn can replace up to three nonoverlapping expressions in one function. AFS checks the syntax tree before and after formatting. These checks restrict edits. The Mac sandbox isolates execution. AFS applies the accumulated diff in scratch space and repeats all selected tests. It retains an edit only when the set of failing test IDs strictly shrinks. Changing a previously passing result causes rollback. An incomplete or interrupted submission never earns a pass. Preserve the entire job and inspect its owner and last receipt before reserving a replacement.

### Challenge the proposals

```sh
afs local-patch --project "$PWD" --job "$JOB" syntax-audit \
  --packet-sha256 "$PACKET" --confirm-mm-gpu --allow-sandbox-checks
```

Granite sees the behavioral report, bounded anonymous diff excerpts and input contract. Its response supplies JSON data only. AFS filters duplicates and tries a second time if the first set has fewer than five usable examples. The verifier runs the same inputs through the original and each retained change. It reproduces the original failures, checks the exact remaining test IDs, runs the reserved assertions, compares probe fingerprints and checks for new Ruff findings. Five distinct valid generated examples plus the seed are required for eligibility. A behavior change on previously valid inputs blocks a proposal. A nonempty diagnostic count, baseline probe error or insufficient coverage holds a complete fix. These examples sample the specified behavior and cannot prove general correctness.

Inspect each available `$RUN/<profile>/proposal.diff`, its surrounding code, and `$RUN/review/` before saving the returned review `digest` as `REVIEW`. Add `--hold-gemma12 'reason'` or `--hold-devstral 'reason'` for any eligible change that still needs work.

```sh
afs local-patch --project "$PWD" --job "$JOB" syntax-close \
  --packet-sha256 "$PACKET" --reviewed-sha256 "$REVIEW"
afs local-patch scorecard --cohort "$COHORT"
```

The cohort is a JSON array with one object per pair, for example `[{"id":"A1","project":"/absolute/project","pair":"job-id"}]`. Offline replay uses Git objects, the same formatter and the bound receipts. It issues no model requests and runs no candidate code. Preserve the original job, Git objects and local artifacts. Report completed tests, review outcomes, partial repairs and transport failures separately. The reported median sums completion request times per assignment and excludes activation, preflight and sandbox time.

### Focused retry

For a fresh job, add `--focus` to `syntax-prepare` to present one self-selected function at a time. The model starts with the same index and chooses the functions itself. AFS rotates to the next selection after an unsuccessful attempt, removes retained functions from the edit list, and rejects redundant reads while a selected function is waiting. A retained change stays in the combined sandbox diff. Expression IDs are local to the current prompt.

Keep this diagnostic in its own cohort. A retry on previously seen tasks can diagnose a loop or show that the interface matters. Use fresh assignments to estimate general performance. The scorecard refuses a mix of modes or duplicate assignments. Repeated prompts, truncated replies and edits that reached verification are counted separately.

## 8. Run a local engineering team

A team works on **one combined proposal** per assignment. Use this for a Python bug with two independently testable failures. If the location and fix are already known, use the simpler supervised workflow in section 3.

| Stage | Worker | What advances |
|---|---|---|
| Locate | Devstral | Two to four candidate functions from the reviewed index |
| Repair | Gemma | One function per turn, up to four model calls. Each retained edit must remove a failure without introducing any new one. |
| Recover | Devstral | Only when failures remain. Reopen the index, reassess attempted functions and address the remaining behavior within four calls. Retained changes stay locked. |
| Review | Granite and the Mac verifier | Generate up to two batches of seven typed inputs. Reproduce the original failures and retest the cumulative diff with reserved assertions and differential probes. |
| Close | Project reviewer | Inspect the patch, gate results and relevant callers. Record the reviewed digest and any hold. Landing remains a separate owner action. |

### Prepare the native checker

Use the environment from section 1 and an Apple developer toolchain on the verifier Mac. Build once per checker source revision. The command installs a user-local executable and build record under `~/.local/state/afs/team-tools`. It never reads an executable path from a model or job.

```sh
quiet-build -- "$HOME/src/tools/bin/afs" local-patch team-build
```

The C++17 checker keeps phase ownership and transition validation separate from Python inference and testing. It checks the incoming digest, actor, stage, call budget and identities of unresolved failures. The two bits in its failure mask correspond to the two sorted baseline test IDs. A previously fixed bit cannot return. AFS reconstructs the full prior transcript and test decisions on each pickup. The job pins the checker source and binary digests. Preserve the installed checker, formatter, source Git objects and job directory for offline replay. Build and test in the AFS extension, without using a Yaze build tree.

### Create one or more jobs

Use the scope and independent test rules in sections 6 and 7. Supply exactly two named failures and at least one passing control. A probe accepts one integer, a string or a fixed vector of one to eight integers. Its trusted adapter must validate the domain and reject out-of-range inputs. Keep live data, secrets and ROMs out of every visible source body. The model can select any function in the approved modules. Test code, target lists and owner solutions remain local.

```sh
AFS="$HOME/src/tools/bin/afs"
"$AFS" local-patch --project "$PWD" team-reserve --spec "$SPEC" --created-by "$USER"
# Use the returned job ID for JOB.
"$AFS" local-patch --project "$PWD" --job "$JOB" team-prepare \
  --spec "$SPEC" --regression "$REGRESSION" --audit "$AUDIT" --probe "$PROBE"
```

The reservation lasts two hours. The returned packet binds the checkout, revision, original tests and seed. Inspect the inputs, the initial prompt and the two baseline failures. Repeat for each assignment. Put the job IDs in a private JSON cohort file with the following shape.

```json
[{"id":"A1","project":"/absolute/project","team":"job-id"}]
```

### Plan and execute

```sh
"$AFS" local-patch team-plan --cohort "$COHORT"
# Review every row and set PLAN to the returned digest.
"$AFS" local-patch team-run --cohort "$COHORT" --plan-sha256 "$PLAN" \
  --confirm-mm-gpu --allow-sandbox-checks
```

Planning uses local evidence only. Execution revalidates every row before inference. It runs one stage across the cohort at a time to limit model reloads. Use the same `--through locate`, `--through repair` or `--through recover` option on both commands for a shorter run. The default stops after review. The profile activation request is counted separately from work requests. Keep the shared compute lease and approvals from section 7. A job never falls back to hosted inference.

To take a single step, use the packet and the preceding receipt digest. For the first step use the packet itself as the preceding digest.

```sh
"$AFS" local-patch --project "$PWD" --job "$JOB" team-step --stage "$STAGE" \
  --packet-sha256 "$PACKET" --after-sha256 "$PREVIOUS" \
  --confirm-mm-gpu --allow-sandbox-checks
```

Each stage reserves one attempt before sending anything. If the caller stops after a completed stage, rerun the plan and review the new digest. An incomplete or interrupted stage blocks reuse. Preserve its artifacts and check the claim before reserving a replacement. Never remove a dispatch marker to replay an uncertain request.

### Verify and close

Inspect `$RUN/review/receipt.json`, the final `proposal.diff` when present, the original tests, generated inputs, and any reserved failures. A valid review needs five distinct in-domain generated examples in addition to the seed. A clean behavioral check cannot prove the change is within scope. Use `--hold 'reason'` for an overbroad edit or any unanswered owner concern.

```sh
"$AFS" local-patch --project "$PWD" --job "$JOB" team-close \
  --packet-sha256 "$PACKET" --after-sha256 "$REVIEW_DIGEST"
"$AFS" local-patch scorecard --cohort "$COHORT"
```

The scorecard counts eliminated baseline failures, complete assignments, review regressions, holds and verified proposals separately. It checks the closed queue record and recomputes the handoff chain without invoking MM or executing proposed Python. A verified proposal has passed these checks and explicit review. No team command modifies the source checkout.

### Navigate the approved Python sources

New jobs use protocol 2. The initial prompt lists functions by file and source order, with stable numeric IDs. It shows parameter names, simple types, and local calls and callers when space permits. The static index recognizes direct calls and methods on `self` and `cls`. Imports and dynamic dispatch can be ambiguous. Large scopes lose detail uniformly before preparation refuses an oversized prompt. Selection gives the solver the body of one approved function and a bounded list of neighbors. Recovery can look for a parallel implementation, a related name or a call edge. Only the editable IDs in the current schema are accepted.

For each failing regression, the assignment author can supply a short description of visible behavior in the private spec. Use either a complete map or omit the field. Only descriptions for unresolved cases reach the repair and recovery prompts. Review these as text that will be sent to MM. Omit names, implementation hints, pasted code, paths and log output.

```json
{
  "fails": ["test_first_import", "test_second_import"],
  "feedback": {
    "test_first_import": "The project importer still drops a padded label.",
    "test_second_import": "The saved copy still loses its label."
  }
}
```

Feedback for rejected syntax comes from fixed messages. AFS retains only a strict subset of failing test identities, protects retained IDs, and checks the resulting diff against the original inputs. Older jobs replay with their original prompts and schema.

Keep a copy of the accepted plan and each returned digest outside the job directory. Match the packet and last reviewed receipt before resuming or closing. A recomputed plan alone cannot authenticate a rewritten history. The MM client retries SSH exit 255 on read-only health, model inventory and GPU telemetry requests. Neither profile activation nor generation is retried automatically.

### Check another boundary before accepting a proposal

For a protocol 2 Python job, supply a separate, trusted pytest module with `--boundary` at close. Exercise each affected dimension independently and in combination. Include a case already passing on the original code. For instance, check contradictory preferences both with and without metadata. Include at least one assertion that fails on the original. This suite runs only on the verifier Mac, on both snapshots, after model review. It cannot be used for retries. It does not change the original completion count.

```sh
"$AFS" local-patch --project "$PWD" --job "$JOB" team-close \
  --packet-sha256 "$PACKET" --after-sha256 "$REVIEW_DIGEST" \
  --boundary "$OWNER_TESTS"
```

A new failure is a regression. A remaining failure blocks acceptance even when the original tests and generated examples passed. The queue outcome pins the private suite and results by digest. Replay verifies them without running the suite. Use the separate `--hold` option to record a review decision in words.

## 9. Qualify the team on isolated Yaze headers

Run these exercises separately from real defects. They introduce two known errors in temporary copies of two pinned headers. The clean source is the reference. The coordinates exercise changes two bit shifts. The routing exercise excludes two inclusive endpoints. Neither job authorizes an editor build, ROM access or a source change.

Use the Mac environment in sections 1 and 8. The local dependencies are CMake, Ninja, Apple Clang, clang-format, the cached GoogleTest headers and the ARM static libraries identified in `team_native.py`. The header and format blobs must match. Requalify the fixture after a source or toolchain change.

```sh
YAZE="$HOME/src/hobby/yaze"
quiet-build -- "$AFS" local-patch --project "$YAZE" team-cpp-prepare \
  --exercise coordinates --created-by "$USER"
quiet-build -- "$AFS" local-patch --project "$YAZE" team-cpp-prepare \
  --exercise routing --created-by "$USER"
```

Each command validates the baseline and reserves its own job. Use the returned `job` as the `team` value and the Yaze root as the project in a separate cohort. Run `team-plan` and `team-run` as in section 8, wrapping the run with `quiet-build --`. Inspect the recorded diff against the seeded copy. Use the matching packet and final receipt for `team-close`. The scorecard labels the result `seeded-cpp-headers` and rejects mixed cohorts.

A temporary CMake target emits a compilation database. Clang supplies the seven signatures and editable return spans. AFS accepts only bounded integer expressions over the original parameter. It verifies every other byte before building a driver formatted with Yaze’s Google style. The driver compares each function against the clean implementation on all 65,536 unsigned 16-bit inputs under the macOS sandbox, with undefined arithmetic traps. Granite also supplies independent values, which are checked against the same reference. A passing result establishes equivalence for these functions over that domain only. It says nothing about negative object IDs, renderer output or editor integration.

## 10. Choose a source view and verify repairs

Use the Python preparation flow from section 8 with `--explorer signatures` to opt into protocol 4. The four choices keep file and symbol order fixed. Each locator request gets two choices. Recovery gets one or two unlocked IDs. Each view is built from the approved tracked source snapshots.

| View | Information shown during location |
|---|---|
| `names` | File and function names |
| `signatures` | Names and compact parameter and return types |
| `calls` | Signatures and local call relationships |
| `parallel` | Calls, similarly named functions, and identifiers also mentioned in the report |

For a matched benchmark use the same closed Python jobs, two independently specified targets per job, and all four views in rotating order. Keep judgments and expected IDs private. The benchmark passes only the rendered prompt and numeric ID schema to Devstral. Freeze the plan digest outside the result folder before dispatch. Score invalid or duplicate ID replies as misses. Select by both targets found, then by total target hits, then by the order above. Target recall and correctness of a proposed change measure different things.

To audit a completed study, use the **original benchmark cohort** of closed Python jobs. The directory contains the frozen plan, one start marker and reply per case and view, and results. The command checks the original source records, symbol IDs, prompt, selection schema, model identity, request and response hashes, and recalculated totals. It runs offline.

```sh
"$AFS" local-patch team-exploration-audit --cohort "$BENCHMARK_COHORT" \
  --directory "$BENCHMARK_DIR" --plan-sha256 "$BENCHMARK_PLAN_SHA"
```

For a fresh experiment, use a different set of assignments. Give each Python job two plain symptoms keyed by the regression IDs in its private spec. Reserve it as in section 8. Record the selected view in the preparation packet.

```sh
"$AFS" local-patch --project "$PWD" --job "$JOB" team-prepare \
  --spec "$SPEC" --regression "$REGRESSION" --audit "$AUDIT" --probe "$PROBE" \
  --explorer signatures
```

The verifier identifies formatting-only edits, unsupported calls, invalid syntax, changed precedence, newly failing checks and common exception categories. It sends bounded explanations and the IDs of prior expression choices. It keeps the private tests and raw output local. Before locking a promising change, it runs the author audit and the original seed on the entire candidate. A changed protected result rolls back that attempt. The audit and seed are now early checks. Hold extra boundary cases back until closure so final review remains independent. Use `team-close --boundary` for each Python job in the experiment. The scorecard tracks protected rollbacks and separates language totals for a protocol 4 and 5 cohort.

## 11. Run real Yaze utility assignments

Protocol 5 starts from unmodified Git blobs. Two reviewed cases are available. Y1 exercises negative integer dungeon coordinates against the containing-cell convention. Y2 exercises ceiling division for the tile action toolbar and adaptive sheet layout near the signed 32-bit limit. The latter is a synthetic limit input to a real utility. Neither case requires a ROM or an editor window.

```sh
YAZE="$HOME/src/hobby/yaze"
quiet-build -- "$AFS" local-patch --project "$YAZE" team-utility-prepare \
  --case Y1 --created-by "$USER"
quiet-build -- "$AFS" local-patch --project "$YAZE" team-utility-prepare \
  --case Y2 --created-by "$USER"
```

Review the two original failures and four passing controls per job. Put each returned job ID in its own cohort row using the Yaze root. The run can include real Python jobs. Keep seeded section 9 qualifications separate. Run `team-plan`, review the digest, then use `quiet-build --` around the section 8 run command. Review candidate diffs and receipts before closing. The native verifier uses GoogleTest, so the separate Python `--boundary` option does not apply to these rows.

The Mac checks Yaze, ImGui and formatting pins, extracts source spans using Clang with a scratch CMake compilation database, and limits changes to integer expressions over the original locals. The scratch driver uses Yaze formatting and links the local ARM GoogleTest libraries. Y1 checks integer positions from −65,535 to 65,535 across multiple grid sizes, including exact multiples and disabled grids. Y2 checks ordinary counts, multiple column widths, the 256 largest signed counts and review inputs. The original overflow is made reproducible with wrapping arithmetic only while a known broken row expression remains. Every unchanged broken expression must still fail. All candidates eligible to pass use strict undefined-behavior traps without wrapping. The compiled test executable runs inside the macOS sandbox.

Preserve the reviewed Git objects, local job evidence, verifier source revision and installed native handoff checker. Replay never runs a submitted edit. These checks cover the selected utility contracts only. The editor owner still controls source integration, UI testing and acceptance.

## 12. Choose the lead coder and review the second read

Run `team-build` once for this checker revision, using the launcher and the personal extension settings in sections 1 and 8. Keep the prior checker for replay. The original team order is still available for older packets. New jobs can pin the lead with `--lead devstral` or `--lead gemma12`. Devstral locates the source in both configurations. The chosen lead attempts the first edits. If any failures remain, the other coder gets the protected candidate and a separate recovery budget. Granite proposes review inputs and the project owner controls closure. The native checker validates the recorded actors, stage transitions, parent hashes, budgets and remaining failure bits at every handoff.

### Guided Python jobs

Reserve an assignment as in section 8. Include exactly two plain symptoms as described in section 10.

```sh
"$AFS" local-patch --project "$PWD" --job "$JOB" team-prepare \
  --spec "$SPEC" --regression "$REGRESSION" --audit "$AUDIT" --probe "$PROBE" \
  --lead devstral --explorer signatures
```

The first read shows signatures by default. A valid first pair earns a second look within the two-call location budget. The second prompt includes expressions from the selected functions and a bounded set of related symbols, including direct callers and similarly named functions. It uses only the approved sources. The full index stays selectable. Newly prepared guided jobs pin `recover_provisional`. If the second read discarded a function that has never been tried, recovery tries its own choices first and then considers the discarded function before ordinary retries. Locked functions stay excluded. The total budget stays the same. Earlier packets keep their recorded order. A malformed second reply leaves the first choice intact. If the initial reply is invalid, the second call goes to retrying selection. Look at `provisional`, `second_read`, `reselected` and the actual selected symbols in the scorecard. A different selection does not establish a better selection.

The edit prompt derives permitted calls from the syntax checker and identifies existing calls to keep intact. The grammar and sandbox remain unchanged. New prepared jobs also pin whether a rejected call can be identified by a bounded name in retry feedback. Arguments, expressions supplied by the model, exception text and private tests are excluded from that rejection message. Old jobs retain their original prompts.

Protocol 6 requires a separate boundary suite at closure. Write the tests independently and keep them outside the checkout. The baseline must fail at least one. Inspect the model diff and the original callers first.

```sh
"$AFS" local-patch --project "$PWD" --job "$JOB" team-close \
  --packet-sha256 "$PACKET" --after-sha256 "$REVIEW" --boundary "$BOUNDARIES"
```

### Guided Yaze jobs

Protocol 7 uses the selected native source backend. Y1 and Y2 still use the section 11 headers. Y3 through Y6 default to Devstral leading. They compile exact function definitions and their required constants from approved tracked files with Clang C++20 and local GoogleTest. Each job starts with two failures and six passing controls. The verifier permits a replacement only within a reviewed expression span and checks every other byte. It formats the test driver with Yaze's configuration. Review the proposed source diff for readability separately.

| Case | Utility behavior | Independent check |
|---|---|---|
| Y3 | Frame and scratch-page stepping | Compare clamped indices with a wider sum, including both signed limits and empty counts. |
| Y4 | Room and graphics storage overlap | Compare half-open byte ranges with intersection length, including empty and adjacent ranges. |
| Y5 | Bank 00 pattern words and expanded entity addresses | Check word alignment, full extent, excluded banks, 24-bit width and overflow. |
| Y6 | Dungeon spritesets and header destinations | Check the inclusive set range and exact destination reconstruction on the source page. |

```sh
quiet-build -- "$AFS" local-patch --project "$YAZE" team-utility-prepare \
  --case Y4 --lead devstral --created-by "$USER"
```

Use section 8 for planning, running and reviewing the cohort. Capture the expected plan digest separately before dispatch. Keep the four project revisions stable during the run. If a revision changes, compare the exact blobs and prepare a fresh job where needed. Keep the original receipts. Never remove an uncertain dispatch marker to repeat a request.

Only Y3 permits deterministic signed wrap while one of the original failing sums remains. A complete change must pass strict undefined-behavior traps. If a new held-out input exposes a failure, AFS checks the original test domain again. A counterexample on the new input is a regression. A changed original result stops verification. No utility result substitutes for an editor build or visible interaction.

### Compare the coders independently of navigation

Use a separate closed cohort from protocols 4 and 5. Preselect two distinct functions per assignment, keep the answer private and hash the complete plan outside the output folder before inference. Compare one independent edit per function using identical guided prompts, schemas, source and generation budgets. Include a Devstral Python control with the original hint policy. Start each attempt from the unmodified source. Score removed failures as distinct checks. Two successful isolated edits need their own combined verification before integration.

The offline audit expects the frozen plan, per-trial dispatch pins, raw replies, check receipts, decisions and results. It reconstructs each prompt, guarded edit and outcome, rejects duplicate or missing arms and compares the full recomputed totals. It makes no inference request.

```sh
"$AFS" local-patch team-lead-audit --cohort "$CLOSED_COHORT" \
  --directory "$TRIALS" --plan-sha256 "$TRIALS_PLAN_SHA"
```

Use the separate fresh cohort to evaluate autonomous location, repair, recovery and final review. A verified result always leaves the original project unchanged until its owner lands it.
