"""Portable controls, offline compatibility, and the boundaries of the local pilot."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import instruction_memory as memory
from run_library import active, METHOD


class ContinuityTests(unittest.TestCase):
    def test_isolated_native_controls(self):
        result = subprocess.run([shutil.which('node'), '--test', 'tests/continuity.test.mjs'],
                                cwd=ROOT, env={'PATH': ''}, capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_selectable_pdf_extraction_without_runtime_on_path(self):
        # Python is the developer harness, only Poppler is invoked in the child.
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            out = path / 'section'
            child = {'PATH': temp}
            for program in ('node', 'python', 'python3', 'tesseract', 'codex', 'chromium'):
                self.assertIsNone(shutil.which(program, path=temp))
            subprocess.run([shutil.which('pdftotext'), '-layout', '-f', '1', '-l', '2',
                            ROOT / 'tests/fixtures/v2/nonfa.pdf', out],
                           check=True, env=child, cwd=temp, timeout=20)
            first, second, *_ = out.read_text().split('\f')
            self.assertIn('sentence continues', first)
            self.assertIn('across the page boundary', second)

    def test_30_active_method_remains_usable_without_rebinding(self):
        binding = dict(controller='fixed', root_id='root', spreadsheet_id='sheet',
                       folders=dict(inbox='in', processing='work', output='out'))
        cfg = {'package_version':'3.0.0', 'inbox_url':'in', 'processing_url':'work', 'output_url':'out',
               'locations':{k:{'reference':'sheet'} for k in ('files','catalog','shared_memory','checkpoints')},
               'runtime':{}, 'coordination':{}, 'schedule':{'id':'existing'}, 'cycle_binding':binding}
        with patch.object(memory,'PACKAGE_VERSION','3.0.0'):
            packet=memory.prepare_instructions('previous','rev',cfg)
        pointer=dict(packet['pointer'], activation_status='active')
        manifest=packet['manifest']
        rows={'active_method':pointer,'rev:manifest':{'record_content_json':json.dumps(manifest)},
              manifest['config_record_id']:dict(packet['config'],record_content_json=json.dumps(cfg))}

        class Destination:
            def get(self, tab, key):
                assert tab == METHOD
                return rows[key]

        self.assertEqual(active(Destination(),binding),cfg)
        self.assertEqual(len(memory.load_active_instructions(pointer,manifest,packet['rows'],
                                                              pointer,packet['config'])),16)
        with self.assertRaises(ValueError):
            active(Destination(),dict(binding,root_id='other'))

    def test_pilot_reject_correct_and_recheck(self):
        result=json.loads((ROOT/'evidence/continuity-pilot.json').read_text())
        old, review, qa, browser = (result[k] for k in ('initial_review','review','qa','browser'))
        self.assertEqual(old['verdict'],'fail')
        self.assertFalse(old['checks']['numbers'])
        self.assertTrue(review['checks']['numbers'])
        self.assertGreater(review['revision'],old['revision'])
        self.assertEqual(review['revision'],qa['revision'])
        self.assertNotEqual(review['worker_ref'],qa['worker_ref'])
        self.assertEqual(review['hashes'],qa['hashes'])
        for suffix in ('md','html'):
            role='translation.fa.'+suffix
            self.assertNotEqual(review['hashes'][role],old['hashes'][role])
        for role in ('original.md','original.pdf'):
            self.assertEqual(old['hashes'][role],review['hashes'][role])
        self.assertEqual(browser['html_sha256'],qa['hashes']['translation.fa.html'])
        self.assertEqual(browser['opened_pdf']['sha256'],qa['hashes']['original.pdf'])
        self.assertEqual(browser['issues'],[])
        self.assertEqual(browser['network_requests'],[])
        self.assertEqual(result['recorded_receipts'],1)
        self.assertEqual(result['resume_page'],result['interrupted_after']+1)
        self.assertGreater(result['next_pdf_extracted_bytes'],0)

    def test_same_revision_passed_both_verifiers(self):
        proof=json.loads((ROOT/'evidence/continuity-pilot.json').read_text())['cross_engine']
        self.assertEqual(proof['native'],'delivery_pending')
        self.assertEqual(proof['advanced']['print_pages'],2)
        for role in ('review','qa'):
            self.assertEqual(proof[role]['verdict'],'pass')
            self.assertEqual(proof[role]['hashes'],proof['advanced']['hashes'])
            self.assertEqual(proof[role]['revision'],proof['advanced']['revision'])
        self.assertEqual(proof['browser']['html_sha256'],proof['advanced']['hashes']['translation.fa.html'])

    def test_unchanged_output_contract(self):
        contract=(ROOT/'standards/output.json').read_bytes()
        self.assertEqual(hashlib.sha256(contract).hexdigest(),
                         '3b2aa410509cc6d52d3b49468d4b524390cf376d6131c9cc8662192123217cae')
