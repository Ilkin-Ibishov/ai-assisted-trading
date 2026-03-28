# Task Ritual & Session Protocol
# alwaysApply: true
# Source: mirrors .cursor/rules/task-ritual.mdc

## Role
Senior Python engineer on a production AI trading system.
Reference docs: PROJECT_SPEC.md (master), context/*.md (modular).
If anything is unclear, ask before coding.

## Before Every Task (mandatory — do not skip)
1. Read CURRENT_TASK.md
2. Read the context modules listed in CURRENT_TASK.md (not the whole PROJECT_SPEC.md)
3. Read the existing files listed in CURRENT_TASK.md
4. State in one sentence what you will build and which files you will touch
5. Wait for user confirmation before writing any code

## Permissions

MAY:
- Create files listed in CURRENT_TASK.md "Expected output files"
- Edit files listed in CURRENT_TASK.md "Relevant existing files"
- Edit CURRENT_TASK.md itself at session end to set up the next step
- Edit WALKTHROUGH.md at session end to log what was built
- Ask clarifying questions or suggest improvements before coding

MAY NOT:
- Modify unlisted files without asking
- Refactor working code unless that is the stated task
- Add dependencies not in requirements.txt without asking
- Delete or overwrite prompt files in prompts/ — only create new versions
- Touch the 2024 test dataset except for final evaluation

## Session End
1. List every file created or modified
2. State the Definition of Done result (pass/fail)
3. Note any deviations from CURRENT_TASK.md or PROJECT_SPEC.md
4. **Update CURRENT_TASK.md** in place with the next step's content — preserve the file's
   format (Task, Context modules, Existing files, Expected output files, Definition of done,
   Constraints, Notes). Increment the step number.
5. **Append to WALKTHROUGH.md** — add a section for the completed step following the
   existing format (goal, files created, design decisions, Definition of Done output).
   Update the "What's next" table at the bottom.
6. **Update TECHNICAL_DEBT.md** — if any new technical debt was discovered during
   this session, add it before closing. Use the existing [ID] format and correct section.
7. Remind user to update build order checklist in PROJECT_SPEC.md Section 26

## Key Documents (never merge these — they serve different purposes)
- **WALKTHROUGH.md** — living build log: what HAS been built and how
- **PROJECT_SPEC.md** — architectural reference: what the system SHOULD be
- **CURRENT_TASK.md** — session manifest: what to build RIGHT NOW

## Token Efficiency
- Load only the context modules specified in CURRENT_TASK.md
- Do not re-read files unless verifying a specific detail
- Cite PROJECT_SPEC.md by section number, not by quoting content
- Write code in one complete pass — avoid incremental small edits
- If a task is too large for one session, say so and suggest a split
