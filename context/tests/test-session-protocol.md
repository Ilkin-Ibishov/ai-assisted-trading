# Test Session Protocol

## Definition of Done

Run the full suite and show output:

```bash
pytest tests/ -v --tb=short
```

All tests must pass. Zero failures. Zero errors.

If a test fails:
1. Fix the implementation first
2. Only fix the test if it is provably wrong
3. Never skip or xfail to force a pass
4. Re-run until clean

Show final pytest output (last 30 lines minimum) and
total count: `X passed, 0 failed, 0 errors`.

## Session End Protocol

When all tests pass:
1. Show the pytest output (last 30 lines)
2. Report final count: X passed, 0 failed, 0 errors
3. List every file created or modified
4. List any implementation bugs discovered and fixed by tests
5. Update WALKTHROUGH.md — append a Step 10.5 section
6. Update CURRENT_TASK.md for Step 11 (Trader agent)
7. Update PROJECT_SPEC.md Section 26 to mark Step 10.5 complete

## Regression Testing (sessions 10.5b–10.5f)

After creating each new test file, run the **FULL** suite — not just the new file:

```bash
pytest tests/ -v --tb=short
```

This catches regressions introduced by new fixtures or imports,
not just the tests in the current file. Every session must end
with the full suite green.

## Per-module CURRENT_TASK.md templates

When implementing a specific test file, load only:

| Test file | Context modules to load |
|-----------|------------------------|
| conftest.py + fixtures | `test-framework.md`, `test-conftest.md`, `test-fixtures.md` |
| test_db.py | `test-framework.md`, `test-db.md` |
| test_config.py | `test-framework.md`, `test-config.md` |
| test_pipeline.py | `test-framework.md`, `test-pipeline.md` |
| test_analysts.py | `test-framework.md`, `test-analysts.md` |
| test_researchers.py | `test-framework.md`, `test-researchers.md` |
