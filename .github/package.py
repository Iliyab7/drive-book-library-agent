"""Maintainer-only check and reproducible public ZIP. Run at repository root."""
import csv
import hashlib
import json
from pathlib import Path
import re
import sys
import zipfile

paths = [Path(p) for p in (
    'README.md START.md WORKFLOW.md TRANSLATION.md QUALITY.md RECOVERY.md LICENSE '
    'templates/book.html templates/book.css templates/catalog.csv templates/progress.json '
    'SKILL.md TOOLS.md tools/qa.py tools/extract.py fonts/OFL.txt fonts/Vazirmatn-Regular.ttf fonts/Vazirmatn-Bold.ttf').split()]
assert all(p.is_file() and not p.is_symlink() and p.stat().st_size for p in paths)
for path in paths:
    if path.suffix == '.md':
        for link in re.findall(r'\]\(([^)]+)\)', path.read_text()):
            assert link.startswith('https://') or Path(link) in paths, link
    if path.suffix == '.ttf':
        assert path.read_bytes()[:4] == b'\0\1\0\0'
progress = json.loads(Path('templates/progress.json').read_text())
assert progress['next_page'] == 1 and not progress['pending_operations']
cols = next(csv.reader(Path('templates/catalog.csv').read_text().splitlines()))
assert len(cols) == len(set(cols)) and {'book_id','receipt_id','source_sha256'} <= set(cols)
quality = Path('QUALITY.md').read_text()
assert all(x in quality for x in ['original.pdf','original.md','translation.fa.md',
    'translation.fa.html','pending_review','pending_qa','delivery_pending','A4'])
out = Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)
archive = out / 'simple-library-agent-4.0.1.zip'
with zipfile.ZipFile(archive,'w') as bundle:
    for p in paths:
        bundle.writestr(zipfile.ZipInfo(p.as_posix()),p.read_bytes(),zipfile.ZIP_DEFLATED,9)
with zipfile.ZipFile(archive) as check:
    assert len(check.namelist()) == len(paths) < 20
    assert all(check.read(p.as_posix()) == p.read_bytes() for p in paths)
digest = hashlib.sha256(archive.read_bytes()).hexdigest()
(out / 'SHA256SUMS.txt').write_text(f'{digest}  {archive.name}\n')
print(len(paths), archive.stat().st_size, digest)
