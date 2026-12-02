"""Page-at-a-time worker and source-backed review oracle for the public fixtures only.

The Persian translation is the kit's authored answer key. Recognition uses all
PDF pages, so a new PDF metadata edition is recognized without using its name.
This module must never be selected as a production translation worker.
"""

import hashlib
import json
from pathlib import Path
import re
import unicodedata
from urllib.parse import unquote
from zipfile import ZipFile

from pypdf import PdfReader


FIXTURES = Path(__file__).parent / "fixtures" / "v2"


def _digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _pages(path):
    return [unicodedata.normalize("NFKC", page.extract_text()) for page in PdfReader(path).pages]


def _fixture(context):
    source = Path(context["source_path"])
    if _digest(source) != context["source_sha256"]:
        raise ValueError("fixture source SHA-256 changed")
    pages = _pages(source)
    if len(pages) != context["pages"]:
        raise ValueError("fixture physical page count changed")
    for name in ("persian", "nonfa"):
        if pages == _pages(FIXTURES / f"{name}.pdf"):
            spec = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
            spec["book_version_id"] = context["book_version_id"]
            return spec
    raise ValueError("source is outside the public synthetic fixture set")


def _write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _produce(context, folder, spec):
    page = context["next_page"]
    if not 1 <= page <= context["pages"]:
        raise ValueError("invalid fixture continuation page")
    identity = {k: context[k] for k in ("book_version_id", "source_sha256")}
    if page == 1:
        progress = {
            **identity,
            "next_page": 1,
            "raw_blocks": [],
            "translation": [],
            "policy": spec["language_decision"]["policy"],
        }
    else:
        with ZipFile(context["previous"]) as checkpoint:
            progress = json.loads(checkpoint.read("progress.json"))
        if (
            any(progress[k] != value for k, value in identity.items())
            or progress["next_page"] != page
        ):
            raise ValueError("checkpoint belongs to a different source, version, or page")

    raw = spec["reconstruction"]["raw_blocks"]
    translation = spec.get("translation", [])
    if progress["raw_blocks"] != [b for b in raw if b["pdf_page"] < page]:
        raise ValueError("prior reconstruction checkpoint has a gap or duplicate")
    if progress["translation"] != [b for b in translation if max(b["pdf_pages"]) < page]:
        raise ValueError("prior translation checkpoint has a gap or duplicate")
    progress["raw_blocks"].extend(b for b in raw if b["pdf_page"] == page)
    # A paragraph or table spanning two pages becomes complete on its last page.
    progress["translation"].extend(b for b in translation if max(b["pdf_pages"]) == page)
    progress["next_page"] = page + 1
    _write(folder / "progress.json", progress)
    if page == context["pages"]:
        spec["reconstruction"]["raw_blocks"] = progress["raw_blocks"]
        if translation:
            spec["translation"] = progress["translation"]
        _write(folder / "spec.json", spec)
    return {"next_page": page + 1}


def _paragraphs(md):
    """Keep ordered body paragraphs and table rows; strip source references only."""
    body = re.sub(r"\[s\d+ · PDF [\d, ]+\]\([^\n]*?\.pdf#page=\d+\)", "", md)
    return [p.strip() for p in body.strip().split("\n\n") if p.strip()]


def _expected_blocks(spec, translated):
    model = spec["reconstruction"]
    raw = {b["id"]: b for b in model["raw_blocks"]}
    blocks = spec["translation"] if translated else model["blocks"]
    for block in blocks:
        inputs = [block] if translated else [raw[ref] for ref in block["refs"]]
        if block["kind"] == "table":
            rows = [inputs[0]["columns"], ["---"] * len(inputs[0]["columns"])]
            rows.extend(row for part in inputs for row in part["rows"])
            yield "\n".join("| " + " | ".join(row) + " |" for row in rows)
        else:
            value = " ".join(" ".join(part["text"].split()) for part in inputs)
            if block["kind"] == "heading":
                value = "#" * block["level"] + " " + value
            elif block["kind"] == "footnote":
                value = f"[^{block['note_id']}]: " + value
            yield value


def _review(context, spec):
    outputs = {role: Path(path) for role, path in context["outputs"].items()}
    roles = {"original.pdf", "original.md"}
    if "translation" in spec:
        roles.update(("translation.fa.md", "translation.fa.html"))
    hashes = {role: _digest(path) for role, path in outputs.items()}
    if set(outputs) != roles or hashes != context["hashes"]:
        raise ValueError("fixture review role or hash mismatch")
    pdf = outputs["original.pdf"]
    if hashes["original.pdf"] != context["source_sha256"]:
        raise ValueError("delivered PDF differs from the opened source")
    for role in sorted(roles - {"original.pdf"}):
        body = outputs[role].read_text(encoding="utf-8")
        links = re.findall(r'(?:\]\(|href=")([^\s"<>]+?\.pdf)#page=(\d+)', body)
        if not links or any(
            unquote(name) != pdf.name or not 1 <= int(page) <= context["pages"]
            for name, page in links
        ):
            raise ValueError(f"{role}: wrong PDF filename or page")
        if role.endswith(".md"):
            if _paragraphs(body) != list(_expected_blocks(spec, role == "translation.fa.md")):
                raise ValueError(f"{role}: fixture text, table, ordering or coverage differs")
        elif f'content="{hashes["translation.fa.md"]}"' not in body:
            raise ValueError("HTML points to a different translation revision")
    return {
        "book_version_id": context["book_version_id"],
        "revision": context["revision"],
        "hashes": hashes,
        "verdict": "pass",
        "scope": f"All {context['pages']} physical pages; authored fixture answer key",
        "worker_ref": context.get("worker_reference", "independent-fixture-review"),
        "evidence": {
            "source_sha256": context["source_sha256"],
            "last_page": context["pages"],
            "method": "Opened source PDF and every output; compared ordered blocks, "
            "table cells, conditions, units, and PDF page links.",
            "limitations": "Synthetic answer key. English running footers and table "
            "continuation labels normalize to one table. Visual printing "
            "is checked separately by QA.",
        },
    }


def run(role, context, folder):
    spec = _fixture(context)
    if role == "produce":
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        return _produce(context, folder, spec)
    if role == "review":
        return _review(context, spec)
    raise ValueError(f"unsupported fixture worker role: {role}")
