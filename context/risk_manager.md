# CONTEXT: Risk Manager
# Load this module when working on: risk/risk_manager.py, position sizing,
# stop-loss logic, kill switch, or any code that approves/rejects trades.

## CRITICAL RULE — READ FIRST
The risk manager is pure Python. It contains ZERO LLM calls.
No anthropic import. No Claude API. Hard rules only.
If you find yourself writing an LLM call in risk_manager.py, stop immediately.

---

## Market Regime (deterministic, computed from SPY/VIX — not LLM)
- BULL: SPY > SMA200 AND VIX < 20
- BEAR: SPY < SMA200 AND VIX > 20
- NEUTRAL: everything else

---

## Config-Driven Parameters (no hardcoded thresholds)
All risk parameters are read from `config/config.yaml`:
- **`risk` section**: `max_position_pct`, `max_portfolio_exposure`, `stop_loss_pct`,
  `kill_switch_drawdown`, `earnings_proximity_days`, `earnings_size_reduction`,
  `min_conviction_to_trade`, `min_conviction_delta`, `long_only`,
  `atr_stop_multiplier`, `atr_stop_min_pct`, `atr_stop_max_pct`, `atr_stop_enabled`.
- **`conviction_sizing` section**: `high_threshold`, `high_pct`,
  `medium_threshold`, `medium_pct`, `low_pct`.

The Python code never hardcodes numeric thresholds — it always uses these config values.

## Position Sizing Functions
```python
def position_pct(conviction: int) -> float:
    cfg = load_config()
    sizing = cfg["conviction_sizing"]
    if conviction >= sizing["high_threshold"]:
        return sizing["high_pct"]
    if conviction >= sizing["medium_threshold"]:
        return sizing["medium_pct"]
    return sizing["low_pct"]

def calculate_shares(
    conviction: int,
    portfolio_value: float,
    price: float,
    *,
    earnings_near: bool = False,
) -> int:
    cfg = load_config()
    base_pct = position_pct(conviction)
    if earnings_near:
        base_pct *= cfg["risk"]["earnings_size_reduction"]
    max_pct = cfg["risk"]["max_position_pct"]
    base_pct = min(base_pct, max_pct)
    dollar_size = portfolio_value * base_pct
    if price <= 0:
        return 1
    return max(1, int(dollar_size / price))
```

## Trade Approval Logic (`evaluate_trade`)
```python
@dataclass
class RiskDecision:
    approved: bool
    rejection_reason: str | None
    approved_shares: int | None
    stop_price: float | None
    notes: str

def evaluate_trade(
    decision_str: str,            # "BUY" | "SELL" | "HOLD"
    ticker: str,
    portfolio: PortfolioState,
    open_positions: list[dict],
    entry_price: float,
    conviction: int,
    *,
    earnings_near: bool = False,
    long_only: bool | None = None,
    trade_date: str | None = None,
) -> RiskDecision:
    # 1. Kill switch active? → reject
    # 2. Decision is HOLD? → reject (no trade needed)
    # 3. Long-only mode blocks SELL? → reject
    # 4. Conviction < risk['min_conviction_to_trade']? → reject
    # 5. Already holding this ticker? → reject
    # 6. Compute shares via calculate_shares()
    # 7. Would projected exposure exceed risk['max_portfolio_exposure']? → reject
    # 8. Compute ATR stop if trade_date provided and atr_stop_enabled
    # 9. Otherwise approve with:
    #    - approved_shares
    #    - stop_price (ATR-based or fixed stop_loss_pct fallback)
    #    - notes summarising conviction, earnings_near flag, and size
```

## ATR-Based Stop-Loss (`calculate_stop_price`)
```python
def calculate_stop_price(
    entry_price: float,
    ticker: str,
    trade_date: str,
    direction: str,
    *,
    ohlcv_df: pd.DataFrame | None = None,
) -> float | None:
    # Uses TA-Lib ATR14 × risk.atr_stop_multiplier (default 2.5)
    # Clamped to [atr_stop_min_pct, atr_stop_max_pct] of entry (3%-10%)
    # BUY: stop below entry; SELL: stop above entry
    # Returns None when ATR unavailable → caller falls back to fixed stop_loss_pct
    # Controlled by risk.atr_stop_enabled config flag
```

## Stop-Loss Monitoring (`check_stop_losses`)
```python
def check_stop_losses(
    positions: list[dict],
    current_prices: dict[str, float],
) -> list[str]:
    # positions: each dict contains at least
    #   {"ticker": str, "entry_price": float, "stop_price": float}
    # For long positions (stop_price < entry_price):
    #   trigger when current_price <= stop_price
    # For short positions (stop_price > entry_price):
    #   trigger when current_price >= stop_price
    # Returns list of tickers that have breached their stop.
```

The execution layer is responsible for actually closing positions once a ticker
is returned from `check_stop_losses`.

## Kill Switch (`check_kill_switch` and `reset_kill_switch`)
```python
def check_kill_switch(
    portfolio_value: float,
    peak_portfolio_value: float,
) -> bool:
    cfg = load_config()
    threshold = cfg["risk"]["kill_switch_drawdown"]
    # drawdown = (portfolio_value - peak_portfolio_value) / peak_portfolio_value
    # If drawdown <= -threshold → log.critical(...) and return True
    # Otherwise return False

def reset_kill_switch(*, confirmed: bool = False) -> bool:
    # Returns False unless confirmed=True is passed.
    # Does NOT itself persist any state; caller is responsible.
```

Kill switch state is carried on `PortfolioState.kill_switch_active` and/or in the
database; `risk_manager.py` only computes when it should be flipped and logs.

## PortfolioState Data Contract
```python
@dataclass
class PortfolioState:
    total_value: float
    cash: float
    invested: float
    peak_value: float      # for drawdown calculation
    open_positions: int
    kill_switch_active: bool
```
