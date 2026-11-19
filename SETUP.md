# SETUP — MAINFRAME Crypto Calendar

Step-by-step untuk bikin kalender ini terkirim otomatis ke Discord server lo
**seminggu sekali**. Total waktu setup: sekitar 20–30 menit, sekali doang.

Ikuti urutannya. Tiap step ada cara cek "berhasil atau nggak".

---

## STEP 0 — Yang lo butuhin (checklist)

| # | Kebutuhan | Keterangan |
|---|---|---|
| 1 | Akses admin ke Discord server MAINFRAME | Buat bikin webhook/bot. Kalau bukan admin, minta yang admin. |
| 2 | Server/VPS yang nyala 24/7 | Ini yang WAJIB. Laptop lo jangan — kalau laptop tidur, jadwalnya nggak jalan. |
| 3 | Python 3.9+ di server itu | Cek: `python3 -V` |
| 4 | Repo GitHub lo (`authorizedonly/CC`) | Udah ada, udah ke-merge ke `main`. |
| 5 | API key Finnhub (GRATIS) | Opsional tapi **sangat disarankan**. Tanpa ini, data makro diambil dari snapshot yang gua verifikasi manual — bakal basi setelah Desember 2026. |

Yang **nggak** lo butuhin: langganan berbayar, database, Docker, atau server
Discord bot yang udah jalan (ternyata belum ada, jadi ini pakai webhook).

**Pilih server-nya dulu.** Ini keputusan paling penting. Rekomendasi gua:

- **VPS murah** (DigitalOcean/Vultr/Hetzner, ~$4–6/bulan) — paling gampang
- **Oracle Cloud Free Tier** — gratis permanen, lumayan ribet daftarnya
- **Raspberry Pi di rumah** — gratis, tapi harus selalu nyala + internet stabil

Kalau lo nggak punya server sama sekali, bilang aja — ada alternatif pakai
GitHub Actions (gratis, tapi ada keterbatasan yang gua jelasin di STEP 5B).

---

## STEP 1 — Ambil API key Finnhub (gratis)

Ini yang bikin data makro lo selalu fresh, bukan dari snapshot.

1. Buka https://finnhub.io/register
2. Daftar pakai email → verifikasi
3. Masuk ke dashboard → copy **API key** (bentuknya kayak `d1abc2def3...`)

**Free tier dapat:** economic calendar US + internasional, 60 request/menit.
Cukup banget — bot ini cuma butuh 1 request per minggu.

> Belum punya key? Bot tetap jalan pakai snapshot. Tapi tanggal snapshot-nya
> cuma cover minggu 23–29 Nov 2026. Setelah itu lo bakal dapat output kosong
> atau warning "snapshot tidak cover minggu ini". Jadi jangan ditunda.

**Cek berhasil:** lo punya string API key yang panjang. Simpan, jangan
di-share.

---

## STEP 2 — Bikin Webhook Discord

Webhook = URL rahasia yang bisa langsung kirim pesan ke channel, tanpa perlu
bot online. Paling simpel, dan nggak bisa dibaca orang lain.

1. Buka Discord → klik kanan channel tujuan (misal `#crypto-calendar`)
2. **Edit Channel** → **Integrations** → **Webhooks** → **New Webhook**
3. Kasih nama: `MAINFRAME Calendar`
4. (Opsional) ganti avatar pakai logo lo
5. Klik **Copy Webhook URL**

URL-nya bentuknya:
```
https://discord.com/api/webhooks/1234567890/AbCdEfGhIjKlMnOpQrStUvWxYz
```

> ⚠️ **URL ini password.** Siapa pun yang punya bisa kirim pesan ke channel lo.
> Jangan pernah di-commit ke GitHub, jangan kirim di chat, jangan screenshot.

**Cek berhasil:** coba tes kirim manual dari terminal:

```bash
curl -X POST "URL_WEBHOOK_LO" \
  -H "Content-Type: application/json" \
  -d '{"content":"tes koneksi MAINFRAME"}'
```

Kalau pesan "tes koneksi MAINFRAME" muncul di channel → **berhasil**.

> **Alternatif (kalau lo mau pakai bot, bukan webhook):** bikin bot di
> https://discord.com/developers/applications → Bot → copy token → invite ke
> server dengan permission `Send Messages` + `Attach Files` → ambil Channel ID
> (aktifkan Developer Mode, klik kanan channel → Copy ID). Lalu set
> `DISCORD_BOT_TOKEN` + `DISCORD_CHANNEL_ID`. Webhook lebih gampang, jadi gua
> saranin mulai dari webhook dulu.

---

## STEP 3 — Clone repo di server

SSH ke server lo, lalu:

```bash
# 1. Ambil kode (branch main, sudah termasuk project ini)
git clone https://github.com/authorizedonly/CC.git
cd CC

# 2. Install dependency (cuma Pillow)
python3 -m pip install -r requirements.txt

# 3. Cek instalasi
python3 -m pytest tests -q
```

**Harus keluar:** `72 passed`

Kalau gagal di step ini, biasanya karena:
- `python3` belum ada → `sudo apt install python3 python3-pip`
- pip pakai `--break-system-packages` kalau diblokir (Debian/Ubuntu baru):
  `python3 -m pip install --break-system-packages -r requirements.txt`

---

## STEP 4 — Simpan secret di file `.env`

Jangan taruh token di dalam kode atau di `config.json`. Bikin file terpisah:

```bash
cd ~/CC
nano .env
```

Isi (ganti dengan punya lo):

```bash
# --- Discord ---
MAINFRAME_DISCORD_WEBHOOK=https://discord.com/api/webhooks/1234567890/AbCd...

# --- Data (opsional, sangat disarankan) ---
FINNHUB_API_KEY=d1abc2def3...
```

Simpan (Ctrl+O, Enter, Ctrl+X). Lalu kunci permission-nya:

```bash
chmod 600 .env
```

Pastikan **tidak** ke-commit. Cek:

```bash
git status --short
```

File `.env` **tidak boleh muncul** di situ (`.gitignore` sudah menanganinya,
tapi tetap cek).

**Cek berhasil:**

```bash
set -a; source .env; set +a
echo "webhook: ${MAINFRAME_DISCORD_WEBHOOK:0:40}..."
echo "finnhub: ${FINNHUB_API_KEY:0:8}..."
```

Dua-duanya harus keluar isinya (bukan kosong).

---

## STEP 5 — Tes end-to-end (belum kirim ke Discord)

```bash
set -a; source .env; set +a

# 1. Cek konfigurasi kebaca
python3 run_calendar.py --status
```

Yang gua cari di output: `"webhook_configured": true` dan
`"finnhub_key_configured": true`.

```bash
# 2. Generate minggu depan tanpa kirim apa pun
python3 run_calendar.py --week next --refresh-data
```

**Cek berhasil:** keluar blok `COMPLETION SUMMARY`, dan baris:

```
Discord publishing  : disabled (local only)
```

Plus file PNG baru di `outputs/calendar_png/`. Buka gambarnya, pastiin tanggal
dan hari-nya benar:

```bash
ls -la outputs/calendar_png/
```

```bash
# 3. BARU kirim ke Discord (tes sekali)
python3 run_calendar.py --week next --refresh-data --publish
```

**Cek berhasil:** di channel lo muncul **4 pesan berurutan**:
1. Gambar kalender
2. `MAINFRAME | WEEKLY SCHEDULE (WIB)`
3. `MAINFRAME | FUNDAMENTAL ANALYSIS`
4. `MAINFRAME | WEEKLY OUTLOOK`

Dan di terminal: `Discord publishing : published`.

> Ada satu hal yang harus lo ubah dulu: `config/config.json` masih
> `"auto_post": false`. Tanpa ini, `--publish` bakal **ditolak** (by design —
> biar nggak ada pengiriman nggak sengaja). Ubah jadi `true`:
>
> ```bash
> sed -i 's/"auto_post": false/"auto_post": true/' config/config.json
> ```
>
> Ini sengaja nggak gua set default `true`. Lo yang harus mutusin sadar-sadar.

---

## STEP 6 — Jadwalin mingguan (cron)

Di sinilah "terkirim setiap minggu sekali" terjadi.

**Kapan jalannya?** Gua saranin **Minggu pagi WIB**, generate untuk minggu
yang mulai besoknya (Senin). Jadi member lo buka Discord hari Minggu, udah ada
kalender minggu depan.

WIB = UTC+7. Jadi **Minggu 09:00 WIB = Minggu 02:00 UTC**.

```bash
crontab -e
```

Tambahin satu baris ini (ganti `/home/USERNAME/CC` sesuai path lo):

```cron
# MAINFRAME Crypto Calendar — tiap Minggu 09:00 WIB (02:00 UTC)
0 2 * * 0 cd /home/USERNAME/CC && set -a && . ./.env && set +a && /usr/bin/python3 run_calendar.py --week next --refresh-data --publish >> logs/cron.log 2>&1
```

Simpan. Cek udah masuk:

```bash
crontab -l
```

**Cek berhasil (jangan nunggu seminggu):** tes pakai jadwal semenit ke depan.

```bash
# Tambah sementara baris tes: jalan tiap menit
crontab -e
# tambahkan:
* * * * * cd /home/USERNAME/CC && set -a && . ./.env && set +a && /usr/bin/python3 run_calendar.py --week next --refresh-data --publish >> logs/cron.log 2>&1
```

Tunggu 1–2 menit, lalu:

```bash
tail -30 logs/cron.log
```

Kalau keluar blok `COMPLETION SUMMARY` → **cron jalan.** **Hapus baris tes
itu**, sisakan baris jadwal Minggu yang asli. Kalau nggak dihapus, bot lo
spam tiap menit.

> **Catatan timezone server.** Cron pakai timezone server, bukan WIB. Kalau
> server lo UTC (default hampir semua VPS), `0 2 * * 0` = 09:00 WIB → betul.
> Cek dengan `timedatectl` atau `date`. Kalau servernya WIB, ganti jadi
> `0 9 * * 0`.

---

## STEP 5B — Alternatif: GitHub Actions (kalau nggak mau bayar VPS)

Gratis, tapi ada **satu keterbatasan penting**: repo lo harus **public**,
karena private repo butuh bayar untuk jadwal yang reliable (dan jatah free
minutes bisa habis). Kalau repo public, kode lo kebaca semua orang — untuk
project ini nggak masalah karena **token nggak ada di kode**, tapi tetap
keputusan lo.

Bikin `.github/workflows/weekly.yml`:

```yaml
name: MAINFRAME Weekly Calendar
on:
  schedule:
    - cron: "0 2 * * 0"   # Minggu 02:00 UTC = 09:00 WIB
  workflow_dispatch:       # biar bisa trigger manual

jobs:
  publish:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.11"
      - run: pip install -r requirements.txt
      - run: python -m pytest tests -q
      - name: Generate & publish
        env:
          MAINFRAME_DISCORD_WEBHOOK: ${{ secrets.MAINFRAME_DISCORD_WEBHOOK }}
          FINNHUB_API_KEY: ${{ secrets.FINNHUB_API_KEY }}
        run: |
          sed -i 's/"auto_post": false/"auto_post": true/' config/config.json
          python run_calendar.py --week next --refresh-data --publish
```

Lalu tambahkan secrets di GitHub:
**Settings → Secrets and variables → Actions → New repository secret**

- `MAINFRAME_DISCORD_WEBHOOK`
- `FINNHUB_API_KEY`

**Catatan jujur**: cron GitHub Actions suka telat 5–30 menit dan kadang
di-skip kalau server mereka sibuk. Untuk laporan mingguan ini biasanya nggak
masalah. Kalau lo mau tepat jam, pakai VPS.

---

## STEP 7 — Rutin mingguan lo (5 menit)

Setelah setup, tiap minggu lo cuma perlu:

1. **Buka Discord** — cek 4 pesan itu masuk
2. **Buka PNG-nya** — pastiin tanggal, hari, dan W26/W47-nya benar
3. **Baca bagian "Events missing Est."** di `logs/cron.log` — kalau angkanya
   besar (misal 8 dari 10), artinya banyak event tanpa consensus minggu itu.
   Normal, tapi bagus lo tau.
4. **Spot-check 1–2 event** ke sumbernya kalau ada yang aneh

Yang perlu lo **waspadai**:

| Tanda | Artinya | Yang harus lo lakuin |
|---|---|---|
| `+N more in text schedule` banyak | Event minggu itu padat | Normal, detail ada di pesan schedule |
| `Est N/A` di hampir semua kartu | Consensus belum publish | Cek apakah Finnhub key masih aktif |
| `snapshot ... does not cover` | Data basi, key bermasalah | Cek `python3 run_calendar.py --status` |
| `Discord publishing : failed` | Webhook dicabut/expired | Bikin webhook baru, update `.env` |
| Persentase unlock >100% | Denominator provider beda | Bukan bug — baca `discrepancy` di manifest |

---

## Yang WAJIB lo tau (jangan sampai kaget)

**1. Analisisnya mesin aturan, bukan AI.**
Setiap kalimat diturunkan dari angka event itu sendiri. Konsekuensinya: dia
konsisten dan nggak bisa ngarang, tapi dia **nggak bisa baca narasi pasar**.
Dia kasih lo "kanal transmisi + skenario", bukan "menurut gua BTC bakal naik".
Ini sengaja — lo minta jangan ada prediksi harga, dan mesin nggak bisa
ngarang angka.

**2. Forecast yang nggak ada dibiarin kosong.**
Minggu ini 8 dari 10 event nggak punya consensus. Gua tulis `Est N/A`, bukan
tebakan. Kalau lo mau lebih penuh, upgrade provider — Finnhub paid atau
Trading Economics. Jalur kodenya udah ada di `src/providers.py`.

**3. Persentase unlock selalu nempel denominatornya.**
Monad 144.65% itu beneran (DefiLlama). Provider lain bilang 32.8% karena
float-nya beda. Kalau ada persentase >100%, itu bukan error — itu sinyal
providernya beda-beda dan lo harus baca field `discrepancy` di manifest.

**4. Nggak ada history.**
Tiap run independen. Nggak ada arsip atau perbandingan minggu-ke-minggu. Kalau
lo mau, itu tambahan yang gampang — simpen aja output-nya ke folder per
minggu.

**5. Jangan ubah `auto_post` jadi `true` sebelum lo tes `--publish` manual.**
By design. Biar nggak ada kejadian kirim ke channel salah tanpa lo sadar.

---

## Ringkasan checklist

```
[ ] 1. API key Finnhub (gratis) — finnhub.io/register
[ ] 2. Webhook Discord — Edit Channel > Integrations > Webhooks
[ ] 3. git clone + pip install -r requirements.txt + pytest (72 passed)
[ ] 4. Bikin .env + chmod 600 — isi webhook & finnhub key
[ ] 5. run_calendar.py --status  -> webhook_configured: true
[ ] 5. run_calendar.py --week next --refresh-data   -> PNG muncul
[ ] 5. sed -i 's/"auto_post": false/"auto_post": true/' config/config.json
[ ] 5. run_calendar.py --week next --refresh-data --publish  -> 4 pesan masuk
[ ] 6. crontab -e -> "0 2 * * 0 ..." -> tes baris per-menit -> hapus baris tes
[ ] 7. Tunggu Minggu pagi, cek 4 pesan masuk otomatis
```

Kalau ada step yang nyangkut, kirim aja output errornya ke gua — gua bantu
baca.
