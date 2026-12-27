#!/usr/bin/env python3
"""Render corpus_locked.json (schema v2) into a paginated iSilo parity reader.

Outputs under --out-dir (default: output/):
  output/viewer.html                 # shell: sidebar + satu halaman aktif
  output/nav_index.json              # indeks sidebar ringan
  output/pages/page-0001.html ...    # satu dokumen HTML per halaman
  output/scripts/viewer.js
  output/scripts/page-runtime.js
  output/styles/isilo-parity.css
  output/assets/*

Tidak ada lagi index.html monolitik.  Viewer memuat halaman aktif saja:
  * http/https : fetch() fragmen <article>, fallback ke iframe bila gagal
  * file://    : iframe langsung (aman dari CORS file lokal) + nav fallback
                 yang tertanam di viewer.html
  * fragment   : #page-XXXX atau #page-XXXX-<anchor> untuk deep-link

Aturan per run tetap sama:
  * is_superscript=true  -> <sup class="ref">...</sup>
  * is_link=true         -> <a class="isilo-link" href="#...">...</a>
  * color                -> preserved inline sebagai style="color:..."
  * is_bold=true         -> preserved dengan data-bold="true"
  * tidak ada overlay/hotspot koordinat (position:absolute, rect overlay,
    kotak gelap): semua tautan inline di aliran teks, termasuk cover Page 1
    yang memakai aset PNG bersih + tautan <a class="isilo-link cover-link">
    terpisah di bawah gambar.

Tautan tetap memakai href="#anchor".  Halaman mandiri maupun viewer memakai
runtime kecil untuk berpindah ke pages/page-XXXX.html saat anchor berada di
halaman lain.  Target di luar batch / unresolved mendapat halaman stub tipis
agar semua href tetap memiliki tujuan yang valid.
"""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import shutil
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bible_layout  # noqa: E402  (shared with verify_parity.py)

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_CORPUS = BASE_DIR / "corpus_locked.json"
DEFAULT_OUT_DIR = BASE_DIR / "output"
DEFAULT_CSS = BASE_DIR / "styles" / "isilo-parity.css"
DEFAULT_SCRIPTS_DIR = BASE_DIR / "scripts"

ALIGN_VALUES = {"left", "center", "right", "justify"}
REQUIRED_SCRIPTS = ("viewer.js", "page-runtime.js")


def esc_text(value) -> str:
    return html.escape("" if value is None else str(value), quote=False)


def esc_attr(value) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def normalize_align(value) -> str:
    value = (value or "left").strip().lower()
    return value if value in ALIGN_VALUES else "left"


def anchor_span(anchor: dict) -> str:
    return (
        f'<span class="isilo-anchor" id="{esc_attr(anchor.get("anchor_id"))}"'
        f' data-anchor-kind="{esc_attr(anchor.get("kind"))}"></span>'
    )


def asset_url_for(path: str, prefix: str = "") -> str:
    norm = (path or "").replace("\\", "/").lstrip("/")
    rel = norm if norm.startswith("assets/") else "assets/" + os.path.basename(norm)
    return prefix + rel


def style_for_run(run: dict) -> str:
    color = run.get("color") or "#000000"
    return f"color:{color}"


def render_link(run: dict, text_html: str, style: str, extra_attrs: str,
                extra_classes: tuple[str, ...] = ()) -> str:
    href = run.get("href")
    unresolved = not (isinstance(href, str) and href.startswith("#") and len(href) > 1)
    if unresolved:
        href = "#page-0000"
    classes = ["isilo-link"]
    if unresolved:
        classes.append("isilo-link-unresolved")
    classes.extend(extra_classes)
    attrs = [
        'class="' + " ".join(classes) + '"',
        f'href="{esc_attr(href)}"',
        f'style="{esc_attr(style)}"',
    ]
    if run.get("link_id"):
        attrs.append(f'data-link-id="{esc_attr(run.get("link_id"))}"')
    if run.get("detected_by"):
        attrs.append(f'data-detected-by="{esc_attr(run.get("detected_by"))}"')
    if run.get("raw_target"):
        attrs.append(f'data-raw-target="{esc_attr(run.get("raw_target"))}"')
    if run.get("href") and run.get("target_id"):
        attrs.append(f'data-target-id="{esc_attr(run.get("target_id"))}"')
    if unresolved:
        attrs.append('data-unresolved="true"')
        if run.get("unresolved_reason"):
            attrs.append(f'data-unresolved-reason="{esc_attr(run.get("unresolved_reason"))}"')
    if extra_attrs:
        attrs.append(extra_attrs.strip())
    return f'<a {" ".join(attrs)}>{text_html}</a>'


def render_run(run: dict, link_classes: tuple[str, ...] = (),
               cover_text: bool = False) -> str:
    text_html = esc_text(run.get("text") or "")
    color = run.get("color") or "#000000"
    if cover_text and str(color).upper() in ("#FFFFFF", "#FFF"):
        # Teks putih dari banner gelap asli tidak terbaca di kanvas putih.
        color = "#111827"
    color_style = f"color:{color}"
    bold_attr = ' data-bold="true"' if run.get("is_bold") else ""
    is_link = bool(run.get("is_link"))
    is_sup = bool(run.get("is_superscript"))

    if is_link:
        link_html = render_link(run, text_html, color_style, bold_attr, link_classes)
        if is_sup:
            return (
                f'<sup class="ref" style="{esc_attr(color_style)}"{bold_attr}>'
                f'{link_html}</sup>'
            )
        return link_html

    if is_sup:
        return (
            f'<sup class="ref" style="{esc_attr(color_style)}"{bold_attr}>'
            f'{text_html}</sup>'
        )
    return (
        f'<span class="isilo-run" style="{esc_attr(color_style)}"{bold_attr}>'
        f'{text_html}</span>'
    )


def block_class(block_type: str) -> str:
    safe = re.sub(r"[^a-z0-9_-]+", "-", (block_type or "paragraph").lower())
    return f"isilo-block block-{safe}"


def render_block(block: dict, anchors_by_line, emitted: set, counters: dict) -> str:
    btype = block.get("type") or "paragraph"
    align = normalize_align(block.get("align"))
    tag = "h2" if btype == "heading" else ("p" if btype == "paragraph" else "div")
    line_cursor = block.get("start_line")
    inner = []

    runs = block.get("runs") or []
    for run in runs:
        if isinstance(line_cursor, int):
            for anchor_line in sorted(k for k in list(anchors_by_line) if k <= line_cursor):
                for anchor in anchors_by_line.pop(anchor_line, []):
                    aid = anchor.get("anchor_id")
                    if aid and aid not in emitted:
                        emitted.add(aid)
                        inner.append(anchor_span(anchor))
                        counters["anchors"] += 1
        inner.append(render_run(run))
        if run.get("is_superscript"):
            counters["superscript"] += 1
        if run.get("is_link"):
            counters["links"] += 1
        if isinstance(line_cursor, int):
            line_cursor += (run.get("text") or "").count("\n")

    if btype == "image" and block.get("asset_ref"):
        return ""

    inner_html = "".join(inner)
    return (
        f'<{tag} class="{block_class(btype)} align-{align}" '
        f'data-block-index="{esc_attr(block.get("block_index"))}" '
        f'data-block-type="{esc_attr(btype)}" '
        f'style="text-align:{align}">{inner_html}</{tag}>\n'
    )


def collect_cover_assets(page: dict):
    """Kumpulkan aset cover unik dalam urutan blok.

    Data rect hanya dipakai di sini (saat build) untuk mendeteksi aset overlay
    yang rect-nya sudah termuat penuh di aset dasar (mis. foto pada banner),
    agar tidak dirender dua kali.  Rect tidak pernah menjadi posisi absolut di
    HTML output.
    """
    asset_meta = {}
    for asset in page.get("assets") or []:
        path = (asset.get("path") or "").replace("\\", "/")
        if path:
            asset_meta[path] = asset
    entries = []
    by_key = {}
    for block in sorted(page.get("blocks") or [], key=lambda b: b.get("block_index") or 0):
        ref = (block.get("asset_ref") or "").replace("\\", "/")
        if not ref:
            continue
        rect = block.get("rect")
        rect_tuple = None
        if isinstance(rect, list) and len(rect) == 4:
            try:
                rect_tuple = tuple(int(v) for v in rect)
            except (TypeError, ValueError):
                rect_tuple = None
        key = (ref, rect_tuple)
        if key in by_key:
            by_key[key]["block_indices"].append(block.get("block_index"))
            continue
        entry = {
            "path": ref,
            "rect": rect_tuple,
            "block_indices": [block.get("block_index")],
            "type": block.get("type") or "banner",
            "asset": asset_meta.get(ref) or {},
        }
        by_key[key] = entry
        entries.append(entry)

    def is_contained(inner, outer) -> bool:
        if not inner or not outer:
            return False
        ix, iy, iw, ih = inner
        ox, oy, ow, oh = outer
        return (
            iw > 0 and ih > 0
            and ix >= ox and iy >= oy
            and ix + iw <= ox + ow and iy + ih <= oy + oh
            and iw * ih < ow * oh
        )

    visible = []
    for entry in entries:
        rect = entry["rect"]
        if rect and any(
            other is not entry and is_contained(rect, other["rect"])
            for other in entries
        ):
            continue
        visible.append(entry)
    return visible


def render_cover_page(page: dict, emitted: set, counters: dict, asset_prefix: str = "") -> str:
    page_id = page.get("page_id")
    page_index = page.get("page_index")
    title = page.get("title") or f"Halaman {page_index}"
    blocks = sorted(page.get("blocks") or [], key=lambda b: b.get("block_index") or 0)
    entries = collect_cover_assets(page)

    top_anchors = []
    for anchor in page.get("anchors") or []:
        if anchor.get("kind") == "page":
            continue
        aid = anchor.get("anchor_id")
        if aid and aid not in emitted:
            emitted.add(aid)
            top_anchors.append(anchor_span(anchor))
            counters["anchors"] += 1

    # Aset gambar bersih dalam aliran normal (tanpa position:absolute, tanpa
    # kotak overlay gelap di atas banner).
    art_parts = []
    for entry in entries:
        asset = entry["asset"]
        src = asset_url_for(entry["path"], asset_prefix)
        block_ids = ",".join(str(bi) for bi in entry["block_indices"])
        art_parts.append(
            f'<img class="cover-asset asset-{esc_attr(entry["type"])}" '
            f'src="{esc_attr(src)}" alt="" draggable="false" '
            f'data-asset-id="{esc_attr(asset.get("asset_id") or "")}" '
            f'data-asset-type="{esc_attr(asset.get("type") or entry["type"])}" '
            f'data-asset-path="{esc_attr(entry["path"])}" '
            f'data-block-indices="{esc_attr(block_ids)}">'
        )
    art_html = (
        '<div class="cover-art">\n  ' + "\n  ".join(art_parts) + "\n</div>\n"
        if art_parts else ""
    )

    # Semua run asli dirender sebagai teks aliran normal di bawah gambar.
    # Tautan baris judul menjadi <a class="isilo-link cover-link"> yang bersih
    # dan bisa diklik; target href tetap berasal dari hasil probe di corpus.
    flow_blocks = []
    for block in blocks:
        runs = block.get("runs") or []
        if not runs:
            continue
        btype = block.get("type") or "paragraph"
        align = normalize_align(block.get("align"))
        run_html = []
        for run in runs:
            run_html.append(render_run(run, link_classes=("cover-link",), cover_text=True))
            if run.get("is_superscript"):
                counters["superscript"] += 1
            if run.get("is_link"):
                counters["links"] += 1
        flow_blocks.append(
            f'<div class="{block_class(btype)} align-{align}" '
            f'data-block-index="{esc_attr(block.get("block_index"))}" '
            f'data-block-type="{esc_attr(btype)}" style="text-align:{align}">'
            + "".join(run_html)
            + "</div>\n"
        )

    return (
        f'<article class="page-section page-cover" id="{esc_attr(page_id)}" '
        f'data-page-id="{esc_attr(page_id)}" data-page-index="{page_index}" '
        f'data-page-group="{esc_attr(page.get("group") or "")}" '
        f'data-title="{esc_attr(title)}">\n'
        f'  <h1 class="sr-only">{esc_text(title)}</h1>\n'
        + "".join(top_anchors)
        + "\n"
        + art_html
        + ('<div class="cover-runs">\n' + "".join(flow_blocks) + "</div>\n" if flow_blocks else "")
        + "</article>\n"
    )


def render_marker_atom(atom: tuple, color_style: str) -> str:
    """Render one synthetic footnote/cross-reference marker atom as inline HTML.

    All atoms stay in normal text flow: no overlay, no absolute positioning.
    A leading marker+word becomes one link whose superscript marker sits
    before the word (``<a class="isilo-link marker-link"><sup class="ref
    marker-ref">2a</sup>belum</a>``); a trailing marker is a superscript inside
    its own link after the linked word.
    """
    style = esc_attr(color_style)
    kind = atom[0]
    if kind in ("mw", "mws"):
        _, href, marker, word = atom
        return (
            f'<a class="isilo-link marker-link" href="{esc_attr(href)}" style="{style}">'
            f'<sup class="ref marker-ref">{esc_text(marker)}</sup>{esc_text(word)}</a>'
        )
    if kind == "m":
        _, href, marker = atom
        return (
            f'<a class="isilo-link marker-link" href="{esc_attr(href)}" style="{style}">'
            f'<sup class="ref marker-ref">{esc_text(marker)}</sup></a>'
        )
    if kind == "wl":
        _, href, word = atom
        return (
            f'<a class="isilo-link marker-link" href="{esc_attr(href)}" style="{style}">'
            f'{esc_text(word)}</a>'
        )
    if kind == "emb":
        _, href, pre, marker, post = atom
        return (
            f'<a class="isilo-link marker-link" href="{esc_attr(href)}" style="{style}">'
            f'{esc_text(pre)}<sup class="ref marker-ref">{esc_text(marker)}</sup>{esc_text(post)}</a>'
        )
    return f'<span class="isilo-run" style="{style}">{esc_text(atom[1] if len(atom) > 1 else "")}</span>'


def render_nav_part(part: str, items, color_style: str) -> str:
    """Render one plain part of a "PASAL N / Ayat : 5~10~15" nav line."""
    style = esc_attr(color_style)
    out = []
    pos = 0
    for start, end, number, href in items:
        if start < pos:
            continue
        if start > pos:
            out.append(f'<span class="isilo-run" style="{style}">{esc_text(part[pos:start])}</span>')
        out.append(
            f'<a class="isilo-link ayat-link" href="{esc_attr(href)}" style="{style}" '
            f'data-ayat-number="{esc_attr(number)}">{esc_text(number)}</a>'
        )
        pos = end
    if pos < len(part):
        out.append(f'<span class="isilo-run" style="{style}">{esc_text(part[pos:])}</span>')
    return "".join(out)


def render_bible_page(page: dict, emitted: set, counters: dict, asset_prefix: str,
                       vocab) -> str:
    """Render one ``group == "alkitab"`` page line by line.

    * heading / intro / outline / range / nav lines are centred;
    * each verse paragraph (verse anchor line + continuation lines) and each
      footnote paragraph becomes one justified ``<p>`` so the text reflows as a
      paragraph instead of breaking per source line;
    * nav numbers ("Ayat : 5~10~15~...") link to the verse anchors;
    * inline footnote/cross-reference markers in verse text are scanned and
      rendered as clickable inline links (``bible_layout.MarkerScanner``).
    """
    page_id = page.get("page_id")
    page_index = page.get("page_index")
    title = page.get("title") or f"Halaman {page_index}"
    anchors = page.get("anchors") or []
    info = bible_layout.analyze_bible_page(page)
    entries = info["entries"]
    contexts = bible_layout.build_note_contexts(page)
    scanner = bible_layout.MarkerScanner(vocab if vocab is not None else Counter())
    nav_links = bible_layout.scan_page_nav_links(page)

    anchors_by_line = defaultdict(list)
    for anchor in anchors:
        if anchor.get("kind") == "page":
            continue
        line = anchor.get("line")
        if isinstance(line, int):
            anchors_by_line[line].append(anchor)
    anchor_lines = sorted(anchors_by_line)
    anchor_pos = 0

    def emit_anchors_upto(line):
        nonlocal anchor_pos
        limit = line if line is not None else 10 ** 9
        out = []
        while anchor_pos < len(anchor_lines) and anchor_lines[anchor_pos] <= limit:
            for anchor in anchors_by_line[anchor_lines[anchor_pos]]:
                aid = anchor.get("anchor_id")
                if aid and aid not in emitted:
                    emitted.add(aid)
                    out.append(anchor_span(anchor))
                    counters["anchors"] += 1
            anchor_pos += 1
        return "".join(out)

    def render_line(e):
        segs = e.get("segs") or []
        if not segs:
            return ""
        line = e.get("line")
        role = e.get("role")
        is_verse = role in ("verse_start", "verse_cont")
        atoms_by_idx = {}
        if is_verse:
            for key, atoms in bible_layout.iter_plain_run_atoms(e, contexts, scanner, keep_prefix=True):
                atoms_by_idx[key[1]] = atoms
        parts = []
        for idx, (run, part) in enumerate(segs):
            if run.get("is_link") or run.get("is_superscript"):
                parts.append(render_run(run))
                if run.get("is_superscript"):
                    counters["superscript"] += 1
                if run.get("is_link"):
                    counters["links"] += 1
                continue
            color_style = style_for_run(run)
            if (line, idx) in nav_links:
                parts.append(render_nav_part(part, nav_links[(line, idx)], color_style))
                counters["links"] += len(nav_links[(line, idx)])
                continue
            if is_verse and idx in atoms_by_idx:
                for atom in atoms_by_idx[idx]:
                    if atom[0] == "t":
                        parts.append(
                            f'<span class="isilo-run" style="{esc_attr(color_style)}">'
                            f'{esc_text(atom[1])}</span>'
                        )
                    else:
                        parts.append(render_marker_atom(atom, color_style))
                        dl, ds = bible_layout.atom_counts(atom)
                        counters["links"] += dl
                        counters["superscript"] += ds
                continue
            parts.append(
                f'<span class="isilo-run" style="{esc_attr(color_style)}">{esc_text(part)}</span>'
            )
        return "".join(parts)

    body_parts = []
    # Anchors that sit before the first block line.
    first_line = next((e["line"] for e in entries if isinstance(e.get("line"), int)), None)
    if first_line is not None and anchor_lines and anchor_lines[anchor_pos] < first_line:
        body_parts.append(emit_anchors_upto(first_line - 1))

    for unit in bible_layout.group_units(entries):
        if unit["type"] == "center":
            e = unit["entries"][0]
            prefix = emit_anchors_upto(e["line"]) if isinstance(e.get("line"), int) else ""
            lines_attr = f' data-line="{esc_attr(e.get("line"))}"'
            body_parts.append(
                f'<p class="isilo-block bible-center align-center" data-bible-role="center"'
                f'{lines_attr} style="text-align:center">'
                + prefix + render_line(e) + "</p>\n"
            )
            continue
        kind = unit["kind"]  # "verse" | "footnote"
        lines_inner = []
        line_numbers = []
        for e in unit["entries"]:
            if isinstance(e.get("line"), int):
                lines_inner.append(emit_anchors_upto(e["line"]))
                line_numbers.append(str(e["line"]))
            lines_inner.append(render_line(e))
        cls = "isilo-block bible-verse align-justify" if kind == "verse" \
            else "isilo-block bible-footnote align-justify"
        lines_attr = f' data-lines="{esc_attr(",".join(line_numbers))}"'
        body_parts.append(
            f'<p class="{cls}" data-bible-kind="{esc_attr(kind)}"{lines_attr} '
            f'style="text-align:justify">'
            + "\n".join(lines_inner) + "</p>\n"
        )

    # Any anchor that was not attached to a line still gets a stable DOM id.
    body_parts.append(emit_anchors_upto(None))

    return (
        f'<article class="page-section page-bible" id="{esc_attr(page_id)}" '
        f'data-page-id="{esc_attr(page_id)}" data-page-index="{page_index}" '
        f'data-page-group="{esc_attr(page.get("group") or "")}" '
        f'data-title="{esc_attr(title)}">\n'
        f'  <h1 class="sr-only">{esc_text(title)}</h1>\n'
        f'  <div class="page-body">\n'
        + "".join(body_parts)
        + "  </div>\n"
        + "</article>\n"
    )


def render_normal_page(page: dict, emitted: set, counters: dict, asset_prefix: str = "",
                       vocab=None) -> str:
    if page.get("group") == "alkitab":
        return render_bible_page(page, emitted, counters, asset_prefix, vocab)
    page_id = page.get("page_id")
    page_index = page.get("page_index")
    title = page.get("title") or f"Halaman {page_index}"
    blocks = sorted(page.get("blocks") or [], key=lambda b: b.get("block_index") or 0)

    anchors_by_line = defaultdict(list)
    for anchor in page.get("anchors") or []:
        if anchor.get("kind") == "page":
            continue
        line = anchor.get("line")
        if isinstance(line, int):
            anchors_by_line[line].append(anchor)

    body_parts = []
    start_lines = [b.get("start_line") for b in blocks if isinstance(b.get("start_line"), int)]
    first_start = min(start_lines) if start_lines else None
    if first_start is not None:
        for anchor_line in sorted(k for k in list(anchors_by_line) if k < first_start):
            for anchor in anchors_by_line.pop(anchor_line, []):
                aid = anchor.get("anchor_id")
                if aid and aid not in emitted:
                    emitted.add(aid)
                    body_parts.append(anchor_span(anchor))
                    counters["anchors"] += 1
    else:
        for anchor_line in sorted(list(anchors_by_line)):
            for anchor in anchors_by_line.pop(anchor_line, []):
                aid = anchor.get("anchor_id")
                if aid and aid not in emitted:
                    emitted.add(aid)
                    body_parts.append(anchor_span(anchor))
                    counters["anchors"] += 1

    for block in blocks:
        btype = block.get("type") or "paragraph"
        if btype in ("banner", "image") and block.get("asset_ref"):
            ref = (block.get("asset_ref") or "").replace("\\", "/")
            src = asset_url_for(ref, asset_prefix)
            body_parts.append(
                f'<figure class="isilo-block block-{esc_attr(btype)} align-center" '
                f'data-block-index="{esc_attr(block.get("block_index"))}" '
                f'style="text-align:center"><img src="{esc_attr(src)}" alt="" '
                f'style="max-width:100%;height:auto;"></figure>\n'
            )
            continue
        body_parts.append(render_block(block, anchors_by_line, emitted, counters))

    # Any anchor that was not attached to a run line still gets a stable DOM id.
    for anchor_line in sorted(list(anchors_by_line)):
        for anchor in anchors_by_line.pop(anchor_line, []):
            aid = anchor.get("anchor_id")
            if aid and aid not in emitted:
                emitted.add(aid)
                body_parts.append(anchor_span(anchor))
                counters["anchors"] += 1

    return (
        f'<article class="page-section" id="{esc_attr(page_id)}" '
        f'data-page-id="{esc_attr(page_id)}" data-page-index="{page_index}" '
        f'data-page-group="{esc_attr(page.get("group") or "")}" '
        f'data-title="{esc_attr(title)}">\n'
        f'  <h1 class="sr-only">{esc_text(title)}</h1>\n'
        f'  <div class="page-body">\n'
        + "".join(body_parts)
        + "  </div>\n"
        + "</article>\n"
    )


def is_cover_page(page: dict) -> bool:
    blocks = page.get("blocks") or []
    if not blocks:
        return False
    asset_blocks = [b for b in blocks if b.get("asset_ref")]
    return bool(asset_blocks) and len(asset_blocks) == len(blocks)


def collect_page_assets(page: dict) -> list[str]:
    paths = set()
    for asset in page.get("assets") or []:
        p = (asset.get("path") or "").replace("\\", "/")
        if p:
            paths.add(asset_url_for(p))
    for block in page.get("blocks") or []:
        p = (block.get("asset_ref") or "").replace("\\", "/")
        if p:
            paths.add(asset_url_for(p))
    return sorted(paths)


def copy_assets(asset_urls: set[str], out_dir: Path) -> int:
    copied = 0
    for rel in sorted(asset_urls):
        src = (BASE_DIR / rel).resolve()
        if not src.is_file():
            raise FileNotFoundError(f"aset tidak ditemukan: {src}")
        dest = (out_dir / rel).resolve()
        dest.parent.mkdir(parents=True, exist_ok=True)
        if src != dest:
            shutil.copy2(src, dest)
        copied += 1
    return copied


def write_text_atomic(path: Path, text: str, sync: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    with open(temp, "w", encoding="utf-8", newline="\n") as out:
        out.write(text)
        out.flush()
        if sync:
            os.fsync(out.fileno())
    os.replace(temp, path)


def build_page_document(page_id: str, page_index: int, title: str, article_html: str) -> str:
    return (
        "<!DOCTYPE html>\n"
        '<html lang="id" class="page-doc">\n<head>\n'
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{esc_text(title)} \u2014 iSilo Reader</title>\n"
        '<link rel="stylesheet" href="../styles/isilo-parity.css">\n'
        "</head>\n"
        f'<body class="page-standalone" data-page-id="{esc_attr(page_id)}" '
        f'data-page-index="{esc_attr(page_index)}">\n'
        + article_html
        + '<script src="../scripts/page-runtime.js" defer></script>\n'
        "</body>\n</html>\n"
    )


def build_stub_document(stub_root: str, stub_index: int, title: str, article_html: str) -> str:
    return build_page_document(stub_root, stub_index, title, article_html)


def compact_json(payload: dict) -> str:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def safe_json_for_script(payload: dict) -> str:
    return (
        compact_json(payload)
        .replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
    )


def build_nav_payload(corpus: dict, nav_pages: list[dict], stub_ids: list[str],
                      start: int, end: int, total_pages: int) -> dict:
    return {
        "version": 1,
        "generated_by": "render_isilo_html.py",
        "corpus_id": corpus.get("corpus_id"),
        "schema_version": corpus.get("schema_version"),
        "range": {"start": start, "end": end, "count": len(nav_pages)},
        "total_corpus_pages": total_pages,
        "default_page": nav_pages[0]["id"] if nav_pages else None,
        "pages": nav_pages,
        "stub_ids": sorted(stub_ids),
    }


def build_viewer_html(nav_payload: dict, start: int, end: int,
                      total_pages: int, rendered_count: int) -> str:
    fallback_json = safe_json_for_script(nav_payload)
    default_page = nav_payload.get("default_page") or "page-0001"
    default_path = f"pages/{default_page}.html"
    return (
        "<!DOCTYPE html>\n"
        '<html lang="id">\n<head>\n'
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>iSilo Reader \u2014 Halaman {start:04d}\u2013{end:04d}</title>\n"
        '<link rel="stylesheet" href="styles/isilo-parity.css">\n'
        "</head>\n"
        f'<body data-corpus-total-pages="{total_pages}" '
        f'data-range-start="{start}" data-range-end="{end}">\n'
        '<div class="app" id="app">\n'
        '<aside class="sidebar" id="sidebar" aria-label="Daftar halaman">\n'
        '  <div class="sidebar-head">\n'
        '    <div class="brand-wrap">\n'
        '      <div class="brand-name">iSilo</div>\n'
        '      <div class="brand-sub">Reader \u00b7 Corpus Locked</div>\n'
        "    </div>\n"
        '    <button type="button" class="sidebar-close" id="sidebar-close" '
        'aria-label="Tutup daftar halaman" title="Tutup daftar halaman">&times;</button>\n'
        "  </div>\n"
        f'  <div class="sidebar-meta">{total_pages:,} halaman \u00b7 batch '
        f'{start:04d}\u2013{end:04d}</div>\n'
        '  <div class="sidebar-search">\n'
        '    <input id="page-filter" type="search" placeholder="Cari halaman\u2026" '
        'aria-label="Cari halaman" autocomplete="off">\n'
        "  </div>\n"
        '  <nav class="page-list" id="page-list" aria-label="Halaman yang dirender"></nav>\n'
        f'  <div class="sidebar-foot">{rendered_count} halaman dirender \u00b7 '
        f'{total_pages} halaman corpus</div>\n'
        "</aside>\n"
        '<div class="sidebar-backdrop" id="sidebar-backdrop"></div>\n'
        '<main class="reader" id="reader">\n'
        '  <header class="reader-toolbar">\n'
        '    <button type="button" class="toolbar-btn" id="sidebar-toggle" '
        'aria-controls="sidebar" aria-expanded="true" '
        'aria-label="Tampilkan atau sembunyikan daftar halaman">'
        '&#9776; <span>Daftar</span></button>\n'
        '    <button type="button" class="nav-btn" id="prev-page" '
        'aria-label="Halaman sebelumnya" disabled>&larr; <span>Sebelumnya</span></button>\n'
        f'    <div class="reader-position" id="reader-position"><strong>Halaman {start:04d}</strong></div>\n'
        f'    <a class="toolbar-btn" id="open-standalone" href="{esc_attr(default_path)}" '
        'target="_blank" rel="noopener" title="Buka halaman aktif sebagai dokumen mandiri">Buka</a>\n'
        '    <button type="button" class="nav-btn" id="next-page" '
        'aria-label="Halaman berikutnya"><span>Berikutnya</span> &rarr;</button>\n'
        "  </header>\n"
        '  <div class="reader-scroll mode-frame" id="reader-scroll">\n'
        f'    <iframe class="viewer-frame" id="page-frame" title="Halaman aktif" '
        f'src="{esc_attr(default_path)}"></iframe>\n'
        '    <div class="viewer-host" id="page-host" hidden></div>\n'
        '    <noscript><p class="viewer-noscript">JavaScript diperlukan untuk viewer ini. '
        f'Buka <a href="{esc_attr(default_path)}">halaman pertama</a> atau daftar berkas di '
        '<code>pages/</code>.</p></noscript>\n'
        "  </div>\n"
        "</main>\n"
        "</div>\n"
        f'<script type="application/json" id="nav-fallback">{fallback_json}</script>\n'
        '<script src="scripts/viewer.js" defer></script>\n'
        "</body>\n</html>\n"
    )


def render_corpus(corpus: dict, out_dir: Path, start: int, end: int,
                  css_source: Path, scripts_dir: Path) -> dict:
    pages = corpus.get("pages") or []
    if not pages:
        raise ValueError("corpus_locked.json tidak memuat pages")
    by_index = {int(p["page_index"]): p for p in pages}
    total_pages = len(pages)
    if start < 1 or end < start or end > total_pages:
        raise ValueError(f"rentang tidak valid: {start}..{end} (1..{total_pages})")
    selected = []
    for idx in range(start, end + 1):
        if idx not in by_index:
            raise ValueError(f"halaman {idx} tidak ditemukan di corpus")
        selected.append(by_index[idx])
    selected.sort(key=lambda p: int(p["page_index"]))

    css_source = css_source.resolve()
    scripts_dir = scripts_dir.resolve()
    if not css_source.is_file():
        raise FileNotFoundError(f"CSS tidak ditemukan: {css_source}")
    for name in REQUIRED_SCRIPTS:
        script_path = scripts_dir / name
        if not script_path.is_file():
            raise FileNotFoundError(f"skrip tidak ditemukan: {script_path}")

    anchor_catalog = {}
    for anchor in corpus.get("anchors") or []:
        aid = anchor.get("anchor_id")
        if aid:
            anchor_catalog[aid] = anchor
    if not anchor_catalog:
        for page in pages:
            for anchor in page.get("anchors") or []:
                aid = anchor.get("anchor_id")
                if aid:
                    anchor_catalog[aid] = anchor

    vocab = None
    if any(p.get("group") == "alkitab" for p in pages):
        vocab = bible_layout.build_vocab(corpus)

    asset_urls = set()
    href_targets = set()
    for page in selected:
        asset_urls.update(collect_page_assets(page))
        for block in page.get("blocks") or []:
            for run in block.get("runs") or []:
                if run.get("is_link"):
                    href = run.get("href")
                    if isinstance(href, str) and href.startswith("#") and len(href) > 1:
                        href_targets.add(href[1:])
                    else:
                        href_targets.add("page-0000")
        if page.get("group") == "alkitab" and vocab is not None:
            for items in bible_layout.scan_page_nav_links(page).values():
                for _start, _end, _num, href in items:
                    href_targets.add(href.lstrip("#"))
            for atoms in bible_layout.scan_page_verse_markers(page, vocab).values():
                for atom in atoms:
                    if atom[0] in ("mw", "mws", "m", "wl", "emb"):
                        href = atom[1]
                        if isinstance(href, str) and href.startswith("#") and len(href) > 1:
                            href_targets.add(href[1:])

    out_dir = out_dir.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    pages_dir = out_dir / "pages"
    pages_dir.mkdir(parents=True, exist_ok=True)
    css_dest = out_dir / "styles" / "isilo-parity.css"
    css_dest.parent.mkdir(parents=True, exist_ok=True)
    if css_source != css_dest.resolve():
        shutil.copy2(css_source, css_dest)
    scripts_dest = out_dir / "scripts"
    scripts_dest.mkdir(parents=True, exist_ok=True)
    for name in REQUIRED_SCRIPTS:
        src = scripts_dir / name
        dest = scripts_dest / name
        if src.resolve() != dest.resolve():
            shutil.copy2(src, dest)
    copied_assets = copy_assets(asset_urls, out_dir)

    emitted_ids = set()
    counters = {"links": 0, "superscript": 0, "anchors": 0}
    generated_files = set()
    nav_pages = []
    page_files = 0

    for page in selected:
        page_index = int(page["page_index"])
        page_id = page.get("page_id") or f"page-{page_index:04d}"
        title = page.get("title") or f"Halaman {page_index}"
        if page_id:
            emitted_ids.add(page_id)
        if is_cover_page(page):
            article = render_cover_page(page, emitted_ids, counters, asset_prefix="../")
        else:
            article = render_normal_page(page, emitted_ids, counters, asset_prefix="../", vocab=vocab)
        doc = build_page_document(page_id, page_index, title, article)
        filename = f"{page_id}.html"
        write_text_atomic(pages_dir / filename, doc)
        generated_files.add(filename)
        page_files += 1
        nav_pages.append({
            "id": page_id,
            "index": page_index,
            "title": title,
            "group": page.get("group") or "",
            "path": f"pages/{filename}",
        })

    # Stub pages for targets outside the rendered batch / unresolved targets.
    outside_groups = defaultdict(set)
    for target_id in sorted(href_targets):
        if target_id in emitted_ids:
            continue
        info = anchor_catalog.get(target_id)
        target_page = info.get("page_index") if info else None
        if target_page is None:
            if target_id == "page-0000":
                target_page = 0
            else:
                match = re.match(r"^page-(\d{4})", target_id)
                target_page = int(match.group(1)) if match else None
        outside_groups[target_page].add(target_id)

    stub_ids = []
    stub_pages = 0
    stub_anchor_count = 0
    ordered_groups = sorted(
        outside_groups.items(),
        key=lambda item: (item[0] is None, item[0] if item[0] is not None else 10**9),
    )
    for stub_page_index, target_ids in ordered_groups:
        if stub_page_index:
            stub_root = f"page-{int(stub_page_index):04d}"
            note = (
                f"Halaman {int(stub_page_index):04d} berada di luar batch render "
                f"{start:04d}\u2013{end:04d}."
            )
        else:
            stub_root = "page-0000"
            note = "Target tautan tidak memiliki halaman tujuan di corpus."
        if stub_root in generated_files or f"{stub_root}.html" in generated_files:
            continue
        inner = []
        if stub_root not in emitted_ids:
            emitted_ids.add(stub_root)
            stub_anchor_count += 1
        for target_id in sorted(target_ids):
            if target_id == stub_root or target_id in emitted_ids:
                continue
            info = anchor_catalog.get(target_id) or {}
            emitted_ids.add(target_id)
            inner.append(
                f'<span class="isilo-anchor" id="{esc_attr(target_id)}" '
                f'data-anchor-kind="{esc_attr(info.get("kind") or "")}"></span>'
            )
            stub_anchor_count += 1
        stub_index = int(stub_page_index) if stub_page_index else 0
        article = (
            f'<article class="page-stub" id="{esc_attr(stub_root)}" '
            f'data-stub-page-index="{stub_index}">'
            f'<p class="stub-note">{esc_text(note)}</p>'
            + "".join(inner)
            + "</article>\n"
        )
        doc = build_stub_document(stub_root, stub_index, "Target tautan", article)
        filename = f"{stub_root}.html"
        write_text_atomic(pages_dir / filename, doc)
        generated_files.add(filename)
        stub_ids.append(stub_root)
        stub_pages += 1

    # Remove stale pages from an older/larger render and the old giant index.
    for old in pages_dir.glob("page-*.html"):
        if old.name not in generated_files:
            try:
                old.unlink()
            except OSError:
                pass
    for tmp in pages_dir.glob("*.tmp"):
        try:
            tmp.unlink()
        except OSError:
            pass
    removed_monolith = False
    legacy_index = out_dir / "index.html"
    if legacy_index.exists():
        try:
            legacy_index.unlink()
            removed_monolith = True
        except OSError:
            pass

    nav_payload = build_nav_payload(corpus, nav_pages, stub_ids, start, end, total_pages)
    nav_text = compact_json(nav_payload) + "\n"
    nav_path = out_dir / "nav_index.json"
    write_text_atomic(nav_path, nav_text, sync=True)

    viewer_html = build_viewer_html(nav_payload, start, end, total_pages, len(selected))
    viewer_path = out_dir / "viewer.html"
    write_text_atomic(viewer_path, viewer_html, sync=True)

    return {
        "pages": len(selected),
        "start": start,
        "end": end,
        "out_dir": str(out_dir),
        "viewer": str(viewer_path),
        "nav_index": str(nav_path),
        "pages_dir": str(pages_dir),
        "page_files": page_files,
        "stub_pages": stub_pages,
        "stub_anchors": stub_anchor_count,
        "links": counters["links"],
        "superscript": counters["superscript"],
        "anchors": counters["anchors"] + len(selected),
        "assets": copied_assets,
        "css": str(css_dest),
        "scripts": len(REQUIRED_SCRIPTS),
        "removed_monolith": removed_monolith,
        "nav_bytes": len(nav_text.encode("utf-8")),
        "viewer_bytes": len(viewer_html.encode("utf-8")),
    }


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS,
                        help="path corpus_locked.json")
    parser.add_argument("--out-dir", "--output", dest="out_dir", type=Path,
                        default=DEFAULT_OUT_DIR, help="folder output HTML")
    parser.add_argument("--css", type=Path, default=DEFAULT_CSS,
                        help="path styles/isilo-parity.css")
    parser.add_argument("--scripts-dir", type=Path, default=DEFAULT_SCRIPTS_DIR,
                        help="folder sumber scripts/viewer.js + page-runtime.js")
    parser.add_argument("--start", type=int, default=1,
                        help="halaman awal (1-based)")
    parser.add_argument("--end", type=int, default=None,
                        help="halaman akhir (default: semua halaman)")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    corpus_path = args.corpus.resolve()
    if not corpus_path.is_file():
        raise FileNotFoundError(f"corpus tidak ditemukan: {corpus_path}")
    with open(corpus_path, encoding="utf-8") as f:
        corpus = json.load(f)
    total_pages = int(corpus.get("page_count") or len(corpus.get("pages") or []))
    start = args.start
    end = total_pages if args.end is None else args.end
    result = render_corpus(corpus, args.out_dir, start, end, args.css, args.scripts_dir)
    print(
        f"pages={result['pages']} range={start:04d}-{end:04d} "
        f"page_files={result['page_files']} stub_pages={result['stub_pages']} "
        f"stub_anchors={result['stub_anchors']} "
        f"viewer={result['viewer']} nav_index={result['nav_index']} "
        f"nav_bytes={result['nav_bytes']} viewer_bytes={result['viewer_bytes']} "
        f"assets={result['assets']} links={result['links']} sup={result['superscript']} "
        f"anchors={result['anchors']} removed_monolith={result['removed_monolith']}",
        flush=True,
    )
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except BrokenPipeError:
        sys.exit(0)
