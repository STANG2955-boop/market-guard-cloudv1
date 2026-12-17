# Market Guard Python - Telegram Analyst

Python-based XAUUSD/BTCUSD analysis and Telegram alerts. No Cloudflare deployment is required and the system never sends broker orders.

## Schedule
- 09:37, 13:00 and 17:00 Asia/Bangkok via GitHub Actions.
- Manual run is also available from Actions.
- No overnight scan.

## Telegram connection (fix "400 chat not found")
1. Open the exact Telegram bot whose token is stored as GitHub Secret `TELEGRAM_BOT_TOKEN`.
2. Press **Start** or send `/start` in its private chat.
3. Download `telegram_setup.py` from this repository and run it locally with Python 3:
   `python telegram_setup.py`
4. Paste the bot token when prompted. Input is hidden; the script does not save or print the token.
5. Copy the displayed private-chat ID into GitHub Settings -> Secrets and variables -> Actions -> `TELEGRAM_CHAT_ID`.
6. Confirm `TELEGRAM_BOT_TOKEN` is the token for that same bot. Re-run the workflow manually.

For a group: add the bot to the group, send `/start` or a message in that group, then run the helper again and use the negative group ID it displays. Do not publish either secret. If the helper reports a webhook conflict, disconnect the existing webhook before using getUpdates; do not share the token.

## Strategy settings
- Markets: XAUUSD and BTCUSD.
- Timeframes: 4H trend, 1H confirmation, 15M setup.
- Closed candles only; maximum planned risk ceiling 1% per trade.
- No forced daily trades; maximum three new plans per Bangkok day.
- Telegram reports include Entry, SL, TP1 and TP2 when a valid setup exists.

## Safety and limitations
- No broker API and no automatic order placement.
- Price feed may differ from Wisdom MT5 quote, spread and execution.
- 1% is a risk ceiling, not a calculated lot size. Verify equity, contract size and tick value for Wisdom MT5 before entering any trade.
- Three scheduled scans per day can miss intraday touches; GitHub Actions can be delayed. Alerts are not broker-side stop-loss protection.
- No backtest has established a 50-60% win rate; demo-test and journal signals first.
