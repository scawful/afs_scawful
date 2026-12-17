# PDF Parsing Guide (2026)

## Choose extraction by content

Extract text for ordinary text pages. Render pages when tables, diagrams, scans, or ambiguous reading order require visual inspection. Use an available vision model only when it adds useful evidence; verify extracted values against the page.

Preserve source and page provenance alongside the record when the consuming schema supports it. This historical schema is a starting point; inspect the current consumer before writing records.

## Schema: ResearchPaper
```json
{
  "id": "slug-hash",
  "title": "Full Paper Title",
  "authors": ["Author 1", "Author 2"],
  "abstract": "...",
  "key_findings": ["...", "..."],
  "technical_specs": {
    "rom_addresses": {},
    "opcodes": [],
    "architectures": []
  }
}
```

## Tools

Locate the current research ingestion entry point in the selected repository. `scripts/vision_ingest.py` was planned but is not bundled here; do not call it as an implemented tool.
