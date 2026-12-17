# Market Guard Cloud v2

Free-first Telegram chart analyst and trade-plan monitor. It never sends broker orders.

## Configuration
- Markets: XAUUSD and BTCUSD only.
- Monitoring: 09:37, 13:00 and 17:00 Asia/Bangkok, every day. No night scan.
- Risk policy: maximum planned risk is 1% of account equity per trade. Lot size is deliberately not calculated until account equity and Wisdom MT5 contract/tick specifications are supplied and verified.
- Timeframes: 4H trend, 1H confirmation, 15M setup.
- Signals use closed candles only.

## Telegram setup
Add repository Actions secrets:
- TELEGRAM_BOT_TOKEN
- TELEGRAM_CHAT_ID

Then run Actions -> Market Guard 3x Daily Monitor -> Run workflow.

## Monitoring behavior
- One tracked plan per symbol at a time.
- A new plan is PENDING until a later scheduled scan observes the entry level touched.
- PENDING plans expire after 24 hours.
- ACTIVE plans are monitored for SL, TP1 and TP2. SL is given priority if a price gap means both stop and target levels are crossed between scans.
- TP1 is an alert only; it does not close or partially close any broker order.
- State is persisted in state/active_plans.json using a GitHub Actions commit.
- Maximum three new plans per Bangkok calendar day; no forced trades.

## Important limitations
- Public Biquote quotes may differ from Wisdom MT5 prices, spread, contract size and execution. The bot's entry/TP/SL touch alerts are indicative, not broker-confirmed fills.
- Checks only occur three times daily, so intraday levels may be crossed between scans. This is not a real-time stop-loss monitor and must not replace broker-side protective orders.
- GitHub Actions scheduled runs can be delayed; 09:37/13:00/17:00 are target start times, not guaranteed delivery times.
- The 1% is a risk ceiling, not a computed lot size. Do not enter until lot size is calculated from verified Wisdom MT5 equity, contract size and tick value.
- No backtest or live-feed parity test has yet established a 50–60% win rate. Use demo and keep a signal journal before risking funds.
