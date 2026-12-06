# ZONA & VOLUME — hasil ukur 24 trade v2 (6 Des 2026, 21:40 WIB)

Bukan opini. Semua angka dari `ledger.json` + kline BingX 1H.

## 1. Zona entri duduk di volume TIPIS, bukan di node

Metode: profil volume 200 bar / 40 bucket. Ukur share volume di rentang
zona entri, bandingkan dgn share yang didapat band selebar itu kalau
volume merata (base = width/40).

```
median ratio (share/base) = 0.43x
zona ratio >= 1.0 (tebal) : n=3   avg -1.15R
zona ratio <  1.0 (tipis) : n=21  avg -0.40R
```

Contoh ekstrem: COMP 0.02x (juara, +2.75R), ETHFI 0.08x (-1.14R),
JUP 0.03x (+0.66R). Arah hasil TIDAK berkorelasi dengan tebal volume.
Yang penting: **zona kita hampir selalu jauh dari node volume** (median
0.43x = kurang dari separuh kepadatan merata). Entry dibangun dari pivot
struktur, bukan dari tempat transaksi benar-benar terjadi.

Kesimpulan terukur: **`volume_zones()` tidak pernah dipakai membentuk
entry.** Fungsi itu hanya dipakai menggeser STOP (baris 301/344:
`zone_containing(zones, sl)`). Jadi klaim "signal pakai volume" hanya
benar untuk stop, tidak untuk entry. Ini celah nyata.

## 2. Target tidak cocok dengan pergerakan yang tersedia

```
MFE p10 0.00R | p25 0.00R | p50 0.48R | p75 2.06R | p90 2.53R
TP1 median saat ini: 1.92R
trade dgn MFE >= 1.0R : 11/24
trade dgn MFE >= 1.9R :  8/24
```

Separuh trade tidak pernah bergerak >0.48R ke arah kita. TP1 di 1.92R
berarti TP1 secara desain hanya tercapai oleh sepertiga terbaik.
Bukan salah pasar — target dipasang di luar jangkauan median.

## 3. Stop tidak terlalu rapat: sweep bukan penyebab utama

```
trade yg stop-nya kena                  : 23
setelah kena, harga balik >=1R ke arah kita : 4 (17%)
```

Kalau stop terlalu rapat, angka ini akan tinggi. 17% = minoritas.
Artinya mayoritas SL memang trade yang tesisnya salah, bukan kena sapu.

## 4. Yang BELUM terbukti (jangan diklaim)

- Apakah entry di node volume lebih baik. n=3 di sisi tebal, tidak cukup.
- Apakah menurunkan TP1 ke ~1.0R memperbaiki expectancy. Perlu hitung
  ulang seluruh 24 trade dgn TP berbeda, bukan diasumsikan.
- Apakah volume saat scan (vr = V/V20) memprediksi hasil. Belum diuji.

## Rencana uji berikutnya (belum dijalankan)

1. Replay 24 trade dgn TP1 di 1.0R / 1.25R / 1.5R, hitung expectancy
   masing-masing. Ini uji aritmetika, bisa dikerjakan tanpa trade baru.
2. Varian zona: entry wajib menyentuh node volume terdekat (ratio >= 0.8),
   sisanya sama. Ukur berapa sinyal yang selamat dari filter itu.
3. Kalau (2) menyisakan <5 sinyal/hari, filter terlalu ketat — longgarkan
   ke "jarak zona ke node < 0.5 ATR" alih-alih harus menyentuh.
