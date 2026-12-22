# Market Guard — Entry Trading Skill Library

Version: 1.0  
Status: Research/playbook layer. Nothing in this document is an enabled live signal rule.

## Purpose and operating contract

Use this library to identify, classify, explain and later test trade-entry candidates for XAUUSD and BTCUSD. It is not a signal service, financial advice, or an order-execution system.

Non-negotiable project rules:
- 4H = directional regime/bias.
- H1 = closed-candle setup/context confirmation.
- M15 = entry search and confirmation. Never promote H1 into the entry timeframe.
- Only use information available at the decision timestamp. No look-ahead, repainting, or intrabar confirmation presented as closed.
- No trade is a valid outcome. Never weaken a gate merely to produce more alerts.
- Planned risk ceiling remains 1% of equity per plan; actual position size must use the broker's contract size, tick value, account currency, spread and stop distance. If these are unknown, do not calculate lots.
- No broker order placement. Discord alerts are advisory only.
- Preserve quote/candle freshness guards, BTC independent-source check, USD high-impact news block, daily plan cap and stale-data NO-ENTRY behaviour.

## Strategy families to recognize

Each family is a hypothesis, not proof of edge. Do not count correlated indicators as independent confirmations.

### A. Trend continuation

1. **Trend + pullback**
   - Context: 4H trend structure or 20/50 EMA relationship.
   - Setup: H1 pullback toward a prior breakout level, swing zone or moving average while structure remains intact.
   - M15 trigger: closed-candle rejection/engulfing or break of the pullback's local structure in 4H direction.
   - Invalidation: close through the structural swing that defined the pullback.
   - Risks: late entries, shallow pullbacks that never fill, sideways whipsaws.

2. **Breakout + retest**
   - Context: clearly defined prior-day/session range or multi-bar consolidation.
   - Setup: H1 close beyond the range with adequate displacement and room to next opposing level.
   - M15 trigger: retest of broken boundary followed by a close back in breakout direction.
   - Invalidation: M15/H1 close back inside the range, according to a pre-registered rule.
   - Avoid: breakout candle chasing; low-liquidity periods; spread expansion.

3. **Donchian/channel breakout**
   - Context: price closes beyond a prior N-bar high/low (exclude the current bar).
   - M15 trigger: close outside channel, optionally retest.
   - Test several fixed N values chosen before evaluation; include costs and whipsaw periods.
   - This is a separate test family, not an automatic addition to current entry logic.

4. **Moving-average trend / pullback**
   - Use MA alignment/slope as a regime filter, not as multiple votes alongside EMA-derived trend.
   - M15 entry still requires a price-action trigger and defined invalidation.

### B. Reversal / liquidity concepts

5. **Liquidity sweep and reclaim**
   - Define level before the event: prior day high/low, session high/low, or a confirmed swing using a fixed lookback.
   - Sweep means trade beyond level by a pre-set minimum buffer, then a candle closes back across it within a fixed number of bars.
   - M15 trigger: break of the reclaim candle/local structure in reversal direction.
   - Invalidation: beyond sweep extreme plus a pre-defined volatility buffer.
   - A sweep can be a genuine breakout; do not assume stop hunting.

6. **Fair Value Gap (FVG) retracement**
   - Bullish three-candle gap: third candle low > first candle high; bearish inverse.
   - Require a minimum gap size relative to ATR/spread, defined before testing.
   - Prefer context alignment with trend, structure or a previously defined level.
   - M15 trigger: retest plus closed-candle rejection/structure confirmation; a touch alone is not an entry.
   - Record whether gap is fresh, partially filled or invalidated.

7. **Order block / breaker block**
   - Treat as discretionary/high-subjectivity until objectively defined (which candle, impulse threshold, mitigation rule, invalidation).
   - Do not activate as a hard filter until two independent reviewers or a deterministic implementation can label it consistently and it passes out-of-sample tests.

8. **Premium/discount and dealing range**
   - Define the dealing range from confirmed swing endpoints; use midpoint (50%) to classify premium/discount.
   - Use only as a location/context filter. It does not itself trigger an entry.
   - Prevent hindsight by freezing swing-selection rules and timestamps.

9. **Change of Character (CHoCH) / Market Structure Shift**
   - Define swing highs/lows with a fixed pivot rule and confirmation delay.
   - M15 trigger may be a close through the last confirmed opposing swing after a sweep or pullback.
   - Never use an unconfirmed pivot as if known in real time.

### C. Range and mean-reversion

10. **Support/resistance rejection**
    - Levels must be created from prior confirmed pivots or session/day extremes.
    - Require repeated, objective touches or a defined zone-width rule.
    - M15 trigger: rejection close or false break/reclaim.
    - Avoid when 4H/H1 trend is strongly directional or a high-impact event is imminent.

11. **Bollinger Band / volatility-band reversion**
    - Candidate only when regime filter says range/low trend strength.
    - Require re-entry/close back inside band and a defined target such as mid-band or range midpoint.
    - Do not short/long merely because price touches an outer band.

12. **RSI divergence**
    - Compare confirmed price pivots with RSI values at those same pivots; define pivot confirmation lag.
    - Divergence is context, not entry. Require M15 structure confirmation.
    - RSI overbought/oversold alone is not a reversal signal.

13. **Range false-break**
    - Predefine range boundaries and maximum breakout excursion.
    - Require close back inside range, then M15 retest/structure trigger.
    - Invalidate on acceptance outside range (predefined number of closes).

### D. Momentum / session / volatility

14. **Momentum continuation**
    - Use RSI/ROC/MACD only as a momentum descriptor; avoid double-counting correlated momentum measures.
    - Require price structure break or pullback trigger. Avoid fixed RSI thresholds without asset/timeframe validation.

15. **Session open / opening-range breakout**
    - Define session and timezone explicitly (including daylight-saving changes where relevant).
    - Build opening range from completed bars; trigger on close outside, optionally retest.
    - Spread, liquidity and news filters are mandatory. Do not assume ICT kill-zone claims are independently validated.

16. **VWAP / anchored VWAP**
    - Potential intraday reference for BTC; XAU feed/session conventions must be documented.
    - Specify anchor and data source. Use as location/context, not standalone entry.
    - Not enabled unless volume quality and feed semantics are verified.

17. **ATR volatility expansion**
    - Detect range/ATR expansion against a fixed historical baseline.
    - Use as a regime/avoidance or breakout-strength filter; not a directional signal by itself.
    - Avoid chasing after most of the expansion has already occurred.

18. **Candlestick confirmation**
    - Engulfing, pin/rejection bar, inside-bar break and strong close can be M15 triggers.
    - Define body/wick ratios, close location and minimum size relative to ATR; do not label patterns by visual impression alone.

## Market-regime router

Before choosing a family, classify 4H/H1 as:
- TRENDING_UP / TRENDING_DOWN: trend continuation and breakout-retest families are eligible.
- RANGING: range false-break and mean-reversion families may be evaluated.
- TRANSITIONAL / UNCERTAIN: wait; do not force a directional setup.
- VOLATILITY_SHOCK / NEWS_RISK: block new plans or require a separately validated rule.

Regime classification itself must be deterministic and tested. Current EMA20/EMA50 trend logic is a simple baseline, not a complete regime model.

## M15 entry-quality checklist

For each candidate, log each item as PASS / FAIL / UNKNOWN:
1. 4H bias is fresh and directional.
2. H1 closed-candle context agrees with 4H.
3. Setup family and its exact version are identified.
4. Predefined location/level exists (not drawn after the move).
5. M15 trigger candle is closed.
6. Trigger direction agrees with the plan.
7. Invalidation/SL is structural and not inside ordinary noise.
8. Expected reward to next opposing level is adequate after spread/fees/slippage.
9. Quote and all required candles are fresh; timestamps align.
10. No high-impact event block or unresolved source divergence.
11. Existing plan/daily limit does not prohibit a new plan.
12. Risk sizing inputs are known; otherwise alert only, no lot size.

Hard gates (freshness, source integrity, news block, closed M15 trigger, risk inputs for sizing) cannot be offset by a high score. Unknown is not PASS.

## Candidate score (research-only; not wired to production)

For later ranking only, after all hard gates pass:
- +1 higher-timeframe structure alignment.
- +1 pre-defined level confluence.
- +1 M15 close-confirmed trigger quality.
- +1 room to next opposing level / acceptable net reward-to-risk.
- +1 volatility/spread conditions within pre-registered limits.
- +1 session/liquidity window supported by the test.
Do not use this score to override failed hard gates. Do not call it a probability or win-rate estimate.

## Risk and trade-plan design

- SL must be tied to invalidation, with an explicit buffer and realistic spread/slippage assumptions.
- Targets should reference next opposing structure/liquidity and be evaluated alongside fixed-R alternatives.
- TP1/TP2 and break-even rules must be tested as complete management policies, not assumed beneficial.
- Position sizing formula requires account equity, risk fraction, stop distance, contract size and tick value in account currency. If any input is absent or broker-specific, do not output a lot.
- Cap aggregate correlated exposure; XAUUSD and BTCUSD may respond similarly to USD/liquidity shocks.
- Include gaps, partial fills, rejected orders, spread spikes and non-executable stops in stress tests.

## Validation protocol before any skill becomes a live filter

1. Freeze a written hypothesis and exact parameters before examining outcomes.
2. Use clean, time-aligned OHLC data and verify candle-open/close semantics.
3. Generate signals only from data available at that timestamp; execute no earlier than the next available price.
4. Include bid/ask spread, commissions, slippage, funding/overnight costs where applicable.
5. Split chronologically: development, validation, untouched out-of-sample; add walk-forward evaluation.
6. Compare with a simple baseline and an ablation test (remove one filter at a time).
7. Report number of trades, expectancy in R, profit factor, win rate, max drawdown, losing streak, exposure, turnover, and results by asset/regime/session.
8. Test nearby parameters and different market regimes; reject fragile peaks.
9. Correct for multiple testing/data snooping when many variants are tried.
10. Paper/demo forward-test before considering activation. Keep a complete signal log including rejected/no-trade candidates.

Minimum evidence is not a universal trade-count number; report confidence intervals and sample limitations. Never infer a reliable win rate from a small handful of signals.

## Evidence labels

- Better-established research families: trend-following and simple technical-rule families have historical evidence in diversified samples, but performance varies by market, period and transaction costs; this does not prove edge for XAUUSD/BTCUSD or this intraday setup.
- Plausible but requires instrument-specific testing: breakout/retest, support/resistance, volatility filters, momentum and mean reversion.
- High discretion / weak independent validation: ICT/SMC labels such as engineered liquidity, order blocks, kill zones, CHoCH and FVG combinations. Their rules can be studied, but claims of institutional intent or reliable predictive edge must not be stated as fact.
- No method guarantees profit. A backtest is a falsifiable test, not a forecast.

## Current production baseline (versioned entry-quality revision)

The current production analyzer uses:
- 4H EMA20/EMA50 directional bias.
- H1 closed-candle EMA trend alignment plus ICT-inspired liquidity sweep/reclaim, displacement and 3-candle FVG checks.
- M15 closed-candle Breakout-Retest or EMA20 Pullback setup; forming M15 candles are preview-only.
- M5 final confirmation: closed candle breaks the prior three-bar micro range, agrees with the M15 setup level, and closes at/after the M15 confirmation.
- Quality gates: spread <= 0.12 M15 ATR; quote distance from the M15 confirmation close <= 0.50 ATR; structural/ATR stop distance <= 2.50 ATR.
- Reward-space gate: nearest confirmed H1 opposing pivot must leave >= 1.80R; TP1 = 1.50R; TP2 is capped at min(2.20R, 90% of available room).
- Existing quote/candle freshness, BTC independent-source cross-check, daily plan cap and 1% risk ceiling protections.
- News calendar retains the original event-time check (event_time between now - 15m and now + 30m, equivalent to blocking 30m before and 15m after the event). If the calendar cannot be verified, new and pending entries fail closed; already-active plans continue SL/TP monitoring.
- These are conservative screening heuristics, not validated profitability or a win-rate claim. The thresholds require realistic cost modelling, out-of-sample evaluation and forward testing.

Other strategy families in this library remain research candidates. They must not be silently blended into production; each requires objective definitions, backtest evidence, versioning and explicit approval before activation.
