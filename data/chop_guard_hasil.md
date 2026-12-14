# Chop guard — hasil pengukuran

Catatan ini mendokumentasikan **dasar angka** untuk `chop_guard.py`: fitur apa
yang dipakai, apa yang ditolak, dan seberapa yakin kita. Tujuannya supaya
keputusan ini bisa ditinjau ulang dengan data, bukan dengan ingatan.

## Masalah

Buku **short** merugi saat BTC bergerak bolak-balik, dan untung saat alt turun
teratur sementara BTC datar. Ringkasan 12 hari (521 closed trades):

- short total: 421 trade, win 49%, **+33,4R / +$2.503**
- long total: 105 trade, win 58%, **+57,3R / +$7.507**

Hari ekstrem: 14 Des short +$3.624 (25 trade), 08 Des short −$2,8k di dalam
chop, 09 Des −$2,2k, 10 Des −$1,4k. Satu hari terbaik > seluruh sisa buku short
digabung (396 trade: −$1.121). Itu bukan bukti edge, itu satu hari.

## Data & metode

- Sampel: 421 short closed, 03–14 Des 2026, dari `~/.hermes/cache/paper/ledger.json`.
- Konteks: BTC-USDT 1H dari BingX public klines, **bar yang sudah tutup**, fitur
  dicocokkan ke jam `opened_at` (offset 0 jam untuk 200/200 sampel pertama).
- Validasi: split train/test 50/50 berdasarkan waktu (bukan acak), lalu uji
  permutasi dua sisi 20.000 kali.

Fitur diuji: `rng_atr` (range candle / ATR), `eff6` (efficiency ratio 6 jam =
net/path), `atr_pct`, `mom24`, `ema_gap` (posisi vs EMA50 / ATR), `atr_ratio`
(ATR vs rata-rata 20 bar).

## Hasil: yang lolos validasi

Kedua fitur konsisten **di paruh latih dan uji**:

| fitur | aturan chop | train (avgR) | test (avgR) |
|---|---|---|---|
| `rng_atr` | < 0,60 (candle tipis) | −0,31 | −0,22 |
| `eff6` | ≥ 0,70 (harga lurus 6 jam) | −0,29 | −0,47 |
| gabungan A+B | salah satu true | −0,25 | −0,25 |

Gabungan A+B: **297 trade lolos** (win 56%, +64,7R) vs **124 dibuang**
(win 35%, −31,3R). Total setelah filter: **+64,7R vs +33,4R** sebelum.
Biaya: 29% sinyal short tidak diambil. Hari terbaik (14 Des) tetap positif
($1.200 disimpan vs $838 dibuang). Permutasi: **p ≈ 0,0007**.

## Hasil: yang ditolak

- `atr_ratio` — in-sample tampak bagus, **flip tanda out-of-sample**, dan
  membuang +$1.835 dari hari terbaik. Ditolak.
- `mom24`, `ema_gap`, `atr_pct` — arah efek berpindah antar paruh. Ditolak.
- Ambang sengaja **bukan** hasil pencarian grid; nilai 0,60 / 0,70 diambil dari
  titik di mana dua paruh sepakat, bukan titik optimal in-sample.

## Batasan yang harus diingat

1. Sampel hanya **12 hari** dan satu regime pasar. p-value kecil ≠ edge permanen.
2. Filter ini hanya diukur pada **short**. Long tidak digate (tidak ada bukti
   long ikut terpengaruh); menerapkannya ke long = perubahan tanpa dasar.
3. Bila data konteks gagal diambil, guard **membuka** entry (fail-open), bukan
   menutup — gangguan API tidak boleh menjadi perubahan strategi diam-diam.
4. Guard tidak mengubah ukuran posisi, hanya melewati entry short saat kondisi
   "chop". Positif-tapi-lebih-sedikit-trade adalah tujuan, bukan efek samping.

## Verifikasi live

- `python3 chop_guard.py` → probe range 1,89 ATR / eff6 0,05 → SHORT **BOLEH**.
- `dry_scan.py` dengan `DRY_FORCE_CHOP=1`: v2 17 short ditolak, 0 sinyal;
  v3 30 → 0 ditolak. Dengan konteks normal: v2 15 sinyal lolos, v3 (injeksi)
  30 lolos. `chop_guard` muncul di census penolakan.
- `allow_short`: BEAR di-block saat chop, BULL tetap lolos, konteks `None`
  → fail-open.
