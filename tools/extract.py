"""Extract a LOCAL PDF with PyMuPDF4LLM into private Markdown/page evidence.
An extraction draft always needs comparison with the source. No translation or delivery.
"""
import argparse
import hashlib
import json
from pathlib import Path

def extract(source, output):
    import pymupdf4llm
    source, output = source.resolve(), output.resolve()
    if output.exists() and any(output.iterdir()):
        raise ValueError("Use a new empty directory, preserving earlier drafts")
    original_hash = hashlib.sha256(source.read_bytes()).hexdigest()
    chunks = pymupdf4llm.to_markdown(str(source), embed_images=True, page_chunks=True)
    records, texts = [], []
    for i, chunk in enumerate(chunks, 1):
        m = chunk["metadata"]
        if m["page_number"] != i or m["page_count"] != len(chunks):
            raise ValueError("Missing or reordered physical pages")
        text = chunk["text"]
        records.append({"page":i,"characters":len(text),"sha256":hashlib.sha256(text.encode()).hexdigest()})
        texts.append("<!-- PDF PAGE %d -->\n%s" % (i, text))
    if not chunks or hashlib.sha256(source.read_bytes()).hexdigest() != original_hash:
        raise ValueError("Source changed or extraction empty")
    output.mkdir(parents=True, exist_ok=True)
    md = output / "source.md"
    md.write_text("\n\n".join(texts) + "\n", encoding="utf-8")
    report = {"source_sha256":original_hash,"source_name":source.name,"pages":records,
              "markdown_sha256":hashlib.sha256(md.read_bytes()).hexdigest(),
              "coverage_review":"pending","visual_review":"pending","delivery_authorized":False}
    (output / "pages.json").write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n")
    return report

if __name__ == "__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("pdf",type=Path)
    p.add_argument("private_output",type=Path)
    a=p.parse_args()
    try:
        r=extract(a.pdf,a.private_output)
        print(json.dumps({"pages":len(r["pages"]),"coverage_review":"pending","delivery_authorized":False}))
    except Exception as e:
        print(json.dumps({"status":"unknown","error":str(e),"delivery_authorized":False}))
        raise SystemExit(2)
