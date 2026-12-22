#!/usr/bin/env bash
# Diary harian Clea — background script (no_agent), pola sama seperti hourly_signal_scan_v2.py.
#
# Kenapa script, bukan job agen: job agen lewat otak model dan kena rate limit
# (dua kali gagal: 9 Des 00:37, 9 Des 17:01 UTC dengan "service is busy").
# Script ini dipanggil scheduler cron sebagai no_agent: scheduler melemparnya ke
# latar belakang dan tidak menunggu jawaban LLM, jadi satu run yang lambat atau
# gagal tidak pernah memblokir ticker atau membunuh job lain.
#
# Yang dikerjakan: lemparkan `hermes -z` sekali saja (satu turn CLI, bukan agen
# penuh), yang akan menulis file diary + INDEX + JURNAL HARIAN via subagen.
# Setuju dengan pedoman "hemat token": argumentasi dan penulisan diary
# dilakukan subagen, script ini hanya jembatan.

set -uo pipefail

export PATH="$HOME/.local/bin:$PATH"
BASE=/home/hermes/.hermes
STAMP="$(TZ=Asia/Jakarta date '+%Y-%m-%d %H:%M WIB')"
# LOG & DIARY_DIR bisa di-override lewat env supaya loop retry bisa diuji di
# direktori sementara tanpa menyentuh log/berkas asli.
LOG="${DIARY_LOG:-$BASE/cron/output/diary_bg.log}"
DIARY_DIR="${DIARY_DIR:-$BASE/memory/diary}"
LOCK="$BASE/cron/output/diary_bg.lock"

# Satu eksekusi pada satu waktu: kalau ticker memanggil dua kali (mis. retry),
# yang kedua menunggu sampai yang pertama selesai, tidak menumpuk.
exec 9>"$LOCK"
if ! flock -n 9; then
    echo "$STAMP skip: run lain masih jalan" >> "$LOG"
    exit 0
fi

# Prompt penuh untuk hermes -z. Tanggal WIB dihitung di sini supaya tidak
# bergantung pada jam dinding host.
PROMPT_FILE="${DIARY_PROMPT_FILE:-$BASE/cron/prompts/diary_bg.md}"
PROMPT="$(cat "$PROMPT_FILE")"
TODAY="${DIARY_TODAY:-$(TZ=Asia/Jakarta date '+%Y-%m-%d')}"
# DIARY_TODAY pins the day for a late re-run: without it a re-run after
# midnight WIB would write tomorrow's file and skip the missed day entirely.
PROMPT="${PROMPT//__TODAY__/$TODAY}"

echo "$STAMP ===== mulai ===== " >> "$LOG"
start=$(date +%s)

# Satu turn CLI. Exit code 0 = berhasil, di-echo ke stderr cron supaya tercatat
# pada job tanpa menutup output sukses.
#
# timeout 1200s terbukti TERLALU PENDEK: run sukses 9 Des makan 1298s, dan 10 Des
# mati di detik ke-1200 (rc=124) dengan nol byte ditulis. Turn diary butuh 20-30
# menit karena membaca ledger, dedupe, dan menulis tiga file. Dinaikkan ke 2400s
# dan diberi satu percobaan ulang — kalau percobaan pertama mati di tengah, yang
# kedua masih sempat menutup hari.
DIARY_TIMEOUT="${DIARY_TIMEOUT:-2400}"
MAX_ATTEMPT=2

# Diary sudah valid? Dipakai untuk membedakan dua mode kegagalan rc=124:
#   (A) mati SEBELUM apa pun ditulis  -> file tidak ada/kosong -> layak diulang
#   (B) semua sudah ditulis, proses cuma menggantung -> mengulang berarti
#       menduplikasi entri (prompt menambah "## Lanjutan") dan membakar 40 menit.
# Tiga syarat: file ada, >1024 byte, baris pertama "# ..." dan memuat tanggal.
diary_ok() {
    local f="$DIARY_DIR/$TODAY.md"
    [ -f "$f" ] || return 1
    [ "$(stat -c%s "$f")" -gt 1024 ] || return 1
    head -1 "$f" | grep -q "^# .*$TODAY" || return 1
    return 0
}

rc=1
delivered=0
for attempt in $(seq 1 $MAX_ATTEMPT); do
    if timeout "$DIARY_TIMEOUT" hermes -z "$PROMPT" >> "$LOG" 2>&1; then
        rc=0
        echo "$STAMP selesai OK (0) percobaan $attempt" >> "$LOG"
        break
    else
        rc=$?
        echo "$STAMP GAGAL rc=$rc percobaan $attempt/$MAX_ATTEMPT" >> "$LOG"
        # Cek hasil kerja dulu sebelum memutuskan retry.
        if diary_ok; then
            echo "$STAMP deliverable OK walau rc=$rc (tidak retry)" >> "$LOG"
            delivered=1
            break
        fi
        [ "$attempt" -lt "$MAX_ATTEMPT" ] && sleep 30
    fi
done
elapsed=$(( $(date +%s) - start ))
echo "$STAMP durasi ${elapsed}s rc=$rc" >> "$LOG"

# long_term.md is read first on every fresh session, so its JURNAL HARIAN
# section is a rolling 3-entry window. Without this trim it grows by a full
# diary entry per day and inflates every future context.
# delivered=1 (rc=124 tapi entri sudah tertulis) tetap dipangkas: isinya memang
# sudah masuk, jadi jendela 3 entri harus dijaga.
if [ "$rc" = 0 ] || [ "$delivered" = 1 ]; then
    python3 "$BASE/scripts/trim_journal.py" 3 >> "$LOG" 2>&1 || echo "$STAMP trim gagal" >> "$LOG"
fi

# Cron no_agent mengirimkan stdout. Jangan banner panjang — cukup konfirmasi
# minimal; isi lengkap ada di file diary & INDEX.
# rc asli (124) tetap tercatat di log sebagai anomali, tapi exit code dibuat 0
# kalau entri sudah valid — kalau tidak, scheduler menganggap job gagal dan
# memicu run ulang yang justru menduplikasi entri.
if [ "$rc" = 0 ]; then
    echo "Diary $TODAY selesai ditulis. File: memory/diary/$TODAY.md"
elif [ "$delivered" = 1 ]; then
    echo "Diary $TODAY sudah lengkap (rc=$rc, tidak diulang). File: memory/diary/$TODAY.md"
    exit 0
fi
exit $rc
