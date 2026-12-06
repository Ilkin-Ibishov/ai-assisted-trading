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
| Dataset ids → files | `equity`, `positions`, `trades`, `decisions`, `pending`, `no_veto_trades` → `<id>.csv` |
| Capital / universe | $10,000 virtual; the 20 tickers in `config/config.yaml` |
| Language for reports | Azerbaijani, address the user as "Ilkin" |

Every command: `cd C:\Programming\desk; $env:PYTHONIOENCODING='utf-8'; & <python> -m desk.session <cmd>`.

## Steps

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
6. **Refresh the dashboard.**
   1. Get the six CSVs into this session's own disk: `device_stage_files` on
      `C:\Programming\desk\desk\out\<id>.csv` if that folder is connected; otherwise read them with
      `read_multiple_files` and write each one verbatim with the Write tool to `/home/claude/desk_out/<id>.csv`.
   2. `upload_asset` all six to the dashboard slug.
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
     today's fills/exits/new orders/vetoes, the lesson, and the dashboard link.

## Checkpoint

After 20 closed trades or 6 weeks (whichever is first), report: return vs SPY, win rate, average trade,
veto value, and whether the desk shows any evidence of edge. Recommend continue, change, or stop.
