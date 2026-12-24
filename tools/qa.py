"""Local book HTML checks using upstream Playwright and PyMuPDF.
No translation, cloud access, or delivery approval. Run --help first.
"""
import argparse
import hashlib
import json
import os
import re
from pathlib import Path
import shutil
import sys
from urllib.parse import unquote, urlsplit

def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

def check(source, output, browser=None):
    from playwright.sync_api import sync_playwright
    import fitz
    source, output = source.resolve(), output.resolve()
    if source.parent == output or source.parent in output.parents:
        raise ValueError("Keep QA evidence outside the final book folder")
    if output.exists() and any(output.iterdir()):
        raise ValueError("Use a new empty evidence directory for this revision")
    output.mkdir(parents=True, exist_ok=True)
    source_bytes = source.read_bytes()
    source_digest = hashlib.sha256(source_bytes).hexdigest()
    data = source_bytes.decode("utf-8-sig")
    warnings, pdf_cache = [], {}
    errors, views, pdf_links = [], [], set()
    expected_pdf = (source.name[:-len("translation.fa.html")] + "original.pdf"
                    if source.name.endswith("translation.fa.html") else "original.pdf")
    with sync_playwright() as pw:
        exe = browser or os.environ.get("CHROMIUM_EXECUTABLE_PATH") or shutil.which("chromium") or shutil.which("google-chrome")
        launch = {"executable_path": exe} if exe else {}
        b = pw.chromium.launch(**launch)
        try:
            ctx = b.new_context(offline=True, java_script_enabled=False)
            ctx.set_default_timeout(60000)
            page = ctx.new_page()
            requests = []
            page.on("request", lambda r: requests.append(r.url) if r.url.startswith(("http:", "https:")) else None)
            page.set_content(data, wait_until="load", timeout=60000)
            page.evaluate("async()=>{await Promise.all([...document.fonts].map(f=>f.load()));await document.fonts.ready;await Promise.all([...document.images].map(i=>i.decode().catch(()=>{})))}")
            static = page.evaluate("""()=>({
              images:document.images.length,
              brokenImages:[...document.images].filter(i=>!i.complete||!i.naturalWidth).length,
              externalImages:[...document.images].filter(i=>!(i.getAttribute('src')||'').startsWith('data:image/')).length,
              scripts:document.scripts.length,
              fonts:[...document.fonts].map(f=>({name:f.family,status:f.status})),
              links:[...document.querySelectorAll('a[href]')].map(a=>a.getAttribute('href')),
              ids:[...document.querySelectorAll('[id]')].map(e=>e.id),
              text:document.body.innerText
            })""")
            for key in ("brokenImages", "externalImages", "scripts"):
                if static[key]:
                    errors.append(key)
            if re.search(r"\{\{(?:TITLE|AUTHOR|REGULAR|BOLD|CSS|TOC|CONTENT|OFL)\}\}", data):
                errors.append("unresolved_template")
            if len(static["ids"]) != len(set(static["ids"])):
                errors.append("duplicate_ids")
            if not static["fonts"] or any(f["status"] != "loaded" for f in static["fonts"]):
                errors.append("fonts_unverified")
            for link in static.pop("links"):
                u = urlsplit(link)
                if link.startswith("#"):
                    if unquote(u.fragment) not in static["ids"]:
                        errors.append("missing_anchor:" + link)
                elif u.scheme or u.netloc or not link:
                    errors.append("nonlocal_link:" + link[:100])
                else:
                    name = unquote(u.path)
                    p = (source.parent / name).resolve()
                    if name != expected_pdf or p.parent != source.parent or p.name != expected_pdf or not p.is_file() or u.query:
                        errors.append("missing_or_unsafe_pdf:" + name[:120])
                    else:
                        if p not in pdf_cache:
                            pdf_bytes = p.read_bytes()
                            with fitz.open(stream=pdf_bytes, filetype="pdf") as original:
                                pdf_cache[p] = (len(original), hashlib.sha256(pdf_bytes).hexdigest())
                        pdf_links.add(p)
                        match = re.fullmatch(r"page=([0-9]+)", u.fragment)
                        if not match or not 1 <= int(match.group(1)) <= pdf_cache[p][0]:
                            errors.append("invalid_pdf_page")
            if not pdf_links:
                errors.append("missing_source_pdf_link")
            text = static.pop("text")
            for marker in ("pending_review", "pending_qa", "یادداشت انطباق"):
                if marker in text:
                    warnings.append("possible_production_metadata:" + marker)
            static.pop("ids")
            for width in (360, 390, 768, 1280):
                page.set_viewport_size({"width": width, "height": 900})
                measured = page.evaluate("()=>({width:innerWidth,scroll:document.documentElement.scrollWidth})")
                views.append(measured)
                if measured["scroll"] > width + 1:
                    errors.append("horizontal_overflow:" + str(width))
                page.screenshot(path=str(output / (str(width) + ".png")))
            page.emulate_media(media="print")
            page.set_viewport_size({"width":673,"height":986})
            print_layout = page.evaluate("""()=>({
                scroll:document.documentElement.scrollWidth,
                visible:[...document.querySelectorAll('main')].some(e=>e.getBoundingClientRect().height>0 && getComputedStyle(e).visibility!=='hidden' && getComputedStyle(e).opacity!=='0')
            })""")
            if print_layout["scroll"] > 675:
                errors.append("print_horizontal_overflow")
            if not print_layout["visible"]:
                errors.append("print_main_hidden_or_missing")
            pdf = output / "print.pdf"
            page.pdf(path=str(pdf), format="A4", print_background=True)
            if requests:
                errors.append("external_requests")
            ctx.close()
        finally:
            b.close()
    # Screenshots are evidence for a reviewer. Image presence is not visual approval.
    with fitz.open(pdf) as doc:
        suspicious = []
        for i, p in enumerate(doc):
            if abs(p.rect.width - 595.276) > 2 or abs(p.rect.height - 841.89) > 2:
                errors.append("not_a4:" + str(i + 1))
            if len(p.get_text().strip()) < 80 and not p.get_image_info():
                suspicious.append(i + 1)
            p.get_pixmap(matrix=fitz.Matrix(1, 1)).save(output / ("page-%04d.png" % (i + 1)))
        pages = len(doc)
    if digest(source) != source_digest or any(digest(p) != value[1] for p, value in pdf_cache.items()):
        errors.append("input_changed_during_check")
    report = {
        "input_sha256": source_digest,
        "pdf_sources": {p.name: pdf_cache[p][1] for p in sorted(pdf_links)},
        "print_sha256": digest(pdf),
        "technical_status": "fail" if errors else "pass",
        "errors": sorted(set(errors)), "warnings": warnings,
        "views": views, "document": static, "print_pages": pages,
        "pages_requiring_attention": suspicious,
        "visual_status": "pending", "content_review": "pending",
        "delivery_authorized": False,
    }
    report["evidence_sha256"] = {p.name: digest(p) for p in sorted(output.glob("*.png"))}
    (output / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    return report

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("html", type=Path)
    p.add_argument("evidence", type=Path)
    p.add_argument("--browser", help="Actual Chromium executable, or CHROMIUM_EXECUTABLE_PATH")
    a = p.parse_args()
    try:
        # A fresh evidence directory prevents stale page images after shorter revisions.
        if a.evidence.exists() and any(a.evidence.iterdir()):
            raise ValueError("Use a new empty evidence directory for this revision")
        r = check(a.html, a.evidence, a.browser)
        print(json.dumps({k:r[k] for k in ("technical_status","errors","print_pages","visual_status","delivery_authorized")}))
        return int(r["technical_status"] != "pass")
    except Exception as e:
        print(json.dumps({"technical_status":"unknown","delivery_authorized":False,"error":str(e)}))
        return 2
if __name__ == "__main__":
    sys.exit(main())
