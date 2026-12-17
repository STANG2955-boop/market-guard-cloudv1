const BASE = "https://biquote.io/api";
const SYMBOLS = ["XAUUSD", "BTCUSD"];
const MAX_AGE_SECONDS = 90;
const DIVERGENCE_LIMIT_PCT = 0.75;
const MAX_ACTIVE_PER_SYMBOL = 1;
const MAX_NEW_PLANS_PER_DAY = 3;
const BANGKOK_OFFSET_MS = 7 * 60 * 60 * 1000;

function bangkokParts(date = new Date()) {
  const d = new Date(date.getTime() + BANGKOK_OFFSET_MS);
  return {
    day: d.toISOString().slice(0, 10),
    hhmm: d.toISOString().slice(11, 16)
  };
}
async function json(url) {
  const r = await fetch(url, { headers: { "User-Agent": "MarketGuard/3.0" } });
  if (!r.ok) throw new Error(`HTTP ${r.status} from data provider`);
  return r.json();
}
async function quote(symbol) {
  const q = await json(`${BASE}/${symbol}?allowStale=false`);
  if (q.marketState !== "open" || q.stale || !q.timestamp) throw new Error(`${symbol}: market closed/stale`);
  const time = Date.parse(q.timestamp);
  const age = (Date.now() - time) / 1000;
  const bid = Number(q.bid), ask = Number(q.ask);
  if (!Number.isFinite(time) || age < -30 || age > MAX_AGE_SECONDS || !(bid > 0) || !(ask >= bid)) {
    throw new Error(`${symbol}: invalid or stale quote`);
  }
  return { bid, ask, mid: (bid + ask) / 2, timestamp: q.timestamp, age, source: q.source || "Biquote" };
}
async function candles(symbol, interval) {
  const u = new URL(`${BASE}/${symbol}/ohlc`);
  u.searchParams.set("interval", interval);
  u.searchParams.set("limit", "160");
  const p = await json(u);
  const bars = (p.bars || []).filter(b => !b.isOpen);
  if (bars.length < 60) throw new Error(`${symbol} ${interval}: insufficient closed candles`);
  return bars.map(b => ({ open:+b.open, high:+b.high, low:+b.low, close:+b.close }));
}
function ema(xs, n) {
  let v = xs.slice(0,n).reduce((a,b)=>a+b,0)/n;
  const k = 2/(n+1);
  for (const x of xs.slice(n)) v = x*k + v*(1-k);
  return v;
}
function trend(bars) {
  const c = bars.map(x=>x.close), fast=ema(c,20), slow=ema(c,50);
  return fast>slow && c.at(-1)>fast ? "BUY" : fast<slow && c.at(-1)<fast ? "SELL" : "SIDEWAYS";
}
function atr(bars,n=14) {
  const tr=[];
  for(let i=1;i<bars.length;i++){
    const b=bars[i], p=bars[i-1].close;
    tr.push(Math.max(b.high-b.low,Math.abs(b.high-p),Math.abs(b.low-p)));
  }
  return tr.slice(-n).reduce((a,b)=>a+b,0)/n;
}
function rsi(bars,n=14) {
  const d=bars.slice(1).map((b,i)=>b.close-bars[i].close).slice(-n);
  const gain=d.reduce((a,x)=>a+Math.max(0,x),0)/n;
  const loss=d.reduce((a,x)=>a+Math.max(0,-x),0)/n;
  return loss===0?100:100-100/(1+gain/loss);
}
async function btcReference() {
  const p=await json("https://api.binance.com/api/v3/ticker/price?symbol=BTCUSDT");
  const price=Number(p.price);
  if(!(price>0)) throw new Error("Binance BTC spot invalid");
  return price;
}
async function eventsBlock(now) {
  const p=await json(`${BASE}/calendar/upcoming?countries=US&importance=high&limit=50`);
  const events=(Array.isArray(p)?p:[]).filter(e=>e.timeMode==="exact"&&e.time)
    .map(e=>({...e,ms:Date.parse(e.time)})).filter(e=>Number.isFinite(e.ms)&&e.ms>=now-15*60000&&e.ms<=now+30*60000);
  return events.sort((a,b)=>a.ms-b.ms)[0]||null;
}
function fmt(x) { return x==null?"-":Number(x).toFixed(5).replace(/0+$/,"").replace(/\.$/,""); }
async function telegram(env, text) {
  if(!env.TELEGRAM_BOT_TOKEN||!env.TELEGRAM_CHAT_ID) throw new Error("Telegram secrets are not configured");
  const r=await fetch(`https://api.telegram.org/bot${env.TELEGRAM_BOT_TOKEN}/sendMessage`,{
    method:"POST",headers:{"content-type":"application/json"},
    body:JSON.stringify({chat_id:env.TELEGRAM_CHAT_ID,text,disable_web_page_preview:true})
  });
  const p=await r.json();
  if(!r.ok||!p.ok) throw new Error(`Telegram API rejected message: ${p.description||r.status}`);
}
async function analyze(symbol, q, btc, newsBlocked) {
  const [h4,h1,m15]=await Promise.all([candles(symbol,"4h"),candles(symbol,"1h"),candles(symbol,"15m")]);
  const t4=trend(h4), t1=trend(h1), r=rsi(m15), vol=atr(m15);
  const last=m15.at(-1), prev=m15.at(-2), closes=m15.map(x=>x.close);
  let side=null, entry=null, sl=null, tp1=null, tp2=null;
  if(t4==="BUY"&&t1==="BUY"&&last.close>prev.high&&r>=48&&r<=68){
    side="BUY";entry=q.ask;sl=Math.min(last.low,entry-1.2*vol);
    const risk=entry-sl;if(risk>0){tp1=entry+1.5*risk;tp2=entry+2.2*risk;}else side=null;
  } else if(t4==="SELL"&&t1==="SELL"&&last.close<prev.low&&r>=32&&r<=52){
    side="SELL";entry=q.bid;sl=Math.max(last.high,entry+1.2*vol);
    const risk=sl-entry;if(risk>0){tp1=entry-1.5*risk;tp2=entry-2.2*risk;}else side=null;
  }
  let conflict=false;
  if(symbol==="BTCUSD"){
    const d=Math.abs(q.mid-btc)/btc*100;
    if(d>DIVERGENCE_LIMIT_PCT){side=null;conflict=true;}
  }
  if(newsBlocked) side=null;
  return {symbol,trend4h:t4,trend1h:t1,price:q.mid,spread:q.ask-q.bid,rsi:r,quoteAge:q.age,quoteTime:q.timestamp,source:q.source,side,entry,sl,tp1,tp2,conflict,newsBlocked};
}
async function run(env, ctx, scheduled=false) {
  const now=Date.now(), local=bangkokParts(new Date(now));
  const key="state-v1";
  const state=await env.MARKET_GUARD_STATE.get(key,"json")||{plans:{},daily:{}};
  if(state.day!==local.day){state.day=local.day;state.daily={};}
  const alerts=[], results=[], errors=[];
  let btc=null, news=null, calendarVerified=true;
  try{btc=await btcReference();}catch(e){errors.push("BTC cross-check unavailable; BTC new setups blocked");}
  try{news=await eventsBlock(now);}catch(e){calendarVerified=false;errors.push("USD economic calendar unavailable; macro event filter not verified; new setups blocked");}
  const newsBlocked=!!news || !calendarVerified;
  for(const symbol of SYMBOLS){
    try{
      const q=await quote(symbol);
      const p=state.plans[symbol];
      if(p&&["PENDING","ACTIVE","TP1_HIT"].includes(p.status)){
        const px=p.side==="BUY"?q.bid:q.ask;
        if(p.status==="PENDING"){
          if(now>Date.parse(p.expiresAt)){p.status="EXPIRED";alerts.push(`⌛ ${symbol} แผนหมดอายุ`);}
          else if(p.side==="BUY"?q.ask<=p.entry:q.bid>=p.entry){p.status="ACTIVE";p.enteredAt=new Date(now).toISOString();alerts.push(`🎯 ${symbol} แตะ Entry ${fmt(p.entry)} — ตรวจราคา Wisdom MT5 ก่อนตัดสินใจ`);}
        }else{
          const stop=p.side==="BUY"?px<=p.sl:px>=p.sl;
          const t2=p.side==="BUY"?px>=p.tp2:px<=p.tp2;
          const t1=p.side==="BUY"?px>=p.tp1:px<=p.tp1;
          if(stop){p.status=p.tp1Hit?"SL_AFTER_TP1":"SL_HIT";alerts.push(`🛑 ${symbol} แตะ SL ${fmt(p.sl)}`);}
          else if(t2){p.status="TP2_HIT";alerts.push(`🏁 ${symbol} แตะ TP2 ${fmt(p.tp2)}`);}
          else if(t1&&!p.tp1Hit){p.tp1Hit=true;p.status="TP1_HIT";alerts.push(`✅ ${symbol} แตะ TP1 ${fmt(p.tp1)}`);}
        }
      }
      const btcPrice=btc;
      const a=await analyze(symbol,q,btcPrice,newsBlocked);
      if(symbol==="BTCUSD"&&!btc){a.side=null;a.conflict=true;}
      results.push(a);
      const live=state.plans[symbol]&&["PENDING","ACTIVE","TP1_HIT"].includes(state.plans[symbol].status);
      if(a.side&&!live&&(state.daily[local.day]||0)<MAX_NEW_PLANS_PER_DAY){
        state.plans[symbol]={symbol,side:a.side,entry:a.entry,sl:a.sl,tp1:a.tp1,tp2:a.tp2,status:"PENDING",createdAt:new Date(now).toISOString(),expiresAt:new Date(now+86400000).toISOString(),tp1Hit:false};
        state.daily[local.day]=(state.daily[local.day]||0)+1;
        alerts.push(`🆕 ${symbol} ${a.side} แผนใหม่ Entry ${fmt(a.entry)} | SL ${fmt(a.sl)} | TP1 ${fmt(a.tp1)} | TP2 ${fmt(a.tp2)} — PENDING`);
      }
    }catch(e){errors.push(`${symbol}: ${e.message}`);}
  }
  const summaryTime=["09:37","13:00","17:00"].includes(local.hhmm);
  const shouldSend=scheduled||summaryTime||alerts.length>0;
  if(shouldSend){
    const lines=["🛡️ MARKET GUARD LIVE MONITOR",`เวลาไทย ${local.day} ${local.hhmm}`,"ตรวจราคาทุก 5 นาที | XAUUSD, BTCUSD","4H เทรนด์ / 1H ยืนยัน / 15M จังหวะ","ราคาเป็น feed อ้างอิง ไม่ใช่ราคา execution ของ Wisdom MT5"];
    if(btc)lines.push(`Binance BTCUSDT: ${fmt(btc)}`);
    if(news)lines.push(`📰 ข่าว USD สำคัญใกล้เวลา: ${news.name||"USD event"}`);\n    if(!calendarVerified)lines.push("⛔ ตรวจปฏิทินข่าวไม่ได้ — งดสร้างแผนใหม่ในรอบนี้");
    if(alerts.length)lines.push("แจ้งเตือน:",...alerts);
    for(const a of results){
      lines.push("",`${a.symbol}: 4H ${a.trend4h} / 1H ${a.trend1h} | ราคา ${fmt(a.price)} | RSI ${a.rsi.toFixed(1)} | spread ${fmt(a.spread)} | quote age ${a.quoteAge.toFixed(0)}s`);
      if(a.conflict)lines.push("⛔ ราคา BTC ขัดแย้ง/ตรวจสอบข้ามแหล่งไม่ได้ — งดแผน");
      if(a.newsBlocked)lines.push("⛔ ใกล้ข่าว USD — งดแผนใหม่");
      if(a.side)lines.push(`แผน ${a.side}: Entry ${fmt(a.entry)} | SL ${fmt(a.sl)} | TP1 ${fmt(a.tp1)} | TP2 ${fmt(a.tp2)}`);
      else lines.push("WAIT — ไม่มีสัญญาณครบเงื่อนไข");
    }
    if(errors.length)lines.push("⚠️",...errors);
    lines.push("ความเสี่ยงที่ตั้งไว้ 1% ต่อแผน แต่ยังไม่คำนวณ Lot; ต้องตรวจสัญญา Wisdom MT5 ก่อน","ไม่มีการส่งคำสั่งซื้อขายอัตโนมัติ | ไม่รับประกันผลตอบแทน");
    await telegram(env,lines.join("\n"));
  }
  await env.MARKET_GUARD_STATE.put(key,JSON.stringify(state));
}
export default {
  async scheduled(controller,env,ctx){const isDailyReport=controller.cron!=="*/5 * * * *";await run(env,ctx,isDailyReport);},
  async fetch(request,env,ctx){
    const url=new URL(request.url);
    if(url.pathname==="/health")return Response.json({ok:true,service:"Market Guard Live Monitor",interval:"5m"});
    if(url.pathname==="/run"&&request.method==="POST"){
      const auth=request.headers.get("authorization");
      if(!env.HEALTHCHECK_SECRET||auth!==`Bearer ${env.HEALTHCHECK_SECRET}`)return new Response("Unauthorized",{status:401});
      ctx.waitUntil(run(env,ctx,true));
      return Response.json({accepted:true});
    }
    return new Response("Not found",{status:404});
  }
};
