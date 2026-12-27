#!/usr/bin/env python3
"""Scan seluruh halaman iSilo dan simpan hasil riset per halaman.

Sumber teks adalah _pages.jsonl (hasil salinan halaman iSilo). Kandidat tautan
diambil dari manifest.jsonl yang sudah di-resolve sehingga setiap kandidat
memiliki target internal (target_id/page/anchor) atau alasan unresolved.

Setiap halaman ditulis ke pages_raw/page_XXXX.json berisi:
  - text utuh (line ending dinormalisasi ke \\n, sama dengan manifest)
  - lines berurutan: offset, teks, lebar, indent, bbox
  - blocks berurutan: rentang baris/offset dan bbox
  - link_candidates: frasa, offset, baris/kolom, bbox, target/resolusi

Koordinat memakai grid teks logis (x=kolom, y=baris, tinggi baris=1), bukan
koordinat piksel GUI. Resume memakai checkpoint.json yang ditulis atomik
setelah setiap halaman selesai. Tidak ada output HTML.
"""
from __future__ import annotations

import argparse
import bisect
import hashlib
import json
import os
import sys
import unicodedata
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_PAGES = BASE_DIR / "_pages.jsonl"
DEFAULT_MANIFEST = BASE_DIR / "manifest.jsonl"
DEFAULT_OUT_DIR = BASE_DIR / "pages_raw"
DEFAULT_CHECKPOINT = BASE_DIR / "checkpoint.json"

CHECKPOINT_VERSION = 1
TAB_WIDTH = 4
LAYOUT_META = {
    "coordinate_space": "logical_text_grid",
    "units": "cells",
    "origin": "top-left",
    "x_axis": "column",
    "y_axis": "line",
    "tab_width": TAB_WIDTH,
    "line_height": 1,
    "bbox_format": "xywh",
    "bbox_order": ["x", "y", "width", "height"],
    "description": (
        "Bounding box logis dari tata letak teks iSilo; x=kolom, y=indeks "
        "baris 0-based, width=lebar kolom, height=jumlah baris. Bukan piksel GUI."
    ),
}


def normalize_text(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def file_fingerprint(path: Path) -> dict:
    return {
        "path": str(path.resolve()),
        "size": path.stat().st_size,
        "sha256": sha256_file(path),
    }


def display_width(text: str, tab_width: int = TAB_WIDTH) -> int:
    """Lebar teks pada grid monospace; tab mengikuti tab stop."""
    if not text:
        return 0
    if "\t" in text:
        col = 0
        for ch in text:
            if ch == "\t":
                col += tab_width - (col % tab_width)
            elif ch in ("\n", "\r"):
                continue
            elif unicodedata.combining(ch):
                continue
            elif unicodedata.east_asian_width(ch) in ("W", "F"):
                col += 2
            else:
                col += 1
        return col

    col = 0
    for ch in text:
        if ch in ("\n", "\r"):
            continue
        code = ord(ch)
        if code < 0x300:
            col += 1
        elif unicodedata.combining(ch):
            continue
        elif unicodedata.east_asian_width(ch) in ("W", "F"):
            col += 2
        else:
            col += 1
    return col


def build_lines(text: str) -> list:
    """Pecah teks menjadi baris berurutan dengan offset absolut 0-based."""
    if text == "":
        return []

    parts = text.split("\n")
    ended_with_newline = text.endswith("\n")
    if ended_with_newline:
        parts.pop()

    lines = []
    offset = 0
    count = len(parts)
    for index, content in enumerate(parts):
        has_newline = ended_with_newline or index < count - 1
        end_offset = offset + len(content)

        left_trimmed = content.lstrip()
        is_blank = not left_trimmed.strip()
        line_width = display_width(content)

        if is_blank:
            indent_columns = line_width
            content_width = 0
            bbox_x = 0
        else:
            first_index = len(content) - len(left_trimmed)
            indent_columns = display_width(content[:first_index])
            right_trimmed = content.rstrip()
            end_columns = display_width(right_trimmed)
            content_width = max(0, end_columns - indent_columns)
            bbox_x = indent_columns

        lines.append(
            {
                "line_index": index + 1,
                "block_index": None,
                "start_offset": offset,
                "end_offset": end_offset,
                "has_newline": has_newline,
                "text": content,
                "char_count": len(content),
                "display_width": line_width,
                "indent_columns": indent_columns,
                "is_blank": is_blank,
                "bbox": [bbox_x, index, content_width, 1],
            }
        )
        offset = end_offset + (1 if has_newline else 0)

    if offset != len(text):
        raise ValueError(
            f"offset baris tidak menutup teks utuh: {offset} != {len(text)}"
        )
    return lines


def build_blocks(lines: list) -> list:
    """Kelompokkan baris berurutan menjadi blok teks / blok kosong."""
    blocks = []
    index = 0
    total = len(lines)
    while index < total:
        is_blank = lines[index]["is_blank"]
        end = index + 1
        while end < total and lines[end]["is_blank"] == is_blank:
            end += 1

        block_index = len(blocks) + 1
        group = lines[index:end]
        for line in group:
            line["block_index"] = block_index

        y = group[0]["line_index"] - 1
        height = len(group)
        non_empty = [line["bbox"] for line in group if line["bbox"][2] > 0]
        if non_empty:
            left = min(box[0] for box in non_empty)
            right = max(box[0] + box[2] for box in non_empty)
            bbox = [left, y, right - left, height]
        else:
            bbox = [0, y, 0, height]

        blocks.append(
            {
                "block_index": block_index,
                "kind": "blank" if is_blank else "text",
                "start_line": group[0]["line_index"],
                "end_line": group[-1]["line_index"],
                "line_count": height,
                "start_offset": group[0]["start_offset"],
                "end_offset": group[-1]["end_offset"],
                "bbox": bbox,
            }
        )
        index = end
    return blocks


def build_link_candidates(text: str, lines: list, manifest_links: list) -> list:
    if not manifest_links:
        return []
    if not lines:
        raise ValueError("tautan ditemukan pada halaman tanpa baris teks")

    starts = [line["start_offset"] for line in lines]
    candidates = []

    for sequence, raw in enumerate(manifest_links, 1):
        phrase = raw.get("text")
        position = raw.get("position")
        link_id = raw.get("link_id") or f"L{sequence:04d}"

        if not isinstance(phrase, str):
            raise ValueError(f"{link_id}: field text tidak valid")
        if not isinstance(position, int) or isinstance(position, bool):
            raise ValueError(f"{link_id}: field position tidak valid")

        end_offset = position + len(phrase)
        if position < 0 or end_offset > len(text) or text[position:end_offset] != phrase:
            raise ValueError(
                f"{link_id}: teks frasa tidak cocok pada offset {position}"
            )

        start_line_index = bisect.bisect_right(starts, position) - 1
        if start_line_index < 0:
            start_line_index = 0
        start_line = lines[start_line_index]
        start_column = position - start_line["start_offset"] + 1

        if raw.get("line") is not None and raw.get("line") != start_line["line_index"]:
            raise ValueError(
                f"{link_id}: nomor baris manifest {raw.get('line')} != "
                f"{start_line['line_index']}"
            )
        if raw.get("column") is not None and raw.get("column") != start_column:
            raise ValueError(
                f"{link_id}: kolom manifest {raw.get('column')} != {start_column}"
            )

        if phrase:
            end_probe = end_offset - 1
        else:
            end_probe = position
        end_line_index = bisect.bisect_right(starts, end_probe) - 1
        if end_line_index < start_line_index:
            end_line_index = start_line_index
        if end_line_index >= len(lines):
            end_line_index = len(lines) - 1
        end_line = lines[end_line_index]
        end_column = end_offset - end_line["start_offset"] + 1

        line_boxes = []
        for line_index in range(start_line_index, end_line_index + 1):
            line = lines[line_index]
            line_start = line["start_offset"]
            line_end = line_start + len(line["text"])
            seg_start = max(position, line_start)
            seg_end = min(end_offset, line_end)
            if seg_end <= seg_start:
                continue
            local_start = seg_start - line_start
            local_end = seg_end - line_start
            x = display_width(line["text"][:local_start])
            width = display_width(line["text"][local_start:local_end])
            line_boxes.append(
                {
                    "line": line["line_index"],
                    "bbox": [x, line["line_index"] - 1, width, 1],
                }
            )

        if line_boxes:
            left = min(item["bbox"][0] for item in line_boxes)
            top = min(item["bbox"][1] for item in line_boxes)
            right = max(item["bbox"][0] + item["bbox"][2] for item in line_boxes)
            bottom = max(item["bbox"][1] + item["bbox"][3] for item in line_boxes)
            bbox = [left, top, right - left, bottom - top]
        else:
            line = lines[start_line_index]
            local_start = max(0, min(position - line["start_offset"], len(line["text"])))
            x = display_width(line["text"][:local_start])
            bbox = [x, line["line_index"] - 1, 0, 1]

        candidate = {
            "candidate_index": sequence,
            "link_id": link_id,
            "kind": raw.get("kind"),
            "text": phrase,
            "start_offset": position,
            "end_offset": end_offset,
            "line": start_line["line_index"],
            "column": start_column,
            "end_line": end_line["line_index"],
            "end_column": end_column,
            "bbox": bbox,
            "target": raw.get("target"),
            "resolution": raw.get("resolution"),
            "target_id": raw.get("target_id"),
            "target_page_index": raw.get("target_page_index"),
            "target_anchor": raw.get("target_anchor"),
        }
        if len(line_boxes) > 1:
            candidate["line_bboxes"] = line_boxes
        if raw.get("resolution") == "unresolved":
            candidate["unresolved_classification"] = raw.get(
                "unresolved_classification"
            )
            candidate["unresolved_reason"] = raw.get("unresolved_reason")
            for key in ("target_page_hint", "target_anchor_hint"):
                if key in raw and raw.get(key) is not None:
                    candidate[key] = raw.get(key)
            if raw.get("candidate_target_ids"):
                candidate["candidate_target_ids"] = raw["candidate_target_ids"]
        candidates.append(candidate)

    return candidates


def build_page(page_index: int, raw_text: str, manifest_row: dict | None) -> dict:
    text = normalize_text(raw_text if isinstance(raw_text, str) else "")
    content_hash = sha256_text(text)

    manifest_links = []
    title = None
    if manifest_row is not None:
        expected_hash = manifest_row.get("content_hash")
        if expected_hash and expected_hash != content_hash:
            raise ValueError(
                f"halaman {page_index}: content_hash manifest tidak cocok"
            )
        title = manifest_row.get("title")
        manifest_links = manifest_row.get("outgoing_links") or []

    lines = build_lines(text)
    blocks = build_blocks(lines)

    reconstructed = "".join(
        line["text"] + ("\n" if line["has_newline"] else "") for line in lines
    )
    if reconstructed != text:
        raise ValueError(f"halaman {page_index}: rekonstruksi teks tidak identik")

    link_candidates = build_link_candidates(text, lines, manifest_links)

    return {
        "page_index": page_index,
        "title": title,
        "content_hash": content_hash,
        "char_count": len(text),
        "line_count": len(lines),
        "block_count": len(blocks),
        "link_candidate_count": len(link_candidates),
        "layout": LAYOUT_META,
        "text": text,
        "lines": lines,
        "blocks": blocks,
        "link_candidates": link_candidates,
    }


def atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(path.name + ".tmp")
    with open(temp_path, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(temp_path, path)


def page_filename(page_index: int) -> str:
    return f"page_{page_index:04d}.json"


def write_page(out_dir: Path, page_index: int, page_obj: dict) -> dict:
    payload = json.dumps(
        page_obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    )
    data = (payload + "\n").encode("utf-8")
    path = out_dir / page_filename(page_index)
    atomic_write_bytes(path, data)
    return {
        "file": path.name,
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
    }


def count_source_pages(path: Path) -> int:
    count = 0
    with open(path, encoding="utf-8-sig") as f:
        for line in f:
            if line.strip():
                count += 1
    return count


def iter_source_pages(path: Path):
    with open(path, encoding="utf-8-sig") as f:
        for line_number, line in enumerate(f, 1):
            if not line.strip():
                continue
            try:
                obj = json.loads(line)
            except Exception as exc:
                raise ValueError(f"{path}:{line_number}: JSON tidak valid: {exc}") from exc
            page_index = obj.get("page")
            if not isinstance(page_index, int) or isinstance(page_index, bool):
                raise ValueError(f"{path}:{line_number}: field page tidak valid")
            text = obj.get("text", "")
            if not isinstance(text, str):
                raise ValueError(f"{path}:{line_number}: field text tidak valid")
            yield page_index, text


def load_manifest(path: Path) -> dict:
    rows = {}
    with open(path, encoding="utf-8-sig") as f:
        for line_number, line in enumerate(f, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except Exception as exc:
                raise ValueError(f"{path}:{line_number}: JSON tidak valid: {exc}") from exc
            page_index = row.get("page_index")
            if not isinstance(page_index, int) or isinstance(page_index, bool):
                raise ValueError(f"{path}:{line_number}: page_index tidak valid")
            if page_index in rows:
                raise ValueError(f"{path}:{line_number}: page_index duplikat {page_index}")
            rows[page_index] = row
    return rows


def source_fingerprint(pages_path: Path, manifest_path: Path, out_dir: Path) -> dict:
    return {
        "pages": file_fingerprint(pages_path),
        "manifest": file_fingerprint(manifest_path),
        "out_dir": str(out_dir.resolve()),
    }


def load_checkpoint(
    checkpoint_path: Path,
    fingerprint: dict,
    out_dir: Path,
    total_pages: int,
) -> dict:
    """Kembalikan registry halaman selesai yang lolos verifikasi file."""
    if not checkpoint_path.exists():
        return {}
    try:
        with open(checkpoint_path, encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    if data.get("version") != CHECKPOINT_VERSION:
        return {}
    if data.get("source") != fingerprint:
        return {}
    if data.get("total_pages") != total_pages:
        return {}
    pages = data.get("pages")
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
        }
    return valid


def write_checkpoint(
    checkpoint_path: Path,
    fingerprint: dict,
    total_pages: int,
    completed: dict,
) -> None:
    payload = {
        "version": CHECKPOINT_VERSION,
        "source": fingerprint,
        "total_pages": total_pages,
        "done": len(completed),
        "pages": {str(index): completed[index] for index in sorted(completed)},
    }
    # Pertahankan namespace checkpoint lain (mis. "structured") agar tidak
    # terhapus ketika scanner pages_raw dijalankan ulang.
    if checkpoint_path.exists():
        try:
            with open(checkpoint_path, encoding="utf-8") as f:
                existing = json.load(f)
            if isinstance(existing, dict) and "structured" in existing:
                payload["structured"] = existing["structured"]
        except Exception:
            pass
    data = (
        json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        + "\n"
    ).encode("utf-8")
    atomic_write_bytes(checkpoint_path, data)


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pages", type=Path, default=DEFAULT_PAGES)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--checkpoint", type=Path, default=DEFAULT_CHECKPOINT)
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="opsional: batasi jumlah halaman baru yang diproses pada eksekusi ini",
    )
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    pages_path = args.pages.resolve()
    manifest_path = args.manifest.resolve()
    out_dir = args.out_dir.resolve()
    checkpoint_path = args.checkpoint.resolve()

    if not pages_path.is_file():
        raise FileNotFoundError(f"sumber halaman tidak ditemukan: {pages_path}")
    if not manifest_path.is_file():
        raise FileNotFoundError(f"manifest tidak ditemukan: {manifest_path}")
    if args.limit is not None and args.limit < 0:
        raise ValueError("--limit tidak boleh negatif")

    total_pages = count_source_pages(pages_path)
    out_dir.mkdir(parents=True, exist_ok=True)
    checkpoint_path.parent.mkdir(parents=True, exist_ok=True)

    for stale in out_dir.glob("page_*.json.tmp"):
        try:
            stale.unlink()
        except OSError:
            pass

    fingerprint = source_fingerprint(pages_path, manifest_path, out_dir)
    manifest_rows = load_manifest(manifest_path)
    completed = load_checkpoint(
        checkpoint_path, fingerprint, out_dir, total_pages
    )

    initial_done = len(completed)
    if initial_done:
        print(f"{initial_done}/{total_pages}", flush=True)

    processed = 0
    seen = 0
    stopped_early = False

    for page_index, raw_text in iter_source_pages(pages_path):
        seen += 1
        if page_index in completed:
            continue
        if args.limit is not None and processed >= args.limit:
            stopped_early = True
            break

        manifest_row = manifest_rows.get(page_index)
        if manifest_row is None:
            raise ValueError(f"halaman {page_index} tidak ditemukan di manifest")

        page_obj = build_page(page_index, raw_text, manifest_row)
        entry = write_page(out_dir, page_index, page_obj)
        completed[page_index] = entry
        processed += 1

        write_checkpoint(checkpoint_path, fingerprint, total_pages, completed)
        print(f"{len(completed)}/{total_pages}", flush=True)

    if not stopped_early:
        if seen != total_pages:
            raise ValueError(f"jumlah halaman sumber {seen} != {total_pages}")
        if len(completed) != total_pages:
            raise ValueError(
                f"halaman selesai {len(completed)} != {total_pages}"
            )

    if processed == 0 and initial_done == 0:
        print(f"0/{total_pages}", flush=True)

    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except BrokenPipeError:
        sys.exit(0)
