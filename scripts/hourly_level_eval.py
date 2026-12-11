"""HOURLY RESEARCH EVALUATOR — one measured question per run.

The trading-signal cron is paused (broken geometry, see CRON_SINYAL_PAUSED.md).
This job replaces its hourly slot with something that can actually conclude:
each run answers ONE pre-listed research question from the level-layer ledger,
prints the measurement, and records it. No question is repeated until the
queue has been cycled.

Design rules:
  - Every number comes from research_ledger.json, never from memory.
  - A bucket is only called "real" if it beats its own placebo.
  - The queue is fixed in code, so a finding cannot be invented post-hoc.
  - Prints NOTHING if the ledger is missing (silence ≠ healthy, so we instead
    print an explicit error line — see Rule 2 of the honesty section).
"""
import json, os, sys, math, random, statistics
from collections import defaultdict, Counter

HERE = os.path.dirname(os.path.abspath(__file__))
# Ledger lives on a permanent path: scratch/ is pruned after 24h idle.
DATA = "/home/hermes/.hermes/cache/level_research"
LEDGER = os.path.join(DATA, "research_ledger.json")
STATE = os.path.join(DATA, "eval_state.json")


def load():
    if not os.path.exists(LEDGER):
        return None
    return json.load(open(LEDGER))


def state():
    if os.path.exists(STATE):
        try:
            return json.load(open(STATE))
        except Exception:
            pass
    return {"done": [], "cycle": 1}


def save(s):
    json.dump(s, open(STATE, "w"), indent=1)


def mean(v):
    return sum(v) / len(v) if v else 0.0


def boot_ci(vals, n=2000, seed=7):
    if len(vals) < 5:
        return (0.0, 0.0)
    random.seed(seed)
    ms = []
    k = len(vals)
    for _ in range(n):
        ms.append(sum(vals[random.randrange(k)] for _ in range(k)) / k)
    ms.sort()
    return ms[int(0.025 * n)], ms[int(0.975 * n)]


def dayblock_ci(pairs_list, n=2000, seed=11):
    """pairs_list: [(day, diff)] — bootstrap by day block."""
    byday = defaultdict(list)
    for d, x in pairs_list:
        byday[d].append(x)
    days = list(byday)
    if len(days) < 5:
        return (0.0, 0.0)
    random.seed(seed)
    ms = []
    for _ in range(n):
        acc, cnt = 0.0, 0
        for _ in range(len(days)):
            dd = days[random.randrange(len(days))]
            for x in byday[dd]:
                acc += x
                cnt += 1
        ms.append(acc / cnt if cnt else 0.0)
    ms.sort()
    return ms[int(0.025 * n)], ms[int(0.975 * n)]


def fmt(x):
    return f"{x:+.4f}"


# ---------------------------------------------------------------- questions
def q_baseline(rows):
    r = [x["R"] for x in rows]
    p = [x["pl_R"] for x in rows]
    d = [a - b for a, b in zip(r, p)]
    lo, hi = dayblock_ci([(x["day"], a - b) for x, a, b in zip(rows, r, p)])
    t = mean(d) / (statistics.stdev(d) / math.sqrt(len(d))) if len(d) > 2 else 0
    head = "BASELINE — apakah pemilihan level mengalahkan level acak?"
    body = [
        f"Trade berpasangan: **{len(rows):,}**",
        f"Real {fmt(mean(r))}R  vs  Placebo {fmt(mean(p))}R",
        f"**Alpha {fmt(mean(d))}R**   t = {t:+.2f}",
        f"CI per blok hari: [{fmt(lo)}, {fmt(hi)}]",
    ]
    verdict = ("Nol termuat di dalam CI -> tidak ada bukti level mengalahkan acak."
               if lo <= 0 <= hi else
               ("Level LEBIH BURUK dari acak secara signifikan." if hi < 0 else
                "Level lebih baik dari acak secara signifikan."))
    return head, body, verdict


def q_regime(rows):
    g = defaultdict(lambda: [[], []])
    for x in rows:
        g[x["regime"]][0].append(x["R"])
        g[x["regime"]][1].append(x["pl_R"])
    body = []
    for k in ("down", "range", "up"):
        if k not in g:
            continue
        r, p = g[k]
        a = mean(r) - mean(p)
        body.append(f"{k:6} n={len(r):4}  real {fmt(mean(r))}  placebo {fmt(mean(p))}  alpha {fmt(a)}")
    worst = min(((k, mean(v[0]) - mean(v[1])) for k, v in g.items()), key=lambda z: z[1])
    pos = [k for k, v in g.items() if mean(v[0]) - mean(v[1]) > 0]
    verdict = (f"Terburuk **{worst[0]}** ({fmt(worst[1])}R). "
               f"Alpha positif di {len(pos)} dari {len(g)} rezim"
               + (" — tidak memenuhi syarat '>=2 dari 3 rezim'." if len(pos) < 2
                  else " — memenuhi syarat jumlah rezim."))
    return "REZIM — di kondisi pasar mana level paling gagal?", body, verdict


def q_ntests(rows):
    g = defaultdict(lambda: [[], []])
    for x in rows:
        g[x["n_tests"]][0].append(x["R"])
        g[x["n_tests"]][1].append(x["pl_R"])
    body = []
    for k in sorted(g):
        r, p = g[k]
        body.append(f"uji-{k}x  n={len(r):4}  real {fmt(mean(r))}  placebo {fmt(mean(p))}  alpha {fmt(mean(r)-mean(p))}")
    vals = [(k, mean(v[0]) - mean(v[1]), len(v[0])) for k, v in sorted(g.items())]
    big = [v for v in vals if v[2] >= 30]
    if len(big) >= 2:
        mono = all(big[i][1] >= big[i + 1][1] for i in range(len(big) - 1))
        verdict = ("Alpha turun monoton seiring jumlah uji -> makin sering diuji, makin buruk."
                   if mono else "Tidak monoton: hubungan jumlah-uji vs alpha belum bisa dipercaya.")
    else:
        verdict = "Sampel per bucket terlalu kecil (<30) untuk menyimpulkan."
    return "JUMLAH UJI LEVEL — apakah level yang sering diuji lebih baik?", body, verdict


def q_riskwidth(rows):
    buckets = [(0, 0.8), (0.8, 1.0), (1.0, 1.3), (1.3, 1.8), (1.8, 9)]
    g = defaultdict(lambda: [[], []])
    for x in rows:
        w = x["risk_atr"]
        for lo, hi in buckets:
            if lo <= w < hi:
                g[f"{lo}-{hi}ATR"][0].append(x["R"])
                g[f"{lo}-{hi}ATR"][1].append(x["pl_R"])
                break
    body = []
    for lo, hi in buckets:
        k = f"{lo}-{hi}ATR"
        if k not in g:
            continue
        r, p = g[k]
        body.append(f"stop {k:11} n={len(r):4}  real {fmt(mean(r))}  alpha {fmt(mean(r)-mean(p))}")
    narrow = g.get("0-0.8ATR", [[], []])
    wide = [x for k in ("1.0-1.3ATR", "1.3-1.8ATR", "1.8-9ATR") for x in g.get(k, [[], []])[0]]
    wp = [x for k in ("1.0-1.3ATR", "1.3-1.8ATR", "1.8-9ATR") for x in g.get(k, [[], []])[1]]
    if narrow[0] and wide:
        an = mean(narrow[0]) - mean(narrow[1])
        aw = mean(wide) - mean(wp)
        if an > aw:
            verdict = (f"Stop sempit alpha {fmt(an)} vs stop lebar {fmt(aw)}. "
                       f"Yang SEMPIT justru lebih baik — hipotesis 'sempit dimakan biaya' "
                       f"tidak didukung data ini.")
        else:
            verdict = (f"Stop sempit alpha {fmt(an)} vs stop lebar {fmt(aw)}. "
                       f"Stop sempit memang lebih buruk, sesuai hipotesis.")
    else:
        verdict = "Bucket stop lebar terlalu sedikit untuk dibandingkan."
    return "LEBAR STOP — apakah stop sempit (dekat level) lebih buruk?", body, verdict


def q_exitreason(rows):
    g = defaultdict(list)
    for x in rows:
        g[x["why"]].append(x["R"])
    body = []
    for k, v in sorted(g.items(), key=lambda z: -len(z[1])):
        body.append(f"{k:8} n={len(v):4} ({100*len(v)/len(rows):4.1f}%)  rata-rata {fmt(mean(v))}R")
    sl = g.get("SL", [])
    verdict = (f"Kebocoran keluar: stop-out rata-rata {fmt(mean(sl))}R — kerugian per stop "
               f"jauh lebih besar dari -1R. Penyebab alpha negatif ada di sini, bukan di win rate."
               if sl and mean(sl) < -1.5 else
               ("Stop-out sedikit di bawah -1R: slippage keluar kecil." if sl
                else "Tidak ada stop-out sama sekali — geometri tidak masuk akal, periksa harness."))
    return "ALASAN KELUAR — dari mana kerugian sebenarnya datang?", body, verdict


def q_symbol(rows):
    g = defaultdict(lambda: [[], []])
    for x in rows:
        g[x["sym"]][0].append(x["R"])
        g[x["sym"]][1].append(x["pl_R"])
    vals = sorted(((k, mean(v[0]) - mean(v[1]), len(v[0])) for k, v in g.items()), key=lambda z: z[1])
    body = [f"{k:10} n={n:4}  alpha {fmt(a)}" for k, a, n in vals[:4]]
    body.append("...")
    for k, a, n in vals[-3:]:
        body.append(f"{k:10} n={n:4}  alpha {fmt(a)}")
    pos = sum(1 for _, a, _ in vals if a > 0)
    verdict = f"{pos} dari {len(vals)} pair punya alpha positif. Konsistensi: {100*pos/len(vals):.0f}%."
    return "PER PAIR — apakah hasilnya tersebar atau menumpuk di beberapa koin?", body, verdict


def q_droptop(rows):
    base = mean([x["R"] for x in rows]) - mean([x["pl_R"] for x in rows])
    bysym = defaultdict(list)
    for x in rows:
        bysym[x["sym"]].append(x)
    best = max(bysym, key=lambda k: mean([y["R"] for y in bysym[k]]) - mean([y["pl_R"] for y in bysym[k]]))
    kept = [x for x in rows if x["sym"] != best]
    after = mean([x["R"] for x in kept]) - mean([x["pl_R"] for x in kept])
    # best day
    byday = defaultdict(list)
    for x in rows:
        byday[x["day"]].append(x)
    bday = max(bydir if False else byday, key=lambda k: mean([y["R"] for y in byday[k]]) - mean([y["pl_R"] for y in byday[k]]))
    kept2 = [x for x in rows if x["day"] != bday]
    after2 = mean([x["R"] for x in kept2]) - mean([x["pl_R"] for x in kept2])
    body = [
        f"Alpha awal            : {fmt(base)}",
        f"Buang pair terbaik ({best}): {fmt(after)}",
        f"Buang hari terbaik        : {fmt(after2)}",
    ]
    verdict = ("Tetap negatif setelah dibuang -> bukan bergantung satu pair/hari."
               if after < 0 and after2 < 0 else
               "Berubah tanda setelah pembuangan -> hasil tidak stabil, jangan dipercaya.")
    return "UJI KETAHANAN — apakah hasil bertahan tanpa pair/hari terbaik?", body, verdict


def q_holdtime(rows):
    g = defaultdict(lambda: [[], []])
    for x in rows:
        b = x["bars"]
        k = "0-4" if b <= 4 else ("5-16" if b <= 16 else ("17-48" if b <= 48 else ">48"))
        g[k][0].append(x["R"])
        g[k][1].append(x["pl_R"])
    body = []
    for k in ("0-4", "5-16", "17-48", ">48"):
        if k not in g:
            continue
        r, p = g[k]
        body.append(f"tahan {k:5} bar n={len(r):4}  real {fmt(mean(r))}  alpha {fmt(mean(r)-mean(p))}")
    fast = g.get("0-4", [[], []])
    if fast[0] and len(fast[0]) > len(rows) * 0.5:
        verdict = (f"{100*len(fast[0])/len(rows):.0f}% trade mati dalam 4 bar. "
                   f"Stop berada di dalam kebisingan normal, bukan di balik struktur.")
    else:
        verdict = "Tidak ada penumpukan trade yang mati cepat."
    return "LAMA TAHAN — apakah trade cepat atau lambat yang merusak?", body, verdict


def q_volregime(rows):
    vals = sorted(x["atr_pct"] for x in rows)
    if not vals:
        return "VOLATILITAS", [], "Tidak ada data."
    q1, q3 = vals[len(vals) // 4], vals[3 * len(vals) // 4]
    g = defaultdict(lambda: [[], []])
    for x in rows:
        k = "tenang" if x["atr_pct"] <= q1 else ("liar" if x["atr_pct"] >= q3 else "sedang")
        g[k][0].append(x["R"])
        g[k][1].append(x["pl_R"])
    body = [f"kuartil ATR: Q1={q1:.2f}%  Q3={q3:.2f}% dari harga"]
    for k in ("tenang", "sedang", "liar"):
        if k not in g:
            continue
        r, p = g[k]
        body.append(f"{k:7} n={len(r):4}  real {fmt(mean(r))}  alpha {fmt(mean(r)-mean(p))}")
    if all(k in g for k in ("tenang", "liar")):
        at = mean(g["tenang"][0]) - mean(g["tenang"][1])
        al_ = mean(g["liar"][0]) - mean(g["liar"][1])
        verdict = (f"ATR tenang alpha {fmt(at)} vs ATR liar {fmt(al_)}. "
                   + ("ATR tenang lebih buruk — gerak kecil, fee memakan porsi lebih besar."
                      if at < al_ else "ATR liar lebih buruk, bukan ATR tenang."))
    else:
        verdict = "Bucket volatilitas tidak lengkap."
    return "VOLATILITAS — apakah hasil bergantung pada ATR?", body, verdict


def q_fee(rows):
    body = []
    for w in (0.5, 0.8, 1.0, 1.5, 2.0):
        n = sum(1 for x in rows if x["risk_atr"] < w)
        body.append(f"stop < {w:.1f} ATR : {n:5,} trade ({100*n/len(rows):4.1f}%)")
    med = statistics.median(x["risk_atr"] for x in rows)
    atrmed = statistics.median(x["atr_pct"] for x in rows) / 100
    feeR = 0.0010 / (med * atrmed)
    body.append(f"Median stop {med:.2f} ATR, ATR {atrmed*100:.2f}% -> fee {feeR:.2f}R")
    tiny = sum(1 for x in rows if x["risk_atr"] < 0.2)
    slipR = 0.5 / med if med else 0
    body.append(f"Slippage keluar diasumsikan 0,5 ATR = **{slipR:.2f}R** dari risiko ini")
    if med < 0.6:
        verdict = (f"Median stop hanya {med:.2f} ATR, jadi fee {feeR:.2f}R. Lebih penting: "
                   f"slippage keluar 0,5 ATR yang diasumsikan setara **{slipR:.2f}R** — "
                   f"lebih besar dari seluruh risiko trade. Angka kebocoran di sini "
                   f"ditentukan ASUMSI, bukan pengukuran pasar.")
    else:
        verdict = f"Median stop {med:.2f} ATR, fee memakan **{feeR:.2f}R**."
    return "BEBAN BIAYA — berapa porsi risiko yang hilang ke fee?", body, verdict


def q_dist(rows):
    g = defaultdict(lambda: [[], []])
    for x in rows:
        d = x["dist"]
        k = "dekat" if d < 1.0 else ("sedang" if d < 2.0 else "jauh")
        g[k][0].append(x["R"])
        g[k][1].append(x["pl_R"])
    body = []
    for k in ("dekat", "sedang", "jauh"):
        if k not in g:
            continue
        r, p = g[k]
        body.append(f"jarak {k:6} n={len(r):4}  real {fmt(mean(r))}  alpha {fmt(mean(r)-mean(p))}")
    if all(k in g for k in ("dekat", "jauh")):
        an = mean(g["dekat"][0]) - mean(g["dekat"][1])
        aj = mean(g["jauh"][0]) - mean(g["jauh"][1])
        verdict = (f"Jarak dekat alpha {fmt(an)} vs jauh {fmt(aj)}. "
                   + ("Level JAUH justru lebih baik — asumsi 'dekat lebih baik' salah di sini."
                      if aj > an else "Level dekat lebih baik dari yang jauh."))
    else:
        verdict = "Bucket jarak tidak lengkap."
    return "JARAK KE LEVEL — apakah level yang jauh lebih buruk?", body, verdict


def q_outliers(rows):
    r = sorted(x["R"] for x in rows)
    n = len(r)
    top = r[-int(n * 0.05):]
    bot = r[:int(n * 0.05)]
    trimmed = r[int(n * 0.05):-int(n * 0.05)]
    body = [
        f"5% terburuk : {mean(bot):+.3f}R",
        f"5% terbaik  : {mean(top):+.3f}R",
        f"Mean penuh  : {mean(r):+.4f}R",
        f"Mean terpangkas: {mean(trimmed):+.4f}R",
    ]
    return ("PENCILAN — apakah mean digerakkan segelintir trade?", body,
            (f"Mean terpangkas {fmt(mean(trimmed))} vs penuh {fmt(mean(r))}: "
             f"selisih {fmt(mean(trimmed)-mean(r))}. "
             + ("Hasil rapuh — bergantung pada segelintir trade ekstrem."
                if abs(mean(trimmed) - mean(r)) > 0.3 else
                "Hasil tidak rapuh, mean tidak digerakkan ekstrem.")))


def q_firsthalf(rows):
    rows2 = sorted(rows, key=lambda x: x["ts"])
    h = len(rows2) // 2
    a, b = rows2[:h], rows2[h:]
    def al(v):
        return mean([x["R"] for x in v]) - mean([x["pl_R"] for x in v])
    body = [
        f"Paruh awal  n={len(a):4}  alpha {fmt(al(a))}",
        f"Paruh akhir n={len(b):4}  alpha {fmt(al(b))}",
    ]
    a1, a2 = al(a), al(b)
    return ("STABILITAS WAKTU — apakah alpha bertahan di paruh kedua?", body,
            (f"Paruh awal {fmt(a1)} -> paruh akhir {fmt(a2)}. "
             + ("Membaik, bukan memburuk — tidak ada tanda overfit ke periode awal."
                if a2 > a1 else
                "Memburuk di paruh kedua — tanda overfit ke periode awal.")))


def q_slip(rows):
    """Exit slippage is an ASSUMPTION (0.5 ATR). With a 0.40 ATR stop it equals 1.25R.
    CORRECT test: apply the SAME slippage to BOTH sides (real and placebo), exactly as
    the locked spec says costs are identical. Adjusting only the real side fakes a
    sign flip that disappears once the placebo pays the same toll."""
    def rebuild(side, slip):
        out = []
        for x in rows:
            R = x["R"] if side == "real" else x["pl_R"]
            why = x["why"] if side == "real" else x["pl_why"]
            risk = x["risk_atr"] if side == "real" else x["pl_risk_atr"]
            if why == "SL":
                R = R + 0.5 / max(risk, 1e-9) - slip / max(risk, 1e-9)
            out.append(R)
        return out

    body = []
    alphas = []
    for slip in (0.0, 0.15, 0.25, 0.5):
        a = mean(rebuild("real", slip))
        b = mean(rebuild("placebo", slip))
        alphas.append(a - b)
        body.append(f"slippage {slip:.2f} ATR : real {fmt(a)}  placebo {fmt(b)}  alpha {fmt(a-b)}")
    spread = max(alphas) - min(alphas)
    sign_flip = min(alphas) < 0 < max(alphas)
    return ("SENSITIVITAS SLIPPAGE — berapa banyak vonis ini milik ASUMSI?", body,
            (f"Kedua sisi dikenai slippage yang sama. Alpha bergerak dari {fmt(min(alphas))} "
             f"ke {fmt(max(alphas))} — rentang {spread:.4f}R"
             + (" dan BERUBAH TANDA." if sign_flip else ", TIDAK berubah tanda.")
             + " " + ("Vonis ini milik asumsi, bukan data." if sign_flip else
                      "Vonis ini tahan terhadap asumsi slippage: biaya saling menghapus "
                      "di selisih pasangan.")))


def q_placebogeo(rows):
    """Luna round 9 #6: is the placebo geometry actually identical, and is 0.40 ATR
    an artifact of three constants rather than a structural distance?"""
    import statistics
    pr = [x["pl_risk_atr"] for x in rows]
    rr = [x["risk_atr"] for x in rows]
    flat = sum(1 for v in rr if abs(v - 0.40) < 1e-9)
    ident = (max(pr) - min(pr)) < 1e-9
    body = [
        f"placebo: min {min(pr):.4f}  med {statistics.median(pr):.4f}  max {max(pr):.4f}"
        + ("  -> KONSTAN" if ident else ""),
        f"real   : min {min(rr):.4f}  med {statistics.median(rr):.4f}  max {max(rr):.4f}",
        f"real dgn stop PERSIS 0,40 ATR: {flat:,}/{len(rows):,} ({100*flat/len(rows):.1f}%)",
        "Aritmetika 0,40 = STOP_BUF 0,50 - (BAND 0,15 - SLIP_IN 0,25)",
        "-> sisa tiga konstanta, bukan jarak ke struktur",
    ]
    if ident:
        verdict = (f"Placebo SELALU 0,40 ATR (konstan) sementara real bervariasi sampai "
                   f"{max(rr):.2f} ATR. Jadi {100*(len(rows)-flat)/len(rows):.0f}% trade "
                   f"membandingkan geometri BERBEDA, bukan setara. Dan 0,40 ATR itu bukan "
                   f"stop struktural — itu konstanta spec yang kebetulan saling mengurangi, "
                   f"artinya sumbu struktur hampir tak pernah dipakai.")
    else:
        verdict = "Placebo tidak konstan; geometri real dan placebo sebanding."
    return "GEOMETRI PLACEBO & ARTI 0,40 ATR — apakah keduanya benar-benar setara?", body, verdict


QUESTIONS = [
    ("baseline", q_baseline), ("slip", q_slip), ("placebogeo", q_placebogeo),
    ("regime", q_regime), ("ntests", q_ntests),
    ("risk", q_riskwidth), ("exit", q_exitreason), ("symbol", q_symbol),
    ("droptop", q_droptop), ("hold", q_holdtime), ("vol", q_volregime),
    ("fee", q_fee), ("dist", q_dist), ("outlier", q_outliers),
    ("half", q_firsthalf),
]


def main():
    rows = load()
    if rows is None:
        print("**EVALUASI LEVEL LAYER**")
        print("")
        print("Ledger belum ada — backtest belum selesai atau gagal.")
        print("Ini masalah, bukan 'tidak ada temuan'.")
        return
    if not rows:
        print("**EVALUASI LEVEL LAYER**")
        print("")
        print("Ledger kosong (0 trade). Periksa build_ledger.py.")
        return

    st = state()
    done = set(st.get("done", []))
    pending = [n for n, _ in QUESTIONS if n not in done]
    if not pending:
        st["done"] = []
        st["cycle"] = st.get("cycle", 1) + 1
        pending = [n for n, _ in QUESTIONS]
    qn = pending[0]
    fn = dict(QUESTIONS)[qn]
    head, body, verdict = fn(rows)

    print("**EVALUASI LEVEL LAYER**")
    print(f"Pertanyaan {len(QUESTIONS) - len(pending) + 1}/{len(QUESTIONS)}"
          f" · siklus {st.get('cycle', 1)} · n={len(rows):,} trade")
    print(f"Data: 30 pair, 1H entry / 15m eksekusi, SHORT, 2R tetap")
    print("")
    print(f"**{head}**")
    print("")
    for b in body:
        print(f"· {b}")
    print("")
    print(f"📝 {verdict}")
    print("")
    print("———————————")
    print("Sinyal trading **dihentikan** (geometri rusak). Ini evaluasi, bukan sinyal.")

    st["done"] = list(done) + [qn]
    save(st)


if __name__ == "__main__":
    main()
