# Market Guard Python - Discord Analyst

Python-based XAUUSD/BTCUSD analysis and Discord alerts. No broker orders are sent; the system is advisory only.

## Discord connection
1. In Discord, open the server and channel where you want Market Guard reports.
2. Open **Edit Channel -> Integrations -> Webhooks -> New Webhook**.
3. Copy the Webhook URL.
4. In GitHub, open **Settings -> Secrets and variables -> Actions -> New repository secret**.
5. Set the name to `DISCORD_WEBHOOK_URL` and paste the URL as the secret value.
6. To test delivery manually, open **Actions -> Market Guard Code Validation -> Run workflow**, enable `test_discord`, then run it. This sends one clearly labeled transport test only; it does not scan the market or create a trade plan.

Treat the Webhook URL like a password. Never paste it into chat or commit it to code. If exposed, rotate it in Discord and update the GitHub secret.

## Schedule and notification behavior
- One primary runtime is invoked every 5 minutes, all week. The five-minute heartbeat checks fresh quotes and the independent M5 trend when no plan is open.
- Full H4/H1/M15 setup analysis runs on 15-minute boundaries, Monday-Friday from 09:00 until before 17:00 Asia/Bangkok (UTC+7). A final status-only summary is allowed in the 17:00-17:14 slot to tolerate delayed Actions starts; it can never create a new plan. No new plans are created at or after 17:00 or on weekends.
- Only one XAUUSD/BTCUSD plan may be open at a time. While a plan is PENDING, ACTIVE or TP1_HIT, new chart analysis is paused and the existing plan is monitored every 5 minutes.
- Existing plans continue to be monitored after 17:00 and on weekends until terminal status. A pending plan created before 17:00 may still activate after-hours, subject to the USD news guard; no new plan is created.
- After all plans reach a terminal status, the workflow waits 15 full minutes before allowing the next analysis cycle.
- Discord receives newly confirmed entry setups and plan-state events (Entry observed, TP1, TP2, SL, expiry), plus one NO ENTRY/WAIT report per full analysis cycle with the latest available quote and reasons. The 17:00 final cycle is status-only.
- Two alert classes are kept separate: REAL-TIME BUY/SELL requires the full H4/H1 ICT + closed-M15 setup + closed-M5 confirmation and risk/reward gates; LIMIT IDEA is an advance EMA20 pullback level from closed M15 data, with its own SL/TP and a per-level idempotency key. LIMIT IDEA is analysis only, not a broker pending order, and is explicitly labeled higher risk because price may never touch the level or may reverse after touching it. News blocks, stale data, BTC source conflict, and the final 17:00 status-only slot suppress new limit ideas.
- A notification record is written to `state/active_plans.json` only after Discord accepts the message. Delivery logs include HTTP status and measured Discord transport latency.
- Push events run syntax and unit tests only; they do not send market reports. Manual dispatch follows the same entry-window and plan-monitoring rules.
- GitHub Actions cron is best-effort and may be delayed or skipped. Five-minute checks are not guaranteed real-time or broker-side protection.

## Strategy baseline
- Markets: XAUUSD and BTCUSD; no broker order placement.
- H4 = directional bias; H1 = closed-candle trend alignment and ICT-inspired sweep/reclaim, displacement and FVG checks.
- M15 = closed-candle Breakout-Retest or EMA20 Pullback setup; forming candles remain preview-only.
- M5 = final close-confirmation: break of the previous three M5 bars, aligned with the M15 setup level and closing at/after the M15 confirmation.
- Entry quality gates: spread <= 0.12 M15 ATR; current quote must not be more than 0.50 M15 ATR from the M15 confirmation close; SL distance <= 2.50 M15 ATR.
- Profit-space gate: nearest confirmed H1 opposing pivot must leave at least 1.80R of room. TP1 = 1.50R; TP2 is capped at the lesser of 2.20R or 90% of that available room.
- RSI M15 confirmation remains in place. No arbitrary daily plan cap; the global one-plan-at-a-time lock and 15-minute post-close cooldown govern new cycles. Planned risk ceiling 1% per plan.
- These thresholds are conservative screening rules, not a measured win probability or proof of profitability. They must be evaluated with realistic spread/slippage and forward-tested before increasing risk.

## Entry strategy skill library
See [skills/entry-trading/SKILL.md](skills/entry-trading/SKILL.md) for a structured library covering trend pullbacks, breakout/retests, channel breakouts, liquidity sweeps, FVG, order blocks, premium/discount, market structure shifts, support/resistance, range false-breaks, Bollinger mean reversion, RSI divergence, session/opening-range, VWAP, volatility expansion and candlestick triggers.

The library is a research/playbook layer. New strategy families are NOT active production filters. Each must be objectively defined, backtested with realistic costs, validated out-of-sample and paper-tested before separate approval and activation. Hard safety gates cannot be overridden by a strategy score.

## Safety and limitations
- No broker API and no automatic order placement.
- Price feed may differ from Wisdom MT5 quote, spread and execution.
- 1% is a risk ceiling, not a calculated lot size. Verify account equity, contract size and tick value for Wisdom MT5 before any manual order.
- Candle and quote freshness checks are mandatory; stale/invalid data means NO ENTRY.
- BTC new plans require an independent Binance spot cross-check; unavailable or divergent source means NO ENTRY.
- High-impact USD news keeps the original event-time window: an exact-time event is blocked when its time falls between now minus 15 minutes and now plus 30 minutes (30 minutes before through 15 minutes after the event). If the calendar cannot be verified, new/pending entries are paused; active plans continue SL/TP monitoring.
- Alerts do not confirm that a broker order was opened or closed and are not broker-side stop-loss protection.
- No backtest has established a reliable win rate for this exact strategy. Historical results do not guarantee future performance.
