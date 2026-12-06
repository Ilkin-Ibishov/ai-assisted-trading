# Claude Paper Desk — session playbook

Every scheduled session follows this file exactly. Consistency is the point: the
desk is a forward test of Claude-as-trader under the system's own risk rules, so
the process must not drift from day to day. Rules are changed only by Ilkin.

## Fixed facts

| Item | Value |
|---|---|
| Machine | Ilkin's Windows PC, through the Desktop Commander tools (`start_process`, shell `powershell.exe`) |
| Repo (git worktree, branch `desk/claude-paper`) | `C:\Programming\desk` |
| Python | `C:\Programming\ai-assisted-trading\.venv\Scripts\python.exe` |
| State (ledger, snapshots, decisions, journal) | `C:\Programming\desk\desk\state\` — **never delete, move or git-clean** |
| Dashboard CSVs | `C:\Programming\desk\desk\out\` |
| Dashboard | Data artifact slug `0c1cf8e4-fa90-4d3d-b6fc-df973bedea16` — https://claude.ai/artifact/2VkpqoJShxzkQzZNUvdnpD |
| Dataset ids → files | `equity`, `positions`, `trades`, `decisions`, `pending`, `no_veto_trades`, `signals`, `crypto_equity`, `crypto_trades`, `crypto_positions`, `crypto_blocks` → `<id>.csv` |
| Capital / universe | $10,000 virtual; the 20 tickers in `config/config.yaml` |
| Language for reports | Azerbaijani, address the user as "Ilkin" |

Every command: `cd C:\Programming\desk; $env:PYTHONIOENCODING='utf-8'; & <python> -m desk.session <cmd>`.

## Steps

On **Saturday and Sunday** (no US session) do only step 1, the crypto steps C1–C3, step 6 and step 7.

1. **Update code.** `git pull --ff-only`. If it fails, continue on the current code and mention it.
2. **Prepare.** `desk.session prepare` → prints the snapshot (as-of close, regime, account, 20-ticker table,
   open positions, recent closed trades). It fills yesterday's orders at today's open and applies exits.
   On a data error, wait 2 minutes and retry once; if it still fails, skip to step 7 and report.
3. **No new bar?** If "Processed bars: none" and a `decisions_<as_of>.json` already exists (holiday), make no
   new decisions: go to step 6.
4. **Research and decide** (budget: at most ~8 web searches).
   - **Held positions:** one news search each. `EXIT` only if new information breaks the written thesis —
     never because of price noise (stops and time exits are mechanical).
   - **Screen** tickers not held or pending: close above SMA50 and SMA200, RSI 40–70, ATR% ≤ 5%.
     Rank by 60-day return minus SPY's; research the top 5 (plus any ticker with a major news move).
   - **Per candidate**, one search `"<TICKER> stock news <Month YYYY>"`. Note any earnings report or binary
     event within 7 trading days.
   - **Analysts:** `technical`, `news`, `fundamentals`, each `{signal: -1|0|1, confidence: 0.3–0.9, note}`.
     Be honest even when a signal will trigger a veto: the no-veto book exists to measure the vetoes.
   - **Conviction:** start at 5; +1 for each analyst at +1 with confidence ≥ 0.6; −1 for each at −1 with
     confidence ≥ 0.6; −1 if RSI > 70; cap at 9. Earnings or a binary event within 7 trading days → `HOLD`.
     `BUY` only at conviction ≥ 6, at most 3 BUYs per session. `hold_days` 3–10 (default 5; 7–10 for a
     strong, low-volatility trend).
   - Use only information published before now. Write `bull_case`, `bear_case`, `thesis` (one sentence
     each) and `sources` (the URLs actually read).
   - Save as `desk\state\decisions_<as_of>.json`, same schema as `decisions_2026-12-04.json`
     (`as_of`, `session_notes`, `decisions[]`). Record HOLDs for every researched ticker.
5. **Apply.** `desk.session decide desk\state\decisions_<as_of>.json`, then `desk.session export`.

### Crypto desk (every day)

The crypto desk runs by itself every hour (Windows task `ClaudeCryptoPaperDesk` → `desk.crypto run`):
$100 virtual Binance spot, long only, 10 coins, 1h Donchian 120/24, max 5 positions of 1/5 equity,
0.1% fee + 0.05% slippage per side. Book `rules` trades every signal; book `claude` skips entries on coins
you block. Your only lever is the block list — it measures whether your judgment beats the rule.

- **C1.** `desk.crypto run`, then `desk.crypto status` (books, BTC buy & hold, each coin's distance to its
  entry and exit levels, active blocks).
- **C2.** Research at most 2 web searches (market-wide crypto news first; then any coin within ~5% of its
  entry level or with a major event: hack, delisting, unlock, lawsuit, depeg). Block a coin only for a
  concrete, dated reason that makes a breakout likely to fail in the next 24–72h (event risk, exploit,
  delisting, regulator action, token unlock). Never block for price action alone — that is the rule's job.
  Write `desk\state\crypto_filter_<YYYY-MM-DD>.json`:
  `{"notes": "...", "blocks": [{"symbol": "SOLUSDT", "hours": 24, "reason": "...", "source": "https://..."}]}`
  (empty `blocks` is a valid, common answer), then `desk.crypto filter <file>`.
- **C3.** `desk.crypto export`.
6. **Refresh the dashboard.**
   1. Get the CSVs (seven desk files on weekdays, plus the four `crypto_*` files every day) into this session's own disk: `device_stage_files` on
      `C:\Programming\desk\desk\out\<id>.csv` if that folder is connected; otherwise read them with
      `read_multiple_files` and write each one verbatim with the Write tool to `/home/claude/desk_out/<id>.csv`.
   2. `upload_asset` them to the dashboard slug (at most 10 files per call).
   3. For each dataset: `db_get datasets/<id>` (note `version` and the old `source.url`), then `db_write`
      `update` with `{source: {url: <new url>}, updated: {at: <current_time ISO>, by: "Claude paper desk session"}}`
      and `ifVersion`. One `db_write` at a time.
   4. `delete_asset` each old asset id (the 32 characters after `/_blob/`) that no dataset uses any more.
7. **Journal and report.**
   - Append to `desk\state\journal.md`: date, what was filled/exited and why, and one concrete lesson
     (a decision that looks wrong in hindsight, a data problem, a rule that fired oddly).
   - On Fridays also review the week: closed trades, veto value (portfolio vs no-veto book), and write up
     to 3 improvement hypotheses. **Do not change rules, thresholds or code mid-test** — propose them.
   - Send Ilkin one `SendUserMessage` (≤ 8 lines, Azerbaijani): as-of date, regime, equity vs SPY, veto value,
     today's fills/exits/new orders/vetoes, crypto books vs BTC and any blocks, the lesson, and the dashboard link.

## Checkpoint

After 20 closed trades or 6 weeks (whichever is first), report: return vs SPY, win rate, average trade,
veto value, and whether the desk shows any evidence of edge. Recommend continue, change, or stop.

Crypto: compare with the pre-registered expectation (`C:\Programming\edge-lab\edge_lab\results\crypto_expectation.md`,
also the dashboard's `crypto_expectation` dataset: ~6 trades/week, win 36.5%, PF 1.27, Sharpe 0.44, MaxDD −39%). After 30 closed `rules` trades, or 8 weeks: rules vs BTC buy & hold, rules vs
the expectation, and claude vs rules (did the blocks help?).
