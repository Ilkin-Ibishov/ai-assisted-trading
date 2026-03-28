# TASK: Resolve 5 Signal-Quality Technical Debts

## Overview
Five targeted fixes that directly improve backtest reliability and signal quality. Estimated total effort: 2-3 hours. No infrastructure work, no refactoring — just the items that change trade outcomes.

| Item | ID | What | Effort |
|---|---|---|---|
| 1 | M-16 | Per-ticker trade cooldown | M |
| 2 | M-18 | Neutral-gate audit trail | S |
| 3 | D-05 | News confirmation gate for BUY | S |
| 4 | D-06 | Raise min_conviction_delta to 3 (configurable) | S |
| 5 | M-17 | Document commission model | S |

---

## PHASE 1 — CRITICAL ANALYSIS (mandatory before any code changes)

### Your Role
You have an implementation plan below. **Before writing any code, read the relevant files and critique every step.** Find what's wrong, what's missing, what will break. This plan was written by someone who cannot see the code — the actual structure may differ.

### For each of the 5 items, answer:

#### General questions (apply to all items):
1. Read the files listed. Do the file:line references in the plan match reality?
2. Is the proposed insertion point correct? Or does the code structure suggest a different location?
3. Will the change break any existing tests? Which test files need updating?
4. Are there edge cases the plan doesn't cover?
5. Is the proposed approach the simplest correct solution, or is there a better way?

#### Item-specific analysis tasks:

**Item 1 (M-16 — Trade cooldown):**
- Read `risk/risk_manager.py` — specifically `evaluate_trade()`. What parameters does it currently receive? Can it access trade history, or would that require a new parameter?
- Read `backtest/backtester.py` — how does the backtest loop track closed trades? Is there a list/dict of recent trades per ticker that `evaluate_trade()` could query?
- Read `db/db.py` — is there a function like `get_recent_trades(ticker, days)` already? Or does one need to be created?
- **Design question:** Should the cooldown be in the risk manager (pure Python, deterministic) or in the orchestrator (before LLM calls, saves cost)? The plan proposes risk manager — challenge this if the orchestrator is better.
- **Config question:** What's the right default for `min_days_between_trades`? The plan says 5. Is that too long (misses re-entry opportunities) or too short (doesn't prevent the MSFT 3-loss pattern)?

**Item 2 (M-18 — Neutral-gate audit trail):**
- Read `pipeline/orchestrator.py` — find the neutral gate (around line 162-182). What exactly is returned when the gate fires? Is there a `result` dict? What keys does it have?
- Read `db/db.py` — does `insert_trader_decision()` require fields that the neutral gate doesn't have (e.g., `agent_call_id`, `prompt_version`)? If so, what should we pass for a synthetic HOLD?
- **Question:** Should we log a full trader_decision row (with decision=HOLD, reasoning="neutral_gate") or add a separate lightweight table? What's simpler?

**Item 3 (D-05 — News confirmation gate):**
- Read `agents/trader.py` — where does the post-LLM override logic live? After the conviction delta gate?
- Read `pipeline/orchestrator.py` — how does the news analyst signal flow to the trader? Is it in the `result` dict? Or does the trader only see researcher theses?
- **Critical question:** The trader agent does NOT directly receive analyst signals — it receives researcher theses which INCORPORATE analyst signals. So where should the news gate go?
  - Option A: In `trader.py` after the LLM call — but the trader doesn't have access to `news_signal`
  - Option B: In `orchestrator.py` after `process_single_ticker()` returns — the orchestrator HAS the news signal
  - Option C: In `risk_manager.py` — but risk manager shouldn't know about analyst signals
  - Which is correct? The plan may propose the wrong location.
- **Config question:** Should this be `require_news_buy: true` (hard gate) or `news_confirmation_bonus: 0.1` (soft boost to confidence)? The plan proposes hard gate — evaluate whether a soft approach is better.

**Item 4 (D-06 — Raise conviction delta):**
- Read `config/config.yaml` — find `min_conviction_delta: 2`. Is simply changing this to 3 the entire fix?
- Read `agents/trader.py` — confirm the delta gate reads from config, not hardcoded.
- **Question:** Should we make this a config change only (trivial) or add a more nuanced rule like "delta >= 3 required when news=HOLD, delta >= 2 allowed when news=BUY"? This would combine D-05 and D-06 into a single adaptive gate.

**Item 5 (M-17 — Commission model):**
- Read `config/config.yaml` — find the `commission` key. What's the current value and any existing comments?
- Read `backtest/backtester.py` — how is commission applied? Per-side or round-trip? Percentage of notional or per-share?
- **Question:** Should we add a second config key `slippage_pct` separate from `commission_pct`, or keep the combined model and just document it?

### Phase 1 Output Format

For each item:
```
### ITEM [N]: [Title]
**Plan accuracy:** CORRECT / NEEDS ADJUSTMENT
**File references verified:** [confirmed or corrected file:line]
**Proposed insertion point:** [correct / wrong — here's where it should go]
**Edge cases found:** [list]
**Tests impacted:** [list of test files that need updates]
**Recommended approach:** [agree with plan / alternative proposal]
**Interactions with other items:** [does this item affect another item in this batch?]
```

After all 5 items:
```
### CROSS-ITEM INTERACTIONS
[Do any of these items conflict or depend on each other?]
[Should the implementation order change?]

### RECOMMENDED IMPLEMENTATION ORDER
[Ordered list with rationale]
```

**STOP after Phase 1. Wait for user review before implementing.**

---

## PHASE 2 — IMPLEMENTATION (only after Phase 1 approval)

### Item 1: Per-ticker trade cooldown (M-16)

**Config — `config/config.yaml`:**
Add under `risk:` section:
```yaml
min_days_between_trades: 5       # minimum calendar days before re-entering same ticker
cooldown_after_loss_only: true   # if true, cooldown only applies after a losing trade
```

`cooldown_after_loss_only: true` is the key design choice — we don't want to prevent re-entering a winning position. The MSFT problem was 3 consecutive losses, not 3 consecutive trades.

**Implementation — `risk/risk_manager.py`:**
In `evaluate_trade()`, add a new check (after existing checks, before approval):

```python
# Per-ticker trade cooldown
min_days = cfg["risk"].get("min_days_between_trades", 0)
if min_days > 0 and recent_trades:
    # recent_trades: list of recent closed trades for this ticker
    # Must be passed in or queried from DB
    last_trade = recent_trades[-1]  # most recent
    
    if cfg["risk"].get("cooldown_after_loss_only", True):
        # Only apply cooldown after a loss
        if last_trade["pnl_usd"] <= 0:
            days_since = (trade_date - last_trade["exit_date"]).days
            if days_since < min_days:
                return RiskDecision(approved=False, 
                    rejection_reason=f"cooldown: {days_since}d since loss on {ticker}, min={min_days}d")
    else:
        # Apply cooldown after any trade
        days_since = (trade_date - last_trade["exit_date"]).days
        if days_since < min_days:
            return RiskDecision(approved=False,
                rejection_reason=f"cooldown: {days_since}d since last trade on {ticker}, min={min_days}d")
```

**The data plumbing question:** `evaluate_trade()` needs access to recent closed trades for the ticker. Options:
- Pass `recent_trades` as a new parameter from backtester/orchestrator
- Query from DB inside evaluate_trade (breaks "pure Python, no DB" rule in CLAUDE.md)
- Pass through the orchestrator which already has DB access

**Read the code to determine the cleanest approach.** The plan suggests passing as a parameter — verify this is feasible.

**Backtester — `backtest/backtester.py`:**
The backtester tracks closed positions. Before calling `evaluate_trade()`, extract recent trades for the ticker and pass them in.

**Tests:**
```python
def test_cooldown_blocks_reentry_after_loss():
    """Trade lost money 2 days ago, min_days=5 → blocked."""

def test_cooldown_allows_reentry_after_win():
    """Trade won money 2 days ago, cooldown_after_loss_only=true → allowed."""

def test_cooldown_expired_allows_reentry():
    """Trade lost 6 days ago, min_days=5 → allowed."""

def test_cooldown_disabled_when_zero():
    """min_days_between_trades=0 → no cooldown applied."""

def test_cooldown_after_loss_only_false():
    """cooldown_after_loss_only=false → blocks even after win."""
```

---

### Item 2: Neutral-gate audit trail (M-18)

**Implementation — `pipeline/orchestrator.py`:**
In the neutral gate block (where all 3 analysts = 0 and the function returns early), add a `insert_trader_decision()` call BEFORE returning:

```python
if all_neutral:
    log.info("All 3 analyst signals are 0 for %s on %s — neutral gate", ticker, trade_date)
    
    # Log synthetic HOLD for audit trail
    trader_decision_id = db.insert_trader_decision(
        ticker=ticker,
        trade_date=trade_date,
        decision="HOLD",
        confidence=0.0,
        primary_reason="Neutral signal gate: all 3 analysts returned signal=0",
        hold_days=0,
        reasoning="GATED: news=0, technical=0, fundamentals=0. No researchers or trader called.",
        market_regime=regime,
        bull_conviction=0,
        bear_conviction=0,
        prompt_version="neutral_gate",
        agent_call_id=None,
    )
    
    result["trader_decision_id"] = trader_decision_id
    result["skipped_reason"] = "neutral_gate"
    return result
```

**Verify:** Check what `insert_trader_decision()` actually requires. Some fields may be NOT NULL. Adapt accordingly.

**Tests:**
```python
def test_neutral_gate_logs_trader_decision():
    """When all analysts return 0, a HOLD trader_decision row is created."""
    # Mock all 3 analysts to signal=0
    # Run orchestrator
    # Query trader_decisions table
    # Assert row exists with decision=HOLD, reasoning contains "neutral_gate"

def test_neutral_gate_decision_has_regime():
    """Neutral gate HOLD row includes current market_regime."""
```

---

### Item 3: News confirmation gate (D-05)

**Config — `config/config.yaml`:**
Add under `risk:` section:
```yaml
require_news_confirmation: true   # if true, BUY requires news_signal=1
```

**Implementation location — determine in Phase 1.**
The news signal needs to be checked AFTER the trader produces a BUY decision but BEFORE the trade is approved. The most likely correct location is in the orchestrator, where both the trader decision and the analyst signals are available.

```python
# In orchestrator, after trader returns BUY decision:
if decision == "BUY" and cfg["risk"].get("require_news_confirmation", False):
    news_signal = news_output.signal  # from the analyst stage
    if news_signal != 1:
        log.info("News confirmation gate: news_signal=%d != 1, overriding BUY to HOLD for %s %s",
                 news_signal, ticker, trade_date)
        decision = "HOLD"
        # Update the result dict accordingly
```

**Tests:**
```python
def test_news_gate_blocks_buy_when_news_hold():
    """news_signal=0, trader says BUY → overridden to HOLD."""

def test_news_gate_allows_buy_when_news_buy():
    """news_signal=1, trader says BUY → BUY passes through."""

def test_news_gate_disabled_by_config():
    """require_news_confirmation=false → BUY passes regardless of news."""

def test_news_gate_does_not_affect_hold():
    """Trader says HOLD → not affected by news gate (gate only triggers on BUY)."""
```

---

### Item 4: Raise min_conviction_delta (D-06)

**Config — `config/config.yaml`:**
Change:
```yaml
min_conviction_delta: 3    # was 2
```

That's it — if the delta gate already reads from config (verify in Phase 1).

**BUT** — consider the adaptive approach instead:
```yaml
min_conviction_delta: 2              # base threshold
min_conviction_delta_no_news: 3      # stricter when news_signal != 1
```

This combines D-05 and D-06 elegantly: when news confirms, delta=2 is enough. When news is neutral, require delta=3. This avoids the binary news gate and uses a graduated approach instead.

**If the adaptive approach is better, Item 3 becomes unnecessary as a separate gate.** The Phase 1 analysis should determine which design is superior.

**Tests:**
```python
def test_delta_3_blocks_delta_2():
    """With min_conviction_delta=3, bull=7 bear=5 (delta=2) → HOLD."""

def test_delta_3_allows_delta_3():
    """With min_conviction_delta=3, bull=8 bear=5 (delta=3) → BUY passes."""
```

---

### Item 5: Document commission model (M-17)

**No code changes.** Documentation only.

**config/config.yaml:**
Add comments around the commission key:
```yaml
# Commission model: percentage of trade notional per side.
# 0.5% represents a COMBINED estimate of:
#   - Broker commission (Alpaca paper: 0%, IBKR live: ~0.01%)
#   - Bid-ask spread (~0.05-0.10% for large-cap stocks)
#   - Slippage from order execution delay (~0.05-0.20%)
# This is intentionally conservative for backtesting.
# For paper trading comparison, set to 0.001 (0.1%) or 0.0.
# For live IBKR trading, set to 0.002 (0.2%) as a reasonable estimate.
commission: 0.005
```

**context/risk_manager.md:**
Add a section documenting the commission model and its impact on P&L interpretation.

**TECHNICAL_DEBT.md:**
Update M-17 status to Resolved.

---

## Post-Implementation

### Run tests:
```bash
pytest tests/ -v --tb=short
```
All must pass. Report count.

### Session-end checklist:
1. List every file created or modified
2. Update TECHNICAL_DEBT.md statuses:
   - M-16 → Resolved
   - M-17 → Resolved
   - M-18 → Resolved
   - D-05 → Resolved (or merged into adaptive delta if that approach wins)
   - D-06 → Resolved
3. Update context/risk_manager.md — document cooldown, news gate, delta change
4. Update context/agents.md — document news confirmation behavior
5. Append to changes_log.md with real timestamp
6. Append to WALKTHROUGH.md
7. **Do NOT run the backtest** — that happens after review
