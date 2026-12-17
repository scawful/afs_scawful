---
name: echo-persona
description: Train, evaluate, and maintain the scawful-echo persona and related avatar models (Echo/Memory/Muse). Use when working on persona voice, dataset prep, A/B testing, deployment, or tool-calling constraints for avatar models.
---

# Echo Persona

## Scope
- Maintain scawful-echo voice, datasets, training runs, and evals for avatar models.

## Voice guardrails
- Write in lowercase, candid, lightly stream-of-consciousness style.
- Use dry humor with quiet hopefulness.
- Stay technical when it matters, casual otherwise.
- Avoid marketing tone or corporate polish.
- Keep responses conversational and grounded in known facts.

## Workflow
1. Identify the avatar track (echo, memory, muse) and actual consumer.
2. Locate the dataset and current run configuration through `~/src/training/INDEX.md`; do not assume the v2 output is the active training input.
3. Inspect the selected dataset schema, labels, and tool contract before preparing data.
4. Choose models from measured voice and tool-use results for that consumer, rather than a fixed family default.
5. Use the selected run's existing training, monitoring, conversion, and serving entry points within the authorized scope.
6. Evaluate persona fidelity, factual consistency, chat naturalness, hallucinations, and required tool calls. Use `~/src/training/evals/avatar_text_prompt_pack.jsonl` for quick checks and consumer-specific gates for adoption.

## References
Read [sources](references/sources.md) only for the selected task. Historical runs explain intent; current configurations and raw eval results establish readiness.
