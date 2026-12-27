# Changelog

Semua perubahan penting pada proyek iSilo Parity Reader dicatat di sini.
Format mengikuti [Keep a Changelog](https://keepachangelog.com/) dan versi
mengikuti [Semantic Versioning](https://semver.org/).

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
