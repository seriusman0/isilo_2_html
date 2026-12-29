# iSilo Reader + CMS — v3.0.0

Proyek ini terdiri dari dua bagian:

1. **Aplikasi web aman (v3.0.0)** — server Node.js dengan login, CMS, dan
   reader yang seluruh kontennya hanya bisa diakses setelah login.
2. **Pipeline reader statis (v2.1.0)** — mengubah sumber iSilo
   (`RHv2019-FV-Seriusman.pdb`) menjadi corpus JSON schema v2 yang terkunci,
   lalu merender pembaca HTML terhalaman di `output/` (1.137 halaman).

## Aplikasi Login & CMS (v3.0.0)

### Fitur utama

- **Login wajib (default-deny)**: semua konten reader (`/reader/`), berkas
  halaman, `nav_index.json`, aset, dan seluruh route CMS tertutup tanpa sesi
  login. Allowlist publik hanya `/login`, `/favicon.ico`, dan `/healthz`.
- **CMS** di `/cms`:
  - Dashboard statistik dan aktivitas terbaru.
  - **Pengguna**: tambah pengguna (langsung bisa login & membaca), ubah data,
    reset password, aktif/nonaktifkan, hapus, atur peran `admin`/`member`.
    Pengguna baru dapat diwajibkan mengganti password saat login pertama.
  - **Halaman**: cari 1.137 halaman, ubah judul/grup yang tampil di sidebar
    reader, sembunyikan halaman dari anggota, atau reset ke default.
  - **Audit Log**: mencatat login sukses/gagal, logout, perubahan pengguna,
    perubahan halaman, dan perubahan password.
  - **Akun Saya**: ubah profil dan ganti password sendiri.
- **Akun admin awal**: `seriusman0@gmail.com` dengan password `S3r?usman`.
  Akun di-seed otomatis hanya saat database masih kosong. Disarankan mengganti
  password setelah login pertama melalui menu **Akun Saya → Ubah Password**.

### Menjalankan

Prasyarat: **Node.js >= 22.5** (memakai `node:sqlite` bawaan, tanpa dependensi
native) dan npm.

```powershell
npm install
npm start
```

Buka `http://localhost:3000` — Anda akan diarahkan ke halaman login. Database
SQLite tersimpan di `data/app.db` (tidak masuk git). Untuk mode pengembangan:
`npm run dev`. Untuk menjalankan test: `npm test`.

### Konfigurasi environment

Salin `.env.example` menjadi `.env` (dimuat otomatis) atau set variabel
lingkungan di server:

| Variabel | Default | Keterangan |
| --- | --- | --- |
| `NODE_ENV` | `development` | Set `production` saat deploy |
| `HOST` / `PORT` | `0.0.0.0` / `3000` | Alamat bind server |
| `DATA_DIR` | `./data` | Lokasi database & secret sesi |
| `OUTPUT_DIR` | `./output` | Lokasi berkas reader statis |
| `SESSION_SECRET` | dibuat otomatis di `data/.session-secret` | **Wajib di production**, minimal 32 karakter acak |
| `TRUST_PROXY` | `false` | Set `1` di belakang reverse proxy HTTPS |
| `COOKIE_SECURE` | `true` saat production | Override flag `Secure` cookie sesi |
| `ADMIN_EMAIL` / `ADMIN_PASSWORD` / `ADMIN_NAME` | akun admin di atas | Hanya dipakai saat seed database kosong |

Contoh membuat secret:

```powershell
node -e "console.log(require('crypto').randomBytes(48).toString('base64'))"
```

### Deploy & keamanan

- Jalankan sebagai proses Node.js di VPS/container di belakang reverse proxy
  HTTPS (Nginx/Caddy/Cloudflare), lalu set `NODE_ENV=production`,
  `SESSION_SECRET`, dan `TRUST_PROXY=1`.
- **Jangan** men-publish folder `output/` atau repo ini melalui GitHub Pages /
  hosting statis: file statis dapat diakses langsung tanpa melewati login.
  Satu-satunya jalur akses publik adalah server Node.js ini.
- Praktik keamanan yang diterapkan: hash password `scrypt` dengan salt acak,
  sesi server-side di SQLite + cookie `HttpOnly`/`SameSite=Lax`/`Secure`,
  regenerasi sesi saat login/ganti password, pencabutan sesi saat user
  dinonaktifkan/dihapus/reset password, token CSRF per sesi, rate limit login
  per IP + kunci akun sementara, pesan login generik, Helmet + CSP ketat,
  validasi input `zod`, query berparameter, serta proteksi admin terakhir dan
  akun sendiri.
- Backup rutin cukup menyalin `data/app.db` (mode WAL: `app.db-wal`/`app.db-shm`
  ikut bila ada, atau hentikan server dulu).

### Struktur aplikasi web

```text
server/
├── index.js                 # entry point server
├── app.js                   # konfigurasi Express, helmet, session, route
├── config.js                # env & default
├── db.js                    # skema SQLite + seed admin
├── session-store.js         # session store SQLite
├── pages.js                 # katalog halaman + override CMS
├── validation.js            # validasi zod
├── utils.js                 # audit, CSRF-safe compare, helper
├── security/passwords.js    # scrypt + kebijakan password
├── middleware/              # auth guard & CSRF
└── routes/                  # auth, reader, cms, account
views/                       # template EJS (login, CMS, pesan error)
public/                      # cms.css & cms.js
tests/app.test.js            # test otomatis (node:test + supertest)
```

## Status reader statis (v2.1.0)

- Reader: **2.1.0** (`release_manifest.json`), aplikasi web & CMS: **3.0.0**
  (`VERSION`, `CHANGELOG.md`)
- Corpus: schema **v2**, **1.137** halaman, **820.348** run, **195.802** link,
  **39.181** superscript, **59.226** anchor
- Unresolved: **253** (detail di `unresolved_links.json`)
- Output final: `output/viewer.html` + `output/nav_index.json` +
  `output/pages/page-0001.html` s.d. `page-1137.html`
- Verifikasi final: `missing_links=0`, `missing_sup=0`, `duplicate_ids=0`,
  `broken_href=0`

## Struktur proyek

```text
isilo/
├── server/                      # backend login + CMS (v3.0.0)
├── views/                       # template EJS CMS & login
├── public/                      # aset statis CMS (cms.css, cms.js)
├── tests/                       # test otomatis aplikasi web
├── package.json                 # dependensi & skrip npm
├── data/                        # database runtime (gitignored)
├── pipeline/                    # skrip pipeline (dijalankan dari root proyek)
│   ├── extract_isilo.py         # PDB -> metadata JSON + _pages.jsonl (butuh iSilo GUI)
│   ├── research_all_pages.py    # _pages.jsonl + manifest.jsonl -> pages_raw/
│   ├── extract_structured.py    # pages_raw/ -> pages_structured/ + assets/
│   ├── resolve_corpus.py        # pages_structured/ -> corpus_locked.json + unresolved_links.json
│   ├── screen_links_sequential.py # screening kandidat tautan per halaman + resume
│   ├── render_isilo_html.py     # corpus_locked.json -> output/ terhalaman
│   └── verify_parity.py         # verifikasi corpus vs output/pages/*.html
├── scripts/                     # sumber JS viewer (disalin ke output/scripts/)
│   ├── viewer.js
│   └── page-runtime.js
├── styles/isilo-parity.css      # sumber CSS pembaca
├── assets/                      # sumber aset Page 1 (4 PNG)
├── output/                      # HASIL FINAL mandiri
│   ├── viewer.html              # shell viewer: sidebar + halaman aktif saja
│   ├── nav_index.json           # indeks sidebar ringan (~143 KB)
│   ├── pages/
│   │   ├── page-0001.html
│   │   ├── ...
│   │   ├── page-1137.html
│   │   └── page-0000.html       # stub target unresolved (hanya bila diperlukan)
│   ├── scripts/
│   │   ├── viewer.js
│   │   └── page-runtime.js
│   ├── styles/isilo-parity.css
│   └── assets/                  # 4 PNG Page 1
├── pages_raw/                   # 1.137 JSON halaman mentah terstruktur
├── pages_structured/            # 1.137 JSON halaman terstruktur (input resolver)
├── _pages.jsonl                 # cache teks halaman (input research_all_pages)
├── manifest.jsonl               # manifest link terkunci (input research_all_pages)
├── RHv2019-FV-Seriusman.pdb     # sumber asli
├── RHv2019-FV-Seriusman.json    # metadata sumber (input extract_structured/resolve_corpus)
├── checkpoint.json              # resume state pages_raw + structured
├── screen_state.json            # resume state screening tautan (1.137/1.137)
├── screen_links/                # hasil screening per halaman (page_XXXX.json)
├── corpus_locked.json           # corpus final schema v2
├── unresolved_links.json        # daftar unresolved final
├── VERSION
├── CHANGELOG.md
├── release_manifest.json        # manifest rilis + SHA-256 artefak utama
└── README.md
```

## Alur pipeline

Jalankan dari root proyek (`C:\Users\Administrator\Desktop\isilo`):

```powershell
# 0. (Opsional) ekstraksi sumber dari iSilo — butuh GUI iSilo + pywinauto/Pillow
python pipeline\extract_isilo.py

# 1. (Opsional) bangun ulang pages_raw — butuh _pages.jsonl + manifest.jsonl
python pipeline\research_all_pages.py

# 2. Ekstraksi terstruktur — butuh akses screenshot/GUI untuk aset & warna
python pipeline\extract_structured.py

# 3. Resolver deterministik corpus schema v2
python pipeline\resolve_corpus.py

# 4. Render HTML terhalaman (atau --start 1 --end 20 untuk batch)
python pipeline\render_isilo_html.py --start 1 --end 1137 --out-dir output

# 5. Verifikasi paritas
python pipeline\verify_parity.py

# 6. (Opsional) screening kandidat tautan per halaman, resume via screen_state.json
python pipeline\screen_links_sequential.py --limit 3
```

## Cara kerja viewer terhalaman

- `viewer.html` hanya memuat **satu halaman aktif**:
  - saat dibuka lewat `http://` / `https://`: `fetch()` fragmen `<article>`
    dari `pages/page-XXXX.html`; bila gagal, otomatis fallback ke `<iframe>`;
  - saat dibuka lewat `file://`: langsung memakai `<iframe>` (aman dari CORS
    file lokal);
  - `nav_index.json` di-fetch saat http/https; saat `file://` viewer memakai
    salinan JSON ringan yang tertanam di `viewer.html` sebagai fallback lokal.
- Deep-link viewer: `viewer.html#page-0002` atau
  `viewer.html#page-0002-pasal-1`.
- Tautan di dalam halaman tetap memakai `href="#anchor"`. Runtime
  `page-runtime.js` meneruskan tautan lintas-halaman ke viewer (atau pindah
  langsung ke `pages/page-XXXX.html#anchor` bila halaman dibuka mandiri).
- Setiap `pages/page-XXXX.html` juga dapat dibuka langsung tanpa viewer.
- Target di luar batch / unresolved mendapat halaman stub tipis (mis.
  `pages/page-0000.html`) agar semua `href` valid.

Catatan:

- `research_all_pages.py` dan `extract_structured.py` memakai `checkpoint.json`
  dengan namespace terpisah (`pages` dan `structured`); keduanya tidak saling
  menimpa.
- `_pages.jsonl` dan `manifest.jsonl` adalah input hulu yang dikunci; path-nya
  tercatat di `checkpoint.json`, jadi jangan dipindahkan bila ingin
  `research_all_pages.py` tetap valid.
- `render_isilo_html.py` menyalin `styles/isilo-parity.css`, `scripts/*.js`,
  dan aset dari `assets/` ke `output/` sehingga `output/` dapat dibuka langsung.
- Renderer menghapus `output/index.html` lama dan file halaman usang di
  `output/pages/` agar isi folder selalu sesuai batch terakhir.
- `verify_parity.py` menulis `patch_queue.json` hanya bila ada error; bila
  semua nol, file antrean lama dihapus.
- `screen_links_sequential.py` menulis `screen_state.json` secara atomik dan
  melewati halaman yang sudah ada di state; hasil per halaman ada di
  `screen_links/`.

## Manajemen versi

- `VERSION` berisi versi rilis saat ini (`2.1.0`).
- `CHANGELOG.md` mencatat riwayat perubahan.
- `release_manifest.json` menyimpan metadata rilis, ringkasan angka, dan
  SHA-256 artefak utama untuk verifikasi integritas.
- Hanya versi terbaru yang disimpan di proyek; artefak dan skrip v1 yang sudah
  digantikan telah dihapus.
