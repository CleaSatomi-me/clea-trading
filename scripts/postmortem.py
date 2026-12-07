#!/usr/bin/env python3
"""Auto post-mortem for every position that exits on a stop.

The user asked for this on 2026-12-06: "setiap entri yang terkena stop loss kamu
langsung evaluasi ya, biar nanti kedepannya kamu juga gk terjerumus."

Manual review does not scale and gets skipped on a busy hour, so the diagnosis is
computed by the same tick that settles the trade and written to postmortem.json,
which the dashboard renders as its own table. It is deliberately NOT mixed into
findings.json -- six stop-losses in an hour would bury every other insight.

Classification, measured from candles after entry:

  sl_langsung_dilawan   true stop, hit on bar 1 with adverse >= 0.8R   -> entry timing
  sl_bergerak_lalu_balik true stop, MFE >= 0.5R but under TP1         -> target geometry
  sl_tidak_bergerak     true stop, MFE < 0.5R                          -> thesis wrong
  sl_kena_sweep         true stop, price later returned >= 1R our way  -> stop too tight
  tp1_lalu_be           TP1 filled, stop moved to entry, then BE stop  -> working as designed

SL_BE is not a failure: it means TP1 was reached and the stop was pulled to
break-even. Treating it as a loss to be diagnosed ("MFE 2.59R never reached TP1
1.92R") produced a self-contradicting sentence -- caught and fixed.

Re-running is safe: entries are keyed by position id and replaced, not duplicated.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import paper_trade as pt  # noqa: E402

CACHE = os.path.expanduser("~/.hermes/cache/paper")
LEDGER = os.path.join(CACHE, "ledger.json")
OUT = os.path.join(CACHE, "postmortem.json")


def diagnose(pos):
    """Return (kind, evidence) for a stopped-out position."""
    reason = pos.get("exit_reason")
    filled_any = any(float(f) > 0 for f in (pos.get("filled") or []))

    if reason == "SL_BE" or filled_any:
        # TP1 was reached; the stop then sat at break-even. This is decided from
        # the ledger alone, so it must be checked BEFORE any network call --
        # doing so after a fetch meant a BingX rate-limit error was reported as
        # "tidak terbaca" for a trade that was plainly a TP1-then-BE exit.
        return "tp1_lalu_be", dict(bars_to_sl=None, adverse_bar1=None, mfe_r=0.0,
                                   tp1_r=None, swept=False)

    rows = pt.fetch_klines(pos["symbol"], pos.get("interval", "1h"), 400)
    entry = float(pos["entry"])
    risk = abs(float(pos.get("sl_initial") or pos["sl"]) - entry) or 1e-12
    short = pos["side"] == "short"
    tp1 = float((pos.get("tp") or [entry])[0])

    ev = dict(bars_to_sl=None, adverse_bar1=None, mfe_r=0.0,
              tp1_r=round(abs(tp1 - entry) / risk, 2), swept=False)

    if not rows:
        return "tidak_terbaca", ev
    after = [r for r in rows if r["t"] > pos["opened_at"]]
    if not after:
        return "tidak_terbaca", ev

    mfe = 0.0
    sl_idx = None
    for i, r in enumerate(after[:200]):
        if ev["adverse_bar1"] is None:
            ev["adverse_bar1"] = round(
                ((r["h"] - entry) if short else (entry - r["l"])) / risk, 2)
        mfe = max(mfe, ((entry - r["l"]) if short else (r["h"] - entry)) / risk)
        if (r["h"] >= pos["sl_initial"]) if short else (r["l"] <= pos["sl_initial"]):
            ev["bars_to_sl"] = i + 1
            sl_idx = i
            break

    ev["mfe_r"] = round(mfe, 2)
    if sl_idx is not None:
        for r in after[sl_idx + 1:]:
            if ((entry - r["l"]) if short else (r["h"] - entry)) / risk >= 1.0:
                ev["swept"] = True
                break

    if ev["swept"] and mfe < 0.5:
        return "sl_kena_sweep", ev
    if ev["bars_to_sl"] == 1 and (ev["adverse_bar1"] or 0) >= 0.8:
        return "sl_langsung_dilawan", ev
    if mfe < 0.5:
        return "sl_tidak_bergerak", ev
    return "sl_bergerak_lalu_balik", ev


CAUSE = {
    "sl_langsung_dilawan": (
        "masuk lalu langsung dibalas",
        "Harga menembus SL di jam pertama, adverse {adverse_bar1}R. Masalahnya waktu masuk, "
        "bukan arah: begitu sinyal terbit, harga sudah bergerak menjauh dari zona. "
        "Menggeser TP tidak akan menolong yang ini."),
    "sl_bergerak_lalu_balik": (
        "sempat untung, lalu balik",
        "MFE {mfe_r}R — pernah hampir menyentuh TP1 {tp1_r}R, lalu berbalik menembus stop. "
        "Arah benar, geometri target terlalu jauh untuk gerakan yang tersedia."),
    "sl_tidak_bergerak": (
        "tidak pernah bergerak",
        "MFE cuma {mfe_r}R sebelum stop kena. Tidak ada keuntungan yang bisa diselamatkan — "
        "sinyalnya salah sejak awal, bukan salah kelola."),
    "sl_kena_sweep": (
        "stop kena sapuan",
        "Stop kena di bar {bars_to_sl}, lalu harga balik >=1R ke arah kita. Ini satu-satunya "
        "kategori yang benar-benar menunjuk ke stop terlalu rapat."),
    "tp1_lalu_be": (
        "TP1 kena, stop digeser ke BE",
        "TP1 {tp1_r}R tercapai, lalu stop dipindah ke titik masuk dan kena di situ. "
        "Ini bukan kegagalan — proteksinya bekerja seperti rancangan."),
    "tidak_terbaca": ("tidak bisa dievaluasi", "Kline tidak terbaca setelah entry."),
}


def build(pos, kind, ev):
    head, body = CAUSE[kind]
    fmt = dict((k, "-" if v is None else v) for k, v in ev.items())
    fmt["swept"] = ">=1R" if ev.get("swept") else "tidak"
    return {
        "id": "pm:" + str(pos.get("id")),
        "closed_at": pos.get("closed_at") or 0,
        "date": pt.wib_stamp(pos.get("closed_at")),
        "symbol": pos.get("symbol", ""),
        "side": pos.get("side"),
        "exit_reason": pos.get("exit_reason"),
        "pnl_r": pos.get("pnl_r"),
        "kind": kind,
        "headline": head,
        "detail": body.format(**fmt).strip(),
        "ev": ev,
    }


def run(d=None, limit=12):
    """Recompute the whole post-mortem list from the ledger (idempotent)."""
    d = d or pt.load()
    try:
        old = {x["id"]: x for x in json.load(open(OUT))}
    except Exception:
        old = {}

    stopped = [p for p in d.get("closed", [])
               if p.get("source") == "v2" and p.get("exit_reason") in ("SL", "SL_BE")]
    stopped.sort(key=lambda p: p.get("closed_at") or 0, reverse=True)

    items, added = [], []
    for pos in stopped[:limit]:
        key = "pm:" + str(pos.get("id"))
        prev = old.get(key)
        # A rate-limit blip is not a finding. Keep only real diagnoses.
        if prev and prev.get("kind") != "tidak_terbaca":
            items.append(prev)
            continue
        try:
            kind, ev = diagnose(pos)
        except Exception as e:
            kind, ev = "tidak_terbaca", {"error": str(e)[:60]}
        it = build(pos, kind, ev)
        items.append(it)
        added.append(it)

    tmp = OUT + ".tmp"
    with open(tmp, "w") as f:
        json.dump(items, f, indent=1, ensure_ascii=False)
    os.replace(tmp, OUT)
    return added


if __name__ == "__main__":
    new = run()
    if not new:
        print("tidak ada SL baru untuk dievaluasi")
    for it in new:
        print("- %-22s %s %s %+.2fR  %s" % (it["kind"], it["symbol"],
                                            it["side"].upper(), it["pnl_r"] or 0,
                                            it["headline"]))
