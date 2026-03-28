---
description: Run tests after every implementation session
globs: ["**/*.py"]
alwaysApply: true
---

# Test Integrity Rule

## MANDATORY — runs at the end of every session that creates or modifies any .py file

After completing any implementation task, you MUST:

1. Run the full test suite:
   pytest tests/ -v --tb=short

2. If any test fails:
   - Fix the implementation first (not the test)
   - Only fix the test if the test itself is provably wrong
   - Never skip, xfail, or comment out a failing test to make the suite pass
   - Re-run until all tests pass before closing the session

3. Report in your session-end summary:
   - The exact pytest output (last 20 lines minimum)
   - Final count: X passed, 0 failed, 0 errors
   - Any implementation bugs discovered and fixed by the tests

4. If the test suite does not exist yet for the current module,
   say so explicitly — do not silently skip this step.

This rule exists because a passing test suite is the only
reliable signal that new code has not broken existing behaviour.
Never close a session with a failing test.

## Test Spec Location

Test specifications live in `context/tests/` as modular markdown files.
When implementing tests, load ONLY the modules listed in CURRENT_TASK.md —
never load the entire `tests.md` or all test spec files at once.

| Spec file | Covers |
|-----------|--------|
| `test-framework.md` | Framework rules, mocking conventions, file list |
| `test-conftest.md` | Shared pytest fixtures |
| `test-fixtures.md` | JSON fixture file schemas |
| `test-db.md` | 10 database tests |
| `test-config.md` | 8 config tests |
| `test-pipeline.md` | 8 pipeline/lookahead tests |
| `test-analysts.md` | 16 analyst agent tests |
| `test-researchers.md` | 11 researcher agent tests |
| `test-session-protocol.md` | Definition of done, session end protocol |
