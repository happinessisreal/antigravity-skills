#!/usr/bin/env python3
"""
Automated per-book QA auditor for booklet-toc output PDFs.

Checks every processed PDF individually for:
  1. TOC presence and placement (never page 1 before cover/title on 1-up books)
  2. Monotonic page numbers (no backward jumps)
  3. Target-page footer verification (displayed TOC page matches target footer)
  4. Consistent chapter hierarchy (no mixed L1/L2 numbered chapters)
  5. Packed run-on lines ("•" or "1. ... 2. ...") or ellipsis truncations
  6. Horizontal text collisions/overlaps on TOC pages
  7. Inherited bright hyperlink-blue TOC text
  8. Un-romanized Foreword/Preface pages
  9. Leftover non-content fluff (Cover, Title Page, Copyright, Acknowledgments, Notes, etc.)

Usage:
    py audit_toc_output.py --src "path/to/originals" --out "TOC_Output"
    py audit_toc_output.py --out "TOC_Output"
"""

from __future__ import annotations

import argparse
import concurrent.futures
import os
import re
import sys
import pymupdf

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import add_booklet_toc as abt


def _audit_one(args: tuple[str, str | None, str]) -> dict:
    fname, src_path, out_path = args
    issues: list[str] = []
    warnings: list[str] = []

    if not os.path.exists(out_path):
        return {
            "file": fname,
            "status": "SKIPPED",
            "toc_pages": [],
            "entries": 0,
            "issues": [],
            "warnings": ["Not in output folder (skipped as already clean/numbered)"],
        }

    doc = pymupdf.open(out_path)
    layout = abt.detect_layout(doc)

    # Locate TOC pages in output PDF
    toc_pages: list[int] = []
    if layout["is_two_up"]:
        for i in range(min(12, len(doc))):
            lines = abt.extract_visual_lines(doc[i])
            if any(abt.TOC_HEADER_RE.match(ln.text) for ln in lines[:6]):
                toc_pages.append(i)
    else:
        for i in range(min(45, len(doc))):
            lines = abt.extract_visual_lines(doc[i])
            if not lines:
                continue
            if any(abt.TOC_HEADER_RE.match(ln.text) for ln in lines[:3]):
                toc_pages.append(i)
                for j in range(i + 1, min(len(doc), i + 50)):
                    lks = [l for l in doc[j].get_links() if l.get("kind") == pymupdf.LINK_GOTO and "page" in l]
                    jlines = abt.extract_visual_lines(doc[j])
                    if not lks or not jlines:
                        break
                    targets = {
                        int(l["page"])
                        for tp in toc_pages
                        for l in doc[tp].get_links()
                        if l.get("kind") == pymupdf.LINK_GOTO and "page" in l
                    }
                    if j in targets:
                        break
                    lr = [pymupdf.Rect(l["from"]) for l in lks]
                    linked_lns = sum(1 for ln in jlines if any(not (ln.bbox & r).is_empty for r in lr))
                    has_roman_footer = any(
                        abt.is_roman_numeral(ln.text.strip())
                        for ln in jlines
                        if ln.bbox.y0 > layout["ph"] * 0.86
                    )
                    if linked_lns >= max(2, int(len(jlines) * 0.45)) or (len(jlines) <= 4 and linked_lns >= 1 and has_roman_footer):
                        toc_pages.append(j)
                    else:
                        break
                break

    if not toc_pages:
        issues.append("CRITICAL: Could not locate TOC pages in output PDF")
    elif not layout["is_two_up"] and toc_pages[0] == 0:
        issues.append("PLACEMENT: 1-up TOC starts on page 1 (before cover/title)")

    outline = doc.get_toc()
    if not outline:
        issues.append("OUTLINE: Missing PDF sidebar bookmarks")

    # Visual checks on TOC pages
    blue_toc_text = False
    overlaps: list[str] = []
    ellipsis_hits = 0
    for tp in toc_pages:
        page = doc[tp]
        lines = abt.extract_visual_lines(page)
        for ln in lines:
            if abt.TOC_HEADER_RE.match(ln.text):
                continue
            r, g, b = ln.color
            if b > 0.65 and r < 0.35 and g < 0.35:
                blue_toc_text = True
            if "..." in ln.text:
                ellipsis_hits += 1
        rows = abt._group_visual_rows(lines)
        for row in rows:
            for k in range(len(row) - 1):
                if row[k].bbox.x1 > row[k + 1].bbox.x0 + 1.5:
                    overlaps.append(f"p.{tp+1}: {row[k].text[:25]!r} overlaps {row[k+1].text[:15]!r}")

    # Outline & page-number accuracy checks
    prev_pnum = -1
    non_mono: list[str] = []
    footer_mismatches: list[str] = []
    bloat_hits: list[str] = []
    packed_hits: list[str] = []
    ch_levels: dict[int, list[str]] = {}

    for lvl, raw_t, p1 in outline:
        m = re.search(r"\(p\.\s*(\d+|[ivxlcdm]+)\)\s*$", raw_t, re.I)
        disp = m.group(1) if m else None
        clean_t = re.sub(r"\s*\(p\.\s*[^)]+\)\s*$", "", raw_t).strip()

        if abt.EBOOK_BLOAT_RE.match(clean_t) or abt.FOREWORD_PREFACE_RE.match(clean_t):
            bloat_hits.append(clean_t)
        if "•" in clean_t or re.search(r"\b1\.\s+\S+.*\b2\.\s+\S+", clean_t):
            packed_hits.append(clean_t[:55])
        if lvl <= 2 and re.match(r"(?i)^(?:chapter\s+\w+|\d+[:.])\s+\S", clean_t):
            ch_levels.setdefault(lvl, []).append(clean_t[:35])

        if disp and disp.isdigit():
            val = int(disp)
            if val < prev_pnum:
                non_mono.append(f"{clean_t[:35]!r}: {prev_pnum} -> {val}")
            prev_pnum = val

            t_idx = p1 - 1
            if not layout["is_two_up"] and 0 <= t_idx < len(doc):
                t_lines = abt.extract_visual_lines(doc[t_idx])
                t_footers = [abt._is_page_number_line(ln, layout) for ln in t_lines]
                t_nums = [a for a, r in t_footers if a is not None]
                t_romans = [r for a, r in t_footers if r is not None]
                if t_nums and val not in t_nums:
                    footer_mismatches.append(f"{clean_t[:28]!r}: TOC p.{val} vs footer {t_nums} on PDF p.{p1}")
                elif t_romans and not t_nums:
                    footer_mismatches.append(f"{clean_t[:28]!r}: TOC p.{val} vs Roman {t_romans} on PDF p.{p1}")

    # Check for standalone Foreword/Preface pages still carrying Arabic footers (1-up)
    arabic_fp: list[tuple[int, str, list[int]]] = []
    if not layout["is_two_up"]:
        for i in range(min(45, len(doc))):
            if i in toc_pages:
                continue
            lines = abt.extract_visual_lines(doc[i])
            if any(abt.FOREWORD_PREFACE_RE.match(ln.text.strip()) and ln.size >= layout["body_size"] * 1.15 for ln in lines[:3]):
                anums = [a for a, _ in (abt._is_page_number_line(ln, layout) for ln in lines) if a is not None]
                if anums:
                    arabic_fp.append((i + 1, lines[0].text[:30], anums))

    if blue_toc_text:
        issues.append("COLOR: TOC contains bright hyperlink-blue text")
    if overlaps:
        issues.append(f"OVERLAP ({len(overlaps)}): {overlaps[:3]}")
    if non_mono:
        issues.append(f"NON-MONOTONIC ({len(non_mono)}): {non_mono[:3]}")
    if footer_mismatches:
        issues.append(f"FOOTER-MISMATCH ({len(footer_mismatches)}): {footer_mismatches[:3]}")
    if bloat_hits:
        issues.append(f"NON-CONTENT-FLUFF ({len(bloat_hits)}): {bloat_hits[:5]}")
    if packed_hits:
        issues.append(f"PACKED-RUN-ON ({len(packed_hits)}): {packed_hits[:3]}")
    if len([k for k, v in ch_levels.items() if len(v) >= 2]) > 1:
        issues.append(f"MIXED-CHAPTER-LEVELS: { {k: len(v) for k, v in sorted(ch_levels.items())} }")
    if arabic_fp:
        issues.append(f"ARABIC-FOREWORD/PREFACE: {arabic_fp}")
    if ellipsis_hits > 0:
        warnings.append(f"ELLIPSIS-TRUNCATIONS: {ellipsis_hits} line(s) truncated with '...'")

    doc.close()
    return {
        "file": fname,
        "status": "ISSUES" if issues else ("WARN" if warnings else "CLEAN"),
        "toc_pages": [p + 1 for p in toc_pages],
        "entries": len(outline),
        "issues": issues,
        "warnings": warnings,
    }


def main():
    parser = argparse.ArgumentParser(description="Per-book QA auditor for booklet-toc output PDFs.")
    parser.add_argument("--out", required=True, help="Output folder containing processed PDFs.")
    parser.add_argument("--src", default=None, help="Optional original input folder to detect skipped PDFs.")
    parser.add_argument("--workers", type=int, default=0, help="Worker processes (0 = auto).")
    args = parser.parse_args()

    if args.src and os.path.isdir(args.src):
        names = sorted(f for f in os.listdir(args.src) if f.lower().endswith(".pdf"))
        tasks = [(f, os.path.join(args.src, f), os.path.join(args.out, f)) for f in names]
    else:
        names = sorted(f for f in os.listdir(args.out) if f.lower().endswith(".pdf"))
        tasks = [(f, None, os.path.join(args.out, f)) for f in names]

    if not tasks:
        print("No PDFs found to audit.")
        return

    workers = args.workers if args.workers > 0 else min(8, os.cpu_count() or 4)
    if len(tasks) <= 1 or workers <= 1:
        results = [_audit_one(t) for t in tasks]
    else:
        with concurrent.futures.ProcessPoolExecutor(max_workers=min(workers, len(tasks))) as ex:
            results = list(ex.map(_audit_one, tasks))

    clean = sum(1 for r in results if r["status"] == "CLEAN")
    warn = sum(1 for r in results if r["status"] == "WARN")
    bad = sum(1 for r in results if r["status"] == "ISSUES")
    skip = sum(1 for r in results if r["status"] == "SKIPPED")
    print(f"=== TOC QA AUDIT ({len(results)} PDFs): {clean} CLEAN, {warn} WARN, {bad} ISSUES, {skip} SKIPPED ===\n")

    for idx, r in enumerate(results, 1):
        tps = f"{r['toc_pages'][0]}-{r['toc_pages'][-1]} ({len(r['toc_pages'])}p)" if r["toc_pages"] else "NONE"
        print(f"[{idx:02d}] {r['status']:7s} | TOC={tps:12s} | entries={r['entries']:3d} | {r['file'][:55]}")
        for iss in r["issues"]:
            print(f"       [ISSUE] {iss}")
        for w in r["warnings"]:
            print(f"       [WARN]  {w}")

    if bad > 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
