"""Inspect this computer's Ollama catalog and current memory without starting a model."""

from __future__ import annotations

import http.client
import json
from typing import Any


def _models(path: str) -> dict[str, dict[str, Any]]:
    connection = http.client.HTTPConnection("127.0.0.1", 11434, timeout=3)
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError
        limit = 4 * 1024 * 1024
        raw = response.read(limit + 1)
        if len(raw) > limit:
            raise ValueError
        models = json.loads(raw)["models"]
        if not isinstance(models, list):
            raise ValueError
        rows = {}
        for row in models:
            if not isinstance(row, dict):
                raise ValueError
            name = row.get("name") or row.get("model")
            if (
                not isinstance(name, str)
                or not name
                or not name.isprintable()
                or name.strip() != name
                or name in rows
            ):
                raise ValueError
            rows[name] = row
        return rows
    except (OSError, http.client.HTTPException, KeyError, ValueError, TypeError) as exc:
        raise RuntimeError(f"Local Ollama {path} unavailable.") from exc
    finally:
        connection.close()


def _size(row: dict | None) -> int | None:
    value = (row or {}).get("size")
    return value if type(value) is int and value >= 0 else None


def inventory(model: str | None = None) -> dict:
    """Keep missing telemetry distinct from an empty list. Look up exact tags only."""
    catalog = _models("/api/tags")
    try:
        active = _models("/api/ps")
    except RuntimeError:
        active = None
    names = set(catalog) | set(active or {})
    if model is not None:
        if model not in names:
            raise ValueError(
                "That exact tag was not listed locally. Run models list for available names."
            )
        names = {model}
    rows = []
    for name in sorted(names):
        tag = catalog.get(name)
        run = (active or {}).get(name)
        matches = None
        if tag and run and tag.get("digest") and run.get("digest"):
            matches = tag["digest"] == run["digest"]
        rows.append(
            {
                "name": name,
                "listed": tag is not None,
                "loaded": run is not None if active is not None else None,
                "disk_bytes": _size(tag),
                "loaded_bytes": _size(run),
                "same_version": matches,
            }
        )
    return {"models": rows, "loaded_state_available": active is not None}


def describe(result: dict) -> str:
    def size(value):
        return "unknown" if value is None else f"{value / (1 << 30):.2f} GiB"

    lines = ["Local Ollama  ·  catalog and memory only"]
    for row in result["models"]:
        state = {True: "loaded", False: "idle", None: "memory unknown"}[row["loaded"]]
        if row["loaded"]:
            state += f" ({size(row['loaded_bytes'])})"
        if row["same_version"] is False:
            state += ", loaded revision differs"
        disk = size(row["disk_bytes"]) if row["listed"] else "absent from catalog"
        lines.append(f"{row['name']}  ·  {disk} on disk  ·  {state}")
    if not result["models"]:
        lines.append("No local models listed.")
    if not result["loaded_state_available"]:
        lines.append(
            "Memory could not be read. Check Ollama before loading another model."
        )
    lines.append(
        "No model was started or asked a question. Check Mac load before inference."
    )
    return "\n".join(lines)
