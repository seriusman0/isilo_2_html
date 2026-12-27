#!/usr/bin/env python3
"""Pemindaian kandidat tautan berurutan untuk seluruh halaman iSilo (1..1137).

Sumber data: corpus_locked.json (korpus final schema v2). Skrip mengiterasi
halaman secara berurutan dari page 1 sampai page 1137, lalu untuk setiap
halaman mencatat seluruh kandidat tautan dari atas ke bawah:

  - urutan (order_index)
  - posisi (block_index, line, column, rect, rect_space)
  - teks dan penanda superscript (mis. 6², 8¹, rujukan ayat, frasa klik)
  - status: "link" (tautan aktif) atau "plain_text" (teks biasa)

Hasil ditulis per halaman ke screen_links/page_XXXX.json. Resume memakai
screen_state.json yang ditulis atomik setelah setiap halaman selesai.
Skrip hanya mencetak status progres (probed X/1137), tanpa isi dokumen.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from collections import Counter
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_CORPUS = BASE_DIR / "corpus_locked.json"
DEFAULT_STATE = BASE_DIR / "screen_state.json"
DEFAULT_OUT_DIR = BASE_DIR / "screen_links"
TOTAL_PAGES = 1137
STATE_VERSION = 1

SUP_CHARS = "\u00b2\u00b3\u00b9\u2070\u2074\u2075\u2076\u2077\u2078\u2079\u207a\u207b\u207c\u207d\u207e\u207f"
SUP_MAP = {
    "0": "\u2070", "1": "\u00b9", "2": "\u00b2", "3": "\u00b3", "4": "\u2074",
    "5": "\u2075", "6": "\u2076", "7": "\u2077", "8": "\u2078", "9": "\u2079",
}
SUP_REGEX = re.compile("[" + re.escape(SUP_CHARS) + "]")
VERSE_REF_REGEX = re.compile(
    r"\b(?:[1-3]\s?)?(?:Kej|Kel|Im|Bil|Ul|Yos|Hak|Rut|1Sam|2Sam|1Raj|2Raj|1Taw|2Taw|"
    r"Ezr|Neh|Est|Ayb|Mzm|Ams|Pkh|Kid|Yes|Yer|Rat|Yeh|Dan|Hos|Yl|Am|Ob|Yun|Mi|Nah|"
    r"Hab|Zef|Hag|Za|Mal|Mat|Mrk|Luk|Yoh|Kis|Rm|1Kor|2Kor|Gal|Ef|Flp|Kol|1Tes|2Tes|"
    r"1Tim|2Tim|Tit|Flm|Ibr|Yak|1Ptr|2Ptr|1Yoh|2Yoh|3Yoh|Yud|Why)\.?\s*\d+:\d+"
    r"(?:[-\u2014]\d+)?\b"
)


def atomic_write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path)


def find_pages_start(f) -> int:
    """Cari offset awal array top-level "pages" di corpus_locked.json."""
    f.seek(0)
    buf = ""
    idx = 0
    needle = '"pages":['
    while True:
        chunk = f.read(1 << 20)
        if not chunk:
            raise RuntimeError('array "pages" tidak ditemukan di corpus')
        data = buf + chunk
        j = data.find(needle)
        if j >= 0:
            return idx - len(buf) + j + len(needle)
        buf = data[-16:]
        idx += len(chunk)


def iter_corpus_pages(corpus_path: Path):
    """Streaming iterator atas elemen array "pages" tanpa memuat seluruh file."""
    with open(corpus_path, "r", encoding="utf-8") as f:
        f.seek(find_pages_start(f))
        dec = json.JSONDecoder()
        buf = ""
        while True:
            while buf.strip(" \t\r\n,") == "":
                buf = f.read(1 << 20)
                if not buf:
                    return
            buf = buf.lstrip(" \t\r\n,")
            if buf[0] == "]":
                return
            while True:
                try:
                    obj, end = dec.raw_decode(buf)
                    buf = buf[end:]
                    yield obj
                    break
                except json.JSONDecodeError:
                    more = f.read(1 << 24)
                    if not more:
                        return
                    buf += more


def superscript_form(prev_char: str, text: str) -> str:
    """Bentuk ringkas superscript, mis. '6' + '2' -> '6²'."""
    if not text:
        return ""
    converted = "".join(SUP_MAP.get(ch, ch) for ch in text)
    if prev_char and converted != text:
        return prev_char + converted
    return converted


def classify_kind(run: dict, is_sup: bool, is_link: bool) -> str:
    detected = run.get("detected_by")
    if is_sup:
        if detected:
            return str(detected)
        return "superscript_link" if is_link else "superscript_plain"
    if is_link:
        return str(detected) if detected else "click_phrase"
    return ""


def screen_page(page: dict) -> dict:
    """Catat kandidat tautan satu halaman dari atas ke bawah."""
    candidates = []
    by_kind = Counter()
    links = plain = 0
    order = 0
    for block in page.get("blocks") or []:
        block_index = block.get("block_index")
        runs = block.get("runs") or []
        prev_text = ""
        for run in runs:
            text = run.get("text") or ""
            is_sup = bool(run.get("is_superscript"))
            is_link = bool(run.get("is_link"))
            detected = run.get("detected_by")

            flagged = is_sup or is_link or bool(detected)
            pattern_kind = ""
            if not flagged and text:
                if SUP_REGEX.search(text):
                    pattern_kind = "plain_superscript_char"
                elif VERSE_REF_REGEX.search(text):
                    pattern_kind = "plain_verse_reference"

            if not flagged and not pattern_kind:
                prev_text = text
                continue

            rect = run.get("rect")
            rect_space = run.get("rect_space") or block.get("rect_space")
            if rect_space == "logical_text_grid" and isinstance(rect, list) and len(rect) >= 2:
                line = rect[1]
                column = rect[0]
            else:
                line = block.get("start_line") if isinstance(rect, list) else None
                column = rect[0] if isinstance(rect, list) and rect else None

            kind = classify_kind(run, is_sup, is_link) or pattern_kind
            status = "link" if is_link else "plain_text"
            prev_char = prev_text.rstrip()[-1:] if prev_text else ""

            rec = {
                "order_index": order + 1,
                "link_id": run.get("link_id"),
                "block_index": block_index,
                "line": line,
                "column": column,
                "rect": rect,
                "rect_space": rect_space,
                "text": text,
                "superscript": is_sup or pattern_kind == "plain_superscript_char",
                "superscript_form": superscript_form(prev_char, text)
                if (is_sup or pattern_kind == "plain_superscript_char")
                else None,
                "kind": kind,
                "status": status,
                "detected_by": detected,
                "raw_target": run.get("raw_target"),
                "href": run.get("href"),
                "target_id": run.get("target_id"),
                "unresolved": bool(run.get("unresolved")),
                "unresolved_reason": run.get("unresolved_reason"),
            }
            order += 1
            candidates.append(rec)
            by_kind[kind] += 1
            if is_link:
                links += 1
            else:
                plain += 1
            prev_text = text

    return {
        "schema_version": 1,
        "page_index": page.get("page_index"),
        "page_id": page.get("page_id"),
        "title": page.get("title"),
        "group": page.get("group"),
        "candidate_count": len(candidates),
        "link_count": links,
        "plain_text_count": plain,
        "superscript_count": sum(1 for c in candidates if c["superscript"]),
        "by_kind": dict(sorted(by_kind.items())),
        "candidates": candidates,
    }


def load_state(path: Path) -> dict:
    if path.exists():
        with open(path, "r", encoding="utf-8") as f:
            state = json.load(f)
        if isinstance(state, dict) and isinstance(state.get("pages"), dict):
            return state
    return {
        "version": STATE_VERSION,
        "corpus": str(DEFAULT_CORPUS.resolve()),
        "total_pages": TOTAL_PAGES,
        "probed": 0,
        "last_page": 0,
        "pages": {},
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Screen kandidat tautan per halaman iSilo secara berurutan.")
    ap.add_argument("--corpus", default=str(DEFAULT_CORPUS))
    ap.add_argument("--state", default=str(DEFAULT_STATE))
    ap.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR))
    ap.add_argument("--total-pages", type=int, default=TOTAL_PAGES)
    ap.add_argument("--start", type=int, default=1)
    ap.add_argument("--limit", type=int, default=0, help="Batasi jumlah halaman baru (0 = semua)")
    args = ap.parse_args()

    corpus_path = Path(args.corpus)
    state_path = Path(args.state)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    state = load_state(state_path)
    state.setdefault("pages", {})
    state["total_pages"] = args.total_pages
    probed = set(state["pages"].keys())

    processed = 0
    started = time.time()
    for page in iter_corpus_pages(corpus_path):
        idx = int(page.get("page_index") or 0)
        if idx < args.start:
            continue
        key = str(idx)
        if key in probed:
            continue
        if args.limit and processed >= args.limit:
            break

        result = screen_page(page)
        page_file = out_dir / f"page_{idx:04d}.json"
        atomic_write_json(page_file, result)

        state["pages"][key] = {
            "file": page_file.name,
            "candidates": result["candidate_count"],
            "links": result["link_count"],
            "plain_text": result["plain_text_count"],
            "superscripts": result["superscript_count"],
        }
        probed.add(key)
        state["probed"] = len(probed)
        state["last_page"] = idx
        processed += 1
        atomic_write_json(state_path, state)
        print(f"probed {len(probed)}/{args.total_pages}", flush=True)

    elapsed = time.time() - started
    print(f"selesai: probed {len(probed)}/{args.total_pages} dalam {elapsed:.1f}s", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
