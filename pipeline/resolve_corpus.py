#!/usr/bin/env python3
"""Resolve structured pages into a locked, anchor-addressed corpus.

Input  : pages_structured/page_0001.json ... page_1137.json
         RHv2019-FV-Seriusman.json (compact metadata only; text fields discarded)
Output : corpus_locked.json, unresolved_links.json

The resolver is deterministic and idempotent.  It writes both outputs
atomically.  Page ids are page-0001..page-1137; every anchor id is unique;
links target "#<anchor_id>"; detected links that cannot be resolved remain
links and are also recorded in unresolved_links.json with page_index, text
and raw_target.
"""
from __future__ import annotations

import argparse
import collections
import gc
import json
import os
import posixpath
import re
import sys
import urllib.parse
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_PAGES_DIR = BASE_DIR / "pages_structured"
DEFAULT_SOURCE_JSON = BASE_DIR / "RHv2019-FV-Seriusman.json"
DEFAULT_CORPUS = BASE_DIR / "corpus_locked.json"
DEFAULT_UNRESOLVED = BASE_DIR / "unresolved_links.json"

SCHEMA_VERSION = 2
PAGE_FILE_RE = re.compile(r"^page_(\d{4})\.json$")
CHAPTER_HEAD_RE = re.compile(r"^\s*PASAL\s+(\d{1,3})\s*$", re.I)
FOOTNOTE_HEAD_RE = re.compile(r"^\s*c[ao][ct]?atan\s+kak", re.I)
FOOTNOTE_LABEL_LETTER_RE = re.compile(
    r"^(\d{1,4}[a-z])(?=\s|[A-Za-z\u2018\u201c\"'(])"
)
FOOTNOTE_LABEL_DIGIT_RE = re.compile(
    r"^(\d{1,4})(?=\s|[A-Za-z\u2018\u201c\"'(]|$)"
)
FOOTNOTE_CROSSREF_RE = re.compile(r"^\d{1,2}[A-Z][A-Za-z]*\.\s*\d")
VERSE_LINE_RE = re.compile(r"^(\d{1,4})")
VERSE_CROSSREF_REST_RE = re.compile(
    r"^\s*[A-Za-z][A-Za-z.\-]*\s+\d+\s*:\s*\d+"
)
VERSE_BOOK_ABBREV_REST_RE = re.compile(r"^\s*[A-Z][a-z]+\.\s*\d+")
CROSS_REF_RE = re.compile(r"^\s*([A-Za-z][A-Za-z.]*)\s*(\d{1,3})\s*:\s*(\d{1,3})")
CROSS_REF_TAIL_RE = re.compile(r"^[A-Za-z]?[)\.,;\s]*$")

# Only numbered books whose abbreviated names are unambiguous in this
# continuation pattern (a leading digit was consumed by the previous run).
NUMBERED_BOOKS = {
    "sam": {1: 9, 2: 10},
    "samuel": {1: 9, 2: 10},
    "raj": {1: 11, 2: 12},
    "taw": {1: 13, 2: 14},
    "tawarikh": {1: 13, 2: 14},
    "kor": {1: 46, 2: 47},
    "korintus": {1: 46, 2: 47},
    "tim": {1: 54, 2: 55},
    "timotius": {1: 54, 2: 55},
    "tes": {1: 52, 2: 53},
    "tesalonika": {1: 52, 2: 53},
    "ptr": {1: 60, 2: 61},
    "pet": {1: 60, 2: 61},
    "petrus": {1: 60, 2: 61},
    "yoh": {1: 62, 2: 63, 3: 64},
    "yohanes": {1: 62, 2: 63, 3: 64},
}

# Unnumbered, unambiguous book names/abbreviations used in plain prose.
PLAIN_BOOK_ALIASES = {
    "kej": 1, "kejadian": 1,
    "kel": 2, "keluaran": 2,
    "im": 3, "imamat": 3,
    "bil": 4, "bilangan": 4,
    "ul": 5, "ulangan": 5,
    "yos": 6, "yosua": 6,
    "hak": 7, "hakim": 7,
    "rut": 8,
    "ezr": 15, "ezra": 15,
    "neh": 16, "nehemia": 16,
    "est": 17, "ester": 17,
    "ayb": 18, "ayub": 18,
    "mzm": 19, "mazmur": 19, "maz": 19,
    "ams": 20, "amsal": 20,
    "pkh": 21, "pengkhotbah": 21,
    "kid": 22,
    "yes": 23, "yesaya": 23,
    "yer": 24, "yeremia": 24,
    "rat": 25, "ratapan": 25,
    "yeh": 26, "yehezkiel": 26,
    "dan": 27, "daniel": 27,
    "hos": 28, "hosea": 28,
    "yoel": 29, "yl": 29,
    "am": 30, "amos": 30,
    "yun": 32, "yunus": 32,
    "mi": 33, "mikha": 33, "mik": 33,
    "nah": 34, "nahum": 34,
    "hab": 35, "habakuk": 35,
    "zef": 36, "zefanya": 36,
    "hag": 37, "hagai": 37,
    "za": 38, "zakharia": 38, "zak": 38, "zakh": 38,
    "mal": 39, "maleakhi": 39,
    "mat": 40, "matius": 40,
    "mrk": 41, "markus": 41, "mark": 41, "mar": 41,
    "luk": 42, "lukas": 42, "lk": 42,
    "yoh": 43, "yohanes": 43,
    "kis": 44, "kisah": 44,
    "rm": 45, "roma": 45, "rom": 45,
    "gal": 48, "galatia": 48,
    "ef": 49, "efesus": 49,
    "flp": 50, "filipi": 50, "fil": 50,
    "kol": 51, "kolose": 51,
    "tit": 56, "titus": 56,
    "ibr": 58, "ibrani": 58,
    "yak": 59, "yakobus": 59,
    "yud": 65, "yudas": 65,
    "why": 66, "wahyu": 66, "wah": 66,
}

# Numbered books: a leading number (or a preceding superscript) is needed
# to choose the book; unnumbered forms are ambiguous and left untouched.
PLAIN_NUMBERED_ALIASES = {
    "sam": (9, 10),
    "samuel": (9, 10),
    "raj": (11, 12),
    "taw": (13, 14),
    "tawarikh": (13, 14),
    "kor": (46, 47),
    "korintus": (46, 47),
    "tes": (52, 53),
    "tesalonika": (52, 53),
    "tim": (54, 55),
    "timotius": (54, 55),
    "ptr": (60, 61),
    "pet": (60, 61),
    "petrus": (60, 61),
    "yoh": (62, 63, 64),
    "yohanes": (62, 63, 64),
}

_PLAIN_REF_ALT = "|".join(
    re.escape(a)
    for a in sorted(
        set(PLAIN_BOOK_ALIASES) | set(PLAIN_NUMBERED_ALIASES),
        key=lambda x: (-len(x), x),
    )
)
PLAIN_REF_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:(?P<num>[123])(?:\.\s*|\s*))?(?P<ab>"
    + _PLAIN_REF_ALT
    + r")(?P<dot>\.?)(?P<sp>\s*)(?P<ch>\d{1,3})\s*:\s*(?P<v>\d{1,3})(?!\d)",
    re.I,
)

# Page 1 cover text hotspots calibrated with pipeline/probe_clicks_sample.py
# (iSilo GUI clicks): text -> target page index.
PAGE1_HOTSPOT_TARGETS = {
    "alkitab versi pemulihan": 1117,
    "kidung suplemen": 101,
    "pelajaran hayat": 1118,
    "buku-buku rohani": 480,
}
INLINE_PAREN_REF_RE = re.compile(r"\((\d{1,3}):(\d{1,3})\)")
INLINE_CONT_RE = re.compile(r"^(\s*[,;]\s*)(\d{1,3})(?::(\d{1,3}))?(?=\s*[;,.)]|\s*$|\n)")


def plain_ref_book(ab: str, dot: str, num, forced_num=None):
    """Return the book number for a plain reference match, or None."""
    ab = (ab or "").lower()
    if ab == "dan" and not dot:
        return None
    if num:
        n = int(num)
        books = PLAIN_NUMBERED_ALIASES.get(ab)
        if books is not None and 1 <= n <= len(books):
            return books[n - 1]
        return None
    if forced_num is not None:
        books = PLAIN_NUMBERED_ALIASES.get(ab)
        if books is not None and 1 <= forced_num <= len(books):
            return books[forced_num - 1]
        return None
    if ab in ("yoh", "yohanes"):
        return 43
    return PLAIN_BOOK_ALIASES.get(ab)


def atomic_write_json(path: Path, obj) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def discover_page_files(pages_dir: Path):
    entries = []
    for path in pages_dir.iterdir():
        if not path.is_file():
            continue
        m = PAGE_FILE_RE.match(path.name)
        if m:
            entries.append((int(m.group(1)), path))
    entries.sort(key=lambda x: x[0])
    if not entries:
        raise FileNotFoundError(f"tidak ada page_*.json di {pages_dir}")
    numbers = [n for n, _ in entries]
    if len(set(numbers)) != len(numbers) or numbers != list(range(1, len(numbers) + 1)):
        raise ValueError("nomor halaman pages_structured tidak berurutan/lengkap")
    return entries


def load_metadata(source_json: Path):
    with open(source_json, encoding="utf-8") as f:
        m = json.load(f)

    page_meta = {}
    for p in m.get("pages") or []:
        idx = p.get("page")
        if not isinstance(idx, int):
            continue
        chapters = []
        for c in p.get("chapters") or []:
            chapters.append(
                {
                    "title": c.get("title"),
                    "kind": c.get("kind"),
                    "number": c.get("number"),
                    "start_line": c.get("start_line"),
                    "end_line": c.get("end_line"),
                    "song_no": c.get("song_no"),
                }
            )
        page_meta[idx] = {
            "group": p.get("group"),
            "title": p.get("title"),
            "chapters": chapters,
            "book_no": p.get("book_no"),
        }

    bible_pages = {}
    book_by_page = {}
    for b in m.get("bible") or []:
        book_no = b.get("book_no")
        page = b.get("page")
        if isinstance(book_no, int) and isinstance(page, int):
            bible_pages[book_no] = page
            book_by_page[page] = book_no

    del m
    gc.collect()
    return page_meta, bible_pages, book_by_page


def reconstruct_lines(page: dict):
    """Reconstruct non-empty/empty line texts from structured block runs."""
    lines = {}
    for b in sorted(page.get("blocks") or [], key=lambda x: (x.get("start_line") or 10**9, x.get("block_index") or 0)):
        if "runs" not in b:
            continue
        sl = b.get("start_line")
        if sl is None:
            continue
        joined = "".join(r.get("text") or "" for r in b.get("runs") or [])
        if joined == "":
            continue
        parts = joined.split("\n")
        if parts and parts[-1] == "":
            parts = parts[:-1]
        for i, part in enumerate(parts):
            lines[sl + i] = part
    return lines


def parse_verse_tokens(lines: dict, sl: int, el: int):
    if sl is None or el is None:
        return []
    if el < sl:
        sl, el = el, sl
    tokens = []
    for li in range(sl, el + 1):
        text = lines.get(li)
        if not text:
            continue
        s = text.lstrip(" \t\u00a0")
        if not s:
            continue
        # Some verses are enclosed in editorial brackets, e.g. Mark 16:9
        # begins with "[9 ...".
        if s[:1] in ("[", "(") and s[1:2].isdigit():
            s = s[1:]
        m = VERSE_LINE_RE.match(s)
        if not m:
            continue
        digits = m.group(1)
        rest = s[m.end():]
        if rest[:1] in (".", ":", "~", ")", "-", "/", ","):
            continue
        # Reject outline/cross-reference lines such as
        # "1 Sam. 16:1-2 Sam. 24:25" or "1 Kor. 15:45".
        if VERSE_CROSSREF_REST_RE.match(rest) or VERSE_BOOK_ABBREV_REST_RE.match(rest):
            continue
        tokens.append((li, digits, rest))
    return tokens


def verse_matches_want(digits: str, rest: str, want: int) -> bool:
    sw = str(want)
    if digits == sw:
        return True
    if len(digits) > len(sw) and digits.startswith(sw):
        # Glued leading footnote marker after the verse number, e.g.
        # "11aTeofilus" (verse 1, note 1a) or "61Keduanya".
        if rest and not rest[0].isspace() and (rest[0].isalpha() or rest[0] in "'\"\u2018\u201c("):
            return True
    return False


def detect_verses(lines: dict, sl: int, el: int):
    tokens = parse_verse_tokens(lines, sl, el)
    accepted = []
    want = 1
    i = 0
    n_tokens = len(tokens)
    while i < n_tokens:
        li, digits, rest = tokens[i]
        if verse_matches_want(digits, rest, want):
            accepted.append((want, li))
            want += 1
            i += 1
            continue
        try:
            num = int(digits)
        except ValueError:
            i += 1
            continue
        if num == want:
            accepted.append((want, li))
            want += 1
            i += 1
            continue
        if num > want:
            # Do not mistake an outline/index token (e.g. the "5" in
            # "Ayat : 5", or "4dan") for a verse when the expected verse
            # follows shortly.
            future_match = any(
                d2.isdigit() and int(d2) == want
                for _, d2, _ in tokens[i + 1:i + 8]
            )
            if future_match:
                i += 1
                continue
            # If the same number appears again shortly (with no larger number
            # in between), the first occurrence is usually a mislabel for the
            # missing verse (e.g. Mark 8:13 printed as 14, then 8:14 printed
            # as 14 again).
            later_same = False
            for _, d2, _ in tokens[i + 1:i + 12]:
                if not d2.isdigit():
                    continue
                v2 = int(d2)
                if v2 == num:
                    later_same = True
                    break
                if v2 > num:
                    break
            if later_same and num <= want + 3:
                accepted.append((want, li))
                want += 1
                i += 1
                continue
            # Allow a clean standalone jump when the source book skips a
            # printed verse label.
            if rest == "" or rest[:1].isspace():
                accepted.append((num, li))
                want = num + 1
                i += 1
                continue
            i += 1
            continue
        # num < want: a repeated label.  If the next new label skips the
        # expected verse, this line is a mislabeled verse for `want`
        # (e.g. Mark 5:20 printed as 19, Mark 3:19 printed as 18).
        if num == want - 1:
            next_new = None
            for _, d2, _ in tokens[i + 1:i + 8]:
                if not d2.isdigit():
                    continue
                v2 = int(d2)
                if v2 >= want:
                    next_new = v2
                    break
            if next_new is not None and next_new > want:
                accepted.append((want, li))
                want += 1
                i += 1
                continue
        i += 1
    return accepted


def find_footnote_start(lines: dict, end_line) -> int:
    max_line = max(lines) if lines else 1
    start = max(1, (end_line or 1) - 3)
    for li in range(start, max_line + 1):
        text = lines.get(li)
        if text and FOOTNOTE_HEAD_RE.match(text):
            return li
    # Fallback: search from the beginning if the end_line boundary is off.
    for li in range(start, max_line + 1):
        text = lines.get(li)
        if text and "catatan kaki" in text.lower():
            return li
    return max(1, end_line or start)


def parse_footnote_label(text: str):
    if not text:
        return None
    s = text.lstrip(" \t\u00a0").rstrip()
    if not s:
        return None
    # A continuation line such as "1Kor. 10:8" is a cross-reference, not a
    # new footnote label.
    if FOOTNOTE_CROSSREF_RE.match(s):
        return None
    m = FOOTNOTE_LABEL_LETTER_RE.match(s)
    if m:
        label = m.group(1)
        rest = s[m.end():].strip()
        return (label, rest)
    m = FOOTNOTE_LABEL_DIGIT_RE.match(s)
    if m:
        label = m.group(1)
        rest = s[m.end():].strip()
        return (label, rest)
    return None


def analyze_bible_page(page_id: str, page_index: int, meta: dict, lines: dict):
    anchors = []
    verse_by_line = {}
    verse_by_cv = {}
    chapter_anchor_by_num = {}
    footnote_by_line = {}
    footnote_start_line = None
    used_ids = {page_id}

    chapters = meta.get("chapters") or []
    for c in chapters:
        num = c.get("number")
        if num is None:
            continue
        base = f"{page_id}-pasal-{int(num)}"
        aid = base
        k = 2
        while aid in used_ids:
            aid = f"{base}-{k}"
            k += 1
        used_ids.add(aid)
        chapter_anchor_by_num.setdefault(int(num), aid)
        anchors.append(
            {
                "anchor_id": aid,
                "page_id": page_id,
                "page_index": page_index,
                "kind": "bible_chapter",
                "chapter": int(num),
                "line": c.get("start_line"),
                "start_line": c.get("start_line"),
                "end_line": c.get("end_line"),
                "href": "#" + aid,
            }
        )

    for c in chapters:
        num = c.get("number")
        if num is None:
            continue
        num = int(num)
        for verse, li in detect_verses(lines, c.get("start_line"), c.get("end_line")):
            base = f"{page_id}-pasal-{num}-ayat-{verse}"
            aid = base
            k = 2
            while aid in used_ids:
                aid = f"{base}-{k}"
                k += 1
            used_ids.add(aid)
            verse_by_line[li] = aid
            verse_by_cv[(num, verse)] = aid
            anchors.append(
                {
                    "anchor_id": aid,
                    "page_id": page_id,
                    "page_index": page_index,
                    "kind": "verse",
                    "chapter": num,
                    "verse": verse,
                    "line": li,
                    "href": "#" + aid,
                }
            )

    if chapters:
        end_last = chapters[-1].get("end_line")
        footnote_start_line = find_footnote_start(lines, end_last)
        max_line = max(lines) if lines else footnote_start_line
        current_chapter = None
        default_chapter = None
        if chapters[-1].get("number") is not None:
            default_chapter = int(chapters[-1]["number"])
        active_anchor = None
        for li in range(footnote_start_line, max_line + 1):
            text = lines.get(li)
            if not text or not text.strip():
                if active_anchor is not None:
                    footnote_by_line[li] = active_anchor
                continue
            stripped = text.strip()
            pm = CHAPTER_HEAD_RE.match(stripped)
            if pm and len(stripped) <= 25:
                current_chapter = int(pm.group(1))
                active_anchor = None
                continue
            if FOOTNOTE_HEAD_RE.match(stripped) or "catatan kaki" in stripped.lower():
                active_anchor = None
                continue
            parsed = parse_footnote_label(text)
            chapter_for_note = current_chapter if current_chapter is not None else default_chapter
            if parsed is not None and chapter_for_note is not None:
                label, _rest = parsed
                base = f"{page_id}-pasal-{chapter_for_note}-catatan-{label}"
                aid = base
                k = 2
                while aid in used_ids:
                    aid = f"{base}-{k}"
                    k += 1
                used_ids.add(aid)
                anchors.append(
                    {
                        "anchor_id": aid,
                        "page_id": page_id,
                        "page_index": page_index,
                        "kind": "footnote",
                        "chapter": chapter_for_note,
                        "label": label,
                        "line": li,
                        "href": "#" + aid,
                    }
                )
                active_anchor = aid
                footnote_by_line[li] = aid
                continue
            if active_anchor is not None:
                footnote_by_line[li] = active_anchor

    return {
        "anchors": anchors,
        "chapter_anchor_by_num": chapter_anchor_by_num,
        "verse_by_line": verse_by_line,
        "verse_by_cv": verse_by_cv,
        "footnote_by_line": footnote_by_line,
        "footnote_start_line": footnote_start_line,
    }


def analyze_other_page(page_id: str, page_index: int, meta: dict):
    anchors = []
    used_ids = {page_id}
    song_anchor_by_song = {}
    chapters = (meta or {}).get("chapters") or []
    for idx, c in enumerate(chapters, 1):
        kind = c.get("kind")
        song_no = c.get("song_no")
        if kind == "song" and song_no is not None:
            suffix = f"kidung-{int(song_no)}"
            aid_kind = "song"
        else:
            suffix = f"bagian-{idx}"
            aid_kind = "section"
        base = f"{page_id}-{suffix}"
        aid = base
        k = 2
        while aid in used_ids:
            aid = f"{base}-{k}"
            k += 1
        used_ids.add(aid)
        if aid_kind == "song":
            song_anchor_by_song.setdefault(int(song_no), aid)
        entry = {
            "anchor_id": aid,
            "page_id": page_id,
            "page_index": page_index,
            "kind": aid_kind,
            "chapter_index": idx,
            "line": c.get("start_line"),
            "start_line": c.get("start_line"),
            "end_line": c.get("end_line"),
            "href": "#" + aid,
        }
        if aid_kind == "song":
            entry["song_no"] = int(song_no)
        if c.get("kind"):
            entry["source_kind"] = c.get("kind")
        anchors.append(entry)
    return {"anchors": anchors, "song_anchor_by_song": song_anchor_by_song}


def analyze_all_pages(entries, page_meta, bible_pages, book_by_page):
    analyses = {}
    global_anchor_ids = set()
    global_anchors = []
    page_chapter_anchors = {}
    page_verse_by_line = {}
    page_footnote_by_line = {}
    page_footnote_start = {}
    song_anchor_by_page_song = {}
    source_totals = collections.Counter()
    title_by_page = {}
    group_by_page = {}

    for n, path in entries:
        with open(path, encoding="utf-8") as f:
            page = json.load(f)
        if page.get("page_index") != n:
            raise ValueError(f"{path}: page_index tidak cocok")
        page_id = f"page-{n:04d}"
        meta = page_meta.get(n)
        page_title = page.get("title")
        page_group = (meta or {}).get("group") or page.get("group")
        if n == 1137 and not page_group:
            page_group = "unresolved_page"
        title_by_page[n] = page_title
        group_by_page[n] = page_group
        if meta is None:
            meta = {"group": page_group, "title": page_title, "chapters": [], "book_no": None}

        lines = reconstruct_lines(page)
        root = {
            "anchor_id": page_id,
            "page_id": page_id,
            "page_index": n,
            "kind": "page",
            "line": 1,
            "href": "#" + page_id,
        }
        if page_group == "alkitab" and meta.get("chapters"):
            info = analyze_bible_page(page_id, n, meta, lines)
            page_chapter_anchors[n] = info["chapter_anchor_by_num"]
            page_verse_by_line[n] = info["verse_by_line"]
            page_footnote_by_line[n] = info["footnote_by_line"]
            page_footnote_start[n] = info["footnote_start_line"]
        else:
            info = analyze_other_page(page_id, n, meta)
            if info.get("song_anchor_by_song"):
                for song_no, aid in info["song_anchor_by_song"].items():
                    song_anchor_by_page_song[(n, song_no)] = aid
        anchors = [root] + info["anchors"]
        analyses[n] = {
            "anchors": anchors,
            "page_group": page_group,
            "page_title": page_title,
            "chapter_anchor_by_num": page_chapter_anchors.get(n, {}),
        }
        for a in anchors:
            aid = a["anchor_id"]
            if aid in global_anchor_ids:
                raise ValueError(f"anchor_id duplikat: {aid}")
            global_anchor_ids.add(aid)
            global_anchors.append(a)
        source_totals["pages"] += 1
        source_totals["runs"] += int(page.get("stats", {}).get("runs") or 0)
        source_totals["is_link"] += int(page.get("stats", {}).get("is_link") or 0)
        source_totals["is_superscript"] += int(page.get("stats", {}).get("is_superscript") or 0)
        source_totals["assets"] += int(page.get("stats", {}).get("assets") or 0)

    return {
        "analyses": analyses,
        "global_anchor_ids": global_anchor_ids,
        "global_anchors": global_anchors,
        "page_verse_by_line": page_verse_by_line,
        "page_footnote_by_line": page_footnote_by_line,
        "page_footnote_start": page_footnote_start,
        "song_anchor_by_page_song": song_anchor_by_page_song,
        "title_by_page": title_by_page,
        "group_by_page": group_by_page,
        "source_totals": source_totals,
    }


class Resolver:
    def __init__(self, anchor_ids, bible_pages, song_anchor_by_page_song, page_meta):
        self.anchor_ids = anchor_ids
        self.bible_pages = bible_pages
        self.song_anchor_by_page_song = song_anchor_by_page_song
        self.page_meta = page_meta
        self.page_to_book = {page: book for book, page in bible_pages.items()}

    def resolve_local(self, book, chapter, verse=None):
        """Resolve a chapter or chapter:verse reference inside one book."""
        hint_anchor = f"pasal-{chapter}" + (f"-ayat-{verse}" if verse is not None else "")
        if not 1 <= book <= 66:
            return self.unresolved("broken", "unknown_book", None, hint_anchor)
        page = self.bible_pages.get(book)
        if page is None:
            return self.unresolved("broken", "missing_target_page", None, hint_anchor)
        if verse is not None:
            aid = f"page-{page:04d}-pasal-{chapter}-ayat-{verse}"
            if aid not in self.anchor_ids:
                return self.unresolved("broken", "missing_verse_anchor", page, hint_anchor)
            return self.resolved(aid, page, hint_anchor)
        aid = f"page-{page:04d}-pasal-{chapter}"
        if aid not in self.anchor_ids:
            return self.unresolved("broken", "missing_chapter_anchor", page, hint_anchor)
        return self.resolved(aid, page, hint_anchor)

    @staticmethod
    def resolved(anchor_id: str, target_page: int, anchor_suffix: str = ""):
        page_id = f"page-{target_page:04d}"
        if not anchor_suffix:
            prefix = page_id + "-"
            anchor_suffix = anchor_id[len(prefix):] if anchor_id.startswith(prefix) else ""
        return {
            "status": "resolved",
            "anchor_id": anchor_id,
            "target_page_index": target_page,
            "target_page_id": page_id,
            "target_anchor": anchor_suffix,
            "classification": None,
            "reason": None,
            "target_page_hint": None,
            "target_anchor_hint": None,
        }

    @staticmethod
    def unresolved(classification, reason, hint_page=None, hint_anchor=None):
        return {
            "status": "unresolved",
            "anchor_id": None,
            "target_page_index": None,
            "target_page_id": None,
            "target_anchor": None,
            "classification": classification,
            "reason": reason,
            "target_page_hint": hint_page,
            "target_anchor_hint": hint_anchor,
        }

    def resolve(self, raw_target: str):
        target = raw_target or ""
        lower = target.lower()
        if lower.startswith(("http://", "https://", "ftp://")):
            return self.unresolved("external", "external_url")

        if target.startswith("bible/"):
            m = re.fullmatch(r"bible/b(\d{1,2})\.html#pasal-(\d+)(?:-ayat-(\d+))?", target)
            if not m:
                return self.unresolved("unmapped", "unrecognized_bible_reference")
            book = int(m.group(1))
            chapter = int(m.group(2))
            verse = int(m.group(3)) if m.group(3) is not None else None
            return self.resolve_local(book, chapter, verse)

        if not lower.startswith("file://") and "#" not in target:
            return self.unresolved("unmapped", "unsupported_scheme")

        decoded = urllib.parse.unquote(target).strip()
        # Some source URLs have a stray trailing quote after the fragment.
        decoded_clean = decoded.rstrip("'\"")
        if "#" in decoded_clean:
            path, fragment = decoded_clean.rsplit("#", 1)
        else:
            path, fragment = decoded_clean, ""
        fragment = fragment.strip().strip("'\"")

        base = posixpath.basename(path.replace("\\", "/"))
        file_book = None
        fb = re.match(r"^(\d{1,2})-", base)
        if fb:
            cand = int(fb.group(1))
            if 1 <= cand <= 66:
                file_book = cand

        mk = re.fullmatch(r"k(\d{1,2})p(\d{1,3})(?:a(\d{1,3}))?", fragment, re.I)
        if mk:
            book = int(mk.group(1))
            chapter = int(mk.group(2))
            verse = int(mk.group(3)) if mk.group(3) is not None else None
            hint_anchor = f"pasal-{chapter}" + (f"-ayat-{verse}" if verse is not None else "")
            if not 1 <= book <= 66:
                return self.unresolved("broken", "unknown_book", None, hint_anchor)
            if file_book is not None and file_book != book:
                page_hint = self.bible_pages.get(book)
                return self.unresolved("ambiguous", "inconsistent_book", page_hint, hint_anchor)
            page = self.bible_pages.get(book)
            if page is None:
                return self.unresolved("broken", "missing_target_page", None, hint_anchor)
            if verse is not None:
                aid = f"page-{page:04d}-pasal-{chapter}-ayat-{verse}"
                if aid not in self.anchor_ids:
                    return self.unresolved("broken", "missing_verse_anchor", page, hint_anchor)
                return self.resolved(aid, page, hint_anchor)
            aid = f"page-{page:04d}-pasal-{chapter}"
            if aid not in self.anchor_ids:
                return self.unresolved("broken", "missing_chapter_anchor", page, hint_anchor)
            return self.resolved(aid, page, hint_anchor)

        ms = re.fullmatch(r"indexs?(\d+)\.htm", base, re.I)
        mss = re.fullmatch(r"s(\d+)", fragment, re.I)
        if ms and mss:
            index_no = int(ms.group(1))
            song_no = int(mss.group(1))
            hint_anchor = f"kidung-{song_no}"
            if not 1 <= index_no <= 10:
                return self.unresolved("broken", "unknown_song_index", None, hint_anchor)
            page = 102 + index_no
            if page not in self.page_meta:
                return self.unresolved("broken", "missing_target_page", page, hint_anchor)
            aid = self.song_anchor_by_page_song.get((page, song_no))
            if aid is None:
                return self.unresolved("broken", "unknown_song", page, hint_anchor)
            return self.resolved(aid, page, hint_anchor)

        if fragment:
            if re.fullmatch(r"k\d+", fragment, re.I):
                return self.unresolved("unmapped", "unsupported_index_anchor", file_book + 1 if file_book else None)
            return self.unresolved(
                "unmapped",
                "unsupported_anchor_pattern",
                file_book + 1 if file_book else None,
            )
        return self.unresolved("unmapped", "unmapped_target", file_book + 1 if file_book else None)


def plan_chapter_index(page: dict, n: int, page_group: str, meta: dict, analysis: dict, book_by_page: dict):
    """Detect the plain numeric chapter index lines on Bible book pages."""
    plan = {}
    if page_group != "alkitab":
        return plan
    chapters = meta.get("chapters") or []
    if not chapters:
        return plan
    starts = [c.get("start_line") for c in chapters if isinstance(c.get("start_line"), int)]
    if not starts:
        return plan
    first_start = min(starts)
    book_no = meta.get("book_no") or book_by_page.get(n)
    if book_no is None:
        return plan

    candidate_runs = []
    token_ints = []
    for b in sorted(page.get("blocks") or [], key=lambda x: (x.get("start_line") or 10**9, x.get("block_index") or 0)):
        sl = b.get("start_line")
        if sl is None or sl >= first_start:
            continue
        for ri, r in enumerate(b.get("runs") or []):
            if r.get("is_link") or r.get("is_superscript"):
                continue
            text = r.get("text") or ""
            if not text.strip():
                continue
            ok = True
            run_tokens = []
            for line in text.split("\n"):
                st = line.strip()
                if not st:
                    continue
                raw_tokens = []
                for chunk in st.split():
                    if not chunk.isdigit():
                        ok = False
                        break
                    # Glued zero-padded chapter numbers, e.g. "0910" -> 09, 10.
                    if len(chunk) > 3 and len(chunk) % 2 == 0:
                        raw_tokens.extend(chunk[i:i + 2] for i in range(0, len(chunk), 2))
                    else:
                        raw_tokens.append(chunk)
                if not ok or not raw_tokens:
                    ok = False
                    break
                run_tokens.extend((int(x), x) for x in raw_tokens)
            if ok and run_tokens:
                candidate_runs.append((b.get("block_index"), ri, run_tokens))
                token_ints.extend(v for v, _ in run_tokens)

    if token_ints != list(range(1, len(chapters) + 1)):
        return plan
    for block_index, ri, run_tokens in candidate_runs:
        plan[(block_index, ri)] = run_tokens
    return plan


def resolve_run_target(resolver: Resolver, raw_target: str):
    return resolver.resolve(raw_target)


def make_link_id_factory(page_index: int):
    seq = [0]

    def next_id():
        seq[0] += 1
        return f"L{page_index:04d}-{seq[0]:04d}"

    return next_id


RESOLVED_LINK_FIELDS = (
    "is_link",
    "raw_target",
    "link_id",
    "target_id",
    "target_page_id",
    "target_page_index",
    "target_anchor",
    "href",
    "resolution",
    "unresolved",
    "detected_by",
    "source_link_id",
    "unresolved_classification",
    "unresolved_reason",
    "target_page_hint",
    "target_anchor_hint",
)


def apply_link_fields(run: dict, *, status: str, resolved_info: dict, raw_target: str,
                      link_id: str, detected_by: str, source_link_id=None):
    run["is_link"] = True
    run["raw_target"] = raw_target
    run["link_id"] = link_id
    run["detected_by"] = detected_by
    if source_link_id:
        run["source_link_id"] = source_link_id
    if status == "resolved":
        aid = resolved_info["anchor_id"]
        run["resolution"] = "resolved"
        run["href"] = "#" + aid
        run["target_id"] = aid
        run["target_page_id"] = resolved_info["target_page_id"]
        run["target_page_index"] = resolved_info["target_page_index"]
        run["target_anchor"] = resolved_info["target_anchor"]
        run["unresolved"] = False
        for k in ("unresolved_classification", "unresolved_reason", "target_page_hint", "target_anchor_hint"):
            run.pop(k, None)
    else:
        run["resolution"] = "unresolved"
        run["href"] = None
        run["target_id"] = None
        run["target_page_id"] = None
        run["target_page_index"] = None
        run["target_anchor"] = None
        run["unresolved"] = True
        run["unresolved_classification"] = resolved_info["classification"]
        run["unresolved_reason"] = resolved_info["reason"]
        if resolved_info.get("target_page_hint") is not None:
            run["target_page_hint"] = resolved_info["target_page_hint"]
        else:
            run.pop("target_page_hint", None)
        if resolved_info.get("target_anchor_hint") is not None:
            run["target_anchor_hint"] = resolved_info["target_anchor_hint"]
        else:
            run.pop("target_anchor_hint", None)


def process_page(n, source_path, resolver, analysis, meta, book_by_page,
                 page_meta, page_verse_by_line, page_footnote_by_line,
                 page_footnote_start, unresolved_entries, counters, reason_counts,
                 classification_counts):
    page_id = f"page-{n:04d}"
    with open(source_path, encoding="utf-8") as f:
        src = json.load(f)
    page_group = analysis["page_group"]
    page_title = analysis["page_title"]
    lines = reconstruct_lines(src)
    index_plan = plan_chapter_index(src, n, page_group, meta, analysis, book_by_page)
    next_link_id = make_link_id_factory(n)
    verse_by_line = page_verse_by_line.get(n, {})
    footnote_by_line = page_footnote_by_line.get(n, {})
    footnote_start = page_footnote_start.get(n)
    is_bible = page_group == "alkitab"

    def record_unresolved(out_run, block_index, line, detected_by):
        counters["unresolved_links"] += 1
        reason = out_run.get("unresolved_reason")
        classification = out_run.get("unresolved_classification")
        reason_counts[reason] += 1
        classification_counts[classification] += 1
        counters["unresolved_by_source:" + detected_by] += 1
        entry = {
            "link_id": out_run.get("link_id"),
            "page_index": n,
            "page_id": page_id,
            "text": out_run.get("text"),
            "raw_target": out_run.get("raw_target"),
            "block_index": block_index,
            "line": line,
            "detected_by": detected_by,
            "classification": classification,
            "reason": reason,
        }
        for k in ("target_page_hint", "target_anchor_hint"):
            if out_run.get(k) is not None:
                entry[k] = out_run[k]
        unresolved_entries.append(entry)

    def register_link(out_run, status, info, raw_target, detected_by, source_link_id,
                      block_index, line):
        lid = next_link_id()
        apply_link_fields(
            out_run,
            status=status,
            resolved_info=info,
            raw_target=raw_target,
            link_id=lid,
            detected_by=detected_by,
            source_link_id=source_link_id,
        )
        if status == "resolved":
            counters["links_resolved"] += 1
            counters["resolved_by_source:" + detected_by] += 1
        else:
            record_unresolved(out_run, block_index, line, detected_by)
        counters["links_detected"] += 1

    def copy_run(run):
        out = dict(run)
        return out

    out_blocks = []
    source_runs = 0
    output_runs_count = 0
    page_book = meta.get("book_no") or book_by_page.get(n)
    for b in sorted(src.get("blocks") or [], key=lambda x: x.get("block_index") or 0):
        out_runs = []
        block_index = b.get("block_index")
        block_start_line = b.get("start_line")
        line_offset = 0
        prev_nonws_text = None
        prev_nonws_was_link = False
        last_ref_book = None
        pending_sup_ri = None
        pending_sup_num = None
        runs = b.get("runs") or []
        for ri, run in enumerate(runs):
            source_runs += 1
            text = run.get("text") or ""
            run_line = (block_start_line + line_offset) if block_start_line is not None else None
            if (
                n == 1
                and not run.get("is_link")
                and not run.get("is_superscript")
                and re.sub(r"\s+", " ", text).strip().lower() in PAGE1_HOTSPOT_TARGETS
            ):
                target_page = PAGE1_HOTSPOT_TARGETS[re.sub(r"\s+", " ", text).strip().lower()]
                target_anchor = f"page-{target_page:04d}"
                out_run = copy_run(run)
                if target_anchor in resolver.anchor_ids:
                    info = Resolver.resolved(target_anchor, target_page)
                    register_link(
                        out_run, "resolved", info, f"#{target_anchor}",
                        "hotspot_overlay", None, block_index, run_line,
                    )
                out_runs.append(out_run)
                line_offset += text.count("\n")
                if text.strip():
                    prev_nonws_text = text
                    prev_nonws_was_link = bool(out_run.get("is_link"))
                continue

            # 1) Chapter index numeric token splitting.
            if (block_index, ri) in index_plan:
                tokens_plan = index_plan[(block_index, ri)]
                ti = 0
                pos = 0
                plain_start = 0
                produced_any_token = False
                book_no = meta.get("book_no") or book_by_page.get(n)
                while pos < len(text):
                    matched = False
                    if ti < len(tokens_plan):
                        tok_int, tok_raw = tokens_plan[ti]
                        if text.startswith(tok_raw, pos):
                            if pos > plain_start:
                                seg = copy_run(run)
                                seg["text"] = text[plain_start:pos]
                                seg["is_link"] = False
                                seg["raw_target"] = None
                                out_runs.append(seg)
                            tok_line = (
                                run_line + text[:pos].count("\n")
                                if run_line is not None else None
                            )
                            seg = copy_run(run)
                            seg["text"] = tok_raw
                            raw_target = f"bible/b{book_no:02d}.html#pasal-{tok_int}"
                            info = resolver.resolve(raw_target)
                            register_link(
                                seg,
                                info["status"],
                                info,
                                raw_target,
                                "chapter_index",
                                None,
                                block_index,
                                tok_line,
                            )
                            out_runs.append(seg)
                            produced_any_token = True
                            ti += 1
                            pos += len(tok_raw)
                            plain_start = pos
                            matched = True
                    if not matched:
                        pos += 1
                if plain_start < len(text):
                    seg = copy_run(run)
                    seg["text"] = text[plain_start:]
                    seg["is_link"] = False
                    seg["raw_target"] = None
                    out_runs.append(seg)
                line_offset += text.count("\n")
                if text.strip():
                    prev_nonws_text = text
                    prev_nonws_was_link = produced_any_token
                continue

            source_is_link = bool(run.get("is_link"))
            source_link_id = run.get("link_id")
            is_sup = bool(run.get("is_superscript"))

            # 2) Original is_link runs, plus detected cross-book continuations
            #    and superscript references.
            if source_is_link:
                raw_target = run.get("raw_target") or ""
                info = resolver.resolve(raw_target)
                out_run = copy_run(run)
                register_link(
                    out_run,
                    info["status"],
                    info,
                    raw_target,
                    "source_is_link",
                    source_link_id,
                    block_index,
                    run_line,
                )
                if info.get("status") == "resolved":
                    linked_book = resolver.page_to_book.get(info.get("target_page_index"))
                    if linked_book is not None:
                        last_ref_book = linked_book
                out_runs.append(out_run)
            elif is_sup and is_bible:
                # Verse-number superscripts in the body map to verse anchors;
                # superscript label runs in the footnote section map to the
                # active footnote anchor.
                anchor_id = None
                if footnote_start is not None and run_line is not None and run_line >= footnote_start:
                    anchor_id = footnote_by_line.get(run_line)
                    detected = "superscript_footnote"
                else:
                    anchor_id = verse_by_line.get(run_line) if run_line is not None else None
                    detected = "superscript_verse"
                if anchor_id is not None:
                    out_run = copy_run(run)
                    raw_target = "#" + anchor_id
                    if anchor_id in resolver.anchor_ids:
                        info = Resolver.resolved(anchor_id, n)
                        # Resolve anchored page from the anchor id itself.
                        info["target_page_index"] = n
                        info["target_page_id"] = page_id
                    else:
                        info = Resolver.unresolved("broken", "missing_anchor_hint", n, anchor_id)
                    register_link(
                        out_run, info["status"], info, raw_target, detected,
                        None, block_index, run_line,
                    )
                    out_runs.append(out_run)
                else:
                    out_run = copy_run(run)
                    out_runs.append(out_run)
            elif is_sup and not is_bible:
                # In the library/lesson books a leading superscript digit is
                # the book number in a cross-book reference (e.g. 1 Kor.);
                # attach it to the following link run's target, or to a
                # following plain reference (e.g. "2 Timotius 2:21").
                sup_txt = (text or "").strip()
                next_run = None
                next_rj = None
                for rj in range(ri + 1, len(runs)):
                    cand = runs[rj]
                    if (cand.get("text") or "").strip():
                        next_run = cand
                        next_rj = rj
                        break
                out_run = copy_run(run)
                mapped = False
                if next_run is not None and re.fullmatch(r"\d{1,2}", sup_txt):
                    if next_run.get("is_link"):
                        raw_target = next_run.get("raw_target") or ""
                        info = resolver.resolve(raw_target)
                        register_link(
                            out_run, info["status"], info, raw_target,
                            "superscript_book_number", None, block_index, run_line,
                        )
                        mapped = True
                    elif (
                        not next_run.get("is_superscript")
                        and len(sup_txt) == 1
                        and sup_txt in "123"
                    ):
                        ntext = next_run.get("text") or ""
                        lead = len(ntext) - len(ntext.lstrip(" \t\u00a0"))
                        m = PLAIN_REF_RE.match(ntext, lead)
                        if m and not m.group("num"):
                            book_no = plain_ref_book(
                                m.group("ab"), bool(m.group("dot")),
                                None, int(sup_txt),
                            )
                            if book_no is not None:
                                chapter = int(m.group("ch"))
                                raw_target = f"bible/b{book_no:02d}.html#pasal-{chapter}"
                                info = resolver.resolve(raw_target)
                                register_link(
                                    out_run, info["status"], info, raw_target,
                                    "superscript_book_number", None, block_index, run_line,
                                )
                                mapped = True
                                pending_sup_ri = next_rj
                                pending_sup_num = int(sup_txt)
                if not mapped:
                    out_run = copy_run(run)
                out_runs.append(out_run)
            else:
                # Plain run: detect calibrated inline reference patterns first
                # (parenthesized local verse refs and comma/semicolon
                # continuation after a linked reference), then the legacy
                # cross-book / standalone plain reference rules.
                local_handled = False
                if page_book is not None and INLINE_PAREN_REF_RE.search(text):
                    pos = 0
                    matched_any = False
                    for pm in INLINE_PAREN_REF_RE.finditer(text):
                        ch_n = int(pm.group(1))
                        v_n = int(pm.group(2))
                        info = resolver.resolve_local(int(page_book), ch_n, v_n)
                        if info.get("status") != "resolved":
                            continue
                        link_start, link_end = pm.start(1), pm.end(2)
                        if link_start > pos:
                            plain_seg = copy_run(run)
                            plain_seg["text"] = text[pos:link_start]
                            plain_seg["is_link"] = False
                            plain_seg["raw_target"] = None
                            out_runs.append(plain_seg)
                        seg = copy_run(run)
                        seg["text"] = text[link_start:link_end]
                        ref_line = (
                            run_line + text[:link_start].count("\n")
                            if run_line is not None else None
                        )
                        register_link(
                            seg, "resolved", info,
                            f"bible/b{int(page_book):02d}.html#pasal-{ch_n}-ayat-{v_n}",
                            "inline_local_reference", None, block_index, ref_line,
                        )
                        out_runs.append(seg)
                        matched_any = True
                        pos = link_end
                    if matched_any:
                        if pos < len(text):
                            tail_seg = copy_run(run)
                            tail_seg["text"] = text[pos:]
                            tail_seg["is_link"] = False
                            tail_seg["raw_target"] = None
                            out_runs.append(tail_seg)
                        local_handled = True
                if not local_handled and last_ref_book is not None:
                    cm = INLINE_CONT_RE.match(text)
                    if cm:
                        ch_n = int(cm.group(2))
                        v_n = int(cm.group(3)) if cm.group(3) is not None else None
                        info = resolver.resolve_local(last_ref_book, ch_n, v_n)
                        if info.get("status") == "resolved":
                            link_end = cm.end(3) if cm.group(3) is not None else cm.end(2)
                            if cm.start(2) > 0:
                                prefix_seg = copy_run(run)
                                prefix_seg["text"] = text[:cm.start(2)]
                                prefix_seg["is_link"] = False
                                prefix_seg["raw_target"] = None
                                out_runs.append(prefix_seg)
                            seg = copy_run(run)
                            seg["text"] = text[cm.start(2):link_end]
                            ref_line = (
                                run_line + text[:cm.start(2)].count("\n")
                                if run_line is not None else None
                            )
                            raw_ref = f"bible/b{last_ref_book:02d}.html#pasal-{ch_n}"
                            if v_n is not None:
                                raw_ref += f"-ayat-{v_n}"
                            register_link(
                                seg, "resolved", info, raw_ref,
                                "inline_continuation", None, block_index, ref_line,
                            )
                            out_runs.append(seg)
                            if link_end < len(text):
                                tail_seg = copy_run(run)
                                tail_seg["text"] = text[link_end:]
                                tail_seg["is_link"] = False
                                tail_seg["raw_target"] = None
                                out_runs.append(tail_seg)
                            local_handled = True
                if local_handled:
                    line_offset += text.count("\n")
                    if text.strip():
                        last_seg = None
                        for seg in reversed(out_runs):
                            if (seg.get("text") or "").strip():
                                last_seg = seg
                                break
                        if last_seg is not None:
                            prev_nonws_text = last_seg.get("text") or ""
                            prev_nonws_was_link = bool(last_seg.get("is_link"))
                    continue
                # Plain run: detect clean cross-book continuation where the
                # leading book digit was consumed by the previous run, and
                # standalone/embedded plain Bible references.
                handled = False
                cont = CROSS_REF_RE.match(text)
                if cont and CROSS_REF_TAIL_RE.match(text[cont.end():]):
                    abbrev = cont.group(1).rstrip(".").lower()
                    digit = None
                    if prev_nonws_text:
                        tail = prev_nonws_text.rstrip()
                        if tail and tail[-1].isdigit():
                            if prev_nonws_was_link:
                                digit = int(tail[-1])
                            elif len(tail) == 1 or not tail[-2].isalnum():
                                digit = int(tail[-1])
                    book_map = NUMBERED_BOOKS.get(abbrev)
                    if prev_nonws_text is not None and digit is not None and book_map is not None:
                        book_no = book_map.get(digit)
                        if book_no is not None:
                            chapter = int(cont.group(2))
                            raw_target = f"bible/b{book_no:02d}.html#pasal-{chapter}"
                            info = resolver.resolve(raw_target)
                            out_run = copy_run(run)
                            register_link(
                                out_run, info["status"], info, raw_target,
                                "cross_book_reference", None, block_index, run_line,
                            )
                            if info.get("status") == "resolved":
                                last_ref_book = book_no
                            out_runs.append(out_run)
                            handled = True
                if not handled:
                    forced_num = pending_sup_num if pending_sup_ri == ri else None
                    if pending_sup_ri is not None and ri >= pending_sup_ri:
                        pending_sup_ri = None
                        pending_sup_num = None
                    lead = len(text) - len(text.lstrip(" \t\u00a0"))
                    pos = 0
                    matched_any = False
                    first_match = True
                    for m in PLAIN_REF_RE.finditer(text):
                        use_forced = (
                            forced_num
                            if (first_match and m.start() == lead)
                            else None
                        )
                        first_match = False
                        book_no = plain_ref_book(
                            m.group("ab"), bool(m.group("dot")),
                            m.group("num"), use_forced,
                        )
                        if book_no is None:
                            continue
                        chapter = int(m.group("ch"))
                        if m.start() > pos:
                            seg = copy_run(run)
                            seg["text"] = text[pos:m.start()]
                            seg["is_link"] = False
                            seg["raw_target"] = None
                            out_runs.append(seg)
                        seg = copy_run(run)
                        seg["text"] = m.group(0)
                        raw_target = f"bible/b{book_no:02d}.html#pasal-{chapter}"
                        info = resolver.resolve(raw_target)
                        ref_line = (
                            run_line + text[:m.start()].count("\n")
                            if run_line is not None else None
                        )
                        register_link(
                            seg, info["status"], info, raw_target,
                            "cross_book_reference", None, block_index, ref_line,
                        )
                        if info.get("status") == "resolved":
                            last_ref_book = book_no
                        out_runs.append(seg)
                        matched_any = True
                        pos = m.end()
                    if pos < len(text):
                        seg = copy_run(run)
                        seg["text"] = text[pos:]
                        seg["is_link"] = False
                        seg["raw_target"] = None
                        out_runs.append(seg)
                    elif not matched_any and pos == 0 and len(text) == 0:
                        out_runs.append(copy_run(run))

            line_offset += text.count("\n")
            if pending_sup_ri is not None and ri >= pending_sup_ri:
                pending_sup_ri = None
                pending_sup_num = None
            if text.strip():
                last_seg = None
                for seg in reversed(out_runs):
                    if (seg.get("text") or "").strip():
                        last_seg = seg
                        break
                if last_seg is not None:
                    prev_nonws_text = last_seg.get("text") or ""
                    prev_nonws_was_link = bool(last_seg.get("is_link"))

        output_runs_count += len(out_runs)
        new_block = {k: v for k, v in b.items() if k != "runs"}
        new_block["runs"] = out_runs
        out_blocks.append(new_block)

    counters["pages"] += 1
    counters["output_runs"] += output_runs_count
    anchors = analysis["anchors"]
    stats = dict(src.get("stats") or {})
    page_linked = sum(1 for blk in out_blocks for r in blk.get("runs", []) if r.get("is_link"))
    page_resolved = sum(
        1 for blk in out_blocks for r in blk.get("runs", [])
        if r.get("is_link") and r.get("resolution") == "resolved"
    )
    page_unresolved = page_linked - page_resolved
    stats.update(
        {
            "runs": sum(len(blk.get("runs", [])) for blk in out_blocks),
            "is_link": page_linked,
            "links_resolved": page_resolved,
            "links_unresolved": page_unresolved,
            "anchors": len(anchors),
        }
    )
    out_page = {
        "page_id": page_id,
        "page_index": n,
        "title": page_title,
        "group": page_group,
        "source_file": f"pages_structured/page_{n:04d}.json",
        "source_content_hash": (src.get("source") or {}).get("content_hash"),
        "source_stats": src.get("stats") or {},
        "stats": stats,
        "anchors": anchors,
        "blocks": out_blocks,
        "assets": src.get("assets") or [],
    }
    if src.get("source"):
        out_page["source"] = src.get("source")
    return out_page


def run_resolver(pages_dir: Path, source_json: Path, corpus_path: Path, unresolved_path: Path):
    entries = discover_page_files(pages_dir)
    page_meta, bible_pages, book_by_page = load_metadata(source_json)

    scan = analyze_all_pages(entries, page_meta, bible_pages, book_by_page)
    resolver = Resolver(
        scan["global_anchor_ids"],
        bible_pages,
        scan["song_anchor_by_page_song"],
        page_meta,
    )

    counters = collections.Counter()
    reason_counts = collections.Counter()
    classification_counts = collections.Counter()
    unresolved_entries = []
    pages_dir_path = pages_dir

    corpus_tmp = corpus_path.with_name(corpus_path.name + ".tmp")
    page_files = dict(entries)
    try:
        with open(corpus_tmp, "w", encoding="utf-8", newline="\n") as out:
            out.write("{")
            out.write('"schema_version":%d,' % SCHEMA_VERSION)
            out.write('"corpus_id":"isilo-corpus-locked",')
            out.write('"generated_by":"resolve_corpus.py",')
            out.write('"page_count":%d,' % len(entries))
            out.write('"page_id_format":"page-{page_index:04d}",')
            out.write('"anchor_id_format":"page-{page_index:04d}-<anchor>",')
            out.write('"link_href_format":"#<anchor_id>",')
            out.write('"source":"pages_structured/page_*.json",')
            out.write('"anchors":[')
            for ai, a in enumerate(scan["global_anchors"]):
                if ai:
                    out.write(",")
                out.write(json.dumps(a, ensure_ascii=False, separators=(",", ":")))
            out.write('],"pages":[')

            for pi, (n, path) in enumerate(entries):
                meta = page_meta.get(n) or {
                    "group": scan["group_by_page"].get(n),
                    "title": scan["title_by_page"].get(n),
                    "chapters": [],
                    "book_no": book_by_page.get(n),
                }
                page_out = process_page(
                    n,
                    path,
                    resolver,
                    scan["analyses"][n],
                    meta,
                    book_by_page,
                    page_meta,
                    scan["page_verse_by_line"],
                    scan["page_footnote_by_line"],
                    scan["page_footnote_start"],
                    unresolved_entries,
                    counters,
                    reason_counts,
                    classification_counts,
                )
                if pi:
                    out.write(",")
                out.write(json.dumps(page_out, ensure_ascii=False, separators=(",", ":")))
                if (pi + 1) % 100 == 0:
                    print(f"processed {pi + 1}/{len(entries)} pages", file=sys.stderr)

            out.write('],"summary":')
            summary = {
                "pages": len(entries),
                "unique_page_ids": len(entries),
                "anchors": len(scan["global_anchors"]),
                "unique_anchor_ids": len(scan["global_anchor_ids"]),
                "duplicate_anchor_ids": 0,
                "pages_processed": counters.get("pages", 0),
                "links_detected": counters["links_detected"],
                "links_resolved": counters["links_resolved"],
                "unresolved_links": counters["unresolved_links"],
                "output_runs": counters.get("output_runs", 0),
                "resolved_by_source": {
                    k.split(":", 1)[1]: v
                    for k, v in sorted(counters.items())
                    if k.startswith("resolved_by_source:")
                },
                "unresolved_by_source": {
                    k.split(":", 1)[1]: v
                    for k, v in sorted(counters.items())
                    if k.startswith("unresolved_by_source:")
                },
            }
            out.write(json.dumps(summary, ensure_ascii=False, separators=(",", ":")))
            out.write("}\n")
            out.flush()
            os.fsync(out.fileno())
        os.replace(corpus_tmp, corpus_path)
    except Exception:
        if corpus_tmp.exists():
            corpus_tmp.unlink()
        raise

    unresolved_entries.sort(
        key=lambda e: (e["page_index"], e.get("block_index") or 0, e.get("line") or 0, e.get("link_id") or "")
    )
    unresolved_document = {
        "schema_version": SCHEMA_VERSION,
        "generated_by": "resolve_corpus.py",
        "summary": {
            "total_pages": len(entries),
            "links_detected": counters["links_detected"],
            "links_resolved": counters["links_resolved"],
            "unresolved_links": counters["unresolved_links"],
            "unresolved_by_classification": dict(sorted(classification_counts.items())),
            "unresolved_by_reason": dict(sorted(reason_counts.items())),
            "unresolved_by_source": {
                k.split(":", 1)[1]: v
                for k, v in sorted(counters.items())
                if k.startswith("unresolved_by_source:")
            },
        },
        "unresolved_links": unresolved_entries,
    }
    atomic_write_json(unresolved_path, unresolved_document)

    print(f"pages={len(entries)}")
    print(f"links_resolved={counters['links_resolved']}")
    print(f"unresolved_links={counters['unresolved_links']}")
    return {
        "pages": len(entries),
        "links_resolved": counters["links_resolved"],
        "unresolved_links": counters["unresolved_links"],
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pages-dir", type=Path, default=DEFAULT_PAGES_DIR)
    parser.add_argument("--source-json", type=Path, default=DEFAULT_SOURCE_JSON)
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    parser.add_argument("--unresolved", type=Path, default=DEFAULT_UNRESOLVED)
    args = parser.parse_args(argv)
    run_resolver(args.pages_dir, args.source_json, args.corpus, args.unresolved)


if __name__ == "__main__":
    main()
