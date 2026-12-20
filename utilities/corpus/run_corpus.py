"""Convert every PDF of the corpus, measure the result, and write a scorecard.

    python utilities/corpus/run_corpus.py --pdf-dir <folder with the PDFs> --out <run folder>

By default the runs are the ids of corpus.yaml, and a PDF whose checksum differs is refused. To test
documents the corpus does not list, give --pdf <path> (repeatable, no checksum) or --all to run every
PDF in --pdf-dir.

Per PDF it writes <out>/<id>/<id>.adoc, convert.log, fidelity.json, fidelity.log and measure.json,
then <out>/scorecard.json and <out>/scorecard.md. ike-fidelity runs on its own, so its exit code
never hides the converted file. Use --repeat to convert twice and report whether the files match.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
UTILITIES = HERE.parent
sys.path.insert(0, str(HERE))
from measure import measure  # noqa: E402

CONVERT = "import sys, document_to_asciidoc as m; sys.exit(m.main(sys.argv[1:]))"
FIDELITY = "import sys, check_fidelity as m; sys.exit(m.main(sys.argv[1:]))"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(code: str, args: list[str], log: Path) -> tuple[int, float]:
    env = dict(os.environ, PYTHONUTF8="1")
    start = time.time()
    proc = subprocess.run([sys.executable, "-c", code, *args], cwd=UTILITIES, env=env,
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    log.write_text(proc.stdout + proc.stderr, encoding="utf-8")
    return proc.returncode, round(time.time() - start, 1)


def convert(pdf: Path, out: Path) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    adoc = out / f"{pdf.stem}.adoc"
    code, secs = run(CONVERT, [str(pdf), "-o", str(adoc), "--images-dir", str(out / "images")],
                     out / "convert.log")
    log = (out / "convert.log").read_text(encoding="utf-8")
    engine = next((l.rsplit(", ", 1)[-1].split(" engine")[0] for l in log.splitlines()
                   if l.startswith("Wrote ")), None)
    return {"exit": code, "seconds": secs, "engine": engine, "adoc": adoc if adoc.exists() else None}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pdf-dir", type=Path, default=os.environ.get("IKE_CORPUS_DIR"))
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--corpus", type=Path, default=HERE / "corpus.yaml")
    ap.add_argument("--only", action="append", default=[], help="run only this id (repeatable)")
    ap.add_argument("--repeat", action="store_true", help="convert a second time and compare")
    ap.add_argument("--pdf", action="append", default=[],
                    help="run one PDF by path (repeatable); no checksum is required")
    ap.add_argument("--all", action="store_true",
                    help="run every PDF in --pdf-dir, whether or not corpus.yaml lists it")
    args = ap.parse_args()
    if not args.pdf_dir and not args.pdf:
        ap.error("give --pdf-dir or IKE_CORPUS_DIR, or a --pdf path")
    args.pdf_dir = Path(args.pdf_dir) if args.pdf_dir else None
    # the converters run from the utilities folder, so a path given on the command line is resolved
    # against the folder the harness was started in, not the one it runs from
    args.out = args.out.resolve()

    if args.pdf:
        entries = [{"id": Path(p).stem, "file": str(Path(p).resolve())} for p in args.pdf]
    elif args.all:
        entries = [{"id": p.stem, "file": str(p.resolve())} for p in sorted(args.pdf_dir.glob("*.pdf"))]
    else:
        entries = yaml.safe_load(args.corpus.read_text(encoding="utf-8"))["pdfs"]
    card: dict[str, dict] = {}
    for e in entries:
        if args.only and e["id"] not in args.only:
            continue
        pdf = Path(e["file"]) if args.pdf or args.all else args.pdf_dir / e["file"]
        if not pdf.exists():
            # the converters run from the utilities folder, so a path given on the command line is
            # resolved against the folder the harness was started in, not the one it runs from
            card[e["id"]] = {"error": f"{pdf} not found (paths are resolved against the current folder)"}
            continue
        if "sha256" in e and sha256(pdf) != e["sha256"]:
            card[e["id"]] = {"error": f"{pdf} has a different checksum"}
            continue
        out = args.out / e["id"]
        print(f"{e['id']}: convert ...", flush=True)
        conv = convert(pdf, out)
        entry: dict = {"convert": {k: v for k, v in conv.items() if k != "adoc"}}
        if conv["adoc"] is None:
            entry["error"] = "no .adoc written; see convert.log"
            card[e["id"]] = entry
            continue
        print(f"{e['id']}: fidelity ...", flush=True)
        code, secs = run(FIDELITY, [str(pdf), str(conv["adoc"]), "--json", str(out / "fidelity.json"), "-v"],
                         out / "fidelity.log")
        entry["fidelity"] = {"exit": code, "seconds": secs}
        print(f"{e['id']}: measure ...", flush=True)
        entry["measure"] = measure(pdf, conv["adoc"])
        (out / "measure.json").write_text(json.dumps(entry["measure"], indent=2), encoding="utf-8")
        if args.repeat:
            again = convert(pdf, out / "repeat")
            same = again["adoc"] is not None and sha256(again["adoc"]) == sha256(conv["adoc"])
            entry["repeat_identical"] = same
        card[e["id"]] = entry

    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "scorecard.json").write_text(json.dumps(card, indent=2), encoding="utf-8")
    (args.out / "scorecard.md").write_text(markdown(card), encoding="utf-8")
    print(markdown(card))
    return 0


ROWS = [
    ("engine", lambda e: e["convert"]["engine"]),
    ("convert seconds", lambda e: e["convert"]["seconds"]),
    ("fidelity exit", lambda e: e["fidelity"]["exit"]),
    ("PDF words", lambda e: e["measure"]["pdf_words"]),
    ("words missing %", lambda e: e["measure"]["words_missing_pct"]),
    ("PDF tables", lambda e: e["measure"]["pdf_tables"]),
    ("AsciiDoc tables", lambda e: e["measure"]["adoc_tables"]),
    ("table cells matched %", lambda e: e["measure"]["table_cells_matched_pct"]),
    ("tables with unmatched cells", lambda e: len(e["measure"]["tables_with_unmatched_cells"])),
    ("headings by level", lambda e: e["measure"]["headings_by_level"]),
    ("ordered list items", lambda e: e["measure"]["ordered_items"]),
    ("numbered bold paragraphs", lambda e: e["measure"]["numbered_bold_paragraphs"]),
    ("italic words: PDF / AsciiDoc", lambda e: f'{e["measure"]["pdf_italic_words"]} / {e["measure"]["adoc_italic_words"]}'),
    ("bold words: PDF / AsciiDoc", lambda e: f'{e["measure"]["pdf_bold_words"]} / {e["measure"]["adoc_bold_words"]}'),
    ("PDF / AsciiDoc images", lambda e: f'{e["measure"]["pdf_images"]} / {e["measure"]["adoc_images"]}'),
    ("repeat identical", lambda e: e.get("repeat_identical", "not run")),
]


def markdown(card: dict) -> str:
    ids = list(card)
    lines = ["| | " + " | ".join(ids) + " |", "|---|" + "---|" * len(ids)]
    for name, fn in ROWS:
        cells = []
        for i in ids:
            try:
                cells.append(str(fn(card[i])))
            except (KeyError, TypeError):
                cells.append(card[i].get("error", "-"))
        lines.append(f"| {name} | " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    raise SystemExit(main())
