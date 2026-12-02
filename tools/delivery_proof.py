"""Validate exact destination bytes and the two independent reports before filing a delivery."""

from __future__ import annotations

import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import re
from urllib.parse import unquote, urlsplit

from markdown_it import MarkdownIt
from mdit_py_plugins.footnote import footnote_plugin
from pypdf import PdfReader

from book_pipeline import output_filenames


def file_hash(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


class ReadingBody(HTMLParser):
    """Read the actual rendered book body, ignoring the separate TOC and page furniture."""

    def __init__(self, *, main_only):
        super().__init__(convert_charrefs=True)
        self.inside = not main_only
        self.text = []
        self.md_hashes = []
        self.targets = []
        self.anchor = None

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        if tag == "main":
            self.inside = True
        if tag == "meta" and attrs.get("name") == "translation-md-sha256":
            self.md_hashes.append(attrs.get("content"))
        if self.inside and tag == "a":
            self.anchor = (attrs.get("href", ""), [])

    def handle_data(self, text):
        if self.inside:
            self.text.append(text)
        if self.anchor is not None:
            self.anchor[1].append(text)

    def handle_endtag(self, tag):
        if tag == "main":
            self.inside = False
        if tag == "a" and self.anchor is not None:
            href, label = self.anchor
            self.targets.append(("".join(label), href))
            self.anchor = None

    def normalized_text(self):
        return " ".join(" ".join(self.text).split())


def source_map(body, pdf_name, pages):
    refs = {}
    covered = set()
    for label, href in body.targets:
        match = re.fullmatch(r"(s\d+) · PDF (\d+(?:, \d+)*)", label)
        target = urlsplit(href)
        if not match:
            if (
                not target.scheme
                and not target.netloc
                and unquote(target.path).lower().endswith(".pdf")
            ):
                require(
                    unquote(target.path) == pdf_name and not target.query,
                    "local PDF link differs from opened sibling",
                )
                if target.fragment:
                    number = re.fullmatch(r"page=(\d+)", target.fragment)
                    require(number and 1 <= int(number[1]) <= pages, "wrong local PDF page")
            continue
        block, numbers = match.groups()
        numbers = list(map(int, numbers.split(", ")))
        require(
            block not in refs and all(1 <= i <= pages for i in numbers),
            "duplicate source block or page outside PDF",
        )
        require(
            not target.scheme
            and not target.netloc
            and not target.query
            and unquote(target.path) == pdf_name
            and target.fragment == f"page={numbers[0]}",
            "source link must open the named sibling PDF at its actual page",
        )
        refs[block] = (numbers, href)
        covered.update(numbers)
    require(refs, "no readable source references in book")
    return refs, covered


def markdown_body(path):
    parser = MarkdownIt("commonmark", {"html": False}).enable("table").use(footnote_plugin)
    body = ReadingBody(main_only=False)
    body.feed(parser.render(path.read_text(encoding="utf-8")))
    return body


def verify_reading_proof(folder, qa, hashes):
    report_path = folder / "report.json"
    attestation = qa.get("reading_print") or {}
    require(
        attestation.get("report_sha256") == file_hash(report_path),
        "QA points to another browser report",
    )
    report = json.loads(report_path.read_text(encoding="utf-8"))
    require(
        report.get("html_sha256") == hashes["translation.fa.html"]
        and report.get("engine")
        and report.get("issues") == []
        and report.get("network_requests") == [],
        "browser issues, missing evidence or wrong HTML revision",
    )
    require(
        report.get("opened_pdf", {}).get("sha256") == hashes["original.pdf"]
        and report["opened_pdf"].get("opened_by") == "browser_link",
        "reading test did not open the actual source PDF",
    )
    views = report.get("views", [])
    require(
        sorted(view.get("name", "") for view in views) == ["desktop", "mobile"],
        "missing reading views",
    )
    for view in views:
        screenshot = folder / (view["name"] + ".png")
        with screenshot.open("rb") as stream:
            require(stream.read(8) == b"\x89PNG\r\n\x1a\n", "invalid reading screenshot")
        require(
            file_hash(screenshot) == view.get("screenshot_sha256")
            and view.get("overflow") is False
            and view.get("brokenAnchors") == [],
            "reading screenshot or layout mismatch",
        )
    print_pdf = folder / "reading-test.pdf"
    require(report.get("pdf_sha256") == file_hash(print_pdf), "wrong print PDF revision")
    printed = PdfReader(print_pdf)
    count = len(printed.pages)
    require(count > 0, "empty printed PDF")
    for page in printed.pages:
        width, height = sorted(map(float, (page.mediabox.width, page.mediabox.height)))
        require(abs(width - 595.28) < 2 and abs(height - 841.89) < 2, "printed page is not A4")
    next_page = 1
    for start, end in attestation.get("viewed_print_ranges", []):
        require(
            type(start) is int
            and type(end) is int
            and start == next_page
            and start <= end <= count,
            "wrong or overlapping print inspection range",
        )
        next_page = end + 1
    require(
        next_page == count + 1 and attestation.get("inspection_method"),
        "QA must account for every page of this print revision",
    )
    return count


def verify_files(source_sha256, book_version_id, record, outputs, review, qa, proof_dir):
    """Return a delivery receipt, or raise on incomplete, conflicting or unreadable evidence.

    The caller resolves destination links to these files and supplies trusted worker/session
    identities. Storage must read back the final catalog separately before closing the queue.
    """
    require(record.get("book_version_id") == book_version_id, "catalog version differs")
    revision = record.get("current_artifact_revision") or record.get("revision")
    require(revision, "catalog missing artifact revision")
    policy = record["language_decision"]["policy"]
    require(
        policy in ("source_persian", "translate_to_fa", "mixed_selective"),
        "unknown language policy",
    )
    roles = {"original.pdf", "original.md"}
    translated = policy != "source_persian"
    if translated:
        roles.update(("translation.fa.md", "translation.fa.html"))
    names, _ = output_filenames(record)
    expected_names = {role: names[role] for role in roles}
    require(
        set(outputs) == roles and record.get("output_filenames") == expected_names,
        "wrong output roles or names",
    )
    files = {role: Path(value) for role, value in outputs.items()}
    for role, file in files.items():
        require(
            file.is_file() and file.name == names[role],
            "missing or incorrectly named output: " + role,
        )
    hashes = {role: file_hash(file) for role, file in files.items()}
    require(
        record.get("hashes") == {names[role]: value for role, value in hashes.items()},
        "destination bytes differ from catalog",
    )
    require(source_sha256 == hashes["original.pdf"], "original PDF source hash mismatch")
    count = len(PdfReader(files["original.pdf"]).pages)
    require(count > 0 and record.get("pdf_pages") == count, "PDF page count differs")
    for report in (review, qa):
        require(
            report
            and report.get("verdict", "").lower() in ("pass", "pass_with_limitations")
            and report.get("worker_ref")
            and report.get("scope")
            and report.get("evidence")
            and report.get("book_version_id") == book_version_id
            and report.get("revision") == revision
            and report.get("hashes") == hashes,
            "missing or stale role report for this version",
        )
    require(
        review["worker_ref"] != qa["worker_ref"], "Review and QA need independent worker references"
    )

    original = markdown_body(files["original.md"])
    original_refs, coverage = source_map(original, names["original.pdf"], count)
    for exc in record.get("page_exceptions", []):
        number = exc.get("page")
        require(
            type(number) is int
            and 1 <= number <= count
            and number not in coverage
            and exc.get("reason")
            and exc.get("evidence"),
            "invalid exempt source page",
        )
        coverage.add(number)
    require(coverage == set(range(1, count + 1)), "source coverage missing from page map")
    print_count = None
    if translated:
        md = markdown_body(files["translation.fa.md"])
        html = ReadingBody(main_only=True)
        html.feed(files["translation.fa.html"].read_text(encoding="utf-8"))
        require(
            html.md_hashes == [hashes["translation.fa.md"]]
            and html.normalized_text() == md.normalized_text(),
            "HTML body differs from the translated Markdown",
        )
        for body in (md, html):
            refs, _ = source_map(body, names["original.pdf"], count)
            require(
                list(refs.items()) == list(original_refs.items()), "translation source map differs"
            )
        print_count = verify_reading_proof(Path(proof_dir), qa, hashes)
    return dict(
        book_version_id=book_version_id,
        revision=revision,
        hashes=hashes,
        pdf_pages=count,
        print_pages=print_count,
        review_ref=review["worker_ref"],
        qa_ref=qa["worker_ref"],
    )
