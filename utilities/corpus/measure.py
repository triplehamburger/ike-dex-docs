"""Measure a converted AsciiDoc against its source PDF, without using ike-fidelity.

The numbers are crude on purpose: they are the same on every run, so a change between two runs
is a change in the converter. They are not a judgement of quality; the hand-verified cases in
corpus/expected are that.
"""
from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

import pdfplumber

WORD = re.compile(r"[a-z0-9]+")
CELL_SPEC = re.compile(r"[\d.+*<^>a-z]*\|$")


def tokens(text: str) -> list[str]:
    return WORD.findall(text.lower())


def norm_cell(text: str) -> str:
    text = re.sub(r"\[\.[a-z-]+\]#{1,2}|#{2}", "", text)  # [.underline]## ... ##
    text = re.sub(r"\+\+|[*_`^~]", "", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip().lower()


def adoc_tables(text: str) -> list[list[str]]:
    """The cells of every |=== block, in order, as normalised strings."""
    tables: list[list[str]] = []
    lines = text.split("\n")
    i = 0
    while i < len(lines):
        if lines[i].strip() == "|===":
            j = i + 1
            while j < len(lines) and lines[j].strip() != "|===":
                j += 1
            body = "\n".join(lines[i + 1:j])
            chunks = re.split(r"(?<!\\)\|", body)[1:]
            cells = []
            for chunk in chunks:
                chunk = re.sub(r"\s*[\d.]*[+*][\d.<^>a-z]*$", "", chunk)  # span or format of the next cell
                cell = norm_cell(chunk)
                if cell:
                    cells.append(cell)
            tables.append(cells)
            i = j
        i += 1
    return tables


def pdf_facts(pdf_path: Path) -> dict:
    words: list[str] = []
    italic = bold = pages = images = 0
    tables: list[list[str]] = []
    with pdfplumber.open(pdf_path) as pdf:
        pages = len(pdf.pages)
        for page in pdf.pages:
            images += len(page.images)
            for w in page.extract_words(extra_attrs=["fontname"]):
                words.extend(tokens(w["text"]))
                font = w["fontname"].lower()
                if "italic" in font or "oblique" in font:
                    italic += 1
                if "bold" in font or "black" in font:
                    bold += 1
            for table in page.find_tables():
                cells = []
                for row in table.extract():
                    for cell in row:
                        c = norm_cell(cell or "")
                        if c:
                            cells.append(c)
                tables.append(cells)
    return {"pages": pages, "words": words, "italic_words": italic, "bold_words": bold,
            "images": images, "tables": tables}


def measure(pdf_path: Path, adoc_path: Path) -> dict:
    pdf = pdf_facts(pdf_path)
    text = adoc_path.read_text(encoding="utf-8")
    adoc_words = Counter(tokens(text))
    pdf_words = Counter(pdf["words"])
    missing = sum((pdf_words - adoc_words).values())
    extra = sum((adoc_words - pdf_words).values())

    a_tables = adoc_tables(text)
    pool = Counter(c for t in a_tables for c in t)
    compared = matched = 0
    unmatched_tables = []
    for n, cells in enumerate(pdf["tables"], 1):
        hit = sum(1 for c in cells if pool.get(c))
        compared += len(cells)
        matched += hit
        if cells and hit < len(cells):
            unmatched_tables.append({"pdf_table": n, "cells": len(cells), "matched": hit,
                                     "first_missing": [c for c in cells if not pool.get(c)][:3]})

    headings = Counter(len(m.group(1)) for m in re.finditer(r"(?m)^(=+) \S", text))
    body = re.sub(r"(?s)(?m)^(----|\.\.\.\.)\n.*?^\1$", "", text)  # listing blocks out
    bold_paras = len(re.findall(r"(?m)^\*\d+[.)]", text))
    return {
        "pdf_pages": pdf["pages"],
        "pdf_words": len(pdf["words"]),
        "adoc_chars": len(text),
        "words_missing": missing,
        "words_missing_pct": round(100 * missing / max(1, len(pdf["words"])), 2),
        "words_extra": extra,
        "pdf_tables": len(pdf["tables"]),
        "adoc_tables": len(a_tables),
        "table_cells_compared": compared,
        "table_cells_matched": matched,
        "table_cells_matched_pct": round(100 * matched / max(1, compared), 2),
        "tables_with_unmatched_cells": unmatched_tables,
        "headings_by_level": {f"h{k}": v for k, v in sorted(headings.items())},
        "ordered_items": len(re.findall(r"(?m)^\s*(?:\.+|\d+\.) \S", body)),
        "bullet_items": len(re.findall(r"(?m)^\s*(?:\*+|-) \S", body)),
        "numbered_bold_paragraphs": bold_paras,
        "pdf_italic_words": pdf["italic_words"],
        "pdf_bold_words": pdf["bold_words"],
        "adoc_italic_words": sum(len(tokens(m)) for m in re.findall(r"(?<![\w_])_([^_\n]+)_(?![\w_])", body)),
        "adoc_bold_words": sum(len(tokens(m)) for m in re.findall(r"(?<![\w*])\*([^*\n]+)\*(?![\w*])", body)),
        "pdf_images": pdf["images"],
        "adoc_images": len(re.findall(r"(?m)^image::", text)),
    }
