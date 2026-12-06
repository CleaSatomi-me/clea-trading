#!/usr/bin/env python3
"""Export the paper-trade ledger to a formatted .xlsx workbook.

Sheets:
  1. Ringkasan      - equity, winrate, R totals, per-symbol breakdown
  2. Trade Tertutup - one row per closed trade
  3. Posisi Terbuka - one row per open position
  4. Jurnal Harian  - daily PnL rollup

Usage: python3 export_xlsx.py [output.xlsx]
"""
import os
import sys
import json
from datetime import datetime, timezone, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import paper_trade as pt

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter

WIB = timezone(timedelta(hours=7))
OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.expanduser(
    "~/.hermes/cache/paper/paper_trade.xlsx")

GREEN = "FF1B7F4B"
RED = "FFB3261E"
DARK = "FF1F2933"
HEAD_BG = "FF1F2933"
ZEBRA = "FFF3F5F7"
WIN_BG = "FFE6F4EA"
LOSS_BG = "FFFDECEA"

thin = Side(style="thin", color="FFD0D7DE")
BORDER = Border(left=thin, right=thin, top=thin, bottom=thin)


def money(x):
    return round(float(x or 0), 2)


def header(ws, row, cols, widths=None):
    for i, c in enumerate(cols, 1):
        cell = ws.cell(row=row, column=i, value=c)
        cell.font = Font(bold=True, color="FFFFFFFF", size=10)
        cell.fill = PatternFill("solid", fgColor=HEAD_BG)
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = BORDER
    ws.row_dimensions[row].height = 26
    if widths:
        for i, w in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(i)].width = w


def wib_day(ts):
    try:
        return datetime.fromtimestamp(int(ts), WIB).strftime("%Y-%m-%d")
    except Exception:
        return "-"


def build(d):
    closed = d.get("closed", [])
    opens = d.get("open", [])
    start = d.get("equity_start", pt.START_EQUITY)
    equity = d.get("equity", start)
    realized = d.get("realized", 0.0)

    wb = Workbook()

    # ---------- Sheet 1: Ringkasan ----------
    ws = wb.active
    ws.title = "Ringkasan"
    ws.sheet_view.showGridLines = False
    ws["A1"] = "PAPER TRADE — LEDGER CLEA"
    ws["A1"].font = Font(bold=True, size=16, color="FFFFFFFF")
    ws["A1"].fill = PatternFill("solid", fgColor=DARK)
    ws.merge_cells("A1:D1")
    ws.row_dimensions[1].height = 32
    ws["A2"] = f"Diperbarui {datetime.now(WIB).strftime('%d-%m-%Y %H:%M')} WIB"
    ws["A2"].font = Font(italic=True, size=9, color="FF5A6673")
    ws.merge_cells("A2:D2")

    wins = [p for p in closed if p.get("pnl_usd", 0) > 0]
    losses = [p for p in closed if p.get("pnl_usd", 0) <= 0]
    total_r = sum(p.get("pnl_r", 0) for p in closed)
    avg_win = (sum(p["pnl_r"] for p in wins) / len(wins)) if wins else 0
    avg_loss = (sum(p["pnl_r"] for p in losses) / len(losses)) if losses else 0

    rows = [
        ("Modal awal", money(start), "USD"),
        ("Equity sekarang", money(equity), "USD"),
        ("Profit / loss", money(equity - start), "USD"),
        ("Return", (equity / start - 1) * 100, "%"),
        ("Realized", money(realized), "USD"),
        ("  dari posisi masih terbuka", money(realized - sum(p.get("pnl_usd", 0) for p in closed)), "USD"),
        ("", "", ""),
        ("Total trade ditutup", len(closed), ""),
        ("Menang", len(wins), ""),
        ("Kalah", len(losses), ""),
        ("Winrate", (len(wins) / len(closed) * 100) if closed else 0, "%"),
        ("", "", ""),
        ("Total R", round(total_r, 2), "R"),
        ("Rata-rata menang", round(avg_win, 2), "R"),
        ("Rata-rata kalah", round(avg_loss, 2), "R"),
        ("Profit factor", round(abs(avg_win * len(wins)) / abs(avg_loss * len(losses)), 2)
         if losses and avg_loss else 0, ""),
        ("", "", ""),
        ("Posisi terbuka", len(opens), ""),
        ("Risiko terbuka", money(sum(p.get("risk_usd", 0) for p in opens)), "USD"),
    ]
    r = 4
    header(ws, r, ["Metrik", "Nilai", "Satuan"], [34, 20, 12])
    r += 1
    for label, val, unit in rows:
        if not label:
            r += 1
            continue
        a = ws.cell(row=r, column=1, value=label)
        a.font = Font(size=10, bold=not unit == "%" and label in ("Equity sekarang", "Winrate", "Total R"))
        a.border = BORDER
        b = ws.cell(row=r, column=2, value=val)
        b.alignment = Alignment(horizontal="right")
        b.border = BORDER
        b.font = Font(size=10, bold=True)
        if unit == "USD" and label in ("Profit / loss", "Realized"):
            b.number_format = '#,##0.00;[Red]-#,##0.00'
            b.font = Font(size=10, bold=True, color=GREEN if val > 0 else RED if val < 0 else DARK)
        elif unit == "%":
            b.number_format = '0.00"%"'
            if label == "Return":
                b.font = Font(size=10, bold=True, color=GREEN if val > 0 else RED)
        elif unit == "USD":
            b.number_format = '#,##0.00'
        elif unit == "R":
            b.number_format = '+0.00"R";-0.00"R"'
            b.font = Font(size=10, bold=True, color=GREEN if val > 0 else RED)
        else:
            b.number_format = '0.00'
        c = ws.cell(row=r, column=3, value=unit)
        c.alignment = Alignment(horizontal="center")
        c.border = BORDER
        c.font = Font(size=9, color="FF5A6673")
        r += 1

    # per-symbol breakdown
    r += 1
    ws.cell(row=r, column=1, value="PER SIMBOL").font = Font(bold=True, size=11, color=DARK)
    r += 1
    header(ws, r, ["Simbol", "Trades", "Menang", "PnL USD", "Total R"],
           [34, 20, 12, 18, 12])
    r += 1
    syms = {}
    for p in closed:
        s = syms.setdefault(p["symbol"], {"n": 0, "w": 0, "pnl": 0.0, "r": 0.0})
        s["n"] += 1
        s["w"] += 1 if p.get("pnl_usd", 0) > 0 else 0
        s["pnl"] += p.get("pnl_usd", 0)
        s["r"] += p.get("pnl_r", 0)
    for sym in sorted(syms, key=lambda k: -syms[k]["pnl"]):
        s = syms[sym]
        ws.cell(row=r, column=1, value=sym).border = BORDER
        for col, val, nf in [(2, s["n"], "0"), (3, s["w"], "0"),
                             (4, money(s["pnl"]), '#,##0.00;[Red]-#,##0.00'),
                             (5, round(s["r"], 2), '+0.00"R";-0.00"R"')]:
            c = ws.cell(row=r, column=col, value=val)
            c.alignment = Alignment(horizontal="right" if col > 2 else "center")
            c.border = BORDER
            c.number_format = nf
            if col in (4, 5):
                c.font = Font(size=10, color=GREEN if val > 0 else RED if val < 0 else DARK)
        r += 1

    # ---------- Sheet 2: Trade Tertutup ----------
    ws2 = wb.create_sheet("Trade Tertutup")
    ws2.sheet_view.showGridLines = False
    cols = ["No", "Tanggal Buka (WIB)", "Simbol", "Arah", "Entry", "SL Awal",
            "SL Akhir", "TP1", "TP2", "TP3", "Qty", "Risiko USD",
            "Exit", "PnL USD", "PnL R", "PnL %", "Fee USD", "Hasil"]
    header(ws2, 1, cols,
           [6, 19, 12, 8, 13, 13, 13, 13, 13, 13, 14, 12, 10, 13, 9, 9, 10, 10])
    ws2.freeze_panes = "A2"
    r = 2
    for i, p in enumerate(sorted(closed, key=lambda x: x.get("opened_at", 0)), 1):
        tp = (p.get("tp") or [0, 0, 0])
        pnl = p.get("pnl_usd", 0)
        vals = [
            i, p.get("opened_wib", "-"), p.get("symbol", "-"),
            (p.get("side") or "").upper(), p.get("entry"),
            p.get("sl_initial"), p.get("sl"),
            tp[0] if len(tp) > 0 else None, tp[1] if len(tp) > 1 else None,
            tp[2] if len(tp) > 2 else None, p.get("qty"), p.get("risk_usd"),
            p.get("exit_reason", "-"), money(pnl), p.get("pnl_r", 0),
            p.get("pnl_pct", 0), money(p.get("fees", 0)),
            "WIN" if pnl > 0 else "LOSS",
        ]
        for j, v in enumerate(vals, 1):
            c = ws2.cell(row=r, column=j, value=v)
            c.border = BORDER
            c.font = Font(size=9)
            if j in (5, 6, 7, 8, 9, 10):
                c.number_format = '#,##0.00000'
                c.alignment = Alignment(horizontal="right")
            elif j == 11:
                c.number_format = '#,##0.0000'
                c.alignment = Alignment(horizontal="right")
            elif j in (12, 14, 17):
                c.number_format = '#,##0.00;[Red]-#,##0.00'
                c.alignment = Alignment(horizontal="right")
            elif j == 15:
                c.number_format = '+0.00"R";-0.00"R"'
                c.alignment = Alignment(horizontal="right")
            elif j == 16:
                c.number_format = '+0.00"%";-0.00"%"'
                c.alignment = Alignment(horizontal="right")
            elif j == 4:
                c.alignment = Alignment(horizontal="center")
                c.font = Font(size=9, bold=True,
                              color=RED if v == "SHORT" else GREEN)
            elif j == 18:
                c.alignment = Alignment(horizontal="center")
                c.font = Font(size=9, bold=True,
                              color=GREEN if v == "WIN" else RED)
                c.fill = PatternFill("solid", fgColor=WIN_BG if v == "WIN" else LOSS_BG)
        if pnl < 0:
            ws2.cell(row=r, column=14).font = Font(size=9, color=RED)
            ws2.cell(row=r, column=15).font = Font(size=9, color=RED)
        else:
            ws2.cell(row=r, column=14).font = Font(size=9, color=GREEN, bold=True)
            ws2.cell(row=r, column=15).font = Font(size=9, color=GREEN)
        r += 1

    # total row
    if closed:
        ws2.cell(row=r, column=1, value="").border = BORDER
        t = ws2.cell(row=r, column=3, value=f"TOTAL ({len(closed)} trade)")
        t.font = Font(bold=True, size=10)
        t.fill = PatternFill("solid", fgColor=ZEBRA)
        t.border = BORDER
        for col, val, nf in [(14, money(sum(p.get("pnl_usd", 0) for p in closed)),
                              '#,##0.00;[Red]-#,##0.00'),
                             (15, round(total_r, 2), '+0.00"R";-0.00"R"')]:
            c = ws2.cell(row=r, column=col, value=val)
            c.font = Font(bold=True, size=10)
            c.number_format = nf
            c.fill = PatternFill("solid", fgColor=ZEBRA)
            c.border = BORDER
            c.alignment = Alignment(horizontal="right")

    # ---------- Sheet 3: Posisi Terbuka ----------
    ws3 = wb.create_sheet("Posisi Terbuka")
    ws3.sheet_view.showGridLines = False
    cols3 = ["Simbol", "Arah", "Entry", "SL", "TP1", "TP2", "TP3",
             "Qty", "Risiko USD", "Terbuka (WIB)", "Status"]
    header(ws3, 1, cols3, [13, 8, 14, 14, 14, 14, 14, 16, 12, 19, 26])
    r = 2
    if not opens:
        ws3.cell(row=2, column=1, value="Tidak ada posisi terbuka").font = Font(
            italic=True, size=10, color="FF5A6673")
    for p in opens:
        tp = (p.get("tp") or [0, 0, 0])
        vals = [p.get("symbol"), (p.get("side") or "").upper(), p.get("entry"),
                p.get("sl"), tp[0] if len(tp) > 0 else None,
                tp[1] if len(tp) > 1 else None, tp[2] if len(tp) > 2 else None,
                p.get("qty"), p.get("risk_usd"), p.get("opened_wib"),
                "TP1 kena, SL breakeven" if p.get("be_moved") else "Menunggu"]
        for j, v in enumerate(vals, 1):
            c = ws3.cell(row=r, column=j, value=v)
            c.border = BORDER
            c.font = Font(size=10)
            if j in (3, 4, 5, 6, 7):
                c.number_format = '#,##0.00000'
                c.alignment = Alignment(horizontal="right")
            elif j == 8:
                c.number_format = '#,##0.0000'
                c.alignment = Alignment(horizontal="right")
            elif j == 9:
                c.number_format = '#,##0.00'
                c.alignment = Alignment(horizontal="right")
            elif j == 2:
                c.alignment = Alignment(horizontal="center")
                c.font = Font(size=10, bold=True, color=RED if v == "SHORT" else GREEN)
        r += 1

    # ---------- Sheet 4: Jurnal Harian ----------
    ws4 = wb.create_sheet("Jurnal Harian")
    ws4.sheet_view.showGridLines = False
    header(ws4, 1, ["Tanggal (WIB)", "Trades", "Menang", "PnL Closed USD", "Total R", "Kumulatif Closed"],
           [18, 10, 10, 16, 12, 18])
    ws4.freeze_panes = "A2"
    days = {}
    for p in closed:
        day = wib_day(p.get("closed_at") or p.get("opened_at", 0))
        g = days.setdefault(day, {"n": 0, "w": 0, "pnl": 0.0, "r": 0.0})
        g["n"] += 1
        g["w"] += 1 if p.get("pnl_usd", 0) > 0 else 0
        g["pnl"] += p.get("pnl_usd", 0)
        g["r"] += p.get("pnl_r", 0)
    r = 2
    cum = start
    for day in sorted(days):
        g = days[day]
        cum += g["pnl"]
        vals = [day, g["n"], g["w"], money(g["pnl"]), round(g["r"], 2), money(cum)]
        for j, v in enumerate(vals, 1):
            c = ws4.cell(row=r, column=j, value=v)
            c.border = BORDER
            c.font = Font(size=10)
            if j == 4:
                c.number_format = '#,##0.00;[Red]-#,##0.00'
                c.font = Font(size=10, bold=True, color=GREEN if v > 0 else RED)
            elif j == 5:
                c.number_format = '+0.00"R";-0.00"R"'
            elif j == 6:
                c.number_format = '#,##0.00'
            elif j in (2, 3):
                c.alignment = Alignment(horizontal="center")
            c.alignment = Alignment(horizontal="right" if j > 1 else "left")
        r += 1
    if not days:
        ws4.cell(row=2, column=1, value="Belum ada trade ditutup").font = Font(
            italic=True, size=10, color="FF5A6673")

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    wb.save(OUT)
    return OUT


if __name__ == "__main__":
    d = pt.load()
    path = build(d)
    print(f"saved: {path}")
    print(f"closed={len(d['closed'])} open={len(d['open'])} "
          f"equity={pt.fmt(d['equity'])}")
