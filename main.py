import hashlib
import json
import os
import urllib.error
import urllib.parse
import urllib.request
import time
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo

BASE = "https://biquote.io/api"
SYMBOLS = ["XAUUSD", "BTCUSD"]
BANGKOK = ZoneInfo("Asia/Bangkok")
STATE_FILE = "state/active_plans.json"
MAX_QUOTE_AGE_SECONDS = 60
BINANCE_REFERENCE_URL = "https://data-api.binance.vision/api/v3/ticker/24hr?symbol=BTCUSDT"
BTC_SOURCE_DIVERGENCE_LIMIT_PCT = 0.75
RISK_PERCENT = 1.0
PENDING_EXPIRY_HOURS = 24  # pending plan expiry; M15 entry + closed H1 ICT filter

class DataError(Exception):
    pass

def is_entry_window(now):
    """Allow new analysis/plans only on weekdays, Bangkok time 09:00-16:59."""
    local = now.astimezone(BANGKOK)
    minute_of_day = local.hour * 60 + local.minute
    return local.weekday() < 5 and (9 * 60) <= minute_of_day < (17 * 60)


def is_final_status_slot(now):
    """Allow one delayed-tolerant 17:00 market summary, but never a new plan."""
    local = now.astimezone(BANGKOK)
    return local.weekday() < 5 and local.hour == 17 and local.minute < 15


def is_monitoring_window(now):
    """Compatibility helper: the entry window, not the plan-monitoring window."""
    return is_entry_window(now)


def is_analysis_cycle(now):
    """Return true on a 15-minute boundary (kept for compatibility/tests)."""
    return now.astimezone(BANGKOK).minute % 15 == 0


def analysis_slot_key(now):
    """Identify the current 15-minute slot in Bangkok time."""
    local = now.astimezone(BANGKOK)
    slot = local.replace(minute=(local.minute // 15) * 15, second=0, microsecond=0)
    return slot.strftime("%Y-%m-%d %H:%M")


def should_run_analysis(now, last_analysis_slot):
    """Run once per slot, even if GitHub Actions starts late within that slot."""
    return last_analysis_slot != analysis_slot_key(now)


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
    interval_seconds = {"4h": 4 * 3600, "1h": 3600, "15m": 15 * 60, "5m": 5 * 60}.get(interval)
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
        (e for e in selected if is_in_news_quiet_window(now, e["time"])),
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



# Conservative entry-quality gates. These are research thresholds, not a profit guarantee.
MAX_SPREAD_ATR = 0.12
MAX_CHASE_ATR = 0.50
MAX_STOP_ATR = 2.50
MIN_ROOM_TO_STRUCTURE_R = 1.80


def is_in_news_quiet_window(now, event_time):
    """Preserve the existing test: event_time is between now-15m and now+30m."""
    return now - timedelta(minutes=15) <= event_time <= now + timedelta(minutes=30)


def m15_entry_setup(bars, side, volatility):
    """Closed-M15 breakout/retest or EMA20 pullback confirmation."""
    if len(bars) < 30 or volatility <= 0:
        return {"confirmed": False, "kind": None, "level": None}
    last = bars[-1]
    high, low = float(last["high"]), float(last["low"])
    opn, close = float(last["open"]), float(last["close"])
    candle_range = max(high - low, 1e-12)
    close_position = (close - low) / candle_range

    # Find a breakout on one of the preceding five closed candles, then demand
    # that the latest closed candle retests and reclaims the broken level.
    breakout = None
    for i in range(max(10, len(bars) - 6), len(bars) - 1):
        prior = bars[max(0, i - 8):i]
        if len(prior) < 5:
            continue
        bar = bars[i]
        bar_open, bar_close = float(bar["open"]), float(bar["close"])
        if side == "BUY":
            level = max(float(x["high"]) for x in prior)
            if bar_close > level and bar_close > bar_open:
                breakout = level
        else:
            level = min(float(x["low"]) for x in prior)
            if bar_close < level and bar_close < bar_open:
                breakout = level

    if breakout is not None:
        if side == "BUY":
            retested = low <= breakout + 0.20 * volatility and low >= breakout - 0.25 * volatility
            reclaimed = close > breakout and close > opn and close_position >= 0.55
        else:
            retested = high >= breakout - 0.20 * volatility and high <= breakout + 0.25 * volatility
            reclaimed = close < breakout and close < opn and close_position <= 0.45
        if retested and reclaimed:
            return {"confirmed": True, "kind": "BREAKOUT_RETEST", "level": breakout}

    closes = [float(x["close"]) for x in bars]
    ema20 = ema(closes, 20)
    if side == "BUY":
        touched = low <= ema20 + 0.15 * volatility and low >= ema20 - 0.35 * volatility
        confirmed = touched and close > ema20 and close > opn and close_position >= 0.60
    else:
        touched = high >= ema20 - 0.15 * volatility and high <= ema20 + 0.35 * volatility
        confirmed = touched and close < ema20 and close < opn and close_position <= 0.40
    if confirmed:
        return {"confirmed": True, "kind": "EMA_PULLBACK", "level": ema20}
    return {"confirmed": False, "kind": None, "level": breakout}


def m5_micro_confirmation(bars, side, setup_level=None):
    """Require a closed M5 close-break aligned with the confirmed M15 setup."""
    if len(bars) < 10:
        return False
    last = bars[-1]
    prior = bars[-4:-1]
    high, low = float(last["high"]), float(last["low"])
    opn, close = float(last["open"]), float(last["close"])
    candle_range = max(high - low, 1e-12)
    close_position = (close - low) / candle_range
    if side == "BUY":
        structure_break = close > max(float(x["high"]) for x in prior)
        aligned_to_setup = setup_level is None or close > float(setup_level)
        return structure_break and aligned_to_setup and close > opn and close_position >= 0.60
    structure_break = close < min(float(x["low"]) for x in prior)
    aligned_to_setup = setup_level is None or close < float(setup_level)
    return structure_break and aligned_to_setup and close < opn and close_position <= 0.40


def nearest_opposing_level(bars, side, entry):
    """Nearest confirmed H1 pivot beyond entry; pivots have two closed bars on the right."""
    data = bars[-120:]
    levels = []
    for i in range(2, len(data) - 2):
        if side == "BUY":
            pivot = float(data[i]["high"])
            left = [float(data[j]["high"]) for j in (i - 2, i - 1)]
            right = [float(data[j]["high"]) for j in (i + 1, i + 2)]
            if pivot > entry and pivot > max(left) and pivot >= max(right):
                levels.append(pivot)
        else:
            pivot = float(data[i]["low"])
            left = [float(data[j]["low"]) for j in (i - 2, i - 1)]
            right = [float(data[j]["low"]) for j in (i + 1, i + 2)]
            if pivot < entry and pivot < min(left) and pivot <= min(right):
                levels.append(pivot)
    if not levels:
        return None
    return min(levels) if side == "BUY" else max(levels)


def evaluate_trade_levels(entry_bars, setup_bars, side, entry, spread, volatility):
    """Reject entries with poor stop geometry, excessive spread or insufficient room."""
    result = {
        "ok": False, "sl": None, "tp1": None, "tp2": None,
        "opposing_level": None, "room_r": None, "spread_atr": None,
        "stop_atr": None
    }
    if volatility <= 0 or len(entry_bars) < 5:
        result["reason"] = "ATR/แท่ง M15 ไม่เพียงพอสำหรับคำนวณความเสี่ยง"
        return result

    result["spread_atr"] = spread / volatility
    if result["spread_atr"] > MAX_SPREAD_ATR:
        result["reason"] = f"Spread สูงเกินเกณฑ์ {MAX_SPREAD_ATR:.2f} ATR"
        return result

    recent = entry_bars[-5:]
    buffer = 0.10 * volatility
    if side == "BUY":
        structural_sl = min(float(x["low"]) for x in recent) - buffer
        atr_sl = entry - 1.20 * volatility
        sl = min(structural_sl, atr_sl)
        risk = entry - sl
    else:
        structural_sl = max(float(x["high"]) for x in recent) + buffer
        atr_sl = entry + 1.20 * volatility
        sl = max(structural_sl, atr_sl)
        risk = sl - entry

    if risk <= 0:
        result["reason"] = "ระยะ Stop Loss ไม่ถูกต้อง"
        return result
    result["stop_atr"] = risk / volatility
    if result["stop_atr"] > MAX_STOP_ATR:
        result["reason"] = f"Stop Loss กว้างเกิน {MAX_STOP_ATR:.2f} ATR"
        return result

    opposing = nearest_opposing_level(setup_bars, side, entry)
    result["opposing_level"] = opposing
    if opposing is None:
        result["reason"] = "ไม่พบแนวต้าน/แนวรับ H1 ที่ยืนยันแล้วเพื่อประเมินพื้นที่กำไร"
        return result

    room = opposing - entry if side == "BUY" else entry - opposing
    room_r = room / risk if risk > 0 else 0
    result["room_r"] = room_r
    if room <= 0 or room_r < MIN_ROOM_TO_STRUCTURE_R:
        result["reason"] = (
            f"พื้นที่ถึงแนวต้าน/แนวรับถัดไปเพียง {room_r:.2f}R "
            f"(ต้องไม่น้อยกว่า {MIN_ROOM_TO_STRUCTURE_R:.2f}R)"
        )
        return result

    tp1_distance = 1.50 * risk
    tp2_distance = min(2.20 * risk, 0.90 * room)
    if tp2_distance <= tp1_distance:
        result["reason"] = "พื้นที่ทำกำไรไม่พอสำหรับ TP1/TP2 หลังเผื่อระยะก่อนแนวต้าน/แนวรับ"
        return result

    if side == "BUY":
        result.update({"sl": sl, "tp1": entry + tp1_distance, "tp2": entry + tp2_distance})
    else:
        result.update({"sl": sl, "tp1": entry - tp1_distance, "tp2": entry - tp2_distance})
    result["ok"] = True
    result["reason"] = None
    return result


def analyze(symbol, q, btc_reference=None, news_block=None):
    """H4 bias -> closed H1 ICT -> closed M15 setup -> closed M5 timing -> reward-space gate."""
    trend_bars = candles(symbol, "4h")
    setup_bars = candles(symbol, "1h")
    entry_all_bars = candles(symbol, "15m", include_open=True)
    entry_bars = [b for b in entry_all_bars if not b.get("isOpen", False)]
    forming_bars = [b for b in entry_all_bars if b.get("isOpen", False)]
    forming = forming_bars[-1] if forming_bars else None
    timing_bars = candles(symbol, "5m")

    trend, setup = trend_of(trend_bars), trend_of(setup_bars)
    candidate = trend if trend == setup and trend in ("BUY", "SELL") else None
    h1_last = setup_bars[-1]
    m15_last = entry_bars[-1]
    m15_closes = [float(b["close"]) for b in entry_bars]
    momentum = rsi(m15_closes)
    volatility = atr(entry_bars)

    ict = ict_structure(setup_bars, candidate) if candidate else {}
    ict_ok = bool(candidate and ict.get("sweep") and ict.get("displacement") and ict.get("fvg"))
    rsi_ok = (48 <= momentum <= 68) if candidate == "BUY" else ((32 <= momentum <= 52) if candidate == "SELL" else False)
    m15_setup = m15_entry_setup(entry_bars, candidate, volatility) if candidate and volatility else {
        "confirmed": False, "kind": None, "level": None
    }
    m15_close_time = candle_timestamp(m15_last, symbol, "15m") + timedelta(minutes=15)
    m5_close_time = candle_timestamp(timing_bars[-1], symbol, "5m") + timedelta(minutes=5)
    m5_after_m15_close = m5_close_time >= m15_close_time
    m5_ok = (
        m5_after_m15_close and
        m5_micro_confirmation(timing_bars, candidate, m15_setup.get("level"))
        if candidate and m15_setup["confirmed"] else False
    )

    spread = q["_ask"] - q["_bid"]
    chase_atr = abs(q["_mid"] - float(m15_last["close"])) / volatility if volatility else None
    spread_ok = bool(volatility and spread / volatility <= MAX_SPREAD_ATR)
    chase_ok = bool(chase_atr is not None and chase_atr <= MAX_CHASE_ATR)

    side = None
    entry = sl = tp1 = tp2 = None
    geometry = {
        "ok": False, "reason": None, "opposing_level": None,
        "room_r": None, "spread_atr": spread / volatility if volatility else None,
        "stop_atr": None
    }
    if candidate and ict_ok and m15_setup["confirmed"] and m5_ok and rsi_ok and spread_ok and chase_ok:
        entry = q["_ask"] if candidate == "BUY" else q["_bid"]
        geometry = evaluate_trade_levels(entry_bars, setup_bars, candidate, entry, spread, volatility)
        if geometry["ok"]:
            side = candidate
            sl, tp1, tp2 = geometry["sl"], geometry["tp1"], geometry["tp2"]

    preview_side = None
    preview_reason = None
    if candidate and ict_ok and rsi_ok and spread_ok and chase_ok and m15_setup["confirmed"] and not m5_ok:
        preview_side = candidate
        preview_reason = f"M15 ผ่าน {m15_setup['kind']} แล้ว แต่รอแท่ง M5 ปิดทะลุโครงสร้างย่อย 3 แท่งก่อน"
    elif side is None and forming is not None and candidate and ict_ok and rsi_ok and spread_ok and chase_ok:
        live_high, live_low = float(forming["high"]), float(forming["low"])
        if candidate == "BUY" and live_high > float(m15_last["high"]):
            preview_side = "BUY"
            preview_reason = "แท่ง M15 ที่กำลังก่อตัวทะลุ High แต่ยังไม่ปิดยืนยัน"
        elif candidate == "SELL" and live_low < float(m15_last["low"]):
            preview_side = "SELL"
            preview_reason = "แท่ง M15 ที่กำลังก่อตัวหลุด Low แต่ยังไม่ปิดยืนยัน"

    # Advance LIMIT IDEA: closed-M15 EMA20 pullback level, never a broker order.
    limit_idea = None
    if candidate and ict_ok and rsi_ok and spread_ok and volatility > 0 and not side:
        limit_entry = ema(m15_closes, 20)
        distance = (q["_ask"] - limit_entry) if candidate == "BUY" else (limit_entry - q["_bid"])
        if 0.10 * volatility <= distance <= 0.75 * volatility:
            limit_geometry = evaluate_trade_levels(entry_bars, setup_bars, candidate, limit_entry, spread, volatility)
            if limit_geometry["ok"]:
                limit_idea = {
                    "side": candidate, "entry": limit_entry, "sl": limit_geometry["sl"],
                    "tp1": limit_geometry["tp1"], "tp2": limit_geometry["tp2"],
                    "reason": "รอราคาย่อตัวกลับสู่ EMA20 ของแท่ง M15 ที่ปิดแล้ว",
                    "distance_atr": distance / volatility,
                    "opposing_level": limit_geometry["opposing_level"], "room_r": limit_geometry["room_r"],
                    "m15_bar_time": m15_last.get("time") or m15_last.get("timestamp") or m15_last.get("openTime"),
                    "validity_hours": 4,
                }

    reasons = []
    if trend != setup:
        reasons.append(f"ทิศทาง 4H ({trend}) กับโครงสร้าง 1H ({setup}) ยังไม่สอดคล้อง")
    elif trend not in ("BUY", "SELL"):
        reasons.append("แนวโน้ม 4H/1H ยัง SIDEWAYS")
    if candidate:
        if not ict.get("sweep"):
            reasons.append("ICT H1: ไม่พบ Liquidity Sweep + Reclaim ใน 5 แท่ง H1 ล่าสุด")
        if not ict.get("displacement"):
            reasons.append("ICT H1: Displacement ยังไม่ผ่านเกณฑ์ body >= 1.2 เท่าค่าเฉลี่ย 10 แท่งก่อนหน้า")
        if not ict.get("fvg"):
            reasons.append("ICT H1: ยังไม่พบ FVG ตามทิศทางในแท่ง H1 ล่าสุด")
        if not m15_setup["confirmed"]:
            reasons.append("M15: ยังไม่เกิด Breakout–Retest หรือ EMA20 Pullback ที่ปิดแท่งยืนยัน")
        if m15_setup["confirmed"] and not m5_after_m15_close:
            reasons.append("M5: แท่งย่อยล่าสุดยังไม่ปิดหลังแท่ง M15 ยืนยัน")
        elif m15_setup["confirmed"] and not m5_ok:
            reasons.append("M5: ยังไม่ปิดยืนยันทะลุโครงสร้างย่อย 3 แท่งและสอดคล้องกับระดับ M15")
        if not rsi_ok:
            reasons.append(f"RSI M15 {momentum:.1f} อยู่นอกช่วง " + ("BUY 48–68" if candidate == "BUY" else "SELL 32–52"))
        if not spread_ok:
            reasons.append(f"Spread/ATR M15 สูงกว่าเกณฑ์ {MAX_SPREAD_ATR:.2f}")
        if not chase_ok:
            reasons.append(f"ราคาวิ่งห่างจากแท่ง M15 ยืนยันแล้ว {chase_atr:.2f} ATR เกินเกณฑ์ ไม่ไล่ราคา")
        if candidate and ict_ok and m15_setup["confirmed"] and m5_ok and rsi_ok and spread_ok and chase_ok and not geometry["ok"]:
            reasons.append(geometry.get("reason") or "พื้นที่กำไร/Stop Loss ไม่ผ่านการประเมิน")
    if side is None and not reasons and not preview_side:
        reasons.append("ยังไม่มีจังหวะเข้าใหม่ที่ผ่านการยืนยันครบทุกชั้น")

    result = {
        "symbol": symbol, "trend": trend, "setup": setup, "price": q["_mid"], "spread": spread,
        "no_entry_reasons": reasons, "ict": ict, "rsi": momentum, "side": side,
        "preview_side": preview_side, "preview_reason": preview_reason,
        "limit_idea": limit_idea,
        "entry": entry, "sl": sl, "tp1": tp1, "tp2": tp2,
        "m15_setup_type": m15_setup.get("kind"), "m15_setup_level": m15_setup.get("level"),
        "m5_confirmed": m5_ok, "m5_after_m15_close": m5_after_m15_close,
        "spread_atr": geometry.get("spread_atr"),
        "chase_atr": chase_atr, "opposing_level": geometry.get("opposing_level"),
        "room_r": geometry.get("room_r"), "stop_atr": geometry.get("stop_atr"),
        "quote_time": q.get("timestamp"), "source": q.get("source", "unknown"),
        "quote_age_seconds": (now_utc() - datetime.fromisoformat(q["timestamp"].replace("Z", "+00:00"))).total_seconds(),
        "closed_bar_time": h1_last.get("time") or h1_last.get("timestamp") or h1_last.get("openTime"),
        "entry_bar_time": m15_last.get("time") or m15_last.get("timestamp") or m15_last.get("openTime"),
        "forming_bar_time": (forming.get("time") or forming.get("timestamp") or forming.get("openTime")) if forming else None,
        "m5_bar_time": timing_bars[-1].get("time") or timing_bars[-1].get("timestamp") or timing_bars[-1].get("openTime")
    }
    if symbol == "BTCUSD" and btc_reference:
        divergence = abs(q["_mid"] - btc_reference["price"]) / btc_reference["price"] * 100
        result["binance_spot"] = btc_reference["price"]
        result["binance_divergence_pct"] = divergence
        if divergence > BTC_SOURCE_DIVERGENCE_LIMIT_PCT:
            result["side"] = None
            result["preview_side"] = None
            result["preview_reason"] = None
            result["limit_idea"] = None
            result["entry"] = result["sl"] = result["tp1"] = result["tp2"] = None
            result["source_conflict"] = True
            result["no_entry_reasons"] = ["ราคา BTCUSD จาก feed โบรกเกอร์เบี่ยงเบนจาก Binance Spot เกินเกณฑ์ 0.75%"]
    if news_block:
        result["side"] = None
        result["preview_side"] = None
        result["preview_reason"] = None
        result["limit_idea"] = None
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
    state.setdefault("notification_history", [])
    state.setdefault("cooldown_until", None)
    state.setdefault("last_analysis_slot", None)
    return state

def save_state(state):
    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def record_scan_checkpoint(state, results, errors, now):
    """Persist one diagnostic snapshot per half-hour without committing every 5-minute scan."""
    local = now.astimezone(BANGKOK)
    checkpoint = local.strftime("%Y-%m-%d %H:") + ("30" if local.minute >= 30 else "00")
    summary = []

    for result in results:
        if result.get("data_error"):
            summary.append({
                "symbol": result.get("symbol"),
                "status": "DATA_ERROR",
                "reason": result["data_error"],
            })
            continue

        reasons = list(result.get("no_entry_reasons") or [])
        if result.get("preview_reason"):
            reasons.append(result["preview_reason"])
        summary.append({
            "symbol": result.get("symbol"),
            "status": "CONFIRMED" if result.get("side") else "WAIT",
            "price": result.get("price"),
            "trend_4h": result.get("trend"),
            "trend_h1": result.get("setup"),
            "rsi_m15": result.get("rsi"),
            "reasons": reasons[:6],
        })

    # Keep the latest view in memory for this run. Write a repository checkpoint
    # only once per half-hour to avoid a commit on every scheduled scan.
    state["last_scan_summary"] = summary
    state["last_scan_errors"] = list(errors[-20:])
    if state.get("last_scan_checkpoint") == checkpoint:
        return False

    state["last_run"] = now.isoformat()
    state["last_scan_checkpoint"] = checkpoint
    save_state(state)
    print(f"SCAN CHECKPOINT SAVED: {checkpoint} Asia/Bangkok")
    return True


def parse_time(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))

def fmt(value):
    return "-" if value is None else f"{float(value):.5f}".rstrip("0").rstrip(".")

def plan_direction(plan):
    return plan["side"]

def monitor_plan(plan, q, now, trade_history, allow_new_entries=True):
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
        # News blackout pauses pending entries; already-active plans still retain SL/TP monitoring.
        if not allow_new_entries:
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

def limit_idea_alert_key(result):
    """Idempotency key for one advance limit idea per closed M15 candle."""
    parts = [result.get("symbol"), result.get("side"), result.get("m15_bar_time"), fmt(result.get("entry"))]
    return hashlib.sha256("|".join(str(part or "") for part in parts).encode("utf-8")).hexdigest()


def signal_alert_key(result):
    """Stable idempotency key for one confirmed M15/M5 entry setup."""
    parts = [
        result.get("symbol"), result.get("side"), result.get("m15_setup_type"),
        result.get("entry_bar_time"), result.get("m5_bar_time"),
        fmt(result.get("m15_setup_level")),
    ]
    raw = "|".join(str(part or "") for part in parts)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def create_plan(result, now):
    return {
        "symbol": result["symbol"], "side": result["side"],
        "entry": result["entry"], "sl": result["sl"],
        "tp1": result["tp1"], "tp2": result["tp2"],
        "status": "PENDING", "created_at": now.isoformat(),
        "expires_at": (now + timedelta(hours=PENDING_EXPIRY_HOURS)).isoformat(),
        "tp1_hit": False, "risk_percent": RISK_PERCENT,
        "source": result["source"],
        "alert_key": result.get("alert_key"),
        "m15_setup_type": result.get("m15_setup_type"),
        "m15_setup_level": result.get("m15_setup_level"),
        "m5_bar_time": result.get("m5_bar_time")
    }

def build_message(results, errors, alerts, state, now, btc_reference=None, calendar_events=None, calendar_error=None):
    local = now.astimezone(BANGKOK)
    lines = [
        "🛡️ MARKET GUARD — รอบตรวจตลาด",
        f"เวลา: {local:%d/%m/%Y %H:%M} (เวลาไทย)",
        "สินทรัพย์: XAUUSD, BTCUSD | ตรวจ 4H / H1 / M15 / M5 จากแท่งปิด",
        "กรอบ: H4 ทิศทาง | H1 ICT | M15 Breakout–Retest/Pullback | M5 ยืนยันจังหวะสุดท้าย",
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
            f"แท่งปิด H1: {r.get('closed_bar_time') or '-'} | M15: {r.get('entry_bar_time') or '-'} | M5: {r.get('m5_bar_time') or '-'}",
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
        if r.get("m15_setup_type"):
            lines.append(f"M15 setup: {r['m15_setup_type']} | M5 micro-confirm: {'ผ่าน' if r.get('m5_confirmed') else 'รอ/ไม่ผ่าน'}")
        if r.get("room_r") is not None:
            lines.append(f"พื้นที่ถึงแนวต้าน/แนวรับ H1: {r['room_r']:.2f}R | ระยะ SL: {r.get('stop_atr'):.2f} ATR | Spread: {r.get('spread_atr'):.3f} ATR")
        if r.get("news_blocked"):
            lines.append("⛔ อยู่ในช่วงงดสร้าง/เปิดแผนใหม่ตามกฎข่าว USD — ยังติดตาม SL/TP ของแผนที่ Active")
        if r["side"]:
            lines += [
                "🟢 CONFIRMED — H4/H1 สอดคล้อง, ICT H1 ผ่าน, M15 ผ่าน Retest/Pullback, M5 ปิดยืนยัน และมีพื้นที่กำไรถึงโครงสร้างถัดไป",
                f"แผนใหม่ที่ต้องเฝ้าดู: {r['side']}",
                f"Entry: {fmt(r['entry'])} | SL: {fmt(r['sl'])}",
                f"TP1: {fmt(r['tp1'])} | TP2: {fmt(r['tp2'])}",
                "สถานะเริ่มต้น: PENDING — ยังไม่ถือว่าเข้าออเดอร์"
            ]
        elif r.get("preview_side"):
            lines.append(f"🟡 WAIT — พบเค้าจังหวะ {r['preview_side']} แต่ยังขาดการยืนยัน M5 หรือแท่ง M15 ปิด")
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
        f"แผนใหม่วันนี้: {state['daily_counts'].get(local_day, 0)} (จำกัดครั้งละหนึ่งแผน; ไม่มีเพดานรายวัน)",
        "ความเสี่ยงสูงสุดที่ตั้งไว้: 1% ของ Equity ต่อแผน (ยังไม่คำนวณ lot)",
        "ต้องคำนวณ lot ด้วย Equity, contract size, tick value และข้อกำหนดจริงของ Wisdom MT5 ก่อนเข้า",
        "การแตะระดับจาก feed นี้เป็นการแจ้งเตือนเท่านั้น ไม่ยืนยันว่าออเดอร์จริงถูกเปิด/ปิด",
        "ไม่มีการส่งคำสั่งซื้อขายอัตโนมัติ และไม่รับประกันกำไร/อัตราชนะ"
    ]
    return "\n".join(lines)

def build_event_message(alerts, new_signals, now, new_limit_ideas=None):
    """Create an event-only alert; no WAIT/REJECTED status reports are sent."""
    local = now.astimezone(BANGKOK)
    lines = [
        "🛡️ MARKET GUARD — CONFIRMED EVENT",
        f"เวลาแจ้งเตือน: {local:%d/%m/%Y %H:%M:%S} (เวลาไทย)",
        "ตรวจ H4 / H1 / M15 / M5 | XAUUSD / BTCUSD",
        ""
    ]
    for event in new_signals:
        r = event["result"]
        lines.extend([
            f"🟢 {r['symbol']} {r['side']} — REAL-TIME CONFIRMED ENTRY",
            f"รูปแบบ M15: {r.get('m15_setup_type') or '-'} | M5 ยืนยัน: {'ผ่าน' if r.get('m5_confirmed') else 'ไม่ผ่าน'}",
            f"ราคาอ้างอิง: {fmt(r.get('price'))} | Spread: {fmt(r.get('spread'))}",
            f"Entry: {fmt(r.get('entry'))} | SL: {fmt(r.get('sl'))}",
            f"TP1: {fmt(r.get('tp1'))} | TP2: {fmt(r.get('tp2'))}",
            f"พื้นที่ถึงแนวต้าน/แนวรับ H1: {fmt(r.get('opposing_level'))} ({r.get('room_r'):.2f}R)" if r.get("room_r") is not None else "พื้นที่กำไร H1: -",
            f"Spread/ATR: {r.get('spread_atr'):.3f} | ระยะไล่ราคา: {r.get('chase_atr'):.3f} ATR" if r.get("spread_atr") is not None and r.get("chase_atr") is not None else "",
            f"แท่งปิด M15: {r.get('entry_bar_time') or '-'} | M5: {r.get('m5_bar_time') or '-'}",
            f"แหล่งราคา: {r.get('source') or '-'} | เวลา quote: {r.get('quote_time') or '-'}",
            "สถานะ: แผนแจ้งเตือนเท่านั้น — ยังไม่มีการเปิดออเดอร์จริง",
            ""
        ])
    for event in (new_limit_ideas or []):
        r = event["result"]
        lines.extend([
            f"🟠 {r['symbol']} {r['side']} — LIMIT IDEA ล่วงหน้า (วิเคราะห์เท่านั้น)",
            f"Limit Entry ที่จับตา: {fmt(r.get('entry'))} | SL: {fmt(r.get('sl'))}",
            f"TP1: {fmt(r.get('tp1'))} | TP2: {fmt(r.get('tp2'))}",
            f"ราคาอ้างอิง: {fmt(r.get('price'))} | ระยะถึง Limit: {r.get('distance_atr', 0):.2f} ATR",
            f"เหตุผล: {r.get('reason') or '-'} | H1 opposing: {fmt(r.get('opposing_level'))} | {r.get('room_r', 0):.2f}R",
            "⚠️ ความเสี่ยงสูงกว่า Real-time: ราคาอาจไม่กลับมาแตะระดับ หรือแตะแล้วกลับตัวผิดทาง",
            "อายุแนวคิดไม่เกิน 4 ชั่วโมง; ยกเลิกก่อนกำหนดหาก H1 เปลี่ยนทิศหรือเข้าสู่ช่วงข่าว USD",
            "สถานะ: IDEA ONLY — ไม่ได้ส่ง Pending Order ไปยังโบรกเกอร์", ""
        ])
    if alerts:
        lines.append("🔔 การเปลี่ยนแปลงของแผนที่ติดตาม:")
        lines.extend(f"• {line}" for line in alerts)
        lines.append("")
    lines.extend([
        "หมายเหตุ: ต้องตรวจราคา/Spread และยืนยันกับ Wisdom MT5 ก่อนตัดสินใจ",
        "ไม่มีคำสั่งซื้อขายอัตโนมัติ"
    ])
    return "\n".join(line for line in lines if line is not None)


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
    webhook_url = (os.environ.get("DISCORD_WEBHOOK_URL") or "").strip()
    if not webhook_url:
        raise DataError("ยังไม่ได้ตั้ง DISCORD_WEBHOOK_URL ใน GitHub Actions Secrets")
    if not webhook_url.startswith("https://discord.com/api/webhooks/") and not webhook_url.startswith("https://discordapp.com/api/webhooks/"):
        raise DataError("DISCORD_WEBHOOK_URL ไม่ใช่ Discord Webhook URL ที่รองรับ")
    http_statuses = []
    delivery_started = time.monotonic()
    for chunk in split_discord_message(message):
        body = json.dumps({"content": chunk, "allowed_mentions": {"parse": []}}, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            webhook_url, data=body,
            headers={"Content-Type": "application/json", "User-Agent": "MarketGuard/2.0"}
        )
        for attempt in range(3):
            try:
                with urllib.request.urlopen(req, timeout=20) as response:
                    if response.status not in (200, 204):
                        raise DataError(f"Discord ส่งข้อความไม่สำเร็จ (HTTP {response.status})")
                    http_statuses.append(response.status)
                break
            except urllib.error.HTTPError as exc:
                # Retry only explicit rate-limit/server responses. Never log the webhook URL.
                detail = exc.read().decode("utf-8", errors="replace")[:300]
                retryable = exc.code == 429 or exc.code in (500, 502, 503, 504)
                if retryable and attempt < 2:
                    retry_after = exc.headers.get("Retry-After", "")
                    try:
                        delay = min(max(float(retry_after), 1.0), 5.0) if retry_after else 1.0 + attempt
                    except ValueError:
                        delay = 1.0 + attempt
                    time.sleep(delay)
                    continue
                raise DataError(f"Discord ส่งข้อความไม่สำเร็จ (HTTP {exc.code}): {detail}") from None
            except (urllib.error.URLError, TimeoutError) as exc:
                # Do not blindly retry ambiguous network failures: Discord may already
                # have accepted the message, and retrying could create duplicate alerts.
                raise DataError(f"เชื่อมต่อ Discord ไม่สำเร็จ: {type(exc).__name__}") from None
    return {"http_statuses": http_statuses, "chunks_sent": len(http_statuses), "latency_ms": round((time.monotonic() - delivery_started) * 1000, 1)}


def dispatch_notifications(alerts, new_signals, state, now, new_limit_ideas=None):
    """Send real-time events and separately labeled advance limit ideas."""
    new_limit_ideas = new_limit_ideas or []
    if not alerts and not new_signals and not new_limit_ideas:
        return None

    # The new-entry detail is already represented by ENTRY_SIGNAL; do not
    # duplicate the same "plan created" line as a separate PLAN_EVENT record.
    signal_prefixes = [f"🆕 {event['symbol']} สร้างแผน" for event in new_signals]
    plan_alerts = [
        line for line in alerts
        if not any(line.startswith(prefix) for prefix in signal_prefixes)
    ]
    message = build_event_message(plan_alerts, new_signals, now, new_limit_ideas)
    delivery = send_discord(message)  # If this fails, no sent-history record is written.
    sent_at = now.isoformat()
    history = state.setdefault("notification_history", [])
    signal_log = state.setdefault("signal_log", [])

    for event in new_signals:
        r = event["result"]
        details = {
            "symbol": r.get("symbol"), "side": r.get("side"),
            "entry": r.get("entry"), "sl": r.get("sl"),
            "tp1": r.get("tp1"), "tp2": r.get("tp2"),
            "price_at_alert": r.get("price"), "spread": r.get("spread"),
            "spread_atr": r.get("spread_atr"), "chase_atr": r.get("chase_atr"),
            "m15_setup_type": r.get("m15_setup_type"),
            "m15_setup_level": r.get("m15_setup_level"),
            "m5_confirmed": r.get("m5_confirmed"),
            "opposing_level": r.get("opposing_level"), "room_r": r.get("room_r"),
            "stop_atr": r.get("stop_atr"), "quote_time": r.get("quote_time"),
            "m15_bar_time": r.get("entry_bar_time"), "m5_bar_time": r.get("m5_bar_time"),
            "source": r.get("source"),
        }
        history.append({
            "type": "ENTRY_SIGNAL", "alert_key": event["alert_key"],
            "sent_at": sent_at, "delivery": delivery, "details": details,
        })
        signal_log.append({
            "time": sent_at, "status": "CONFIRMED_SENT",
            "alert_key": event["alert_key"], **details,
        })

    for event in new_limit_ideas:
        r = event["result"]
        details = {
            "symbol": r.get("symbol"), "side": r.get("side"), "entry": r.get("entry"),
            "sl": r.get("sl"), "tp1": r.get("tp1"), "tp2": r.get("tp2"),
            "price_at_alert": r.get("price"), "distance_atr": r.get("distance_atr"),
            "m15_bar_time": r.get("m15_bar_time"), "source": r.get("source"),
        }
        history.append({"type": "LIMIT_IDEA", "alert_key": event["alert_key"], "sent_at": sent_at, "delivery": delivery, "details": details})
        signal_log.append({"time": sent_at, "status": "LIMIT_IDEA_SENT", "alert_key": event["alert_key"], **details})

    for line in plan_alerts:
        history.append({
            "type": "PLAN_EVENT", "sent_at": sent_at,
            "delivery": delivery, "event": line,
        })

    state["notification_history"] = history[-2000:]
    state["signal_log"] = signal_log[-2000:]
    state["last_notification_at"] = sent_at
    save_state(state)
    return {"message": message, "delivery": delivery}

def main():
    cycle_started = time.monotonic()
    now = now_utc()
    print(f"CYCLE START: {now.isoformat()} | Bangkok {now.astimezone(BANGKOK):%Y-%m-%d %H:%M:%S}")
    local = now.astimezone(BANGKOK)
    local_day = local.strftime("%Y-%m-%d")
    state = load_state()
    state["daily_counts"] = {k: v for k, v in state["daily_counts"].items() if k >= local_day}
    state.setdefault("cooldown_until", None)
    state.setdefault("last_analysis_slot", None)

    alerts, results, errors, new_signals, new_limit_ideas = [], [], [], [], []
    notified_limit_keys = {
        item.get("alert_key") for item in state.get("notification_history", [])
        if item.get("type") == "LIMIT_IDEA" and item.get("alert_key")
    }
    notified_keys = {
        item.get("alert_key") for item in state.get("notification_history", [])
        if item.get("type") == "ENTRY_SIGNAL" and item.get("alert_key")
    }

    # Always monitor existing plans, including after 17:00. New entries are
    # independently gated below, so end-of-day never abandons an open plan.
    active_before = {
        symbol: plan for symbol, plan in state["plans"].items()
        if plan.get("status") in ("PENDING", "ACTIVE", "TP1_HIT")
    }
    if active_before:
        pending_entry_allowed = True
        if any(plan.get("status") == "PENDING" for plan in active_before.values()):
            try:
                _, pending_block = upcoming_us_events(now)
                pending_entry_allowed = pending_block is None
            except Exception as exc:
                pending_entry_allowed = False
                errors.append(f"Pending-entry news guard unavailable: {type(exc).__name__}: {exc}")

        for symbol, plan in active_before.items():
            try:
                q = quote(symbol)
                plan_alerts = monitor_plan(
                    plan, q, now, state["trade_history"],
                    # Existing pending plans remain eligible after 17:00, but news protection stays active.
                    allow_new_entries=(pending_entry_allowed if plan.get("status") == "PENDING" else True)
                )
                alerts.extend(plan_alerts)
            except Exception as exc:
                errors.append(f"{symbol} ติดตามแผนเดิมไม่ได้: {type(exc).__name__}: {exc}")

        active_after = [
            p for p in state["plans"].values()
            if p.get("status") in ("PENDING", "ACTIVE", "TP1_HIT")
        ]
        if not active_after:
            state["cooldown_until"] = (now + timedelta(minutes=15)).isoformat()
            print("CYCLE: all plans reached terminal state; 15-minute cooldown started.")
        else:
            print(f"CYCLE: monitoring {len(active_after)} open plan(s); new analysis paused.")

        if alerts:
            dispatch_notifications(alerts, [], state, now)
        for error in errors:
            print(f"MONITORING DATA WARNING (no signal sent): {error}")
        print("CYCLE RESULT: monitor-only; chart analysis intentionally skipped.")
        print(f"CYCLE END: elapsed={(time.monotonic() - cycle_started) * 1000:.1f} ms")
        return

    cooldown_until = parse_time(state["cooldown_until"]) if state.get("cooldown_until") else None
    cooldown_just_finished = False
    if cooldown_until and now < cooldown_until:
        print(f"CYCLE: cooldown until {cooldown_until.isoformat()}; no new analysis.")
        print(f"CYCLE END: elapsed={(time.monotonic() - cycle_started) * 1000:.1f} ms")
        return
    if cooldown_until and now >= cooldown_until:
        state["cooldown_until"] = None
        cooldown_just_finished = True

    final_status_only = is_final_status_slot(now)
    if not is_entry_window(now) and not final_status_only:
        print("ENTRY WINDOW CLOSED: outside weekday analysis window; monitoring only, no new plans.")
        print(f"CYCLE END: elapsed={(time.monotonic() - cycle_started) * 1000:.1f} ms")
        return

    # Workflow heartbeat is every five minutes. Full multi-timeframe analysis
    # runs once per 15-minute boundary to avoid duplicate M15 decisions.
    slot = local.replace(minute=(local.minute // 15) * 15, second=0, microsecond=0)
    slot_key = analysis_slot_key(now)
    if (not cooldown_just_finished) and not should_run_analysis(now, state.get("last_analysis_slot")):
        next_slot = slot + timedelta(minutes=15)
        print("5-MINUTE SCAN: quote freshness and independent M5 trend check.")
        for symbol in SYMBOLS:
            try:
                q = quote(symbol)
                m5_bars = candles(symbol, "5m")
                m5_trend = trend_of(m5_bars)
                m5_time = m5_bars[-1].get("time") or m5_bars[-1].get("timestamp") or m5_bars[-1].get("openTime")
                print(f"  {symbol}: price={fmt(q['_mid'])} | M5 trend={m5_trend} | closed M5={m5_time} | quote={q.get('timestamp')}")
            except Exception as exc:
                print(f"  {symbol}: M5 SCAN DATA_ERROR — {type(exc).__name__}: {exc}")
        print(f"CYCLE: next full H4/H1/M15 analysis slot {next_slot:%Y-%m-%d %H:%M} Bangkok.")
        print(f"CYCLE END: elapsed={(time.monotonic() - cycle_started) * 1000:.1f} ms")
        return

    state["last_analysis_slot"] = slot_key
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

    # If the calendar cannot be verified, fail closed for new entries.
    news_block = blocked_event is not None or calendar_error is not None
    if calendar_error:
        print("NEWS GUARD: Calendar unavailable; new entries paused (fail-closed).")
    elif blocked_event:
        print(f"NEWS GUARD: {blocked_event['name']} — new entries paused.")

    for symbol in SYMBOLS:
        try:
            q = quote(symbol)
            result = analyze(symbol, q, btc_reference=btc_reference)
            result["quote_age_seconds"] = (
                now - datetime.fromisoformat(q["timestamp"].replace("Z", "+00:00"))
            ).total_seconds()

            if symbol == "BTCUSD":
                if btc_reference is None:
                    result["side"] = None
                    result["entry"] = result["sl"] = result["tp1"] = result["tp2"] = None
                    result["source_conflict"] = True
                    result["crosscheck_unavailable"] = True
                    result["preview_side"] = None
                    result["preview_reason"] = None
                    result["limit_idea"] = None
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
                        result["limit_idea"] = None

            if news_block:
                result["side"] = None
                result["entry"] = result["sl"] = result["tp1"] = result["tp2"] = None
                result["news_blocked"] = True
                result["preview_side"] = None
                result["preview_reason"] = None
                result["limit_idea"] = None
                result["no_entry_reasons"] = [
                    "อยู่ในช่วงงดแผนใหม่ตามช่วงข่าว USD" if blocked_event else
                    "ตรวจสอบปฏิทินข่าว USD ไม่ได้ จึงระงับแผนใหม่แบบ fail-closed"
                ]

            if final_status_only:
                # The 17:00 cycle is a final market-status report only.
                # Never create a fresh trade plan at/after the entry cutoff.
                result["side"] = None
                result["entry"] = result["sl"] = result["tp1"] = result["tp2"] = None
                result["preview_side"] = None
                result["preview_reason"] = None
                result["limit_idea"] = None
                result["no_entry_reasons"] = [
                    "รอบ 17:00 เป็นรายงานสรุปตลาดเท่านั้น — ปิดช่วงสร้างแผนใหม่แล้ว"
                ]

            results.append(result)
            if result.get("limit_idea") and not news_block and not final_status_only:
                idea_result = {**result["limit_idea"], "symbol": symbol, "price": result.get("price"), "source": result.get("source")}
                alert_key = limit_idea_alert_key(idea_result)
                if alert_key not in notified_limit_keys:
                    new_limit_ideas.append({"type": "LIMIT_IDEA", "alert_key": alert_key, "symbol": symbol, "side": idea_result["side"], "result": idea_result})
            if result.get("side") and not news_block and not final_status_only:
                # Global single-plan lock: only one XAUUSD/BTCUSD plan at a time.
                alert_key = signal_alert_key(result)
                if alert_key not in notified_keys:
                    result["alert_key"] = alert_key
                    state["plans"][symbol] = create_plan(result, now)
                    state["daily_counts"][local_day] = state["daily_counts"].get(local_day, 0) + 1
                    new_signals.append({
                        "type": "ENTRY_SIGNAL", "alert_key": alert_key,
                        "symbol": symbol, "side": result["side"], "result": result,
                    })
                    alerts.append(
                        f"🆕 {symbol} สร้างแผน {result['side']} ใหม่: "
                        f"Entry {fmt(result['entry'])}, SL {fmt(result['sl'])}, "
                        f"TP1 {fmt(result['tp1'])}, TP2 {fmt(result['tp2'])} — รอราคาแตะ"
                    )
                    # Do not create a second plan from the other symbol in this cycle.
                    break
        except Exception as exc:
            detail = f"{type(exc).__name__}: {exc}"
            errors.append(f"{symbol}: {detail}")
            results.append({"symbol": symbol, "data_error": detail})

    # Never send an advance idea for the other symbol in the same cycle as a confirmed plan.
    if new_signals:
        new_limit_ideas = []

    state["last_run"] = now.isoformat()
    dispatched = dispatch_notifications(alerts, new_signals, state, now, new_limit_ideas)
    if dispatched:
        print(dispatched["message"])
        print(f"Notification delivery accepted by Discord: {dispatched['delivery']}")
    else:
        # User requirement: never stay silent when no setup is confirmed.
        # Send one concise status report per full analysis cycle, with live quotes
        # and explicit reasons/data errors; never invent an entry/SL/TP.
        status_lines = [
            "🛡️ MARKET GUARD — NO ENTRY / WAIT",
            f"เวลา: {now.astimezone(BANGKOK):%d/%m/%Y %H:%M:%S} (เวลาไทย)",
            "วิเคราะห์ H4 / H1 / M15 / M5 | XAUUSD / BTCUSD",
            ""
        ]
        for item in results:
            symbol = item.get("symbol", "UNKNOWN")
            if item.get("data_error"):
                status_lines.append(f"⚠️ {symbol}: อ่านข้อมูลไม่สำเร็จ — {item['data_error']}")
                continue
            status_lines.append(
                f"• {symbol} ราคา {fmt(item.get('price'))} | "
                f"H4 {item.get('trend') or '-'} | H1 {item.get('setup') or '-'} | "
                f"RSI M15 {fmt(item.get('rsi'))}"
            )
            reasons = item.get("no_entry_reasons") or []
            if item.get("source_conflict"):
                reasons = reasons + ["ข้อมูลราคาอ้างอิงไม่พร้อม/ไม่ตรงกัน จึงไม่อนุญาตให้สร้างแผน"]
            if item.get("news_blocked"):
                reasons = reasons or ["งดแผนใหม่ตามตัวกรองข่าว USD"]
            if not reasons and not item.get("side"):
                reasons = ["เงื่อนไขยืนยัน Entry ยังไม่ครบ (ICT + M15 setup + M5 confirmation + risk/reward)"]
            for reason in reasons:
                status_lines.append(f"  WAIT: {reason}")
        if errors:
            status_lines.extend(["", "⚠️ ข้อผิดพลาด/ข้อจำกัดข้อมูล:"])
            status_lines.extend(f"• {error}" for error in errors)
        status_lines.extend([
            "",
            "สถานะ: ยังไม่มีแผนใหม่ที่ผ่านการยืนยัน — ไม่ส่ง BUY/SELL ปลอม",
            "นี่คือการแจ้งสถานะ ไม่ใช่คำสั่งซื้อขายอัตโนมัติ"
        ])
        status_message = "\n".join(status_lines)
        try:
            delivery = send_discord(status_message)
            print(status_message)
            print(f"NO-ENTRY STATUS accepted by Discord: {delivery}")
        except Exception as exc:
            # A failed WAIT report must not prevent the scan checkpoint/idempotency
            # state from being saved at the end of this cycle.
            print(f"NO-ENTRY STATUS DELIVERY FAILED: {type(exc).__name__}: {exc}")

    print("SCAN DIAGNOSTICS:")
    for result in results:
        symbol = result.get("symbol", "UNKNOWN")
        if result.get("data_error"):
            print(f"  {symbol}: DATA_ERROR — {result['data_error']}")
            continue
        print(
            f"  {symbol}: price={fmt(result.get('price'))} | "
            f"H4={result.get('trend')} | H1={result.get('setup')} | "
            f"RSI-M15={result.get('rsi')}"
        )
        if result.get("side"):
            print(f"    CONFIRMED {result['side']}")
        else:
            for reason in result.get("no_entry_reasons", []):
                print(f"    WAIT: {reason}")

    if errors:
        for error in errors:
            print(f"MONITORING DATA WARNING (no signal sent): {error}")

    checkpoint_saved = record_scan_checkpoint(state, results, errors, now)
    if not checkpoint_saved:
        # Persist the 15-minute idempotency key even when no Discord event was sent.
        save_state(state)


def discord_smoke_test():
    """Send one explicit transport test; this does not create a trade signal or alter trade history."""
    local = now_utc().astimezone(BANGKOK)
    message = (
        "🧪 MARKET GUARD — ทดสอบระบบส่ง Discord\n"
        f"เวลา: {local:%d/%m/%Y %H:%M:%S} (เวลาไทย)\n"
        "ผลทดสอบ: กำลังตรวจการเชื่อมต่อ Discord Webhook เท่านั้น\n"
        "นี่ไม่ใช่สัญญาณเข้าเทรด และไม่มีการเปิดออเดอร์ใด ๆ"
    )
    delivery = send_discord(message)
    print(f"DISCORD SMOKE TEST ACCEPTED: {delivery}")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Market Guard chart monitor")
    parser.add_argument(
        "--discord-smoke-test",
        action="store_true",
        help="Send one clearly labeled Discord transport test without scanning or trading",
    )
    args = parser.parse_args()
    if args.discord_smoke_test:
        discord_smoke_test()
    else:
        main()
