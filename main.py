import json
import os
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

BASE = "https://biquote.io/api"
SYMBOLS = ["XAUUSD", "EURUSD", "BTCUSD"]
BANGKOK = ZoneInfo("Asia/Bangkok")
MAX_SIGNALS = 3
MAX_QUOTE_AGE_SECONDS = 300

class DataError(Exception):
    pass

def get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "MarketGuard/1.0"})
    with urllib.request.urlopen(req, timeout=20) as response:
        if response.status != 200:
            raise DataError(f"HTTP {response.status}")
        return json.loads(response.read().decode("utf-8"))

def candles(symbol, interval, limit=160):
    query = urllib.parse.urlencode({"interval": interval, "limit": limit})
    payload = get_json(f"{BASE}/{symbol}/ohlc?{query}")
    bars = [b for b in payload.get("bars", []) if not b.get("isOpen", False)]
    if len(bars) < 60:
        raise DataError(f"{symbol} {interval}: not enough closed candles ({len(bars)})")
    return bars

def quote(symbol):
    q = get_json(f"{BASE}/{symbol}?allowStale=false")
    if q.get("marketState") != "open" or q.get("stale"):
        raise DataError(f"{symbol}: market closed or stale quote")
    stamp = q.get("timestamp")
    if not stamp:
        raise DataError(f"{symbol}: quote timestamp missing")
    quoted_at = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    age = (datetime.now(timezone.utc) - quoted_at).total_seconds()
    if age < -30 or age > MAX_QUOTE_AGE_SECONDS:
        raise DataError(f"{symbol}: quote timestamp invalid or stale ({age:.0f}s)")
    return q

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
    rs = avg_gain / avg_loss
    return 100 - 100/(1+rs)

def trend_of(bars):
    closes = [float(b["close"]) for b in bars]
    fast, slow = ema(closes, 20), ema(closes, 50)
    if fast > slow and closes[-1] > fast:
        return "BUY"
    if fast < slow and closes[-1] < fast:
        return "SELL"
    return "SIDEWAYS"

def analyze(symbol):
    q = quote(symbol)
    trend_bars = candles(symbol, "4h")
    setup_bars = candles(symbol, "1h")
    entry_bars = candles(symbol, "15m")
    trend, setup = trend_of(trend_bars), trend_of(setup_bars)
    closes = [float(b["close"]) for b in entry_bars]
    last, prev = entry_bars[-1], entry_bars[-2]
    last_close = float(last["close"])
    a, momentum = atr(entry_bars), rsi(closes)
    mid = float(q.get("mid") or ((float(q["bid"])+float(q["ask"]))/2))
    spread = float(q.get("spread") or 0)
    side = None
    entry = sl = tp1 = tp2 = None

    # Multi-timeframe alignment plus a confirmed close beyond the previous candle.
    if trend == setup == "BUY" and last_close > float(prev["high"]) and 48 <= momentum <= 68:
        side, entry = "BUY", float(q["ask"])
        sl = min(float(last["low"]), entry - 1.2*a)
        risk = entry - sl
        if risk > 0:
            tp1, tp2 = entry + 1.5*risk, entry + 2.2*risk
        else:
            side = None
    elif trend == setup == "SELL" and last_close < float(prev["low"]) and 32 <= momentum <= 52:
        side, entry = "SELL", float(q["bid"])
        sl = max(float(last["high"]), entry + 1.2*a)
        risk = sl - entry
        if risk > 0:
            tp1, tp2 = entry - 1.5*risk, entry - 2.2*risk
        else:
            side = None

    return {
        "symbol": symbol, "trend": trend, "setup": setup, "price": mid,
        "spread": spread, "rsi": momentum, "side": side, "entry": entry,
        "sl": sl, "tp1": tp1, "tp2": tp2, "quote_time": q.get("timestamp"),
        "source": q.get("source", "unknown")
    }

def fmt(value):
    return "-" if value is None else f"{value:.5f}".rstrip("0").rstrip(".")

def build_message(results, errors):
    now = datetime.now(timezone.utc).astimezone(BANGKOK)
    lines = [
        "🛡️ MARKET GUARD — รายงานวิเคราะห์ตลาด",
        f"เวลา: {now:%d/%m/%Y %H:%M} (เวลาไทย)",
        "กรอบ: แนวโน้ม 4H | ยืนยัน 1H | จังหวะ 15M",
        "ราคาอ้างอิงจาก Biquote อาจต่างจากราคา Wisdom MT5",
        ""
    ]
    signals = [r for r in results if r.get("side")][:MAX_SIGNALS]
    for r in results:
        lines += [
            f"📊 {r['symbol']} | 4H: {r['trend']} | 1H: {r['setup']}",
            f"ราคา: {fmt(r['price'])} | RSI 15M: {r['rsi']:.1f} | Spread: {fmt(r['spread'])}"
        ]
        if r["side"]:
            lines += [
                f"สัญญาณเฝ้าระวัง: {r['side']} (ไม่ใช่คำสั่งซื้อขาย)",
                f"Entry อ้างอิง: {fmt(r['entry'])}",
                f"SL: {fmt(r['sl'])} | TP1: {fmt(r['tp1'])} | TP2: {fmt(r['tp2'])}",
                "ตรวจยืนยันราคาและโครงสร้างใน Wisdom MT5 ก่อนเข้าเสมอ"
            ]
        else:
            lines.append("การดำเนินการ: WAIT — ยังไม่มีจังหวะที่ผ่านเงื่อนไขครบ")
        lines += [f"แหล่งข้อมูล: {r['source']} | Quote: {r['quote_time']}", ""]
    if errors:
        lines += ["⚠️ วิเคราะห์ไม่ได้:"] + [f"• {e}" for e in errors] + [""]
    lines += [
        f"สัญญาณในรายงานนี้: {len(signals)}/{MAX_SIGNALS} (ไม่จำเป็นต้องเข้าเทรด)",
        "แนวทางความเสี่ยง: จำกัดความเสี่ยง 0.5–1% ของ Equity ต่อไม้; คำนวณ lot จาก contract spec จริงของ Wisdom MT5",
        "ห้ามไล่ราคา เพิ่มความเสี่ยงเพื่อเอาคืน หรือขยับ SL ให้กว้างขึ้น",
        "ไม่รับประกันอัตราชนะหรือผลกำไร"
    ]
    return "\n".join(lines)

def send_telegram(message):
    token, chat_id = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        raise DataError("Missing TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID GitHub secrets")
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    body = urllib.parse.urlencode({"chat_id": chat_id, "text": message}).encode()
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=20) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if not payload.get("ok"):
        raise DataError("Telegram API rejected the message")

def main():
    results, errors = [], []
    for symbol in SYMBOLS:
        try:
            results.append(analyze(symbol))
        except Exception as exc:
            errors.append(f"{symbol}: {type(exc).__name__}: {exc}")
    message = build_message(results, errors) if results else "🛡️ MARKET GUARD\nยังส่งสัญญาณไม่ได้:\n" + "\n".join(errors)
    send_telegram(message)
    print(message)

if __name__ == "__main__":
    main()
