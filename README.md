# Market Guard Python - Discord Analyst

Python-based XAUUSD/BTCUSD analysis and Discord webhook alerts. No Cloudflare deployment is required and the system never sends broker orders.

## Discord connection
1. In Discord, open the server and channel where you want Market Guard reports.
2. Open **Edit Channel -> Integrations -> Webhooks -> New Webhook** (server permissions may be required).
3. Name the webhook (for example, Market Guard), select the destination channel, and copy its Webhook URL.
4. In GitHub, open **Settings -> Secrets and variables -> Actions -> New repository secret**.
5. Set the name to `DISCORD_WEBHOOK_URL` and paste the Webhook URL as the secret value.
6. Save, then open **Actions -> Market Guard M15 Entry + H1 ICT Monitor -> Run workflow** to test delivery.

Treat the Webhook URL like a password. Do not paste it into chat, commit it to code, or publish it. If it is exposed, delete/rotate the webhook in Discord and update the GitHub secret. The workflow does not need Telegram Bot Token or Chat ID.

## Schedule
- 09:37, 13:00 and 17:00 Asia/Bangkok via GitHub Actions.
- Manual run is also available from Actions.
- No overnight scan.

## Strategy settings
- Markets: XAUUSD and BTCUSD.
- Timeframes: 4H directional bias; H1 is the hourly ICT filter; M15 remains the entry-search timeframe.
- ICT-inspired H1 checklist is evaluated only from closed H1 candles: liquidity sweep and reclaim in the latest five closed H1 candles, directional displacement (latest H1 candle body >= 1.2x the prior 10-candle average body), and a three-candle Fair Value Gap (FVG) on the latest closed H1 candle.
- M15 finds the entry using the previous closed-candle high/low breakout and RSI M15; SL/TP volatility calculations remain based on M15 candles. A forming M15 break is preview-only until that candle closes.
- Closed H1 confirmation + M15 entry confirmation; maximum planned risk ceiling 1% per trade.
- No forced daily trades; maximum three new plans per Bangkok day.
- Discord reports include Entry, SL, TP1 and TP2 when a valid setup exists. Long reports are split into multiple Discord messages to stay below message-size limits.

## Safety and limitations
- No broker API and no automatic order placement.
- Price feed may differ from Wisdom MT5 quote, spread and execution.
- 1% is a risk ceiling, not a calculated lot size. Verify equity, contract size and tick value for Wisdom MT5 before entering any trade.
- Scheduled reports: 09:37, 13:00 and 17:00 Asia/Bangkok. These are three daily report runs, not continuous hourly polling; the H1 filter uses the latest closed hourly candle at each run.
- ICT checks are explicit mechanical approximations, not a full discretionary ICT read (e.g. premium/discount, dealing range, session context, order-block validation and news narrative are not yet modeled). Three daily scans can miss intraday touches; GitHub Actions can be delayed. Alerts are not broker-side stop-loss protection.
- No backtest has established a 50-60% win rate; demo-test and journal signals first.
