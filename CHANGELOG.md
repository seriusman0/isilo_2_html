# Changelog

Semua perubahan penting pada proyek iSilo Parity Reader dicatat di sini.
Format mengikuti [Keep a Changelog](https://keepachangelog.com/) dan versi
mengikuti [Semantic Versioning](https://semver.org/).

## [3.0.0] - 2026-12-29

### Added
- Aplikasi web Node.js (`server/`) dengan sistem login berbasis sesi
  server-side (SQLite) dan CMS terlindungi.
- CMS: dashboard, manajemen pengguna (tambah, ubah, reset password,
  aktif/nonaktif, hapus, peran admin/anggota), manajemen halaman (ubah judul,
  grup, sembunyikan halaman, reset ke default), audit log, dan pengaturan akun
  sendiri (profil + ganti password).
- Halaman login dan seluruh tampilan CMS server-rendered (EJS) dengan aset
  `public/cms.css` dan `public/cms.js`.
- Test otomatis (`npm test`, 16 test) mencakup proteksi default-deny, CSRF,
  session fixation, rate limit/lockout, CRUD pengguna, hak akses, halaman
  tersembunyi, dan audit log.
- Konfigurasi `.env.example` dan dukungan memuat file `.env`.
- Seed akun admin awal `seriusman0@gmail.com` saat database masih kosong.

### Security
- Semua konten `output/` dan seluruh route CMS hanya dapat diakses setelah
  login; allowlist publik hanya `/login`, `/favicon.ico`, dan `/healthz`.
- Password di-hash dengan `scrypt` (N=32768, r=8, p=1, salt acak per user).
- Proteksi CSRF token per sesi, cookie `HttpOnly` + `SameSite=Lax` (+ `Secure`
  di production), regenerasi sesi saat login/ganti password, pencabutan sesi
  saat user dinonaktifkan/dihapus/direset password.
- Rate limit login per IP, kunci akun sementara setelah percobaan gagal,
  pesan error generik untuk mencegah enumerasi akun.
- Helmet (CSP ketat, HSTS di production, nosniff, frame-ancestors self),
  batas ukuran body, validasi input dengan `zod`, query SQLite terparameter.
- Proteksi akun admin terakhir dan larangan menonaktifkan/menghapus/menurunkan
  peran akun sendiri.

## [2.1.0] - 2026-12-25

### Changed
- Renderer tidak lagi membuat satu `index.html` raksasa. Output sekarang
  berupa `viewer.html`, `nav_index.json`, dan `pages/page-0001.html` s.d.
  `pages/page-1137.html` (plus `pages/page-0000.html` untuk target unresolved).
- `viewer.html` memuat hanya halaman aktif: `fetch()` fragmen saat http/https
  dengan fallback `iframe`, dan langsung `iframe` saat `file://` dengan
  fallback nav tertanam.
- `verify_parity.py` memeriksa paritas per file halaman, duplikasi id global,
  broken `#href` lintas halaman, dan konsistensi `nav_index.json`.
- CSS dan skrip viewer dipisahkan ke `styles/` dan `scripts/`.

### Added
- `scripts/viewer.js` dan `scripts/page-runtime.js`.
- Deep-link viewer `#page-XXXX` / `#page-XXXX-<anchor>`.
- Dukungan buka halaman mandiri langsung dari `pages/`.
- `pipeline/screen_links_sequential.py` untuk screening kandidat tautan per
  halaman (urut page 1–1137, resume via `screen_state.json`, hasil di
  `screen_links/`).
- Audit `plain_text` dan `unresolved` (termasuk Page 1 dan superscript):
  `links_detected=195802`, `links_resolved=195549`, `unresolved_links=253`,
  `duplicate_anchor_ids=0`.

### Removed
- `output/index.html` monolitik (dihapus otomatis saat render).

## [2.0.0] - 2026-12-25

### Added
- Corpus terkunci schema v2 (`corpus_locked.json`) dari 1.137 halaman terstruktur.
- Renderer parity `pipeline/render_isilo_html.py` dengan sidebar collapsible,
  kanvas baca putih polos, aturan ketat `sup.ref`, `a.isilo-link`, warna run,
  dan komposisi aset Page 1.
- Stylesheet `styles/isilo-parity.css`.
- Verifier `pipeline/verify_parity.py` untuk paritas link/superscript,
  duplikasi `id`, dan broken `#href`.
- Render penuh halaman 0001–1137 di `output/`.

### Changed
- Semua skrip pipeline dipindahkan ke `pipeline/` dan path default diarahkan
  ke root proyek.
- Struktur proyek dirapikan; hanya versi terbaru yang disimpan.
- Checkpoint tetap kompatibel dengan `research_all_pages.py` dan namespace
  `structured`.

### Removed
- Output dan builder HTML lama: `html/`, `index.html` root, `render_isilo.html`,
  `build_html.py`, `build_index.py`, `audit_pdb_html.py`, `broken_links.json`.
- Artefak v1 yang sudah digantikan: `probe_pages.py`, `resolve_links.py`,
  `link_targets.json`, `audit_extraction.json`.
- Duplikat teks mentah: `_all.txt`, `RHv2019-FV-Seriusman.txt`.
- Sisa lokal: `__pycache__/`, `iSilo.lnk`.

## [1.0.0] - 2026-12-24

### Added
- Ekstraksi awal iSilo, corpus schema v1, dan HTML pembaca lama.
- Status: digantikan oleh 2.0.0 dan sudah dihapus dari proyek.
