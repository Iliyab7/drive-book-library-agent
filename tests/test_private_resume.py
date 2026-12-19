"""Disk-backed native continuity trial with a real, entirely synthetic PDF."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from pypdf import PdfReader, PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

ROOT = Path(__file__).resolve().parents[1]


def make_source(path):
    writer = PdfWriter()
    font = DictionaryObject({NameObject('/Type'): NameObject('/Font'),
                             NameObject('/Subtype'): NameObject('/Type1'),
                             NameObject('/BaseFont'): NameObject('/Helvetica')})
    for number in range(1, 319):
        page = writer.add_blank_page(width=595, height=842)
        page[NameObject('/Resources')] = DictionaryObject({
            NameObject('/Font'): DictionaryObject({NameObject('/F1'): font})})
        stream = DecodedStreamObject()
        stream.set_data(f'BT /F1 14 Tf 48 780 Td (Sample {number}: {number * 2} litres.) Tj ET'.encode())
        page[NameObject('/Contents')] = writer._add_object(stream)
    writer.write(path)


class PrivateResume(unittest.TestCase):
    def test_318_pages_in_fresh_processes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            pdf = root / 'source.pdf'
            sheet = root / 'catalog.json'
            make_source(pdf)
            sheet.write_text('[]')
            pages = [p.extract_text().strip() for p in PdfReader(pdf).pages]
            self.assertEqual(pages, [f'Sample {n}: {n * 2} litres.' for n in range(1, 319)])
            extracted = subprocess.run([shutil.which('pdftotext'), pdf, '-'], check=True,
                                       capture_output=True, text=True, timeout=30)
            self.assertEqual(extracted.stderr, '')
            self.assertEqual([page.strip() for page in extracted.stdout.split('\f')[:-1]], pages)
            (root / 'pages.json').write_text(json.dumps(pages))

            def fingerprint(path):
                return path.stat().st_mtime_ns, hashlib.sha256(path.read_bytes()).digest()

            originals = {p: fingerprint(p) for p in (pdf, sheet)}
            drafts = {}
            for start, end in [(1, 64), (65, 192), (193, 318), (319, 318)]:
                result = subprocess.run([shutil.which('node'), ROOT / 'tests/private_resume.mjs', str(end)],
                                        cwd=root, capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                summary = json.loads(result.stdout)
                self.assertEqual(summary['first'], start)
                self.assertEqual(summary['last'], end)
                for path, state in drafts.items():
                    self.assertEqual(fingerprint(path), state)
                drafts = {p: fingerprint(p) for p in root.glob('Drafts/**/*.json')}
                self.assertEqual(fingerprint(pdf), originals[pdf])
                if start <= 318:
                    self.assertEqual(fingerprint(sheet), originals[sheet])
                    self.assertFalse((root / 'delivery').exists())
                    self.assertFalse((root / 'merged.json').exists())
                    self.assertEqual(summary['status'], 'AUTO_PRODUCTION_OBSERVED')
                else:
                    self.assertEqual(summary['status'], 'delivered')
            self.assertEqual(len(drafts), 3)
            self.assertEqual(len({json.loads(p.read_bytes())['run_id'] for p in drafts}), 3)
            self.assertEqual(len(json.loads(sheet.read_bytes())), 1)
            self.assertEqual((root / 'delivery/original.pdf').read_bytes(), pdf.read_bytes())

    def test_owner_opt_in_and_same_schedule_in_both_languages(self):
        for language in ('FA', 'EN'):
            for prompt in ('INSTALL-AGENT-NATIVE', 'UPGRADE'):
                body = (ROOT / 'prompts' / f'{prompt}-{language}.md').read_text(encoding='utf-8')
                for term in ('private_drafts=true', 'false', 'MONITOR_ONLY', 'AUTO_CONTINUE',
                             'native/AUTOMATION.md'):
                    self.assertIn(term, body, prompt)
