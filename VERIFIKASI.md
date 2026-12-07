# VERIFIKASI: agent-hub v0.1.0

Tanggal: Senin 2026-12-07. Build mengikuti SPIKE-RESULT.md
(GO CONDITIONAL, 14 binding conditions). Semua angka di bawah ini
dihitung ulang tangan dari output yang tersimpan.

## 1. Unit test

Perintah: `PYTHONPATH=src python3 -m unittest tests.test_agent_hub`

Hasil: **56 test, 56 lulus, 0 gagal** (0,2 detik). Fetch dimock;
fixture adalah respons asli yang ditangkap saat spike
(`tests/fixtures/`).

Yang diuji: envelope sukses/gagal dan exit code (0/64/65/2),
validasi slug, semua tier verdict dan batas harinya, contributors
403, pulls 404, license verbatim, split issue/PR, fork parent,
maksimal 4 panggilan API per check, parse trending dari fixture
(12 baris, 0 dibuang, baris pertama Niko1221/Strata 1170),
baris tidak valid dibuang, fallback search berlabel jujur,
ledger (cap, unknown, USD pada tarif yang dinyatakan, tanpa
secret), validasi adapter dan discovery (adapter rusak dilewati,
nama duplikat dilewati, dua adapter boleh sama-sama punya
`check`), adapter tidak bisa menentukan exit code, retry HTTP
(5xx di-retry, 404/403 tidak), cache ETag dengan 304, HEAD,
doctor/savings/llms lewat CLI, dan nol em dash / en dash di
semua dokumen.

## 2. Ronde live

Home yang dipakai: `AGENT_HUB_HOME=/tmp/ah-live`
(cache + ledger di sana, bukan di repo). Kuota GitHub tanpa auth
dipakai bersama dan berfluktuasi antar panggilan; total panggilan
API untuk semua ronde di bawah ini: 17.

### R1 - doctor (09:19 UTC)

Exit 0. Semua 5 cek lolos: Python 3.12.3, api.github.com
terjangkau (core quota remaining 49, search 10), github.com HEAD
200, adapter repo v0.1.0 2 perintah, home dir bisa ditulis.

### R2 - repo check Pandaeus54/zano-chain-health-monitor (09:19 UTC)

Exit 0, 4 panggilan API, 0 cache hit. Verdict ACTIVE
(last activity 0 day). Last commit
19897d4361eee2ca648f2da10aa3fc97c9bff73d, 2026-12-07T08:00:40Z,
pesan "README: drop stale (placeholder until published) line,
repo is live" - sama dengan commit README-fix yang diketahui.
Contributors 1, open PRs 0, open issues 0 (label "issues only
(open PRs subtracted)"). License NOASSERTION padahal repo punya
file LICENSE MIT - aturan verbatim bekerja, lengkap dengan
license_note. Kuota core_remaining 45 setelah 4 panggilan
(49 - 4 = 45, cocok).

### R3 - repo trending daily (09:19 UTC)

Exit 0, sumber trending-html, 12 baris, 0 dibuang. Baris pertama
Niko1221/Strata 1170 stars today, C++, deskripsi bersih dari
noise Sponsor. Angka sama dengan fixture spike yang diambil
sekitar 15 menit sebelumnya - halaman yang sama, data yang sama.

### R4 - repo check yang sama, kedua kali (09:19 UTC)

Exit 0, verdict tetap ACTIVE. Keempat panggilan kembali 304 dan
dilayani dari cache (cache_hits 4, log verbose mencatat keempat
cache hit). Kuota core_remaining 48 - naik dari 45, bukti
tambahan bahwa angka kuota berfluktuasi karena bucket bersama
(bukan karena 304 menghemat kuota; klaim itu memang tidak pernah
dibuat di dokumen ini).

### R5 - repo check torvalds/linux (09:22 UTC)

Exit 0, 4 panggilan API. Stars 257.617, forks 67.176 (spike
mencatat 257.616 / 67.173 sekitar 15 menit sebelumnya - naik
1 star dan 3 fork, wajar). Last commit 2026-12-06T22:33:56Z,
sama persis dengan spike. Contributors "unavailable"
(403 list too large), open PRs "not available" (404, repo tidak
memakai GitHub PR), open issues 3 dengan label "issues+PRs
combined (PR count unknown)". Verdict ACTIVE. License
NOASSERTION, bahkan untuk torvalds/linux. Kuota core_remaining
50 setelah ronde ini.

### R6 - repo check nope/nope123 (09:22 UTC)

Exit 65. Envelope gagal dengan code repo_not_found, pesan dan
saran yang jelas, dan satu baris yang sama di stderr.

### R7 - repo check not-a-slug (09:22 UTC)

Exit 65, code invalid_slug. Tidak ada panggilan jaringan:
validasi slug terjadi sebelum fetch.

### R8 - repo check httpie/cli (09:22 UTC)

Exit 0, 4 panggilan API. Verdict ABANDONED, last activity 719
day(s) ago, last commit 2024-12-17T17:30:35Z. Hitung ulang:
17 Des 2024 ke 7 Des 2026 adalah 720 hari kalender, dikurangi
sekitar 8 jam (commit 17:30, sekarang 09:22) menjadi 719 hari
penuh - cocok.

### R9 - repo trending weekly python (09:22 UTC)

Exit 0, sumber trending-html, 18 baris, 0 dibuang. Baris
pertama p-e-w/heretic 2057 stars, Python.

### R10 - savings (09:22 UTC)

Exit 0. Ledger 6 entri: 2 counted, 4 unknown. Token dihemat
297.126, USD 0,8914 pada tarif $3,00 per 1 juta token.
Hitung ulang: 140.077 (trending daily) + 157.049 (trending
weekly python) = 297.126, cocok. USD: 297.126 / 1.000.000 x 3
= 0,891378, dibulatkan 0,8914, cocok.

Per entri trending, hitung ulang: daily, counterfactual
141.007 token (halaman HTML 564.028 byte / 4 = 141.007,
cocok), output 930 token (envelope sekitar 3.720 byte / 4 =
930, cocok), hemat 141.007 - 930 = 140.077, cocok. Weekly
python: 158.621 - 1.572 = 157.049, cocok.

Satu catatan: ledger berisi 2 entri "unknown" untuk repo yang
sama (zano-chain-health-monitor, 09:19:31 dan 09:19:41).
Entri kedua tercatat SEBELUM perbaikan cap di ledger
(perubahan bagian 3, poin 3 di bawah); setelah perbaikan,
pemeriksaan tabel di ronde yang sama tidak menambah entri
baru - cap first-wins bekerja.

### R11 - table mode (09:22 UTC)

`repo check ... --table` mencetak tabel teks key/value
(verdict ACTIVE, cache_hits 4), bukan JSON. Exit 0.

## 3. Penyimpangan dari spike (dengan alasan)

1. **Batas hari verdict.** Spike menulis ACTIVE "kurang dari
   30 hari" dan QUIET "31-180 hari", sehingga hari ke-30 tidak
   terdefinisi. Build ini menetapkan usia <= 30 hari sebagai
   ACTIVE. Alasan: batas harus total; 30 hari masih "bulan
   berjalan", bukan jeda.
2. **`llms` mencetak teks polos, bukan envelope JSON.**
   Alasan: llms.txt adalah dokumen yang dibaca apa adanya atau
   di-redirect ke file (`agent-hub llms > llms.txt`); membungkus
   di JSON akan merusak kegunaan itu. Ini satu-satunya
   pengecualian yang didokumentasikan (README, SKILL.md,
   llms.txt).
3. **Cap ledger berlaku untuk semua entri per (perintah, key)
   per hari, bukan hanya yang counted.** Spike membatasi cap
   pada entri counted; tanpa perubahan ini, repo yang
   counterfactual-nya tidak bisa diukur akan mengisi ledger
   dengan satu baris "unknown" per check (terbukti di ronde
   live sebelum perbaikan). Aturan baru: satu entri per
   (perintah, key) per hari, yang pertama menang; cap 50
   counted per hari tetap berlaku.
4. **Klaim 304 tidak pernah dibuat.** Sesuai koreksi parent:
   dokumen tidak menulis bahwa conditional GET menghemat kuota.
   Yang ditulis: conditional request menghindari download ulang
   data yang tidak berubah; perilaku kuota GitHub tidak bisa
   dijamin dari environment ini. Ronde live R4 mendukung
   kehati-hatian ini (remaining naik 45 ke 48 antar panggilan).
5. **Unik nama perintah.** Spike bagian 5.2 menulis "nama
   perintah unik lintas adapter", tapi bagian 5.3 merancang
   `zano check` berdampingan dengan `repo check`. Build ini
   memakai penafsiran yang konsisten dengan 5.3: yang unik
   adalah path lengkap `<adapter> <perintah>` (dijamin oleh
   nama adapter yang unik); validasi skema tetap menolak
   perintah adapter yang membayangi perintah core (doctor,
   savings, llms). Ada test yang mengunci perilaku ini.
6. **Envelope `doctor` mencerminkan kesehatan.** `ok` pada
   envelope doctor sama dengan hasil semua cek (false bila ada
   cek gagal), dan exit code mengikuti (0/1). Alasan: untuk
   doctor, yang ditanyakan memang kesehatan environment, jadi
   `ok` harus berarti itu.

## 4. Hal yang belum diverifikasi live

- Fallback search API untuk trending belum terpicu secara live
  (feed HTML selalu berhasil di ronde live); jalurnya diuji
  dengan mock dan fixture search.json.
- Publikasi ke GitHub dan ke skills.sh belum dilakukan (di luar
  tugas build ini).
- Adapter masa depan (zano, makefun) hanya dirancang, belum
  dibangun.
