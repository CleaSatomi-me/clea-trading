import json, urllib.request, datetime, concurrent.futures, math, os

WIB = datetime.timezone(datetime.timedelta(hours=7))
UA = {'User-Agent': 'Mozilla/5.0'}
SYMBOL_MAP = {}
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
    api_sym=SYMBOL_MAP.get(sym, sym+'-USDT')
    u=f'https://open-api.bingx.com/openApi/swap/v2/quote/klines?symbol={api_sym}&interval={tf}&limit=200'
    for attempt in range(2):
        try:
            d=get(u, 20)
            rows=d.get('data') if isinstance(d,dict) else None
            if isinstance(rows,list) and len(rows)>60:
                out=[]
                for r in rows:
                    out.append([int(r['time'])//1000,float(r['open']),float(r['high']),
                                float(r['low']),float(r['close']),float(r['volume']),0])
                return out
        except Exception:
            pass
    return None

def analyze(sym, d):
    n=len(d)
    T=[int(r[0]) for r in d]; O=[float(r[1]) for r in d]; H=[float(r[2]) for r in d]
    L=[float(r[3]) for r in d]; C=[float(r[4]) for r in d]; V=[float(r[5]) for r in d]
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
                atr1h=atr14(H,L,C) or 0.0,
                e7=e7[i], e21=e21[i], e50=e50[i], t=ts_fmt(dt))

def atr14(H, L, C, n=14):
    """Average True Range — ukuran noise per candle."""
    trs=[]
    for i in range(1, len(C)):
        tr = max(H[i]-L[i], abs(H[i]-C[i-1]), abs(L[i]-C[i-1]))
        trs.append(tr)
    if len(trs) < n: return None
    return sum(trs[-n:]) / n

def volume_zones(H, L, C, V, bars=200, buckets=40, top_n=2):
    """Volume profile: temukan rentang harga tempat volume menumpuk.

    Mengembalikan daftar zona {'lo','hi','vol_pct','touches'} diurutkan dari
    volume terbesar. Zona = lebar bucket x lebar bin, digabung jadi pita.
    Dipakai untuk: (a) tahu di mana support/resistance 'berbobot', (b) melarang
    menaruh stop di DALAM zona padat karena itu tempat harga paling sering bolak-balik.
    """
    n = min(bars, len(C))
    if n < 50: return []
    Hs, Ls, Cs, Vs = H[-n:], L[-n:], C[-n:], V[-n:]
    lo, hi = min(Ls), max(Hs)
    if hi <= lo: return []
    step = (hi-lo)/buckets
    if step <= 0: return []
    prof = [0.0]*buckets
    for h, l, c, v in zip(Hs, Ls, Cs, Vs):
        # sebar volume candle ke semua bin yang disentuhnya
        b0 = max(0, min(buckets-1, int((l-lo)/step)))
        b1 = max(0, min(buckets-1, int((h-lo)/step)))
        span = b1-b0+1
        for b in range(b0, b1+1):
            prof[b] += v/span
    total = sum(prof) or 1.0
    # ambil top_n bin terpadat, lalu lebarkan ke bin tetangga yang >=60% puncak
    order = sorted(range(buckets), key=lambda b: -prof[b])
    zones = []
    used = set()
    for b in order:
        if len(zones) >= top_n: break
        if b in used: continue
        peak = prof[b]
        if peak/total < 0.02: break
        a = b
        while a-1 >= 0 and prof[a-1] >= peak*0.6 and (a-1) not in used: a -= 1
        z = b
        while z+1 < buckets and prof[z+1] >= peak*0.6 and (z+1) not in used: z += 1
        for k in range(a, z+1): used.add(k)
        vsum = sum(prof[a:z+1])
        zones.append({"lo": lo+a*step, "hi": lo+(z+1)*step,
                      "vol_pct": vsum/total*100,
                      "mid": lo+(a+z+1)/2*step})
    zones.sort(key=lambda x: -x['vol_pct'])
    return zones

def zone_containing(zones, price, pad=0.0):
    """Zona yang memuat harga (dengan toleransi pad dalam satuan harga)."""
    for z in zones:
        if z['lo']-pad <= price <= z['hi']+pad:
            return z
    return None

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

def rnd(v, price):
    """Bulatkan sesuai skala harga.

    Penting: jumlah desimal harus dipilih supaya tick pembulatan jauh lebih kecil
    dari lebar entry zone. Versi lama memberi 5 desimal untuk harga 0,0134 —
    tick 1e-5 ternyata lebih lebar dari zone 1,37e-5, sehingga batas zone bergeser
    dan lebar zone melebar jadi 0,58 ATR padahal targetnya 0,40.
    """
    a=abs(price)
    if a<=0: return round(v,8)
    import math
    d = int(math.ceil(-math.log10(a))) + 4      # tick ~ 1e-4 dari harga
    d = max(2, min(8, d))
    return round(v, d)

def targets_from_risk(worst, risk, side, price, clusters_list, max_r=4.0, min_r=1.0):
    """TP ditentukan STRUKTUR, kelayakan ditentukan RISIKO.

    Urutan ini penting. Versi sebelumnya menghitung TP = worst ± risk*1.5/2.5/3.5,
    artinya RR selalu >=1.5 secara matematis — filter "rr<1.2" jadi tidak pernah
    bisa menolak apa pun. Sekarang TP diambil dari level pivot nyata, lalu:
      - level lebih dekat dari 1R  -> dibuang (tidak ada ruang)
      - level lebih jauh dari 4R   -> dipotong ke 4R (target fantasi)
      - kurang dari 3 level        -> sisanya diisi kelipatan R sebagai pelengkap
    Dengan begitu RR benar-benar mengukur ruang yang tersedia, bukan hasil hitungan sendiri.
    """
    below = (lambda v: v < worst*0.999) if side=='BEAR' else (lambda v: v > worst*1.001)
    cap_far = worst - risk*max_r if side=='BEAR' else worst + risk*max_r
    cand = sorted({v for v,_ in clusters_list if below(v)}, key=lambda v: abs(v-worst))
    picked=[]
    for v in cand:
        r = abs(v-worst)/risk
        if r < min_r: continue          # terlalu mepet, tidak ada ruang
        # potong hanya bila MELEBIHI 4R; jangan geser yang sudah dekat
        if side=='BEAR': v = max(v, cap_far)
        else:            v = min(v, cap_far)
        v = rnd(v, price)
        if picked and abs(v-picked[-1]) < risk*0.15: continue   # jangan menumpuk
        picked.append(v)
        if len(picked)==3: break
    # pelengkap kalau struktur tidak menyediakan 3 level
    m = 1.0
    while len(picked) < 3:
        m += 1.0
        v = worst - risk*m if side=='BEAR' else worst + risk*m
        v = rnd(v, price)
        if picked and abs(v-picked[-1]) < risk*0.15: continue
        picked.append(v)
    picked = picked[:3]
    # urutkan sesuai arah: TP1 selalu yang terdekat dari harga fill
    picked.sort(key=lambda v: abs(v-worst))
    return picked

def build_signal(a, d15, max_stop_atr=2.0):
    """Construct a signal. max_stop_atr = hard cap on stop distance (in ATR) from the
    worst fill. A structural stop wider than this means the level being retested is
    too far from price — reject instead of faking a narrower stop (narrowing either
    violates the 1-ATR floor or parks the stop inside a volume zone).
    """
    C=[float(r[4]) for r in d15]; H=[float(r[2]) for r in d15]; L=[float(r[3]) for r in d15]
    e7,e21,e50=ema(C,7),ema(C,21),ema(C,50)
    hi,lo=pivots(H,L); price=C[-1]
    side=a['bias']
    atr=atr14(H,L,C) or 0.0
    if atr<=0: return None
    min_stop = atr*1.02
    # zona volume padat: support/resistance berbobot + tempat stop TIDAK boleh diletakkan
    zones = volume_zones(H,L,C,[float(r[5]) for r in d15[-200:]])
    # lebar entry zone DIBATASI: maksimal 0.40 ATR. Zone lebar = stop ngawur.
    half = min(atr*0.20, price*0.004)

    if side=='BEAR':
        # satu level retest: resistance terdekat di atas harga
        cands=[H[j] for j in hi if H[j]>price*1.002]+[e21[-1],e7[-1]]
        cands=[v for v in cands if v>price*1.002]
        if not cands: return None
        lvl=min(cands)                      # level TERDEKAT, bukan rentang semua pivot
        entry_lo, entry_hi = lvl-half, lvl+half
        if entry_lo <= price*1.001: return None
        sl=max(a['rH']*1.002, entry_hi+min_stop)
        z=zone_containing(zones, sl, pad=atr*0.15)
        if z and z['hi'] > sl: sl = z['hi'] + atr*0.25
        targets=sorted(set(v for v,_ in a['below'] if v<price*0.995), reverse=True)[:3]
        while len(targets)<3:
            prev=targets[-1] if targets else price
            targets.append(prev-max(atr*1.5,(entry_hi-entry_lo)*1.5))
        targets=clean_targets(targets, price, 'BEAR')
        entry_lo=rnd(entry_lo,price); entry_hi=rnd(entry_hi,price); sl=rnd(sl,price)
        targets=[rnd(t,price) for t in targets]
        if sl-entry_hi < min_stop: sl=rnd(entry_hi+min_stop,price)
        if entry_lo>=entry_hi or sl<=entry_hi or len(set(targets))<3: return None
        worst=entry_lo                    # short = sell; worst fill is the LOW end
        risk_worst=sl-worst
        if risk_worst<=0 or (risk_worst/atr) > max_stop_atr: return None
        targets=targets_from_risk(worst, risk_worst, 'BEAR', price, a['below'])
        rr=(worst-targets[0])/risk_worst
        if rr<1.2: return None
        note='BOS bear' if a['bos']=='BEAR' else ('FVG bear belum terisi' if a['fvg']=='BEAR' else 'EMA bear 1H/15m')
    else:
        cands=[L[j] for j in lo if L[j]<price*0.998]+[e21[-1],e7[-1]]
        cands=[v for v in cands if v<price*0.998]
        if not cands: return None
        lvl=max(cands)                      # support terdekat di bawah harga
        entry_hi, entry_lo = lvl+half, lvl-half
        if entry_hi >= price*0.999: return None
        sl=min(a['rL']*0.998, entry_lo-min_stop)
        z=zone_containing(zones, sl, pad=atr*0.15)
        if z and z['lo'] < sl: sl = z['lo'] - atr*0.25
        targets=sorted(set(v for v,_ in a['above'] if v>price*1.005))[:3]
        while len(targets)<3:
            prev=targets[-1] if targets else price
            targets.append(prev+max(atr*1.5,(entry_hi-entry_lo)*1.5))
        targets=clean_targets(targets, price, 'BULL')
        entry_lo=rnd(entry_lo,price); entry_hi=rnd(entry_hi,price); sl=rnd(sl,price)
        targets=[rnd(t,price) for t in targets]
        if entry_lo-sl < min_stop: sl=rnd(entry_lo-min_stop,price)
        if entry_lo>=entry_hi or sl>=entry_lo or len(set(targets))<3: return None
        worst=entry_hi                    # long = buy; worst fill is the HIGH end
        risk_worst=worst-sl
        if risk_worst<=0 or (risk_worst/atr) > max_stop_atr: return None
        targets=targets_from_risk(worst, risk_worst, 'BULL', price, a['above'])
        rr=(targets[0]-worst)/risk_worst
        if rr<1.2: return None
        note='BOS bull' if a['bos']=='BULL' else ('FVG bull belum terisi' if a['fvg']=='BULL' else 'EMA bull 1H/15m')
    if a['vol']>1.25: note += f" + volume {a['vol']:.2f}x"
    stop_atr = (risk_worst/atr) if atr else 0.0
    near_zone=None
    for z in zones:
        if z['lo'] <= targets[0] <= z['hi']:
            near_zone=z; break
    return dict(sym=a['sym'], price=a['price'], side=side, entry_lo=entry_lo,
                entry_hi=entry_hi, tp=targets[:3], sl=sl, rr=rr,
                atr=atr, risk_worst=risk_worst, stop_atr=stop_atr,
                zone_width_atr=(entry_hi-entry_lo)/atr,
                zones=zones, target_zone=near_zone,
                note=note)

FLAG='/home/hermes/.hermes/cache/charts/signal_pause.flag'

def main():
    if os.path.exists(FLAG):
        return
    now=datetime.datetime.now(WIB)
    top=get('https://api.coingecko.com/api/v3/coins/markets?vs_currency=usd&order=market_cap_desc&per_page=250&page=1&price_change_percentage=24h',25)
    contracts=get('https://open-api.bingx.com/openApi/swap/v2/quote/contracts',25)
    symbol_map={}
    for x in contracts.get('data',[]):
        api_sym=x.get('symbol','')
        disp=x.get('displayName') or api_sym
        if api_sym.endswith('-USDT') and disp.endswith('-USDT') and x.get('status')==1 and str(x.get('apiStateOpen','')).lower()=='true':
            symbol_map[disp[:-5]]=api_sym
    SYMBOL_MAP.update(symbol_map)
    pairs=set(symbol_map)
    syms=[]
    for x in top:
        s=x['symbol'].upper(); nm=(x.get('id') or x.get('name') or '').lower()
        vol=x.get('total_volume') or 0
        if s in pairs and vol>1_000_000 and not any(k in s.lower() or k in nm for k in BAD):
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

    # Silence is the default. A no-op message 24x a day is noise, and an hourly
    # "nothing found" trains the reader to ignore the channel — which is exactly
    # the wrong reflex when a real signal finally appears.
    if not picks:
        return

    out=['**SINYAL TRADING CLEA**', f'**Periode:** {ts_fmt(now)} WIB',
         '⚠️ **Status: BELUM TERBUKTI.** Uji 100 hari (477 fill): -0,047R, '
         'lawan entri acak tidak signifikan (t=0,24). Sisi LONG -0,254R (t=-2,22). '
         'Anggap ini eksperimen yang sedang dinilai, bukan sinyal untuk diikuti.', '']
    for b in picks:
        arrow='🟢 LONG' if b['side']=='BULL' else '🔴 SHORT'
        # Reason line is composed from measured values, not boilerplate: a generic
        # "BOS bear" tells the reader nothing about whether the trade is placeable.
        bits=[b['note'], f"stop {(b.get('stop_atr') or 0):.1f} ATR",
              f"RR {b['rr']:.1f} dari fill terburuk"]
        bits.append("LONG historis -0,25R" if b['side']=='BULL' else "SHORT +0,05R = nol")
        reason=' · '.join(bits)
        out += [f"**{b['sym']} - {num(b['price'])}**", arrow,
                f"👉 **ENTRI** : {num(b['entry_lo'])}–{num(b['entry_hi'])}",
                f"1️⃣ **TP1** : {num(b['tp'][0])}",
                f"2️⃣ **TP2** : {num(b['tp'][1])}",
                f"3️⃣ **TP3** : {num(b['tp'][2])}",
                f"⛔️ **SL** : {num(b['sl'])}",
                f"♻️ **RR** : {num(b['rr'])}", '',
                f"📝 **NOTE** : {reason}. Tunggu retest; kalau nggak balik ke zona, skip.", '',
                '———————————', '']
    out += ['Sumber: CoinGecko top 250 + BingX perpetual swap 1H/15m. DYOR, ya — ini bukan nasihat investasi.']
    print('\n'.join(out))

if __name__=='__main__':
    main()
