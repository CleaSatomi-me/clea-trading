import json, urllib.request, datetime, concurrent.futures, math, os, sys, time

WIB = datetime.timezone(datetime.timedelta(hours=7))
UA = {'User-Agent': 'Mozilla/5.0'}
SYMBOL_MAP = {}
BAD = ('usd','stable','tokeniz','fund','swap','financ','warrant','clo','rent',
       'securitize','spiko','midas','janus','stables','yield','deposit',
       'treasury','money market','overnight','xaut','paxg','gho','btcw','wbtc')
sys.path.insert(0, '/home/hermes/.hermes/scripts')
import fib
import quiet_hours
import chop_guard

PUB_DIR  = '/home/hermes/.hermes/cache/charts'
PUB_PATH = PUB_DIR + '/signals_v3.json'   # v3 shadow feed; v2 keeps signals_latest.json

def pub_path_ok():
    return PUB_PATH

HARI = ['Senin','Selasa','Rabu','Kamis','Jumat','Sabtu','Minggu']
BULAN = ['Januari','Februari','Maret','April','Mei','Juni','Juli','Agustus',
         'September','Oktober','November','Desember']

def get(url, timeout=20):
    return json.load(urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout))

def ts_fmt(dt):
    return dt.strftime('%d-%m-%Y %H:%M:%S')

def dp(price):
    """Decimal places that keep the smallest meaningful move visible.

    Fixed 2 decimals destroyed sub-$1 instruments: TWT at 0.2065 printed its
    entry, TP1 and SL as "0,20 / 0,20 / 0,21" — three different levels rendered
    identical. Decimals now follow price scale.
    """
    a=abs(price)
    if a>=1000: return 1
    if a>=100:  return 2
    if a>=1:    return 4
    if a>=0.01: return 5
    if a>=0.0001: return 6
    return 8

def num(v, ref=None):
    """Format a price using the scale of `ref` (defaults to itself)."""
    if v is None: return ''
    try: f = float(v)
    except Exception: return str(v)
    d = dp(f if ref is None else ref)
    s = f"{f:,.{d}f}"
    return s.replace(',', 'X').replace('.', ',').replace('X', '.')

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

def atr14(H, L, C, n=14):
    trs=[]
    for i in range(1, len(C)):
        tr = max(H[i]-L[i], abs(H[i]-C[i-1]), abs(L[i]-C[i-1]))
        trs.append(tr)
    if len(trs) < n: return None
    return sum(trs[-n:]) / n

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

def bias_of(d):
    """EMA alignment only — censused for EVERY pair, independent of score."""
    C=[float(r[4]) for r in d]
    if len(C)<60: return 'FLAT'
    e7,e21,e50=ema(C,7),ema(C,21),ema(C,50)
    i=len(C)-1
    if e7[i]>e21[i]>e50[i]: return 'LONG'
    if e7[i]<e21[i]<e50[i]: return 'SHORT'
    return 'FLAT'

def analyze(sym, d):
    n=len(d)
    T=[int(r[0]) for r in d]; H=[float(r[2]) for r in d]
    L=[float(r[3]) for r in d]; C=[float(r[4]) for r in d]; V=[float(r[5]) for r in d]
    e7,e21,e50 = ema(C,7), ema(C,21), ema(C,50)
    hi,lo = pivots(H,L)
    i=n-1; price=C[i]
    bull = e7[i]>e21[i]>e50[i]
    bear = e7[i]<e21[i]<e50[i]
    bias = 'BULL' if bull else ('BEAR' if bear else 'MIX')
    ph=[j for j in hi if j<i-1]; pl=[j for j in lo if j<i-1]
    if not ph or not pl: return None, 'no_pivot'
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
    if score<4: return None, 'score_lt_4'
    if not bos and not fvg: return None, 'no_bos_no_fvg'
    dt=datetime.datetime.fromtimestamp(T[i],datetime.timezone.utc).astimezone(WIB)
    return dict(sym=sym, price=price, bias=bias, bos=bos, fvg=fvg, score=score,
                rH=rH, rL=rL, above=above, below=below, vol=vr,
                atr1h=atr14(H,L,C) or 0.0,
                e7=e7[i], e21=e21[i], e50=e50[i], t=ts_fmt(dt)), 'ok'

def volume_zones(H, L, C, V, bars=200, buckets=40, top_n=2):
    n = min(bars, len(C))
    if n < 50: return []
    Hs, Ls, Cs, Vs = H[-n:], L[-n:], C[-n:], V[-n:]
    lo, hi = min(Ls), max(Hs)
    if hi <= lo: return []
    step = (hi-lo)/buckets
    if step <= 0: return []
    prof = [0.0]*buckets
    for h, l, c, v in zip(Hs, Ls, Cs, Vs):
        b0 = max(0, min(buckets-1, int((l-lo)/step)))
        b1 = max(0, min(buckets-1, int((h-lo)/step)))
        span = b1-b0+1
        for b in range(b0, b1+1):
            prof[b] += v/span
    total = sum(prof) or 1.0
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
    for z in zones:
        if z['lo']-pad <= price <= z['hi']+pad:
            return z
    return None

def rnd(v, price):
    a=abs(price)
    if a<=0: return round(v,8)
    d = int(math.ceil(-math.log10(a))) + 4
    d = max(2, min(8, d))
    return round(v, d)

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

# v3: TP1 pinned near the measured reachable distance (1.0R), then rungs
# spaced outward. The structural clusters still set TP2/TP3 where they
# exist -- only the FIRST rung moved, so its effect stays attributable.
TP1_R = 1.0

def targets_from_risk(worst, risk, side, price, clusters_list, max_r=4.0, min_r=1.0):
    below = (lambda v: v < worst*0.999) if side=='BEAR' else (lambda v: v > worst*1.001)
    cap_far = worst - risk*max_r if side=='BEAR' else worst + risk*max_r
    cand = sorted({v for v,_ in clusters_list if below(v)}, key=lambda v: abs(v-worst))
    picked=[]
    # seed TP1 at the measured reachable distance; structure can only ADD
    # rungs beyond it, never push the first one further away
    first = worst - risk*TP1_R if side=='BEAR' else worst + risk*TP1_R
    picked.append(rnd(first, price))
    n_struct=0
    n_struct=0
    for v in cand:
        r = abs(v-worst)/risk
        if r < TP1_R + 0.25: continue      # v3: TP2/TP3 stay beyond TP1, never crowd it
        if side=='BEAR': v = max(v, cap_far)
        else:            v = min(v, cap_far)
        v = rnd(v, price)
        if picked and abs(v-picked[-1]) < risk*0.15: continue
        picked.append(v); n_struct+=1
        if len(picked)==3: break
    m = 1.0
    while len(picked) < 3:
        m += 1.0
        v = worst - risk*m if side=='BEAR' else worst + risk*m
        v = rnd(v, price)
        # compare against EVERY pick, not just the last one. Comparing only to
        # picked[-1] let a complement level land next to an earlier structural
        # one: APT printed TP2 0.28790 and TP3 0.28788 — two different levels
        # rendered as the same price, which is unusable for split exits.
        if any(abs(v-p) < risk*0.25 for p in picked): continue
        picked.append(v)
    picked = picked[:3]
    picked.sort(key=lambda v: abs(v-worst))
    # final pass: the sort can reorder levels into near-collisions
    dedup=[]
    for v in picked:
        if dedup and abs(v-dedup[-1]) < risk*0.25:
            continue
        dedup.append(v)
    picked=dedup
    return picked, n_struct

# Rejection census. Every filter must report how often it fired: a filter that
# rejects 100% and a filter that rejects 0% are both broken, and neither is
# visible unless the rate is printed.
REJ = {}
FIBSTAT = {}
FIBLABEL = {}
FIBSKIP = {}
FIB_BLOCK = True   # flip to False to measure without enforcing

def _rej(k):
    REJ[k] = REJ.get(k, 0) + 1

def build_signal(a, d1h, max_stop_atr=2.0, floor_atr=0.90, buf_atr=0.30, min_risk_atr=0.90):
    """All geometry in ONE unit: 1H anchor, 1H ATR, 1H floor, 1H cap.

    The old version mixed an ATR from 15m candles with a stop anchor from 1H
    pivots; the resulting stop was 65 ATR wide against a 2.0 ATR cap and
    build_signal() rejected 158 of 158 candidates. Never mix units again.

    floor_atr / buf_atr / min_risk_atr are parameters, not constants, because a
    hardcoded constant cannot be measured: the structural stop was silently dead
    for four rounds precisely because nobody could vary the floor and watch what
    happened.
    """
    C=[float(r[4]) for r in d1h]; H=[float(r[2]) for r in d1h]; L=[float(r[3]) for r in d1h]
    V=[float(r[5]) for r in d1h]
    e7,e21,e50=ema(C,7),ema(C,21),ema(C,50)
    hi,lo=pivots(H,L); price=C[-1]
    side=a['bias']
    atr=atr14(H,L,C) or 0.0
    if atr<=0:
        _rej('atr_nol'); return None
    min_stop = atr*floor_atr
    # Buffer for a structural stop. It MUST be measured from the far edge of the
    # entry zone, not from the level: the zone is centred on the level, so a stop
    # at level+0.2% lands INSIDE the zone — the same category error that made
    # Option A a fiction at 15m. Measured: buffer from the level = 0.06 ATR
    # (median) while the zone half-width is 0.20 ATR, so the structural stop was
    # inside the entry area in every case and never beat the ATR floor.
    BUF = max(buf_atr*atr, price*0.0015)
    MIN_RISK = min_risk_atr*atr  # too tight = stopped by noise before the thesis plays out
    zones = volume_zones(H,L,C,V)
    half = min(atr*0.20, price*0.004)

    if side=='BEAR':
        cands=[H[j] for j in hi if H[j]>price*1.002]+[e21[-1],e7[-1]]
        cands=[v for v in cands if v>price*1.002]
        if not cands:
            _rej('tanpa_level'); return None
        lvl=min(cands)
        entry_lo, entry_hi = lvl-half, lvl+half
        if entry_lo <= price*1.001:
            _rej('zona_sudah_dilewati'); return None
        # stop sits OUTSIDE the far edge of the zone, then honoured only if it also
        # clears the noise floor (MIN_RISK) — otherwise the ATR floor wins.
        sl_struct = entry_hi + BUF
        sl_floor  = entry_hi+min_stop
        if sl_struct >= sl_floor and (sl_struct-entry_lo) >= MIN_RISK:
            sl = sl_struct; BIND = 'struktur'
        else:
            sl = max(sl_floor, entry_lo+MIN_RISK); BIND = 'lantai_atr'
        z=zone_containing(zones, sl, pad=atr*0.15)
        if z and z['hi'] > sl:
            sl = z['hi'] + atr*0.25; BIND += '+zona_volume'
        targets=sorted(set(v for v,_ in a['below'] if v<price*0.995), reverse=True)[:3]
        while len(targets)<3:
            prev=targets[-1] if targets else price
            targets.append(prev-max(atr*1.5,(entry_hi-entry_lo)*1.5))
        targets=clean_targets(targets, price, 'BEAR')
        entry_lo=rnd(entry_lo,price); entry_hi=rnd(entry_hi,price); sl=rnd(sl,price)
        targets=[rnd(t,price) for t in targets]
        if sl-entry_hi < min_stop:
            sl=rnd(entry_hi+min_stop,price)
        if entry_lo>=entry_hi or sl<=entry_hi or len(set(targets))<3:
            _rej('geometri_rusak'); return None
        worst=entry_lo
        risk_worst=sl-worst
        if risk_worst<=0:
            _rej('geometri_rusak'); return None
        if (risk_worst/atr) > max_stop_atr:
            _rej('stop_terlalu_lebar'); return None
        targets, n_struct = targets_from_risk(worst, risk_worst, 'BEAR', price, a['below'])
        rr=(worst-targets[0])/risk_worst
        if len(targets)<3:
            _rej('tp_kurang_dari_3'); return None
        if rr<0.85:
            # v3: the old 1.2 floor measured the FIRST target's distance, which was
            # valid while TP1 floated near 1.9R. With TP1 pinned at 1.0R the ratio
            # is ~1.0 by construction, so the 1.2 gate rejected 100% of candidates
            # -- a filter that fires on everything is broken, not strict.
            _rej('rr_di_bawah_0_85'); return None
        note='BOS bear' if a['bos']=='BEAR' else ('FVG bear belum terisi' if a['fvg']=='BEAR' else 'EMA bear 1H')
    else:
        cands=[L[j] for j in lo if L[j]<price*0.998]+[e21[-1],e7[-1]]
        cands=[v for v in cands if v<price*0.998]
        if not cands:
            _rej('tanpa_level'); return None
        lvl=max(cands)
        entry_hi, entry_lo = lvl+half, lvl-half
        if entry_hi >= price*0.999:
            _rej('zona_sudah_dilewati'); return None
        # mirror of the SHORT branch: outside the far edge, and above the noise floor
        sl_struct = entry_lo - BUF
        sl_floor  = entry_lo-min_stop
        if sl_struct <= sl_floor and (entry_hi-sl_struct) >= MIN_RISK:
            sl = sl_struct; BIND = 'struktur'
        else:
            sl = min(sl_floor, entry_hi-MIN_RISK); BIND = 'lantai_atr'
        z=zone_containing(zones, sl, pad=atr*0.15)
        if z and z['lo'] < sl:
            sl = z['lo'] - atr*0.25; BIND += '+zona_volume'
        targets=sorted(set(v for v,_ in a['above'] if v>price*1.005))[:3]
        while len(targets)<3:
            prev=targets[-1] if targets else price
            targets.append(prev+max(atr*1.5,(entry_hi-entry_lo)*1.5))
        targets=clean_targets(targets, price, 'BULL')
        entry_lo=rnd(entry_lo,price); entry_hi=rnd(entry_hi,price); sl=rnd(sl,price)
        targets=[rnd(t,price) for t in targets]
        if entry_lo-sl < min_stop:
            sl=rnd(entry_lo-min_stop,price)
        if entry_lo>=entry_hi or sl>=entry_lo or len(set(targets))<3:
            _rej('geometri_rusak'); return None
        worst=entry_hi
        risk_worst=worst-sl
        if risk_worst<=0:
            _rej('geometri_rusak'); return None
        if (risk_worst/atr) > max_stop_atr:
            _rej('stop_terlalu_lebar'); return None
        targets, n_struct = targets_from_risk(worst, risk_worst, 'BULL', price, a['above'])
        rr=(targets[0]-worst)/risk_worst
        if len(targets)<3:
            _rej('tp_kurang_dari_3'); return None
        if rr<0.85:
            # v3: the old 1.2 floor measured the FIRST target's distance, which was
            # valid while TP1 floated near 1.9R. With TP1 pinned at 1.0R the ratio
            # is ~1.0 by construction, so the 1.2 gate rejected 100% of candidates
            # -- a filter that fires on everything is broken, not strict.
            _rej('rr_di_bawah_0_85'); return None
        note='BOS bull' if a['bos']=='BULL' else ('FVG bull belum terisi' if a['fvg']=='BULL' else 'EMA bull 1H')
    if a['vol']>1.25: note += f" + volume {a['vol']:.2f}x"
    stop_atr = (risk_worst/atr) if atr else 0.0
    fee_atr = atr*0.0011/atr if atr else 0.0   # 0.11% round trip as R
    fee_r = (0.0011*price)/risk_worst if risk_worst else 0.0
    near_zone=None
    for z in zones:
        if z['lo'] <= targets[0] <= z['hi']:
            near_zone=z; break
    tp_basis = 'struktur' if n_struct==3 else ('campur %d/3'%n_struct if n_struct else 'aritmetika R')

    # ---- Fibonacci retracement, active only after a break/change of structure.
    # Measured first (FIBSTAT), enforced second: a filter that silently rejects
    # everything looks identical to a quiet market, and this project has already
    # shipped two of those.
    # The per-bar `bos` flag only fires on the crossing bar, which is never the
    # bar where price retraces into the entry zone. Use the remembered break
    # instead, and only when the trade goes WITH that break -- a counter-trend
    # entry has no impulse leg to retrace, so fib has nothing to say about it
    # and must abstain rather than reject.
    fv = None
    st = fib.structure_state(C, H, L, hi, lo)
    if st and st['side'] == side and st['bars_ago'] <= 36:
        fv = fib.check(H, L, hi, lo, len(C)-1, side, entry_lo, entry_hi)
        if fv:
            fv['label'] = st['label']
            fv['bars_ago'] = st['bars_ago']
        _k = (fv.get('kind') or 'tanpa_leg')
        FIBSTAT[_k] = FIBSTAT.get(_k, 0) + 1
        FIBLABEL[st['label']] = FIBLABEL.get(st['label'], 0) + 1
        if fv.get('ok') is False and FIB_BLOCK:
            _rej('fib_%s' % _k)
            return None
    else:
        FIBSKIP['tanpa_break_searah'] = FIBSKIP.get('tanpa_break_searah', 0) + 1

    return dict(sym=a['sym'], price=a['price'], side=side, entry_lo=entry_lo,
                n_struct=n_struct, tp_basis=tp_basis,
                fill_px=(entry_lo if side=='BEAR' else entry_hi),
                entry_hi=entry_hi, tp=targets[:3], sl=sl, rr=rr,
                atr=atr, risk_worst=risk_worst, stop_atr=stop_atr,
                fee_r=fee_r, bind=BIND,
                zone_width_atr=(entry_hi-entry_lo)/atr,
                fib_kind=(fv or {}).get('kind'),
                fib_near=(fv or {}).get('near'),
                fib_far=(fv or {}).get('far'),
                fib_detail=(fv or {}).get('detail'),
                fib_label=(fv or {}).get('label'),
                fib_bars_ago=(fv or {}).get('bars_ago'),
                zones=zones, target_zone=near_zone, note=note)

FITUR = {'stop_terlalu_lebar':'stop terlalu lebar','rr_di_bawah_1_2':'RR<1,2',
         'zona_sudah_dilewati':'zona sudah dilewati harga','tanpa_level':'tanpa level acuan',
         'geometri_rusak':'geometri rusak','atr_nol':'ATR nol','score_lt_4':'skor <4',
         'no_pivot':'pivot belum terbentuk','no_bos_no_fvg':'tanpa BOS/FVG',
         'harga_di_bawah_0_10':'harga <0,10','tp_kurang_dari_3':'TP <3 level'}

def census(rows, key):
    s=l=flat=0
    for r in rows:
        b=r.get(key)
        if b=='SHORT': s+=1
        elif b=='LONG': l+=1
        else: flat+=1
    return s,l,flat

def main():
    t0=time.time()
    REJ.clear()
    now=datetime.datetime.now(WIB)

    # Same early exit as v2: gate before the network work. v3 delivers locally
    # (no chat message), so it stays silent and just refreshes the feed.
    if quiet_hours.is_blackout(now):
        try:
            os.makedirs(PUB_DIR, exist_ok=True)
            tmpp=PUB_PATH+'.tmp'
            with open(tmpp,'w') as f:
                json.dump(dict(quiet=True, empty_reason="quiet",
                               generated_at=int(now.timestamp()),
                               generated_wib=now.strftime('%d-%m-%Y %H:%M:%S'),
                               n_pairs=0, n_analyze=0, n_candidates=0,
                               rejection={}, signals=[]), f, indent=1)
            os.replace(tmpp, PUB_PATH)
        except Exception as e:
            print("(publish gagal: %s)" % e, file=sys.stderr)
        return

    top=get('https://api.coingecko.com/api/v3/coins/markets?vs_currency=usd&order=market_cap_desc&per_page=250&page=1&price_change_percentage=24h',25)
    contracts=get('https://open-api.bingx.com/openApi/swap/v2/quote/contracts',25)
    symbol_map={}
    ambigu={}
    for x in contracts.get('data',[]):
        api_sym=x.get('symbol','')
        disp=x.get('displayName') or api_sym
        if api_sym.endswith('-USDT') and disp.endswith('-USDT') and x.get('status')==1 and str(x.get('apiStateOpen','')).lower()=='true':
            key=disp[:-5]
            if key in symbol_map and symbol_map[key]!=api_sym:
                # Two live contracts share one display label (e.g. MASK-USDT and
                # NULLMASK-USDT). Picking either one is a coin flip, and the
                # wrong pick sends a signal for a different token. Refuse both
                # and record it, rather than silently resolving to whichever
                # row the API happened to list last.
                ambigu.setdefault(key, [symbol_map[key]]).append(api_sym)
                symbol_map.pop(key, None)
                continue
            if key in ambigu:
                ambigu[key].append(api_sym)
                continue
            symbol_map[key]=api_sym
    SYMBOL_MAP.update(symbol_map)
    pairs=set(symbol_map)
    if ambigu:
        REJ['simbol_ambigu']=len(ambigu)
        print("(nama kembar, ditolak: %s)" % ", ".join("%s->%s" % (k,v) for k,v in list(ambigu.items())[:4]), file=sys.stderr)
    syms=[]
    for x in top:
        s=x['symbol'].upper(); nm=(x.get('id') or x.get('name') or '').lower()
        vol=x.get('total_volume') or 0
        if s in pairs and vol>1_000_000 and not any(k in s.lower() or k in nm for k in BAD):
            syms.append(s)

    def fetch(s):
        d1=candles(s,'1h'); d15=candles(s,'15m')
        return s, d1, d15
    raw=[]; failed=[]
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        for s,d1,d15 in ex.map(fetch,syms):
            if d1 is None:
                failed.append(s); continue
            raw.append(dict(sym=s, d1=d1, d15=d15, bias1=bias_of(d1),
                            bias15=bias_of(d15) if d15 else 'FLAT'))

    c1s,c1l,c1f = census(raw,'bias1')
    c5s,c5l,c5f = census(raw,'bias15')

    results=[]
    for r in raw:
        a,why = analyze(r['sym'], r['d1'])
        if a and a['price'] >= 0.10:
            results.append(a)
        elif a:
            _rej('harga_di_bawah_0_10')     # passed analyze, failed the price gate
        else:
            _rej('analyze_'+why)
    results.sort(key=lambda x:(-x['score'],-x['vol']))

    candidates=[]
    for a in results[:30]:
        b=build_signal(a, [r for r in raw if r['sym']==a['sym']][0]['d1'])
        if b: candidates.append(b)
    # Chop guard: the short book loses in the aggregate when BTC oscillates
    # instead of trending (measured, see chop_guard.py). Gating happens here,
    # before ranking, so a blocked short cannot occupy one of the 3 chat slots
    # and the rejection counts stay honest in the published census.
    _st = chop_guard.market_state()
    _kept = []
    for _b in candidates:
        _ok, _why = chop_guard.allow_short(_st, _b['side'])
        if _ok:
            _kept.append(_b)
        else:
            _rej('chop_guard')
    if _st:
        REJ['chop_probe_rng'] = round(_st['rng_atr'], 2)
        REJ['chop_probe_eff6'] = round(_st['eff6'], 2)
    candidates = _kept
    candidates.sort(key=lambda x:-x['rr'])
    picks=candidates[:3]

    # Publish ALL qualifying signals for the paper-trading ledger. The chat gets
    # at most 3 blocks, but the scoreboard must not inherit that display cap --
    # capping the ledger at 3 would silently bias it toward whatever happens to
    # rank highest each hour.
    # Not quiet here: the guard at the top of main() already returned.
    try:
        pub = dict(
            quiet=False,
            generated_at=int(now.timestamp()),
            generated_wib=now.strftime('%d-%m-%Y %H:%M:%S'),
            n_pairs=len(raw), n_analyze=len(results), n_candidates=len(candidates),
            rejection=dict(REJ),
            signals=[dict(sym=b['sym']+'/USDT', api_sym=SYMBOL_MAP.get(b['sym'], b['sym']+'-USDT'),
                          side='SHORT' if b['side']=='BEAR' else 'LONG',
                          price=b['price'], entry_lo=b['entry_lo'], entry_hi=b['entry_hi'],
                          tp=b['tp'], sl=b['sl'], rr=b['rr'], stop_atr=b['stop_atr'],
                          fee_r=b['fee_r'], bind=b['bind'], tp_basis=b['tp_basis'],
                          note=b['note'],
                          # Features, published so the ledger can learn. Without
                          # these the only thing anyone can measure afterwards is
                          # the outcome itself -- and an outcome that cannot be
                          # attributed to an input feature is trivia, not a lesson.
                          stop_tp1_r=round(abs(b['tp'][0]-b['fill_px'])/max(abs(b['sl']-b['fill_px']),1e-12),3),
                          zone_width_atr=round(b['zone_width_atr'],3),
                          score=b.get('score',0),
                          n_struct=b.get('n_struct', 0),
                          fib_kind=b.get('fib_kind'),
                          fib_near=b.get('fib_near'),
                          fib_far=b.get('fib_far'),
                          fib_label=b.get('fib_label'))
                     for b in candidates],
        )
        os.makedirs(PUB_DIR, exist_ok=True)
        tmpp=PUB_PATH+'.tmp'
        with open(tmpp,'w') as f: json.dump(pub,f,indent=1)
        os.replace(tmpp,pub_path_ok())
    except Exception as e:
        print("(publish gagal: %s)" % e, file=sys.stderr)

    n_pass=len(results)
    mins=time.time()-t0
    hj=HARI[now.weekday()]
    head=[f"**SINYAL TRADING CLEA**",
          f"**{now.strftime('%H:%M')} WIB, {hj} {now.day} {BULAN[now.month-1]} {now.year}** : "
          f"**{len(picks)} setup valid.** Durasi run ±{mins:.0f} mnt.",
          "⚠️ **Status: BELUM TERBUKTI.** Uji 100 hari (477 fill): **-0,047R**, lawan entri acak "
          "tidak signifikan (t=0,24). Sisi LONG -0,254R (t=-2,22). Eksperimen yang sedang dinilai, "
          "bukan sinyal untuk diikuti.", "",
          f"**Arah per timeframe** ({len(raw)} pair terbaca):",
          f"1H : SHORT {c1s}, LONG {c1l}, flat {c1f}",
          f"15m: SHORT {c5s}, LONG {c5l}, flat {c5f}", ""]

    out=list(head)
    if FIBSTAT:
        _tot = sum(FIBSTAT.values())
        _pass = sum(v for k, v in FIBSTAT.items()
                    if k in ('golden', 'sweet_spot', 'sebagian_golden'))
        _lbl = ", ".join(f"{k} {v}" for k, v in sorted(FIBLABEL.items()))
        out.append(f"**Fibonacci** — {_tot} kandidat searah struktur: lolos {_pass} "
                   f"({100*_pass/_tot:.0f}%). " +
                   ", ".join(f"{k} {v}" for k, v in sorted(FIBSTAT.items(), key=lambda kv: -kv[1]))
                   + (f". Struktur: {_lbl}" if _lbl else ""))
        out.append("")

    if not picks:
        def _cnt(pred):
            return ", ".join(f"{FITUR.get(k) or k.replace('analyze_','').replace('_',' ')} {v}"
                             for k,v in sorted(REJ.items(), key=lambda x:-x[1]) if pred(k))
        out.append(f"Tidak ada yang lolos dari {len(raw)} pair.")
        n_afail = len(raw) - n_pass - REJ.get('harga_di_bawah_0_10', 0)
        out.append(f"**Saring analyze** — gugur {n_afail}: "
                   f"{_cnt(lambda k: k.startswith('analyze_')) or 'tidak ada'}.")
        if REJ.get('harga_di_bawah_0_10'):
            out.append(f"**Gate harga** (<0,10) — gugur {REJ['harga_di_bawah_0_10']}.")
        bdet=_cnt(lambda k: not k.startswith('analyze_') and k!='harga_di_bawah_0_10')
        out.append(f"**build_signal** — {n_pass} kandidat masuk, 0 lolos"
                   + (f": {bdet}." if bdet else ", tidak ada penolakan."))
    else:
        for b in picks:
            side_id = 'BULL' if b['side']=='BULL' else 'BEAR'
            arrow='🟢 LONG' if b['side']=='BULL' else '🔴 SHORT'
            fillstat = 'retest belum terjadi' if b['entry_lo'] > b['price'] or b['entry_hi'] < b['price'] else 'harga di zona'
            reason = (f"{b['note']}. Stop {b['bind'].replace('_',' ')}, TP {b['tp_basis']}, "
                      f"fee ±{b['fee_r']:.2f}R.")
            if b.get('fib_kind'):
                _fk = {'golden':'golden pocket','sweet_spot':'sweet spot',
                       'sebagian_golden':'sebagian golden','di_atas_golden':'di atas golden',
                       'di_bawah_golden':'di bawah golden'}.get(b['fib_kind'], b['fib_kind'])
                reason += f" Fib {b.get('fib_label') or 'struktur'} {b['fib_kind'].replace('_',' ')} ({b['fib_near']:.2f}-{b['fib_far']:.2f})."
            px=b['price']
            out += [f"{arrow} **{b['sym']}/USDT** — {num(px)}",
                    f"👉 **ENTRI** : {num(b['entry_lo'],px)}–{num(b['entry_hi'],px)}",
                    f"1️⃣ **TP1** : {num(b['tp'][0],px)}",
                    f"2️⃣ **TP2** : {num(b['tp'][1],px)}",
                    f"3️⃣ **TP3** : {num(b['tp'][2],px)}",
                    f"⛔️ **SL** : {num(b['sl'],px)}",
                    f"📝 **NOTE** : RR@fill {b['rr']:.2f} · {fillstat} · stop {b['stop_atr']:.2f} ATR. {reason}",
                    ""]

    # Correlation note: how many of these are actually the SAME bet.
    sides=[b['side'] for b in picks]
    btc=[r for r in raw if r['sym']=='BTC']
    btcbias = btc[0]['bias1'] if btc else 'n/a'
    if not picks:
        corr=f"tidak ada setup, jadi tidak ada taruhan; bias BTC 1H {btcbias}."
    elif len(picks)==1:
        corr=f"1 setup = 1 taruhan; bias BTC 1H {btcbias}, {picks[0]['side']} {'searah' if picks[0]['side']==btcbias else 'melawan'} BTC."
    elif len(set(sides))==1:
        corr=f"{len(picks)} setup SEMUA {sides[0]} = satu taruhan pada arah yang sama, penggeraknya BTC (bias 1H {btcbias})."
    else:
        corr=f"{len(picks)} setup campur arah ({sides.count('BULL')} LONG / {sides.count('BEAR')} SHORT) = dua taruhan terpisah; bias BTC 1H {btcbias}."
    out.append(f"**Catatan korelasi:** {corr}")
    if failed:
        out.append(f"**Data gagal dibaca:** {', '.join(failed[:5])}{' +' + str(len(failed)-5) + ' lagi' if len(failed)>5 else ''}")
    else:
        out.append("**Data gagal dibaca:** tidak ada")
    out += ["", "Sumber: CoinGecko top 250 + BingX perpetual swap 1H (geometri tunggal 1H). DYOR."]
    print('\n'.join(out))

    # Publish the dashboard immediately after a scan, not only on the paper tick.
    # The scan is the moment the feed changes; waiting for the :06 tick means the
    # published page can describe a scan that has already been superseded.
    _dash = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'dashboard.py')
    if os.path.exists(_dash):
        try:
            import subprocess
            subprocess.run(['/usr/bin/python3', _dash], capture_output=True, timeout=120, check=False)
        except Exception as e:
            print("(dashboard gagal: %s)" % e, file=sys.stderr)

if __name__=='__main__':
    main()
