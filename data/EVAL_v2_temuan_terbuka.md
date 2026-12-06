# Bahan evaluasi v2 — 6 trade pertama (utk lanjutan 6 Des)

Ditulis 06-12-2026 01:00 WIB, sebelum tidur. Jangan hilangkan.

## Temuan yang BELUM selesai: satuan ADV/MFE

Skrip ukurku mencetak ADV 1.8–4.0R dan MFE 0.00R utk 6 trade v2 pertama.
Angka itu **tidak masuk akal** dan kemungkinan besar bug pengukuran, bukan fakta pasar:

- MFE tepat 0.00 di 5 dari 6 trade = mustahil kalau bar benar-benar dibaca.
  Kemungkinan: bar entri (23:00) sudah punya high di atas SL, jadi
  `after[0]` = bar entri, dan loop `after[:72]` mulai dari bar yang salah,
  atau field `r['t']` (detik) vs `opened_at` (detik) tidak sejajar dgn batas bar.
- ADV 3.69R / 4.04R juga mencurigakan: risiko cuma 0.5–0.7 ATR, jadi
  pergerakan searah 3.7R berarti ~2.2 ATR dalam 1 bar. HYPE 00:00 memang
  H 60.50 dari entry 56.79 = +0.65 ATR-ish, tapi 3.69R artinya risk-nya
  yang dihitung kecil, bukan pergerakannya besar.
- **Perlu diuji**: apakah `risk = abs(sl_initial - entry)` memakai entry
  setelah slippage sementara `sl_initial` disimpan sebelum/dari feed.
  Kalau risk terlalu kecil, semua R menggelembung.

Bar bukti mentah (WIB):
```
HYPE  entry 56.7926 sl 57.796  buka 23:44:33 tutup 00:00:00
  22:00 H 57.739 L 56.303
  23:00 H 57.907 L 56.265   <-- bar entri, high SUDAH lewat SL
  00:00 H 60.500 L 57.340
TWT   entry 0.206569 sl 0.21046  buka 23:44:33
  23:00 H 0.2070 L 0.2005   <-- high belum lewat SL
  00:00 H 0.2145 L 0.2047
JST   entry 0.135519 sl 0.13701  buka 23:44:33
  23:00 H 0.13646 L 0.13472  <-- high belum lewat SL
  00:00 H 0.13824 L 0.13579
```

## Pertanyaan Esa yang harus dijawab dgn data, bukan opini

> "Mungkin kamu masih belum memahami zona. Biarkan itu menjadi bahan
> evaluasi selanjutnya."

Dua hal berbeda yang mungkin dia maksud, dan keduanya bisa diukur terpisah:
1. **Zona entri salah tempat** — zona dibangun mengelilingi pivot, tapi
   harga pada saat scan sudah jauh di dalam/melewati zona, sehingga "entry"
   di tepi terburuk = entry yang sudah basi.
2. **Zona terlalu lebar** — 0.40 ATR wide; saat harga retest, fill di tepi
   terburuk memberi RR@fill 2.0 tapi arah sudah berbalik.

Uji yang disiapkan (belum dijalankan):
- Untuk tiap sinyal historis, ukur jarak harga-saat-scan ke zona (ATR).
  Kalau mayoritas > 0.5 ATR, sinyal memang basi saat terbit.
- Bandingkan hasil fill-di-tepi-terburuk vs fill-di-tengah-zona vs
  fill-di-retest-pertama. Kalau tepi-terburuk jauh lebih jelek, masalahnya
  di aturan fill, bukan di zona.
- Ukur berapa lama harga bertahan di dalam zona (bar) sebelum keluar.

## Status lain yang jangan diulang besok
- Bug simbol SUDAH beres (label != kontrak, api_sym di feed, label kembar ditolak).
- Cron 86022f4b3185 aktif, 01:00 WIB berikutnya.
- 7 posisi v2 terbuka, semua simbol valid.
