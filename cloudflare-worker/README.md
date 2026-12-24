# Market Guard Live Monitor (Legacy Prototype)

> **Not the active production runtime.** The current live workflow is the Python GitHub Actions runtime described in the repository root README. This Worker still uses a separate KV state store and Telegram credentials; do not deploy or run it alongside the Python runtime. It has not been migrated to the current single-plan cycle or Discord transport.

Free-first Cloudflare Worker for XAUUSD and BTCUSD. It sends Telegram analysis and level-touch alerts; it never places, modifies, or closes broker orders.

## Schedule (Asia/Bangkok)
- Price checks: every 5 minutes (Cloudflare Cron runs in UTC; */5 is timezone-independent).
- Daily reports: 09:37, 13:00 and 17:00 Bangkok time (02:37, 06:00 and 10:00 UTC).
- No night report.
- Alert messages are event-driven to avoid Telegram spam; routine 5-minute checks do not send a message unless a tracked level changes. Daily summaries are sent at the three report times.

## Security review / deployment checklist
1. Create a Cloudflare Worker and a KV namespace dedicated to this bot.
2. Replace the placeholder KV namespace ID in wrangler.toml with the new namespace ID.
3. Add Worker secrets with `wrangler secret put TELEGRAM_BOT_TOKEN` and `wrangler secret put TELEGRAM_CHAT_ID`. Never put secret values in source code, Git commits, logs, screenshots or chat.
4. Use a scoped Cloudflare API token only for deployment (Workers Scripts: Edit and KV Storage: Edit for the one account/namespace where possible); do not use the Global API Key. Revoke/rotate the deploy token after use if it is temporary.
5. Deploy with `npx wrangler deploy`. No third-party runtime packages are required.
6. Confirm the Worker health endpoint, then use the Cloudflare dashboard's test event or wait for a scheduled run. Verify Telegram receives a message before treating it as active.
7. Keep the GitHub Actions workflow disabled or use it only for the three daily reports if you want to avoid duplicate messages. Do not run two independent state stores for the same active plans.

## Data and limitations
- Biquote quote and OHLC endpoints are used for XAUUSD/BTCUSD; Binance BTCUSDT is a cross-check only, not the Wisdom MT5 CFD price.
- The Worker refuses stale/malformed quotes; BTC plans are blocked if the Binance cross-check fails or price divergence exceeds 0.75%.
- High-importance exact-time US calendar events are used as a caution filter. If the calendar cannot be read, the error is disclosed; this version does not claim the calendar is complete.
- Every 5-minute poll is not tick-by-tick real-time. Price can cross Entry/TP/SL between polls, and Cloudflare scheduled execution can be delayed.
- Alert levels are indicative only and may differ from Wisdom MT5 bid/ask, spread, contract size and fills.
- The configured 1% is a policy ceiling, not a lot-size calculation. Confirm equity, contract size and tick value in Wisdom MT5 before any manual trade.
- The strategy is a rules-based technical screen, not a validated profitable strategy. Backtest and demo forward-test before risking money.

## Worker endpoints
- `GET /health`: public health response only.
- `POST /run`: protected by optional `HEALTHCHECK_SECRET`; manual trigger. This endpoint does not accept trading commands.
