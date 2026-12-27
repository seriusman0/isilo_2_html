"""Bible-page layout and inline footnote-marker linking for the iSilo renderer.

This module is shared by ``render_isilo_html.py`` (to build the HTML for the 66
``group == "alkitab"`` pages) and ``verify_parity.py`` (to compute the expected
synthetic link/sup counts).  It contains:

  * line splitting of corpus blocks (one block may contain many ``\\n`` lines);
  * classification of Bible lines into centred headings and justified
    paragraphs (verses and footnotes);
  * mapping of footnote anchors to ``(chapter, verse)`` contexts;
  * a scanner that finds inline footnote markers in verse text (``1Bumi``,
    ``2abelum``, ``bHezron``, ``aSealtiel``, trailing markers, groups, ...)
    and turns them into link atoms pointing at the matching footnote anchor.

Nothing here writes files; all functions are pure with respect to the corpus.
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict

SOFT = "\u00ad"
OPEN_QUOTES = "\u201c\u201d\"'\u2018\u2019([{\u00ab"
CLOSE_PUNCT = ".,;:!?)]}\u201d\"\u2019\u2026"
WORD_CHARS = "A-Za-z\u00c0-\u024f" + SOFT
WORD_RUN_RE = re.compile("[" + WORD_CHARS + "]+")
WORD_HYPHEN_RE = re.compile("[" + WORD_CHARS + "]+(?:-[" + WORD_CHARS + "]+)*")

BOOK_ABBR = {
    "kej", "kel", "im", "bil", "ul", "yos", "hak", "rut", "1sam", "2sam", "1raj", "2raj",
    "1taw", "2taw", "ezr", "neh", "est", "ayb", "mzm", "ams", "pkh", "kid", "yes", "yer",
    "rat", "yeh", "dan", "hos", "yl", "am", "ob", "yun", "mi", "na", "hab", "zef", "hag",
    "zak", "mal", "mat", "mrk", "luk", "yoh", "kis", "rm", "1kor", "2kor", "gal", "ef",
    "flp", "kol", "1tes", "2tes", "1tim", "2tim", "tit", "flm", "ibr", "yak", "1ptr", "2ptr",
    "1yoh", "2yoh", "3yoh", "yud", "why", "mzm", "ayb", "ams", "pkh", "kid",
}

# --------------------------------------------------------------------------
# Line splitting
# --------------------------------------------------------------------------

def split_block_lines(block):
    """Split one corpus block into visual lines.

    Returns a list of ``(line_no, segs)`` where ``segs`` is a list of
    ``(run, text_part)`` pairs.  ``line_no`` follows the corpus line cursor
    (block.start_line incremented on every newline), mirroring the anchor
    placement used by the original renderer.  Empty lines are preserved.
    """
    sl = block.get("start_line")
    ln = sl if isinstance(sl, int) else None
    lines = []
    cur = []
    for run in block.get("runs") or []:
        parts = (run.get("text") or "").split("\n")
        for i, part in enumerate(parts):
            if part:
                cur.append((run, part))
            if i < len(parts) - 1:
                lines.append((ln, cur))
                cur = []
                if ln is not None:
                    ln += 1
    if cur or not lines:
        lines.append((ln, cur))
    return lines


def page_block_lines(page):
    """Return ``[(block, [(line_no, segs), ...]), ...]`` in block order."""
    out = []
    for block in sorted(page.get("blocks") or [], key=lambda b: b.get("block_index") or 0):
        out.append((block, split_block_lines(block)))
    return out


def line_text(segs):
    return "".join(t for _r, t in segs)


def norm_space(text):
    return (text or "").replace("\xa0", " ")


# --------------------------------------------------------------------------
# Vocabulary (used only to disambiguate marker/marker+letter splits)
# --------------------------------------------------------------------------

def build_vocab(corpus):
    vocab = Counter()
    for page in corpus.get("pages") or []:
        for block in page.get("blocks") or []:
            for run in block.get("runs") or []:
                text = run.get("text") or ""
                if not text:
                    continue
                for w in WORD_RUN_RE.findall(text):
                    w = w.replace(SOFT, "").lower()
                    if w:
                        vocab[w] += 1
    return vocab


def vocab_lookup(vocab, word):
    w = word.replace(SOFT, "").lower()
    n = vocab.get(w, 0)
    if not n and "-" in w:
        first = w.split("-", 1)[0]
        n = vocab.get(first, 0)
    return n


# --------------------------------------------------------------------------
# Line classification
# --------------------------------------------------------------------------

_RANGE_ITEM = r"(?:\d+:)?\d+[a-z]?(?:\s*[-\u2013\u2014]\s*(?:\d+:)?\d+[a-z]?)?"
RANGE_FULL_RE = re.compile(
    r"^(?:ay\.\s*)?\d+:\d+[a-z]?(?:\s*[-\u2013\u2014]\s*(?:\d+:)?\d+[a-z]?)?"
    r"(?:\s*[,;]\s*" + _RANGE_ITEM + r")*[,;]?$"
)
RANGE_AY_RE = re.compile(
    r"^ay\.\s*\d+[a-z]?(?:\s*[-\u2013\u2014]\s*\d+[a-z]?)?"
    r"(?:\s*[,;]\s*\d+[a-z]?(?:\s*[-\u2013\u2014]\s*\d+[a-z]?)?)*[,;]?$"
)
NAV_NUMS_RE = re.compile(r"^[:~,\s]*\d+(?:\s*[~,]\s*\d+)*[~,\s]*$")
SPECIAL_HEAD_RE = re.compile(
    r"^(?:PASAL|Pasal)\s*:?\s*\d*$"
    r"|^Ayat\b\s*:?\s*(?:\d+(?:\s*[~,]\s*\d+)*)?$"
    r"|^MAZMUR\s+\d+$"
    r"|^Mazmur\s+\d+(?:\s*[\u2013\u2014-]\s*\d+)?$"
    r"|^Hari\s+\w+.*$"
    r"|^[a-z]\s*\([A-Z][a-z]+\)$"
)
OUTLINE_RE = re.compile(
    r"^(?:"
    r"\(\d{1,3}\)\.?(?:\s|$|[A-Z])"
    r"|\([A-Za-z]\)\.?(?:\s|$|[A-Z])"
    r"|[A-Z]{1,4}\s*[.)](?:\s|$|[A-Z])"
    r"|[IVXLC]{1,5}\s*[.)](?:\s|$|[A-Z])"
    r"|[a-z][.)](?:\s|$|[A-Z])"
    r"|\d{1,3}\s*[.)](?:\s|$|[A-Z])"
    r")"
)
CATATAN_RE = re.compile(r"^(?:Catatan|Cacatan)\s+Kak\w*")
FOOT_HEAD_RE = re.compile(r"^(?:PASAL|Pasal)\s+\d+$")


def classify_special(text, block_type=None):
    """Classify a non-verse, non-empty body/footnote line.

    Returns one of ``"range"``, ``"nav"``, ``"pasal"``, ``"outline"``,
    ``"block_heading"`` or ``None`` (plain text).
    """
    if block_type == "heading":
        return "block_heading"
    s = norm_space(text).strip()
    if not s:
        return None
    if RANGE_FULL_RE.match(s) or RANGE_AY_RE.match(s):
        return "range"
    if NAV_NUMS_RE.match(s) or re.match(r"^\d+(?:\s+\d+){1,}$", s):
        return "nav"
    if SPECIAL_HEAD_RE.match(s):
        return "pasal"
    if CATATAN_RE.match(s):
        return "catatan"
    if OUTLINE_RE.match(s) and len(s) < 260:
        return "outline"
    return None


def analyze_bible_page(page):
    """Classify every line of a Bible page.

    Returns a dict with:
      ``entries``: ordered list of line entries (one per visual line):
          {line, segs, text, block, block_type, region, special, role, verse}
        where role is one of:
          ``center``      - centred line (intro, heading, range, nav, ...)
          ``blank``       - blank line
          ``verse_start`` - first line of a verse paragraph (has verse anchor)
          ``verse_cont``  - continuation line of a verse paragraph
          ``foot_start``  - first line of a footnote paragraph
          ``foot_cont``   - continuation line of a footnote paragraph
      ``verse_lines``: set of body line numbers of verse text (for scanning)
    """
    raw = []
    for block, blines in page_block_lines(page):
        for line_no, segs in blines:
            text = line_text(segs)
            raw.append({
                "line": line_no,
                "segs": segs,
                "text": text,
                "block": block,
                "block_type": block.get("type") or "paragraph",
            })

    anchors = page.get("anchors") or []
    chapter_anchors = sorted(
        [a for a in anchors if a.get("kind") == "bible_chapter" and isinstance(a.get("line"), int)],
        key=lambda a: a["line"],
    )
    verse_anchors = sorted(
        [a for a in anchors if a.get("kind") == "verse" and isinstance(a.get("line"), int)],
        key=lambda a: a["line"],
    )
    foot_anchors = sorted(
        [a for a in anchors if a.get("kind") == "footnote" and isinstance(a.get("line"), int)],
        key=lambda a: a["line"],
    )
    verse_by_line = {}
    for a in verse_anchors:
        verse_by_line.setdefault(a["line"], a)
    foot_by_line = {}
    for a in foot_anchors:
        foot_by_line.setdefault(a["line"], a)

    first_chapter_line = chapter_anchors[0]["line"] if chapter_anchors else None
    fn_start = foot_anchors[0]["line"] if foot_anchors else None
    for e in raw:
        if e["line"] is not None and CATATAN_RE.match(norm_space(e["text"]).strip()):
            fn_start = e["line"] if fn_start is None else min(fn_start, e["line"])

    entries = []
    for e in raw:
        ln = e["line"]
        e["special"] = classify_special(e["text"], e["block_type"])
        e["is_blank"] = not e["text"].strip()
        e["in_foot_anchor"] = ln in foot_by_line
        e["in_verse_anchor"] = ln in verse_by_line
        if first_chapter_line is None or ln is None or ln < first_chapter_line:
            e["region"] = "intro"
        elif fn_start is not None and ln >= fn_start:
            e["region"] = "footnote"
        else:
            e["region"] = "body"
        entries.append(e)

    # ---- footnote region roles ----
    first_foot_anchor_line = foot_anchors[0]["line"] if foot_anchors else None
    for e in entries:
        if e["region"] != "footnote":
            continue
        ln = e["line"]
        s_txt = norm_space(e["text"]).strip()
        if e["is_blank"]:
            e["role"] = "blank"
        elif e["in_foot_anchor"]:
            e["role"] = "foot_start"
        elif CATATAN_RE.match(s_txt) or FOOT_HEAD_RE.match(s_txt) \
                or (first_foot_anchor_line is not None and ln is not None and ln < first_foot_anchor_line):
            # "Catatan Kaki", book name before the first note, or repeated
            # "PASAL N" headings that introduce each chapter's notes / cross refs
            e["role"] = "center"
            e["special"] = e["special"] or ("catatan" if CATATAN_RE.match(s_txt) else "pasal")
        else:
            e["role"] = "foot_cont"

    # ---- body roles ----
    body_idx = [i for i, e in enumerate(entries) if e["region"] == "body"]
    for ci in body_idx:
        e = entries[ci]
        if e["is_blank"]:
            e["role"] = "blank"
        elif e["in_verse_anchor"]:
            e["role"] = "verse_start"
        elif e["special"]:
            e["role"] = "center"
        else:
            e["role"] = None

    nonblank = [ci for ci in body_idx if not entries[ci]["is_blank"]]
    i = 0
    while i < len(nonblank):
        e = entries[nonblank[i]]
        if e["role"] is not None:
            i += 1
            continue
        j = i
        while j < len(nonblank) and entries[nonblank[j]]["role"] is None:
            j += 1
        prev = entries[nonblank[i - 1]] if i > 0 else None
        nxt = entries[nonblank[j]] if j < len(nonblank) else None
        center = False
        if prev is None:
            center = True
        elif prev["role"] == "center":
            sp = prev.get("special")
            if sp == "range":
                # after a section range comes verse text; only an outline
                # heading between two ranges stays centred
                if nxt is None or (nxt["role"] == "center" and nxt.get("special") == "range"):
                    center = True
            elif sp in ("outline", "pasal", "nav", "catatan", "block_heading"):
                center = True
        elif prev["role"] == "verse_start":
            # section heading wrapped after the previous verse, directly
            # before the range line of the new section
            if nxt is not None and nxt["role"] == "center" and nxt.get("special") in ("range", "pasal"):
                center = True
        for k in range(i, j):
            entries[nonblank[k]]["role"] = "center" if center else "verse_cont"
        i = j

    # ---- verse context per body line ----
    ch_cursor = 0
    # chapter anchor maps to its 'chapter' value
    for e in entries:
        if e["region"] == "intro":
            e["role"] = "center" if not e["is_blank"] else "blank"
        if e["region"] == "footnote" and e["role"] == "foot_cont":
            e["verse"] = None
    # assign verse context in document order
    cur_ch = None
    cur_v = None
    va_sorted = verse_anchors
    vi = 0
    chap_i = 0
    for e in entries:
        if e["region"] != "body":
            continue
        ln = e["line"]
        if ln is None:
            e["verse"] = None
            continue
        while chap_i < len(chapter_anchors) and chapter_anchors[chap_i]["line"] <= ln:
            cur_ch = chapter_anchors[chap_i].get("chapter")
            chap_i += 1
        while vi < len(va_sorted) and va_sorted[vi]["line"] <= ln:
            cur_v = (va_sorted[vi].get("chapter"), va_sorted[vi].get("verse"))
            vi += 1
        e["verse"] = cur_v if e["role"] in ("verse_start", "verse_cont") else None
        if e["role"] == "verse_start" and e["line"] in verse_by_line:
            a = verse_by_line[e["line"]]
            e["verse"] = (a.get("chapter"), a.get("verse"))
        e["verse_text"] = e["verse"] if e["role"] in ("verse_start", "verse_cont") else None

    return {
        "entries": entries,
        "first_chapter_line": first_chapter_line,
        "fn_start": fn_start,
    }


def group_units(entries):
    """Group classified entries into render units.

    Returns list of units:
      {"type": "center", "entries": [entry]}
      {"type": "paragraph", "kind": "verse"|"footnote", "entries": [entry, ...]}
    Blank entries are dropped (paragraph/heading margins provide the spacing).
    """
    units = []
    cur = None
    for e in entries:
        role = e.get("role")
        if role == "center":
            cur = None
            units.append({"type": "center", "entries": [e]})
        elif role == "verse_start":
            cur = {"type": "paragraph", "kind": "verse", "entries": [e]}
            units.append(cur)
        elif role == "verse_cont":
            if cur is None or cur["type"] != "paragraph" or cur["kind"] != "verse":
                cur = {"type": "paragraph", "kind": "verse", "entries": [e]}
                units.append(cur)
            else:
                cur["entries"].append(e)
        elif role == "foot_start":
            cur = {"type": "paragraph", "kind": "footnote", "entries": [e]}
            units.append(cur)
        elif role == "foot_cont":
            if cur is None or cur["type"] != "paragraph" or cur["kind"] != "footnote":
                cur = {"type": "paragraph", "kind": "footnote", "entries": [e]}
                units.append(cur)
            else:
                cur["entries"].append(e)
        else:
            # blank line separates paragraphs
            if role == "blank":
                cur = None
    return units


# --------------------------------------------------------------------------
# Footnote anchor -> verse context
# --------------------------------------------------------------------------

def is_main_footnote(anchor):
    """True unless the anchor is a ``-2`` duplicate from a repeated section."""
    label = anchor.get("label") or ""
    aid = anchor.get("anchor_id") or ""
    if aid.endswith("-catatan-" + label):
        return True
    if aid.endswith("-catatan-" + label + "-2"):
        return False
    return True


def _page_line_texts(page):
    out = {}
    for block, blines in page_block_lines(page):
        for ln, segs in blines:
            if ln is not None and ln not in out:
                out[ln] = line_text(segs)
    return out


def build_note_contexts(page):
    """Map ``(chapter, verse) -> {"digit": {...}, "letter": {...}, "items": [...]}``.

    Every footnote anchor on the page belongs to notes: numeric labels
    (``{verse}{digits}``, footnotes) go to the digit bucket, letter labels
    (``{verse}{letter}``, cross references) to the letter bucket.  Footnote
    pages may consist of several sections each introduced by a ``PASAL N``
    heading (main notes, then a cross-reference section that restarts at
    chapter 1 and verse 1); the verse cursor restarts at every heading.
    ``-2`` duplicates from a repeated section are ignored.
    """
    anchors = page.get("anchors") or []
    foot = sorted(
        [a for a in anchors if a.get("kind") == "footnote" and is_main_footnote(a)
         and a.get("chapter") is not None and isinstance(a.get("line"), int)],
        key=lambda a: (a.get("line") or 0, a.get("anchor_id") or ""),
    )
    if not foot:
        return {}
    line_texts = _page_line_texts(page)
    section_heads = []
    for ln in sorted(line_texts):
        m = re.match(r"^\s*PASAL\s+(\d+)\s*$", norm_space(line_texts[ln]))
        if m:
            section_heads.append((ln, int(m.group(1))))
    verses_by_chapter = defaultdict(set)
    for a in anchors:
        if a.get("kind") == "verse" and a.get("chapter") is not None and a.get("verse") is not None:
            verses_by_chapter[a["chapter"]].add(int(a["verse"]))

    # group anchors by (chapter, heading-section)
    grouped = defaultdict(list)
    for a in foot:
        ln = a["line"]
        sec = None
        sec_ch = None
        for hln, hch in section_heads:
            if hln <= ln:
                sec = hln
                sec_ch = hch
            else:
                break
        if sec is not None and sec_ch != a.get("chapter"):
            sec = None  # heading of another chapter: keep chapter-wide section
        grouped[(a.get("chapter"), sec)].append(a)

    ctx = {}

    def entry_for(key):
        ent = ctx.get(key)
        if ent is None:
            ent = {"digit": defaultdict(list), "letter": defaultdict(list), "items": []}
            ctx[key] = ent
        return ent

    for (ch, _sec), items in sorted(grouped.items()):
        items.sort(key=lambda a: (a.get("line") or 0, a.get("anchor_id") or ""))
        verses = sorted(verses_by_chapter.get(ch, set()))
        prev = 0
        for a in items:
            label = str(a.get("label") or "")
            cands = []
            for v in verses:
                if v < prev:
                    continue
                p = str(v)
                if label.startswith(p) and len(label) > len(p):
                    cands.append((v, label[len(p):]))
            if not cands:
                continue
            v, suf = max(cands, key=lambda it: len(str(it[0])))
            if suf and suf[0].isdigit() and suf.startswith("0"):
                alt = [it for it in cands if not it[1].startswith("0")]
                if alt:
                    v, suf = max(alt, key=lambda it: len(str(it[0])))
            prev = v
            info = {
                "verse": v,
                "suffix": suf,
                "label": label,
                "chapter": ch,
                "href": "#" + (a.get("anchor_id") or ""),
                "anchor_id": a.get("anchor_id"),
                "line": a.get("line"),
            }
            ent = entry_for((ch, v))
            ent["items"].append(info)
            if suf[:1].isdigit():
                m = re.match(r"^(\d+)([a-z]?)$", suf)
                if m:
                    lst = ent["digit"][m.group(1)]
                    if not any(it["suffix"] == suf and it["href"] == info["href"] for it in lst):
                        lst.append(info)
                else:
                    m2 = re.match(r"^(\d+)", suf)
                    if m2:
                        ent["digit"][m2.group(1)].append(info)
            else:
                lst = ent["letter"][suf]
                if not any(it["href"] == info["href"] for it in lst):
                    lst.append(info)
    return ctx


def resolve_num(ent, digits, letter=""):
    """Resolve a numeric marker.

    ``digits`` is the note sequence within the verse and ``letter`` an
    optional suffix letter that is ignored unless it matches an exact
    ``digits+letter`` suffix label.  Several body markers may thus point at
    the same footnote anchor (e.g. ``1a`` and ``1b`` -> ``catatan-31``).
    """
    lst = ent["digit"].get(digits)
    if not lst:
        return None
    if letter:
        for it in lst:
            if it["suffix"] == digits + letter:
                return it
    return lst[0]


def resolve_num_strict(ent, digits, letter):
    """Exact suffix match only."""
    lst = ent["digit"].get(digits)
    if not lst:
        return None
    for it in lst:
        if it["suffix"] == digits + letter:
            return it
    return None


def resolve_letter(ent, letter):
    lst = ent["letter"].get(letter)
    return lst[0] if lst else None


# --------------------------------------------------------------------------
# Marker scanner
# --------------------------------------------------------------------------

DIGIT_GROUP_RE = re.compile(r"(\d+[a-z]?)((?:\s*,\s*\d+[a-z]?)*)")
PART_RE = re.compile(r"\d+[a-z]?")
TRAIL_RE = re.compile(r"^(.*\D)(\d+)([a-z]?)$")
HYPHEN_MARK_RE = re.compile(
    r"(-)(\d+)([a-z]?)([" + WORD_CHARS + r"]+)(.*)"
)


def _is_word_char(ch):
    return ch.isalpha() or ch == SOFT


def _word_lookup_parts(word):
    return word.replace(SOFT, "")


def _split_digit_suffix(digits, rest, ent, vocab):
    """Split ``digits`` + ``rest`` (rest starts with a lowercase letter and a
    word follows) into (marker_text, word, remaining, target, kind).

    kind is ``"A"`` when the letter belongs to the word (marker = digits) and
    ``"B"`` when the letter is a suffix of the marker (marker = digits+letter).
    Returns None if no split yields a valid target.
    """
    m = WORD_HYPHEN_RE.match(rest)
    wordA = m.group(0) if m else rest[:1]
    restA = rest[len(wordA):]
    tgtA = resolve_num(ent, digits, "")
    tgtB = None
    wordB = ""
    restB = ""
    if len(rest) >= 2 and rest[0].islower() and _is_word_char(rest[1]):
        mb = WORD_HYPHEN_RE.match(rest, 1)
        wordB = mb.group(0) if mb else rest[1:2]
        restB = rest[1 + len(wordB):]
        tgtB = resolve_num(ent, digits, rest[0])
    if tgtA is None and tgtB is None:
        # no numeric note: the lowercase letter may still be a cross-reference
        if rest[0].islower() and len(rest) >= 2 and _is_word_char(rest[1]):
            let = resolve_letter(ent, rest[0])
            if let is not None and len(_word_lookup_parts(wordB)) >= 2:
                return (rest[0], wordB, restB, let, "L")
        return None
    if tgtA is None:
        return (digits + rest[0], wordB, restB, tgtB, "B")
    if tgtB is None:
        return (digits, wordA, restA, tgtA, "A")
    # both possible: prefer the split whose word is attested
    fa = vocab_lookup(vocab, wordA)
    fb = vocab_lookup(vocab, wordB)
    if fa > 0 and fb == 0:
        return (digits, wordA, restA, tgtA, "A")
    if fb > 0 and fa == 0:
        return (digits + rest[0], wordB, restB, tgtB, "B")
    if fa > 0 and fb > 0:
        if fa <= 3 and fb >= fa * 5:
            return (digits + rest[0], wordB, restB, tgtB, "B")
        if fb <= 3 and fa >= fb * 5:
            return (digits, wordA, restA, tgtA, "A")
        if fb > fa * 3:
            return (digits + rest[0], wordB, restB, tgtB, "B")
        # glued footnote label (same target): prefer the longer real word
        if tgtA["href"] == tgtB["href"]:
            return (digits, wordA, restA, tgtA, "A")
        return (digits, wordA, restA, tgtA, "A")
    # neither word attested: camelCase or distinctive suffix heuristics
    if wordB[:1].isupper():
        return (digits + rest[0], wordB, restB, tgtB, "B")
    if tgtA["href"] != tgtB["href"]:
        # distinct targets and unknown words: prefer the explicit suffix form
        # only when the remaining word is longer than one letter
        if len(_word_lookup_parts(wordB)) >= 3 and not restA[:1].isalpha():
            return (digits + rest[0], wordB, restB, tgtB, "B")
    return (digits, wordA, restA, tgtA, "A")


def _letter_marker_ok(whole, word, vocab):
    """Decide whether ``whole = L + word`` is a letter marker + word.

    Mirrors the validated prototype heuristic: an unknown word formed by
    prefixing a letter to a known word, or two unknown words (camelCase proper
    nouns and source typos such as ``acelakalah``), is treated as a marker.
    """
    if not word or len(_word_lookup_parts(word)) < 2:
        return False
    if not any(ch.isalpha() for ch in word):
        return False
    fw = vocab_lookup(vocab, whole)
    fr = vocab_lookup(vocab, word)
    if fw == 0:
        # unknown as a whole (marker-prefixed words are counted a handful of
        # times in the corpus, or not at all for one-off typos / names)
        return True
    if fr == 0:
        # the bare word is unknown but the whole is common: an ordinary word
        return False
    # Both forms occur: the glued form must be rare (marker-prefixed names
    # repeat a few times across the corpus) or negligible compared with the
    # bare word.
    return fw <= 25 or fw <= fr * 0.05


class MarkerScanner:
    """Scan plain verse text and emit link atoms for footnote markers.

    Atom forms:
      ("t", text)                      plain text
      ("mw", href, marker, word)       leading marker + word (``1Bumi``)
      ("mws", href, marker, word)      standalone letter marker + blank + word
      ("m", href, marker)              marker only (``1`` in ``1, 2Apakah``)
      ("wl", href, word_with_punct)    word (+ punctuation) before a trailing marker
      ("emb", href, pre, marker, post) marker inside a hyphenated token
    """

    def __init__(self, vocab, stats=None):
        self.vocab = vocab
        self.stats = stats if stats is not None else Counter()
        self._text = ""
        self._ent = None
        self._out = []

    def scan(self, text, ent):
        if not text or ent is None:
            return [("t", text or "")]
        self._text = text
        self._ent = ent
        self._out = []
        self._scan_region(0, len(text), allow_leading=True)
        return self._merge(self._split_composites(self._out))

    def _split_composites(self, atoms):
        """Split a glued composite marker ``digits + letter`` (``2cperintah``).

        In the source a footnote superscript and a cross-reference superscript
        can sit side by side before a word: ``2c`` means footnote 2 *and*
        cross-reference c of the same verse.  When the numeric anchor is a
        plain note (no combined ``digits+letter`` label) and a letter anchor
        exists, emit two adjacent markers so both targets stay clickable.
        """
        ent = self._ent
        if ent is None:
            return atoms
        out = []
        for a in atoms:
            kind = a[0]
            if kind == "mw":
                _k, href, marker, word = a
                m = re.match(r"^(\d+)([a-z])$", marker)
                if m:
                    d, letter = m.groups()
                    lst = ent["digit"].get(d) or []
                    it = resolve_letter(ent, letter)
                    exact = any(x["suffix"] == d + letter for x in lst)
                    if it is not None and not exact and any(x["href"] == href for x in lst):
                        out.append(("m", href, d))
                        out.append(("mw", it["href"], letter, word))
                        continue
            elif kind == "m":
                _k, href, marker = a
                m = re.match(r"^(\d+)([a-z])$", marker)
                if m:
                    d, letter = m.groups()
                    lst = ent["digit"].get(d) or []
                    it = resolve_letter(ent, letter)
                    exact = any(x["suffix"] == d + letter for x in lst)
                    if it is not None and not exact and any(x["href"] == href for x in lst):
                        out.append(("m", href, d))
                        out.append(("m", it["href"], letter))
                        continue
            out.append(a)
        return out

    @staticmethod
    def _merge(atoms):
        merged = []
        for a in atoms:
            if a[0] == "t":
                if not a[1]:
                    continue
                if merged and merged[-1][0] == "t":
                    merged[-1] = ("t", merged[-1][1] + a[1])
                else:
                    merged.append(a)
            else:
                merged.append(a)
        return merged

    def _add_text(self, s):
        if s:
            self._out.append(("t", s))

    def _add(self, atom):
        self._out.append(atom)
        self.stats[atom[0]] += 1

    # -- main loop ---------------------------------------------------------
    def _scan_region(self, start, end, allow_leading=True):
        text = self._text
        ent = self._ent
        i = start
        while i < end:
            ch = text[i]
            prev = text[i - 1] if i > 0 else ""
            at_boundary = (i == start) or (
                not _is_word_char(prev) and not prev.isdigit() and prev != "-"
            )
            # leading numeric marker group
            if allow_leading and at_boundary and ch.isdigit():
                consumed = self._try_leading_numeric(i, end)
                if consumed is not None:
                    i = consumed
                    continue
                # marker-only number followed by comma: "1," in "1, 2Apakah"
                m = re.match(r"(\d+[a-z]?),(\s*)", text[i:end])
                if m:
                    part = m.group(1)
                    d = re.match(r"(\d+)", part).group(1)
                    suf = part[len(d):]
                    tgt = resolve_num(ent, d, suf)
                    if tgt is not None:
                        self._add(("m", tgt["href"], part))
                        self._add_text("," + m.group(2))
                        i += m.end()
                        continue
            # leading letter marker (glued or standalone)
            if allow_leading and at_boundary and ch.islower() and ch.isalpha():
                res = self._try_leading_letter(i, end)
                if res is not None:
                    i = res
                    continue
            # token: scan for embedded hyphen / trailing markers
            if _is_word_char(ch) or ch.isdigit():
                j = i
                while j < end and not text[j].isspace():
                    j += 1
                self._scan_token(i, j, allow_leading_hyphen=False)
                i = j
                continue
            if ch == "-" and i + 1 < end and text[i + 1].isdigit() \
                    and prev and _is_word_char(prev):
                # remainder of a token whose leading marker + word was already
                # emitted, e.g. "-2Kasdim." in "1aUr-2Kasdim."
                j = i
                while j < end and not text[j].isspace():
                    j += 1
                self._scan_token(i, j, allow_leading_hyphen=True)
                i = j
                continue
            self._add_text(ch)
            i += 1

    # -- leading numeric markers ------------------------------------------
    def _try_leading_numeric(self, i, end):
        text = self._text
        ent = self._ent
        m = DIGIT_GROUP_RE.match(text, i, end)
        if not m:
            return None
        gtext = m.group(0)
        gend = m.end()
        q = gend
        while q < end and text[q] in OPEN_QUOTES:
            q += 1
        if q >= end or not text[q].isalpha():
            return None
        parts = [(pm.group(0), pm.start(), pm.end()) for pm in PART_RE.finditer(gtext)]
        if not parts:
            return None
        rest = text[q:end]
        resolved = []  # (marker_text, href, word, word_end) for every part
        last_text, _ls, _le = parts[-1]
        has_suffix = len(last_text) > len(re.match(r"\d+", last_text).group(0))
        if has_suffix and i + parts[-1][2] == gend and len(rest) >= 2 \
                and rest[0].islower():
            # ambiguous final suffix letter glued to the word ("2abelum")
            if len(parts) != 1:
                # resolve the earlier parts strictly first
                pre_res = []
                ok = True
                for ptxt, _ps, _pe in parts[:-1]:
                    d = re.match(r"(\d+)", ptxt).group(1)
                    suf = ptxt[len(d):]
                    tgt = resolve_num(ent, d, suf)
                    if tgt is None:
                        ok = False
                        break
                    pre_res.append((ptxt, tgt["href"], "", None))
                if not ok:
                    return None
            else:
                pre_res = []
            d = re.match(r"(\d+)", last_text).group(1)
            suf = last_text[len(d):]
            res = _split_digit_suffix(d, suf + rest, ent, self.vocab)
            if res is None:
                return None
            mtext, word, remaining, tgt, kind = res
            word_end = q + (len(rest) - len(remaining))
            if kind == "L":
                # numeric note absent: keep the digits as plain text and link
                # the letter cross-reference alone
                if pre_res:
                    return None
                self._add_text(d)
                self._add(("mw", tgt["href"], mtext, word))
                return word_end
            if kind == "A":
                mtext = d
            resolved = pre_res + [(mtext, tgt["href"], word, word_end)]
        else:
            ok = True
            resolved = []
            for pi, (ptxt, _ps, _pe) in enumerate(parts):
                d = re.match(r"(\d+)", ptxt).group(1)
                suf = ptxt[len(d):]
                is_last = pi == len(parts) - 1
                tgt = resolve_num(ent, d, suf)
                if tgt is None:
                    ok = False
                    break
                if is_last:
                    wm = WORD_HYPHEN_RE.match(text, q, end)
                    word = wm.group(0) if wm else ""
                    if not word:
                        ok = False
                        break
                    resolved.append((ptxt, tgt["href"], word, q + len(word)))
                else:
                    resolved.append((ptxt, tgt["href"], "", None))
            if not ok or not resolved:
                return None
        # book abbreviation guard (e.g. "2Kor.", "1Tim." in cross references)
        last_word = resolved[-1][2]
        if len(resolved) == 1 and _word_lookup_parts(last_word).lower() in BOOK_ABBR:
            wend = resolved[-1][3]
            if wend < end and text[wend] in ".:":
                return None
        quote_part = text[gend:q]
        if len(resolved) == 1:
            mtext, href, word, word_end = resolved[0]
            self._add(("mw", href, mtext, quote_part + word))
            return word_end
        pos = 0
        for pi, (ptxt, _ps, pe) in enumerate(parts):
            mtext, href, word, word_end = resolved[pi]
            if pi > 0 and _ps > pos:
                self._add_text(gtext[pos:_ps])
            if pi == len(parts) - 1:
                self._add(("mw", href, mtext, quote_part + word))
            else:
                self._add(("m", href, ptxt))
            pos = pe
        return resolved[-1][3]

    # -- leading letter markers -------------------------------------------
    def _try_leading_letter(self, i, end):
        text = self._text
        ent = self._ent
        L = text[i]
        tgt = resolve_letter(ent, L)
        if tgt is None:
            return None
        if i + 1 >= end or not _is_word_char(text[i + 1]):
            # standalone letter marker ("a ", "a\xa0") followed by a word
            if i + 1 < end and (text[i + 1].isspace() or text[i + 1] == "\xa0"):
                k = i + 1
                while k < end and (text[k].isspace() or text[k] == "\xa0"):
                    k += 1
                q = k
                while q < end and text[q] in OPEN_QUOTES:
                    q += 1
                if q < end and text[q].isalpha():
                    wm = WORD_HYPHEN_RE.match(text, q, end)
                    word = wm.group(0) if wm else text[q:q + 1]
                    if len(_word_lookup_parts(word)) >= 2:
                        self._add(("mws", tgt["href"], L, text[i + 1:q] + word))
                        return q + len(word)
            return None
        wm = WORD_HYPHEN_RE.match(text, i, end)
        whole = wm.group(0) if wm else text[i:end]
        word = whole[1:]
        if _letter_marker_ok(whole, word, self.vocab):
            self._add(("mw", tgt["href"], L, word))
            return i + len(whole)
        return None

    # -- embedded / trailing markers inside a token ------------------------
    def _scan_token(self, start, end, allow_leading_hyphen=False):
        text = self._text
        ent = self._ent
        pos = start
        while pos < end:
            ch = text[pos]
            if ch == "-" and (pos > start or allow_leading_hyphen) \
                    and pos > 0 and _is_word_char(text[pos - 1]):
                hm = HYPHEN_MARK_RE.match(text, pos, end)
                if hm:
                    d = hm.group(2)
                    suf = hm.group(3)
                    word = hm.group(4)
                    rest = hm.group(5)
                    tgt = None
                    marker = d
                    post = word
                    if suf:
                        if resolve_num(ent, d, suf) is not None and not word[:1].isupper():
                            tgt = resolve_num(ent, d, suf)
                            marker = d + suf
                        else:
                            tgt = resolve_num(ent, d, "")
                            post = suf + word
                    else:
                        tgt = resolve_num(ent, d, "")
                    if tgt is not None:
                        self._add_text(text[start:pos])
                        self._add(("emb", tgt["href"], "-", marker, post))
                        # scan the remainder recursively (it may contain another marker)
                        if rest:
                            self._scan_token_remainder(rest)
                        return
            pos += 1
        if self._scan_mid_numeric(start, end):
            return
        self._scan_trailing(start, end)

    def _scan_mid_numeric(self, start, end):
        """Marker embedded inside a token: ``kau2pukul``, ``Ia1cdatang``.

        The source prints superscripts in the middle of a word; the token is
        split into ``prefix + digits [+ letter] + word`` and the marker(s) are
        linked before the word.
        """
        text = self._text
        ent = self._ent
        token = text[start:end]
        trail = len(token)
        while trail > 0 and token[trail - 1] in CLOSE_PUNCT:
            trail -= 1
        core = token[:trail]
        tail = token[trail:]
        wc = "[" + WORD_CHARS + "]"
        m = re.match(r"^(" + wc + r"+(?:-" + wc + r"+)*)(\d+)(" + wc + r"+(?:-" + wc + r"+)*)$", core)
        if not m:
            return False
        prefix, digits, rest = m.groups()
        tgtA = resolve_num(ent, digits, "")
        wordA = rest
        tgtB_num = None
        tgtB_let = None
        wordB = ""
        if len(rest) >= 2 and rest[0].islower() and _is_word_char(rest[1]):
            letter = rest[0]
            wordB = rest[1:]
            tgtB_num = resolve_num(ent, digits, letter)
            tgtB_let = resolve_letter(ent, letter)
        usableA = tgtA is not None and len(_word_lookup_parts(wordA)) >= 2
        usableB = (tgtB_num is not None or tgtB_let is not None) \
            and len(_word_lookup_parts(wordB)) >= 2
        if usableB and not usableA:
            chooseB = True
        elif usableA and not usableB:
            chooseB = False
        elif usableA and usableB:
            ca = vocab_lookup(self.vocab, wordA)
            cb = vocab_lookup(self.vocab, wordB)
            if ca < 2:
                ca = 0
            chooseB = cb >= 2 and (ca == 0 or cb >= ca * 3)
        else:
            return False
        self._add_text(prefix)
        if chooseB:
            letter = rest[0]
            if tgtB_num is not None:
                self._add(("mw", tgtB_num["href"], digits + letter, wordB))
            else:
                self._add_text(digits)
                self._add(("mw", tgtB_let["href"], letter, wordB))
        else:
            self._add(("mw", tgtA["href"], digits, wordA))
        if tail:
            self._add_text(tail)
        return True

    def _scan_token_remainder(self, rest_text):
        # rest_text is a token suffix after an embedded marker; re-scan it as
        # text through a lightweight sub-scanner
        sub = MarkerScanner(self.vocab, self.stats)
        atoms = sub.scan(rest_text, self._ent)
        self._out.extend(atoms)

    def _scan_trailing(self, start, end):
        text = self._text
        ent = self._ent
        token = text[start:end]
        lead = 0
        while lead < len(token) and token[lead] in OPEN_QUOTES:
            lead += 1
        trail = len(token)
        while trail > lead and token[trail - 1] in CLOSE_PUNCT:
            trail -= 1
        core = token[lead:trail]
        tail = token[trail:]
        if core:
            tm = TRAIL_RE.match(core)
            if tm and tm.group(1):
                pre, d, suf = tm.group(1), tm.group(2), tm.group(3)
                if pre and not pre[-1].isdigit() and (_is_word_char(pre[-1]) or pre[-1] in CLOSE_PUNCT):
                    tgt = None
                    marker = d
                    extra_tail = ""
                    if suf:
                        tgt = resolve_num(ent, d, suf)
                        if tgt is not None:
                            marker = d + suf
                        else:
                            tgt = resolve_num(ent, d, "")
                            extra_tail = suf
                    else:
                        tgt = resolve_num(ent, d, "")
                    if tgt is not None:
                        e = len(pre)
                        while e > 0 and pre[e - 1] in CLOSE_PUNCT:
                            e -= 1
                        k = e
                        while k > 0 and (_is_word_char(pre[k - 1]) or pre[k - 1] == "-"):
                            k -= 1
                        word = pre[k:e]
                        mid = pre[e:]
                        if word and any(c.isalpha() for c in word):
                            self._add_text(text[start:start + lead] + pre[:k])
                            self._add(("wl", tgt["href"], word + mid))
                            self._add(("m", tgt["href"], marker))
                            if extra_tail or tail:
                                self._add_text(extra_tail + tail)
                            return
        self._add_text(text[start:end])


# --------------------------------------------------------------------------
# Shared per-line scanning helper
# --------------------------------------------------------------------------

def iter_plain_run_atoms(entry, contexts, scanner, keep_prefix=False):
    """Yield ``((line_no, seg_index), atoms)`` for every plain run part of a
    verse-text line, applying the leading plain verse-number strip.

    ``scanner`` must be a ``MarkerScanner`` instance.  With ``keep_prefix``
    the stripped verse number is returned as a leading ``("t", text)`` atom
    so the renderer keeps displaying it.
    """
    verse = entry.get("verse")
    ent = None
    if verse and verse[0] is not None and verse[1] is not None:
        ent = contexts.get((verse[0], verse[1]))
    segs = entry.get("segs") or []
    skip = 0
    if entry.get("role") == "verse_start" and verse and verse[1] is not None and segs:
        first_run = segs[0][0]
        if not first_run.get("is_link") and not first_run.get("is_superscript"):
            prefix = ""
            for run, part in segs:
                if run.get("is_link") or run.get("is_superscript"):
                    break
                prefix += part
            s = str(verse[1])
            if prefix.startswith(s):
                skip = len(s)
    out = []
    for idx, (run, part) in enumerate(segs):
        if run.get("is_link") or run.get("is_superscript"):
            continue
        text = part
        prefix_text = ""
        if skip:
            cut = min(skip, len(text))
            if keep_prefix:
                prefix_text = text[:cut]
            text = text[cut:]
            skip -= cut
            if not text:
                if prefix_text:
                    out.append(((entry.get("line"), idx), [("t", prefix_text)]))
                continue
        atoms = scanner.scan(text, ent)
        if prefix_text:
            atoms = [("t", prefix_text)] + atoms
        out.append(((entry.get("line"), idx), atoms))
    return out


def atom_counts(atom):
    """Return ``(links, sups)`` emitted by one marker atom."""
    kind = atom[0]
    if kind in ("mw", "mws", "m", "emb"):
        return (1, 1)
    if kind == "wl":
        return (1, 0)
    return (0, 0)


def _bible_line_index(page):
    """Aux helpers shared by the nav-link scanner and the verifier."""
    info = analyze_bible_page(page)
    anchors = page.get("anchors") or []
    chapter_anchors = sorted(
        (a["line"], a.get("chapter")) for a in anchors
        if a.get("kind") == "bible_chapter" and isinstance(a.get("line"), int)
        and a.get("chapter") is not None
    )
    verse_targets = {}
    for a in anchors:
        if a.get("kind") == "verse" and a.get("chapter") is not None and a.get("verse") is not None:
            verse_targets.setdefault((a["chapter"], int(a["verse"])), "#" + (a.get("anchor_id") or ""))
    return info, chapter_anchors, verse_targets


def _chapter_for_line(chapter_anchors, line):
    ch = None
    for al, c in chapter_anchors:
        if al <= line:
            ch = c
        else:
            break
    return ch


def scan_page_nav_links(page):
    """Return nav-number links of a Bible page.

    ``{(line, seg_index): [(start, end, number_text, href), ...]}`` for the
    plain ``special == "nav"`` lines (``5~10~15~20~25~30`` or a wrapped single
    number).  Every number is mapped to the verse anchor of the current
    chapter (last ``bible_chapter`` anchor at or before the line).
    """
    info, chapter_anchors, verse_targets = _bible_line_index(page)
    out = {}
    in_ayat = False
    for e in info["entries"]:
        if e.get("line") is None:
            continue
        s_txt = norm_space(e.get("text") or "").strip()
        if not s_txt:
            continue
        is_ayat_label = bool(re.match(r"^Ayat\s*:", s_txt))
        if is_ayat_label:
            in_ayat = True
        is_nav_line = (
            (e.get("special") == "nav" or (is_ayat_label and bool(re.search(r"\d", s_txt))))
            and in_ayat
        )
        if not is_nav_line:
            if not is_ayat_label:
                in_ayat = False
            continue
        chapter = _chapter_for_line(chapter_anchors, e["line"])
        if chapter is None:
            continue
        for idx, (run, part) in enumerate(e.get("segs") or []):
            if run.get("is_link") or run.get("is_superscript"):
                continue
            items = []
            for m in re.finditer(r"\d+", part):
                href = verse_targets.get((chapter, int(m.group(0))))
                if href and href != "#":
                    items.append((m.start(), m.end(), m.group(0), href))
            if items:
                out[(e["line"], idx)] = items
    return out


def page_synthetic_counts(page, vocab, stats=None):
    """Return ``(links, sups)`` of the synthetic links/sups a Bible page adds.

    Used by ``verify_parity.py`` so the parity check expects exactly the
    links/sups that the renderer emits for ``group == "alkitab"`` pages.
    """
    if page.get("group") != "alkitab":
        return (0, 0)
    nav_links = sum(len(v) for v in scan_page_nav_links(page).values())
    links = nav_links
    sups = 0
    for atoms in scan_page_verse_markers(page, vocab, stats).values():
        for a in atoms:
            dl, ds = atom_counts(a)
            links += dl
            sups += ds
    return (links, sups)


def scan_page_verse_markers(page, vocab, stats=None):
    """Return ``{(line_no, seg_index): atoms}`` for every plain part of the
    verse-text lines of a Bible page (same logic as the renderer)."""
    info = analyze_bible_page(page)
    contexts = build_note_contexts(page)
    scanner = MarkerScanner(vocab, stats)
    result = {}
    for e in info["entries"]:
        if e.get("role") not in ("verse_start", "verse_cont"):
            continue
        for key, atoms in iter_plain_run_atoms(e, contexts, scanner):
            result[key] = atoms
    return result
