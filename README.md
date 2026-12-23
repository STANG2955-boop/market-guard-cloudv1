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
- One primary workflow checks charts approximately every 5 minutes, Monday-Friday from 09:00 to 17:55 Asia/Bangkok (UTC+7).
- The 09:37 ICT check remains an explicit schedule; 13:00 and 17:00 are included in the five-minute cycle.
- Discord receives only newly confirmed entry setups and plan-state events (Entry observed, TP1, TP2, SL, expiry). WAIT/REJECTED scans do not generate routine messages.
- A notification record is written to `state/active_plans.json` only after Discord accepts the message. It stores the event key, sent time, delivery response and signal details to reduce duplicate alerts and preserve an audit trail.
- Push events run syntax and unit tests only; they do not send market reports. Manual dispatch is also restricted by the same weekday 09:00-17:55 ICT guard.
- GitHub Actions cron is best-effort and may be delayed or skipped. Five-minute checks are not a guaranteed real-time or broker-side monitor.

## Strategy baseline
- Markets: XAUUSD and BTCUSD; no broker order placement.
- H4 = directional bias; H1 = closed-candle trend alignment and ICT-inspired sweep/reclaim, displacement and FVG checks.
- M15 = closed-candle Breakout-Retest or EMA20 Pullback setup; forming candles remain preview-only.
- M5 = final close-confirmation: break of the previous three M5 bars, aligned with the M15 setup level and closing at/after the M15 confirmation.
- Entry quality gates: spread <= 0.12 M15 ATR; current quote must not be more than 0.50 M15 ATR from the M15 confirmation close; SL distance <= 2.50 M15 ATR.
- Profit-space gate: nearest confirmed H1 opposing pivot must leave at least 1.80R of room. TP1 = 1.50R; TP2 is capped at the lesser of 2.20R or 90% of that available room.
- RSI M15 confirmation remains in place. Maximum three new plans per Bangkok calendar day; planned risk ceiling 1% per plan.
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
