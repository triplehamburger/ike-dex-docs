"""Check the converter against the hand-verified cases in corpus/expected/cases.yaml.

Needs the real PDFs, so it is skipped unless IKE_CORPUS_DIR names the folder that holds them:

    IKE_CORPUS_DIR=<folder> python -m unittest discover -s utilities/corpus -p "test_corpus.py"
"""
from __future__ import annotations

import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
from measure import norm_cell  # noqa: E402
import run_corpus  # noqa: E402

PDF_DIR = os.environ.get("IKE_CORPUS_DIR")
CASES = yaml.safe_load((HERE / "expected" / "cases.yaml").read_text(encoding="utf-8"))["cases"]
FILES = {e["id"]: e["file"] for e in yaml.safe_load((HERE / "corpus.yaml").read_text(encoding="utf-8"))["pdfs"]}


def squash(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def section(adoc: str, heading: str) -> str:
    lines = adoc.split("\n")
    for i, line in enumerate(lines):
        m = re.match(r"(=+) (.*)", line)
        if m and m.group(2).startswith(heading):
            level = len(m.group(1))
            end = len(lines)
            for j in range(i + 1, len(lines)):
                n = re.match(r"(=+) ", lines[j])
                if n and len(n.group(1)) <= level:
                    end = j
                    break
            return "\n".join(lines[i + 1:end])
    raise AssertionError(f"no section starting {heading!r}")


def table_with_caption(adoc: str, caption: str) -> str:
    lines = adoc.split("\n")
    for i, line in enumerate(lines):
        if line.startswith(".") and caption in line:
            start = next(j for j in range(i, len(lines)) if lines[j].strip() == "|===")
            end = next(j for j in range(start + 1, len(lines)) if lines[j].strip() == "|===")
            return "\n".join(lines[start:end + 1])
    raise AssertionError(f"no table captioned {caption!r}")


def check(case: dict, adoc: str) -> None:
    kind = case["kind"]
    if kind == "text-in-section":
        body = section(adoc, case["section"])
        assert squash(case["phrase"]) in squash(re.sub(r"\|", " ", body)), "phrase not found in the section"
        # the phrase must be running text, not table cells
        outside = re.sub(r"(?s)\|===.*?\|===", "", body)
        assert squash(case["phrase"]) in squash(outside), "phrase is inside a table"
        for bad in case.get("forbid", []):
            assert bad not in body, f"{bad!r} found in the section"
    elif kind == "table-cells":
        table = table_with_caption(adoc, case["caption"])
        norm = norm_cell(table.replace("|", " | "))
        for cell in case["cells"]:
            assert norm_cell(cell) in norm, f"cell {cell!r} not in the table"
    elif kind == "list-items":
        body = section(adoc, case["section"])
        items = re.findall(r"(?m)^\. (.*)$", body)  # the first level of the ordered list
        want = case["starts_with"]
        assert len(items) == len(want), f"{len(items)} list items, expected {len(want)}"
        for got, start in zip(items, want):
            assert norm_cell(got).startswith(norm_cell(start)), f"{got[:50]!r} does not start with {start!r}"
    elif kind == "headings":
        marks = "=" * case["level"]
        found = [m.group(1) for m in re.finditer(rf"(?m)^{marks} (.*)$", adoc)]
        assert len(found) == len(case["starts_with"]), f"{len(found)} headings of level {case['level']}"
        for got, want in zip(found, case["starts_with"]):
            assert got.startswith(want), f"{got!r} does not start with {want!r}"
    else:
        raise AssertionError(f"unknown kind {kind}")


@unittest.skipUnless(PDF_DIR, "IKE_CORPUS_DIR is not set")
class CorpusCases(unittest.TestCase):
    adocs: dict[str, str] = {}

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        for pdf_id in {c["pdf"] for c in CASES}:
            pdf = Path(PDF_DIR) / FILES[pdf_id]
            out = Path(cls.tmp.name) / pdf_id
            result = run_corpus.convert(pdf, out)
            if result["adoc"] is None:
                raise RuntimeError(f"{pdf_id} did not convert; see {out / 'convert.log'}")
            cls.adocs[pdf_id] = result["adoc"].read_text(encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()


def make(case: dict):
    def test(self):
        adoc = self.adocs[case["pdf"]]
        if case.get("known_failing"):
            try:
                check(case, adoc)
            except AssertionError:
                return
            self.fail(f"{case['id']} now passes: remove known_failing from cases.yaml")
        check(case, adoc)
    return test


for _case in CASES:
    setattr(CorpusCases, "test_" + re.sub(r"\W", "_", _case["id"]), make(_case))

if __name__ == "__main__":
    unittest.main()
