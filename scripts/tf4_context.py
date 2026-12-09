"""4-hour context layer for the 1H signal engine.

This module does NOT build setups. It answers one question per pair: does the
4H chart agree with what the 1H chart is about to do? The 1H engine stays the
source of geometry; this layer only adds a veto and a confidence tag.

Why a separate module: the 1H scanner has one documented failure mode — mixing
timeframe units (an earlier version used 15m ATR with 1H pivots and rejected
158/158 candidates). Keeping 4H numbers in their own file makes it impossible
for a 4H ATR to leak into 1H stop geometry by accident.
"""

import time

TF = '4h'
EMA_FAST, EMA_MED, EMA_SLOW = 7, 21, 50


def ema(vals, n):
    if not vals:
        return []
    k = 2.0 / (n + 1.0)
    out = [vals[0]]
    for v in vals[1:]:
        out.append(v * k + out[-1] * (1 - k))
    return out


def atr(candles, n=14):
    if len(candles) < n + 1:
        return None
    trs = []
    for i in range(1, len(candles)):
        h, l, pc = candles[i][2], candles[i][3], candles[i - 1][4]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    if len(trs) < n:
        return None
    return sum(trs[-n:]) / n


def structure(candles):
    """Higher highs and higher lows over the last N swing points."""
    if len(candles) < 30:
        return 'FLAT'
    highs = [c[2] for c in candles]
    lows = [c[3] for c in candles]
    half = len(highs) // 2
    h1, h2 = max(highs[:half]), max(highs[half:])
    l1, l2 = min(lows[:half]), min(lows[half:])
    if h2 > h1 and l2 > l1:
        return 'UP'
    if h2 < h1 and l2 < l1:
        return 'DOWN'
    return 'RANGE'


def classify(candles):
    """Return the 4H bias with the evidence that produced it."""
    if not candles or len(candles) < 60:
        return dict(bias='FLAT', agree=None, note='data 4H kurang', atr=None,
                    struct='FLAT', ema='mixed', stretch=None)

    closes = [c[4] for c in candles]
    e7, e21, e50 = ema(closes, EMA_FAST), ema(closes, EMA_MED), ema(closes, EMA_SLOW)
    price = closes[-1]

    if e7[-1] > e21[-1] > e50[-1]:
        ema_state = 'bull'
    elif e7[-1] < e21[-1] < e50[-1]:
        ema_state = 'bear'
    else:
        ema_state = 'mixed'

    struct = structure(candles)
    a = atr(candles)

    # Distance from the 21 EMA in ATR units: a chart that has run 3+ ATR away
    # from its mean is extended, and a fresh 1H entry against that is fighting
    # exhaustion rather than trend.
    stretch = None
    if a and a > 0:
        stretch = round(abs(price - e21[-1]) / a, 2)

    if ema_state == 'bull' and struct == 'UP':
        bias = 'BULL'
    elif ema_state == 'bear' and struct == 'DOWN':
        bias = 'BEAR'
    elif ema_state == 'mixed' and struct == 'UP':
        bias = 'WEAK_BULL'
    elif ema_state == 'mixed' and struct == 'DOWN':
        bias = 'WEAK_BEAR'
    else:
        bias = 'FLAT'

    return dict(bias=bias, agree=None, note='', atr=a, struct=struct,
                ema=ema_state, stretch=stretch, price=price,
                ema21=e21[-1], ema50=e50[-1])


def judge(side, ctx):
    """Does the 4H agree with a 1H setup on `side` (LONG/SHORT)?"""
    want = 'BULL' if side == 'LONG' else 'BEAR'
    weak = 'WEAK_BULL' if side == 'LONG' else 'WEAK_BEAR'
    bias = ctx.get('bias')

    if bias == want:
        verdict = 'SEARAH'
        ok = True
    elif bias == weak:
        verdict = 'SEARAH_LEMAH'
        ok = True
    elif bias == 'FLAT':
        verdict = 'NETRAL'
        ok = True
    else:
        verdict = 'LAWAN_ARAH'
        ok = False

    # Extended against the trade: a LONG 3+ ATR above the 4H mean is buying the
    # top of an already-stretched move. Kept as a tag, not a hard veto, because
    # trend continuation through extension is common and the 100-day sample
    # cannot tell the two apart yet.
    stretch = ctx.get('stretch')
    if stretch is not None and stretch >= 3.0:
        verdict += '+TERLALU_JAUH'

    return ok, verdict


def short_name(ctx):
    """Map the 4H bias onto the LONG/SHORT/FLAT vocabulary the census counts."""
    if ctx.get('bias') in ('BULL', 'WEAK_BULL'):
        return 'LONG'
    if ctx.get('bias') in ('BEAR', 'WEAK_BEAR'):
        return 'SHORT'
    return 'FLAT'


def fetch(candles_fn, sym):
    """Adapter so the scanner can inject its own cached loader."""
    d = candles_fn(sym, TF)
    return classify(d) if d else classify(None)


if __name__ == '__main__':
    # Self-check with synthetic data: monotone up must read BULL, monotone down
    # must read BEAR, and a flat series must not read either.
    def synth(slope, n=120):
        out = []
        p = 100.0
        for i in range(n):
            o = p
            p = p * (1 + slope)
            out.append([i, o, max(o, p) * 1.001, min(o, p) * 0.999, p, 1000.0, 0])
        return out

    up = classify(synth(0.004))
    dn = classify(synth(-0.004))
    fl = classify(synth(0.0))
    print('naik  ->', up['bias'], '| ema', up['ema'], '| struktur', up['struct'])
    print('turun ->', dn['bias'], '| ema', dn['ema'], '| struktur', dn['struct'])
    print('datar ->', fl['bias'], '| ema', fl['ema'], '| struktur', fl['struct'])
    assert up['bias'] == 'BULL', up
    assert dn['bias'] == 'BEAR', dn
    assert fl['bias'] == 'FLAT', fl
    print('LONG vs 4H turun ->', judge('LONG', dn))
    print('LONG vs 4H naik  ->', judge('LONG', up))
    print('ok')
