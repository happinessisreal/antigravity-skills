---
name: booklet-toc
description: >-
  Create, clean, or complete a print-book-grade, numbered Table of Contents
  (plus clickable links, PDF outline bookmarks, and Roman-numeral front-matter
  numbering) for both 2-up booklet-imposed PDFs and standard 1-up single-page
  PDF books. Automatically detects existing TOCs (including image or
  custom-font headers), strips ebook/non-content fluff while keeping real
  chapters plus Index, Bibliography, References, Glossary, and Appendix,
  numbers Foreword/Preface pages in Roman numerals, and runs fast parallel
  batches with built-in per-book QA auditing.
---

# Book & Booklet Table of Contents Generator

This skill adds, cleans, or completes a seamless, native print-book Table of Contents for **both 2-up booklet-imposed PDFs and standard 1-up PDF books**, always preserving the PDF's original format.

## Print-Book Content Policy (Default)

Normal print books keep their TOC focused on real book content and scholarly reference back-matter—never ebook navigation junk:

- **Included**: `Introduction` / `Prologue`, `Parts`, `Chapters` / `Sections` (up to 3 clean hierarchy levels), `Conclusion` / `Epilogue` / `Afterword`, `Appendix`, `Glossary`, `Bibliography` / `Select Bibliography`, `References`, and `Index`.
- **Excluded from TOC**: `Cover`, `Title Page`, `Half Title`, `Copyright` / `EULA`, `Dedication`, `Epigraph`, `Foreword`, `Preface`, `Acknowledgments` / `Acknowledgements`, `Notes` / `Endnotes`, `About the Author` / `Contributors`, `Also by ...`, `Praise for ...`, `About the Publisher`, `Discover More`, `Discussion Questions`, `Note to the Reader`, `Author's Note`, `Cast of Characters`, `Maps` / `Illustrations` / `Photographs`, `List of Figures/Tables/Abbreviations`, `Figure X.Y` / `Table X.Y`, `Image/Photo/Text Credits`, `Chronology`, and `Further Reading`.
- **Roman-numeral front matter**: All generated/rebuilt TOC pages **and** all `Foreword` / `Preface` pages (including standalone Foreword/Preface pages not listed in the original TOC) are automatically numbered with continuous lowercase Roman numerals (`i`, `ii`, `iii`, ...) matching the book's exact footer style, while body chapters keep their original Arabic page numbers intact.

## Behavior by TOC State & Format

| Existing TOC State | Action |
|---|---|
| **Clean numbered in-book TOC** | Skipped automatically (unless `--force` is passed). |
| **1-up existing TOC (numbered or unnumbered) containing ebook/non-content fluff, Foreword/Preface, or packed run-on sub-summaries** | Replaced cleanly **in-place** at the exact original TOC location (no extra TOC at page 1): strips non-content items, uses the clean PDF outline when the existing TOC packs sub-items into run-on paragraphs (`•` or `1. ... 2. ...`), renders up to 3 clean levels in book-matched typography (never inherited hyperlink-blue `#0000FF`), syncs PDF bookmarks, and renumbers Foreword/Preface pages in Roman numerals. (Pass `--keep-existing-layout` to stamp numbers without replacing.) |
| **Clean unnumbered in-book TOC (or any 2-up booklet unnumbered TOC)** | Resolves each entry's real page number (via existing links, PDF outline, or fast upper-bound heading search) and stamps right-aligned page numbers, dot leaders, and clickable links directly onto the existing TOC page(s) in matching font, size, and color—without altering page count or booklet imposition. |
| **No in-book TOC** | Generates a book-matched TOC (matching font family, sizes, margins, background, and footer/header style) and inserts it in the PDF's own format:<br>• **2-up booklet PDF** → Roman-numeral booklet-imposed front signature (`[iv \| i]`, `[ii \| iii]`, ...).<br>• **1-up standard PDF** → Single-page TOC inserted right after cover/title/copyright (before Dedication/Maps/Introduction), with Roman-numeral footers when the book has printed numbers, or final PDF page numbers when unnumbered. |

## Prerequisites

- Python 3 via `py` with `pymupdf` installed (`py -m pip install pymupdf`).
- Helper scripts:
  - [add_booklet_toc.py](./scripts/add_booklet_toc.py) — main engine (supports automatic multi-core parallel batches via `--workers`).
  - [audit_toc_output.py](./scripts/audit_toc_output.py) — automated parallel per-book QA auditor.

## Workflow

1. **Dry-run scan first** to inspect detected format (`2-up booklet` vs `1-up standard`), TOC state (`SKIP`, `CLEAN-REPLACE`, `NUMBER-EXISTING`, or `GENERATE`), detected fonts/sizes, and resolved entries:
   ```powershell
   py -u "$HOME\.gemini\config\skills\booklet-toc\scripts\add_booklet_toc.py" --input "<book_or_folder>" --dry-run
   ```

2. **Generate, clean-replace, or number the TOC** into an output folder (never overwrite originals unless the user explicitly asks; folder inputs automatically parallelize across CPU cores):
   ```powershell
   py -u "$HOME\.gemini\config\skills\booklet-toc\scripts\add_booklet_toc.py" --input "<book_or_folder>" --output-dir "TOC_Output" --preview
   ```
   Optional flags:
   - `--workers N`: parallel worker count for folders (`0` = auto `min(8, cpu_count)`, `1` = sequential).
   - `--mode auto|booklet|standard`: override automatic 2-up vs 1-up format detection.
   - `--insert-at N`: for 1-up PDFs without a TOC, force 0-based insertion page index `N`.
   - `--keep-existing-layout`: stamp numbers onto existing unnumbered TOCs without cleaning/replacing non-content items.
   - `--ignore-outline`: ignore existing PDF sidebar bookmarks and extract headings from page text instead.
   - `--force`: generate a fresh TOC even if an in-book TOC already exists.

3. **Run the automated per-book QA audit** across the output folder:
   ```powershell
   py -u "$HOME\.gemini\config\skills\booklet-toc\scripts\audit_toc_output.py" --src "<book_or_folder>" --out "TOC_Output"
   ```
   Verify **0 ISSUES** across all books: TOC placement, monotonic page numbers, target-page footer match, consistent chapter hierarchy, no overlaps, no hyperlink-blue text, no packed run-on lines, no un-romanized Foreword/Preface pages, and no leftover non-content fluff.

4. **Visually verify rendered previews**:
   - Inspect representative rendered TOC previews (`*_toc_sheet*.png`, `*_toc_page*.png`, `*_toc_clean_*.png`, `*_toc_numbered_*.png`), Roman-numbered Foreword/Preface previews (`*_roman_fp_*.png`), **and** `*_book_sample.png` using `read_file` to confirm:
     - Font family, sizes, colors, margins, and footer/header style match the book cleanly.
     - Hierarchy (L1/L2/L3 indentation & bolding) is consistent across all chapters and pages.
     - No collisions, widowed Level-1 headings, drop-cap artifacts, or stray overflow pages remain.
     - For **2-up booklets**, entries are in true printed page order (`1..N`) and front signature imposition is a valid multiple of 4 half-pages (`[iv | i]`, `[ii | iii]`, ...).
   - Remove temporary `*_toc_*.png`, `*_roman_fp_*.png`, and `*_book_sample.png` preview files from the output folder once verified.

## Edge Cases Handled Automatically

- **Image or custom-font TOC headers:** When a book's `"Contents"` title is an image (e.g., artwork/calligraphy) or custom non-Unicode font encoding, Pass 2 detects the preexisting TOC via dense forward internal `LINK_GOTO` links in front matter.
- **Soft hyphens (`\xad`) and null bytes (`\x00`):** Stripped before header matching and outline extraction so hyphenated EPUB-PDFs (`Con\xadtents`) are detected cleanly.
- **Multi-page TOC boundaries & 1–3 line overflow pages:** Uses link coverage and link-target exclusion to stop cleanly before prefaces/epigraphs/introductions while absorbing 1–3 line trailing overflow pages (such as a lone `Index` or `Copyright` line).
- **Per-page indent shifts & cross-page wrapped titles:** Computes base indentation per TOC page so scaled pages keep consistent L1/L2 levels, merges cross-page wrapped titles, preserves multi-span bold rows, and keeps indented Level-2 first subheadings separate from their parent chapters.
- **Packed run-on sub-summaries:** When an existing TOC packs sub-items into `•`-separated or `1. ... 2. ...` inline paragraphs, automatically switches to the book's clean 3-level PDF outline (cleaning glued digits like `1Introduction` and internal anchor IDs like `ch04fn05`).
- **Typography & title healing:** Sanitizes inherited hyperlink-blue (`#0000FF`) TOC colors back to black, auto-heals broken drop-cap outline words (`: xport Restrictions` → `: Export Restrictions`), uses apostrophe-safe title casing (`What's`, `We're`), prevents years (`1917`, `2017`) and table dates from being misread as page numbers, and guards unlinked 1-word dead TOC entries against false body matches.
- **Rotated pages & suppressed opener numbers:** Transforms coordinates via `rotation_matrix`/`derotation_matrix`, infers suppressed page numbers on chapter openers, and scans front matter for standalone `Foreword`/`Preface` pages to apply Roman numerals.
