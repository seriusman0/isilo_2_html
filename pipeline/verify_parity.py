#!/usr/bin/env python3
"""Verify paginated HTML output against corpus_locked.json.

Checks:
  * total_pages == 1137 (corpus) and rendered range matches nav_index.json
  * per page: JSON count(is_link=true)        vs HTML <a class="isilo-link...">
              JSON count(is_superscript=true) vs HTML <sup class="ref...">
  * duplicate id attributes across all pages/page-*.html
  * broken href="#..." targets (anchor must exist on its target page)
  * nav_index.json consistency + required viewer/script/style files

When any check fails, writes errors to patch_queue.json and exits 1.
When everything is zero, removes stale patch_queue.json and exits 0.
"""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bible_layout  # noqa: E402  (shared synthetic-link scanner)

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_CORPUS = BASE_DIR / "corpus_locked.json"
DEFAULT_OUT_DIR = BASE_DIR / "output"
DEFAULT_PATCH_QUEUE = BASE_DIR / "patch_queue.json"

EXPECTED_CORPUS_PAGES = 1137

TAG_RE = re.compile(r"<(/?)([A-Za-z][A-Za-z0-9:_-]*)(\s[^>]*)?>")
ATTR_RE = re.compile(r'([A-Za-z_:][A-Za-z0-9:_.-]*)\s*=\s*"([^"]*)"')
PAGE_FILE_RE = re.compile(r"^page-(\d{4})\.html$")


def decode_attr(value: str) -> str:
    return html.unescape(value)


def parse_attrs(attr_text: str) -> dict[str, str]:
    attrs = {}
    if not attr_text:
        return attrs
    for name, value in ATTR_RE.findall(attr_text):
        attrs[name] = decode_attr(value)
    return attrs


def class_tokens(attrs: dict[str, str]) -> set[str]:
    return set((attrs.get("class") or "").split())


def load_corpus(path: Path) -> dict:
    with open(path, encoding="utf-8") as f:
        corpus = json.load(f)
    if not isinstance(corpus, dict) or not isinstance(corpus.get("pages"), list):
        raise ValueError("corpus_locked.json tidak memuat pages")
    return corpus


def expected_page_counts(page: dict, vocab=None) -> tuple[int, int]:
    links = 0
    sups = 0
    for block in page.get("blocks") or []:
        for run in block.get("runs") or []:
            if run.get("is_link"):
                links += 1
            if run.get("is_superscript"):
                sups += 1
    if page.get("group") == "alkitab" and vocab is not None:
        extra_links, extra_sups = bible_layout.page_synthetic_counts(page, vocab)
        links += extra_links
        sups += extra_sups
    return links, sups


def scan_page_file(path: Path) -> dict:
    """Scan one pages/page-XXXX.html file for counts, ids, and hrefs."""
    links = 0
    sups = 0
    ids = []
    hrefs = []
    article_page_id = None
    article_page_index = None
    body_page_id = None
    body_page_index = None
    with open(path, encoding="utf-8") as f:
        for line in f:
            for match in TAG_RE.finditer(line):
                if match.group(1):
                    continue
                tag = match.group(2).lower()
                attrs = parse_attrs(match.group(3) or "")
                classes = class_tokens(attrs)
                if tag == "body":
                    body_page_id = attrs.get("data-page-id")
                    raw_index = attrs.get("data-page-index")
                    if raw_index and raw_index.isdigit():
                        body_page_index = int(raw_index)
                if tag == "article" and ("page-section" in classes or "page-stub" in classes):
                    article_page_id = attrs.get("data-page-id") or attrs.get("id")
                    raw_index = attrs.get("data-page-index") or attrs.get("data-stub-page-index")
                    if raw_index and str(raw_index).lstrip("-").isdigit():
                        article_page_index = int(raw_index)
                if tag == "a" and "isilo-link" in classes:
                    links += 1
                if tag == "sup" and "ref" in classes:
                    sups += 1
                if "id" in attrs:
                    ids.append(attrs["id"])
                if "href" in attrs and attrs["href"].startswith("#"):
                    hrefs.append(attrs["href"])
    return {
        "path": path.name,
        "page_id": article_page_id or body_page_id or path.stem,
        "page_index": article_page_index if article_page_index is not None else body_page_index,
        "links": links,
        "sup": sups,
        "ids": ids,
        "hrefs": hrefs,
    }


def write_patch_queue(path: Path, summary: dict, errors: list[dict]) -> None:
    payload = {"summary": summary, "errors": errors}
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    with open(temp, "w", encoding="utf-8", newline="\n") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
        f.write("\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(temp, path)


def resolve_range(args, nav: dict | None, scanned: dict[str, dict], corpus_pages: list[dict]) -> tuple[int, int]:
    nav_range = (nav or {}).get("range") or {}
    if args.start is not None:
        start = args.start
    elif isinstance(nav_range.get("start"), int):
        start = nav_range["start"]
    elif scanned:
        indexes = [int(p["page_index"]) for p in scanned.values() if isinstance(p.get("page_index"), int)]
        start = min(indexes) if indexes else 1
    else:
        start = 1

    if args.end is not None:
        end = args.end
    elif isinstance(nav_range.get("end"), int):
        end = nav_range["end"]
    elif scanned:
        indexes = [int(p["page_index"]) for p in scanned.values() if isinstance(p.get("page_index"), int)]
        end = max(indexes) if indexes else start
    else:
        end = start
    return start, end


def verify(args) -> tuple[dict, list[dict]]:
    corpus_path = args.corpus.resolve()
    out_dir = args.out_dir.resolve()
    if not corpus_path.is_file():
        raise FileNotFoundError(f"corpus tidak ditemukan: {corpus_path}")
    if not out_dir.is_dir():
        raise FileNotFoundError(f"folder output tidak ditemukan: {out_dir}")

    corpus = load_corpus(corpus_path)
    pages = corpus["pages"]
    corpus_total = int(corpus.get("page_count") or len(pages))
    by_index = {int(p["page_index"]): p for p in pages}

    errors: list[dict] = []
    pages_dir = out_dir / "pages"
    page_files = sorted(pages_dir.glob("page-*.html")) if pages_dir.is_dir() else []
    scanned: dict[str, dict] = {}
    scanned_by_filename: dict[str, dict] = {}
    for path in page_files:
        if not PAGE_FILE_RE.match(path.name):
            continue
        data = scan_page_file(path)
        scanned[data["page_id"]] = data
        scanned_by_filename[path.name] = data

    nav_path = out_dir / "nav_index.json"
    nav = None
    if nav_path.is_file():
        try:
            nav = json.load(open(nav_path, encoding="utf-8"))
        except Exception as exc:
            errors.append({"type": "invalid_nav_index", "error": str(exc)})
    else:
        errors.append({"type": "missing_nav_index", "path": str(nav_path)})

    if nav is not None and not isinstance(nav, dict):
        errors.append({"type": "invalid_nav_index", "error": "root harus object"})
        nav = None

    start, end = resolve_range(args, nav, scanned, pages)
    if end < start:
        errors.append({"type": "invalid_range", "start": start, "end": end})
        range_indexes = []
    else:
        range_indexes = list(range(start, end + 1))

    # ---- corpus / nav metadata checks ----
    if corpus_total != EXPECTED_CORPUS_PAGES:
        errors.append({
            "type": "total_pages_mismatch",
            "expected": EXPECTED_CORPUS_PAGES,
            "actual": corpus_total,
            "scope": "corpus",
        })
    if nav is not None:
        nav_range = nav.get("range") or {}
        if nav_range.get("start") != start or nav_range.get("end") != end:
            errors.append({
                "type": "nav_range_mismatch",
                "expected": [start, end],
                "actual": [nav_range.get("start"), nav_range.get("end")],
            })
        nav_pages = nav.get("pages") or []
        if nav_range.get("count") != len(nav_pages):
            errors.append({
                "type": "nav_count_mismatch",
                "expected": len(range_indexes),
                "actual": len(nav_pages),
            })
        if len(nav_pages) != len(range_indexes):
            errors.append({
                "type": "nav_page_count_mismatch",
                "expected": len(range_indexes),
                "actual": len(nav_pages),
            })
        nav_ids = [p.get("id") for p in nav_pages if isinstance(p, dict)]
        expected_ids = []
        for idx in range_indexes:
            page = by_index.get(idx)
            if page is not None:
                expected_ids.append(page.get("page_id") or f"page-{idx:04d}")
        if nav_ids != expected_ids:
            errors.append({
                "type": "nav_pages_mismatch",
                "expected_count": len(expected_ids),
                "actual_count": len(nav_ids),
            })
        for entry in nav_pages:
            if not isinstance(entry, dict):
                continue
            rel = entry.get("path") or ""
            if not rel or not (out_dir / rel).is_file():
                errors.append({"type": "nav_missing_page_file", "page_id": entry.get("id"), "path": rel})
        nav_total = nav.get("total_corpus_pages")
        if nav_total != corpus_total:
            errors.append({
                "type": "nav_total_pages_mismatch",
                "expected": corpus_total,
                "actual": nav_total,
            })
        if nav.get("stub_ids"):
            for stub_id in nav["stub_ids"]:
                if not (pages_dir / f"{stub_id}.html").is_file():
                    errors.append({"type": "nav_missing_stub_file", "stub_id": stub_id})

    for required in ("viewer.html", "styles/isilo-parity.css", "scripts/viewer.js", "scripts/page-runtime.js"):
        if not (out_dir / required).is_file():
            errors.append({"type": "missing_output_file", "path": required})

    expected_filenames = set()
    missing_links = 0
    missing_sup = 0
    extra_links = 0
    extra_sup = 0
    rendered_count = 0

    # ---- per-page link / superscript comparison ----
    vocab = None
    if any((by_index.get(idx) or {}).get("group") == "alkitab" for idx in range_indexes):
        vocab = bible_layout.build_vocab(corpus)
    for page_index in range_indexes:
        page = by_index.get(page_index)
        if page is None:
            errors.append({"type": "missing_corpus_page", "page_index": page_index})
            continue
        page_id = page.get("page_id") or f"page-{page_index:04d}"
        filename = f"{page_id}.html"
        expected_filenames.add(filename)
        json_links, json_sup = expected_page_counts(page, vocab)
        rendered = scanned_by_filename.get(filename)
        if rendered is None:
            errors.append({
                "type": "missing_page",
                "page_index": page_index,
                "page_id": page_id,
                "file": f"pages/{filename}",
                "json_links": json_links,
                "html_links": 0,
                "missing_links": json_links,
                "json_sup": json_sup,
                "html_sup": 0,
                "missing_sup": json_sup,
            })
            missing_links += json_links
            missing_sup += json_sup
            continue

        rendered_count += 1
        if rendered.get("page_id") != page_id:
            errors.append({
                "type": "page_id_mismatch",
                "file": f"pages/{filename}",
                "expected": page_id,
                "actual": rendered.get("page_id"),
            })
        if rendered.get("page_index") is not None and int(rendered["page_index"]) != page_index:
            errors.append({
                "type": "page_index_mismatch",
                "page_id": page_id,
                "expected": page_index,
                "actual": rendered.get("page_index"),
            })

        html_links = int(rendered["links"])
        html_sup = int(rendered["sup"])
        if html_links < json_links:
            diff = json_links - html_links
            missing_links += diff
            errors.append({
                "type": "missing_links",
                "page_index": page_index,
                "page_id": page_id,
                "json_links": json_links,
                "html_links": html_links,
                "missing_links": diff,
            })
        elif html_links > json_links:
            diff = html_links - json_links
            extra_links += diff
            errors.append({
                "type": "extra_links",
                "page_index": page_index,
                "page_id": page_id,
                "json_links": json_links,
                "html_links": html_links,
                "extra_links": diff,
            })

        if html_sup < json_sup:
            diff = json_sup - html_sup
            missing_sup += diff
            errors.append({
                "type": "missing_sup",
                "page_index": page_index,
                "page_id": page_id,
                "json_sup": json_sup,
                "html_sup": html_sup,
                "missing_sup": diff,
            })
        elif html_sup > json_sup:
            diff = html_sup - json_sup
            extra_sup += diff
            errors.append({
                "type": "extra_sup",
                "page_index": page_index,
                "page_id": page_id,
                "json_sup": json_sup,
                "html_sup": html_sup,
                "extra_sup": diff,
            })

    if rendered_count != len(range_indexes):
        errors.append({
            "type": "rendered_page_count_mismatch",
            "expected": len(range_indexes),
            "actual": rendered_count,
            "range": [start, end],
        })

    # Stub files are allowed only when declared in nav_index.stub_ids.
    stub_ids = set((nav or {}).get("stub_ids") or [])
    for filename, data in scanned_by_filename.items():
        if filename in expected_filenames:
            continue
        stem = filename[:-5]
        if stem in stub_ids:
            continue
        errors.append({
            "type": "unexpected_page_file",
            "file": f"pages/{filename}",
            "page_id": data.get("page_id"),
        })

    # ---- global id registry / duplicate id check ----
    id_counts = Counter()
    id_files = defaultdict(set)
    for filename, data in scanned_by_filename.items():
        for id_value in data["ids"]:
            id_counts[id_value] += 1
            id_files[id_value].add(filename)
    duplicate_ids = 0
    for id_value, count in sorted(id_counts.items()):
        if count > 1:
            duplicate_ids += count - 1
            errors.append({
                "type": "duplicate_id",
                "id": id_value,
                "occurrences": count,
                "files": sorted(id_files.get(id_value, set())),
            })

    # ---- broken #href check ----
    known_ids = set(id_counts)
    broken_counter = Counter()
    for filename, data in scanned_by_filename.items():
        for href in data["hrefs"]:
            target = href[1:]
            if not target or target not in known_ids:
                broken_counter[(href, filename)] += 1
                continue
            match = re.match(r"^(page-\d{4})", target)
            if match:
                target_filename = f"{match.group(1)}.html"
                if target_filename not in id_files.get(target, set()):
                    broken_counter[(href, filename)] += 1
    broken_href = sum(broken_counter.values())
    for (href, filename), count in sorted(broken_counter.items()):
        errors.append({
            "type": "broken_href",
            "href": href,
            "target": href[1:],
            "occurrences": count,
            "file": f"pages/{filename}",
        })

    stub_file_count = sum(1 for fn in scanned_by_filename if fn[:-5] in stub_ids and fn not in expected_filenames)
    summary = {
        "total_pages": rendered_count,
        "corpus_pages": corpus_total,
        "expected_corpus_pages": EXPECTED_CORPUS_PAGES,
        "range": [start, end],
        "rendered_pages": rendered_count,
        "page_files": len(scanned_by_filename),
        "stub_pages": stub_file_count,
        "missing_links": missing_links,
        "missing_sup": missing_sup,
        "extra_links": extra_links,
        "extra_sup": extra_sup,
        "duplicate_ids": duplicate_ids,
        "broken_href": broken_href,
        "error_count": len(errors),
    }
    return summary, errors


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS)
    parser.add_argument("--out-dir", "--output-dir", dest="out_dir", type=Path,
                        default=DEFAULT_OUT_DIR)
    parser.add_argument("--patch-queue", type=Path, default=DEFAULT_PATCH_QUEUE)
    parser.add_argument("--start", type=int, default=None,
                        help="halaman awal yang diharapkan (default: dari nav_index.json)")
    parser.add_argument("--end", type=int, default=None,
                        help="halaman akhir yang diharapkan (default: dari nav_index.json)")
    return parser.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    summary, errors = verify(args)
    patch_queue = args.patch_queue.resolve()

    ok = (
        summary["missing_links"] == 0
        and summary["missing_sup"] == 0
        and summary["duplicate_ids"] == 0
        and summary["broken_href"] == 0
        and summary["error_count"] == 0
        and summary["total_pages"] == (summary["range"][1] - summary["range"][0] + 1)
    )

    if ok:
        if patch_queue.exists():
            try:
                patch_queue.unlink()
            except OSError:
                pass
        print(
            f"total_pages={summary['total_pages']} "
            f"range={summary['range'][0]:04d}-{summary['range'][1]:04d} "
            f"page_files={summary['page_files']} stub_pages={summary['stub_pages']} "
            f"missing_links={summary['missing_links']} "
            f"missing_sup={summary['missing_sup']} "
            f"duplicate_ids={summary['duplicate_ids']} "
            f"broken_href={summary['broken_href']}",
            flush=True,
        )
        return 0

    write_patch_queue(patch_queue, summary, errors)
    print(
        f"total_pages={summary['total_pages']} "
        f"range={summary['range'][0]:04d}-{summary['range'][1]:04d} "
        f"page_files={summary['page_files']} stub_pages={summary['stub_pages']} "
        f"missing_links={summary['missing_links']} "
        f"missing_sup={summary['missing_sup']} "
        f"duplicate_ids={summary['duplicate_ids']} "
        f"broken_href={summary['broken_href']} "
        f"errors={len(errors)} patch_queue={patch_queue}",
        flush=True,
    )
    return 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except BrokenPipeError:
        sys.exit(0)
