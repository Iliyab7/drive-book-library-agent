"""Exercise content-addressed, post-download delivery gates on local synthetic bytes."""

from copy import deepcopy
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from book_pipeline import build_book
from delivery_proof import file_hash, verify_files
from cycle_fixture_qa import run as fixture_qa


class DeliveryProofTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def build(self, kind):
        fixture = ROOT / "tests" / "fixtures" / "v2"
        spec = json.loads((fixture / f"{kind}.json").read_text(encoding="utf-8"))
        record = build_book(spec, fixture / f"{kind}.pdf", self.root / "out", self.root / "private")
        record["current_artifact_revision"] = "r1"
        files = {
            role: self.root / "out" / name for role, name in record["output_filenames"].items()
        }
        report = dict(
            verdict="pass",
            worker_ref="independent-fixture-review",
            scope="Synthetic blocks",
            evidence="compared source fixture",
            book_version_id=record["book_version_id"],
            revision="r1",
            hashes={role: file_hash(file) for role, file in files.items()},
        )
        return record, files, report

    def check(self, record, files, review, qa):
        return verify_files(
            review["hashes"]["original.pdf"],
            record["book_version_id"],
            record,
            files,
            review,
            qa,
            self.root / "proof",
        )

    def test_persian_source_and_distinct_version_bound_roles(self):
        record, files, review = self.build("persian")
        qa = fixture_qa("qa", dict(review, outputs=files), self.root / "proof")
        self.assertEqual(self.check(record, files, review, qa)["pdf_pages"], 1)
        for changes in (
            dict(worker_ref=review["worker_ref"]),
            dict(revision="other"),
            dict(book_version_id="other"),
            dict(hashes={}),
            dict(verdict="hold"),
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.check(record, files, review, dict(qa, **changes))

    def test_hash_consistent_broken_source_link_fails(self):
        record, files, review = self.build("persian")
        path = files["original.md"]
        path.write_text(
            path.read_text(encoding="utf-8").replace(".pdf#page=1", ".pdf#page=4"),
            encoding="utf-8",
            newline="\n",
        )
        record["hashes"][path.name] = review["hashes"]["original.md"] = file_hash(path)
        with self.assertRaisesRegex(ValueError, "source link"):
            self.check(record, files, review, dict(review, worker_ref="qa"))

    def test_missing_html_requires_repair_despite_complete_reports(self):
        record, files, review = self.build("nonfa")
        files["translation.fa.html"].unlink()
        with self.assertRaisesRegex(ValueError, "missing"):
            self.check(record, files, review, dict(review, worker_ref="qa"))

    def test_changed_html_body_with_correct_meta_and_updated_hashes_fails(self):
        record, files, review = self.build("nonfa")
        path = files["translation.fa.html"]
        html = path.read_text(encoding="utf-8").replace("<main>", "<main>Unexpected new paragraph.")
        path.write_text(html, encoding="utf-8", newline="\n")
        record["hashes"][path.name] = review["hashes"]["translation.fa.html"] = file_hash(path)
        with self.assertRaisesRegex(ValueError, "HTML body"):
            self.check(record, files, review, dict(review, worker_ref="qa"))

    def test_known_pages_still_require_mapping(self):
        record, files, review = self.build("nonfa")
        path = files["original.md"]
        md = (
            path.read_text(encoding="utf-8")
            .replace("PDF 2, 3]", "PDF 2]")
            .replace("PDF 3]", "PDF 2]")
            .replace(".pdf#page=3)", ".pdf#page=2)")
        )
        path.write_text(md, encoding="utf-8", newline="\n")
        record["hashes"][path.name] = review["hashes"]["original.md"] = file_hash(path)
        with self.assertRaisesRegex(ValueError, "source coverage"):
            self.check(record, files, review, dict(review, worker_ref="qa"))

    @unittest.skipUnless(
        os.environ.get("PLAYWRIGHT_MODULE")
        or (ROOT / "runtime/browser/node_modules/playwright").exists(),
        "requires configured Playwright Chromium for the browser acceptance case",
    )
    def test_actual_browser_print_and_stale_or_partial_reading_proof(self):
        record, files, review = self.build("nonfa")
        qa = fixture_qa("qa", dict(review, outputs=files), self.root / "proof")
        self.assertEqual(self.check(record, files, review, qa)["print_pages"], 2)
        for key, value in [("report_sha256", "bad"), ("viewed_print_ranges", [[1, 1]])]:
            changed = deepcopy(qa)
            changed["reading_print"][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.check(record, files, review, changed)
        (self.root / "proof/mobile.png").write_bytes((self.root / "proof/desktop.png").read_bytes())
        with self.assertRaisesRegex(ValueError, "screenshot"):
            self.check(record, files, review, qa)

    @unittest.skipUnless(os.environ.get("PLAYWRIGHT_MODULE") or
                         (ROOT / "runtime/browser/node_modules/playwright").exists(), "browser required")
    def test_native_batch_reopens_every_render_without_self_certifying(self):
        from reading_batch import batch
        record, files, review = self.build("nonfa")
        result = batch(files, self.root / "batch")
        self.assertEqual(result["browser"]["pages"], 2)
        self.assertEqual(result["hashes"], review["hashes"])
        self.assertEqual(len(result["renders"]), 2)
        self.assertEqual(result["visual_review"], "pending")
