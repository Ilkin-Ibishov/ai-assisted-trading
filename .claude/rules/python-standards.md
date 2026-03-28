# Python Standards
# applies to: **/*.py
# Source: mirrors .cursor/rules/python-standards.mdc

## Always
- Python 3.11+ syntax (match statements, `X | Y` union types, zoneinfo)
- Type hints on every function signature
- Docstrings for every class and public function
- Wrap all external API calls (Claude, Alpaca, yfinance) in try/except
- Log errors with `log.error()`, warnings with `log.warning()` — never swallow silently
- Return structured results, never raw strings from agent functions
- Use `pathlib.Path` for all file paths, never `os.path` string concatenation

## Never
- Hardcode API keys, model strings, ticker lists, or numeric thresholds
- Use `print()` for operational output — use the `logging` module
- Write bare `except:` — always catch specific exception types
- Create global mutable state
- Skip writing the Definition of Done test at the end of each task

## Example — error handling pattern
```python
# correct
try:
    response = client.messages.create(...)
except anthropic.APIError as exc:
    log.error("Claude API call failed for %s: %s", ticker, exc)
    raise

# wrong — bare except, print, swallowed error
try:
    response = client.messages.create(...)
except:
    print("error")
```
