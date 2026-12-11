import json, urllib.request, datetime, concurrent.futures, math, os

WIB = datetime.timezone(datetime.timedelta(hours=7))
UA = {'User-Agent': 'Mozilla/5.0'}
BAD = ('usd','stable','tokeniz','fund','swap','financ','warrant','clo','rent',
       'securitize','spiko','midas','janus','stables','yield','deposit',
       'treasury','money market','overnight','xaut','paxg','gho','btcw','wbtc')

def get(url, timeout=20):
    return json.load(urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout))

def ts_fmt(dt):
    return dt.strftime('%d-%m-%Y %H:%M:%S')

def num(v):
    if v is None: return ''
    try: f = float(v)
    except Exception: return str(v)
    return f"{f:,.2f}".replace(',', 'X').replace('.', ',').replace('X', '.')

def ema(vals, n):
    a = 2/(n+1); out = [None]*len(vals); out[n-1] = sum(vals[:n])/n
    for i in range(n, len(vals)):
        out[i] = a*vals[i] + (1-a)*out[i-1]
    return out

def pivots(H, L, w=3):
    hi=[]; lo=[]
    for i in range(w, len(H)-w):
        if H[i] == max(H[i-w:i+w+1]): hi.append(i)
        if L[i] == min(L[i-w:i+w+1]): lo.append(i)
    return hi, lo

def clusters(vals, idx, price, side, tol=0.012):
    out=[]
    for j in idx:
        v=vals[j]
        if side=='above' and v <= price*1.01: continue
        if side=='below' and v >= price*0.99: continue
        if not any(abs(v-o[0])/v < tol for o in out): out.append((v,j))
    out.sort(key=lambda x:x[0], reverse=(side=='below'))
    return out[:4]

def candles(sym, tf):
    u=f'https://api.gateio.ws/api/v4/spot/candlesticks?currency_pair={sym}_USDT&interval={tf}&limit=200'
    for attempt in range(2):
        try:
            d=get(u, 20)
            if isinstance(d, list) and len(d) > 60: return d
        except Exception:
            pass
    return None

def analyze(sym, d):
    n=len(d)
    T=[int(r[0]) for r in d]; O=[float(r[5]) for r in d]; H=[float(r[3]) for r in d]
    L=[float(r[4]) for r in d]; C=[float(r[2]) for r in d]; V=[float(r[6]) for r in d]
    e7,e21,e50 = ema(C,7), ema(C,21), ema(C,50)
    hi,lo = pivots(H,L)
    i=n-1; price=C[i]
    bull = e7[i]>e21[i]>e50[i]
    bear = e7[i]<e21[i]<e50[i]
    bias = 'BULL' if bull else ('BEAR' if bear else 'MIX')
    ph=[j for j in hi if j<i-1]; pl=[j for j in lo if j<i-1]
    if not ph or not pl: return None
    rH=H[ph[-1]]; rL=L[pl[-1]]
    bos=''
    if C[i]>rH and C[i-1]<=rH: bos='BULL'
    elif C[i]<rL and C[i-1]>=rL: bos='BEAR'
    fvg=''
    for k in range(max(2,n-8), n-1):
        if H[k-1]<L[k+1] and H[k-1]<=price<=L[k+1] and min(L[k+1:])>H[k-1]: fvg='BULL'; break
        if L[k-1]>H[k+1] and L[k+1]<=price<=L[k-1] and max(H[k+1:])<L[k-1]: fvg='BEAR'; break
    above=clusters(H,hi,price,'above'); below=clusters(L,lo,price,'below')
    vr=V[i]/(sum(V[-20:])/20) if sum(V[-20:]) else 1
    score=0
    if bias!='MIX': score+=2
    if bos==bias and bos: score+=2
    if fvg==bias and fvg: score+=2
    if above and below: score+=1
    if vr>1.2: score+=1
    if fvg and fvg!=bias: score-=2
    if score<4: return None
    if not bos and not fvg: return None
    dt=datetime.datetime.fromtimestamp(T[i],datetime.timezone.utc).astimezone(WIB)
    return dict(sym=sym, price=price, bias=bias, bos=bos, fvg=fvg, score=score,
                rH=rH, rL=rL, above=above, below=below, vol=vr,
                e7=e7[i], e21=e21[i], e50=e50[i], t=ts_fmt(dt))

def clean_targets(targets, price, side):
    step=max(price*0.01, 0.02) if price<1 else price*0.01
    out=[]
    for t in targets:
        r=round(t,2)
        if not out or (side=='BEAR' and r <= out[-1]-0.01) or (side=='BULL' and r >= out[-1]+0.01):
            out.append(r)
    while len(out)<3:
        prev=out[-1] if out else round(price,2)
        nxt=round(prev-step if side=='BEAR' else prev+step,2)
        if (side=='BEAR' and nxt<prev) or (side=='BULL' and nxt>prev): out.append(nxt)
        else: step*=2
    return out[:3]

def build_signal(a, d15):
    C=[float(r[2]) for r in d15]; H=[float(r[3]) for r in d15]; L=[float(r[4]) for r in d15]
    e7,e21,e50=ema(C,7),ema(C,21),ema(C,50)
    hi,lo=pivots(H,L); price=C[-1]
    side=a['bias']
    if side=='BEAR':
        cands=[H[j] for j in hi if H[j]>price*1.002]+[e21[-1],e7[-1]]
        cands=[v for v in cands if v>price*1.002]
        cands=sorted(set(round(v,6) for v in cands))[:3]
        if not cands: return None
        entry_lo, entry_hi=min(cands), max(cands)
        sl=max(a['rH']*1.002, entry_hi*1.003)
        targets=sorted(set(v for v,_ in a['below'] if v<price*0.995), reverse=True)[:3]
        while len(targets)<3:
            prev=targets[-1] if targets else price
            targets.append(prev-(entry_hi-entry_lo)*1.5)
        targets=clean_targets(targets, price, 'BEAR')
        entry_lo=round(entry_lo,2); entry_hi=round(entry_hi,2); sl=round(sl,2)
        targets=[round(t,2) for t in targets]
        if entry_lo>=entry_hi or sl<=entry_hi or len(set(targets))<3: return None
        mid=(entry_lo+entry_hi)/2
        rr=(mid-targets[0])/(sl-mid)
        if rr<1.2: return None
        note='BOS bear' if a['bos']=='BEAR' else ('FVG bear belum terisi' if a['fvg']=='BEAR' else 'EMA bear 1H/15m')
    else:
        cands=[L[j] for j in lo if L[j]<price*0.998]+[e21[-1],e7[-1]]
        cands=[v for v in cands if v<price*0.998]
        cands=sorted(set(round(v,6) for v in cands), reverse=True)[:3]
        if not cands: return None
        entry_hi, entry_lo=max(cands), min(cands)
        sl=min(a['rL']*0.998, entry_lo*0.997)
        targets=sorted(set(v for v,_ in a['above'] if v>price*1.005))[:3]
        while len(targets)<3:
            prev=targets[-1] if targets else price
            targets.append(prev+(entry_hi-entry_lo)*1.5)
        targets=clean_targets(targets, price, 'BULL')
        entry_lo=round(entry_lo,2); entry_hi=round(entry_hi,2); sl=round(sl,2)
        targets=[round(t,2) for t in targets]
        if entry_lo>=entry_hi or sl>=entry_lo or len(set(targets))<3: return None
        mid=(entry_lo+entry_hi)/2
        rr=(targets[0]-mid)/(mid-sl)
        if rr<1.2: return None
        note='BOS bull' if a['bos']=='BULL' else ('FVG bull belum terisi' if a['fvg']=='BULL' else 'EMA bull 1H/15m')
    if a['vol']>1.25: note += f" + volume {a['vol']:.2f}x"
    return dict(sym=a['sym'], price=a['price'], side=side, entry_lo=entry_lo,
                entry_hi=entry_hi, tp=targets[:3], sl=sl, rr=rr,
                note=note)

FLAG='/home/hermes/.hermes/cache/charts/signal_pause.flag'

def main():
    if os.path.exists(FLAG):
        return
    now=datetime.datetime.now(WIB)
    top=get('https://api.coingecko.com/api/v3/coins/markets?vs_currency=usd&order=market_cap_desc&per_page=250&page=1&price_change_percentage=24h',25)
    tickers=get('https://api.gateio.ws/api/v4/spot/tickers',25)
    pairs={x['currency_pair'] for x in tickers if x['currency_pair'].endswith('_USDT')}
    syms=[]
    for x in top:
        s=x['symbol'].upper(); nm=(x.get('id') or x.get('name') or '').lower()
        vol=x.get('total_volume') or 0
        if s+'_USDT' in pairs and vol>1_000_000 and not any(k in s.lower() or k in nm for k in BAD):
            syms.append(s)
    def fetch(s): return s, candles(s,'1h')
    results=[]
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
        for s,d in ex.map(fetch,syms):
            if d:
                a=analyze(s,d)
                if a and a['price'] >= 0.10: results.append(a)
    results.sort(key=lambda x:(-x['score'],-x['vol']))
    candidates=[]
    for a in results[:30]:
        d15=candles(a['sym'],'15m')
        if not d15: continue
        b=build_signal(a,d15)
        if b: candidates.append(b)
    candidates.sort(key=lambda x:-x['rr'])
    strong=[b for b in candidates if b['rr']>=3.0][:3]
    picks=list(strong)
    for b in candidates:
        if len(picks)>=3: break
        if b not in picks: picks.append(b)
    picks=picks[:3]
    out=['**SINYAL TRADING CLEA**', f'**Periode:** {ts_fmt(now)} WIB', '']
    if not picks:
        out += ['Tidak ada sinyal yang lolos filter pada jam ini.', '']
    for b in picks:
        arrow='🟢 LONG' if b['side']=='BULL' else '🔴 SHORT'
        out += [f"**{b['sym']} - {num(b['price'])}**", arrow,
                f"👉 **ENTRI** : {num(b['entry_lo'])}–{num(b['entry_hi'])}",
                f"1️⃣ **TP1** : {num(b['tp'][0])}",
                f"2️⃣ **TP2** : {num(b['tp'][1])}",
                f"3️⃣ **TP3** : {num(b['tp'][2])}",
                f"⛔️ **SL** : {num(b['sl'])}",
                f"♻️ **RR** : {num(b['rr'])}", '',
                f"📝 **NOTE** : {b['note']}{' · RR di bawah 3' if b['rr']<3 else ''}. Tunggu retest; kalau nggak balik ke zona, skip.", '',
                '———————————', '']
    out += ['Sumber: CoinGecko top 250 + Gate.io spot 1H/15m. DYOR, ya — ini bukan nasihat investasi.']
    print('\n'.join(out))

if __name__=='__main__':
    main()
