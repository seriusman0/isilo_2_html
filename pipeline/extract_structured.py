#!/usr/bin/env python3
"""Ekstrak halaman iSilo menjadi JSON terstruktur per halaman.

Sumber utama: pages_raw/page_XXXX.json (teks + tata letak logis + kandidat
tautan). Bila jendela iSilo tersedia, skrip juga mengambil screenshot pane
dokumen lewat pywinauto/UIA + ImageGrab untuk:
  - warna teks dan rect piksel baris yang terlihat,
  - mendeteksi banner/strip warna dan gambar,
  - mengekstrak aset gambar/banner ke folder assets/.

Hasil per halaman ditulis atomik ke pages_structured/page_XXXX.json.
Resume memakai checkpoint.json (namespace "structured"), sehingga checkpoint
pages_raw yang sudah ada tidak ditimpa.

Catatan penting:
- pages_raw tidak menyimpan font/warna piksel asli. Warna, bold, dan
  superscript adalah inferensi deterministik dari screenshot dan/atau peran
  blok. Setiap run tetap memiliki field yang diwajibkan.
- Screenshot hanya mencakup viewport yang terlihat. Aset di luar viewport
  memerlukan scroll atau ekstraksi record PDB native.
- Stdout hanya berisi ringkasan angka; tidak pernah mencetak isi dokumen.
"""
from __future__ import annotations

import argparse
import collections
import ctypes
import hashlib
import json
import os
import re
import sys
import time
import unicodedata
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_PAGES_DIR = BASE_DIR / "pages_raw"
DEFAULT_OUT_DIR = BASE_DIR / "pages_structured"
DEFAULT_ASSETS_DIR = BASE_DIR / "assets"
DEFAULT_CHECKPOINT = BASE_DIR / "checkpoint.json"
DEFAULT_METADATA = BASE_DIR / "RHv2019-FV-Seriusman.json"

SCHEMA_VERSION = 1
STRUCTURED_CHECKPOINT_VERSION = 1
PAGE_FILE_RE = re.compile(r"^page_(\d+)\.json$")
HEADING_PREFIX_RE = re.compile(
    r"^(?:PASAL|BAB|BERITA|BAGIAN|PRAKATA|DAFTAR\s+ISI|ISI\s+MENURUT|"
    r"KIDUNG|PELAJARAN|No\.\s*\d+)\b",
    re.IGNORECASE,
)
SUPERSCRIPT_LEAD_RE = re.compile(r"^(\s*)(\d{1,3})(?=\s)")
SUPERSCRIPT_UNICODE_RE = re.compile(r"[⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿⁱ]+")

BODY_COLOR = "#000000"
HEADING_COLOR = "#FF0000"
LINK_COLOR = "#2040A0"
BANNER_LIGHT_TEXT = "#FFFFFF"
BANNER_DARK_TEXT = "#FF0000"

# Perbaikan encoding umum (mojibake UTF-8 yang terbaca sebagai cp1252/latin-1).
MOJIBAKE_REPLACEMENTS = [
    ("â€“", "–"),
    ("â€”", "—"),
    ("â€œ", "“"),
    ("â€\x9d", "”"),
    ("â€\x9c", "“"),
    ("â€™", "’"),
    ("â€˜", "‘"),
    ("â€¦", "…"),
    ("â€¢", "•"),
    ("â„¢", "™"),
    ("Ã©", "é"),
    ("Ã¨", "è"),
    ("Ã¡", "á"),
    ("Ã­", "í"),
    ("Ã³", "ó"),
    ("Ãº", "ú"),
    ("Ã±", "ñ"),
    ("Ã¼", "ü"),
    ("Ã¶", "ö"),
    ("Ã¤", "ä"),
    ("Ã§", "ç"),
    ("Â ", " "),
    ("Â", ""),
]

# Pola rusak yang disebut pada audit; diterapkan case-insensitive.
TITLE_REPAIRS = [
    ("KELIARAN", "KELUARAN"),
    ("LI ANGAN", "ULANGAN"),
]


def page_filename(page_index: int) -> str:
    return f"page_{page_index:04d}.json"


def page_id_for(page_index: int) -> str:
    return f"page_{page_index:04d}"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(path.name + ".tmp")
    with open(temp_path, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(temp_path, path)


def atomic_write_json(path: Path, obj) -> None:
    data = (
        json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    ).encode("utf-8")
    atomic_write_bytes(path, data)


def normalize_space(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("\xa0", " ")).strip()


def clean_title(raw_title) -> str:
    if raw_title is None:
        return ""
    text = unicodedata.normalize("NFC", str(raw_title))
    for bad, good in MOJIBAKE_REPLACEMENTS:
        text = text.replace(bad, good)
    text = text.replace("\ufffd", "")
    text = "".join(
        ch for ch in text if ch in ("\n", "\t") or ord(ch) >= 32
    )
    for bad, good in TITLE_REPAIRS:
        text = re.sub(re.escape(bad), good, text, flags=re.IGNORECASE)
    return normalize_space(text)


def rgb_to_hex(color) -> str:
    r, g, b = [max(0, min(255, int(round(v)))) for v in color[:3]]
    return f"#{r:02X}{g:02X}{b:02X}"


def color_luminance(color) -> float:
    r, g, b = color[:3]
    return 0.299 * r + 0.587 * g + 0.114 * b


def discover_page_files(pages_dir: Path) -> list:
    entries = []
    for path in pages_dir.iterdir():
        if not path.is_file():
            continue
        match = PAGE_FILE_RE.match(path.name)
        if not match:
            continue
        entries.append((int(match.group(1)), path))
    entries.sort(key=lambda item: item[0])
    if not entries:
        raise FileNotFoundError(f"tidak ada page_*.json di {pages_dir}")
    numbers = [number for number, _ in entries]
    if len(set(numbers)) != len(numbers):
        raise ValueError("nomor halaman duplikat pada nama file pages_raw")
    expected = list(range(1, len(numbers) + 1))
    if numbers != expected:
        missing = sorted(set(range(1, max(numbers) + 1)) - set(numbers))
        raise ValueError(f"halaman tidak berurutan/lengkap; hilang: {missing[:20]}")
    return entries


def load_group_map(metadata_path: Path) -> dict:
    if not metadata_path.is_file():
        return {}
    try:
        with open(metadata_path, encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return {}
    result = {}
    for page in data.get("pages") or []:
        try:
            result[int(page["page"])] = page.get("group")
        except Exception:
            continue
    return result


def pages_fingerprint(pages_dir: Path, entries: list) -> dict:
    total_size = 0
    for _index, path in entries:
        try:
            total_size += path.stat().st_size
        except OSError:
            pass
    return {
        "pages_raw": str(pages_dir.resolve()),
        "page_count": len(entries),
        "total_size": total_size,
    }


def load_checkpoint(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def valid_structured_pages(
    checkpoint: dict,
    fingerprint: dict,
    total_pages: int,
    out_dir: Path,
) -> dict:
    state = checkpoint.get("structured")
    if not isinstance(state, dict):
        return {}
    if state.get("version") != STRUCTURED_CHECKPOINT_VERSION:
        return {}
    if state.get("source") != fingerprint:
        return {}
    if state.get("total_pages") != total_pages:
        return {}
    pages = state.get("pages")
    if not isinstance(pages, dict):
        return {}

    valid = {}
    for key, entry in pages.items():
        if not isinstance(key, str) or not isinstance(entry, dict):
            continue
        try:
            page_index = int(key)
        except (TypeError, ValueError):
            continue
        if str(page_index) != key or not 1 <= page_index <= total_pages:
            continue
        filename = entry.get("file")
        if filename != page_filename(page_index):
            continue
        path = out_dir / filename
        if not path.is_file():
            continue
        try:
            if path.stat().st_size != entry.get("size"):
                continue
            digest = sha256_file(path)
        except OSError:
            continue
        if digest != entry.get("sha256"):
            continue
        valid[page_index] = {
            "file": filename,
            "size": entry["size"],
            "sha256": digest,
            "stats": entry.get("stats"),
        }
    return valid


def write_structured_checkpoint(
    checkpoint_path: Path,
    checkpoint: dict,
    fingerprint: dict,
    total_pages: int,
    completed: dict,
) -> None:
    state = {
        "version": STRUCTURED_CHECKPOINT_VERSION,
        "source": fingerprint,
        "total_pages": total_pages,
        "done": len(completed),
        "pages": {
            str(index): completed[index] for index in sorted(completed)
        },
    }
    checkpoint["structured"] = state
    data = (
        json.dumps(checkpoint, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        + "\n"
    ).encode("utf-8")
    atomic_write_bytes(checkpoint_path, data)


# ---------------------------------------------------------------------------
# GUI capture (opsional; fallback ke tata letak logis bila tidak tersedia)
# ---------------------------------------------------------------------------


class IsiloGUI:
    def __init__(self):
        import win32gui
        from pywinauto import Application

        self.win32gui = win32gui
        matches = []

        def callback(hwnd, _extra):
            if win32gui.IsWindowVisible(hwnd):
                title = win32gui.GetWindowText(hwnd)
                if "iSilo" in title and "RHv2019" in title:
                    matches.append(hwnd)

        win32gui.EnumWindows(callback, None)
        if not matches:
            raise RuntimeError("jendela iSilo RHv2019 tidak ditemukan")
        self.hwnd = matches[0]
        self.uia_app = Application(backend="uia").connect(handle=self.hwnd)
        self.wu = self.uia_app.window(handle=self.hwnd)
        self.w32_app = Application(backend="win32").connect(handle=self.hwnd)
        self.ww = self.w32_app.window(handle=self.hwnd)
        self.user32 = ctypes.windll.user32
        self.pane_rect = self._find_pane_rect()

    def _find_pane_rect(self):
        try:
            for element in self.wu.descendants(control_type="Pane"):
                try:
                    class_name = element.element_info.class_name or ""
                    if "AfxFrameOrView" in class_name:
                        rect = element.element_info.rectangle
                        return (rect.left, rect.top, rect.right, rect.bottom)
                except Exception:
                    continue
        except Exception:
            pass
        left, top, right, bottom = self.win32gui.GetWindowRect(self.hwnd)
        return (left + 8, top + 79, right - 8, bottom - 27)

    def page_info(self):
        try:
            for button in self.wu.descendants(control_type="Button"):
                try:
                    text = button.window_text()
                except Exception:
                    continue
                match = re.search(r"Page\s+(\d+)\s+of\s+(\d+)", text)
                if match:
                    return int(match.group(1)), int(match.group(2))
        except Exception:
            pass
        return None, None

    def _send_nav(self, forward: bool):
        self.user32.SetForegroundWindow(self.hwnd)
        time.sleep(0.03)
        vk = 0x22 if forward else 0x21
        self.user32.keybd_event(0x11, 0, 0, 0)
        time.sleep(0.01)
        self.user32.keybd_event(vk, 0, 0, 0)
        time.sleep(0.02)
        self.user32.keybd_event(vk, 0, 2, 0)
        time.sleep(0.01)
        self.user32.keybd_event(0x11, 0, 2, 0)

    def goto(self, target: int):
        current, total = self.page_info()
        if current is None:
            raise RuntimeError("tidak dapat membaca nomor halaman iSilo")
        if target < 1 or target > total:
            raise ValueError(f"halaman target di luar 1..{total}: {target}")
        if current == target:
            return

        if target < current:
            try:
                self.ww.menu_select("Marks->Home")
                deadline = time.time() + 10
                while time.time() < deadline:
                    current, _ = self.page_info()
                    if current == 1:
                        break
                    time.sleep(0.05)
            except Exception:
                pass

        guard = 0
        while current != target:
            guard += 1
            if guard > 5000:
                raise RuntimeError(f"navigasi terlalu lama menuju halaman {target}")
            forward = target > current
            expected = current + (1 if forward else -1)
            self._send_nav(forward)
            deadline = time.time() + 5
            moved = False
            while time.time() < deadline:
                now, _ = self.page_info()
                if now == expected:
                    current = now
                    moved = True
                    break
                time.sleep(0.03)
            if not moved:
                time.sleep(0.2)
                self._send_nav(forward)
                deadline = time.time() + 5
                while time.time() < deadline:
                    now, _ = self.page_info()
                    if now == expected:
                        current = now
                        moved = True
                        break
                    time.sleep(0.03)
            if not moved:
                raise RuntimeError(
                    f"gagal berpindah dari halaman {current} ke {expected}"
                )
        time.sleep(0.15)

    def capture_pane(self):
        from PIL import ImageGrab

        left, top, right, bottom = self.win32gui.GetWindowRect(self.hwnd)
        image = ImageGrab.grab(bbox=(left, top, right, bottom), all_screens=True)
        px0, py0, px1, py1 = self.pane_rect
        crop = (
            max(0, px0 - left),
            max(0, py0 - top),
            min(image.width, px1 - left),
            min(image.height, py1 - top),
        )
        return image.crop(crop).convert("RGB")


# ---------------------------------------------------------------------------
# Analisis screenshot
# ---------------------------------------------------------------------------


def group_rows(rows):
    groups = []
    current = []
    for y, xs in rows:
        if xs:
            current.append(y)
        elif current:
            groups.append(current)
            current = []
    if current:
        groups.append(current)
    return groups


def bbox_from_rows(group, row_xs):
    y0 = group[0]
    y1 = group[-1]
    xs = []
    for y in group:
        xs.extend(row_xs.get(y, []))
    if not xs:
        return None
    x0 = min(xs)
    x1 = max(xs) + 1
    return [x0, y0, max(1, x1 - x0), max(1, y1 - y0 + 1)]


def analyze_screenshot(image) -> dict:
    width, height = image.size
    px = image.load()
    content_x0 = 6
    content_x1 = min(width - 23, 1401)
    if content_x1 <= content_x0:
        content_x0, content_x1 = 0, width

    # 1) Deteksi band latar berwarna (banner/strip).
    row_dom = []
    for y in range(2, max(3, height - 2)):
        row = image.crop((content_x0, y, content_x1, y + 1))
        colors = row.getcolors(maxcolors=1000000) or []
        if not colors:
            continue
        dom_count, dom_color = max(colors, key=lambda item: item[0])
        coverage = dom_count / max(1, content_x1 - content_x0)
        row_dom.append((y, dom_color, coverage))

    bands = []
    current = None
    for y, dom_color, coverage in row_dom:
        is_colored = (
            max(dom_color) - min(dom_color) > 10 and min(dom_color) < 245
        )
        if coverage > 0.5 and is_colored:
            if (
                current is not None
                and current["color"] == dom_color
                and y == current["y1"] + 1
            ):
                current["y1"] = y
            else:
                if current is not None:
                    bands.append(current)
                current = {"y0": y, "y1": y, "color": dom_color}
        else:
            if current is not None:
                bands.append(current)
                current = None
    if current is not None:
        bands.append(current)
    bands = [band for band in bands if band["y1"] - band["y0"] + 1 >= 4]

    # 2) Di dalam band: pisahkan baris teks dan gambar.
    text_groups = []
    band_rows = set()
    for band in bands:
        bg = band["color"]
        band["images"] = []
        band_rows.update(range(band["y0"], band["y1"] + 1))
        rows = []
        row_xs = {}
        for y in range(band["y0"], band["y1"] + 1):
            xs = []
            for x in range(content_x0, content_x1):
                color = px[x, y]
                if max(abs(color[i] - bg[i]) for i in range(3)) > 20:
                    xs.append(x)
            rows.append((y, xs))
            row_xs[y] = xs
        for group in group_rows(rows):
            bbox = bbox_from_rows(group, row_xs)
            if not bbox:
                continue
            if bbox[2] >= 40 and bbox[3] >= 40:
                band["images"].append(bbox)
            else:
                text_groups.append({"bbox": bbox, "band": band})

    # 3) Di luar band: baris teks di atas latar putih.
    rows = []
    row_xs = {}
    for y in range(2, max(3, height - 2)):
        if y in band_rows:
            continue
        xs = []
        for x in range(content_x0, content_x1):
            color = px[x, y]
            if min(color) < 235:
                xs.append(x)
        rows.append((y, xs))
        row_xs[y] = xs
    for group in group_rows(rows):
        bbox = bbox_from_rows(group, row_xs)
        if bbox and bbox[3] >= 3:
            text_groups.append({"bbox": bbox, "band": None})

    text_groups.sort(key=lambda item: (item["bbox"][1], item["bbox"][0]))
    return {
        "bands": bands,
        "text_groups": text_groups,
        "content_x0": content_x0,
        "content_x1": content_x1,
    }


def sample_text_color(image, bbox, bg_color):
    x, y, w, h = bbox
    crop = image.crop((x, y, x + w, y + h))
    counts = crop.getcolors(maxcolors=1000000) or []
    bg_lum = color_luminance(bg_color)
    candidates = []
    for count, color in counts:
        distance = max(abs(color[i] - bg_color[i]) for i in range(3))
        if distance <= 30:
            continue
        if bg_lum < 128:
            ok = min(color) > 170
        else:
            ok = (max(color) - min(color) > 30) or (max(color) < 90)
        if ok:
            candidates.append((count, color))
    if not candidates:
        return None
    candidates.sort(key=lambda item: (-item[0], item[1]))
    return candidates[0][1]


def map_lines_to_groups(raw: dict, analysis: dict) -> dict:
    nonblank = [line for line in raw["lines"] if not line["is_blank"]]
    mapping = {}
    for line, group in zip(nonblank, analysis["text_groups"]):
        mapping[line["line_index"]] = group["bbox"]
    return mapping


def find_band_for_bbox(analysis: dict, bbox):
    if not bbox:
        return None
    center_y = bbox[1] + bbox[3] / 2.0
    for band in analysis["bands"]:
        if band["y0"] <= center_y <= band["y1"]:
            return band
    return None


def extract_assets(image, analysis: dict, page_index: int, assets_dir: Path) -> list:
    assets = []
    strip_count = 0
    banner_count = 0
    image_count = 0
    content_x0 = analysis["content_x0"]
    content_x1 = analysis["content_x1"]

    for band in analysis["bands"]:
        height = band["y1"] - band["y0"] + 1
        if height <= 40:
            strip_count += 1
            kind = "strip"
            name = f"page_{page_index:04d}_strip_{strip_count}.png"
        else:
            banner_count += 1
            kind = "banner"
            name = f"page_{page_index:04d}_banner_{banner_count}.png"
        rect = [content_x0, band["y0"], content_x1 - content_x0, height]
        crop = image.crop(
            (rect[0], rect[1], rect[0] + rect[2], rect[1] + rect[3])
        )
        path = assets_dir / name
        save_png_atomic(crop, path)
        asset = {
            "asset_id": f"page_{page_index:04d}_{kind}_{strip_count if kind == 'strip' else banner_count}",
            "type": kind,
            "path": path.relative_to(BASE_DIR).as_posix(),
            "rect": rect,
            "rect_space": "pixel",
            "width": rect[2],
            "height": rect[3],
            "sha256": sha256_file(path),
            "source": "gui_screenshot",
        }
        assets.append(asset)
        band["asset"] = asset
        band["image_assets"] = []

    for band in analysis["bands"]:
        for bbox in sorted(band.get("images", []), key=lambda item: (item[1], item[0])):
            image_count += 1
            name = f"page_{page_index:04d}_image_{image_count}.png"
            crop = image.crop(
                (bbox[0], bbox[1], bbox[0] + bbox[2], bbox[1] + bbox[3])
            )
            path = assets_dir / name
            save_png_atomic(crop, path)
            asset = {
                "asset_id": f"page_{page_index:04d}_image_{image_count}",
                "type": "image",
                "path": path.relative_to(BASE_DIR).as_posix(),
                "rect": list(bbox),
                "rect_space": "pixel",
                "width": bbox[2],
                "height": bbox[3],
                "sha256": sha256_file(path),
                "source": "gui_screenshot",
            }
            assets.append(asset)
            band["image_assets"].append(asset)

    assets.sort(key=lambda item: (item["rect"][1], item["rect"][0], item["path"]))
    return assets


def save_png_atomic(image, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(path.name + ".tmp")
    image.save(temp_path, format="PNG")
    os.replace(temp_path, path)


# ---------------------------------------------------------------------------
# Pembentukan blok dan run
# ---------------------------------------------------------------------------


def is_heading_block(block_lines: list, page_title: str) -> bool:
    if not block_lines:
        return False
    joined = normalize_space(" ".join(line["text"] for line in block_lines))
    letters = [ch for ch in joined if ch.isalpha()]
    uppercase_ratio = (
        sum(1 for ch in letters if ch.isupper()) / len(letters) if letters else 0.0
    )
    title_match = bool(
        page_title
        and len(joined) >= 3
        and (joined == page_title or joined in page_title)
    )
    return (
        len(block_lines) <= 2
        and len(joined) <= 120
        and (
            (len(letters) >= 3 and uppercase_ratio >= 0.75)
            or bool(HEADING_PREFIX_RE.match(joined))
            or title_match
        )
    )


def compute_run_rect(line: dict, start_abs: int, end_abs: int, pixel_rect):
    line_start = line["start_offset"]
    line_end = line["end_offset"]
    line_len = max(1, line_end - line_start)
    frac0 = max(0.0, min(1.0, (start_abs - line_start) / line_len))
    frac1 = max(0.0, min(1.0, (end_abs - line_start) / line_len))
    if frac1 <= frac0:
        frac1 = min(1.0, frac0 + 1.0 / line_len)
    if pixel_rect:
        x, y, w, h = pixel_rect
        x0 = x + int(round(w * frac0))
        x1 = x + int(round(w * frac1))
        if x1 <= x0:
            x1 = x0 + 1
        return [x0, y, x1 - x0, h], "pixel"
    x, y, w, h = line["bbox"]
    x0 = x + int(round(w * frac0))
    x1 = x + int(round(w * frac1))
    if x1 <= x0:
        x1 = x0 + 1
    return [x0, y, x1 - x0, h], "logical_text_grid"


def superscript_spans(line: dict, line_text: str, block_is_heading: bool):
    spans = []
    if block_is_heading:
        return spans
    # Verse number di awal baris panjang (pola Alkitab): "12 Teks ayat ..."
    if len(line_text) >= 60:
        match = SUPERSCRIPT_LEAD_RE.match(line_text)
        if match:
            start = line["start_offset"] + match.start(2)
            end = line["start_offset"] + match.end(2)
            spans.append((start, end))
    for match in SUPERSCRIPT_UNICODE_RE.finditer(line_text):
        spans.append(
            (
                line["start_offset"] + match.start(),
                line["start_offset"] + match.end(),
            )
        )
    return spans


def build_line_runs(
    raw: dict,
    line: dict,
    line_pixel_map: dict,
    line_colors: dict,
    links_by_line: dict,
    block_role: str,
    block_is_heading: bool,
    add_newline: bool,
) -> list:
    text = raw["text"]
    line_start = line["start_offset"]
    line_end = line["end_offset"]
    line_text = text[line_start:line_end]
    if not line_text:
        return []

    pixel_rect = line_pixel_map.get(line["line_index"])
    spans = []
    for link in links_by_line.get(line["line_index"], []):
        start = max(line_start, link["start_offset"])
        end = min(line_end, link["end_offset"])
        if end > start:
            spans.append((start, end, "link", link))
    for start, end in superscript_spans(line, line_text, block_is_heading):
        if line_start <= start < end <= line_end:
            spans.append((start, end, "superscript", None))

    boundaries = {line_start, line_end}
    for start, end, _kind, _data in spans:
        boundaries.add(start)
        boundaries.add(end)
    boundaries = sorted(boundaries)

    sampled_color = line_colors.get(line["line_index"])
    if block_role == "heading":
        default_color = sampled_color or HEADING_COLOR
    elif block_role == "banner":
        default_color = sampled_color or BANNER_LIGHT_TEXT
    else:
        default_color = sampled_color or BODY_COLOR
        # Baris body yang didominasi tautan biru: teks non-tautan tetap hitam.
        if sampled_color:
            r = int(sampled_color[1:3], 16)
            g = int(sampled_color[3:5], 16)
            b = int(sampled_color[5:7], 16)
            if b > r + 30 and b > g + 20:
                default_color = BODY_COLOR

    runs = []
    for start, end in zip(boundaries, boundaries[1:]):
        if end <= start:
            continue
        segment = text[start:end]
        if not segment:
            continue
        active_link = None
        for span_start, span_end, kind, data in spans:
            if kind == "link" and span_start <= start and end <= span_end:
                active_link = data
                break
        is_superscript = any(
            kind == "superscript" and span_start <= start and end <= span_end
            for span_start, span_end, kind, _data in spans
        )
        is_link = active_link is not None
        rect, rect_space = compute_run_rect(line, start, end, pixel_rect)
        if is_link:
            color = LINK_COLOR
            raw_target = active_link.get("target")
            is_bold = bool(block_is_heading)
        else:
            color = default_color
            raw_target = None
            is_bold = bool(block_is_heading or block_role == "banner")

        run = {
            "text": segment,
            "color": color,
            "is_bold": is_bold,
            "is_superscript": bool(is_superscript),
            "is_link": bool(is_link),
            "raw_target": raw_target,
            "rect": rect,
            "rect_space": rect_space,
        }
        if is_link:
            run["link_id"] = active_link.get("link_id")
            run["target_id"] = active_link.get("target_id")
            run["target_page_id"] = active_link.get("target_page_id")
            run["unresolved"] = bool(active_link.get("unresolved"))
            if active_link.get("unresolved"):
                run["unresolved_reason"] = active_link.get("unresolved_reason")
        runs.append(run)

    if add_newline and runs:
        runs[-1]["text"] += "\n"
    return runs


def build_text_blocks(
    raw: dict,
    line_pixel_map: dict,
    line_colors: dict,
    page_title: str,
) -> list:
    lines = raw["lines"]
    links = raw["link_candidates"]
    links_by_line = collections.defaultdict(list)
    for link in links:
        start_line = int(link.get("line") or 1)
        end_line = int(link.get("end_line") or start_line)
        for line_index in range(start_line, end_line + 1):
            links_by_line[line_index].append(link)

    blocks = []
    for raw_block in raw["blocks"]:
        if raw_block.get("kind") != "text":
            continue
        start_line = raw_block["start_line"]
        end_line = raw_block["end_line"]
        block_lines = [
            lines[index - 1]
            for index in range(start_line, end_line + 1)
            if not lines[index - 1]["is_blank"]
        ]
        if not block_lines:
            continue

        link_ids = set()
        for line in block_lines:
            for link in links_by_line.get(line["line_index"], []):
                link_ids.add(link.get("link_id"))
        link_count = len(link_ids)
        line_count = len(block_lines)
        # Grid indeks sejati: blok panjang dengan kepadatan tautan sangat tinggi
        # (mis. halaman indeks 1137), bukan paragraf Alkitab yang kebetulan
        # memuat banyak referensi silang.
        is_index_grid = (
            line_count >= 20
            and link_count >= 20
            and link_count / max(1, line_count) >= 0.8
        )
        is_heading = (
            not is_index_grid and is_heading_block(block_lines, page_title)
        )
        if is_index_grid:
            block_type = "index_grid"
        elif is_heading:
            block_type = "heading"
        else:
            block_type = "paragraph"
        align = "center" if is_heading else "left"

        runs = []
        for position, line in enumerate(block_lines):
            runs.extend(
                build_line_runs(
                    raw=raw,
                    line=line,
                    line_pixel_map=line_pixel_map,
                    line_colors=line_colors,
                    links_by_line=links_by_line,
                    block_role=block_type,
                    block_is_heading=is_heading,
                    add_newline=position < len(block_lines) - 1,
                )
            )
        blocks.append(
            {
                "block_index": len(blocks) + 1,
                "source_block_index": raw_block.get("block_index"),
                "type": block_type,
                "align": align,
                "rect": raw_block.get("bbox"),
                "rect_space": "logical_text_grid",
                "start_line": start_line,
                "end_line": end_line,
                "runs": runs,
            }
        )
    return blocks


def build_visual_blocks(
    raw: dict,
    analysis: dict,
    line_pixel_map: dict,
    line_colors: dict,
    page_title: str,
) -> list:
    nonblank = [line for line in raw["lines"] if not line["is_blank"]]
    if not analysis["bands"] or not nonblank:
        return []
    line_band = {}
    for line in nonblank:
        bbox = line_pixel_map.get(line["line_index"])
        band = find_band_for_bbox(analysis, bbox)
        if band is None:
            return []
        line_band[line["line_index"]] = band

    links_by_line = collections.defaultdict(list)
    for link in raw["link_candidates"]:
        start_line = int(link.get("line") or 1)
        end_line = int(link.get("end_line") or start_line)
        for line_index in range(start_line, end_line + 1):
            links_by_line[line_index].append(link)

    blocks = []
    for band in analysis["bands"]:
        band_lines = [
            line
            for line in nonblank
            if line_band.get(line["line_index"]) is band
        ]
        band_lines.sort(key=lambda line: line_pixel_map[line["line_index"]][1])
        items = [
            ("line", line, line_pixel_map[line["line_index"]][1])
            for line in band_lines
        ]
        items.extend(
            ("image", asset, asset["rect"][1])
            for asset in band.get("image_assets", [])
        )
        items.sort(key=lambda item: (item[2], 0 if item[0] == "line" else 1))

        pending_lines = []

        def flush_banner():
            if not pending_lines:
                return
            runs = []
            for position, line in enumerate(pending_lines):
                runs.extend(
                    build_line_runs(
                        raw=raw,
                        line=line,
                        line_pixel_map=line_pixel_map,
                        line_colors=line_colors,
                        links_by_line=links_by_line,
                        block_role="banner",
                        block_is_heading=True,
                        add_newline=position < len(pending_lines) - 1,
                    )
                )
            asset = band.get("asset")
            blocks.append(
                {
                    "block_index": len(blocks) + 1,
                    "source_block_index": None,
                    "type": "banner",
                    "align": "center",
                    "rect": asset["rect"] if asset else None,
                    "rect_space": "pixel",
                    "background_color": rgb_to_hex(band["color"]),
                    "asset_ref": asset["path"] if asset else None,
                    "start_line": pending_lines[0]["line_index"],
                    "end_line": pending_lines[-1]["line_index"],
                    "runs": runs,
                }
            )
            pending_lines.clear()

        for kind, obj, _y in items:
            if kind == "line":
                pending_lines.append(obj)
            else:
                flush_banner()
                blocks.append(
                    {
                        "block_index": len(blocks) + 1,
                        "source_block_index": None,
                        "type": "image",
                        "align": "center",
                        "rect": obj["rect"],
                        "rect_space": "pixel",
                        "asset_ref": obj["path"],
                        "runs": [],
                    }
                )
        flush_banner()
    return blocks


def build_page(
    raw: dict,
    page_index: int,
    group,
    image,
    analysis: dict,
    assets: list,
    page_title: str,
) -> dict:
    line_pixel_map = map_lines_to_groups(raw, analysis) if analysis else {}
    line_colors = {}
    if image is not None and analysis:
        for line in raw["lines"]:
            if line["is_blank"]:
                continue
            bbox = line_pixel_map.get(line["line_index"])
            if not bbox:
                continue
            band = find_band_for_bbox(analysis, bbox)
            bg_color = band["color"] if band else (255, 255, 255)
            color = sample_text_color(image, bbox, bg_color)
            if color:
                line_colors[line["line_index"]] = rgb_to_hex(color)

    visual_blocks = (
        build_visual_blocks(raw, analysis, line_pixel_map, line_colors, page_title)
        if analysis
        else []
    )
    if visual_blocks:
        blocks = visual_blocks
    else:
        blocks = build_text_blocks(raw, line_pixel_map, line_colors, page_title)

    for index, block in enumerate(blocks, start=1):
        block["block_index"] = index

    runs = [run for block in blocks for run in block.get("runs", [])]
    link_runs = [run for run in runs if run.get("is_link")]
    captured_link_ids = {run.get("link_id") for run in link_runs}
    expected_link_ids = {link.get("link_id") for link in raw["link_candidates"]}
    missing_link_ids = sorted(expected_link_ids - captured_link_ids)
    if missing_link_ids:
        raise ValueError(
            f"page_{page_index:04d}: {len(missing_link_ids)} tautan tidak menjadi run"
        )

    stats = {
        "blocks": len(blocks),
        "runs": len(runs),
        "is_link": len(link_runs),
        "is_superscript": sum(1 for run in runs if run.get("is_superscript")),
        "assets": len(assets),
        "links_expected": len(raw["link_candidates"]),
        "links_captured": len(link_runs),
    }
    return {
        "schema_version": SCHEMA_VERSION,
        "page_index": page_index,
        "page_id": page_id_for(page_index),
        "title": page_title,
        "group": group,
        "source": {
            "pages_raw": f"pages_raw/{page_filename(page_index)}",
            "content_hash": raw.get("content_hash"),
            "extraction_method": (
                "pages_raw_text_layout+gui_screenshot"
                if image is not None
                else "pages_raw_text_layout"
            ),
            "formatting_inferred": True,
            "notes": [
                "Warna, bold, dan superscript diinferensi dari screenshot dan/atau peran blok.",
                "rect_space=pixel berarti koordinat relatif pane dokumen iSilo; rect_space=logical_text_grid berarti grid teks logis pages_raw.",
                "Screenshot hanya mencakup viewport yang terlihat; aset di luar viewport memerlukan scroll/ekstraksi PDB native.",
            ],
        },
        "blocks": blocks,
        "assets": assets,
        "stats": stats,
    }


def parse_pages_arg(value: str, total_pages: int) -> list:
    pages = []
    for part in value.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            start_text, end_text = part.split("-", 1)
            start = int(start_text)
            end = int(end_text)
            if start > end:
                raise ValueError(f"rentang tidak valid: {part}")
            pages.extend(range(start, end + 1))
        else:
            pages.append(int(part))
    pages = sorted(set(pages))
    for page in pages:
        if not 1 <= page <= total_pages:
            raise ValueError(f"halaman di luar 1..{total_pages}: {page}")
    return pages


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pages-dir", type=Path, default=DEFAULT_PAGES_DIR)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--assets-dir", type=Path, default=DEFAULT_ASSETS_DIR)
    parser.add_argument("--checkpoint", type=Path, default=DEFAULT_CHECKPOINT)
    parser.add_argument("--metadata", type=Path, default=DEFAULT_METADATA)
    parser.add_argument(
        "--pages",
        type=str,
        default=None,
        help="daftar/rentang halaman, mis. 1,2,113 atau 1-50; default semua",
    )
    parser.add_argument(
        "--no-gui",
        action="store_true",
        help="jangan ambil screenshot iSilo; pakai tata letak logis saja",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="ekstrak ulang halaman walau sudah ada di checkpoint",
    )
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    pages_dir = args.pages_dir.resolve()
    out_dir = args.out_dir.resolve()
    assets_dir = args.assets_dir.resolve()
    checkpoint_path = args.checkpoint.resolve()
    metadata_path = args.metadata.resolve()

    if not pages_dir.is_dir():
        raise FileNotFoundError(f"direktori pages_raw tidak ditemukan: {pages_dir}")

    entries = discover_page_files(pages_dir)
    total_pages = len(entries)
    entry_by_index = {index: path for index, path in entries}
    fingerprint = pages_fingerprint(pages_dir, entries)
    group_map = load_group_map(metadata_path)

    checkpoint = load_checkpoint(checkpoint_path)
    completed = valid_structured_pages(
        checkpoint, fingerprint, total_pages, out_dir
    )
    if args.force:
        completed = {}

    requested = (
        parse_pages_arg(args.pages, total_pages)
        if args.pages
        else list(range(1, total_pages + 1))
    )
    pending = [page for page in requested if page not in completed]

    gui = None
    if pending and not args.no_gui:
        try:
            gui = IsiloGUI()
        except Exception as exc:
            print(f"gui_unavailable={type(exc).__name__}", flush=True)
            gui = None

    out_dir.mkdir(parents=True, exist_ok=True)
    assets_dir.mkdir(parents=True, exist_ok=True)

    totals = collections.Counter()
    for page_index in requested:
        if page_index in completed:
            stats = completed[page_index].get("stats") or {}
            totals["runs"] += int(stats.get("runs") or 0)
            totals["is_link"] += int(stats.get("is_link") or 0)
            totals["is_superscript"] += int(stats.get("is_superscript") or 0)
            totals["assets"] += int(stats.get("assets") or 0)
            totals["skipped"] += 1
            continue

        page_path = entry_by_index[page_index]
        with open(page_path, encoding="utf-8") as f:
            raw = json.load(f)
        if raw.get("page_index") != page_index:
            raise ValueError(
                f"{page_path.name}: page_index {raw.get('page_index')} != {page_index}"
            )

        page_title = clean_title(raw.get("title"))
        image = None
        analysis = None
        assets = []
        if gui is not None:
            gui.goto(page_index)
            image = gui.capture_pane()
            analysis = analyze_screenshot(image)
            assets = extract_assets(image, analysis, page_index, assets_dir)

        page = build_page(
            raw=raw,
            page_index=page_index,
            group=group_map.get(page_index),
            image=image,
            analysis=analysis,
            assets=assets,
            page_title=page_title,
        )
        filename = page_filename(page_index)
        page_out_path = out_dir / filename
        atomic_write_json(page_out_path, page)
        digest = sha256_file(page_out_path)
        completed[page_index] = {
            "file": filename,
            "size": page_out_path.stat().st_size,
            "sha256": digest,
            "stats": page["stats"],
        }
        write_structured_checkpoint(
            checkpoint_path, checkpoint, fingerprint, total_pages, completed
        )

        stats = page["stats"]
        totals["runs"] += stats["runs"]
        totals["is_link"] += stats["is_link"]
        totals["is_superscript"] += stats["is_superscript"]
        totals["assets"] += stats["assets"]
        totals["extracted"] += 1
        print(
            f"page={page_index:04d} runs={stats['runs']} "
            f"is_link={stats['is_link']} "
            f"is_superscript={stats['is_superscript']} "
            f"assets={stats['assets']}",
            flush=True,
        )

    print(
        f"total pages={len(requested)} extracted={totals['extracted']} "
        f"skipped={totals['skipped']} runs={totals['runs']} "
        f"is_link={totals['is_link']} "
        f"is_superscript={totals['is_superscript']} assets={totals['assets']}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except BrokenPipeError:
        sys.exit(0)
