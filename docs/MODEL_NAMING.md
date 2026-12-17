# AFS Model Naming Convention

## Zelda / Oracle hero cast (current)

Public callsigns are heroes only. Size and base family live on artifacts, not
the face name.

| Callsign | Job | Typical artifact |
|----------|-----|------------------|
| **farore** | Fast local help / light tools / ROM advice | `farore-*-{4,8}b-vN` (Qwen or Gemma) |
| **nayru** | Daily Zelda-hacking default | `nayru-qwen35-9b-vN` |
| **zelda** | Deep counsel / teacher | `zelda-qwen3-14b-vN` |
| **hylia** | Workstation ~27B | `hylia-*-27b-v0` (= former somaria-27b) |

Vision stays lab/experiment under Zelda (or later optional **navi**) — no Fi.

### Hard rules

1. Heroes only — no Veran, Majora, Agahnim, or other villain faces in rotation.
2. At most these four served Zelda faces.
3. Artifact template: `{callsign}-{base}-{size}-v{n}`.
4. Ladder names (`oracle-fast`, `oracle-pro`, `oracle-mythic`, `somaria`) are
   **aliases for one cycle**, then drop from docs.

### Legacy specialist weights

Old 7B goddess GGUFs (`nayru-legacy`, `farore-legacy`, `din`, …) may remain
hidden for cold storage. They are not the public cast.

---

## Naming format (artifacts)

```
{character}-{base}-{size}-v{version}[-{variant}]
```

Examples:

- `nayru-qwen35-9b-v5`
- `zelda-qwen3-14b-v8`
- `farore-gemma3-4b-v0`
- `hylia-qwen35-27b-v0`

## Runtime aliases

Stable aliases live in `config/chat_registry.toml` (AFS) and
`hobby/z3cli/config/chat_registry.toml`.

Guideline:

- Tools and humans use callsigns (`nayru`, `zelda`, `farore`, `hylia`).
- Point each callsign at the current versioned model id / GGUF.
- Keep retired ladder ids only as aliases while clients catch up.
