---
name: model-training-expert
description: Plan LLM training, synthetic data verification, and evaluation using the selected repository's current run configuration. Use for training workflow design and technical research ingestion.
---

# Model Training Expert

## Training and evaluation

- Inspect the selected consumer, dataset schema, run configuration, and evaluation gates before proposing a run. Use `~/src/training/INDEX.md` and `~/src/training/README.md` to find existing entry points.
- Select the base model, adapter configuration, serving backend, and hardware from measured requirements. Validate adapter support against the actual backend; do not assume hot-swapping across runtimes.
- Verify generated code with the relevant assembler/compiler and execution contract. Keep held-out examples separate from training data.
- Prioritize functional correctness over training loss. Reuse the consumer's current tool schemas and tests.
- A review or plan does not authorize provisioning, starting jobs, changing serving defaults, or promoting a model.

## Research ingestion

Use [the parsing reference](references/pdf_parsing_guide.md) for the local research record schema. Extract text when sufficient; inspect page images for layout, diagrams, scans, and ambiguous extraction. Verify the available ingestion command before using it.

## Tool availability

`scripts/vast_setup.py` is an illustrative CLI check, not a provisioner: it prints suggested steps without searching offers or configuring an instance. Use the selected repository's maintained runbook for authorized operations.

No evaluation, model-router, vision-ingest, ROM-verification, or preflight tools are bundled in this skill. Locate and inspect actual tools before naming commands.

For optional historical background, use `portfolio.md`, `training-pipeline.md`, `datasets.md`, `infrastructure.md`, `workflows.md`, and `serving.md` under `~/.context/knowledge/models/`. Current configurations and raw results establish present state.
