"""Apply the Phase-2 (live data) patch to CryptoMind AI.html. Each replacement must match exactly once."""
import sys
from pathlib import Path

src = Path(sys.argv[1])
dst = Path(sys.argv[2])
h = src.read_text()
R = []


def rep(old, new):
    R.append((old, new))


# --- meta + banner ---------------------------------------------------------
rep('It runs on simulated demo candles. Looks like', 'It runs on live Binance, Bybit and OKX market data served by its FastAPI backend. Looks like')
rep('<div class="banner">Demo data: these candles are simulated in your browser. A published page cannot reach Binance, Bybit or news APIs, so nothing here is a real market signal. Real feeds need the FastAPI backend (see Connect).</div>',
    '<div class="banner" id="banner">Live market data from Binance, Bybit and OKX public APIs via the CryptoMind backend. Signals are rule-based scores on closed candles, not financial advice; paper trading only, no real orders. News, fundamentals, on-chain data and chart vision are not built yet. <span id="bstat" class="m">Connecting to backend…</span></div>')

# --- scanner: discovery controls -------------------------------------------
rep('<section id="s-scan"><div class="panel row">',
    '<section id="s-scan"><div class="panel row">'
    '<label>Exchange<select id="lEx"><option value="binance">Binance</option><option value="bybit">Bybit</option><option value="okx">OKX</option></select></label>'
    '<label>Market<select id="lMt"><option value="spot">Spot</option><option value="linear_perp">Linear perp (USDT/USDC-M)</option><option value="inverse_perp">Inverse perp (COIN-M)</option><option value="linear_delivery">Linear delivery</option><option value="inverse_delivery">Inverse delivery</option></select></label>'
    '<label>Quote (blank = all)<input id="lQ" value="USDT"></label>'
    '<label>Top N by quote volume<input id="lN" type="number" min="1" max="60" value="20"></label>'
    '<label>Timeframe<select id="lTf"><option>1m</option><option>3m</option><option>5m</option><option>15m</option><option>30m</option><option selected>1h</option><option>2h</option><option>4h</option><option>1d</option><option>1w</option><option>1M</option></select></label>'
    '<button class="go" id="lGo">Load live pairs</button></div><div class="panel row">')
rep('<th>Pair</th><th>Price</th><th>24h</th><th>Volume</th>', '<th>Pair</th><th>Price</th><th>24h</th><th>24h quote vol</th>')

# --- futures tab text --------------------------------------------------------
rep('<label>Funding % per 8h (you enter)<input id="ffr" type="number" step="0.001" placeholder="unknown"></label>',
    '<label>Funding % per 8h (live when available, editable)<input id="ffr" type="number" step="0.0001" placeholder="unknown"></label>')
rep('<div class="panel note">DATA UNAVAILABLE in this demo, and never treated as zero: contract discovery (USDT/USDC perps, COIN-M, inverse, dated, new listings, delistings), mark and index price, live funding and next funding time, open interest and its changes, long/short ratios, liquidations, taker flow, order book imbalance, spot-futures basis, leverage limits, and cross-exchange comparison. The filters built on them (funding extremes, squeezes, unusual OI, liquidation activity, new listings) stay off until the exchange connectors exist. Prices below are simulated candles, not futures quotes.</div>',
    '<div class="panel note">Live from the backend for the loaded pairs (perpetual counterpart when the Scanner is on Spot): mark price, funding rate and open interest in the table; index price, next funding time, long/short and taker ratios in the contract detail where the exchange publishes them. Any metric an exchange does not provide shows DATA UNAVAILABLE and is never treated as zero. Still not built: liquidations, OI change history, spot-futures basis, cross-exchange comparison, and the filters that need them (squeezes, unusual OI, liquidation activity). Futures metrics are displayed but not yet part of the signal score.</div>')
rep('<th>Contract</th><th>Last (sim)</th>', '<th>Contract</th><th>Last</th>')

# --- analysis/backtest/paper/connect text ------------------------------------
rep('Labels: swing structure.</div>', 'Labels: swing structure. Analysis uses closed candles only; the forming candle is excluded.</div>')
rep('Simulated data means results prove nothing about live performance.</div>',
    'Runs on the loaded historical candles (up to 400 closed bars per pair, exchange and timeframe from the Scanner). Past results do not predict live performance.</div>')
rep('<button class="go" id="pstep">Step market one bar</button><span class="note">Paper account $10,000 with $100 (1%) risk per trade. No real orders are ever sent. Stepping adds one simulated candle to every pair.</span>',
    '<button class="go" id="pstep">Refresh live candles</button><span class="note">Paper account $10,000 with $100 (1%) risk per trade. No real orders are ever sent. Refreshing downloads the latest candles for every loaded pair and checks open paper trades against every bar since entry, including the forming bar.</span>')
rep('''<li>Backend: FastAPI with REST and WebSocket endpoints, Redis cache, PostgreSQL storage.</li>
<li>Replace <span class="m">gen()</span> in this file with <span class="m">fetch('/api/klines?symbol=…&amp;interval=…')</span> returning <span class="m">{t,o,h,l,c,v}</span> candles. The analysis, signal and backtest code stays the same.</li>
<li>Binance and Bybit cover prices, order books, funding, open interest and liquidations. CoinGecko and CoinMarketCap cover market cap and supply. Treat any metric a provider lacks as unavailable.</li>
<li>Not built here: news and sentiment, on-chain data, chart screenshot vision, AI chat, alerts, order execution.</li></ul></div></section>''',
    '''<li>Connected: this page is served by the CryptoMind FastAPI backend and loads candles from <span class="m">/api/klines</span>, pair lists from <span class="m">/api/tickers</span> and futures metrics from <span class="m">/api/futures</span>. To use another backend, open the page with <span class="m">?api=https://your-backend</span>.</li>
<li>Exchanges: Binance (spot, USDⓈ-M, COIN-M), Bybit (spot, linear, inverse) and OKX (spot, swap, futures); all instruments are discovered from the exchanges, nothing is hardcoded. Market cap, BTC dominance: CoinGecko. Fear &amp; Greed: alternative.me.</li>
<li>Every response carries its source, fetch time and a freshness tag (real-time, delayed, historical, unavailable). Missing metrics are returned as unavailable, never as zero.</li>
<li>Not built yet: news and sentiment, fundamentals and on-chain data, liquidations, chart screenshot vision, AI chat, alerts, WebSocket streaming, PostgreSQL storage. Real-money order execution stays disabled.</li></ul><p class="note" id="conStat"></p></div></section>''')

# --- script: replace simulated data with backend calls ------------------------
rep('''/* ---- simulated data ---- */
const SYMS=[["BTCUSDT",98000],["ETHUSDT",3600],["SOLUSDT",210],["BNBUSDT",680],["XRPUSDT",2.4],["DOGEUSDT",.38],["ADAUSDT",1.05],["AVAXUSDT",42]];
function hash(s){let h=7;for(const c of s)h=(h*31+c.charCodeAt(0))|0;return h}
function rng(s){return()=>{s|=0;s=s+0x6D2B79F5|0;let t=Math.imul(s^s>>>15,1|s);t=t+Math.imul(t^t>>>7,61|t)^t;return((t^t>>>14)>>>0)/4294967296}}
function gen(sym,p0,n=400){const r=rng(hash(sym)),d=[];let p=p0,dr=0,vl=.006;for(let i=0;i<n;i++){if(i%50==0){dr=(r()-.5)*.003;vl=.004+r()*.008}
const o=p,c=o*(1+dr+(r()-.5)*vl*2),h=Math.max(o,c)*(1+r()*vl*.5),l=Math.min(o,c)*(1-r()*vl*.5),v=100+r()*400*(1+Math.abs(c-o)/o*120);d.push({o,h,l,c,v});p=c}return d}''',
    '''/* ---- live data from the CryptoMind backend (replaces the old simulated candle generator) ---- */
const API=new URLSearchParams(location.search).get("api")||"";
let SYMS=[],TICK={},LIVE={},FUTD={},META={ex:"binance",mt:"spot",tf:"1h"},LOADING=false;
const MIN_BARS=100,NBARS=400;
async function api(p){let r;try{r=await fetch(API+p)}catch(e){throw new Error("backend unreachable")}const j=await r.json().catch(()=>({reason:"HTTP "+r.status}));if(!r.ok)throw new Error(j.reason||("HTTP "+r.status));return j}
async function pool(items,k,fn){const out=new Array(items.length);let n=0;await Promise.all(Array.from({length:Math.min(k,items.length)},async()=>{while(n<items.length){const j=n++;try{out[j]={ok:1,v:await fn(items[j])}}catch(e){out[j]={ok:0,e:String(e.message||e)}}}}));return out}
function klines(s){return api(`/api/klines?exchange=${META.ex}&market_type=${META.mt}&symbol=${encodeURIComponent(s)}&interval=${META.tf}&limit=${NBARS}`)}
function bstat(t,bad){$("bstat").textContent=t;$("bstat").className="m"+(bad?" dn":"");if($("conStat"))$("conStat").textContent=t}
function tickQ(){const q=$("lQ").value.trim().toUpperCase();return `/api/tickers?exchange=${META.ex}&market_type=${META.mt}${q?"&quote="+encodeURIComponent(q):""}&status=trading&sort=quote_volume`}
async function load(){if(LOADING)return;LOADING=true;$("lGo").disabled=true;
META={ex:$("lEx").value,mt:$("lMt").value,tf:$("lTf").value};const n=Math.max(1,Math.min(60,+$("lN").value||20));bstat("Loading live pairs…");
try{const t=await api(tickQ()+"&limit="+n);if(!t.data.length)throw new Error("no trading pairs match this exchange / market / quote");
TICK={};t.data.forEach(x=>TICK[x.symbol]=x);
const res=await pool(t.data.map(x=>x.symbol),6,async s=>{const j=await klines(s);return[s,j]});
for(const k in DATA)delete DATA[k];SYMS=[];LIVE={};FUTD={};curF=null;const skip=[];let last=null;
res.forEach((r,k)=>{const s=t.data[k].symbol;if(!r.ok){skip.push(s+" ("+r.e+")");return}const j=r.v[1],cl=j.data.filter(c=>c.closed);
if(cl.length<MIN_BARS){skip.push(s+" (only "+cl.length+" closed candles)");return}DATA[s]=prep(cl);LIVE[s]=j.data.at(-1);SYMS.push([s,cl.at(-1).c]);last=j});
$("pair").innerHTML="";SYMS.forEach(([s])=>$("pair").add(new Option(s,s)));
bstat(`Live: ${META.ex} ${META.mt}, ${META.tf} candles, ${SYMS.length} pairs (top by 24h quote volume) · source ${t.source} · fetched ${t.fetched_at} (${t.freshness})`+(last?` · candles ${last.freshness}`:"")+(skip.length?` · skipped: ${skip.join(", ")}`:""),!SYMS.length);
}catch(e){bstat("No live data: "+e.message+". Nothing is simulated, so the tables stay empty until the backend answers.",true)}
finally{LOADING=false;$("lGo").disabled=false;scan();const on=TABS.find(([k])=>$("s-"+k).classList.contains("on"));if(on)show(on[0])}}''')

rep('const DATA={};SYMS.forEach(([s,p])=>{const d=gen(s,p);DATA[s]=prep(d)});', 'const DATA={};')
rep('function row(s){const P=DATA[s],i=P.d.length-1,c=P.d[i].c,ch=(c/P.d[i-24].c-1)*100,vol=P.d.slice(-24).reduce((a,x)=>a+x.v*x.c,0),sc=scoreAt(P,i).s;',
    'function row(s){const P=DATA[s],i=P.d.length-1,T=TICK[s]||{},c=T.last??P.d[i].c,ch=T.change_pct??null,vol=T.quote_volume??null,sc=scoreAt(P,i).s;')
rep('const k={s:x=>-Math.abs(x.sc),v:x=>-x.vol,c:x=>-Math.abs(x.ch),a:x=>-x.a}[so];',
    'const k={s:x=>-Math.abs(x.sc),v:x=>-(x.vol??-1),c:x=>-Math.abs(x.ch??0),a:x=>-x.a}[so];')
rep('<td class="m ${x.ch>=0?"up":"dn"}">${x.ch.toFixed(2)}%</td><td class="m">${(x.vol/1e6).toFixed(1)}M</td>',
    '<td class="m ${x.ch==null?"wt":x.ch>=0?"up":"dn"}">${x.ch==null?"n/a":x.ch.toFixed(2)+"%"}</td><td class="m">${x.vol==null?"n/a":(x.vol/1e6).toFixed(1)+"M"}</td>')
rep('.join("")||`<tr><td colspan="7">No pairs match these filters. Loosen the signal or volatility filter.</td></tr>`;',
    '.join("")||`<tr><td colspan="7">${SYMS.length?"No pairs match these filters. Loosen the signal or volatility filter.":LOADING?"Loading live pairs…":"No live pairs loaded. Check the banner, then press Load live pairs."}</td></tr>`;')
rep('SYMS.forEach(([s])=>$("pair").add(new Option(s,s)));$("pair").onchange=draw;', '$("lGo").onclick=load;$("pair").onchange=draw;')
rep('function draw(){const s=$("pair").value,', 'function draw(){if(!SYMS.length||!DATA[$("pair").value]){$("sig").innerHTML=$("rep").innerHTML="No live pair loaded.";return}const s=$("pair").value,')

# report text
rep('Pair: ${s}   Exchange: SIMULATED DEMO   Market: n/a   Timeframe: 1H (simulated)\\nPrice: ${f(c)}   Higher-timeframe bias: ${htf>0?"bullish":"bearish"} (4-bar aggregate, not a real 4H)',
    'Pair: ${s}   Exchange: ${META.ex.toUpperCase()}   Market: ${META.mt}   Timeframe: ${META.tf} (last closed candle ${new Date(P.d[i].t).toISOString()})\\nPrice: ${f(c)} (last close)   Higher-timeframe bias: ${htf>0?"bullish":"bearish"} (4-bar aggregate of ${META.tf} candles)')
rep('no.push("Futures, news and fundamentals are DATA UNAVAILABLE in this demo, so they cannot confirm anything");',
    'no.push("News and fundamentals are DATA UNAVAILABLE (not built yet), and futures metrics are not yet part of the score, so they cannot confirm anything");')
rep('Futures, news, fundamentals: DATA UNAVAILABLE. Position size and liquidation: use the Risk tab.',
    'News, fundamentals: DATA UNAVAILABLE. Futures metrics: Futures tab (not scored yet). Position size and liquidation: use the Risk tab.')
rep('<tr><td>Futures positioning, funding, news, fundamentals</td><td class="m wt">DATA UNAVAILABLE</td></tr>',
    '<tr><td>Futures positioning and funding (Futures tab, not scored yet), news, fundamentals</td><td class="m wt">DATA UNAVAILABLE</td></tr>')
rep('Not covered by this demo: higher-timeframe bias, news and fundamentals.', 'Not covered yet: a true higher-timeframe feed, news and fundamentals.')

# paper trading
rep('PT.push({s,side:pl.side,en:pl.entry,sl:pl.sl,tp:pl.tp,', 'PT.push({s,t0:P.d[i].t,side:pl.side,en:pl.entry,sl:pl.sl,tp:pl.tp,')
rep('const p=t.ex??DATA[t.s].d.at(-1).c,', 'const p=t.ex??(LIVE[t.s]?.c??DATA[t.s]?.d.at(-1).c??t.en),')
rep('''$("pstep").onclick=()=>{SYMS.forEach(([s])=>{const P=DATA[s],d=P.d,L=d.length-1,o=d[L].c,c=o*(1+(Math.random()-.5)*2*P.atr[L]/o),h=Math.max(o,c)*(1+Math.random()*.002),l=Math.min(o,c)*(1-Math.random()*.002);d.push({o,h,l,c,v:200+Math.random()*300});DATA[s]=prep(d);PT.filter(t=>t.s==s&&t.st=="Open").forEach(t=>{if(t.side>0?l<=t.sl:h>=t.sl){t.st="Stopped";t.ex=t.sl}else if(t.side>0?h>=t.tp[1]:l<=t.tp[1]){t.st="TP2 hit";t.ex=t.tp[1]}})});scan();paper()};''',
    '''$("pstep").onclick=async()=>{if(!SYMS.length||LOADING)return;const b=$("pstep");b.disabled=true;b.textContent="Refreshing…";
try{const res=await pool(SYMS.map(([s])=>s),6,klines);const err=[];
try{const t=await api(tickQ()+"&limit=10000");t.data.forEach(x=>{if(TICK[x.symbol])TICK[x.symbol]=x})}catch(e){err.push("tickers: "+e.message)}
res.forEach((r,k)=>{const s=SYMS[k][0];if(!r.ok){err.push(s+": "+r.e);return}const all=r.v.data,cl=all.filter(c=>c.closed);if(cl.length>=MIN_BARS)DATA[s]=prep(cl);LIVE[s]=all.at(-1);
PT.filter(t=>t.s==s&&t.st=="Open").forEach(t=>{for(const x of all.filter(x=>x.t>t.t0)){const h=x.h,l=x.l;if(t.side>0?l<=t.sl:h>=t.sl){t.st="Stopped";t.ex=t.sl;break}else if(t.side>0?h>=t.tp[1]:l<=t.tp[1]){t.st="TP2 hit";t.ex=t.tp[1];break}}})});
bstat(`Live: ${META.ex} ${META.mt}, ${META.tf} candles, ${SYMS.length} pairs · refreshed ${new Date().toISOString()}`+(err.length?" · errors: "+err.join("; "):""),err.length==SYMS.length)}
finally{b.disabled=false;b.textContent="Refresh live candles";scan();paper();if($("s-an").classList.contains("on"))draw()}};''')

# futures tab: live mark / funding / OI
rep('let curF=null;', '''let curF=null,FLOAD=false;
function fMt(){return META.mt=="spot"?"linear_perp":META.mt}
function fSym(s){return META.mt=="spot"?(TICK[s]?.unified_symbol||s):s}
function fv(m,k){const x=m&&m[k];return x&&x.status=="ok"?x.value:null}
async function loadFut(){if(FLOAD)return;const need=SYMS.map(([s])=>s).filter(s=>!FUTD[s]);if(!need.length)return;FLOAD=true;
const res=await pool(need,4,s=>api(`/api/futures/${META.ex}/${encodeURIComponent(fSym(s))}?market_type=${fMt()}&include_ratios=false`));
res.forEach((r,k)=>FUTD[need[k]]=r.ok?r.v:{err:r.e});FLOAD=false;if($("s-fut").classList.contains("on"))fut()}
function fcell(s){const F=FUTD[s];if(!F)return`<span class="note">loading…</span>`;if(F.err)return`<span class="wt" title="${F.err.replace(/"/g,"'")}">DATA UNAVAILABLE</span>`;
const m=F.data,mk=fv(m,"mark_price"),fr=fv(m,"funding_rate"),oi=fv(m,"open_interest_value"),u=`<span class="wt">n/a</span>`;
return`${mk==null?u:f(mk)} / ${fr==null?u:(fr*100).toFixed(4)+"%"} / ${oi==null?u:"$"+(oi/1e6).toFixed(1)+"M"}`}''')
rep('function fut(){const flt=$("ff").value;let r=SYMS.map(', 'function fut(){if(SYMS.length)loadFut();const flt=$("ff").value;let r=SYMS.map(')
rep('<td>${x.s} perp</td>', '<td>${fSym(x.s)} ${fMt().replace("_"," ")}${FUTD[x.s]?.symbol&&FUTD[x.s].symbol!=fSym(x.s)?` <span class="note">${FUTD[x.s].symbol}</span>`:""}</td>')
rep('<td>${x.swp||(x.brk?"BOS":"")}</td><td class="wt">DATA UNAVAILABLE</td></tr>`).join("")||`<tr><td colspan="8">No contracts match this filter right now. Try All contracts.</td></tr>`;',
    '<td>${x.swp||(x.brk?"BOS":"")}</td><td class="m">${fcell(x.s)}</td></tr>`).join("")||`<tr><td colspan="8">${SYMS.length?"No contracts match this filter right now. Try All contracts.":"No live pairs loaded (Scanner tab)."}</td></tr>`;')
rep('$("ftb").querySelectorAll("tr[data-s]").forEach(t=>t.onclick=()=>{curF=t.dataset.s;fdet()});if(curF)fdet()}',
    '$("ftb").querySelectorAll("tr[data-s]").forEach(t=>t.onclick=()=>{curF=t.dataset.s;fdet();fdetLive(curF)});if(curF)fdet()}\n'
    '''let FDL={};async function fdetLive(s){$("ffr").value="";$("ffr").dataset.live="";try{const j=await api(`/api/futures/${META.ex}/${encodeURIComponent(fSym(s))}?market_type=${fMt()}&include_ratios=true`);FDL[s]=j;
const m=j.data,fr=fv(m,"funding_rate"),ih=fv(m,"funding_interval_hours");if(fr!=null&&ih){const v=+(fr*100*8/ih).toFixed(6);$("ffr").value=v;$("ffr").dataset.live=v}}catch(e){FDL[s]={err:e.message}}if(curF==s)fdet()}
function flive(s){const j=FDL[s];if(!j)return`<p class="note">Loading live futures metrics…</p>`;if(j.err)return`<p class="wt">Live futures metrics: DATA UNAVAILABLE (${j.err})</p>`;
const L={mark_price:"Mark",index_price:"Index",funding_rate:"Funding rate",next_funding_time:"Next funding",funding_interval_hours:"Funding interval h",open_interest:"Open interest",open_interest_value:"OI value",long_short_account_ratio:"Long/short accounts",top_trader_long_short_ratio:"Top traders L/S",taker_buy_sell_ratio:"Taker buy/sell"};
const cell=(k,x)=>{if(!x||x.status!="ok")return`<div class="kv"><b>${L[k]}</b><span class="m wt" title="${(x?.reason||"").replace(/"/g,"'")}">DATA UNAVAILABLE</span></div>`;let v=x.value;
v=k=="funding_rate"?(v*100).toFixed(4)+"%":k=="next_funding_time"?new Date(v).toISOString().slice(0,16).replace("T"," ")+" UTC":k.endsWith("price")?f(v):k=="open_interest_value"?(v/1e6).toFixed(2)+"M "+(x.unit||""):k=="open_interest"?v.toPrecision(6)+" "+(x.unit||""):(+v).toFixed(3);return`<div class="kv"><b>${L[k]}</b><span class="m">${v}</span></div>`};
return`<p><b>Live ${j.symbol} (${j.market_type}) · ${j.source} · ${j.fetched_at} (${j.freshness})</b></p><div class="grid">${Object.keys(L).map(k=>cell(k,j.data[k])).join("")}</div>`}''')
rep('let fund=`<span class="wt">DATA UNAVAILABLE: enter the current funding rate above</span>`;if(fr!==""&&!isNaN(+fr)){const c=pl.side*nt*(+fr/100)*(hold/8);fund=(c>=0?"Pay ":"Receive ")+"$"+Math.abs(c).toFixed(2)+" over "+hold+"h (your rate, not live)"}',
    'let fund=`<span class="wt">DATA UNAVAILABLE: enter the current funding rate above</span>`;if(fr!==""&&!isNaN(+fr)){const c=pl.side*nt*(+fr/100)*(hold/8);fund=(c>=0?"Pay ":"Receive ")+"$"+Math.abs(c).toFixed(2)+" over "+hold+"h "+(fr==$("ffr").dataset.live?"(live rate, assumed constant)":"(your rate)")}')
rep("if(!pl){el.innerHTML=`<b>${s} perp: WAIT</b><p>Score ${sc} is inside the −5 to +5 band, so no entry, stop or targets are produced.</p>`;return}",
    "if(!pl){el.innerHTML=`<b>${fSym(s)} ${fMt()}: WAIT</b><p>Score ${sc} is inside the −5 to +5 band, so no entry, stop or targets are produced.</p>`+flive(s);return}")
rep('el.innerHTML=`<b>${s} perp: <span class="tag', 'el.innerHTML=`<b>${fSym(s)} ${fMt()}: <span class="tag')
rep('Spot-futures basis and futures confirmation are DATA UNAVAILABLE, so this plan rests on price action alone.</p>`}',
    'Spot-futures basis is DATA UNAVAILABLE and futures metrics are not scored yet, so this plan rests on price action alone.</p>`+flive(s)}')

# backtest guards / colours
rep('$("bgo").onclick=()=>{const o=', '$("bgo").onclick=()=>{if(!SYMS.length){$("bout").innerHTML="No live pairs loaded.";return}const o=')
rep('all.forEach((c,k)=>{x.strokeStyle=cols[k];', 'all.forEach((c,k)=>{x.strokeStyle=cols[k%cols.length];')
rep('rs.forEach(([s],k)=>{x.fillStyle=cols[k];x.fillText(s.replace("USDT",""),6+k*58,14)})};',
    'rs.slice(0,8).forEach(([s],k)=>{x.fillStyle=cols[k];x.fillText(s.replace(/-?USDT.*$/,""),6+k*58,14)})};')

# startup
rep('scan();risk();show("scan");', 'scan();risk();show("scan");load();')

for old, new in R:
    n = h.count(old)
    if n != 1:
        sys.exit(f"replacement matched {n} times: {old[:90]!r}")
    h = h.replace(old, new)
if "Math.random" in h or "gen(" in h:
    sys.exit("simulated data remains")
dst.write_text(h)
print(f"applied {len(R)} replacements -> {dst}")
