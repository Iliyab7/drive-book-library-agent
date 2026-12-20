"""Generate replayable, private evidence for mapped Agent Native books. No visual verdict."""
import argparse
import json
from pathlib import Path
import subprocess

from pypdf import PdfReader
from delivery_proof import ReadingBody, file_hash, markdown_body, require, source_map


def batch(files, folder, exceptions=()):
    pdf = files['original.pdf']
    count = len(PdfReader(pdf).pages)
    hashes = {role: file_hash(path) for role, path in files.items()}
    mapping, covered = source_map(markdown_body(files['original.md']), pdf.name, count)
    for exc in exceptions:
        require(exc['page'] not in covered and exc['reason'] and exc['evidence'], 'unsupported exception')
        covered.add(exc['page'])
    require(count and covered == set(range(1, count + 1)), 'incomplete coverage')
    html = files['translation.fa.html']
    body = ReadingBody(main_only=True)
    body.feed(html.read_text(encoding='utf-8'))
    md = markdown_body(files['translation.fa.md'])
    require(body.md_hashes == [hashes['translation.fa.md']] and
            body.normalized_text() == md.normalized_text(), 'translation mismatch')
    for item in (body, md):
        refs, _ = source_map(item, pdf.name, count)
        require(list(refs.items()) == list(mapping.items()), 'wrong links')
    subprocess.run(['node', Path(__file__).with_name('check_reading.mjs'), html, folder], check=True)
    report = json.loads((folder / 'report.json').read_bytes())
    printed = folder / 'reading-test.pdf'
    require(not report['issues'] and not report['network_requests'] and report['engine'] and
            report['html_sha256'] == hashes['translation.fa.html'] and
            report['opened_pdf']['sha256'] == hashes['original.pdf'] and
            report['pdf_sha256'] == file_hash(printed), 'wrong browser evidence')
    pages = PdfReader(printed).pages
    require(len(pages), 'empty print')
    for page in pages:
        w, h = sorted([float(page.mediabox.width), float(page.mediabox.height)])
        require(abs(w - 595.28) < 2 and abs(h - 841.89) < 2, 'not A4')
    subprocess.run(['pdftoppm', '-png', '-r', '120', printed, folder / 'page'], check=True)
    images = sorted(folder.glob('page-*.png'), key=lambda p: int(p.stem.split('-')[-1]))
    require(len(images) == len(pages), 'missing print render')
    browser = dict(pages=len(pages), html=hashes['translation.fa.html'], print=file_hash(printed))
    for view in report['views']:
        name = view['name']
        require(name in ('desktop','mobile') and
                file_hash(folder / (name+'.png')) == view['screenshot_sha256'], 'view mismatch')
        browser[name] = view['screenshot_sha256']
    require('desktop' in browser and 'mobile' in browser and
            all(file_hash(p) == hashes[k] for k, p in files.items()), 'changed during QA')
    result = dict(hashes=hashes, browser=browser, mapping=mapping, exceptions=exceptions,
                  visual_review='pending', renders={p.name: file_hash(p) for p in images})
    out = folder / 'batch.json'
    out.write_text(json.dumps(result, ensure_ascii=False), encoding='utf-8')
    return json.loads(out.read_bytes())


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('outputs', type=Path)
    parser.add_argument('new_proof', type=Path)
    args = parser.parse_args()
    files = {}
    for role in ('original.md','original.pdf','translation.fa.md','translation.fa.html'):
        files[role], = args.outputs.glob('*'+role)
    batch(files, args.new_proof)
