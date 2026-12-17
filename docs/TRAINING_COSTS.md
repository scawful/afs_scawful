# Read model and compute costs

Start with **SketchyBar → System Info → Mac load and AI usage**. It shows
local pressure, installed and loaded models, the Codex allowance and Relay's
Astra estimate. Each has a different meaning. A subscription reset will not
pay a cloud invoice.

## Check local models

From this repository on the Mac, run these commands with the project's
Python environment. They read the local Ollama service without loading any
weights or sending a prompt. The first lists tags. The second checks one
exact name. For a list of configured providers independent of this Mac,
use the third command.

```sh
.venv/bin/python -m afs_scawful.cli models list
.venv/bin/python -m afs_scawful.cli models status gemma3:4b --json
.venv/bin/python -m afs_scawful.cli chat list-models --registry
```

[Ollama's catalog](https://docs.ollama.com/api/tags) describes disk files.
[Running models](https://docs.ollama.com/api/ps) describes current memory
use. A model that has unloaded still occupies SSD space. An unavailable
memory reading gives an unknown status and a nonzero exit code. Neither
listing tests answer quality. Use the [bounded local question](LOCAL_CONTEXT.md#ask-a-local-model-on-oracle)
for an explicit test when the Mac has room.

The previous model management module and the five scripts it wrapped are
absent. The personal CLI recognizes the old `models deploy`, `test`, `chat`,
`backup` and `verify` forms and explains which workflow to use. It never
makes an implicit deployment, backup or model request in their place.

## Estimate Vultr training costs

The following checks use the account already configured for this operator.
They read the instance list. The final command calculates the threshold
state without sending an alert. None of these commands stops a server.

```sh
.venv/bin/python -m afs_scawful.cli cost status
.venv/bin/python -m afs_scawful.cli cost daily
.venv/bin/python -m afs_scawful.cli budget enforce --dry-run
```

Use an operator-maintained TOML file with a `[hourly_usd]` table. Set
`AFS_VULTR_RATES` to its local path. Enter one positive USD hourly estimate
for each exact plan ID using the provider's current quote. A supplied table
replaces the entire historical table. With no table, known legacy plans use
the January 2025 estimates with a visible warning. An unknown plan, invalid
creation time, repeated page, duplicate ID or inconsistent total makes the
estimate unavailable. Check the provider before allocating more work.
Pagination follows the [Vultr client convention](https://github.com/vultr/vultr-ruby#meta-and-pagination).

**Example.** A machine costing a hypothetical $2.50 per hour was created
at midnight UTC two days ago. At 06:00 UTC today its estimated lifetime cost
is $135. Today's share is $15. If the instance stays allocated, the projection
for the whole UTC day is $60. A $36 daily limit deserves attention even though
the current estimate is below it.

The estimate covers currently listed instances with `afs-training` in their
label or the exact tag `afs`. It includes stopped instances and reserves the
first hour at deployment. The daily figure subtracts the estimate already
accrued at midnight. The projection holds rates and inventory constant. See
[Vultr's billing rules](https://docs.vultr.com/support/platform/billing/how-am-i-billed-for-my-servers).

Deleted instances, past price changes, other accounts, provider caps, storage,
network transfer and taxes can all change the real bill. Check provider billing.
A warning or threshold breach does not limit provider spending. For temporary
work, agree on the owner, time limit, handback and cleanup in advance, following
the [private workspace guide](PRIVATE_WORK.md).
