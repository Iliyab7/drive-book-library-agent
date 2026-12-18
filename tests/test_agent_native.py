"""Developer-only bridge between the advanced and optional native checks."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import instruction_memory as memory
from book_pipeline import output_roles, OUTPUT_CONTRACT
from library_state import migrate_config


class NativeAcceptance(unittest.TestCase):
    def node(self, *args):
        # No discovery of Python, Google credentials, CLI or system browsers.
        result = subprocess.run([shutil.which('node'), *args], cwd=ROOT, env={'PATH': ''},
                                capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def test_native_suite_isolated(self):
        self.node('--test', 'tests/agent_native.test.mjs')

    def test_shared_contract_all_policies(self):
        result = self.node('--input-type=module', '-e', '''
            import {roles} from './native/checks.mjs';
            import {readFileSync} from 'node:fs';
            const c=JSON.parse(readFileSync('standards/output.json'));
            console.log(JSON.stringify(c.policies.map(p=>roles(c,p))));
        ''')
        expected = [output_roles(p) for p in OUTPUT_CONTRACT['policies']]
        self.assertEqual(json.loads(result), expected)
        self.assertEqual(list(map(len, expected)), [2, 4, 4])

    def test_pilot_independent_evidence(self):
        review, qa = (json.loads((ROOT / f'evidence/native-pilot/{role}.json').read_text())
                      for role in ('review', 'qa'))
        self.assertNotEqual(review['worker_ref'], qa['worker_ref'])
        self.assertEqual(review['hashes'], qa['hashes'])
        self.assertEqual(set(review['hashes']), set(output_roles('translate_to_fa')))
        for report in (review, qa):
            self.assertEqual(report['verdict'], 'pass')
            self.assertTrue(report['evidence'])

    def test_legacy_snapshot_and_identity(self):
        cfg = {'package_version': '2.5.0', 'inbox_url': 'a', 'processing_url': 'b', 'output_url': 'c',
               'locations': {k: {'reference': k} for k in ('files','catalog','shared_memory','checkpoints')},
               'runtime': {'coordinator':'codex_scheduled_worker'}, 'coordination': {}, 'schedule': {},
               'history': [{'book_version_id':'old','catalog_number':'001'}]}
        with patch.object(memory,'SOURCES',memory.LEGACY_SOURCES), patch.object(memory,'PACKAGE_VERSION','2.5.0'):
            packet = memory.prepare_instructions('old','legacy',cfg)
        pointer = dict(packet['pointer'], activation_status='active')
        texts = memory.load_active_instructions(pointer,packet['manifest'],packet['rows'],pointer,packet['config'])
        self.assertEqual(set(texts),set(memory.LEGACY_SOURCES))
        migrated = migrate_config(cfg)
        for key in ('history','locations','processing_url'):
            self.assertEqual(cfg[key],migrated[key])
        self.assertEqual(migrated['previous_package_version'],'2.5.0')
