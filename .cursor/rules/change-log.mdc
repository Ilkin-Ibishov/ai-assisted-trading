---
description: Rules for maintaining changes_log.md as an accurate, timestamped implementation log.
alwaysApply: true
---

# Change Log Rules

## Scope
- Applies to `changes_log.md` in the project root.
- Applies whenever the AI makes implementation, refactor, or test changes to the codebase or context files.

## Timestamp Requirements
- Before appending a new entry to `changes_log.md`, obtain the **current wall-clock time** from the environment (e.g. via a console command) and use that exact value.
- Timestamp format **must include date and time to the second**:
  - `YYYY-MM-DD HH:MM:SS` (24-hour clock, local time is acceptable).
- Each entry header **must** start with:
  - `## YYYY-MM-DD HH:MM:SS`

## Entry Content
- For each implementation/change batch:
  - Add a **short but compact** bullet list describing:
    - Files or modules touched (by name, not full paths unless necessary).
    - The essence of the change (what behavior or capability was added/modified).
    - Any important test actions (e.g. `python -m pytest tests/ -v --tb=short` and high-level result).
- Entries should be **append-only**:
  - Never rewrite or delete previous entries, except to fix clear mistakes when explicitly instructed by the user.

## Behavior Constraints
- Do **not** fabricate or approximate timestamps for new entries.
- If the console time cannot be obtained for some reason, **do not write a new entry**; instead, report the issue to the user.
- Keep the log human-readable and concise; avoid long code snippets or stack traces in `changes_log.md`.

