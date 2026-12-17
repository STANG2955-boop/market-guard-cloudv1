# Market Guard Cloud v1

Free-first, read-only Telegram market-analysis bot for XAUUSD, EURUSD and BTCUSD.

## Current features
- Reads public Biquote market data and OHLC candles without an API key.
- Uses closed candles only: 4H trend, 1H confirmation, 15M setup.
- Sends a Thai report daily at 09:17 Asia/Bangkok.
- Shows indicative Entry, SL, TP1 and TP2 only when strict conditions align; otherwise says WAIT.
- No broker login, no MT5 credentials, no automatic trade execution.

## Setup
1. In GitHub repository Settings → Secrets and variables → Actions, add:
   - `TELEGRAM_BOT_TOKEN`: token from BotFather.
   - `TELEGRAM_CHAT_ID`: destination chat/group ID.
2. Give the existing bot permission to post in that chat.
3. Open Actions → Market Guard Daily Analysis → Run workflow for a manual test.

## Data and risk
Biquote's public API is used without an API key. Its prices are indicative and may not match Wisdom MT5 bid/ask, spread, contract size or execution. Verify every level in Wisdom MT5 before considering a trade.

The bot does not calculate lot size because account equity and Wisdom contract specifications are not configured. Risk should be capped at 0.5–1% of equity per trade. A 50–60% win rate is a research objective, not a promise.

## Limitations
This initial version sends one daily report. It does not yet persist or monitor active trade plans, so intraday entry-trigger, TP-hit and SL-hit alerts are not implemented. It also has not yet been backtested or validated against Wisdom MT5 quotes. Use demo trading and review signal history before risking capital.
