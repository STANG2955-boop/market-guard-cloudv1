import json
import os
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo

BASE = "https://biquote.io/api"
SYMBOLS = ["XAUUSD", "BTCUSD"]
BANGKOK = ZoneInfo("Asia/Bangkok")
STATE_FILE = "state/active_plans.json"
MAX_QUOTE_AGE_SECONDS = 60
BINANCE_REFERENCE_URL = "https://data-api.binance.vision/api/v3/ticker/24hr?symbol=BTCUSDT"
BTC_SOURCE_DIVERGENCE_LIMIT_PCT = 0.75
MAX_NEW_PLANS_PER_DAY = 3
RISK_PERCENT = 1.0
PENDING_EXPIRY_HOURS = 24  # pending plan expiry; M15 entry + closed H1 ICT filter

class DataError(Exception):
    pass

def now_utc():
    return datetime.now(timezone.utc)

def get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "MarketGuard/2.0"})
    with urllib.request.urlopen(req, timeout=20) as response:
        if response.status != 200:
            raise DataError(f"HTTP {response.status}")
        return json.loads(response.read().decode("utf-8"))

def quote(symbol):
    q = get_json(f"{BASE}/{symbol}?allowStale=false")
    if q.get("marketState") != "open" or q.get("stale"):
        raise DataError(f"{symbol}: ตลาดปิดหรือราคา stale")
    stamp = q.get("timestamp")
    if not stamp:
        raise DataError(f"{symbol}: ไม่มี timestamp ของราคา")
    quoted_at = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    age = (now_utc() - quoted_at).total_seconds()
    if age < -30 or age > MAX_QUOTE_AGE_SECONDS:
        raise DataError(f"{symbol}: ราคาเก่าหรือเวลาไม่ถูกต้อง ({age:.0f}s)")
    bid, ask = float(q["bid"]), float(q["ask"])
    if bid <= 0 or ask <= 0 or ask < bid:
        raise DataError(f"{symbol}: bid/ask ไม่ถูกต้อง")
    q["_bid"], q["_ask"] = bid, ask
    q["_mid"] = (bid + ask) / 2
    return q

def candle_timestamp(bar, symbol, interval):
    raw = bar.get("time") or bar.get("timestamp") or bar.get("openTime")
    if raw is None:
        raise DataError(f"{symbol} {interval}: แท่งล่าสุดไม่มี timestamp")
    try:
        if isinstance(raw, (int, float)):
            stamp = datetime.fromtimestamp(raw / 1000 if raw > 10_000_000_000 else raw, timezone.utc)
        else:
            stamp = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=timezone.utc)
            stamp = stamp.astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        raise DataError(f"{symbol} {interval}: timestamp แท่งเทียนไม่ถูกต้อง ({raw})") from None
    return stamp

def candles(symbol, interval, limit=160, include_open=False):
    query = urllib.parse.urlencode({"interval": interval, "limit": limit})
    payload = get_json(f"{BASE}/{symbol}/ohlc?{query}")
    all_bars = payload.get("bars", [])
    interval_seconds = {"4h": 4 * 3600, "1h": 3600, "15m": 15 * 60}.get(interval)
    if interval_seconds is None:
        raise DataError(f"{symbol} {interval}: ไม่รองรับช่วงเวลา")

    # Provider may return newest-first. Normalize chronological order before
    # every indicator and freshness check; otherwise [-1] can select the oldest bar.
    all_bars = sorted(all_bars, key=lambda bar: candle_timestamp(bar, symbol, interval))
    closed = [b for b in all_bars if not b.get("isOpen", False)]
    if len(closed) < 60:
        raise DataError(f"{symbol} {interval}: แท่งเทียนปิดไม่พอ ({len(closed)})")

    last_closed_time = candle_timestamp(closed[-1], symbol, interval)
    age = (now_utc() - last_closed_time).total_seconds()
    max_age = 2 * interval_seconds + 5 * 60
    if age < -5 * 60 or age > max_age:
        raise DataError(
            f"{symbol} {interval}: ข้อมูลแท่งปิดล่าสุดเก่าหรือเวลาไม่ถูกต้อง "
            f"(อายุ {age / 60:.0f} นาที, เกณฑ์ไม่เกิน {max_age / 60:.0f} นาที)"
        )
    return all_bars if include_open else closed

def ema(values, period):
    alpha = 2 / (period + 1)
    result = sum(values[:period]) / period
    for value in values[period:]:
        result = value * alpha + result * (1 - alpha)
    return result

def atr(bars, period=14):
    trs = []
    for i in range(1, len(bars)):
        high, low = float(bars[i]["high"]), float(bars[i]["low"])
        prev_close = float(bars[i - 1]["close"])
        trs.append(max(high-low, abs(high-prev_close), abs(low-prev_close)))
    return sum(trs[-period:]) / period

def rsi(closes, period=14):
    changes = [closes[i] - closes[i-1] for i in range(1, len(closes))]
    gains = [max(x, 0) for x in changes[-period:]]
    losses = [max(-x, 0) for x in changes[-period:]]
    avg_gain, avg_loss = sum(gains)/period, sum(losses)/period
    if avg_loss == 0:
        return 100.0
    return 100 - 100/(1 + avg_gain/avg_loss)

def binance_btc_reference():
    """Independent public BTCUSDT spot reference; not the Wisdom BTCUSD CFD."""
    data = get_json(BINANCE_REFERENCE_URL)
    price = float(data["lastPrice"])
    close_ms = int(data["closeTime"])
    quote_time = datetime.fromtimestamp(close_ms / 1000, timezone.utc)
    age = (datetime.now(timezone.utc) - quote_time).total_seconds()
    if price <= 0 or age < -30 or age > 120:
        raise DataError(f"Binance BTC spot reference stale/invalid ({age:.0f}s)")
    return {"price": price, "timestamp": quote_time.isoformat(), "age_seconds": age}


def upcoming_us_events(now):
    """Fetch high-impact USD calendar events; skip non-exact event times."""
    events = get_json(f"{BASE}/calendar/upcoming?countries=US&importance=high&limit=50")
    selected = []
    for event in events if isinstance(events, list) else []:
        if event.get("timeMode") != "exact" or not event.get("time"):
            continue
        try:
            event_time = datetime.fromisoformat(event["time"].replace("Z", "+00:00"))
        except (TypeError, ValueError):
            continue
        if now - timedelta(minutes=15) <= event_time <= now + timedelta(hours=6):
            selected.append({
                "name": event.get("name", "USD event"),
                "time": event_time,
                "importance": event.get("importance", "high"),
                "currency": event.get("currency", "USD"),
            })
    selected.sort(key=lambda e: e["time"])
    block_event = next(
        (e for e in selected if now - timedelta(minutes=15) <= e["time"] <= now + timedelta(minutes=30)),
        None
    )
    return selected[:6], block_event


def trend_of(bars):
    closes = [float(b["close"]) for b in bars]
    fast, slow = ema(closes, 20), ema(closes, 50)
    if fast > slow and closes[-1] > fast:
        return "BUY"
    if fast < slow and closes[-1] < fast:
        return "SELL"
    return "SIDEWAYS"

def ict_structure(bars, side):
    """Rule-based ICT-inspired checks using closed H1 candles only."""
    if len(bars) < 30:
        return {"sweep": False, "displacement": False, "fvg": False, "sweep_level": None}
    data = [{"open":float(x["open"]), "high":float(x["high"]), "low":float(x["low"]), "close":float(x["close"])} for x in bars]
    sweeps = []
    for i in range(max(20, len(data)-5), len(data)):
        prior = data[max(0, i-20):i]
        if len(prior) < 10: continue
        c = data[i]
        if side == "BUY":
            level = min(x["low"] for x in prior)
            if c["low"] < level and c["close"] > level: sweeps.append(level)
        else:
            level = max(x["high"] for x in prior)
            if c["high"] > level and c["close"] < level: sweeps.append(level)
    last = data[-1]
    bodies = [abs(x["close"]-x["open"]) for x in data[-11:-1]]
    avg_body = sum(bodies)/len(bodies) if bodies else 0
    directional = last["close"] > last["open"] if side == "BUY" else last["close"] < last["open"]
    displacement = bool(directional and avg_body > 0 and abs(last["close"]-last["open"]) >= 1.2*avg_body)
    two_back = data[-3]
    fvg = last["low"] > two_back["high"] if side == "BUY" else last["high"] < two_back["low"]
    return {"sweep":bool(sweeps), "displacement":displacement, "fvg":bool(fvg), "sweep_level":sweeps[-1] if sweeps else None}


def analyze(symbol, q, btc_reference=None, news_block=None):
    """Use closed H1 candles for ICT confirmation and M15 candles for entry timing."""
    trend_bars = candles(symbol, "4h")
    setup_bars = candles(symbol, "1h")
    entry_all_bars = candles(symbol, "15m", include_open=True)
    entry_bars = [b for b in entry_all_bars if not b.get("isOpen", False)]
    forming_bars = [b for b in entry_all_bars if b.get("isOpen", False)]
    forming = forming_bars[-1] if forming_bars else None

    trend, setup = trend_of(trend_bars), trend_of(setup_bars)
    candidate = trend if trend == setup and trend in ("BUY", "SELL") else None

    h1_last = setup_bars[-1]
    m15_last, m15_prev = entry_bars[-1], entry_bars[-2]
    m15_closes = [float(b["close"]) for b in entry_bars]
    momentum = rsi(m15_closes)
    volatility = atr(entry_bars)

    ict = ict_structure(setup_bars, candidate) if candidate else {}
    ict_ok = bool(candidate and ict.get("sweep") and ict.get("displacement") and ict.get("fvg"))
    rsi_ok = (48 <= momentum <= 68) if candidate == "BUY" else ((32 <= momentum <= 52) if candidate == "SELL" else False)

    last_close = float(m15_last["close"])
    if candidate == "BUY":
        m15_entry_confirmed = last_close > float(m15_prev["high"])
    elif candidate == "SELL":
        m15_entry_confirmed = last_close < float(m15_prev["low"])
    else:
        m15_entry_confirmed = False

    side = None
    entry = sl = tp1 = tp2 = None
    if candidate and ict_ok and m15_entry_confirmed and rsi_ok:
        side = candidate
        entry = q["_ask"] if side == "BUY" else q["_bid"]
        if side == "BUY":
            sl = min(float(m15_last["low"]), entry - 1.2 * volatility)
            risk = entry - sl
            if risk > 0:
                tp1, tp2 = entry + 1.5 * risk, entry + 2.2 * risk
            else:
                side = None
        else:
            sl = max(float(m15_last["high"]), entry + 1.2 * volatility)
            risk = sl - entry
            if risk > 0:
                tp1, tp2 = entry - 1.5 * risk, entry - 2.2 * risk
            else:
                side = None

    preview_side = None
    preview_reason = None
    if side is None and forming is not None and candidate and ict_ok:
        live_high, live_low = float(forming["high"]), float(forming["low"])
        live_close = float(forming["close"])
        live_rsi = rsi(m15_closes + [live_close])
        if candidate == "BUY" and live_high > float(m15_last["high"]) and 48 <= live_rsi <= 68:
            preview_side = "BUY"
            preview_reason = f"แท่ง 15M ที่กำลังก่อตัวทะลุ High ของแท่งปิดล่าสุดแล้ว แต่ยังไม่ปิดยืนยัน (RSI ระหว่างแท่ง {live_rsi:.1f})"
        elif candidate == "SELL" and live_low < float(m15_last["low"]) and 32 <= live_rsi <= 52:
            preview_side = "SELL"
            preview_reason = f"แท่ง 15M ที่กำลังก่อตัวหลุด Low ของแท่งปิดล่าสุดแล้ว แต่ยังไม่ปิดยืนยัน (RSI ระหว่างแท่ง {live_rsi:.1f})"

    reasons = []
    if trend != setup:
        reasons.append(f"ทิศทาง 4H ({trend}) กับโครงสร้าง 1H ({setup}) ยังไม่สอดคล้อง")
    elif trend not in ("BUY", "SELL"):
        reasons.append("แนวโน้ม 4H/1H ยัง SIDEWAYS")
    if candidate:
        if not ict.get("sweep"):
            reasons.append("ICT H1 Liquidity Sweep: ไม่พบการกวาด liquidity และปิดกลับในช่วง 5 แท่ง H1 ล่าสุด")
        if not ict.get("displacement"):
            reasons.append("ICT H1 Displacement: แท่ง H1 ล่าสุดไม่มี body ตามทิศทาง >= 1.2 เท่าค่าเฉลี่ย 10 แท่งก่อนหน้า")
        if not ict.get("fvg"):
            reasons.append("ICT H1 FVG: ไม่พบช่องว่าง 3 แท่งตามทิศทางในแท่ง H1 ล่าสุด")
        if not m15_entry_confirmed:
            reasons.append("M15: แท่ง 15M ที่ปิดล่าสุดยังไม่ทะลุ High/Low ของแท่งก่อนหน้าตามทิศทาง")
        if not rsi_ok:
            reasons.append(f"RSI M15 {momentum:.1f} อยู่นอกช่วง " + ("BUY 48–68" if candidate == "BUY" else "SELL 32–52"))
    if side is None and not reasons and not preview_side:
        reasons.append("ไม่ผ่านการคำนวณความเสี่ยงหรือ Stop Loss")

    result = {
        "symbol": symbol, "trend": trend, "setup": setup, "price": q["_mid"], "spread": q["_ask"] - q["_bid"],
        "no_entry_reasons": reasons, "ict": ict, "rsi": momentum, "side": side,
        "preview_side": preview_side, "preview_reason": preview_reason,
        "entry": entry, "sl": sl, "tp1": tp1, "tp2": tp2,
        "quote_time": q.get("timestamp"), "source": q.get("source", "unknown"),
        "quote_age_seconds": (now_utc() - datetime.fromisoformat(q["timestamp"].replace("Z", "+00:00"))).total_seconds(),
        "closed_bar_time": h1_last.get("time") or h1_last.get("timestamp") or h1_last.get("openTime"),
        "entry_bar_time": m15_last.get("time") or m15_last.get("timestamp") or m15_last.get("openTime"),
        "forming_bar_time": (forming.get("time") or forming.get("timestamp") or forming.get("openTime")) if forming else None
    }
    if symbol == "BTCUSD" and btc_reference:
        divergence = abs(q["_mid"] - btc_reference["price"]) / btc_reference["price"] * 100
        result["binance_spot"] = btc_reference["price"]
        result["binance_divergence_pct"] = divergence
        if divergence > BTC_SOURCE_DIVERGENCE_LIMIT_PCT:
            result["side"] = None
            result["preview_side"] = None
            result["preview_reason"] = None
            result["entry"] = result["sl"] = result["tp1"] = result["tp2"] = None
            result["source_conflict"] = True
            result["no_entry_reasons"] = ["ราคา BTCUSD จาก feed โบรกเกอร์เบี่ยงเบนจาก Binance Spot เกินเกณฑ์ 0.75%"]
    if news_block:
        result["side"] = None
        result["preview_side"] = None
        result["preview_reason"] = None
        result["entry"] = result["sl"] = result["tp1"] = result["tp2"] = None
        result["news_blocked"] = True
        result["no_entry_reasons"] = ["อยู่ในช่วงหลีกเลี่ยงข่าว USD ความสำคัญสูง"]
    return result

def load_state():
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            state = json.load(f)
    except FileNotFoundError:
        state = {"plans": {}, "daily_counts": {}, "trade_history": [], "signal_log": [], "last_run": None}
    state.setdefault("plans", {})
    state.setdefault("daily_counts", {})
    state.setdefault("trade_history", [])
    state.setdefault("signal_log", [])
    return state

def save_state(state):
    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)

def parse_time(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))

def fmt(value):
    return "-" if value is None else f"{float(value):.5f}".rstrip("0").rstrip(".")

def plan_direction(plan):
    return plan["side"]

def monitor_plan(plan, q, now, trade_history):
    """Return alert lines and whether the plan changed/closed. Stops take priority on gaps."""
    alerts = []
    side = plan["side"]
    bid, ask = q["_bid"], q["_ask"]
    price_for_exit = bid if side == "BUY" else ask
    price_for_entry = ask if side == "BUY" else bid

    if plan["status"] == "PENDING":
        if now > parse_time(plan["expires_at"]):
            plan["status"] = "EXPIRED"
            alerts.append(f"⌛ {plan['symbol']} แผนรอเข้าหมดอายุ ยังไม่เข้าเทรด")
            return alerts
        touched = price_for_entry <= plan["entry"] if side == "BUY" else price_for_entry >= plan["entry"]
        if touched:
            plan["status"] = "ACTIVE"
            plan["entered_at"] = now.isoformat()
            plan["entry_observed_price"] = price_for_entry
            alerts.append(f"🎯 {plan['symbol']} ราคาแตะโซน Entry {fmt(plan['entry'])} — ตรวจยืนยันใน Wisdom MT5 ก่อนตัดสินใจ")
        return alerts

    if plan["status"] not in ("ACTIVE", "TP1_HIT"):
        return alerts

    sl_hit = price_for_exit <= plan["sl"] if side == "BUY" else price_for_exit >= plan["sl"]
    tp2_hit = price_for_exit >= plan["tp2"] if side == "BUY" else price_for_exit <= plan["tp2"]
    tp1_hit = price_for_exit >= plan["tp1"] if side == "BUY" else price_for_exit <= plan["tp1"]

    if sl_hit:
        plan["status"] = "SL_AFTER_TP1" if plan.get("tp1_hit") else "SL_HIT"
        if plan.get("entered_at"):
            trade_history.append({
                "symbol": plan["symbol"], "side": side, "entry": plan.get("entry_observed_price", plan["entry"]),
                "exit": price_for_exit, "closed_at": now.isoformat(), "result": "MIXED" if plan.get("tp1_hit") else "LOSS",
                "tp1_hit": bool(plan.get("tp1_hit")), "sl": plan["sl"], "tp1": plan["tp1"], "tp2": plan["tp2"]
            })
        alerts.append(f"🛑 {plan['symbol']} แตะ SL {fmt(plan['sl'])}" + (" (หลัง TP1)" if plan.get("tp1_hit") else ""))
        return alerts
    if tp2_hit:
        plan["status"] = "TP2_HIT"
        if plan.get("entered_at"):
            trade_history.append({
                "symbol": plan["symbol"], "side": side, "entry": plan.get("entry_observed_price", plan["entry"]),
                "exit": price_for_exit, "closed_at": now.isoformat(), "result": "WIN",
                "tp1_hit": bool(plan.get("tp1_hit")), "sl": plan["sl"], "tp1": plan["tp1"], "tp2": plan["tp2"]
            })
        alerts.append(f"🏁 {plan['symbol']} แตะ TP2 {fmt(plan['tp2'])} — ปิดแผนติดตาม")
        return alerts
    if tp1_hit and not plan.get("tp1_hit"):
        plan["tp1_hit"] = True
        plan["status"] = "TP1_HIT"
        alerts.append(f"✅ {plan['symbol']} แตะ TP1 {fmt(plan['tp1'])} — พิจารณาจัดการความเสี่ยงตามแผนของคุณ")
    return alerts

def create_plan(result, now):
    return {
        "symbol": result["symbol"], "side": result["side"],
        "entry": result["entry"], "sl": result["sl"],
        "tp1": result["tp1"], "tp2": result["tp2"],
        "status": "PENDING", "created_at": now.isoformat(),
        "expires_at": (now + timedelta(hours=PENDING_EXPIRY_HOURS)).isoformat(),
        "tp1_hit": False, "risk_percent": RISK_PERCENT,
        "source": result["source"]
    }

def build_message(results, errors, alerts, state, now, btc_reference=None, calendar_events=None, calendar_error=None):
    local = now.astimezone(BANGKOK)
    lines = [
        "🛡️ MARKET GUARD — รอบตรวจตลาด",
        f"เวลา: {local:%d/%m/%Y %H:%M} (เวลาไทย)",
        "สินทรัพย์: XAUUSD, BTCUSD | ตั้งตรวจทุก 1 ชั่วโมง",
        "กรอบ: 4H ทิศทางใหญ่ | H1 ตรวจ ICT จากแท่งปิด | M15 ตรวจโครงสร้างและยืนยันจุดเข้า",
        "ราคา XAUUSD/BTCUSD อ้างอิง Biquote; BTC มีตัวเทียบ BTCUSDT Spot จาก Binance",
        "ราคาอาจต่างจาก Wisdom MT5 CFD และไม่ใช่ราคา execution ของบัญชีคุณ",
        ""
    ]
    if btc_reference:
        lines.append(f"🔎 Binance BTCUSDT Spot: {fmt(btc_reference['price'])} | เวลา quote: {btc_reference['timestamp']}")
    if calendar_events:
        lines.append("🗓️ ข่าวเศรษฐกิจสหรัฐฯ ความสำคัญสูง (ภายใน 6 ชม.):")
        for event in calendar_events:
            lines.append(f"• {event['time'].astimezone(BANGKOK):%H:%M} น. — {event['name']} ({event['currency']})")
    if calendar_error:
        lines.append(f"⚠️ อ่านปฏิทินข่าวไม่ได้: {calendar_error}")
    lines.append("")
    if alerts:
        lines += ["🔔 แจ้งเตือนแผนที่กำลังติดตาม:"] + alerts + [""]
    for r in results:
        if r.get("data_error"):
            lines += [
                f"🛑 {r['symbol']} | ข้อมูลไม่พร้อม — งดสัญญาณ",
                "สถานะ: DATA STALE / INVALID — NO ENTRY",
                f"เหตุผล: {r['data_error']}",
                ""
            ]
            continue
        lines += [
            f"📊 {r['symbol']} | 4H: {r['trend']} | H1: {r['setup']} | Entry: M15",
            f"ราคา: {fmt(r['price'])} | RSI M15: {r['rsi']:.1f} | Spread: {fmt(r['spread'])}",
            f"แท่ง H1 ปิดล่าสุด: {r.get('closed_bar_time') or '-'} | แท่ง M15 ปิดล่าสุด: {r.get('entry_bar_time') or '-'}",
            f"Feed: {r['source']} | อายุราคา: {r.get('quote_age_seconds', 0):.0f} วินาที"
        ]
        ict = r.get("ict", {})
        if ict:
            lines.append("ICT H1 (แท่งปิด): "
                + ("ผ่าน" if ict.get("sweep") else "ไม่ผ่าน") + " Liquidity Sweep | "
                + ("ผ่าน" if ict.get("displacement") else "ไม่ผ่าน") + " Displacement | "
                + ("ผ่าน" if ict.get("fvg") else "ไม่ผ่าน") + " FVG")
            if ict.get("sweep_level") is not None:
                lines.append(f"ICT Sweep level: {fmt(ict['sweep_level'])}")
        if r.get("binance_spot") is not None:
            lines.append(f"เทียบ Binance Spot: {fmt(r['binance_spot'])} | ต่าง {r['binance_divergence_pct']:.3f}%")
        if r.get("source_conflict"):
            lines.append("⛔ ไม่ผ่านการตรวจสอบราคาอิสระ/แหล่งข้อมูล — งดเปิดแผนใหม่")
        if r.get("crosscheck_unavailable"):
            lines.append("⛔ ตรวจสอบราคา BTC จากแหล่งที่สองไม่ได้ — งดเปิดแผนใหม่")
            r["no_entry_reasons"] = ["แหล่งตรวจสอบ BTC อิสระ (Binance) ใช้งานไม่ได้ จึงไม่ยืนยันความถูกต้องของราคา"]
        if r.get("news_blocked"):
            lines.append("⛔ ใกล้ข่าว USD สำคัญ — งดสร้างแผนใหม่ในรอบนี้")
        if r["side"]:
            lines += [
                "🟢 เข้าได้ตามเงื่อนไขระบบ (CONFIRMED) — 4H/H1 สอดคล้อง, ICT H1 ผ่าน และแท่ง M15 ปิดยืนยันจุดเข้าแล้ว",
                f"แผนใหม่ที่ต้องเฝ้าดู: {r['side']}",
                f"Entry: {fmt(r['entry'])} | SL: {fmt(r['sl'])}",
                f"TP1: {fmt(r['tp1'])} | TP2: {fmt(r['tp2'])}",
                "สถานะเริ่มต้น: PENDING — ยังไม่ถือว่าเข้าออเดอร์"
            ]
        elif r.get("preview_side"):
            lines.append(f"🟡 รอแท่ง M15 ปิด (WAIT FOR CLOSE) — พบเค้าจุดเข้า {r['preview_side']} แต่ยังยืนยันไม่ได้")
            lines.append(f"เหตุผล: {r.get('preview_reason')}")
            lines.append("ให้รอแท่ง M15 ปิดก่อน จึงจะยืนยันจุดเข้าได้")
        else:
            lines.append("🔴 ยังเข้าไม่ได้ (REJECTED / WAIT) — เงื่อนไข H1 หรือจุดเข้า M15 ยังไม่ครบ")
            for reason in r.get("no_entry_reasons", []):
                lines.append(f"เหตุผล: {reason}")
        lines.append("")
    active = [p for p in state["plans"].values() if p["status"] in ("PENDING", "ACTIVE", "TP1_HIT")]
    history = state.get("trade_history", [])
    wins = sum(1 for item in history if item.get("result") == "WIN")
    losses = sum(1 for item in history if item.get("result") == "LOSS")
    mixed = sum(1 for item in history if item.get("result") == "MIXED")
    decisive = wins + losses
    win_rate = (wins / decisive * 100) if decisive else None
    lines += ["📈 สถิติแผนที่ปิดแล้ว (สะสม):", f"ชนะ TP2: {wins} | แพ้ SL ก่อน TP1: {losses} | แตะ TP1 แล้วกลับ SL: {mixed}", f"Win Rate เฉพาะผลชนะ/แพ้ที่ชัดเจน: {win_rate:.1f}%" if win_rate is not None else "Win Rate: ยังมีข้อมูลผลลัพธ์ไม่พอ"]
    lines.append("หมายเหตุ: สถิตินับเฉพาะแผนที่ราคาแตะ Entry แล้วและปิดที่ SL/TP2; ยังไม่ใช่ผลกำไรเงินจริงหรือ backtest")
    lines.append("📌 สถานะแผนที่ยังติดตาม:")
    if active:
        for p in active:
            lines.append(f"• {p['symbol']} {p['side']} | {p['status']} | Entry {fmt(p['entry'])} / SL {fmt(p['sl'])} / TP1 {fmt(p['tp1'])} / TP2 {fmt(p['tp2'])}")
    else:
        lines.append("• ไม่มีแผนค้าง")
    if errors:
        lines += ["", "⚠️ ข้อมูลที่ตรวจไม่ได้ (งดสัญญาณสำหรับตลาดนั้น):"] + [f"• {e}" for e in errors]
    local_day = local.strftime("%Y-%m-%d")
    lines += [
        "",
        f"แผนใหม่วันนี้: {state['daily_counts'].get(local_day, 0)}/{MAX_NEW_PLANS_PER_DAY}",
        "ความเสี่ยงสูงสุดที่ตั้งไว้: 1% ของ Equity ต่อแผน (ยังไม่คำนวณ lot)",
        "ต้องคำนวณ lot ด้วย Equity, contract size, tick value และข้อกำหนดจริงของ Wisdom MT5 ก่อนเข้า",
        "การแตะระดับจาก feed นี้เป็นการแจ้งเตือนเท่านั้น ไม่ยืนยันว่าออเดอร์จริงถูกเปิด/ปิด",
        "ไม่มีการส่งคำสั่งซื้อขายอัตโนมัติ และไม่รับประกันกำไร/อัตราชนะ"
    ]
    return "\n".join(lines)

def split_discord_message(message, limit=1900):
    """Split long reports into Discord-safe content messages, preserving lines."""
    chunks, current = [], ""
    for line in message.splitlines():
        candidate = line if not current else current + "\n" + line
        if len(candidate) <= limit:
            current = candidate
            continue
        if current:
            chunks.append(current)
            current = ""
        while len(line) > limit:
            chunks.append(line[:limit])
            line = line[limit:]
        current = line
    if current:
        chunks.append(current)
    return chunks or ["Market Guard: ไม่มีเนื้อหารายงาน"]


def send_discord(message):
    webhook_url = os.environ.get("DISCORD_WEBHOOK_URL")
    if not webhook_url:
        raise DataError("ยังไม่ได้ตั้ง DISCORD_WEBHOOK_URL ใน GitHub Actions Secrets")
    if not webhook_url.startswith("https://discord.com/api/webhooks/") and not webhook_url.startswith("https://discordapp.com/api/webhooks/"):
        raise DataError("DISCORD_WEBHOOK_URL ไม่ใช่ Discord Webhook URL ที่รองรับ")
    for chunk in split_discord_message(message):
        body = json.dumps({"content": chunk, "allowed_mentions": {"parse": []}}, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            webhook_url, data=body,
            headers={"Content-Type": "application/json", "User-Agent": "MarketGuard/2.0"}
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as response:
                if response.status not in (200, 204):
                    raise DataError(f"Discord ส่งข้อความไม่สำเร็จ (HTTP {response.status})")
        except urllib.error.HTTPError as exc:
            # Do not print the webhook URL; it is a credential.
            detail = exc.read().decode("utf-8", errors="replace")[:500]
            raise DataError(f"Discord ส่งข้อความไม่สำเร็จ (HTTP {exc.code}): {detail}") from None

def main():
    now = now_utc()
    local_day = now.astimezone(BANGKOK).strftime("%Y-%m-%d")
    state = load_state()
    state["daily_counts"] = {k: v for k, v in state["daily_counts"].items() if k >= local_day}
    alerts, results, errors = [], [], []
    quotes = {}

    btc_reference, calendar_events, calendar_error = None, [], None
    try:
        btc_reference = binance_btc_reference()
    except Exception as exc:
        errors.append(f"Binance BTC cross-check: {type(exc).__name__}: {exc}")
    try:
        calendar_events, blocked_event = upcoming_us_events(now)
    except Exception as exc:
        blocked_event = None
        calendar_error = f"{type(exc).__name__}: {exc}"

    for symbol, plan in list(state["plans"].items()):
        if plan["status"] not in ("PENDING", "ACTIVE", "TP1_HIT"):
            continue
        try:
            q = quote(symbol)
            quotes[symbol] = q
            alerts.extend(monitor_plan(plan, q, now, state["trade_history"]))
        except Exception as exc:
            errors.append(f"{symbol} ติดตามแผนเดิมไม่ได้: {type(exc).__name__}: {exc}")

    news_block = blocked_event is not None
    if news_block:
        alerts.append(f"📰 ใกล้ข่าว USD สำคัญ: {blocked_event['name']} เวลา {blocked_event['time'].astimezone(BANGKOK):%H:%M} น. — งดสร้างแผนใหม่")

    for symbol in SYMBOLS:
        try:
            q = quotes.get(symbol) or quote(symbol)
            quotes[symbol] = q
            result = analyze(symbol, q)
            result["quote_age_seconds"] = (now - datetime.fromisoformat(q["timestamp"].replace("Z", "+00:00"))).total_seconds()

            if symbol == "BTCUSD":
                if btc_reference is None:
                    result["side"] = None
                    result["entry"] = result["sl"] = result["tp1"] = result["tp2"] = None
                    result["source_conflict"] = True
                    result["crosscheck_unavailable"] = True
                    result["preview_side"] = None
                    result["preview_reason"] = None
                else:
                    divergence = abs(result["price"] - btc_reference["price"]) / btc_reference["price"] * 100
                    result["binance_spot"] = btc_reference["price"]
                    result["binance_divergence_pct"] = divergence
                    if divergence > BTC_SOURCE_DIVERGENCE_LIMIT_PCT:
                        result["side"] = None
                        result["entry"] = result["sl"] = result["tp1"] = result["tp2"] = None
                        result["source_conflict"] = True
                        result["preview_side"] = None
                        result["preview_reason"] = None

            if news_block:
                result["side"] = None
                result["entry"] = result["sl"] = result["tp1"] = result["tp2"] = None
                result["news_blocked"] = True
                result["preview_side"] = None
                result["preview_reason"] = None

            results.append(result)
            signal_status = "CONFIRMED" if result.get("side") else ("WAIT_FOR_CLOSE" if result.get("preview_side") else "REJECTED")
            state.setdefault("signal_log", []).append({
                "time": now.isoformat(), "symbol": symbol, "status": signal_status,
                "side": result.get("side") or result.get("preview_side"),
                "price": result.get("price"), "closed_bar_time": result.get("closed_bar_time"),
                "entry_bar_time": result.get("entry_bar_time"),
                "forming_bar_time": result.get("forming_bar_time"),
                "reasons": result.get("no_entry_reasons", []),
                "preview_reason": result.get("preview_reason"),
            })
            state["signal_log"] = state["signal_log"][-10000:]
            existing = state["plans"].get(symbol)
            live = existing and existing["status"] in ("PENDING", "ACTIVE", "TP1_HIT")
            if result["side"] and not live and state["daily_counts"].get(local_day, 0) < MAX_NEW_PLANS_PER_DAY:
                state["plans"][symbol] = create_plan(result, now)
                state["daily_counts"][local_day] = state["daily_counts"].get(local_day, 0) + 1
                alerts.append(f"🆕 {symbol} สร้างแผน {result['side']} ใหม่: Entry {fmt(result['entry'])}, SL {fmt(result['sl'])}, TP1 {fmt(result['tp1'])}, TP2 {fmt(result['tp2'])} — รอราคาแตะ")
        except Exception as exc:
            detail = f"{type(exc).__name__}: {exc}"
            errors.append(f"{symbol}: {detail}")
            results.append({"symbol": symbol, "data_error": detail})

    state["last_run"] = now.isoformat()
    message = build_message(results, errors, alerts, state, now, btc_reference, calendar_events, calendar_error)
    send_discord(message)
    save_state(state)
    print(message)

if __name__ == "__main__":
    main()
