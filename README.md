# Market Guard Python - Discord Analyst

Python-based XAUUSD/BTCUSD analysis and Discord alerts. No broker orders are sent; the system is advisory only.

## Discord connection
1. In Discord, open the server and channel where you want Market Guard reports.
2. Open **Edit Channel -> Integrations -> Webhooks -> New Webhook**.
3. Copy the Webhook URL.
4. In GitHub, open **Settings -> Secrets and variables -> Actions -> New repository secret**.
5. Set the name to `DISCORD_WEBHOOK_URL` and paste the URL as the secret value.
6. Open **Actions -> Market Guard M15 Entry + H1 ICT Monitor -> Run workflow** to test delivery.

Treat the Webhook URL like a password. Never paste it into chat or commit it to code. If exposed, rotate it in Discord and update the GitHub secret.

## Schedule
- Hourly scheduled monitoring at minute 00 UTC (minute 00 in Thailand, Asia/Bangkok).
- GitHub Actions scheduled runs can be delayed during periods of high load; the schedule is not a guaranteed real-time execution service.
- Manual workflow dispatch is also available.

## Strategy baseline
- Markets: XAUUSD and BTCUSD.
- 4H = directional bias.
- H1 = closed-candle trend alignment and ICT-inspired setup filter.
- M15 = entry search and confirmation. H1 is not the entry timeframe.
- H1 closed-candle filter: liquidity sweep/reclaim in recent closed H1 bars, directional displacement (latest H1 body >= 1.2x prior 10-bar average body), and a three-candle FVG on the latest closed H1 candle.
- M15 entry: previous closed-candle high/low break, RSI M15 confirmation; a forming M15 candle is preview only until it closes.
- SL/TP volatility calculations use M15 ATR/candle structure. TP1 1.5R and TP2 2.2R in the current baseline.
- Maximum three new plans per Bangkok calendar day; planned risk ceiling 1% per plan.

## Entry strategy skill library
See [skills/entry-trading/SKILL.md](skills/entry-trading/SKILL.md) for a structured library covering trend pullbacks, breakout/retests, channel breakouts, liquidity sweeps, FVG, order blocks, premium/discount, market structure shifts, support/resistance, range false-breaks, Bollinger mean reversion, RSI divergence, session/opening-range, VWAP, volatility expansion and candlestick triggers.

The library is a research/playbook layer. New strategy families are NOT active production filters. Each must be objectively defined, backtested with realistic costs, validated out-of-sample and paper-tested before separate approval and activation. Hard safety gates cannot be overridden by a strategy score.

## Safety and limitations
- No broker API and no automatic order placement.
- Price feed may differ from Wisdom MT5 quote, spread and execution.
- 1% is a risk ceiling, not a calculated lot size. Verify account equity, contract size and tick value for Wisdom MT5 before any manual order.
- Candle and quote freshness checks are mandatory; stale/invalid data means NO ENTRY.
- BTC new plans require an independent Binance spot cross-check; unavailable or divergent source means NO ENTRY.
- High-impact USD news blocks new plans.
- Alerts do not confirm that a broker order was opened or closed and are not broker-side stop-loss protection.
- No backtest has established a reliable win rate for this exact strategy. Historical results do not guarantee future performance.
