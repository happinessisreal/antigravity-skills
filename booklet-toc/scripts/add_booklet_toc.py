#!/usr/bin/env python3
"""
Add or complete a book-matched, numbered Table of Contents (plus clickable links
and PDF outline bookmarks) for both 2-up booklet-imposed PDFs and standard 1-up
single-page PDF books.

Behavior by existing TOC state:
  1. Numbered in-book TOC exists   -> Skip (unless --force is passed).
  2. Unnumbered in-book TOC exists -> Resolve real page numbers and stamp them
                                      directly onto the existing TOC page(s) in
                                      matching font, size, and color.
  3. No in-book TOC exists         -> Generate a book-matched TOC and insert it,
                                      preserving the PDF's format (2-up front
                                      signature for booklets; 1-up pages for
                                      standard PDFs).

Usage:
    py add_booklet_toc.py --input "path/to/book.pdf" --output-dir "TOC_Output" --preview
    py add_booklet_toc.py --input "path/to/folder" --dry-run
    py add_booklet_toc.py --input "path/to/book.pdf" --mode standard --output-dir "TOC_Output"
"""

from __future__ import annotations

import argparse
from collections import Counter
import concurrent.futures
import contextlib
from dataclasses import dataclass, field
from difflib import SequenceMatcher
import io
import os
import re
import sys
import time
from typing import Optional
import pymupdf


# ---------------------------------------------------------------------------
# Font Catalog (Windows TTF lookup + serif/sans/mono book-font matching)
# ---------------------------------------------------------------------------

WINDOWS_FONTS_DIR = r"C:\Windows\Fonts"

# family_key -> (regular_ttf, bold_ttf, italic_ttf, base14_reg, base14_bold, base14_ital)
FONT_CATALOG: dict[str, tuple[str, str, str, str, str, str]] = {
    "times": ("times.ttf", "timesbd.ttf", "timesi.ttf", "tiro", "tibo", "tiit"),
    "garamond": ("GARA.TTF", "GARABD.TTF", "GARAIT.TTF", "tiro", "tibo", "tiit"),
    "georgia": ("georgia.ttf", "georgiab.ttf", "georgiai.ttf", "tiro", "tibo", "tiit"),
    "palatino": ("pala.ttf", "palab.ttf", "palai.ttf", "tiro", "tibo", "tiit"),
    "bookantiqua": ("BKANT.TTF", "ANTQUAB.TTF", "ANTQUAI.TTF", "tiro", "tibo", "tiit"),
    "bookman": ("BOOKOS.TTF", "BOOKOSB.TTF", "BOOKOSI.TTF", "tiro", "tibo", "tiit"),
    "baskerville": ("BASKVILL.TTF", "georgiab.ttf", "georgiai.ttf", "tiro", "tibo", "tiit"),
    "centuryschoolbook": ("CENSCBK.TTF", "SCHLBKB.TTF", "SCHLBKI.TTF", "tiro", "tibo", "tiit"),
    "constantia": ("constan.ttf", "constanb.ttf", "constani.ttf", "tiro", "tibo", "tiit"),
    "cambria": ("constan.ttf", "cambriab.ttf", "cambriai.ttf", "tiro", "tibo", "tiit"),
    "arial": ("arial.ttf", "arialbd.ttf", "ariali.ttf", "helv", "hebo", "heit"),
    "calibri": ("calibri.ttf", "calibrib.ttf", "calibrii.ttf", "helv", "hebo", "heit"),
    "verdana": ("verdana.ttf", "verdanab.ttf", "verdanai.ttf", "helv", "hebo", "heit"),
    "trebuchet": ("trebuc.ttf", "trebucbd.ttf", "trebucit.ttf", "helv", "hebo", "heit"),
    "segoe": ("segoeui.ttf", "segoeuib.ttf", "segoeuii.ttf", "helv", "hebo", "heit"),
    "tahoma": ("tahoma.ttf", "tahomabd.ttf", "ariali.ttf", "helv", "hebo", "heit"),
    "gillsans": ("GIL_____.TTF", "GILB____.TTF", "GILI____.TTF", "helv", "hebo", "heit"),
    "centurygothic": ("GOTHIC.TTF", "GOTHICB.TTF", "GOTHICI.TTF", "helv", "hebo", "heit"),
    "courier": ("cour.ttf", "courbd.ttf", "couri.ttf", "cour", "cobo", "coit"),
    "consolas": ("consola.ttf", "consolab.ttf", "consolai.ttf", "cour", "cobo", "coit"),
}

# Map common PDF embedded font family substrings to the closest catalog entry
FONT_ALIASES: list[tuple[str, str]] = [
    ("garamond", "garamond"),
    ("ebgaramond", "garamond"),
    ("sabon", "garamond"),
    ("bembo", "garamond"),
    ("caslon", "garamond"),
    ("janson", "garamond"),
    ("cormorant", "garamond"),
    ("crimson", "garamond"),
    ("georgia", "georgia"),
    ("charter", "georgia"),
    ("merriweather", "georgia"),
    ("lora", "georgia"),
    ("minion", "palatino"),
    ("palatino", "palatino"),
    ("pagella", "palatino"),
    ("optima", "palatino"),
    ("bookantiqua", "bookantiqua"),
    ("antiqua", "bookantiqua"),
    ("bookman", "bookman"),
    ("baskerville", "baskerville"),
    ("schoolbook", "centuryschoolbook"),
    ("century", "centuryschoolbook"),
    ("constantia", "constantia"),
    ("cambria", "cambria"),
    ("times", "times"),
    ("nimbusrom", "times"),
    ("liberationserif", "times"),
    ("dejavuserif", "georgia"),
    ("libertine", "garamond"),
    ("gentium", "palatino"),
    ("utopia", "georgia"),
    ("calibri", "calibri"),
    ("carlito", "calibri"),
    ("segoe", "segoe"),
    ("inter", "segoe"),
    ("roboto", "arial"),
    ("opensans", "segoe"),
    ("sourcesans", "segoe"),
    ("notosans", "segoe"),
    ("lato", "calibri"),
    ("myriad", "segoe"),
    ("frutiger", "segoe"),
    ("helvetica", "arial"),
    ("arial", "arial"),
    ("nimbussan", "arial"),
    ("liberationsans", "arial"),
    ("dejavusans", "verdana"),
    ("verdana", "verdana"),
    ("trebuchet", "trebuchet"),
    ("tahoma", "tahoma"),
    ("gillsans", "gillsans"),
    ("futura", "centurygothic"),
    ("avenir", "centurygothic"),
    ("montserrat", "centurygothic"),
    ("gothic", "centurygothic"),
    ("consolas", "consolas"),
    ("courier", "courier"),
    ("mono", "consolas"),
]

SKIP_SUBHEADINGS = {
    "oceanofpdf.com",
    "daily dose",
    "z-library",
    "table of contents",
    "contents",
    "cover",
    "cover page",
    "front cover",
    "back cover",
    "title page",
    "copyright",
    "copyright page",
    "copyright notice",
    "half title",
    "half-title",
    "dedication",
    "epigraph",
    "epigraphs",
    "about the publisher",
    "image descriptions",
    "discover more",
}

# Anchored pattern matching non-content front/back-matter (ebook navigation,
# legal pages, acknowledgments, author bios, notes, bibliography, index, etc.)
# that does NOT belong in a clean content-only Table of Contents.
EBOOK_BLOAT_RE = re.compile(
    r"(?i)^(?:"
    # Cover / Title / Copyright / Legal / Publisher / Ebook nav
    r"cover(?:\s+page)?|front\s+cover|back\s+cover|"
    r"title(?:\s+page)?|half[\s\-]?title(?:\s+page)?|full\s+title|"
    r"cover\s+title\s+page|title\s+page\s+copyright(?:\s+notice|\s+page)?|"
    r"copyright(?:\s+(?:page|notice|information|info|&.*|and.*|acknowledg[e]?ments))?|"
    r"end\s+user\s+license\s+agreement|eula|license(?:\s+agreement)?|legal(?:\s+notice)?|"
    r"table\s+of\s+contents|contents|brief\s+contents|"
    r"also\s+by\b.*|also\s+available\s+from\b.*|other\s+books\s+by\b.*|books\s+by\b.*|by\s+the\s+same\s+author\b.*|"
    r"(?:more\s+|advance\s+|more\s+advance\s+|critical\s+)?praise\s+for\b.*|acclaim\s+for\b.*|"
    r"about\s+the\s+publisher|publisher['’]?s?\s+note:?|an\s+invitation\s+from\s+the\s+publisher|"
    r"discover\s+more|newsletter|sign\s+up\b.*|advertisement|preview\b.*|excerpt\b.*|"
    r"discussion\s+questions?\b.*|reading\s+group\s+guide\b.*|step\s+into\s+the\s+weave\b.*|join\s+the\s+.*\s+community\b.*|"
    r"colophon|imprint|begin\s+reading|start\s+reading|front\s+matter|back\s+matter|navigation|e[\-]?book\b.*|"
    # Front-matter non-chapter sections
    r"dedication|epigraphs?|"
    r"(?:author['’]?s?|translator['’]?s?|editor['’]?s?)\s+notes?:?(?:\b.*)?|"
    r"a\s+note\s+(?:on|about|from|to|of)\b.*|note\s+(?:on|to)\b.*|dear\s+reader\b.*|"
    r"how\s+to\s+(?:use|read)\s+(?:this|the)\s+book|"
    r"cast\s+of\s+(?:principal\s+)?characters|dramatis\s+personae|"
    r"list\s+of\s+(?:abbreviations|acronyms|figures|tables|illustrations|maps|plates|boxes|contributors|learning\s+activities|images|charts|graphs)\b.*|"
    r"figure\s+\d+(?:\.\d+)*\b.*|table\s+\d+(?:\.\d+)*\b.*|"
    r"abbreviations|acronyms|maps|illustrations|photographs|plates|figures|charts|"
    # Back-matter non-chapter sections (keep Index, Bibliography, References, Glossary, and Appendix)
    r"acknowledg[e]?ments?(?:\s+and\s+.*)?|"
    r"(?:a\s+note\s+)?about\s+the\s+(?:author|authors|editor|editors|contributors?|book|translator)\b.*|"
    r"contributors?|biographies\s+of\s+contributors|"
    r"notes?|endnotes?|footnotes?|chapter\s+notes|source\s+notes|notes\s+and\s+.*|"
    r"(?:suggestions?\s+for\s+|recommended\s+|selected\s+|annotated\s+)?(?:further|recommended|suggested|additional)\s+reading(?:\s+and\s+.*)?|"
    r"(?:text\s+and\s+)?(?:image|photo(?:graph)?|illustration|picture|figure|art|text|permission)\s+credits?|credits|permissions|image\s+descriptions?|"
    r"chronology(?:\s+of\s+.*)?"
    r")\.?$"
)

PART_HEADING_RE = re.compile(
    r"(?i)^(?:part|book|act)\s+(?:[ivxlcdm]+|\d+|one|two|three|four|five|six|seven|eight|nine|ten)\b"
)

FOREWORD_PREFACE_RE = re.compile(
    r"(?i)^(?:(?:a|an|the)\s+|author['’]?s?\s+)?(?:forewords?|prefaces?)(?:\b|\s|:)"
)

TOC_HEADER_RE = re.compile(
    r"(?i)^\s*[♦•*—–\-~·❧]*\s*(t\s*a\s*b\s*l\s*e\s+o\s*f\s+c\s*o\s*n\s*t\s*e\s*n\s*t\s*s"
    r"|c\s*o\s*n\s*t\s*e\s*n\s*t\s*s)\s*[♦•*—–\-~·❧]*\s*$"
)

CHAPTER_MARKER_RE = re.compile(
    r"(?i)^(?:chapter|ch\.?|part|book|section|sec\.?|act|appendix|lesson|unit|module)\s+"
    r"(?:[ivxlcdm]+|\d+|one|two|three|four|five|six|seven|eight|nine|ten|"
    r"eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|"
    r"[a-z])\.?\s*[:\-—–]?$"
)

NAMED_SECTION_RE = re.compile(
    r"(?i)^(?:preface|foreword|introduction|prologue|epilogue|afterword|"
    r"acknowledgments?|acknowledgements?|conclusion|bibliography|references|"
    r"notes|endnotes|index|glossary|appendix(?:\s+[a-z\d]+)?|about the author|"
    r"dedication|author'?s note|translator'?s note)\s*$"
)

DECORATIVE_ONLY_RE = re.compile(r"^[\s♦•*—–\-~·❧§†‡°_=#|/\\•·.]+$")


# ---------------------------------------------------------------------------
# Data Structures
# ---------------------------------------------------------------------------

@dataclass
class FontSpec:
    family_key: str
    reg_font: pymupdf.Font
    bold_font: pymupdf.Font
    ital_font: pymupdf.Font
    reg_name: str
    reg_file: Optional[str]
    bold_name: str
    bold_file: Optional[str]
    ital_name: str
    ital_file: Optional[str]


@dataclass
class TextLine:
    text: str
    bbox: pymupdf.Rect          # Visual (display) coordinates
    baseline_y: float           # Visual baseline Y
    size: float
    font_name: str
    flags: int
    color: tuple[float, float, float]
    is_bold: bool
    is_italic: bool
    spans: list[dict] = field(default_factory=list)


@dataclass
class LogicalPage:
    pdf_page_idx: int
    side: str                   # "left", "right", or "full"
    bounds: pymupdf.Rect        # Visual half-page or full-page rect
    printed_num: Optional[int] = None
    roman_num: Optional[str] = None
    inferred_num: Optional[int] = None
    logical_order: int = 0
    lines: list[TextLine] = field(default_factory=list)

    @property
    def effective_num(self) -> Optional[int]:
        return self.printed_num if self.printed_num is not None else self.inferred_num


@dataclass
class TocEntry:
    level: int
    title: str
    display_page: str           # Printed page number (or final PDF page number)
    target_pdf_idx: int         # 0-based original PDF page index
    target_side: str = "full"


@dataclass
class ExistingTocItem:
    logical_page: LogicalPage
    lines: list[TextLine]       # One or more wrapped lines belonging to this TOC item
    title: str
    has_number: bool
    existing_num: Optional[str] = None


# ---------------------------------------------------------------------------
# Utility Helpers
# ---------------------------------------------------------------------------

def _smart_title_case(s: str) -> str:
    """Title-case an all-lowercase string without capitalizing letters after apostrophes (e.g. don't, we're)."""
    return re.sub(r"(?:^|[\s\"“‘(\[—–\-])([a-z])", lambda m: m.group(0).upper(), s)


def clean_text(s: str) -> str:
    s = s.replace("\xad", "").replace("\x00", "")
    return re.sub(r"\s+", " ", s).strip()


def normalize_for_match(s: str) -> str:
    s = s.lower()
    s = re.sub(r"[\u2018\u2019\u201c\u201d'\".,;:!?()\[\]—–\-_♦•*·~]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def to_roman(n: int) -> str:
    vals = [
        (100, "c"), (90, "xc"), (50, "l"), (40, "xl"),
        (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i"),
    ]
    res = ""
    for v, sym in vals:
        while n >= v:
            res += sym
            n -= v
    return res


def is_roman_numeral(s: str) -> bool:
    return bool(re.fullmatch(r"(?i)[ivxlcdm]+", s.strip())) and len(s.strip()) <= 7


def color_int_to_rgb(c: int) -> tuple[float, float, float]:
    r = ((c >> 16) & 0xFF) / 255.0
    g = ((c >> 8) & 0xFF) / 255.0
    b = (c & 0xFF) / 255.0
    return (round(r, 3), round(g, 3), round(b, 3))


def lighten_color(rgb: tuple[float, float, float], factor: float = 0.5) -> tuple[float, float, float]:
    return tuple(round(c + (1.0 - c) * factor, 3) for c in rgb)


def match_font_family(raw_font_name: str, flags: int = 0) -> str:
    """Map an embedded PDF font name + flags to a Windows TTF catalog key."""
    # Strip subset prefix like ABCDEF+
    name = raw_font_name.split("+")[-1]
    norm = re.sub(r"[^a-z0-9]", "", name.lower())
    for substr, key in FONT_ALIASES:
        if substr in norm:
            return key
    # Fallback using PyMuPDF span flags: bit 3 (8)=mono, bit 2 (4)=serif
    if flags & 8:
        return "consolas"
    if flags & 4:
        return "times"
    # Guess sans vs serif by common keywords
    if any(k in norm for k in ("sans", "goth", "grotesk", "helv", "neo")):
        return "arial"
    return "times"


def load_font_spec(family_key: str) -> FontSpec:
    entry = FONT_CATALOG.get(family_key, FONT_CATALOG["times"])
    reg_ttf, bold_ttf, ital_ttf, b14_reg, b14_bold, b14_ital = entry

    def _resolve(ttf_name: str, b14: str, tag: str):
        p = os.path.join(WINDOWS_FONTS_DIR, ttf_name)
        if os.path.exists(p):
            return pymupdf.Font(fontfile=p), f"f_{family_key}_{tag}", p
        return pymupdf.Font(b14), b14, None

    reg_f, reg_n, reg_p = _resolve(reg_ttf, b14_reg, "r")
    bold_f, bold_n, bold_p = _resolve(bold_ttf, b14_bold, "b")
    ital_f, ital_n, ital_p = _resolve(ital_ttf, b14_ital, "i")
    return FontSpec(
        family_key=family_key,
        reg_font=reg_f,
        bold_font=bold_f,
        ital_font=ital_f,
        reg_name=reg_n,
        reg_file=reg_p,
        bold_name=bold_n,
        bold_file=bold_p,
        ital_name=ital_n,
        ital_file=ital_p,
    )


def insert_text_visual(
    page: pymupdf.Page,
    vis_point: pymupdf.Point,
    text: str,
    fontname: str,
    fontsize: float,
    color: tuple[float, float, float],
    fontfile: Optional[str] = None,
):
    """Insert text at visual display coordinates, handling rotated PDF pages cleanly."""
    rot = page.rotation
    pt = vis_point * page.derotation_matrix if rot else vis_point
    kw = {"fontfile": fontfile} if fontfile else {}
    page.insert_text(
        pt,
        text,
        fontname=fontname,
        fontsize=fontsize,
        color=color,
        rotate=rot,
        **kw,
    )


def insert_link_visual(page: pymupdf.Page, vis_rect: pymupdf.Rect, target_page: int):
    """Insert a LINK_GOTO annotation at visual display coordinates."""
    r = vis_rect * page.derotation_matrix if page.rotation else vis_rect
    page.insert_link({
        "kind": pymupdf.LINK_GOTO,
        "from": r,
        "page": target_page,
    })


def extract_visual_lines(page: pymupdf.Page) -> list[TextLine]:
    """Extract all non-empty text lines in visual (display) coordinates."""
    rot_m = page.rotation_matrix
    raw_lines: list[TextLine] = []
    text_dict = page.get_text("dict")
    for b in text_dict.get("blocks", []):
        if b.get("type", 0) != 0:
            continue
        for l in b.get("lines", []):
            spans = [s for s in l.get("spans", []) if s.get("text", "").strip()]
            if not spans:
                continue
            txt = clean_text("".join(s["text"] for s in l["spans"]))
            if not txt:
                continue
            r = pymupdf.Rect(l["bbox"]) * rot_m
            # Dominant span (by character count) for style metadata
            dom = max(spans, key=lambda s: len(s["text"].strip()))
            max_sz = max(round(s["size"], 1) for s in spans)
            # Origin baseline transformed to visual coordinates
            orig_pt = pymupdf.Point(dom["origin"]) * rot_m
            # For 0°/180°/90°/270°, baseline_y in visual coords:
            # verify baseline lies within [r.y0, r.y1 + 2], else fallback to r.y1 - 0.2*size
            by = orig_pt.y
            if not (r.y0 - 2 <= by <= r.y1 + 3):
                by = r.y1 - max_sz * 0.2

            flags = int(dom.get("flags", 0))
            fname = str(dom.get("font", ""))
            is_bold = bool(flags & 16) or ("bold" in fname.lower()) or ("black" in fname.lower())
            is_italic = bool(flags & 2) or ("italic" in fname.lower()) or ("oblique" in fname.lower())
            col = color_int_to_rgb(int(dom.get("color", 0)))

            raw_lines.append(TextLine(
                text=txt,
                bbox=r,
                baseline_y=by,
                size=max_sz,
                font_name=fname,
                flags=flags,
                color=col,
                is_bold=is_bold,
                is_italic=is_italic,
                spans=spans,
            ))

    # Sort top-to-bottom, left-to-right
    raw_lines.sort(key=lambda ln: (round(ln.bbox.y0, 1), round(ln.bbox.x0, 1)))
    return raw_lines


# ---------------------------------------------------------------------------
# Layout & Style Detection
# ---------------------------------------------------------------------------

def detect_background_color(doc: pymupdf.Document, sample_indices: list[int]) -> Optional[tuple[float, float, float]]:
    """Detect tinted page background (e.g. cream/sepia paper) by sampling corner pixels."""
    colors = []
    # Pick middle body pages to avoid colorful covers
    mid_indices = sample_indices[len(sample_indices) // 4: max(1, (3 * len(sample_indices)) // 4)]
    if not mid_indices:
        mid_indices = sample_indices[:3]
    for idx in mid_indices[:4]:
        page = doc[idx]
        pix = page.get_pixmap(dpi=24, alpha=False)
        w, h = pix.width, pix.height
        if w < 10 or h < 10:
            continue
        samples = [
            pix.pixel(2, 2),
            pix.pixel(w - 3, 2),
            pix.pixel(2, h - 3),
            pix.pixel(w - 3, h - 3),
        ]
        # Quantize slightly to ignore compression noise
        avg = tuple(round(sum(p[c] for p in samples) / (4 * 255.0), 3) for c in range(3))
        # Ignore dark covers or pure white
        if min(avg) > 0.72:
            colors.append(avg)
    if not colors:
        return None
    med = tuple(round(sorted(c[i] for c in colors)[len(colors) // 2], 3) for i in range(3))
    # Only treat as tinted background if visibly off-white
    if max(1.0 - med[0], 1.0 - med[1], 1.0 - med[2]) > 0.03:
        return med
    return None


def detect_layout(doc: pymupdf.Document, mode_override: str = "auto") -> dict:
    """Detect format (booklet vs standard), dimensions, fonts, colors, margins, and footer style."""
    n_pages = len(doc)
    sample_step = max(1, n_pages // 40)
    sample_indices = list(range(0, n_pages, sample_step))

    # Median page dimensions (robust against oversized/undersized covers)
    widths = sorted(doc[i].rect.width for i in sample_indices)
    heights = sorted(doc[i].rect.height for i in sample_indices)
    pw = widths[len(widths) // 2]
    ph = heights[len(heights) // 2]
    half_w = pw / 2.0

    # Gather lines across sample pages
    size_counts: Counter[float] = Counter()
    all_sampled: list[tuple[int, list[TextLine]]] = []
    crossing_lines = 0
    body_lines_total = 0

    for idx in sample_indices:
        page = doc[idx]
        # Only sample pages matching body page dimensions
        if abs(page.rect.width - pw) > 15 or abs(page.rect.height - ph) > 15:
            continue
        lines = extract_visual_lines(page)
        all_sampled.append((idx, lines))
        for ln in lines:
            for s in ln.spans:
                t = s["text"].strip()
                if t:
                    size_counts[round(s["size"], 1)] += len(t)
            if ph * 0.12 < ln.bbox.y0 < ph * 0.88 and len(ln.text) > 12:
                body_lines_total += 1
                if ln.bbox.x0 < half_w - 15 and ln.bbox.x1 > half_w + 15:
                    crossing_lines += 1

    crossing_ratio = (crossing_lines / body_lines_total) if body_lines_total else 0.0
    if mode_override == "booklet":
        is_two_up = True
    elif mode_override == "standard":
        is_two_up = False
    else:
        is_two_up = (pw > ph * 1.15) and (crossing_ratio < 0.15)

    body_size = size_counts.most_common(1)[0][0] if size_counts else 11.0
    total_chars = sum(size_counts.values()) or 1

    # Dynamic heading thresholds from font-size distribution
    larger_sizes = sorted(
        sz for sz, cnt in size_counts.items()
        if sz >= body_size + 1.1 and cnt >= 4 and (cnt / total_chars) < 0.25
    )
    if larger_sizes:
        # Look for a clear major heading size
        big_candidates = [sz for sz in larger_sizes if sz >= body_size + 3.0]
        if big_candidates:
            major_min = min(big_candidates) - 0.3
            # Also check if there's an even larger primary chapter tier when many sizes exist
            if body_size + 4.5 <= max(big_candidates) and len(big_candidates) >= 3:
                # Keep subheadings distinct from major chapter titles
                top_sz = max(sz for sz in big_candidates if size_counts[sz] >= 10) if any(
                    size_counts[sz] >= 10 for sz in big_candidates
                ) else max(big_candidates)
                major_min = max(body_size + 3.0, min(body_size + 4.5, top_sz - 1.0))
        else:
            major_min = larger_sizes[0] - 0.2
        sub_min = body_size + 1.1
    else:
        major_min = body_size + 3.5
        sub_min = body_size + 1.2

    # Detect fonts, colors, margins, and footer/header style
    body_fonts: Counter[tuple[str, int]] = Counter()
    heading_fonts: Counter[tuple[str, int]] = Counter()
    body_colors: Counter[tuple[float, float, float]] = Counter()
    heading_colors: Counter[tuple[float, float, float]] = Counter()
    heading_sizes: list[float] = []

    left_xs, right_xs = [], []
    odd_xs, even_xs = [], []
    y_tops, y_bottoms = [], []

    bottom_nums, top_nums = [], []

    for idx, lines in all_sampled:
        for ln in lines:
            # Check for printed page numbers at bottom or top
            is_num_token = bool(re.fullmatch(r"\d{1,4}", ln.text))
            if is_num_token and ln.bbox.y0 > ph * 0.87:
                bottom_nums.append((idx, ln))
                continue
            if is_num_token and ln.bbox.y1 < ph * 0.13:
                top_nums.append((idx, ln))
                continue

            # Collect style stats
            if abs(ln.size - body_size) <= 0.8 and len(ln.text) >= 15:
                body_fonts[(ln.font_name, ln.flags)] += len(ln.text)
                body_colors[ln.color] += len(ln.text)
            elif ln.size >= major_min and len(ln.text) >= 2 and not DECORATIVE_ONLY_RE.match(ln.text):
                heading_fonts[(ln.font_name, ln.flags)] += len(ln.text)
                heading_colors[ln.color] += len(ln.text)
                heading_sizes.append(ln.size)

            # Collect text box margins from body area
            if ph * 0.10 < ln.bbox.y0 < ph * 0.88 and len(ln.text) >= 8:
                y_tops.append(ln.bbox.y0)
                y_bottoms.append(ln.bbox.y1)
                if is_two_up:
                    if ln.bbox.x1 < half_w - 15:
                        left_xs.append((ln.bbox.x0, ln.bbox.x1))
                    elif ln.bbox.x0 > half_w + 15:
                        right_xs.append((ln.bbox.x0, ln.bbox.x1))
                else:
                    if idx % 2 == 0:
                        even_xs.append((ln.bbox.x0, ln.bbox.x1))
                    else:
                        odd_xs.append((ln.bbox.x0, ln.bbox.x1))

    # Resolve margins
    def _bounds(pairs: list[tuple[float, float]], default: tuple[float, float]) -> tuple[float, float]:
        if len(pairs) < 3:
            return default
        x0s = sorted(p[0] for p in pairs)
        x1s = sorted(p[1] for p in pairs)
        return (
            round(x0s[max(0, int(len(x0s) * 0.05))], 1),
            round(x1s[min(len(x1s) - 1, int(len(x1s) * 0.95))], 1),
        )

    if is_two_up:
        left_bounds = _bounds(left_xs, (round(pw * 0.075, 1), round(half_w - pw * 0.065, 1)))
        right_bounds = _bounds(right_xs, (round(half_w + pw * 0.065, 1), round(pw * 0.925, 1)))
        # Guard against ragged-right or short-line books producing an overly narrow right edge
        if (left_bounds[1] - left_bounds[0]) < half_w * 0.62:
            left_bounds = (left_bounds[0], round(max(left_bounds[1], half_w - left_bounds[0]), 1))
        if (right_bounds[1] - right_bounds[0]) < half_w * 0.62:
            right_margin = right_bounds[0] - half_w
            right_bounds = (right_bounds[0], round(max(right_bounds[1], pw - right_margin), 1))
        odd_bounds = left_bounds
        even_bounds = right_bounds
    else:
        all_1up_xs = even_xs + odd_xs
        default_1up = (round(pw * 0.12, 1), round(pw * 0.88, 1))
        full_b = _bounds(all_1up_xs, default_1up)
        # Guard against ragged-right / short lines making the TOC look off-center
        if (full_b[1] - full_b[0]) < pw * 0.65 and full_b[0] < pw * 0.25:
            full_b = (full_b[0], round(max(full_b[1], pw - full_b[0]), 1))
        even_bounds = _bounds(even_xs, full_b)
        odd_bounds = _bounds(odd_xs, full_b)
        if (even_bounds[1] - even_bounds[0]) < pw * 0.65 and even_bounds[0] < pw * 0.25:
            even_bounds = (even_bounds[0], round(max(even_bounds[1], pw - even_bounds[0]), 1))
        if (odd_bounds[1] - odd_bounds[0]) < pw * 0.65 and odd_bounds[0] < pw * 0.25:
            odd_bounds = (odd_bounds[0], round(max(odd_bounds[1], pw - odd_bounds[0]), 1))
        # If margins are nearly identical, unify them
        if abs(even_bounds[0] - odd_bounds[0]) < 8 and abs(even_bounds[1] - odd_bounds[1]) < 8:
            even_bounds = odd_bounds = full_b
        left_bounds = even_bounds
        right_bounds = odd_bounds

    # Resolve page number placement & style
    if len(bottom_nums) >= len(top_nums) and len(bottom_nums) >= 3:
        footer_pos = "bottom"
        num_samples = bottom_nums
    elif len(top_nums) >= 3:
        footer_pos = "top"
        num_samples = top_nums
    else:
        footer_pos = "none"
        num_samples = []

    if num_samples:
        footer_ys = sorted(ln.baseline_y for _, ln in num_samples)
        footer_y = round(footer_ys[len(footer_ys) // 2], 1)
        footer_sizes = sorted(ln.size for _, ln in num_samples)
        footer_size = round(footer_sizes[len(footer_sizes) // 2], 1)
        footer_bold = sum(1 for _, ln in num_samples if ln.is_bold) > len(num_samples) / 2
        footer_color = Counter(ln.color for _, ln in num_samples).most_common(1)[0][0]
        # Detect center vs outer alignment
        center_hits = 0
        for _, ln in num_samples:
            cx = (ln.bbox.x0 + ln.bbox.x1) / 2.0
            if is_two_up:
                ref_c = ((left_bounds[0] + left_bounds[1]) / 2.0) if cx < half_w else ((right_bounds[0] + right_bounds[1]) / 2.0)
                span_w = (left_bounds[1] - left_bounds[0]) if cx < half_w else (right_bounds[1] - right_bounds[0])
            else:
                ref_c = pw / 2.0
                span_w = odd_bounds[1] - odd_bounds[0]
            if abs(cx - ref_c) < span_w * 0.18:
                center_hits += 1
        footer_align = "center" if center_hits >= len(num_samples) * 0.5 else "outer"
    else:
        footer_y = round(ph * 0.935, 1)
        footer_size = round(max(8.0, min(11.0, body_size * 0.85)), 1)
        footer_bold = False
        footer_color = body_colors.most_common(1)[0][0] if body_colors else (0.0, 0.0, 0.0)
        footer_align = "center"

    # Resolve font families & colors
    if body_fonts:
        bf_name, bf_flags = body_fonts.most_common(1)[0][0]
        body_family = match_font_family(bf_name, bf_flags)
    else:
        body_family = "times"

    if heading_fonts:
        hf_name, hf_flags = heading_fonts.most_common(1)[0][0]
        heading_family = match_font_family(hf_name, hf_flags)
    else:
        heading_family = body_family

    body_color = body_colors.most_common(1)[0][0] if body_colors else (0.0, 0.0, 0.0)
    heading_color = heading_colors.most_common(1)[0][0] if heading_colors else body_color
    bg_color = detect_background_color(doc, sample_indices)

    heading_size = (
        round(sorted(heading_sizes)[len(heading_sizes) // 2], 1)
        if heading_sizes
        else round(body_size * 1.65, 1)
    )
    toc_title_size = round(max(body_size * 1.45, min(body_size * 2.35, heading_size)), 1)

    y_top_body = round(sorted(y_tops)[max(0, int(len(y_tops) * 0.05))], 1) if len(y_tops) >= 5 else round(ph * 0.12, 1)
    y_bottom_body = round(sorted(y_bottoms)[min(len(y_bottoms) - 1, int(len(y_bottoms) * 0.95))], 1) if len(y_bottoms) >= 5 else round(ph * 0.87, 1)

    return {
        "mode": "booklet" if is_two_up else "standard",
        "is_two_up": is_two_up,
        "pw": round(pw, 2),
        "ph": round(ph, 2),
        "half_w": round(half_w, 2),
        "body_size": body_size,
        "major_min": round(major_min, 1),
        "sub_min": round(sub_min, 1),
        "heading_size": heading_size,
        "toc_title_size": toc_title_size,
        "body_family": body_family,
        "heading_family": heading_family,
        "body_color": body_color,
        "heading_color": heading_color,
        "footer_color": footer_color,
        "bg_color": bg_color,
        "left_bounds": left_bounds,
        "right_bounds": right_bounds,
        "even_bounds": even_bounds,
        "odd_bounds": odd_bounds,
        "y_top_body": y_top_body,
        "y_bottom_body": y_bottom_body,
        "footer_pos": footer_pos,
        "footer_y": footer_y,
        "footer_size": footer_size,
        "footer_bold": footer_bold,
        "footer_align": footer_align,
        "has_printed_nums": footer_pos != "none",
    }


# ---------------------------------------------------------------------------
# Logical Page Extraction + Suppressed Page-Number Inference
# ---------------------------------------------------------------------------

def _is_page_number_line(ln: TextLine, layout: dict) -> tuple[Optional[int], Optional[str]]:
    """Return (arabic_num, roman_str) if this line is a page number in footer/header zone."""
    ph = layout["ph"]
    fpos = layout["footer_pos"]
    in_bottom = ln.bbox.y0 > ph * 0.86
    in_top = ln.bbox.y1 < ph * 0.14

    if fpos == "bottom":
        if not in_bottom or abs(ln.baseline_y - layout["footer_y"]) > 18.0:
            return None, None
    elif fpos == "top":
        if not in_top or abs(ln.baseline_y - layout["footer_y"]) > 18.0:
            return None, None
    elif fpos == "none" and not (in_bottom or in_top):
        return None, None

    txt = ln.text.strip()
    if re.fullmatch(r"\d{1,4}", txt):
        return int(txt), None
    if is_roman_numeral(txt) and ln.size <= layout["body_size"] + 1.5:
        return None, txt.lower()
    return None, None


def build_logical_pages(doc: pymupdf.Document, layout: dict) -> list[LogicalPage]:
    """Build ordered LogicalPage list and infer suppressed printed page numbers."""
    pw, ph, half_w = layout["pw"], layout["ph"], layout["half_w"]
    pages: list[LogicalPage] = []

    if layout["is_two_up"]:
        # Map (sheet_idx, side) -> LogicalPage
        grid: dict[tuple[int, str], LogicalPage] = {}
        for s_idx, page in enumerate(doc):
            pr = page.rect
            hw = pr.width / 2.0
            lp_left = LogicalPage(
                pdf_page_idx=s_idx,
                side="left",
                bounds=pymupdf.Rect(0, 0, hw, pr.height),
            )
            lp_right = LogicalPage(
                pdf_page_idx=s_idx,
                side="right",
                bounds=pymupdf.Rect(hw, 0, pr.width, pr.height),
            )
            for ln in extract_visual_lines(page):
                cx = (ln.bbox.x0 + ln.bbox.x1) / 2.0
                target = lp_left if cx < hw else lp_right
                anum, rnum = _is_page_number_line(ln, layout)
                if anum is not None and target.printed_num is None:
                    target.printed_num = anum
                    continue
                if rnum is not None and target.roman_num is None:
                    target.roman_num = rnum
                    continue
                target.lines.append(ln)
            grid[(s_idx, "left")] = lp_left
            grid[(s_idx, "right")] = lp_right

        # Infer suppressed page numbers using booklet leaf & signature invariants!
        n_sheets = len(doc)
        for _ in range(4):
            changed = False
            for s in range(0, n_sheets - 1, 2):
                fr = grid[(s, "right")]      # front right = p
                bl = grid[(s + 1, "left")]   # back left  = p + 1
                br = grid[(s + 1, "right")]  # back right = q
                fl = grid[(s, "left")]       # front left = q + 1

                if fr.effective_num is not None and bl.effective_num is None:
                    bl.inferred_num = fr.effective_num + 1
                    changed = True
                elif bl.effective_num is not None and fr.effective_num is None and bl.effective_num > 1:
                    fr.inferred_num = bl.effective_num - 1
                    changed = True

                if br.effective_num is not None and fl.effective_num is None:
                    fl.inferred_num = br.effective_num + 1
                    changed = True
                elif fl.effective_num is not None and br.effective_num is None and fl.effective_num > 1:
                    br.inferred_num = fl.effective_num - 1
                    changed = True

            # Adjacent leaf +/-2 propagation inside the same signature
            for s in range(0, n_sheets - 3, 2):
                # Check if sheet s and s+2 share the same signature sum
                sum_s = None
                if grid[(s, "left")].effective_num and grid[(s, "right")].effective_num:
                    sum_s = grid[(s, "left")].effective_num + grid[(s, "right")].effective_num
                sum_n = None
                if grid[(s + 2, "left")].effective_num and grid[(s + 2, "right")].effective_num:
                    sum_n = grid[(s + 2, "left")].effective_num + grid[(s + 2, "right")].effective_num

                if sum_s and sum_n and sum_s == sum_n:
                    # Same signature! Check back sheets s+1 and s+3 too
                    for sh in (s, s + 1, s + 2, s + 3):
                        if sh < n_sheets:
                            lf, rt = grid[(sh, "left")], grid[(sh, "right")]
                            if lf.effective_num is not None and rt.effective_num is None:
                                cand = sum_s - lf.effective_num
                                if cand >= 1:
                                    rt.inferred_num = cand
                                    changed = True
                            elif rt.effective_num is not None and lf.effective_num is None:
                                cand = sum_s - rt.effective_num
                                if cand >= 1:
                                    lf.inferred_num = cand
                                    changed = True

                # Even if one sheet is missing one side, if front-right increases by 2 across leaves
                fr0, fr2 = grid[(s, "right")], grid[(s + 2, "right")]
                if fr0.effective_num is not None and fr2.effective_num is None:
                    # Only infer if s+4 confirms +4 progression
                    if s + 4 < n_sheets and grid[(s + 4, "right")].effective_num == fr0.effective_num + 4:
                        fr2.inferred_num = fr0.effective_num + 2
                        changed = True
                if not changed:
                    pass
            if not changed:
                break

        # Order logical pages in true reading order:
        # 1) Front matter (unnumbered or roman pages on earliest sheets before page 1)
        # 2) Numbered body pages sorted by effective_num (1..N)
        numbered = [lp for lp in grid.values() if lp.effective_num is not None]
        unnumbered = [lp for lp in grid.values() if lp.effective_num is None]

        # Order unnumbered front-matter half-pages by sheet index & booklet side
        # On front sheet (even): right comes before left; on back sheet (odd): left before right
        unnumbered.sort(
            key=lambda lp: (
                lp.pdf_page_idx,
                0 if ((lp.pdf_page_idx % 2 == 0 and lp.side == "right") or (lp.pdf_page_idx % 2 == 1 and lp.side == "left")) else 1,
            )
        )
        numbered.sort(key=lambda lp: (lp.effective_num, lp.pdf_page_idx))

        # Put front unnumbered pages (before first numbered body sheet or with roman/front content) first
        front_unnum = [lp for lp in unnumbered if lp.lines]
        pages = front_unnum + numbered
        for idx, lp in enumerate(pages):
            lp.logical_order = idx
    else:
        # 1-up standard PDF
        offsets: Counter[int] = Counter()
        for p_idx, page in enumerate(doc):
            lp = LogicalPage(
                pdf_page_idx=p_idx,
                side="full",
                bounds=pymupdf.Rect(page.rect),
                logical_order=p_idx,
            )
            for ln in extract_visual_lines(page):
                anum, rnum = _is_page_number_line(ln, layout)
                if anum is not None and lp.printed_num is None:
                    lp.printed_num = anum
                    continue
                if rnum is not None and lp.roman_num is None:
                    lp.roman_num = rnum
                    continue
                lp.lines.append(ln)
            if lp.printed_num is not None:
                offsets[lp.printed_num - p_idx] += 1
            pages.append(lp)

        # Infer suppressed page numbers on body pages using dominant offset
        if offsets:
            dom_offset, dom_count = offsets.most_common(1)[0]
            if dom_count >= 3:
                for lp in pages:
                    if lp.printed_num is None and lp.roman_num is None:
                        cand = lp.pdf_page_idx + dom_offset
                        if cand >= 1:
                            lp.inferred_num = cand

    return pages


# ---------------------------------------------------------------------------
# 3-Way Existing TOC Inspection
# ---------------------------------------------------------------------------

def _split_trailing_page_number(
    text: str,
    max_page_num: Optional[int] = None,
    allow_single_space: bool = True,
) -> tuple[str, Optional[str]]:
    """Check if a TOC line already ends with a page number (with or without dot leaders)."""
    def _valid_num(num: str) -> bool:
        if num.isdigit():
            val = int(num)
            if val <= 0:
                return False
            if max_page_num is not None and val > max_page_num:
                return False
        return True

    # Match dot leaders or multi-spaces followed by a trailing Arabic or Roman page number
    m = re.match(r"^(.*?)[\s.·•…_]{2,}(\d{1,4}|[ivxlcdm]{1,6})\s*$", text, re.I)
    if m and len(m.group(1).strip()) >= 2:
        num = m.group(2).strip()
        prefix = m.group(1).strip()
        if _valid_num(num) and not re.search(
            r"(?i)\b(?:chapter|part|book|section|volume|act|appendix|lesson)\s*$", prefix
        ):
            return prefix, num

    # Also handle single space before trailing 1-4 digit number (only when allowed)
    if allow_single_space:
        m2 = re.match(r"^(.*\S)\s+(\d{1,4})\s*$", text)
        if m2:
            prefix, num = m2.group(1).strip(), m2.group(2).strip()
            if (
                _valid_num(num)
                and len(prefix) >= 3
                and not re.search(
                    r"(?i)(?:\b(?:chapter|part|book|section|volume|act|appendix|lesson|unit|step|rule|law|no\.?|of|in|to|from|since|before|after|until|through|circa|c\.|a|an|the|and|or|by|for|at|on|vs\.?|year|years)|[#–—\-])\s*$",
                    prefix,
                )
                and not re.fullmatch(r"\d+", prefix)
            ):
                return prefix, num
    return text, None


def _group_visual_rows(lines: list[TextLine], tol: float = 3.5) -> list[list[TextLine]]:
    """Group TextLine objects that sit on the same horizontal visual baseline."""
    rows: list[list[TextLine]] = []
    for ln in sorted(lines, key=lambda l: (l.baseline_y, l.bbox.x0)):
        if rows and abs(ln.baseline_y - rows[-1][0].baseline_y) <= tol:
            rows[-1].append(ln)
        else:
            rows.append([ln])
    for row in rows:
        row.sort(key=lambda l: l.bbox.x0)
    return rows


def _looks_like_toc_continuation(
    doc: pymupdf.Document,
    toc_pages: list[LogicalPage],
    cand_lp: LogicalPage,
    toc_font_size: float,
    prev_is_numbered: bool,
    layout: dict,
    max_page_num: Optional[int] = None,
) -> bool:
    """Check whether the next logical page genuinely continues an existing TOC."""
    prev_lp = toc_pages[-1]
    if not cand_lp.lines or not prev_lp.lines:
        return False

    # A TOC only spills onto the next page if the previous TOC page got reasonably full
    ph = layout["ph"]
    prev_max_y = max(ln.bbox.y1 for ln in prev_lp.lines)
    if prev_max_y < ph * 0.58 and len(prev_lp.lines) < 10:
        return False

    # If previous TOC page was front matter and candidate starts printed body page 1, stop!
    if prev_lp.printed_num is None and cand_lp.printed_num == 1:
        return False

    # Check LINK_GOTO continuity and destination overlap
    toc_pdf_indices = {lp.pdf_page_idx for lp in toc_pages}
    toc_link_targets: set[int] = set()
    first_toc_link_cnt = 0
    for idx_t, tlp in enumerate(toc_pages):
        links = [
            lnk for lnk in doc[tlp.pdf_page_idx].get_links()
            if lnk.get("kind") == pymupdf.LINK_GOTO and "page" in lnk
        ]
        if idx_t == 0:
            first_toc_link_cnt = len(links)
        for lnk in links:
            toc_link_targets.add(int(lnk["page"]))

    # If any already-collected TOC page links directly to cand_lp, cand_lp is a destination chapter/front-matter page, NOT a TOC continuation!
    if cand_lp.pdf_page_idx not in toc_pdf_indices and cand_lp.pdf_page_idx in toc_link_targets:
        return False

    # If TOC page 1 is hyperlinked (>= 3 internal links), use link coverage directly!
    cand_links = [
        lnk for lnk in doc[cand_lp.pdf_page_idx].get_links()
        if lnk.get("kind") == pymupdf.LINK_GOTO and "page" in lnk
    ]
    if first_toc_link_cnt >= 3:
        if len(cand_links) == 0 and len(cand_lp.lines) >= 2:
            return False
        cand_link_rects = [pymupdf.Rect(lnk["from"]) for lnk in cand_links]
        linked_lines = sum(
            1 for ln in cand_lp.lines
            if any(not (ln.bbox & lr).is_empty for lr in cand_link_rects)
        )
        distinct_targets = {
            int(lnk["page"]) for lnk in cand_links
            if int(lnk["page"]) != cand_lp.pdf_page_idx
        }
        # If >= 35% of lines on cand_lp are hyperlinked TOC items pointing to >= 2 distinct pages,
        # it is unmistakably a TOC continuation page (even if titles are long or numbered).
        if len(distinct_targets) >= 2 and linked_lines >= max(2, int(len(cand_lp.lines) * 0.35)):
            return True
        # Also catch 1-3 line trailing TOC overflow pages where every line is an internal TOC link
        # (e.g. a lone "Index" or "Copyright" line spilling onto the next page).
        if 1 <= len(cand_lp.lines) <= 3 and len(distinct_targets) >= 1 and linked_lines == len(cand_lp.lines):
            return True
        # Conversely, if a hyperlinked TOC suddenly drops to < 25% linked lines (e.g. epigraphs
        # or prose with a couple footnote links), stop!
        if linked_lines < max(1, int(len(cand_lp.lines) * 0.25)):
            return False

    # Stop if candidate starts with a major chapter/section heading or named section (unless hyperlinked as a TOC item)
    first = cand_lp.lines[0]
    if first.size >= layout["major_min"] and not TOC_HEADER_RE.match(first.text):
        return False
    if NAMED_SECTION_RE.match(first.text):
        first_linked = any(not (first.bbox & pymupdf.Rect(lnk["from"])).is_empty for lnk in cand_links)
        if not first_linked:
            return False

    # Stop on body prose paragraphs (sentence breaks mid-line or wide wrapped prose lines)
    if layout["is_two_up"]:
        lb = layout["left_bounds"] if cand_lp.side == "left" else layout["right_bounds"]
    else:
        lb = layout["even_bounds"] if (cand_lp.pdf_page_idx % 2 == 0) else layout["odd_bounds"]
    col_w = max(120.0, lb[1] - lb[0])

    sentence_lines = sum(
        1 for ln in cand_lp.lines
        if re.search(r"[a-z]{3,}[.!?][\"”’)\]]?\s+[A-Z“\"‘']", ln.text)
    )
    if sentence_lines >= 2:
        return False

    long_prose = sum(
        1 for ln in cand_lp.lines
        if len(ln.text) > 78 or (len(ln.text) >= 52 and (ln.bbox.x1 - ln.bbox.x0) >= col_w * 0.85)
    )
    if long_prose >= 3 or (len(cand_lp.lines) >= 4 and long_prose / len(cand_lp.lines) > 0.35):
        return False

    # If the first TOC page was already numbered, continuation should also contain numbered rows
    if prev_is_numbered:
        rows = _group_visual_rows(cand_lp.lines)
        num_rows = 0
        for row in rows:
            joined = clean_text(" ".join(ln.text for ln in row))
            if (len(row) >= 2 and re.fullmatch(r"\d{1,4}|[ivxlcdm]{1,6}", row[-1].text.strip(), re.I)) or (
                _split_trailing_page_number(joined, max_page_num=max_page_num)[1] is not None
            ):
                num_rows += 1
        if num_rows == 0:
            return False

    near_sz = sum(1 for ln in cand_lp.lines if abs(ln.size - toc_font_size) <= 2.5)
    return near_sz >= max(2, int(len(cand_lp.lines) * 0.5))


def _page_has_numbered_rows(lp: LogicalPage, max_page_num: Optional[int] = None) -> bool:
    rows = _group_visual_rows(lp.lines)
    total, num = 0, 0
    for row in rows:
        joined = clean_text(" ".join(ln.text for ln in row))
        if TOC_HEADER_RE.match(joined) or DECORATIVE_ONLY_RE.match(joined):
            continue
        total += 1
        if (len(row) >= 2 and re.fullmatch(r"\d{1,4}|[ivxlcdm]{1,6}", row[-1].text.strip(), re.I)) or (
            _split_trailing_page_number(joined, max_page_num=max_page_num)[1] is not None
        ):
            num += 1
    return total >= 2 and (num / total) >= 0.5


def inspect_existing_toc(
    doc: pymupdf.Document,
    logical_pages: list[LogicalPage],
    layout: dict,
) -> tuple[str, list[LogicalPage], list[ExistingTocItem]]:
    """
    Inspect the book's front matter for an in-book TOC.
    Returns (state, toc_pages, items) where state is one of:
      - "NUMBERED_TOC"
      - "UNNUMBERED_TOC"
      - "NO_TOC"
    """
    scan_limit = min(len(logical_pages), 30)
    toc_start_idx = None
    detected_by_links = False

    # Pass 1: Standard text-header detection ("Contents" / "Table of Contents")
    for idx in range(scan_limit):
        lp = logical_pages[idx]
        for ln in lp.lines[:5]:
            if TOC_HEADER_RE.match(ln.text):
                toc_start_idx = idx
                break
        if toc_start_idx is not None:
            break

    # Pass 2: Fallback for preexisting TOCs whose "Contents" heading is an image
    # or uses a custom non-Unicode font encoding (e.g., "C217(176"): detect a
    # front-matter page with a dense list of forward internal LINK_GOTO entries.
    if toc_start_idx is None:
        for idx in range(min(len(logical_pages), 20)):
            lp = logical_pages[idx]
            if len(lp.lines) < 5:
                continue
            links = [
                lnk for lnk in doc[lp.pdf_page_idx].get_links()
                if lnk.get("kind") == pymupdf.LINK_GOTO and "page" in lnk
            ]
            if len(links) < 6:
                continue
            rot_m = doc[lp.pdf_page_idx].rotation_matrix
            distinct_fwd = {int(lnk["page"]) for lnk in links if int(lnk["page"]) > lp.pdf_page_idx}
            if len(distinct_fwd) < 5:
                continue
            link_rects = [pymupdf.Rect(lnk["from"]) * rot_m for lnk in links]
            linked_lines = sum(
                1 for ln in lp.lines
                if any(not (ln.bbox & lr).is_empty for lr in link_rects)
            )
            avg_len = sum(len(ln.text) for ln in lp.lines) / len(lp.lines)
            if linked_lines >= max(5, int(len(lp.lines) * 0.5)) and avg_len <= 70:
                toc_start_idx = idx
                detected_by_links = True
                break

    if toc_start_idx is None:
        return "NO_TOC", [], []

    max_page_num = (len(doc) * 2 if layout["is_two_up"] else len(doc)) + 50

    # Collect TOC page(s)
    toc_pages = [logical_pages[toc_start_idx]]
    non_hdr = [ln for ln in toc_pages[0].lines if not TOC_HEADER_RE.match(ln.text)]
    toc_sz = (
        sorted(ln.size for ln in non_hdr)[len(non_hdr) // 2]
        if non_hdr
        else layout["body_size"]
    )
    first_is_numbered = _page_has_numbered_rows(toc_pages[0], max_page_num=max_page_num)

    for idx in range(toc_start_idx + 1, min(len(logical_pages), toc_start_idx + 60)):
        cand = logical_pages[idx]
        if _looks_like_toc_continuation(
            doc, toc_pages, cand, toc_sz, first_is_numbered, layout, max_page_num=max_page_num
        ):
            toc_pages.append(cand)
        else:
            break

    # Parse entries across all TOC pages
    items: list[ExistingTocItem] = []
    for tp_idx, lp in enumerate(toc_pages):
        rows = _group_visual_rows(lp.lines)
        page_links = [
            lnk for lnk in doc[lp.pdf_page_idx].get_links()
            if lnk.get("kind") == pymupdf.LINK_GOTO and "page" in lnk
        ]
        rot_m = doc[lp.pdf_page_idx].rotation_matrix

        def _row_link_targets(rect: pymupdf.Rect) -> Optional[tuple[int, ...]]:
            targets = []
            for lnk in page_links:
                lrect = pymupdf.Rect(lnk["from"]) * rot_m
                inter = rect & lrect
                if not inter.is_empty and inter.height >= min(rect.height, lrect.height) * 0.35:
                    t = int(lnk["page"])
                    if t not in targets:
                        targets.append(t)
            return tuple(targets) if targets else None

        # Compute typical baseline spacing between entries on this page
        entry_rows = []
        for r_idx, row in enumerate(rows):
            rtxt = clean_text(" ".join(ln.text for ln in row))
            if TOC_HEADER_RE.match(rtxt) or DECORATIVE_ONLY_RE.match(rtxt):
                continue
            # Skip custom-encoded/garbled TOC heading at top of page 1 when detected via links
            if detected_by_links and tp_idx == 0 and r_idx == 0:
                rbbox = pymupdf.Rect(row[0].bbox)
                for seg in row[1:]:
                    rbbox |= seg.bbox
                if row[0].size >= toc_sz * 1.25 and _row_link_targets(rbbox) is None:
                    continue
            entry_rows.append(row)
        gaps = [
            entry_rows[i + 1][0].baseline_y - entry_rows[i][0].baseline_y
            for i in range(len(entry_rows) - 1)
            if entry_rows[i + 1][0].baseline_y > entry_rows[i][0].baseline_y
        ]
        median_gap = sorted(gaps)[len(gaps) // 2] if gaps else (toc_sz * 1.8)

        prev_item: Optional[ExistingTocItem] = None
        prev_targets: Optional[tuple[int, ...]] = None

        for row_i, row in enumerate(entry_rows):
            joined = clean_text(" ".join(ln.text for ln in row))

            # Check if the rightmost separate span on this row is a page number
            has_num = False
            ex_num: Optional[str] = None
            title_text = joined
            title_row = row

            if len(row) >= 2 and re.fullmatch(r"\d{1,4}|[ivxlcdm]{1,6}", row[-1].text.strip(), re.I):
                gap = row[-1].bbox.x0 - row[-2].bbox.x1
                cand_n = row[-1].text.strip()
                valid_n = (not cand_n.isdigit()) or (1 <= int(cand_n) <= max_page_num)
                if gap > 8 and valid_n:
                    has_num = True
                    ex_num = cand_n
                    title_row = row[:-1]
                    title_text = clean_text(" ".join(ln.text for ln in title_row))
                    title_text = re.sub(r"[\s.·•…_]+$", "", title_text).strip()

            if not has_num:
                cleaned_prefix, trailing = _split_trailing_page_number(
                    joined,
                    max_page_num=max_page_num,
                    allow_single_space=first_is_numbered,
                )
                if trailing is not None:
                    has_num = True
                    ex_num = trailing
                    title_text = cleaned_prefix

            if not title_text:
                continue

            # Combine all horizontal segments of this visual row into one unified TextLine
            # so dot leaders and page numbers start AFTER the full row text (never mid-row!).
            union_bbox = pymupdf.Rect(title_row[0].bbox)
            for seg in title_row[1:]:
                union_bbox |= seg.bbox
            style_src = max(title_row, key=lambda s: len(s.text))
            row_is_bold = style_src.is_bold or any(
                seg.is_bold and len(seg.text.strip()) >= 4 for seg in title_row
            )
            primary_ln = TextLine(
                text=title_text,
                bbox=union_bbox,
                baseline_y=style_src.baseline_y,
                size=style_src.size,
                font_name=style_src.font_name,
                flags=style_src.flags,
                color=style_src.color,
                is_bold=row_is_bold,
                is_italic=style_src.is_italic,
                spans=[sp for seg in title_row for sp in seg.spans],
            )
            cur_targets = _row_link_targets(union_bbox)

            # Detect cross-page wrapped continuation (first row of a TOC continuation page
            # continuing the unfinished last item of the previous TOC page, e.g. "... Healthier" + "Brain"
            # or "Figure 1.2 ... Modern" + "Society.")
            is_cross_page_cont = False
            if row_i == 0 and tp_idx > 0 and items and not items[-1].has_number:
                last_prev = items[-1].lines[-1]
                starts_new_cp = bool(
                    re.match(
                        r"^(?:§\s*\d+|\d+[.\s:]|[ivxlcdm]+[.\s:]"
                        r"|(?:chapter|ch\.?|part|book|section|sec\.?|act|appendix|lesson|unit|module|supplement|figure|table)\b)",
                        title_text,
                        re.I,
                    )
                    or CHAPTER_MARKER_RE.match(title_text)
                    or NAMED_SECTION_RE.match(title_text)
                    or EBOOK_BLOAT_RE.match(title_text)
                    or FOREWORD_PREFACE_RE.match(title_text)
                )
                prev_dangling_cp = bool(
                    re.search(
                        r"(?i)(?:\b(?:the|a|an|of|to|and|or|in|for|with|your|my|our|their|his|her|its|from|by|on|at|as|that|this|into|about|healthier|good|new|great|modern|pre-modern)|[•—–\-])$",
                        last_prev.text.strip(),
                    )
                )
                if (
                    not starts_new_cp
                    and abs(primary_ln.size - last_prev.size) <= 0.6
                    and primary_ln.is_bold == last_prev.is_bold
                    and (prev_dangling_cp or title_text[0].islower())
                    and len(title_text.split()) <= 5
                ):
                    is_cross_page_cont = True

            if is_cross_page_cont:
                items[-1].title = clean_text(items[-1].title + " " + title_text)
                if has_num:
                    items[-1].has_number = True
                    items[-1].existing_num = ex_num
                continue

            # Detect wrapped continuation of previous TOC entry
            is_continuation = False
            if prev_item is not None and not prev_item.has_number:
                prev_ln = prev_item.lines[-1]
                dy_base = primary_ln.baseline_y - prev_ln.baseline_y
                dy_box = primary_ln.bbox.y0 - prev_ln.bbox.y1
                same_style = (
                    abs(primary_ln.size - prev_ln.size) <= 0.6
                    and primary_ln.is_bold == prev_ln.is_bold
                    and primary_ln.is_italic == prev_ln.is_italic
                    and primary_ln.color == prev_ln.color
                )
                starts_new_item = bool(
                    re.match(
                        r"^(?:§\s*\d+|\d+[.\s:]|[ivxlcdm]+[.\s:]"
                        r"|(?:chapter|ch\.?|part|book|section|sec\.?|act|appendix|lesson|unit|module|supplement)\b)",
                        title_text,
                        re.I,
                    )
                    or CHAPTER_MARKER_RE.match(title_text)
                    or NAMED_SECTION_RE.match(title_text)
                )
                # Never merge two lines that explicitly link to DIFFERENT target pages!
                conflicting_links = (
                    prev_targets is not None
                    and cur_targets is not None
                    and prev_targets != cur_targets
                )
                same_single_link = (
                    prev_targets is not None
                    and cur_targets is not None
                    and len(prev_targets) == 1
                    and prev_targets == cur_targets
                )
                starts_lower = title_text[0].islower()
                hanging_indent = primary_ln.bbox.x0 > prev_ln.bbox.x0 + 6
                same_x = abs(primary_ln.bbox.x0 - prev_ln.bbox.x0) <= 6.0
                much_tighter_than_normal = (dy_base <= primary_ln.size * 1.45) and (dy_base < median_gap * 0.72)
                tighter_than_row = dy_base < median_gap * 0.85
                tight_wrap = -2.0 <= dy_box <= primary_ln.size * 0.65
                if layout["is_two_up"]:
                    col_b = layout["left_bounds"] if lp.side == "left" else layout["right_bounds"]
                else:
                    col_b = layout["even_bounds"] if (lp.pdf_page_idx % 2 == 0) else layout["odd_bounds"]
                col_w_lp = max(120.0, col_b[1] - col_b[0])
                prev_is_wide = prev_ln.bbox.width >= col_w_lp * 0.72
                prev_dangling = bool(
                    re.search(
                        r"(?i)(?:\b(?:the|a|an|of|to|and|or|in|for|with|your|my|our|their|his|her|its|from|by|on|at|as|that|this|into|about|healthier|good|new|great)|[•—–\-])$",
                        prev_ln.text.strip(),
                    )
                )

                if same_style and not starts_new_item and not conflicting_links:
                    if same_single_link and same_x and tight_wrap:
                        is_continuation = True
                    elif same_single_link and hanging_indent and tight_wrap and (tighter_than_row or starts_lower or prev_dangling or prev_is_wide):
                        is_continuation = True
                    elif prev_dangling and tight_wrap:
                        is_continuation = True
                    elif much_tighter_than_normal or (tight_wrap and starts_lower):
                        is_continuation = True
                    elif tight_wrap and hanging_indent and (tighter_than_row or prev_is_wide):
                        is_continuation = True

            if is_continuation and prev_item is not None:
                prev_item.lines.append(primary_ln)
                prev_item.title = clean_text(prev_item.title + " " + title_text)
                if has_num:
                    prev_item.has_number = True
                    prev_item.existing_num = ex_num
            else:
                item = ExistingTocItem(
                    logical_page=lp,
                    lines=[primary_ln],
                    title=title_text,
                    has_number=has_num,
                    existing_num=ex_num,
                )
                items.append(item)
                prev_item = item
                prev_targets = cur_targets

    if len(items) < 2:
        return "NO_TOC", [], []

    numbered_cnt = sum(1 for it in items if it.has_number)
    ratio = numbered_cnt / len(items)
    state = "NUMBERED_TOC" if ratio >= 0.55 else "UNNUMBERED_TOC"
    return state, toc_pages, items


# ---------------------------------------------------------------------------
# Heading Extraction & Resolution
# ---------------------------------------------------------------------------

def _find_running_headers(logical_pages: list[LogicalPage], layout: dict) -> set[str]:
    """Identify repeating top-of-page running headers so they never pollute the TOC."""
    ph = layout["ph"]
    top_counts: Counter[str] = Counter()
    for lp in logical_pages:
        for ln in lp.lines[:2]:
            if ln.bbox.y0 < ph * 0.14 and ln.size <= layout["body_size"] + 2.0:
                norm = normalize_for_match(ln.text)
                if norm:
                    top_counts[norm] += 1
    return {txt for txt, cnt in top_counts.items() if cnt >= 3}


def _display_num_for_page(lp: LogicalPage, layout: dict) -> str:
    if lp.effective_num is not None:
        return str(lp.effective_num)
    if lp.roman_num is not None:
        return lp.roman_num
    return str(lp.pdf_page_idx + 1)


def _extract_from_outline(
    doc: pymupdf.Document,
    logical_pages: list[LogicalPage],
    layout: dict,
) -> list[TocEntry]:
    """Convert an existing PDF sidebar outline into TocEntries mapped to printed page numbers."""
    raw_toc = doc.get_toc()
    if len(raw_toc) < 3:
        return []

    by_pdf_idx: dict[int, list[LogicalPage]] = {}
    for lp in logical_pages:
        by_pdf_idx.setdefault(lp.pdf_page_idx, []).append(lp)

    entries: list[TocEntry] = []
    min_lvl = min(item[0] for item in raw_toc)

    for lvl, raw_title, page_1based in raw_toc:
        title = clean_text(raw_title)
        # Skip internal anchor IDs (e.g. ch04fn05, fn01) and clean glued digits on Introduction
        if not title or re.match(r"(?i)^(?:ch\d+fn\d+|fn\d+|note\d+|sec\d+|fig\d+|anchor\d+|toc\d+)$", title):
            continue
        title = re.sub(r"^\d+(Introduction)\b", r"\1", title)
        if title.lower() in SKIP_SUBHEADINGS or TOC_HEADER_RE.match(title) or EBOOK_BLOAT_RE.match(title) or FOREWORD_PREFACE_RE.match(title):
            continue
        p_idx = max(0, min(len(doc) - 1, page_1based - 1))
        cands = by_pdf_idx.get(p_idx, [])
        if not cands:
            continue

        # For 2-up booklets, match which half contains this title!
        chosen = cands[0]
        if len(cands) > 1:
            norm_t = normalize_for_match(title)
            best_score = -1.0
            for c in cands:
                half_txt = normalize_for_match(" ".join(ln.text for ln in c.lines[:15]))
                score = 1.0 if norm_t and norm_t in half_txt else SequenceMatcher(None, norm_t, half_txt[: max(80, len(norm_t) * 2)]).ratio()
                if score > best_score:
                    best_score = score
                    chosen = c

        # Auto-heal broken drop-cap word in PDF outline (e.g. ": xport Restrictions" -> ": Export Restrictions")
        m_drop = re.search(r"(:\s+)([a-z]{3,})\b", title)
        if m_drop and m_drop.group(2).lower() not in ("the", "and", "for", "with", "from", "into", "about", "how", "why", "what", "when", "who", "where", "your", "our", "his", "her", "its", "this", "that", "not", "all"):
            frag = m_drop.group(2)
            pg_txt = " ".join(ln.text for ln in chosen.lines[:8])
            m_heal = re.search(rf"\b([A-Za-z]){re.escape(frag)}\b", pg_txt, re.I)
            if m_heal:
                healed = m_heal.group(1).upper() + frag
                title = title[:m_drop.start(2)] + healed + title[m_drop.end(2):]

        norm_lvl = min(3, (lvl - min_lvl) + 1)
        if re.match(r"^§\s*\d+", title):
            norm_lvl = 2
        if not entries:
            norm_lvl = 1
        elif norm_lvl > entries[-1].level + 1:
            norm_lvl = entries[-1].level + 1
        entries.append(TocEntry(
            level=norm_lvl,
            title=title,
            display_page=_display_num_for_page(chosen, layout),
            target_pdf_idx=chosen.pdf_page_idx,
            target_side=chosen.side,
        ))

    return [e for e in entries if not EBOOK_BLOAT_RE.match(e.title) and not FOREWORD_PREFACE_RE.match(e.title)]


def extract_toc_entries(
    doc: pymupdf.Document,
    logical_pages: list[LogicalPage],
    layout: dict,
    prefer_outline: bool = True,
) -> list[TocEntry]:
    """Extract clean, reading-order TOC entries (from PDF outline if rich, else visual headings)."""
    if prefer_outline:
        outline_entries = _extract_from_outline(doc, logical_pages, layout)
        if len(outline_entries) >= 3:
            # Sort in reading order (especially important for 2-up booklets)
            order_map = {(lp.pdf_page_idx, lp.side): lp.logical_order for lp in logical_pages}
            outline_entries.sort(key=lambda e: order_map.get((e.target_pdf_idx, e.target_side), e.target_pdf_idx))
            return outline_entries

    major_min = layout["major_min"]
    sub_min = layout["sub_min"]
    body_size = layout["body_size"]
    running_headers = _find_running_headers(logical_pages, layout)

    # Identify first page that has a printed body page number (if any)
    has_numbered_body = any(lp.effective_num is not None for lp in logical_pages)

    entries: list[TocEntry] = []
    for lp in logical_pages:
        # Skip blank pages or unnumbered cover/title pages unless they have a named section
        if not lp.lines:
            continue
        is_pre_body = has_numbered_body and lp.effective_num is None

        big: list[TextLine] = []
        sub: list[TextLine] = []

        for ln in lp.lines:
            txt = ln.text
            low = txt.lower()
            if low in SKIP_SUBHEADINGS or TOC_HEADER_RE.match(txt) or DECORATIVE_ONLY_RE.match(txt):
                continue
            if normalize_for_match(txt) in running_headers:
                continue
            # Filter single-letter drop caps (keep standalone chapter numbers like "1", "2")
            if len(txt) == 1 and not txt.isdigit():
                continue
            # Skip very long lines that are pull quotes or paragraphs, not headings
            if len(txt) > 120:
                continue

            if ln.size >= major_min:
                big.append(ln)
            elif (CHAPTER_MARKER_RE.match(txt) or NAMED_SECTION_RE.match(txt)) and (ln.is_bold or ln.size >= body_size + 0.5):
                big.append(ln)
            elif sub_min <= ln.size < major_min and not is_pre_body:
                sub.append(ln)

        if is_pre_body:
            # Only include real named front-matter sections (Preface, Foreword, etc.)
            big = [ln for ln in big if NAMED_SECTION_RE.match(ln.text)]
            sub = []

        if not big and not sub:
            continue

        disp_p = _display_num_for_page(lp, layout)

        # Merge split chapter/part markers and wrapped multi-line major headings
        i = 0
        while i < len(big):
            cur = big[i]
            txt = cur.text

            # Case 1: standalone digit or Roman chapter number followed by title
            if (re.fullmatch(r"\d{1,3}", txt) or (re.fullmatch(r"[IVX]{1,5}", txt) and i + 1 < len(big))) and i + 1 < len(big):
                nxt = big[i + 1]
                # Skip leading epigraph quote if followed by actual title
                parts = [nxt.text]
                consumed = 2
                if i + 2 < len(big) and (nxt.text.startswith("\u201c") or nxt.text.startswith('"')):
                    parts.append(big[i + 2].text)
                    consumed = 3
                else:
                    # Also merge wrapped title lines right below nxt
                    while i + consumed < len(big):
                        cand = big[i + consumed]
                        prev = big[i + consumed - 1]
                        if abs(cand.size - prev.size) <= 0.4 and (cand.bbox.y0 - prev.bbox.y1) < prev.size * 0.9:
                            parts[-1] = clean_text(parts[-1] + " " + cand.text)
                            consumed += 1
                        else:
                            break
                title = f"{txt}. {parts[-1]}"
                entries.append(TocEntry(1, title, disp_p, lp.pdf_page_idx, lp.side))
                i += consumed
                continue

            # Case 2: "PART I" / "CHAPTER 1" followed by title line
            if CHAPTER_MARKER_RE.match(txt) and i + 1 < len(big):
                nxt = big[i + 1]
                title_part = nxt.text
                consumed = 2
                while i + consumed < len(big):
                    cand = big[i + consumed]
                    prev = big[i + consumed - 1]
                    if abs(cand.size - prev.size) <= 0.4 and (cand.bbox.y0 - prev.bbox.y1) < prev.size * 0.9:
                        title_part = clean_text(title_part + " " + cand.text)
                        consumed += 1
                    else:
                        break
                sep = " " if txt.endswith((":", "-", "—", "–")) else ": "
                entries.append(TocEntry(1, f"{txt}{sep}{title_part}", disp_p, lp.pdf_page_idx, lp.side))
                i += consumed
                continue

            # Case 3: wrapped multi-line heading of same font size
            merged = txt
            consumed = 1
            while i + consumed < len(big):
                cand = big[i + consumed]
                prev = big[i + consumed - 1]
                if (
                    abs(cand.size - prev.size) <= 0.4
                    and (cand.bbox.y0 - prev.bbox.y1) < prev.size * 0.9
                    and not CHAPTER_MARKER_RE.match(cand.text)
                    and not re.fullmatch(r"\d{1,3}", cand.text)
                ):
                    merged = clean_text(merged + " " + cand.text)
                    consumed += 1
                else:
                    break
            entries.append(TocEntry(1, merged, disp_p, lp.pdf_page_idx, lp.side))
            i += consumed

        for sln in sub:
            lvl = 2 if entries else 1
            entries.append(TocEntry(lvl, sln.text, disp_p, lp.pdf_page_idx, lp.side))

    return [e for e in entries if not EBOOK_BLOAT_RE.match(e.title) and not FOREWORD_PREFACE_RE.match(e.title)]


# ---------------------------------------------------------------------------
# Path A: Add Page Numbers Directly Onto Existing Unnumbered TOC Pages
# ---------------------------------------------------------------------------

def _resolve_unnumbered_items(
    doc: pymupdf.Document,
    logical_pages: list[LogicalPage],
    toc_pages: list[LogicalPage],
    items: list[ExistingTocItem],
    layout: dict,
) -> list[tuple[ExistingTocItem, Optional[str], Optional[int]]]:
    """
    Resolve each ExistingTocItem to (item, display_page_str, target_pdf_idx).
    Uses: 1) existing LINK_GOTO links, 2) PDF outline, 3) ordered heading/text search.
    """
    toc_page_keys = {(lp.pdf_page_idx, lp.side) for lp in toc_pages}
    max_toc_order = max(lp.logical_order for lp in toc_pages)

    # Index logical pages by (pdf_page_idx)
    by_pdf_idx: dict[int, list[LogicalPage]] = {}
    for lp in logical_pages:
        by_pdf_idx.setdefault(lp.pdf_page_idx, []).append(lp)

    # Pre-fetch links per TOC pdf page
    links_by_pdf: dict[int, list[dict]] = {}
    for lp in toc_pages:
        if lp.pdf_page_idx not in links_by_pdf:
            links_by_pdf[lp.pdf_page_idx] = [
                lnk for lnk in doc[lp.pdf_page_idx].get_links()
                if lnk.get("kind") == pymupdf.LINK_GOTO and "page" in lnk
            ]

    # Pre-index outline titles
    outline_entries = _extract_from_outline(doc, logical_pages, layout)

    # Candidate body pages (everything not in the TOC itself)
    body_pages = [lp for lp in logical_pages if (lp.pdf_page_idx, lp.side) not in toc_page_keys]
    body_text_cache: list[tuple[LogicalPage, str, list[str]]] = []
    for lp in body_pages:
        top_lines = [normalize_for_match(ln.text) for ln in lp.lines[:20]]
        # Also include adjacent merged 2-line headings for matching
        merged_pairs = [
            clean_text(top_lines[k] + " " + top_lines[k + 1])
            for k in range(len(top_lines) - 1)
        ]
        full_norm = normalize_for_match(" ".join(ln.text for ln in lp.lines[:30]))
        body_text_cache.append((lp, full_norm, top_lines + merged_pairs))

    resolved: list[tuple[ExistingTocItem, Optional[str], Optional[int]]] = []
    last_matched_order = max_toc_order

    for item in items:
        if item.has_number:
            resolved.append((item, item.existing_num, None))
            continue

        norm_title = normalize_for_match(item.title)
        # Strip leading numbering like "1. " or "Chapter 1: " for secondary matching
        stripped_title = re.sub(
            r"^(?:chapter\s+\w+|part\s+\w+|\d+|[ivxlcdm]+)\s+",
            "",
            norm_title,
        ).strip()

        matched_lp: Optional[LogicalPage] = None

        # Method 1: Existing LINK_GOTO annotation overlapping item lines
        item_rect = pymupdf.Rect(item.lines[0].bbox)
        for ln in item.lines[1:]:
            item_rect |= ln.bbox
        for lnk in links_by_pdf.get(item.logical_page.pdf_page_idx, []):
            lrect = pymupdf.Rect(lnk["from"])
            inter = item_rect & lrect
            if not inter.is_empty and (inter.height >= min(item_rect.height, lrect.height) * 0.4):
                t_idx = int(lnk["page"])
                cands = by_pdf_idx.get(t_idx, [])
                if len(cands) == 1:
                    matched_lp = cands[0]
                elif len(cands) > 1:
                    # Check link destination 'to' point or text match between halves
                    to_pt = lnk.get("to")
                    best_c, best_sc = cands[0], -1.0
                    for c in cands:
                        htxt = normalize_for_match(" ".join(ln.text for ln in c.lines[:15]))
                        sc = 1.0 if (norm_title and norm_title in htxt) else SequenceMatcher(None, norm_title, htxt[:120]).ratio()
                        if sc > best_sc:
                            best_sc = sc
                            best_c = c
                    if best_sc < 0.45 and to_pt is not None:
                        # Fallback to link destination X coordinate
                        rot_to = pymupdf.Point(to_pt) * doc[t_idx].rotation_matrix
                        best_c = cands[0] if rot_to.x < doc[t_idx].rect.width / 2.0 else cands[1]
                    matched_lp = best_c
                break

        # Cover entry without an explicit link always refers to page 1 (first logical page)
        if matched_lp is None and norm_title in ("cover", "cover page", "front cover") and logical_pages:
            matched_lp = logical_pages[0]

        # Method 2: PDF sidebar outline match
        if matched_lp is None and outline_entries:
            best_oe, best_sc = None, 0.0
            for oe in outline_entries:
                oe_norm = normalize_for_match(oe.title)
                sc = SequenceMatcher(None, norm_title, oe_norm).ratio()
                if norm_title and (norm_title == oe_norm or norm_title in oe_norm or oe_norm in norm_title):
                    sc = max(sc, 0.92)
                if sc > best_sc:
                    best_sc = sc
                    best_oe = oe
            if best_oe is not None and best_sc >= 0.78:
                for lp in by_pdf_idx.get(best_oe.target_pdf_idx, []):
                    if lp.side == best_oe.target_side or len(by_pdf_idx.get(best_oe.target_pdf_idx, [])) == 1:
                        matched_lp = lp
                        break

        # Method 3: Monotonic heading/text search across logical pages
        if matched_lp is None and norm_title:
            best_lp, best_score = None, 0.0
            nlen = len(norm_title)
            sm = SequenceMatcher(None, "", norm_title)
            # First search pages at/after last_matched_order, then fallback to earlier body pages
            for pass_after in (True, False):
                for lp, full_norm, cand_lines in body_text_cache:
                    if pass_after and lp.logical_order < last_matched_order:
                        continue
                    if not pass_after and lp.logical_order >= last_matched_order:
                        continue

                    thresh = max(0.759, best_score + 0.01)
                    score = 0.0
                    is_single_word = len(norm_title.split()) == 1
                    for cl in cand_lines:
                        if not cl:
                            continue
                        if cl == norm_title or (stripped_title and len(stripped_title) >= 4 and cl == stripped_title):
                            score = 1.0
                            break
                        if is_single_word:
                            # A 1-word unlinked section title (e.g. "Glossary") must match a standalone heading,
                            # never a random substring inside a reference or body sentence.
                            continue
                        if nlen >= 5 and norm_title in cl:
                            score = max(score, 0.92)
                        elif len(stripped_title) >= 6 and stripped_title in cl:
                            score = max(score, 0.88)
                        else:
                            clen = len(cl)
                            upper = (2.0 * (nlen if nlen < clen else clen)) / (nlen + clen)
                            cur_need = thresh if thresh > score else score
                            if upper <= cur_need:
                                continue
                            sm.set_seq1(cl)
                            if sm.quick_ratio() <= cur_need:
                                continue
                            r = sm.ratio()
                            if r > score:
                                score = r

                    if not is_single_word and score < 0.85 and nlen >= 6 and norm_title in full_norm:
                        score = max(score, 0.85)

                    # Slight preference for earlier occurrence on ties
                    if score > best_score + 0.01:
                        best_score = score
                        best_lp = lp
                        if best_score >= 0.98:
                            break
                if best_score >= 0.76:
                    break

            if best_lp is not None and best_score >= 0.76:
                matched_lp = best_lp

        if matched_lp is not None:
            last_matched_order = max(last_matched_order, matched_lp.logical_order)
            resolved.append((item, _display_num_for_page(matched_lp, layout), matched_lp.pdf_page_idx))
        else:
            resolved.append((item, None, None))

    return resolved


def annotate_unnumbered_toc(
    doc: pymupdf.Document,
    logical_pages: list[LogicalPage],
    toc_pages: list[LogicalPage],
    items: list[ExistingTocItem],
    layout: dict,
) -> tuple[int, int, list[int]]:
    """
    Stamp page numbers, dot leaders, and clickable links directly onto existing
    unnumbered TOC pages. Returns (stamped_count, unresolved_count, modified_pdf_pages).
    """
    resolved = _resolve_unnumbered_items(doc, logical_pages, toc_pages, items, layout)

    # Cache loaded FontSpecs by family key
    font_cache: dict[str, FontSpec] = {}
    def _get_font(fname: str, flags: int) -> FontSpec:
        fk = match_font_family(fname, flags)
        if fk not in font_cache:
            font_cache[fk] = load_font_spec(fk)
        return font_cache[fk]

    # Check if TOC lines are predominantly centered vs left-aligned per TOC logical page
    stamped = 0
    unresolved = 0
    modified_pages: list[int] = []
    outline_candidates: list[list] = []

    # Group resolved items by logical page to compute consistent right-alignment column
    by_lp: dict[tuple[int, str], list[tuple[ExistingTocItem, Optional[str], Optional[int]]]] = {}
    for entry in resolved:
        key = (entry[0].logical_page.pdf_page_idx, entry[0].logical_page.side)
        by_lp.setdefault(key, []).append(entry)

    for (p_idx, side), lp_entries in by_lp.items():
        page = doc[p_idx]
        lp = lp_entries[0][0].logical_page

        if layout["is_two_up"]:
            x_left_margin, x_right_margin = layout["left_bounds"] if side == "left" else layout["right_bounds"]
            page_edge_right = lp.bounds.x1 - 14.0
        else:
            x_left_margin, x_right_margin = layout["even_bounds"] if (p_idx % 2 == 0) else layout["odd_bounds"]
            page_edge_right = lp.bounds.x1 - 24.0

        # Detect whether entries are centered
        col_center = (x_left_margin + x_right_margin) / 2.0
        centered_cnt = 0
        max_text_x1 = 0.0
        for item, _, _ in lp_entries:
            last_ln = item.lines[-1]
            max_text_x1 = max(max_text_x1, last_ln.bbox.x1)
            ln_c = (last_ln.bbox.x0 + last_ln.bbox.x1) / 2.0
            if abs(ln_c - col_center) < (x_right_margin - x_left_margin) * 0.08 and last_ln.bbox.x0 > x_left_margin + 25:
                centered_cnt += 1
        is_centered = centered_cnt >= len(lp_entries) * 0.6

        # Determine clean right column for page numbers
        x_right = max(x_right_margin, min(page_edge_right, max_text_x1 + 30.0))
        x_right = min(x_right, page_edge_right)

        existing_links = [
            pymupdf.Rect(lnk["from"])
            for lnk in page.get_links()
            if lnk.get("kind") == pymupdf.LINK_GOTO
        ]

        page_touched = False
        for item, pnum_str, target_pdf_idx in lp_entries:
            if item.has_number:
                continue
            if pnum_str is None:
                unresolved += 1
                continue

            last_ln = item.lines[-1]
            fspec = _get_font(last_ln.font_name, last_ln.flags)
            fsize = last_ln.size
            if last_ln.is_bold:
                fobj, fname, ffile = fspec.bold_font, fspec.bold_name, fspec.bold_file
            elif last_ln.is_italic:
                fobj, fname, ffile = fspec.ital_font, fspec.ital_name, fspec.ital_file
            else:
                fobj, fname, ffile = fspec.reg_font, fspec.reg_name, fspec.reg_file

            pno_w = fobj.text_length(pnum_str, fontsize=fsize)
            # Ensure we never collide with the entry text itself
            num_x = max(x_right - pno_w, last_ln.bbox.x1 + 10.0)
            if num_x + pno_w > lp.bounds.x1 - 8.0:
                num_x = lp.bounds.x1 - 8.0 - pno_w

            # Draw subtle dot leaders for left-aligned TOCs when there's room
            if not is_centered:
                dot_start = last_ln.bbox.x1 + 6.0
                dot_end = num_x - 6.0
                if dot_end - dot_start >= 22.0:
                    dot_unit = " ."
                    uw = fspec.reg_font.text_length(dot_unit, fontsize=fsize)
                    cnt = int((dot_end - dot_start) / uw)
                    if cnt > 0:
                        dots = dot_unit * cnt
                        dw = fspec.reg_font.text_length(dots, fontsize=fsize)
                        insert_text_visual(
                            page,
                            pymupdf.Point(dot_end - dw, last_ln.baseline_y),
                            dots,
                            fontname=fspec.reg_name,
                            fontsize=fsize,
                            color=lighten_color(last_ln.color, 0.50),
                            fontfile=fspec.reg_file,
                        )

            insert_text_visual(
                page,
                pymupdf.Point(num_x, last_ln.baseline_y),
                pnum_str,
                fontname=fname,
                fontsize=fsize,
                color=last_ln.color,
                fontfile=ffile,
            )

            # Add clickable link if none already covers this item
            if target_pdf_idx is not None:
                full_rect = pymupdf.Rect(
                    min(ln.bbox.x0 for ln in item.lines),
                    min(ln.bbox.y0 for ln in item.lines),
                    num_x + pno_w,
                    max(ln.bbox.y1 for ln in item.lines),
                )
                already_linked = any(not (full_rect & lr).is_empty for lr in existing_links)
                if not already_linked:
                    insert_link_visual(page, full_rect, target_pdf_idx)
                outline_candidates.append([1, f"{item.title} (p. {pnum_str})", target_pdf_idx + 1])

            stamped += 1
            page_touched = True

        if page_touched and p_idx not in modified_pages:
            modified_pages.append(p_idx)

    # Always sync PDF sidebar bookmarks to the clean numbered TOC items
    if outline_candidates:
        doc.set_toc(outline_candidates)

    return stamped, unresolved, sorted(modified_pages)


# ---------------------------------------------------------------------------
# Path B: Generate & Insert a Book-Matched TOC (Booklet OR Standard 1-up)
# ---------------------------------------------------------------------------

def _wrap_toc_title(title: str, font: pymupdf.Font, fontsize: float, max_w: float) -> list[str]:
    """Wrap long TOC titles into at most 2 clean lines; ellipsis only if >2 lines."""
    if font.text_length(title, fontsize=fontsize) <= max_w:
        return [title]

    words = title.split()
    if len(words) <= 1:
        disp = title
        while font.text_length(disp, fontsize=fontsize) > max_w and len(disp) > 6:
            disp = disp[:-4].rstrip() + "..."
        return [disp]

    line1_words = []
    idx = 0
    while idx < len(words):
        cand = " ".join(line1_words + [words[idx]])
        if font.text_length(cand, fontsize=fontsize) <= max_w or not line1_words:
            line1_words.append(words[idx])
            idx += 1
        else:
            break
    line1 = " ".join(line1_words)
    rest = " ".join(words[idx:]).strip()
    if not rest:
        return [line1]

    # Second line (indented slightly, so give it 92% of max_w)
    max_w2 = max_w * 0.92
    line2 = rest
    while font.text_length(line2, fontsize=fontsize) > max_w2 and len(line2) > 8:
        line2 = line2[:-4].rstrip() + "..."
    return [line1, line2]


def _choose_standard_insert_index(
    doc: pymupdf.Document,
    logical_pages: list[LogicalPage],
    toc_entries: list[TocEntry],
    layout: dict,
    insert_at_override: Optional[int] = None,
) -> int:
    """Choose the most natural insertion page index for a 1-up standard PDF."""
    if insert_at_override is not None:
        return max(0, min(len(doc), insert_at_override))

    first_entry_page = min((e.target_pdf_idx for e in toc_entries), default=0)
    if first_entry_page == 0:
        return 1 if len(doc) > 1 else 0

    # If there are front-matter pages before the first chapter/entry, place TOC
    # after cover/title/copyright/praise and before Dedication/Cast/Glossary/Introduction.
    if first_entry_page <= 6:
        return first_entry_page

    if first_entry_page <= 20:
        # Look for end of cover/praise/copyright/title block in pages 0..min(5, first_entry_page-1)
        last_prelim = 1
        seen_copyright = False
        for idx in range(min(5, first_entry_page)):
            txt = " ".join(ln.text for ln in logical_pages[idx].lines[:6]).lower()
            is_cp = any(k in txt for k in ("copyright", "isbn", "imprint", "published by", "all rights reserved", "simon & schuster", "penguin", "harpercollins", "macmillan", "scribner"))
            if is_cp:
                seen_copyright = True
                last_prelim = idx + 1
                continue
            if seen_copyright:
                # After copyright, only advance past praise or blank/title pages (not Maps/Illustrations with captions!)
                if any(k in txt for k in ("praise for", "advance praise")) or (not txt.strip() and len(doc[idx].get_images()) == 0):
                    last_prelim = idx + 1
                elif len(txt.strip()) <= 4 and idx <= 3 and len(doc[idx].get_images()) <= 1 and "description" not in " ".join(ln.text for ln in logical_pages[idx - 1].lines[:4]).lower():
                    last_prelim = idx + 1
                else:
                    break
            elif not txt.strip() or len(txt.strip()) <= 4 or "praise for" in txt:
                last_prelim = idx + 1
        return min(first_entry_page, max(2, last_prelim))

    # Otherwise check where printed page 1 starts
    for lp in logical_pages:
        if lp.printed_num == 1 and lp.pdf_page_idx <= 12:
            return max(2, lp.pdf_page_idx)

    # Fallback: right after cover/title pages
    return min(2, len(doc) - 1) if len(doc) > 2 else (1 if len(doc) > 1 else 0)


def _paginate_toc_entries(
    toc_entries: list[TocEntry],
    layout: dict,
    body_fspec: FontSpec,
    head_fspec: FontSpec,
    col_width: float,
) -> tuple[list[list[dict]], dict]:
    """Paginate TOC entries into logical TOC pages with 2-line wrapping and widow prevention."""
    ph = layout["ph"]
    body_size = layout["body_size"]

    l1_size = round(max(8.5, min(13.0, body_size * 0.98)), 1)
    l2_size = round(max(7.5, min(11.5, body_size * 0.88)), 1)
    l3_size = round(max(7.0, min(10.5, body_size * 0.80)), 1)
    lh_l1 = round(l1_size * 1.65, 1)
    lh_l2 = round(l2_size * 1.45, 1)
    lh_l3 = round(l3_size * 1.38, 1)
    wrap_step_l1 = round(l1_size * 1.25, 1)
    wrap_step_l2 = round(l2_size * 1.22, 1)
    wrap_step_l3 = round(l3_size * 1.18, 1)
    title_size = layout["toc_title_size"]

    y_title = max(layout["y_top_body"] + title_size * 0.9, ph * 0.16)
    y_top_first = y_title + title_size * 1.65
    y_top_next = max(layout["y_top_body"] + l1_size, ph * 0.125)
    y_bottom = min(layout["y_bottom_body"], ph * 0.88)
    if layout["footer_pos"] == "bottom":
        y_bottom = min(y_bottom, layout["footer_y"] - l1_size * 2.0)

    metrics = {
        "l1_size": l1_size,
        "l2_size": l2_size,
        "l3_size": l3_size,
        "lh_l1": lh_l1,
        "lh_l2": lh_l2,
        "lh_l3": lh_l3,
        "wrap_step_l1": wrap_step_l1,
        "wrap_step_l2": wrap_step_l2,
        "wrap_step_l3": wrap_step_l3,
        "title_size": title_size,
        "y_title": y_title,
        "y_top_first": y_top_first,
        "y_top_next": y_top_next,
        "y_bottom": y_bottom,
    }

    indent_l2 = round(max(12.0, l1_size * 1.4), 1)
    indent_l3 = round(indent_l2 * 1.9, 1)
    logical_pages: list[list[dict]] = [[]]
    y = y_top_first

    for idx_e, entry in enumerate(toc_entries):
        is_l1 = entry.level == 1
        is_l3 = entry.level >= 3
        fsize = l1_size if is_l1 else (l3_size if is_l3 else l2_size)
        font_obj = body_fspec.bold_font if is_l1 else body_fspec.reg_font
        x_indent = 0.0 if is_l1 else (indent_l3 if is_l3 else indent_l2)
        pno_w = font_obj.text_length(entry.display_page, fontsize=fsize)
        max_title_w = max(80.0, col_width - x_indent - pno_w - 22.0)

        wrapped = _wrap_toc_title(entry.title, font_obj, fsize, max_title_w)
        step = wrap_step_l1 if is_l1 else (wrap_step_l3 if is_l3 else wrap_step_l2)
        base_h = lh_l1 if is_l1 else (lh_l3 if is_l3 else lh_l2)
        item_h = base_h + (len(wrapped) - 1) * step
        extra = round(l1_size * 0.55, 1) if (is_l1 and logical_pages[-1]) else 0.0

        next_is_sub = idx_e + 1 < len(toc_entries) and toc_entries[idx_e + 1].level > entry.level
        needed = extra + item_h + ((lh_l2 if is_l1 else lh_l3) if next_is_sub else 0.0)

        if y + needed > y_bottom and logical_pages[-1]:
            logical_pages.append([])
            y = y_top_next
            extra = 0.0

        logical_pages[-1].append({
            "entry": entry,
            "wrapped": wrapped,
            "y_start": y + extra,
            "step": step,
            "fsize": fsize,
            "indent": x_indent,
        })
        y += extra + item_h

    return logical_pages, metrics


def _draw_toc_column(
    page: pymupdf.Page,
    items: list[dict],
    logical_idx: int,
    num_logical: int,
    x_left: float,
    x_right: float,
    side_for_footer: str,       # "left", "right", or "full"
    layout: dict,
    metrics: dict,
    body_fspec: FontSpec,
    head_fspec: FontSpec,
    page_shift_fn,
    roman_start: int = 1,
):
    """Draw a single logical TOC page (either half-page in a booklet or full 1-up page)."""
    if not items and logical_idx >= num_logical:
        return

    x_center = (x_left + x_right) / 2.0
    def _is_link_blue(rgb: tuple[float, float, float]) -> bool:
        return rgb[2] > 0.65 and rgb[0] < 0.35 and rgb[1] < 0.35

    body_col = layout["body_color"]
    if _is_link_blue(body_col):
        body_col = (0.0, 0.0, 0.0)
    head_col = layout["heading_color"]
    if _is_link_blue(head_col):
        head_col = body_col
    dot_col = lighten_color(body_col, 0.52)

    # Header on first TOC page
    if logical_idx == 0:
        header = "Contents"
        tsize = metrics["title_size"]
        hw = head_fspec.bold_font.text_length(header, fontsize=tsize)
        insert_text_visual(
            page,
            pymupdf.Point(x_center - hw / 2.0, metrics["y_title"]),
            header,
            fontname=head_fspec.bold_name,
            fontsize=tsize,
            color=head_col,
            fontfile=head_fspec.bold_file,
        )
        # Subtle decorative rule centered beneath Contents title
        rule_w = min(x_right - x_left, max(hw * 1.15, (x_right - x_left) * 0.25))
        rule_y = metrics["y_title"] + tsize * 0.45
        page.draw_line(
            pymupdf.Point(x_center - rule_w / 2.0, rule_y),
            pymupdf.Point(x_center + rule_w / 2.0, rule_y),
            color=lighten_color(head_col, 0.65),
            width=0.6,
        )

    for rec in items:
        entry: TocEntry = rec["entry"]
        wrapped: list[str] = rec["wrapped"]
        y_pos: float = rec["y_start"]
        step: float = rec["step"]
        fsize: float = rec["fsize"]
        x_start = x_left + rec["indent"]

        is_l1 = entry.level == 1
        fobj = body_fspec.bold_font if is_l1 else body_fspec.reg_font
        fname = body_fspec.bold_name if is_l1 else body_fspec.reg_name
        ffile = body_fspec.bold_file if is_l1 else body_fspec.reg_file
        txt_col = head_col if (is_l1 and head_col != body_col) else body_col

        pno_str = entry.display_page
        pno_w = fobj.text_length(pno_str, fontsize=fsize)

        # Draw wrapped title lines
        last_line_x_end = x_start
        last_y = y_pos
        for li, line_txt in enumerate(wrapped):
            lx = x_start if li == 0 else x_start + 10.0
            ly = y_pos + li * step
            insert_text_visual(
                page,
                pymupdf.Point(lx, ly),
                line_txt,
                fontname=fname,
                fontsize=fsize,
                color=txt_col,
                fontfile=ffile,
            )
            last_line_x_end = lx + fobj.text_length(line_txt, fontsize=fsize)
            last_y = ly

        # Dot leaders on last line
        dot_start = last_line_x_end + 5.0
        dot_end = x_right - pno_w - 5.0
        if dot_end > dot_start + 12.0:
            dot_unit = " ."
            uw = body_fspec.reg_font.text_length(dot_unit, fontsize=fsize)
            cnt = int((dot_end - dot_start) / uw)
            if cnt > 0:
                dots = dot_unit * cnt
                dw = body_fspec.reg_font.text_length(dots, fontsize=fsize)
                insert_text_visual(
                    page,
                    pymupdf.Point(dot_end - dw, last_y),
                    dots,
                    fontname=body_fspec.reg_name,
                    fontsize=fsize,
                    color=dot_col,
                    fontfile=body_fspec.reg_file,
                )

        # Right-aligned page number
        insert_text_visual(
            page,
            pymupdf.Point(x_right - pno_w, last_y),
            pno_str,
            fontname=fname,
            fontsize=fsize,
            color=txt_col,
            fontfile=ffile,
        )

        # Clickable link covering the entry
        target_p = page_shift_fn(entry.target_pdf_idx)
        insert_link_visual(
            page,
            pymupdf.Rect(x_start, y_pos - fsize, x_right, last_y + 3.0),
            target_p,
        )

    # Roman numeral footer/header matching the book's style (unless book has no page numbers in 1-up)
    if layout["is_two_up"] or layout["has_printed_nums"]:
        footer_str = to_roman(roman_start + logical_idx)
        fsize_f = layout["footer_size"]
        fobj_f = body_fspec.bold_font if layout["footer_bold"] else body_fspec.reg_font
        fname_f = body_fspec.bold_name if layout["footer_bold"] else body_fspec.reg_name
        ffile_f = body_fspec.bold_file if layout["footer_bold"] else body_fspec.reg_file
        fw = fobj_f.text_length(footer_str, fontsize=fsize_f)

        if layout["footer_align"] == "outer":
            if side_for_footer == "left" or (side_for_footer == "full" and (logical_idx % 2 == 1)):
                fx = x_left
            else:
                fx = x_right - fw
        else:
            fx = x_center - fw / 2.0

        insert_text_visual(
            page,
            pymupdf.Point(fx, layout["footer_y"]),
            footer_str,
            fontname=fname_f,
            fontsize=fsize_f,
            color=layout["footer_color"],
            fontfile=ffile_f,
        )


def insert_generated_toc(
    doc: pymupdf.Document,
    toc_entries: list[TocEntry],
    logical_pages: list[LogicalPage],
    layout: dict,
    insert_at_override: Optional[int] = None,
) -> tuple[int, list[int]]:
    """
    Generate and insert a book-matched TOC, preserving the PDF format:
      - booklet  -> 2-up Roman-numeral front signature (multiple of 4 half-pages)
      - standard -> 1-up single pages inserted at the natural front-matter point
    Returns (num_inserted_pdf_pages, inserted_pdf_page_indices).
    """
    pw, ph = layout["pw"], layout["ph"]
    body_fspec = load_font_spec(layout["body_family"])
    head_fspec = load_font_spec(layout["heading_family"])
    bg_color = layout["bg_color"]

    if layout["is_two_up"]:
        lx0, lx1 = layout["left_bounds"]
        rx0, rx1 = layout["right_bounds"]
        col_w = min(lx1 - lx0, rx1 - rx0)

        paginated, metrics = _paginate_toc_entries(toc_entries, layout, body_fspec, head_fspec, col_w)
        num_logical = len(paginated)
        sig_pages = ((num_logical + 3) // 4) * 4
        while len(paginated) < sig_pages:
            paginated.append([])

        num_toc_sheets = sig_pages // 2
        for k in range(num_toc_sheets):
            p = doc.new_page(pno=k, width=pw, height=ph)
            if bg_color is not None:
                p.draw_rect(p.rect, color=bg_color, fill=bg_color)

        shift_fn = lambda orig_idx: orig_idx + num_toc_sheets

        # Impose front signature: even k (front) -> [M-1-k | k], odd k (back) -> [k | M-1-k]
        for k in range(num_toc_sheets):
            page = doc[k]
            if k % 2 == 0:
                left_idx, right_idx = sig_pages - 1 - k, k
            else:
                left_idx, right_idx = k, sig_pages - 1 - k
            _draw_toc_column(
                page, paginated[left_idx], left_idx, num_logical,
                lx0, lx1, "left", layout, metrics, body_fspec, head_fspec, shift_fn,
            )
            _draw_toc_column(
                page, paginated[right_idx], right_idx, num_logical,
                rx0, rx1, "right", layout, metrics, body_fspec, head_fspec, shift_fn,
            )

        outline = [
            [e.level, f"{e.title} (p. {e.display_page})", shift_fn(e.target_pdf_idx) + 1]
            for e in toc_entries
        ]
        doc.set_toc(outline)
        return num_toc_sheets, list(range(num_toc_sheets))

    else:
        # 1-up standard PDF
        ex0, ex1 = layout["even_bounds"]
        ox0, ox1 = layout["odd_bounds"]
        col_w = min(ex1 - ex0, ox1 - ox0)

        insert_at = _choose_standard_insert_index(doc, logical_pages, toc_entries, layout, insert_at_override)

        # First paginate to determine how many TOC pages we will insert
        paginated, metrics = _paginate_toc_entries(toc_entries, layout, body_fspec, head_fspec, col_w)
        num_toc_pages = len(paginated)

        # If the 1-up book has NO printed page numbers, adjust displayed page numbers
        # so they match the final 1-indexed PDF page numbers after insertion!
        if not layout["has_printed_nums"]:
            adjusted_entries = [
                TocEntry(
                    level=e.level,
                    title=e.title,
                    display_page=str(e.target_pdf_idx + (num_toc_pages if e.target_pdf_idx >= insert_at else 0) + 1),
                    target_pdf_idx=e.target_pdf_idx,
                    target_side=e.target_side,
                )
                for e in toc_entries
            ]
            paginated, metrics = _paginate_toc_entries(adjusted_entries, layout, body_fspec, head_fspec, col_w)
            num_toc_pages = len(paginated)
            toc_entries = adjusted_entries

        for k in range(num_toc_pages):
            p = doc.new_page(pno=insert_at + k, width=pw, height=ph)
            if bg_color is not None:
                p.draw_rect(p.rect, color=bg_color, fill=bg_color)

        shift_fn = lambda orig_idx: orig_idx + (num_toc_pages if orig_idx >= insert_at else 0)

        for k in range(num_toc_pages):
            p_idx = insert_at + k
            page = doc[p_idx]
            x_left, x_right = (ex0, ex1) if (p_idx % 2 == 0) else (ox0, ox1)
            _draw_toc_column(
                page, paginated[k], k, num_toc_pages,
                x_left, x_right, "full", layout, metrics, body_fspec, head_fspec, shift_fn,
            )

        outline = [
            [e.level, f"{e.title} (p. {e.display_page})", shift_fn(e.target_pdf_idx) + 1]
            for e in toc_entries
        ]
        doc.set_toc(outline)
        return num_toc_pages, list(range(insert_at, insert_at + num_toc_pages))


def _collect_foreword_preface_pages(
    doc: pymupdf.Document,
    logical_pages: list[LogicalPage],
    toc_pages: list[LogicalPage],
    resolved: list[tuple[ExistingTocItem, Optional[str], Optional[int]]],
    layout: dict,
) -> list[int]:
    """
    Identify all 0-based original PDF page indices belonging to Foreword/Preface
    sections (both those listed in the existing TOC AND any standalone Foreword/
    Preface pages in front matter not listed in the TOC) for Roman numbering.
    """
    total_pages = len(doc)
    toc_pdf_set = {lp.pdf_page_idx for lp in toc_pages}
    fp_pages: set[int] = set()

    # 1) Foreword/Preface entries referenced in the existing TOC
    for idx, (item, _pnum, tidx) in enumerate(resolved):
        title = clean_text(item.title)
        if tidx is None or not FOREWORD_PREFACE_RE.match(title):
            continue
        next_tidx = None
        for _it2, _p2, tidx2 in resolved[idx + 1:]:
            if tidx2 is not None and tidx2 > tidx:
                next_tidx = tidx2
                break
        end_idx = (next_tidx - 1) if next_tidx is not None else min(total_pages - 1, tidx + 15)
        if end_idx - tidx > 30:
            end_idx = tidx + 30
        for p in range(tidx, max(tidx, end_idx) + 1):
            if p not in toc_pdf_set:
                fp_pages.add(p)

    # 2) Standalone Foreword/Preface pages in front matter (first 25 pages) not in TOC
    if not layout["is_two_up"]:
        for i in range(min(25, len(logical_pages))):
            lp = logical_pages[i]
            if lp.pdf_page_idx in toc_pdf_set or lp.pdf_page_idx in fp_pages or not lp.lines:
                continue
            top_lns = lp.lines[:3]
            if any(FOREWORD_PREFACE_RE.match(ln.text.strip()) and ln.size >= layout["body_size"] * 1.12 for ln in top_lns):
                # Extend until next major heading, TOC page, or already-collected FP page
                p = lp.pdf_page_idx
                fp_pages.add(p)
                for q in range(p + 1, min(total_pages, p + 12)):
                    if q in toc_pdf_set or q in fp_pages:
                        break
                    qlines = logical_pages[q].lines
                    if qlines and any(
                        ln.size >= layout["major_min"]
                        or CHAPTER_MARKER_RE.match(ln.text.strip())
                        or NAMED_SECTION_RE.match(ln.text.strip())
                        or FOREWORD_PREFACE_RE.match(ln.text.strip())
                        for ln in qlines[:3]
                    ):
                        break
                    fp_pages.add(q)

    return sorted(fp_pages)


def renumber_pages_roman(
    doc: pymupdf.Document,
    page_indices: list[int],
    layout: dict,
    start_num: int = 1,
) -> list[int]:
    """
    Replace Arabic footer/header page numbers with Roman numerals on the given
    1-up PDF pages (e.g., Foreword and Preface pages), matching the book's footer style.
    """
    if not page_indices or layout["is_two_up"]:
        return []
    body_fspec = load_font_spec(layout["body_family"])
    bg_fill = layout["bg_color"] if layout["bg_color"] is not None else (1.0, 1.0, 1.0)
    fsize_f = layout["footer_size"]
    fobj_f = body_fspec.bold_font if layout["footer_bold"] else body_fspec.reg_font
    fname_f = body_fspec.bold_name if layout["footer_bold"] else body_fspec.reg_name
    ffile_f = body_fspec.bold_file if layout["footer_bold"] else body_fspec.reg_file

    ex0, ex1 = layout["even_bounds"]
    ox0, ox1 = layout["odd_bounds"]

    touched: list[int] = []
    for k, p_idx in enumerate(page_indices):
        if not (0 <= p_idx < len(doc)):
            continue
        page = doc[p_idx]
        lines = extract_visual_lines(page)
        for ln in lines:
            anum, rnum = _is_page_number_line(ln, layout)
            if anum is not None or rnum is not None:
                pad_r = pymupdf.Rect(ln.bbox.x0 - 4.0, ln.bbox.y0 - 2.0, ln.bbox.x1 + 4.0, ln.bbox.y1 + 2.0)
                if page.rotation:
                    pad_r = pad_r * page.derotation_matrix
                page.add_redact_annot(pad_r, fill=bg_fill)
        page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_NONE)

        footer_str = to_roman(start_num + k)
        fw = fobj_f.text_length(footer_str, fontsize=fsize_f)
        x_left, x_right = (ex0, ex1) if (p_idx % 2 == 0) else (ox0, ox1)
        x_center = (x_left + x_right) / 2.0
        if layout["footer_align"] == "outer":
            fx = x_left if (p_idx % 2 == 1) else (x_right - fw)
        else:
            fx = x_center - fw / 2.0

        insert_text_visual(
            page,
            pymupdf.Point(fx, layout["footer_y"]),
            footer_str,
            fontname=fname_f,
            fontsize=fsize_f,
            color=layout["footer_color"],
            fontfile=ffile_f,
        )
        touched.append(p_idx)
    return touched


def _build_clean_entries_from_existing(
    resolved: list[tuple[ExistingTocItem, Optional[str], Optional[int]]],
    layout: dict,
) -> list[TocEntry]:
    """
    Convert resolved items from a messy EPUB TOC into clean print-book TocEntry
    objects (stripping Cover, Title Page, Copyright, Dedication, Foreword, Preface,
    Also By, etc.) while preserving Part/Chapter and indentation hierarchy.
    """
    kept: list[tuple[ExistingTocItem, str, int]] = []
    skipped_fp_target: Optional[int] = None
    for item, pnum_str, target_pdf_idx in resolved:
        title = clean_text(item.title)
        if not title or TOC_HEADER_RE.match(title):
            continue
        if FOREWORD_PREFACE_RE.match(title):
            skipped_fp_target = target_pdf_idx
            continue
        # Also skip subtitle / author / wrapped continuation lines attached to a skipped Foreword/Preface or Figure/Table
        if skipped_fp_target is not None and target_pdf_idx is not None and abs(target_pdf_idx - skipped_fp_target) <= 1:
            if target_pdf_idx == skipped_fp_target or len(title.split()) <= 3:
                continue
        skipped_fp_target = None
        if EBOOK_BLOAT_RE.match(title):
            if re.match(r"(?i)^(?:figure|table)\s+\d+", title):
                skipped_fp_target = target_pdf_idx
            continue
        if pnum_str is None or target_pdf_idx is None:
            continue
        kept.append((item, pnum_str, target_pdf_idx))

    if not kept:
        return []

    pw = layout["pw"]
    col_center = pw / 2.0

    # Lines sharing an identical x0 across >= 3 entries are left-aligned at an indent, NOT centered!
    x0_freq = Counter(round(it.lines[0].bbox.x0, 0) for it, _, _ in kept)

    def _is_centered(ln: TextLine) -> bool:
        if x0_freq[round(ln.bbox.x0, 0)] >= 3:
            return False
        cx = (ln.bbox.x0 + ln.bbox.x1) / 2.0
        return abs(cx - col_center) < pw * 0.08 and ln.bbox.x0 > pw * 0.22

    left_x0s = [it.lines[0].bbox.x0 for it, _, _ in kept if not _is_centered(it.lines[0])]
    global_base_x0 = min(left_x0s) if left_x0s else min(it.lines[0].bbox.x0 for it, _, _ in kept)

    # Compute per-TOC-page base_x0 so books whose original TOC pages have different
    # left margins (e.g. shrunk page 1 at x0=80 vs page 2 at x0=58) keep consistent L1/L2 levels!
    page_x0s: dict[int, list[float]] = {}
    for it, _, _ in kept:
        ln0 = it.lines[0]
        if not _is_centered(ln0):
            page_x0s.setdefault(it.logical_page.pdf_page_idx, []).append(ln0.bbox.x0)

    page_base_x0: dict[int, float] = {}
    has_indent_hierarchy = False
    for p_idx, xs in sorted(page_x0s.items()):
        if xs and (max(xs) - min(xs) >= 10.0):
            page_base_x0[p_idx] = min(xs)
            has_indent_hierarchy = True
    if not has_indent_hierarchy:
        has_indent_hierarchy = any(
            (it.lines[0].bbox.x0 >= global_base_x0 + 10.0) and not _is_centered(it.lines[0])
            for it, _, _ in kept
        )

    has_parts = any(PART_HEADING_RE.match(it.title) for it, _, _ in kept)
    bold_cnt = sum(1 for it, _, _ in kept if it.lines[0].is_bold)
    has_bold_hierarchy = (0.12 <= (bold_cnt / len(kept)) <= 0.85) and not has_indent_hierarchy

    entries: list[TocEntry] = []
    seen_part = False
    for it, pnum_str, target_pdf_idx in kept:
        ln0 = it.lines[0]
        base_x0 = page_base_x0.get(it.logical_page.pdf_page_idx, global_base_x0)
        is_part = bool(PART_HEADING_RE.match(it.title))
        if is_part:
            seen_part = True
            lvl = 1
        elif has_indent_hierarchy:
            lvl = 2 if (not _is_centered(ln0) and ln0.bbox.x0 >= base_x0 + 10.0) else 1
        elif has_parts and seen_part and not NAMED_SECTION_RE.match(it.title):
            # Chapters beneath Part headers become Level 2; trailing back-matter returns to Level 1
            if re.match(r"(?i)^(?:chapter|ch\.?|\d+[.\s:])", it.title):
                lvl = 2
            else:
                lvl = 1
        elif has_bold_hierarchy:
            lvl = 1 if ln0.is_bold else 2
        else:
            lvl = 1

        if not entries:
            lvl = 1
        entries.append(TocEntry(
            level=lvl,
            title=clean_text(it.title),
            display_page=pnum_str,
            target_pdf_idx=target_pdf_idx,
            target_side=it.logical_page.side,
        ))

    # Merge split bare-marker + subtitle pairs (e.g. "CHAPTER 7" + "Postindustrial Politics",
    # "january" + "Your Life's Task...", "1. MY HERITAGE:" + "The Family...", "PART ONE" + "The Colours...")
    # and merge broken mid-sentence wrapped bulleted/numbered sub-summaries.
    MONTH_RE = re.compile(
        r"(?i)^(?:january|february|march|april|may|june|july|august|september|october|november|december)$"
    )
    merged: list[TocEntry] = []
    i = 0
    while i < len(entries):
        cur = entries[i]
        # Clean all-lowercase month/chapter/section markers (e.g. "january" -> "January", "index" -> "Index")
        if cur.title == cur.title.lower() and (
            CHAPTER_MARKER_RE.match(cur.title)
            or MONTH_RE.match(cur.title)
            or NAMED_SECTION_RE.match(cur.title)
        ):
            cur = TocEntry(cur.level, _smart_title_case(cur.title), cur.display_page, cur.target_pdf_idx, cur.target_side)

        if i + 1 < len(entries):
            nxt = entries[i + 1]
            is_bare_marker = bool(
                CHAPTER_MARKER_RE.match(cur.title)
                or MONTH_RE.match(cur.title)
                or cur.title.rstrip().endswith(":")
            )
            nxt_is_marker = bool(
                CHAPTER_MARKER_RE.match(nxt.title)
                or PART_HEADING_RE.match(nxt.title)
                or MONTH_RE.match(nxt.title)
                or re.match(r"^(?:§\s*\d+|\d+[.\s:])", nxt.title)
            )
            if is_bare_marker and not nxt_is_marker:
                same_target = nxt.target_pdf_idx == cur.target_pdf_idx
                # Also merge if subtitle was unlinked and fuzzy-matched an earlier page (backward jump!)
                backward_jump = nxt.target_pdf_idx < cur.target_pdf_idx
                if same_target or backward_jump:
                    nxt_t = _smart_title_case(nxt.title) if (nxt.title == nxt.title.lower() and len(nxt.title) <= 60) else nxt.title
                    sep = " " if cur.title.rstrip().endswith((":", "–", "—", "-")) else ": "
                    cur = TocEntry(
                        level=cur.level,
                        title=clean_text(f"{cur.title.rstrip()}{sep}{nxt_t}"),
                        display_page=cur.display_page,
                        target_pdf_idx=cur.target_pdf_idx,
                        target_side=cur.target_side,
                    )
                    i += 2
                    merged.append(cur)
                    continue

        # Merge mid-sentence wrapped continuations of bulleted/numbered sub-summaries onto previous entry
        if merged:
            prev = merged[-1]
            starts_mid = bool(
                (cur.title and cur.title[0].islower() and not re.match(r"^(?:c\.|n\s*\+|e\.g\.)", cur.title))
                or cur.title.startswith("•")
            )
            prev_ends_mid = bool(
                prev.title.rstrip().endswith(("•", "—", "–"))
                or re.search(r"\b\d+\.$", prev.title.rstrip())
            )
            is_sub_bullet_wrap = (
                (
                    "•" in prev.title
                    or "•" in cur.title
                    or re.match(r"^\d+\.\s+[A-Z].*\.\s+\d+\.", prev.title)
                    or (prev.level == 2 and cur.level == 2 and starts_mid)
                )
                and not CHAPTER_MARKER_RE.match(cur.title)
                and not PART_HEADING_RE.match(cur.title)
                and not re.match(r"^(?:§\s*\d+|Chapter\b|Part\b)", cur.title, re.I)
                and (starts_mid or prev_ends_mid)
            )
            if is_sub_bullet_wrap:
                merged[-1] = TocEntry(
                    level=prev.level,
                    title=clean_text(f"{prev.title} {cur.title}"),
                    display_page=prev.display_page,
                    target_pdf_idx=prev.target_pdf_idx,
                    target_side=prev.target_side,
                )
                i += 1
                continue

        merged.append(cur)
        i += 1

    return merged


def replace_existing_toc_inplace(
    doc: pymupdf.Document,
    toc_pages: list[LogicalPage],
    toc_entries: list[TocEntry],
    layout: dict,
    foreword_preface_orig_pages: Optional[list[int]] = None,
) -> tuple[int, list[int], list[int]]:
    """
    Replace an existing messy 1-up EPUB TOC in-place with a clean, book-matched
    print-book TOC at the exact same location in the PDF, and renumber any
    Foreword/Preface pages with continuous Roman numerals.
    Returns (num_new_toc_pages, new_toc_pdf_indices, roman_fp_pdf_indices).
    """
    old_indices = sorted({lp.pdf_page_idx for lp in toc_pages})
    old_start, old_end = old_indices[0], old_indices[-1]
    num_old = old_end - old_start + 1

    pw, ph = layout["pw"], layout["ph"]
    body_fspec = load_font_spec(layout["body_family"])
    head_fspec = load_font_spec(layout["heading_family"])
    bg_color = layout["bg_color"]

    ex0, ex1 = layout["even_bounds"]
    ox0, ox1 = layout["odd_bounds"]
    col_w = min(ex1 - ex0, ox1 - ox0)

    paginated, metrics = _paginate_toc_entries(toc_entries, layout, body_fspec, head_fspec, col_w)
    num_new = len(paginated)
    delta = num_new - num_old

    def shift_fn(orig_idx: int) -> int:
        if orig_idx < old_start:
            return orig_idx
        if orig_idx > old_end:
            return orig_idx + delta
        return old_start

    # If the book has NO printed page numbers, adjust display_page to final PDF page numbers
    if not layout["has_printed_nums"]:
        adjusted_entries = [
            TocEntry(
                level=e.level,
                title=e.title,
                display_page=str(shift_fn(e.target_pdf_idx) + 1),
                target_pdf_idx=e.target_pdf_idx,
                target_side=e.target_side,
            )
            for e in toc_entries
        ]
        paginated, metrics = _paginate_toc_entries(adjusted_entries, layout, body_fspec, head_fspec, col_w)
        num_new = len(paginated)
        delta = num_new - num_old
        toc_entries = adjusted_entries

    # Split Foreword/Preface pages into those before TOC vs after TOC for continuous Roman numbering
    fp_orig = [p for p in (foreword_preface_orig_pages or []) if not (old_start <= p <= old_end)]
    fp_before = [p for p in fp_orig if p < old_start]
    fp_after_shifted = [p + delta for p in fp_orig if p > old_end]

    # Delete old messy TOC pages and insert clean pages at old_start
    doc.delete_pages(from_page=old_start, to_page=old_end)
    for k in range(num_new):
        p = doc.new_page(pno=old_start + k, width=pw, height=ph)
        if bg_color is not None:
            p.draw_rect(p.rect, color=bg_color, fill=bg_color)

    toc_roman_start = 1 + len(fp_before)
    for k in range(num_new):
        p_idx = old_start + k
        page = doc[p_idx]
        x_left, x_right = (ex0, ex1) if (p_idx % 2 == 0) else (ox0, ox1)
        _draw_toc_column(
            page, paginated[k], k, num_new,
            x_left, x_right, "full", layout, metrics, body_fspec, head_fspec, shift_fn,
            roman_start=toc_roman_start,
        )

    # Renumber Foreword/Preface pages in Roman numerals (before TOC: i..; after TOC: continuing after TOC)
    roman_fp_pages: list[int] = []
    if fp_before:
        roman_fp_pages.extend(renumber_pages_roman(doc, fp_before, layout, start_num=1))
    if fp_after_shifted:
        roman_fp_pages.extend(
            renumber_pages_roman(doc, fp_after_shifted, layout, start_num=toc_roman_start + num_new)
        )

    outline = [
        [e.level, f"{e.title} (p. {e.display_page})", shift_fn(e.target_pdf_idx) + 1]
        for e in toc_entries
    ]
    doc.set_toc(outline)
    return num_new, list(range(old_start, old_start + num_new)), roman_fp_pages


# ---------------------------------------------------------------------------
# Main Processing Pipeline
# ---------------------------------------------------------------------------

def _pick_sample_book_page(doc: pymupdf.Document, exclude_indices: set[int]) -> Optional[int]:
    """Pick a representative interior book page for side-by-side visual comparison."""
    n = len(doc)
    for frac in (0.15, 0.25, 0.10, 0.35):
        idx = int(n * frac)
        if 0 <= idx < n and idx not in exclude_indices and len(doc[idx].get_text().strip()) > 100:
            return idx
    for idx in range(n):
        if idx not in exclude_indices and len(doc[idx].get_text().strip()) > 40:
            return idx
    return None


def process_pdf(
    pdf_path: str,
    output_dir: str,
    mode: str = "auto",
    force: bool = False,
    dry_run: bool = False,
    preview: bool = False,
    ignore_outline: bool = False,
    insert_at: Optional[int] = None,
    keep_existing_layout: bool = False,
) -> dict:
    name = os.path.basename(pdf_path)
    doc = pymupdf.open(pdf_path)

    layout = detect_layout(doc, mode_override=mode)
    logical_pages = build_logical_pages(doc, layout)
    toc_state, toc_pages, existing_items = inspect_existing_toc(doc, logical_pages, layout)

    fmt_label = "2-up booklet" if layout["is_two_up"] else "1-up standard"
    style_summary = (
        f"format={fmt_label}, {layout['pw']}x{layout['ph']}, "
        f"body={layout['body_size']}pt ({layout['body_family']}), "
        f"heading={layout['toc_title_size']}pt ({layout['heading_family']})"
    )

    if toc_state == "NUMBERED_TOC" and not force:
        has_numbered_bloat = (
            not keep_existing_layout
            and not layout["is_two_up"]
            and any(
                EBOOK_BLOAT_RE.match(it.title.strip()) or FOREWORD_PREFACE_RE.match(it.title.strip())
                for it in existing_items
            )
        )
        if not has_numbered_bloat:
            print(f"[SKIP] {name}: already has numbered in-book TOC ({len(existing_items)} items) | {style_summary}")
            doc.close()
            return {"file": name, "action": "skip", "state": toc_state, "mode": layout["mode"]}

        # Existing numbered TOC contains ebook/non-content bloat (e.g. Title Page, Dedication,
        # Acknowledgments, Notes) -> prefer clean PDF outline if available (avoids wrapped inline
        # page numbers from the old numbered layout), else fall back to resolved existing items.
        outline_clean = _extract_from_outline(doc, logical_pages, layout) if not ignore_outline else []
        if len(outline_clean) >= 5:
            clean_entries = outline_clean
            fp_orig_pages = _collect_foreword_preface_pages(doc, logical_pages, toc_pages, [], layout)
        else:
            num_to_lp: dict[str, LogicalPage] = {}
            for lp in logical_pages:
                dnum = _display_num_for_page(lp, layout)
                if dnum not in num_to_lp:
                    num_to_lp[dnum] = lp
            resolved_num: list[tuple[ExistingTocItem, Optional[str], Optional[int]]] = []
            for it in existing_items:
                if it.existing_num and it.existing_num in num_to_lp:
                    lp_t = num_to_lp[it.existing_num]
                    resolved_num.append((it, it.existing_num, lp_t.pdf_page_idx))
                elif it.existing_num and it.existing_num.isdigit():
                    p_idx_guess = max(0, min(len(doc) - 1, int(it.existing_num) - 1))
                    resolved_num.append((it, it.existing_num, p_idx_guess))
                else:
                    resolved_num.append((it, None, None))
            missing_its = [it for it, p, _ in resolved_num if p is None]
            if missing_its:
                sub_res = _resolve_unnumbered_items(doc, logical_pages, toc_pages, missing_its, layout)
                sub_map = {id(it): (p, tidx) for it, p, tidx in sub_res}
                resolved_num = [
                    (it, sub_map[id(it)][0], sub_map[id(it)][1]) if id(it) in sub_map else (it, p, tidx)
                    for it, p, tidx in resolved_num
                ]
            fp_orig_pages = _collect_foreword_preface_pages(doc, logical_pages, toc_pages, resolved_num, layout)
            clean_entries = _build_clean_entries_from_existing(resolved_num, layout)
        if clean_entries:
            if dry_run:
                print(f"[DRY-RUN:CLEAN-REPLACE] {name}: {len(clean_entries)} clean entries (replacing {len(toc_pages)}p numbered TOC) | {style_summary}")
                doc.close()
                return {"file": name, "action": "dry-run-replace", "entries": len(clean_entries), "mode": layout["mode"]}
            os.makedirs(output_dir, exist_ok=True)
            out_path = os.path.join(output_dir, name)
            num_new, new_indices, roman_fp_indices = replace_existing_toc_inplace(
                doc, toc_pages, clean_entries, layout, foreword_preface_orig_pages=fp_orig_pages
            )
            doc.save(out_path, garbage=3, deflate=True)
            if preview:
                base = re.sub(r"[^\w\- ]+", "_", os.path.splitext(name)[0])[:40].strip()
                for k, p_idx in enumerate(new_indices):
                    img_path = os.path.join(output_dir, f"{base}_toc_clean_{k + 1}.png")
                    doc[p_idx].get_pixmap(dpi=130).save(img_path)
                    print(f"  [PREVIEW] {img_path}")
            doc.close()
            print(f"[OK:CLEAN-REPLACED] {name}: replaced {len(toc_pages)}p numbered TOC with {num_new}p clean TOC ({len(clean_entries)} entries) -> {out_path}")
            return {"file": name, "action": "replaced", "old_pages": len(toc_pages), "inserted": num_new, "entries": len(clean_entries), "roman_fp": len(roman_fp_indices), "mode": layout["mode"]}

        print(f"[SKIP] {name}: already has numbered in-book TOC ({len(existing_items)} items) | {style_summary}")
        doc.close()
        return {"file": name, "action": "skip", "state": toc_state, "mode": layout["mode"]}

    # Case 2: Existing in-book TOC WITHOUT page numbers
    if toc_state == "UNNUMBERED_TOC" and not force:
        has_ebook_bloat = (
            not keep_existing_layout
            and not layout["is_two_up"]
            and any(
                EBOOK_BLOAT_RE.match(it.title.strip()) or FOREWORD_PREFACE_RE.match(it.title.strip())
                for it in existing_items
            )
        )
        if has_ebook_bloat:
            # Replace messy EPUB TOC (containing Cover/Title Page/Copyright/Foreword/Preface/etc.)
            # in-place with a clean print-book TOC, and number Foreword/Preface pages in Roman numerals.
            resolved = _resolve_unnumbered_items(doc, logical_pages, toc_pages, existing_items, layout)
            fp_orig_pages = _collect_foreword_preface_pages(doc, logical_pages, toc_pages, resolved, layout)
            # If the existing TOC packs multiple sub-sections into inline run-on paragraphs
            # (e.g. "•"-separated or "1. Foo. 2. Bar. 3. Baz."), prefer the clean PDF sidebar outline
            # when available so every sub-section gets its own intact, unchopped line!
            packed_cnt = sum(
                1 for it in existing_items
                if "•" in it.title or re.search(r"\b1\.\s+\S+.*\b2\.\s+\S+", it.title)
            )
            outline_clean = _extract_from_outline(doc, logical_pages, layout) if (packed_cnt >= 5 and not ignore_outline) else []
            if len(outline_clean) >= max(10, int(len(existing_items) * 0.5)):
                clean_entries = outline_clean
            else:
                clean_entries = _build_clean_entries_from_existing(resolved, layout)
            if clean_entries:
                if dry_run:
                    print(f"[DRY-RUN:CLEAN-REPLACE] {name}: {len(clean_entries)} clean entries (replacing {len(toc_pages)}p EPUB TOC, {len(fp_orig_pages)}p Roman Foreword/Preface) | {style_summary}")
                    for e in clean_entries[:12]:
                        print(f"    L{e.level} {'  ' * (e.level - 1)}{e.title} .... {e.display_page}")
                    if len(clean_entries) > 12:
                        print(f"    ... (+{len(clean_entries) - 12} more)")
                    doc.close()
                    return {"file": name, "action": "dry-run-replace", "entries": len(clean_entries), "fp_pages": len(fp_orig_pages), "mode": layout["mode"]}

                os.makedirs(output_dir, exist_ok=True)
                out_path = os.path.join(output_dir, name)
                num_new, new_indices, roman_fp_indices = replace_existing_toc_inplace(
                    doc, toc_pages, clean_entries, layout, foreword_preface_orig_pages=fp_orig_pages
                )
                doc.save(out_path, garbage=3, deflate=True)
                if preview:
                    base = re.sub(r"[^\w\- ]+", "_", os.path.splitext(name)[0])[:40].strip()
                    for k, p_idx in enumerate(new_indices):
                        img_path = os.path.join(output_dir, f"{base}_toc_clean_{k + 1}.png")
                        doc[p_idx].get_pixmap(dpi=130).save(img_path)
                        print(f"  [PREVIEW] {img_path}")
                    if roman_fp_indices:
                        fp_img = os.path.join(output_dir, f"{base}_roman_fp_1.png")
                        doc[roman_fp_indices[0]].get_pixmap(dpi=130).save(fp_img)
                        print(f"  [ROMAN]   {fp_img}")
                    sample_idx = _pick_sample_book_page(doc, set(new_indices) | set(roman_fp_indices))
                    if sample_idx is not None:
                        samp_path = os.path.join(output_dir, f"{base}_book_sample.png")
                        doc[sample_idx].get_pixmap(dpi=110).save(samp_path)
                        print(f"  [SAMPLE]  {samp_path}")
                doc.close()
                fp_note = f", {len(roman_fp_indices)}p Foreword/Preface numbered in Roman" if roman_fp_indices else ""
                print(f"[OK:CLEAN-REPLACED] {name}: replaced {len(toc_pages)}p EPUB TOC with {num_new}p clean TOC ({len(clean_entries)} entries{fp_note}) -> {out_path}")
                return {"file": name, "action": "replaced", "old_pages": len(toc_pages), "inserted": num_new, "entries": len(clean_entries), "roman_fp": len(roman_fp_indices), "mode": layout["mode"]}

        if dry_run:
            resolved = _resolve_unnumbered_items(doc, logical_pages, toc_pages, existing_items, layout)
            matched = sum(1 for it, p, _ in resolved if not it.has_number and p is not None)
            unres = sum(1 for it, p, _ in resolved if not it.has_number and p is None)
            print(f"[DRY-RUN:NUMBER-EXISTING] {name}: {matched} resolved, {unres} unresolved | {style_summary}")
            for it, pnum, _ in resolved[:12]:
                tag = pnum if pnum else "??"
                print(f"    {it.title} .... {tag}")
            if len(resolved) > 12:
                print(f"    ... (+{len(resolved) - 12} more)")
            doc.close()
            return {"file": name, "action": "dry-run-number", "matched": matched, "unresolved": unres, "mode": layout["mode"]}

        os.makedirs(output_dir, exist_ok=True)
        out_path = os.path.join(output_dir, name)
        stamped, unresolved, mod_pages = annotate_unnumbered_toc(doc, logical_pages, toc_pages, existing_items, layout)
        if stamped == 0:
            print(f"[WARN] {name}: found unnumbered TOC ({len(existing_items)} items) but could not resolve any page numbers.")
            doc.close()
            return {"file": name, "action": "warn", "state": toc_state, "mode": layout["mode"]}

        doc.save(out_path, garbage=3, deflate=True)
        if preview:
            base = re.sub(r"[^\w\- ]+", "_", os.path.splitext(name)[0])[:40].strip()
            for idx_k, p_idx in enumerate(mod_pages):
                img_path = os.path.join(output_dir, f"{base}_toc_numbered_{idx_k + 1}.png")
                doc[p_idx].get_pixmap(dpi=130).save(img_path)
                print(f"  [PREVIEW] {img_path}")
            sample_idx = _pick_sample_book_page(doc, set(mod_pages))
            if sample_idx is not None:
                samp_path = os.path.join(output_dir, f"{base}_book_sample.png")
                doc[sample_idx].get_pixmap(dpi=110).save(samp_path)
                print(f"  [SAMPLE]  {samp_path}")

        doc.close()
        print(f"[OK:NUMBERED] {name}: added {stamped} page numbers ({unresolved} unresolved) onto existing TOC -> {out_path}")
        return {"file": name, "action": "numbered", "stamped": stamped, "unresolved": unresolved, "mode": layout["mode"]}

    # Case 3: No in-book TOC (or --force) -> generate and insert a matching TOC
    toc_entries = extract_toc_entries(doc, logical_pages, layout, prefer_outline=not ignore_outline)
    if not toc_entries:
        print(f"[WARN] {name}: no headings extracted ({style_summary}); inspect fonts manually.")
        doc.close()
        return {"file": name, "action": "warn", "state": toc_state, "mode": layout["mode"]}

    if dry_run:
        print(f"[DRY-RUN:GENERATE] {name}: {len(toc_entries)} entries | {style_summary}")
        for e in toc_entries[:12]:
            print(f"    L{e.level} {'  ' * (e.level - 1)}{e.title} .... {e.display_page}")
        if len(toc_entries) > 12:
            print(f"    ... (+{len(toc_entries) - 12} more)")
        doc.close()
        return {"file": name, "action": "dry-run-generate", "entries": len(toc_entries), "mode": layout["mode"]}

    os.makedirs(output_dir, exist_ok=True)
    out_path = os.path.join(output_dir, name)
    num_inserted, inserted_indices = insert_generated_toc(
        doc, toc_entries, logical_pages, layout, insert_at_override=insert_at
    )
    doc.save(out_path, garbage=3, deflate=True)

    if preview:
        base = re.sub(r"[^\w\- ]+", "_", os.path.splitext(name)[0])[:40].strip()
        for k, p_idx in enumerate(inserted_indices):
            suffix = f"toc_sheet{k + 1}" if layout["is_two_up"] else f"toc_page{k + 1}"
            img_path = os.path.join(output_dir, f"{base}_{suffix}.png")
            doc[p_idx].get_pixmap(dpi=130).save(img_path)
            print(f"  [PREVIEW] {img_path}")
        sample_idx = _pick_sample_book_page(doc, set(inserted_indices))
        if sample_idx is not None:
            samp_path = os.path.join(output_dir, f"{base}_book_sample.png")
            doc[sample_idx].get_pixmap(dpi=110).save(samp_path)
            print(f"  [SAMPLE]  {samp_path}")

    doc.close()
    unit = "booklet TOC sheets" if layout["is_two_up"] else "1-up TOC pages"
    print(f"[OK:GENERATED] {name}: inserted {num_inserted} {unit} ({len(toc_entries)} entries) | {style_summary} -> {out_path}")
    return {"file": name, "action": "generated", "inserted": num_inserted, "entries": len(toc_entries), "mode": layout["mode"]}


def _worker_process_pdf(task: tuple) -> dict:
    """Top-level worker wrapper for ProcessPoolExecutor batch runs."""
    pdf_path, output_dir, kwargs = task
    t0 = time.time()
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            res = process_pdf(pdf_path, output_dir, **kwargs)
        res["elapsed"] = round(time.time() - t0, 2)
        res["log"] = buf.getvalue()
        return res
    except Exception as exc:
        return {
            "file": os.path.basename(pdf_path),
            "action": "error",
            "error": repr(exc),
            "elapsed": round(time.time() - t0, 2),
            "log": buf.getvalue(),
        }


def main():
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(line_buffering=True)
        except Exception:
            pass

    parser = argparse.ArgumentParser(
        description="Add, clean, or number a book-matched Table of Contents for both 2-up booklet and 1-up PDF books."
    )
    parser.add_argument("--input", required=True, help="Path to a single PDF or a folder of PDFs.")
    parser.add_argument("--output-dir", default="TOC_Output", help="Directory to save modified PDFs.")
    parser.add_argument(
        "--mode",
        choices=("auto", "booklet", "standard"),
        default="auto",
        help="PDF layout mode: auto-detect (default), 2-up booklet, or 1-up standard.",
    )
    parser.add_argument("--force", action="store_true", help="Generate a fresh TOC even if an in-book TOC already exists.")
    parser.add_argument("--dry-run", action="store_true", help="Scan and report TOC state & entries without writing PDFs.")
    parser.add_argument("--preview", action="store_true", help="Render TOC pages + a sample book page as PNGs for visual QA.")
    parser.add_argument("--ignore-outline", action="store_true", help="Ignore existing PDF sidebar outline and extract headings from page text.")
    parser.add_argument("--insert-at", type=int, default=None, help="For 1-up PDFs without TOC: 0-based page index where TOC pages are inserted.")
    parser.add_argument(
        "--keep-existing-layout",
        action="store_true",
        help="Stamp numbers onto existing unnumbered TOCs without cleaning/replacing non-content items.",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=0,
        help="Parallel worker processes for folder batches (0 = auto: min(8, cpu_count); 1 = sequential).",
    )
    args = parser.parse_args()

    if os.path.isdir(args.input):
        pdfs = [
            os.path.join(args.input, f)
            for f in sorted(os.listdir(args.input))
            if f.lower().endswith(".pdf")
        ]
    elif os.path.isfile(args.input):
        pdfs = [args.input]
    else:
        print(f"Error: input not found: {args.input}", file=sys.stderr)
        sys.exit(1)

    kwargs = {
        "mode": args.mode,
        "force": args.force,
        "dry_run": args.dry_run,
        "preview": args.preview,
        "ignore_outline": args.ignore_outline,
        "insert_at": args.insert_at,
        "keep_existing_layout": args.keep_existing_layout,
    }

    workers = args.workers if args.workers > 0 else min(8, os.cpu_count() or 4)
    if len(pdfs) <= 1 or workers <= 1:
        for pdf_path in pdfs:
            process_pdf(pdf_path, args.output_dir, **kwargs)
    else:
        t_start = time.time()
        tasks = [(p, args.output_dir, kwargs) for p in pdfs]
        counts: Counter[str] = Counter()
        errors: list[str] = []
        with concurrent.futures.ProcessPoolExecutor(max_workers=min(workers, len(pdfs))) as ex:
            futs = {ex.submit(_worker_process_pdf, t): t[0] for t in tasks}
            done = 0
            for fut in concurrent.futures.as_completed(futs):
                done += 1
                res = fut.result()
                action = res.get("action", "unknown")
                counts[action] += 1
                log_lines = (res.get("log") or "").strip().splitlines()
                status_lines = [l for l in log_lines if l.startswith(("[OK:", "[DRY-RUN:", "[SKIP]", "[WARN]"))]
                headline = status_lines[-1] if status_lines else (log_lines[0] if log_lines else f"[{action}] {res.get('file')}")
                if action == "error":
                    errors.append(f"{res.get('file')}: {res.get('error')}")
                    headline = f"[ERROR] {res.get('file')}: {res.get('error')}"
                print(f"[{done:02d}/{len(pdfs)}] ({res.get('elapsed', 0.0):5.1f}s) {headline}", flush=True)
                if args.dry_run and len(log_lines) > 1:
                    for extra in log_lines[1:]:
                        print(extra, flush=True)

        total_s = round(time.time() - t_start, 2)
        summary_parts = ", ".join(f"{k}={v}" for k, v in sorted(counts.items()))
        print(f"\nCompleted {len(pdfs)} PDFs in {total_s}s ({summary_parts}).", flush=True)
        if errors:
            print(f"Errors ({len(errors)}):", file=sys.stderr)
            for err in errors:
                print(f"  - {err}", file=sys.stderr)
            sys.exit(1)


if __name__ == "__main__":
    main()
