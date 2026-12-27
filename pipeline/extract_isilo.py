#!/usr/bin/env python3
import argparse
import ctypes
import json
import os
import posixpath
import re
import subprocess
import sys
import time
import urllib.parse
from collections import Counter
from datetime import datetime, timezone

DEFAULT_EXE = r"C:\Program Files (x86)\iSilo\iSilo\iSilo.exe"
DEFAULT_PDB = "RHv2019-FV-Seriusman.pdb"
DEFAULT_CACHE = "_pages.jsonl"
DEFAULT_OUT = "RHv2019-FV-Seriusman.json"

BIBLE_BOOKS = [
    "Kejadian", "Keluaran", "Imamat", "Bilangan", "Ulangan", "Yosua",
    "Hakim-hakim", "Rut", "1 Samuel", "2 Samuel", "1 Raja-raja",
    "2 Raja-raja", "1 Tawarikh", "2 Tawarikh", "Ezra", "Nehemia", "Ester",
    "Ayub", "Mazmur", "Amsal", "Pengkhotbah", "Kidung Agung", "Yesaya",
    "Yeremia", "Ratapan", "Yehezkiel", "Daniel", "Hosea", "Yoel", "Amos",
    "Obaja", "Yunus", "Mikha", "Nahum", "Habakuk", "Zefanya", "Hagai",
    "Zakharia", "Maleakhi", "Matius", "Markus", "Lukas", "Yohanes",
    "Kisah Para Rasul", "Roma", "1 Korintus", "2 Korintus", "Galatia",
    "Efesus", "Filipi", "Kolose", "1 Tesalonika", "2 Tesalonika",
    "1 Timotius", "2 Timotius", "Titus", "Filemon", "Ibrani", "Yakobus",
    "1 Petrus", "2 Petrus", "1 Yohanes", "2 Yohanes", "3 Yohanes", "Yudas",
    "Wahyu",
]

ORD_WORDS = [
    "PERTAMA", "KESATU", "KEDUA", "KETIGA", "KEEMPAT", "KELIMA", "KEENAM",
    "KETUJUH", "KEDELAPAN", "KESEMBILAN", "KESEPULUH", "KESEBELAS",
    "SATU", "DUA", "TIGA", "EMPAT", "LIMA", "ENAM", "TUJUH", "DELAPAN",
    "SEMBILAN", "SEPULUH", "SEBELAS", "BELAS", "PULUH", "SERATUS", "RATUS",
    "KESERATUS", "SATUBELAS", "DUABELAS", "TIGABELAS", "EMPATBELAS",
    "LIMABELAS", "ENAMBELAS", "TUJUHBELAS", "DELAPANBELAS",
    "SEMBILANBELAS", "DUAPULUH", "TIGAPULUH", "EMPATPULUH", "LIMAPULUH",
    "ENAMPULUH", "TUJUHPULUH", "DELAPANPULUH", "SEMBILANPULUH",
    "KEDUAPULUH", "KETIGAPULUH", "KEEMPATPULUH", "KELIMAPULUH",
]
ORD = r"(?:" + "|".join(ORD_WORDS) + r")"

BIBLE_CH_RE = re.compile(r"^(?:PASAL|MAZMUR)\s+(\d+)\s*$", re.I)
CH_PATTERNS = [
    ("chapter", re.compile(r"^(?:BAB|Bab)\s+(" + ORD + r"(?:\s+" + ORD + r"){0,4})\s*:?\s*(?:\|.*)?$", re.I)),
    ("lesson", re.compile(r"^(?:PELAJARAN|Pelajaran)\s+(" + ORD + r"(?:\s+" + ORD + r"){0,4})\s*:?\s*(?:\|.*)?$", re.I)),
    ("message", re.compile(r"^(?:BERITA|Berita)\s+(" + ORD + r"(?:\s+" + ORD + r"){0,4})\s*:?\s*(?:\|.*)?$", re.I)),
    ("part", re.compile(r"^(?:BAGIAN|Bagian)\s+(" + ORD + r"(?:\s+" + ORD + r"){0,4})\s*:?\s*(?:\|.*)?$", re.I)),
    ("chapter", re.compile(r"^(?:PASAL|Pasal)\s+(\d+)\s*$", re.I)),
]
SONG_COLON_RE = re.compile(r"^(?:No\.\s*(\d+)|S\.\s*(\d+))\s*:\s*(.*)$", re.I)
SONG_KIDUNG_RE = re.compile(r"^Kidung\s+(\d+)\s*$", re.I)
FOOTNOTE_RE = re.compile(r"^Ca[ct]atan\s*Kak(?:i|ai)\s*$", re.I)
URL_RE = re.compile(r"https?://[^\s<>\"']+")


def norm_text(text):
    return text.replace("\r\n", "\n").replace("\r", "\n").replace("\xa0", " ")


def parse_ordinal(text):
    if not text:
        return None
    s = text.strip().upper()
    if s.isdigit():
        return int(s)
    replacements = {
        "PERTAMA": "SATU", "KESATU": "SATU", "KEDUA": "DUA",
        "KETIGA": "TIGA", "KEEMPAT": "EMPAT", "KELIMA": "LIMA",
        "KEENAM": "ENAM", "KETUJUH": "TUJUH", "KEDELAPAN": "DELAPAN",
        "KESEMBILAN": "SEMBILAN", "KESEPULUH": "SEPULUH",
        "KESEBELAS": "SEBELAS", "KESERATUS": "SERATUS",
        "SATUBELAS": "SATU BELAS", "DUABELAS": "DUA BELAS",
        "TIGABELAS": "TIGA BELAS", "EMPATBELAS": "EMPAT BELAS",
        "LIMABELAS": "LIMA BELAS", "ENAMBELAS": "ENAM BELAS",
        "TUJUHBELAS": "TUJUH BELAS", "DELAPANBELAS": "DELAPAN BELAS",
        "SEMBILANBELAS": "SEMBILAN BELAS", "KEDUAPULUH": "DUA PULUH",
        "KETIGAPULUH": "TIGA PULUH", "KEEMPATPULUH": "EMPAT PULUH",
        "KELIMAPULUH": "LIMA PULUH", "ENAMPULUH": "ENAM PULUH",
        "TUJUHPULUH": "TUJUH PULUH", "DELAPANPULUH": "DELAPAN PULUH",
        "SEMBILANPULUH": "SEMBILAN PULUH", "DUAPULUH": "DUA PULUH",
        "TIGAPULUH": "TIGA PULUH", "EMPATPULUH": "EMPAT PULUH",
        "LIMAPULUH": "LIMA PULUH",
    }
    for key, value in sorted(replacements.items(), key=lambda kv: -len(kv[0])):
        s = re.sub(r"\b" + re.escape(key) + r"\b", value, s)
        if key in s:
            s = s.replace(key, value)
    tokens = s.split()
    units = {"SATU": 1, "DUA": 2, "TIGA": 3, "EMPAT": 4, "LIMA": 5,
             "ENAM": 6, "TUJUH": 7, "DELAPAN": 8, "SEMBILAN": 9}
    total = 0
    current = 0
    seen = False
    for tok in tokens:
        if tok in units:
            current += units[tok]
            seen = True
        elif tok == "SEPULUH":
            current = (current or 1) * 10
            seen = True
        elif tok == "SEBELAS":
            current += 11
            seen = True
        elif tok == "BELAS":
            current += 10 if current == 0 else 0
            if current == 0:
                current = 10
            seen = True
        elif tok == "PULUH":
            current = (current or 1) * 10
            seen = True
        elif tok in ("SERATUS", "RATUS"):
            total += 100
            current = 0
            seen = True
        else:
            return None
    return total + current if seen else None


def load_cache(path):
    pages = {}
    if not os.path.exists(path):
        return pages
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
                pages[int(obj["page"])] = obj["text"]
            except Exception:
                pass
    return pages


def find_isilo_window(stem):
    import win32gui
    matches = []

    def cb(hwnd, extra):
        if win32gui.IsWindowVisible(hwnd):
            title = win32gui.GetWindowText(hwnd)
            if "iSilo" in title and stem.lower() in title.lower():
                matches.append((hwnd, title))

    win32gui.EnumWindows(cb, None)
    if not matches:
        raise RuntimeError("iSilo window not found for " + stem)
    matches.sort(key=lambda item: win32gui.GetWindowRect(item[0])[2] - win32gui.GetWindowRect(item[0])[0], reverse=True)
    return matches[0][0]


def read_clipboard():
    import win32clipboard
    last = None
    for _ in range(100):
        try:
            win32clipboard.OpenClipboard()
            try:
                return win32clipboard.GetClipboardData(13)
            finally:
                win32clipboard.CloseClipboard()
        except Exception as exc:
            last = exc
            time.sleep(0.05)
    raise RuntimeError(f"clipboard read failed: {last}")


def extract_pages(pdb_path, exe_path, cache_path):
    from pywinauto import Application

    pages = load_cache(cache_path)
    stem = os.path.splitext(os.path.basename(pdb_path))[0]
    try:
        hwnd = find_isilo_window(stem)
    except RuntimeError:
        if not os.path.exists(exe_path):
            raise
        subprocess.Popen([exe_path, pdb_path])
        hwnd = None
        deadline = time.time() + 60
        while time.time() < deadline:
            time.sleep(0.5)
            try:
                hwnd = find_isilo_window(stem)
                break
            except RuntimeError:
                pass
        if hwnd is None:
            raise RuntimeError("iSilo did not start")

    uia_app = Application(backend="uia").connect(handle=hwnd)
    wu = uia_app.window(handle=hwnd)
    w32_app = Application(backend="win32").connect(handle=hwnd)
    ww = w32_app.window(handle=hwnd)
    user32 = ctypes.windll.user32

    def page_info():
        for button in wu.descendants(control_type="Button"):
            try:
                text = button.window_text()
            except Exception:
                continue
            m = re.match(r"Page\s+(\d+)\s+of\s+(\d+)", text)
            if m:
                return int(m.group(1)), int(m.group(2))
        return None, None

    def wait_for_page(expected, timeout=15.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            cur, _ = page_info()
            if cur == expected:
                return True
            time.sleep(0.08)
        return False

    def send_nav(forward):
        user32.SetForegroundWindow(hwnd)
        time.sleep(0.04)
        vk = 0x22 if forward else 0x21
        user32.keybd_event(0x11, 0, 0, 0)
        time.sleep(0.02)
        user32.keybd_event(vk, 0, 0, 0)
        time.sleep(0.03)
        user32.keybd_event(vk, 0, 2, 0)
        time.sleep(0.02)
        user32.keybd_event(0x11, 0, 2, 0)

    _, total = page_info()
    if total is None:
        raise RuntimeError("Could not read page count from iSilo")

    missing = [p for p in range(1, total + 1) if p not in pages]
    if not missing:
        return pages, total

    ww.menu_select("Marks->Home")
    current = 1
    wait_for_page(1)
    current, _ = page_info()
    mode = "a" if os.path.exists(cache_path) and os.path.getsize(cache_path) > 0 else "w"
    with open(cache_path, mode, encoding="utf-8") as cache_file:
        for p in missing:
            cur, _ = page_info()
            if cur is None:
                cur = current
            steps = p - cur
            while steps != 0:
                forward = steps > 0
                target = cur + (1 if forward else -1)
                send_nav(forward)
                if not wait_for_page(target, timeout=5.0):
                    time.sleep(0.2)
                    send_nav(forward)
                    wait_for_page(target, timeout=5.0)
                cur = target
                steps += -1 if forward else 1
            if not wait_for_page(p):
                raise RuntimeError(f"Timed out navigating to page {p}")
            user32.SetForegroundWindow(hwnd)
            ww.menu_select("Edit->Copy Entire Page")
            time.sleep(0.05)
            text = read_clipboard()
            pages[p] = text
            cache_file.write(json.dumps({"page": p, "text": text}, ensure_ascii=False) + "\n")
            cache_file.flush()
            current = p
            if p % 25 == 0 or p == missing[-1]:
                print(f"extracted page {p}/{total}", flush=True)
    return pages, total


def compute_line_offsets(text):
    offsets = []
    pos = 0
    for line in text.split("\n"):
        offsets.append(pos)
        pos += len(line) + 1
    return offsets


def first_content_lines(lines):
    result = []
    for line in lines:
        s = line.strip()
        if not s or s in ("?", "\ufeff"):
            continue
        result.append((s, len(result)))
        if len(result) >= 6:
            break
    return [s for s, _ in result]


def extract_title(text):
    lines = text.split("\n")
    blocks = []
    i = 0
    while i < len(lines):
        s = lines[i].strip()
        if not s or s in ("?", "\ufeff"):
            i += 1
            continue
        block = []
        while i < len(lines):
            s = lines[i].strip()
            if not s or s in ("?", "\ufeff"):
                break
            if len(s) > 110:
                if block:
                    break
                block = [s]
                break
            block.append(s)
            i += 1
            if len(block) >= 2:
                break
        if block:
            blocks.append(block)
        while i < len(lines) and (not lines[i].strip() or lines[i].strip() in ("?", "\ufeff")):
            i += 1
        if len(blocks) >= 2:
            break
    if not blocks:
        return ""
    first = " ".join(blocks[0])
    generic = {"PELAJARAN HAYAT", "KIDUNG INDONESIA", "SUPLEMEN INDONESIA"}
    if first.upper() in generic and len(blocks) > 1:
        second = blocks[1][0]
        if len(second) <= 110:
            return first + " — " + second
    return first


def pick_subtitle(lines, heading_index, heading):
    for j in range(heading_index + 1, min(heading_index + 5, len(lines))):
        s = lines[j].strip()
        if not s:
            continue
        if len(s) > 120:
            return None
        if s == heading:
            continue
        if re.match(r"^(Pembacaan|Pembawan|Doa|Kidung|Ayat|Garis|PASAL|Pasal|Catatan|Berita|Pelajaran|BAB|Bagian|\d|[\(\[])", s, re.I):
            return None
        if s.endswith(".") and not s.isupper():
            return None
        return s
    return None


def detect_chapters(page_no, text, title):
    lines = text.split("\n")
    offsets = compute_line_offsets(text)
    body_end = len(text)
    footnote_start = None
    if 2 <= page_no <= 67:
        for i, line in enumerate(lines):
            if FOOTNOTE_RE.match(line.strip()):
                body_end = offsets[i]
                footnote_start = body_end
                break
    if page_no in (1002, 1119, 1120):
        for i, line in enumerate(lines):
            if FOOTNOTE_RE.match(line.strip()):
                body_end = offsets[i]
                footnote_start = body_end
                break

    found = []
    for i, line in enumerate(lines):
        if offsets[i] >= body_end:
            break
        s = line.strip()
        if not s:
            continue
        kind = None
        number = None
        song_title = None
        song_no = None
        if 2 <= page_no <= 67:
            m = BIBLE_CH_RE.match(s)
            if m:
                kind = "bible_chapter"
                number = int(m.group(1))
        if kind is None:
            m = SONG_COLON_RE.match(s)
            if m:
                kind = "song"
                song_no = int(m.group(1) or m.group(2))
                song_title = m.group(3).strip()
            else:
                m = SONG_KIDUNG_RE.match(s)
                if m:
                    kind = "song"
                    song_no = int(m.group(1))
        if kind is None:
            for name, pat in CH_PATTERNS:
                m = pat.match(s)
                if m:
                    kind = name
                    number = parse_ordinal(m.group(1))
                    break
        if kind is None:
            continue
        found.append({
            "line_index": i,
            "start": offsets[i],
            "heading": s,
            "kind": kind,
            "number": number,
            "song_no": song_no,
            "song_title": song_title,
        })

    if not found:
        return [{
            "title": title,
            "kind": "page",
            "start": 0,
            "end": len(text),
            "start_line": 1,
            "end_line": len(lines),
        }], footnote_start

    chapters = []
    for idx, item in enumerate(found):
        end = found[idx + 1]["start"] if idx + 1 < len(found) else body_end
        if end < item["start"]:
            end = item["start"]
        start_line = item["line_index"] + 1
        end_line = found[idx + 1]["line_index"] + 1 if idx + 1 < len(found) else (text[:end].count("\n") + 1)
        chapter = {
            "title": item["heading"],
            "subtitle": pick_subtitle(lines, item["line_index"], item["heading"]),
            "kind": item["kind"],
            "number": item["number"],
            "start": item["start"],
            "end": end,
            "start_line": start_line,
            "end_line": end_line,
        }
        if item["song_no"] is not None:
            chapter["song_no"] = item["song_no"]
            chapter["song_title"] = item["song_title"]
        chapters.append(chapter)
    return chapters, footnote_start


def page_group(page_no):
    if page_no == 1:
        return "cover"
    if 2 <= page_no <= 67:
        return "alkitab"
    if 68 <= page_no <= 112:
        return "kidung_suplemen"
    if 113 <= page_no <= 183:
        return "pelajaran_hayat"
    return "perpustakaan"


def parse_link(raw, bible_chapters):
    url = raw.strip()
    entry = {"url": url}
    unquoted = urllib.parse.unquote(url)
    entry["unquoted"] = unquoted
    anchor = ""
    path = unquoted
    if "#" in unquoted:
        path, anchor = unquoted.split("#", 1)
    entry["path"] = path
    entry["anchor"] = anchor or None
    base = posixpath.basename(path.replace("\\", "/"))
    entry["basename"] = base or None

    file_book = None
    m = re.match(r"^(\d{2})-", base or "")
    if m:
        value = int(m.group(1))
        if 1 <= value <= 66:
            file_book = value
    entry["file_book_no"] = file_book

    anchor_book = chapter = verse = song_no = None
    anchor_kind = None
    if anchor:
        m = re.match(r"^k(\d+)p(\d+)(?:a(\d+))?", anchor, re.I)
        if m:
            anchor_book = int(m.group(1))
            chapter = int(m.group(2))
            verse = int(m.group(3)) if m.group(3) else None
            anchor_kind = "verse" if verse is not None else "chapter"
        elif re.match(r"^s(\d+)$", anchor, re.I):
            song_no = int(anchor[1:])
            anchor_kind = "song"
        elif re.match(r"^k(\d+)$", anchor, re.I):
            anchor_kind = "song_or_index"
        else:
            anchor_kind = "other"
    entry["anchor_kind"] = anchor_kind
    entry["anchor_book_no"] = anchor_book
    entry["chapter"] = chapter
    entry["verse"] = verse
    entry["song_no"] = song_no

    book_no = anchor_book if anchor_book is not None and 1 <= anchor_book <= 66 else file_book
    entry["book_no"] = book_no
    entry["book_name"] = BIBLE_BOOKS[book_no - 1] if book_no else None
    if anchor_book is not None and file_book is not None and anchor_book != file_book:
        entry["inconsistent_book"] = True

    target_page = None
    target_chapter = None
    if book_no:
        target_page = book_no + 1
        if chapter is not None:
            key = (book_no, chapter)
            target_chapter = bible_chapters.get(key)
    entry["target_page"] = target_page
    entry["target_chapter"] = target_chapter
    return entry


def main():
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    parser = argparse.ArgumentParser()
    parser.add_argument("--pdb", default=os.path.join(base_dir, DEFAULT_PDB))
    parser.add_argument("--exe", default=DEFAULT_EXE)
    parser.add_argument("--cache", default=os.path.join(base_dir, DEFAULT_CACHE))
    parser.add_argument("--out", default=os.path.join(base_dir, DEFAULT_OUT))
    parser.add_argument("--no-gui", action="store_true")
    args = parser.parse_args()

    pages = load_cache(args.cache)
    total = max(pages) if pages else 0
    if args.no_gui:
        if not pages:
            raise SystemExit("cache is empty and --no-gui was given")
    else:
        pages, total = extract_pages(args.pdb, args.exe, args.cache)
    if not pages:
        raise SystemExit("no pages available")
    total_isilo = max(pages)

    content_pages = sorted(p for p in pages if p < total_isilo and not (p == total_isilo and pages[p].lstrip().startswith("Unresolved links:")))
    unresolved_raw = pages.get(total_isilo, "")
    if not unresolved_raw.lstrip().startswith("Unresolved links:"):
        for p in reversed(sorted(pages)):
            if pages[p].lstrip().startswith("Unresolved links:"):
                unresolved_raw = pages[p]
                if p in content_pages:
                    content_pages.remove(p)
                break

    page_objects = []
    bible_books = []
    bible_chapters = {}
    inline_urls = []

    for p in content_pages:
        text = norm_text(pages[p])
        title = extract_title(text)
        chapters, footnote_start = detect_chapters(p, text, title)
        group = page_group(p)
        obj = {
            "page": p,
            "group": group,
            "title": title,
            "char_count": len(text),
            "text": text,
            "chapters": chapters,
        }
        if footnote_start is not None:
            obj["footnotes_start"] = footnote_start
        if 2 <= p <= 67:
            book_no = p - 1
            canonical = BIBLE_BOOKS[book_no - 1]
            obj["book_no"] = book_no
            obj["book_name"] = canonical
            book = {
                "book_no": book_no,
                "canonical_name": canonical,
                "page": p,
                "page_title": title,
                "chapter_count": len(chapters),
                "chapters": [
                    {"title": c["title"], "number": c["number"], "start": c["start"], "end": c["end"]}
                    for c in chapters
                ],
            }
            if footnote_start is not None:
                book["footnotes_start"] = footnote_start
            bible_books.append(book)
            for c in chapters:
                if c.get("number") is not None:
                    bible_chapters[(book_no, c["number"])] = c["title"]
        for m in URL_RE.finditer(text):
            url = m.group(0).rstrip(".,;:)]}")
            inline_urls.append({"page": p, "url": url})
        page_objects.append(obj)

    links = []
    if unresolved_raw:
        raw_lines = [ln.strip() for ln in norm_text(unresolved_raw).split("\n") if ln.strip()]
        if raw_lines and raw_lines[0].lower().startswith("unresolved links"):
            raw_lines = raw_lines[1:]
        for raw in raw_lines:
            if raw.lower() == "unresolved links:":
                continue
            links.append(parse_link(raw, bible_chapters))

    kind_counts = Counter(link.get("anchor_kind") or "none" for link in links)
    book_counts = Counter(link["book_no"] for link in links if link.get("book_no"))
    summary = {
        "total": len(links),
        "anchor_kinds": dict(kind_counts),
        "books": [
            {"book_no": no, "book_name": BIBLE_BOOKS[no - 1], "count": cnt}
            for no, cnt in sorted(book_counts.items())
        ],
        "inline_url_count": len(inline_urls),
    }

    result = {
        "source": {
            "pdb": os.path.basename(args.pdb),
            "extracted_at": datetime.now(timezone.utc).isoformat(),
            "isilo_total_pages": total_isilo,
            "content_page_count": len(page_objects),
            "unresolved_links_page": total_isilo if unresolved_raw else None,
            "note": "Teks dan batas halaman diambil melalui GUI iSilo (Copy Entire Page). "
                    "Halaman terakhir iSilo berisi daftar Unresolved links. "
                    "iSilo tidak mengekspos pasangan hyperlink sumber->tujuan; daftar tautan di bawah "
                    "adalah target yang berhasil diekstrak dari halaman daftar unresolved links, "
                    "dengan target alkitab dipetakan ke halaman/bab hasil ekstraksi.",
        },
        "stats": {
            "pages": len(page_objects),
            "bible_books": len(bible_books),
            "chapters": sum(len(p["chapters"]) for p in page_objects),
            "links": len(links),
            "inline_urls": len(inline_urls),
        },
        "pages": page_objects,
        "bible": bible_books,
        "links": {
            "summary": summary,
            "unresolved_links": links,
            "inline_urls": inline_urls,
        },
    }

    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=1)
    print(f"wrote {args.out} ({os.path.getsize(args.out)} bytes)")


if __name__ == "__main__":
    main()
