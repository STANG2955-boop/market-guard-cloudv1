# Market Guard Python - Discord Analyst

Python-based XAUUSD/BTCUSD analysis and Discord webhook alerts. No Cloudflare deployment is required and the system never sends broker orders.

## Discord connection
1. In Discord, open the server and channel where you want Market Guard reports.
2. Open **Edit Channel -> Integrations -> Webhooks -> New Webhook** (server permissions may be required).
3. Name the webhook (for example, Market Guard), select the destination channel, and copy its Webhook URL.
4. In GitHub, open **Settings -> Secrets and variables -> Actions -> New repository secret**.
5. Set the name to `DISCORD_WEBHOOK_URL` and paste the Webhook URL as the secret value.
6. Save, then open **Actions -> Market Guard 3x Daily Monitor -> Run workflow** to test delivery.

Treat the Webhook URL like a password. Do not paste it into chat, commit it to code, or publish it. If it is exposed, delete/rotate the webhook in Discord and update the GitHub secret. The workflow does not need Telegram Bot Token or Chat ID.

## Schedule
- 09:37, 13:00 and 17:00 Asia/Bangkok via GitHub Actions.
- Manual run is also available from Actions.
- No overnight scan.

## Strategy settings
- Markets: XAUUSD and BTCUSD.
- Timeframes: 4H trend, 1H confirmation, 15M setup.
- Closed candles only; maximum planned risk ceiling 1% per trade.
- No forced daily trades; maximum three new plans per Bangkok day.
- Discord reports include Entry, SL, TP1 and TP2 when a valid setup exists. Long reports are split into multiple Discord messages to stay below message-size limits.

## Safety and limitations
- No broker API and no automatic order placement.
- Price feed may differ from Wisdom MT5 quote, spread and execution.
- 1% is a risk ceiling, not a calculated lot size. Verify equity, contract size and tick value for Wisdom MT5 before entering any trade.
- Three scheduled scans per day can miss intraday touches; GitHub Actions can be delayed. Alerts are not broker-side stop-loss protection.
- No backtest has established a 50-60% win rate; demo-test and journal signals first.
