"""Independent technical QA for the bundled synthetic books. Requires Chromium/Playwright and pdftoppm.

The bounded image comparison below is only a regression oracle for this known
two-page fixture layout. The production QA worker must inspect its own book.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "v2"


def fingerprint_page(path):
    # Poppler writes binary P5 PGM. No separate image library is needed.
    with path.open("rb") as image:
        if image.readline().strip() != b"P5":
            raise ValueError("expected a grayscale page render")
        size = image.readline()
        while size.startswith(b"#"):
            size = image.readline()
        width, height = map(int, size.split())
        if int(image.readline()) != 255:
            raise ValueError("unexpected PGM depth")
        data = image.read()
    if len(data) != width * height:
        raise ValueError("truncated page render")
    # Average darkness in a 20 x 28 grid retains paragraph, table and margin layout.
    values = []
    for row in range(28):
        for col in range(20):
            x0, x1 = width * col // 20, width * (col + 1) // 20
            y0, y1 = height * row // 28, height * (row + 1) // 28
            total = sum(sum(data[y * width + x0 : y * width + x1]) for y in range(y0, y1))
            values.append(255 - round(total / ((x1 - x0) * (y1 - y0))))
    return bytes(values)


def rendered_pages(pdf):
    with tempfile.TemporaryDirectory() as temp:
        prefix = Path(temp) / "page"
        subprocess.run(["pdftoppm", "-gray", "-scale-to", "560", str(pdf), str(prefix)], check=True)
        images = sorted(prefix.parent.glob("page-*.pgm"), key=lambda p: int(p.stem.split("-")[-1]))
        return [fingerprint_page(page) for page in images]


def run(role, context, folder):
    if role != "qa":
        raise ValueError("fixture QA cannot act as producer/reviewer")
    outputs = {key: Path(path) for key, path in context["outputs"].items()}
    report = {key: context[key] for key in ("book_version_id", "revision", "hashes")}
    report.update(
        worker_ref=context.get("worker_reference", "fixture-qa-browser"),
        verdict="pass",
        scope="Technical checks of compiled synthetic PDF and reconstruction of all source pages.",
    )
    pdf = PdfReader(outputs["original.pdf"])
    persian = "translation.fa.html" not in outputs
    ref = PdfReader(FIXTURES / ("persian.pdf" if persian else "nonfa.pdf"))
    if [p.extract_text() for p in pdf.pages] != [p.extract_text() for p in ref.pages]:
        raise ValueError("QA oracle supports only its observed synthetic source")
    md = outputs["original.md"].read_text(encoding="utf-8")
    expected = "اصطلاح API" if persian else "without losing its condition"
    if expected not in md:
        raise ValueError("synthetic source reconstruction is missing")
    report["evidence"] = (
        "Reopened named source PDF and original Markdown and compared source pages to fixture."
    )
    if persian:
        return report
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    # check_reading refuses overwriting an earlier revision.
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        proof = Path(temp) / "browser"
        subprocess.run(
            [
                "node",
                str(ROOT / "tools/check_reading.mjs"),
                str(outputs["translation.fa.html"]),
                str(proof),
            ],
            check=True,
        )
        fingerprints = rendered_pages(proof / "reading-test.pdf")
        reference = json.loads((FIXTURES / "reading-layout.json").read_text(encoding="utf-8"))[
            "pages_hex"
        ]
        if len(fingerprints) != len(reference):
            raise ValueError("synthetic print page count differs from inspected reference")
        for actual, expected_hex in zip(fingerprints, reference):
            deviations = [abs(a - b) for a, b in zip(actual, bytes.fromhex(expected_hex))]
            if max(deviations) > 40 or sum(deviations) / len(deviations) > 2.5:
                raise ValueError("synthetic print layout differs; review this print manually")
        for file in proof.iterdir():
            out = folder / file.name
            if out.exists():
                raise FileExistsError(out)
            file.replace(out)
    report["reading_print"] = dict(
        report_sha256=hashlib.sha256((folder / "report.json").read_bytes()).hexdigest(),
        viewed_print_ranges=[[1, len(fingerprints)]],
        inspection_method="Each page raster-compared to the visually inspected two-page synthetic reference.",
    )
    report["evidence"] += (
        " Desktop and mobile Chromium, actual sibling PDF link request, full A4 page raster comparison."
    )
    return report
