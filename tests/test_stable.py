import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
from stable_release import API, REPO, poll, sha, verify


class StableTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.cache = Path(temp.name)
        commit = 'a' * 40
        manifest = json.dumps(dict(version='3.2.0', files={'README.md': sha(b'test')})).encode()
        pin = json.dumps(dict(commit=commit, manifest=sha(manifest), version='3.2.0')).encode()
        buf = io.BytesIO()
        with ZipFile(buf, 'w') as bundle:
            bundle.writestr('MANIFEST.json', manifest)
            bundle.writestr('README.md', b'test')
        assets = {'drive-book-library-agent-3.2.0.zip': buf.getvalue(), 'MANIFEST.json': manifest,
                  'pin-3.2.0.json': pin}
        assets['SHA256SUMS-3.2.0.txt'] = ''.join(sha(b)+'  '+n+'\n' for n,b in assets.items()).encode()
        self.latest = API+'/releases/latest'
        self.ref = API+'/git/ref/tags/v3.2.0'
        self.raw = f'https://raw.githubusercontent.com/{REPO}/{commit}/MANIFEST.json'
        self.responses = {self.raw: manifest, self.ref: json.dumps(
            {'object': {'type': 'commit', 'sha': commit}}).encode()}
        release = dict(draft=False, prerelease=False, published_at='2026-01-02T00:00Z',
                       tag_name='v3.2.0', assets=[])
        for name, data in assets.items():
            url = f'https://github.com/{REPO}/releases/download/v3.2.0/{name}'
            release['assets'].append(dict(name=name, digest='sha256:'+sha(data),
                                          state='uploaded', browser_download_url=url))
            self.responses[url] = data
        self.responses[self.latest] = json.dumps(release).encode()

    def test_daily_notification_and_unchanged(self):
        def read(active='3.1.0', notice=None):
            return poll(self.cache, active, notice, self.responses.__getitem__, lambda: 10)
        self.assertEqual(read()['action'], 'stage')
        self.assertEqual(read()['reason'], 'cached attempt')
        self.assertIn('pin', read(notice='v3.2.0'))
        self.assertEqual(read(notice='v3.2.0')['action'], 'keep')
        self.assertEqual(poll(self.cache, '3.2.0', fetch=self.responses.__getitem__,
                              now=lambda: 86411)['action'], 'keep')

    def test_failure_retains_pin_and_throttles(self):
        def offline(_):
            raise OSError()
        self.assertEqual(poll(self.cache,'3.0.0',fetch=offline)['action'], 'keep')
        self.assertEqual(poll(self.cache,'3.0.0',fetch=offline)['reason'], 'cached attempt')

    def test_wrong_tag_commit_manifest_digest_or_unstable(self):
        for url in self.responses:
            if url != self.latest:
                data = self.responses[url]
                bad = data.replace(b'a'*40,b'b'*40) if url == self.ref else data+b'x'
                with self.subTest(url=url), self.assertRaises(ValueError):
                    verify(self.cache, {**self.responses, url:bad}.__getitem__)
        for patch in [{'draft':True},{'prerelease':True},{'tag_name':'main'},{'assets':[]}]:
            data = json.dumps({**json.loads(self.responses[self.latest]), **patch}).encode()
            with self.assertRaises(ValueError):
                verify(self.cache, {**self.responses, self.latest:data}.__getitem__)
