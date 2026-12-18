#!/usr/bin/env python3
"""Research-only, no-lookahead MTF backtest for Market Guard.

Downloads public OHLC data at runtime. Results are proxies, not Wisdom MT5 fills.
XAU provider timestamps are treated consistently across its own timeframes; verify
provider server timezone before any session-based interpretation.
"""
import csv, json, math, os, sys, time, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

END = datetime.now(timezone.utc).replace(second=0, microsecond=0)
START = END - timedelta(days=18)  # Keep M15 request below the 2,000-row preview cap.
OUT = Path("backtest-results")
OUT.mkdir(exist_ok=True)
USER_AGENT = "MarketGuard-Research/1.0"
SYMBOLS = ("XAUUSD", "BTCUSD")
TIMEFRAMES = {"M15": 900, "H1": 3600, "H4": 14400}
# Costs: Binance spot taker proxy 10 bps per side; XAU spread uses provider
# Spread field when available. No invented commission/slippage for gold.
BTC_FEE_PER_SIDE = 0.001

def get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))

def parse_dt(v):
    if isinstance(v, (int, float)):
        return datetime.fromtimestamp(v / 1000 if v > 10_000_000_000 else v, timezone.utc)
    s = str(v).replace("Z", "+00:00")
    d = datetime.fromisoformat(s)
    return d.replace(tzinfo=timezone.utc) if d.tzinfo is None else d.astimezone(timezone.utc)

def normalize(row):
    if isinstance(row, dict):
        low = {str(k).lower(): v for k, v in row.items()}
        t = low.get("timestamp", low.get("time", low.get("opentime", low.get("date"))))
        return {"t": parse_dt(t), "o": float(low.get("open")), "h": float(low.get("high")),
                "l": float(low.get("low")), "c": float(low.get("close")),
                "spread": float(low.get("spread") or 0)}
    # Binance kline [openTime, open, high, low, close, volume, ...]
    return {"t": parse_dt(row[0]), "o": float(row[1]), "h": float(row[2]),
            "l": float(row[3]), "c": float(row[4]), "spread": 0.0}

def fetch_xau(tf):
    params = urllib.parse.urlencode({"symbol":"XAUUSD","tf":tf,
        "from":START.date().isoformat(),"to":END.date().isoformat(),"format":"json"})
    payload = get_json("https://www.algospecial.com/api/ohlc.php?"+params)
    rows = payload if isinstance(payload, list) else payload.get("data", [])
    if isinstance(rows, dict):
        rows = rows.get("bars", rows.get("candles", rows.get("rows", [])))
    if not isinstance(rows, list):
        raise ValueError(f"unexpected XAU payload schema: {list(payload) if isinstance(payload,dict) else type(payload).__name__}")
    print(f"XAU {tf}: provider returned {len(rows)} rows")
    bars = [normalize(x) for x in rows]
    return sorted({b["t"]:b for b in bars}.values(), key=lambda x:x["t"])

def fetch_btc(tf):
    interval = {"M15":"15m","H1":"1h","H4":"4h"}[tf]
    start_ms = int(START.timestamp()*1000)
    end_ms = int(END.timestamp()*1000)
    rows, cursor = [], start_ms
    while cursor < end_ms:
        url = "https://data-api.binance.vision/api/v3/klines?"+urllib.parse.urlencode(
            {"symbol":"BTCUSDT","interval":interval,"startTime":cursor,"endTime":end_ms,"limit":1000})
        batch = get_json(url)
        if not batch: break
        rows.extend(batch)
        nxt = int(batch[-1][0]) + TIMEFRAMES[tf]*1000
        if nxt <= cursor: break
        cursor = nxt
        if len(batch) < 1000: break
        time.sleep(0.15)
    bars = [normalize(x) for x in rows]
    # Drop the currently forming candle.
    return [b for b in bars if b["t"] + timedelta(seconds=TIMEFRAMES[tf]) <= END]

def ema(values, n):
    if len(values) < n: return None
    v = sum(values[:n])/n
    a = 2/(n+1)
    for x in values[n:]: v = x*a + v*(1-a)
    return v

def trend(bars):
    cs = [b["c"] for b in bars]
    e20, e50 = ema(cs,20), ema(cs,50)
    if e20 is None or e50 is None: return "SIDEWAYS"
    if e20 > e50 and cs[-1] > e20: return "BUY"
    if e20 < e50 and cs[-1] < e20: return "SELL"
    return "SIDEWAYS"

def rsi(cs, n=14):
    if len(cs) < n+1: return 50.0
    dif = [cs[i]-cs[i-1] for i in range(1,len(cs))]
    gains=[max(x,0) for x in dif[-n:]]
    losses=[max(-x,0) for x in dif[-n:]]
    ag=sum(gains)/n; al=sum(losses)/n
    return 100.0 if al==0 else 100-100/(1+ag/al)

def atr(bars,n=14):
    if len(bars)<n+1:return None
    tr=[]
    for i in range(1,len(bars)):
        b,p=bars[i],bars[i-1]
        tr.append(max(b["h"]-b["l"],abs(b["h"]-p["c"]),abs(b["l"]-p["c"])))
    return sum(tr[-n:])/n

def ict(h1, side):
    if len(h1)<30:return False
    sweep=False
    for i in range(max(20,len(h1)-5),len(h1)):
        prior=h1[max(0,i-20):i]; b=h1[i]
        if side=="BUY" and b["l"]<min(x["l"] for x in prior) and b["c"]>min(x["l"] for x in prior): sweep=True
        if side=="SELL" and b["h"]>max(x["h"] for x in prior) and b["c"]<max(x["h"] for x in prior): sweep=True
    last=h1[-1]; avg=sum(abs(x["c"]-x["o"]) for x in h1[-11:-1])/10
    disp=(last["c"]>last["o"] if side=="BUY" else last["c"]<last["o"]) and avg>0 and abs(last["c"]-last["o"])>=1.2*avg
    prev=h1[-3]
    gap=last["l"]>prev["h"] if side=="BUY" else last["h"]<prev["l"]
    return sweep and disp and gap

def metrics(trades):
    if not trades:return {"trades":0,"win_rate_pct":None,"expectancy_R":None,"profit_factor":None,"max_drawdown_R":None}
    rs=[x["net_R"] for x in trades]
    wins=sum(x for x in rs if x>0); losses=-sum(x for x in rs if x<0)
    eq=peak=0; dd=0
    for x in rs:
        eq+=x; peak=max(peak,eq); dd=max(dd,peak-eq)
    return {"trades":len(rs),"wins":sum(x>0 for x in rs),"losses":sum(x<0 for x in rs),
            "win_rate_pct":round(100*sum(x>0 for x in rs)/len(rs),2),
            "expectancy_R":round(sum(rs)/len(rs),4),
            "profit_factor":round(wins/losses,3) if losses else None,
            "max_drawdown_R":round(dd,3),"net_R":round(sum(rs),3)}

def backtest(symbol, data):
    m15,h1,h4=(data[x] for x in ("M15","H1","H4"))
    counts = {"M15":len(m15),"H1":len(h1),"H4":len(h4)}
    if min(counts.values())<60: raise ValueError(f"insufficient bars: {counts}")
    trades=[]; last_exit=-1
    for i in range(60,len(m15)-2):
        signal_bar=m15[i]
        decision=signal_bar["t"]+timedelta(seconds=900)
        hs=[b for b in h1 if b["t"]+timedelta(hours=1)<=decision]
        fs=[b for b in h4 if b["t"]+timedelta(hours=4)<=decision]
        ms=m15[:i+1]
        if len(hs)<30 or len(fs)<50 or i<=last_exit: continue
        side=trend(fs[-160:]); hside=trend(hs[-160:])
        if side not in ("BUY","SELL") or side!=hside or not ict(hs[-160:],side):continue
        r=rsi([b["c"] for b in ms])
        prev=ms[-2]
        trigger=signal_bar["c"]>prev["h"] if side=="BUY" else signal_bar["c"]<prev["l"]
        r_ok=(48<=r<=68) if side=="BUY" else (32<=r<=52)
        if not trigger or not r_ok:continue
        # Conservative execution: next bar open, not signal candle close.
        nxt=m15[i+1]; entry=nxt["o"]
        av=atr(ms)
        if not av:continue
        sl=min(signal_bar["l"],entry-1.2*av) if side=="BUY" else max(signal_bar["h"],entry+1.2*av)
        risk=entry-sl if side=="BUY" else sl-entry
        if risk<=0:continue
        tp1=entry+(1.5*risk if side=="BUY" else -1.5*risk)
        tp2=entry+(2.2*risk if side=="BUY" else -2.2*risk)
        outcome=None; exit_idx=None; tp1hit=False
        for j in range(i+1,min(i+1+96,len(m15))):
            b=m15[j]
            # Conservative same-bar ambiguity: stop wins if stop and target both touched.
            stop=(b["l"]<=sl if side=="BUY" else b["h"]>=sl)
            t2=(b["h"]>=tp2 if side=="BUY" else b["l"]<=tp2)
            t1=(b["h"]>=tp1 if side=="BUY" else b["l"]<=tp1)
            if stop:
                outcome=(0.5*1.5-0.5*1.0) if tp1hit else -1.0
                exit_idx=j; break
            if t2:
                outcome=2.2; exit_idx=j; break
            if t1 and not tp1hit: tp1hit=True
        if outcome is None:
            exit_idx=min(i+96,len(m15)-1)
            px=m15[exit_idx]["c"]
            outcome=((px-entry)/risk if side=="BUY" else (entry-px)/risk)
        # Fee estimate only for BTC spot; XAU spread data may be present but is not
        # reliably normalized across providers, so report gross and flag costs.
        gross=outcome
        fee_R=(2*BTC_FEE_PER_SIDE*entry/risk) if symbol=="BTCUSD" else 0.0
        net=gross-fee_R
        trades.append({"time":signal_bar["t"].isoformat(),"side":side,"entry":round(entry,5),
                       "sl":round(sl,5),"tp1":round(tp1,5),"tp2":round(tp2,5),
                       "gross_R":round(gross,4),"estimated_cost_R":round(fee_R,4),
                       "net_R":round(net,4),"tp1_hit":tp1hit})
        last_exit=exit_idx
    return {"symbol":symbol,"period_start":START.isoformat(),"period_end":END.isoformat(),
            "data":{"M15":len(m15),"H1":len(h1),"H4":len(h4)},
            "cost_model":"BTC: 0.10% per side proxy; XAU: gross only, spread/commission unavailable or unverified",
            "performance":metrics(trades),"trades":trades}

def main():
    reports=[]
    for sym in SYMBOLS:
        fetch=fetch_xau if sym=="XAUUSD" else fetch_btc
        try:
            data={tf:fetch(tf) for tf in TIMEFRAMES}
            report=backtest(sym,data)
            report["data_source"]="AlgoSpecial free OHLC preview (XAUUSD)" if sym=="XAUUSD" else "Binance public BTCUSDT spot klines"
            reports.append(report)
        except Exception as e:
            reports.append({"symbol":sym,"error":f"{type(e).__name__}: {e}","performance":metrics([])})
    result={"generated_at":datetime.now(timezone.utc).isoformat(),"method":"4H EMA20/50 bias + closed H1 EMA20/50 and sweep/displacement/FVG + closed M15 previous-bar breakout + RSI; next-M15-open execution; SL/TP baseline",
            "warning":"Research-only proxy. Not Wisdom MT5 execution. XAU provider timestamps are broker-server time with timezone not verified. No spread/commission/slippage verified for XAU. BTC fee is a proxy. Short sample is not evidence of predictive edge.",
            "results":reports}
    (OUT/"summary.json").write_text(json.dumps(result,indent=2),encoding="utf-8")
    with (OUT/"summary.csv").open("w",newline="",encoding="utf-8") as f:
        w=csv.writer(f); w.writerow(["symbol","bars_M15","bars_H1","bars_H4","trades","win_rate_pct","expectancy_R","profit_factor","max_drawdown_R","net_R","error"])
        for x in reports:
            p=x.get("performance",{})
            d=x.get("data",{})
            w.writerow([x["symbol"],d.get("M15"),d.get("H1"),d.get("H4"),p.get("trades"),p.get("win_rate_pct"),p.get("expectancy_R"),p.get("profit_factor"),p.get("max_drawdown_R"),p.get("net_R"),x.get("error","")])
    print(json.dumps(result,indent=2))
    if all("error" in x for x in reports): sys.exit(1)

if __name__=="__main__": main()
