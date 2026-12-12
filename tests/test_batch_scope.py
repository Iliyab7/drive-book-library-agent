import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from batch_scope import BATCH, METHOD, fingerprint, read_scope
from cycle_destination import ACTIVE, DELIVERED, STATE, LocalDestination, GoogleDestination
from cycle_migration import ARCHIVE, visible_cursor
from dot_routing import plan_routes
from library_cycle import Cycle
from run_library import exact_batch


class CohortTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dest = LocalDestination(Path(tmp.name) / "drive")
        self.cycle = Cycle(Path(tmp.name) / "state", self.dest, None, "coord")
        self.job = dict(id="v1", source="s1", sha="a"*64, owner="coord", stage="blocked",
                        sequence=1, legacy_queue_number="1", next_page=1)
        self.dest.upsert(ARCHIVE, {"شمارهٔ صف":"1", "شناسهٔ PDF اصلی":"s1"})
        self.dest.upsert(METHOD, dict(record_id=BATCH, activation_status="active",
            record_content_json=json.dumps(dict(expected_count=1,
            identity_sha256=fingerprint([(1, "s1", "v1", "a"*64)])))))
        self.save(self.job)

    def save(self, j):
        self.dest.upsert(STATE, dict(book_version_id=j["id"], input_file_id=j["source"],
                                   stage=j["stage"], record_json=json.dumps(j)))

    def test_pinned_scope_does_not_add_inbox_or_other_sources(self):
        self.save(dict(self.job, id="pilot", source="s2", sha="b"*64, stage="queued"))
        (self.dest.path("inbox") / "new~new.pdf").write_bytes(b"fixture")
        self.cycle.turn(budget=0)
        self.assertEqual(self.cycle.allowed, {"s1"})
        self.assertEqual(len(list(self.dest.rows(STATE))), 2)
        self.assertEqual(read_scope(self.dest, {"outside"})[1], set())
        with self.assertRaises(ValueError):
            exact_batch(self.cycle, ["pilot"])
        self.assertFalse(exact_batch(self.cycle, ["v1"])["complete"])

    def test_edited_or_divergent_source_is_not_queued(self):
        self.save(dict(self.job, sha="b"*64))
        with self.assertRaisesRegex(ValueError, "identity"):
            read_scope(self.dest, None)
        self.dest.upsert(STATE, {"book_version_id":"v1", "stage":"delivered"})
        with self.assertRaisesRegex(ValueError, "stage"):
            self.cycle.turn(budget=0)

    def test_derived_views_are_immutable(self):
        for tab in (ACTIVE, DELIVERED):
            for dest in (self.dest, GoogleDestination.__new__(GoogleDestination)):
                with self.assertRaisesRegex(ValueError, "read-only"):
                    dest.upsert(tab, {"book_version_id": "v1"})

    def test_no_default_page_for_legacy_recovery(self):
        self.assertEqual(visible_cursor(self.job), "")
        job = dict(self.job, stage="recover_catalog", recovery_reference="sample",
                   recovery_audit_only=True)
        a = plan_routes([job], "coord")["actions"][0]
        self.assertIsNone(a["next_page"])
        self.assertTrue(a["audit_only"])
        self.assertEqual(a["recovery_reference"], "sample")
        self.assertEqual(visible_cursor(dict(job, verified_resume_page=31)), 31)
        self.assertEqual(visible_cursor(dict(job, stage="produce")), 1)

    def test_archiving_restores_regular_discovery(self):
        self.dest.upsert(METHOD, dict(record_id=BATCH, activation_status="archived"))
        self.assertIsNone(read_scope(self.dest, None)[2])

    def test_audit_cannot_publish_or_trigger_another_translation(self):
        j = dict(self.job, stage="recover_catalog", recovery_audit_only=True)
        self.save(j)
        self.cycle.turn(budget=1)
        self.assertEqual(self.dest.get(STATE, "v1")["stage"], "recover_catalog")
        self.assertFalse(list(self.dest.members("output")))

    def test_relinked_outputs_take_priority_within_recovery(self):
        first = dict(self.job, stage="recover_catalog", recovery_priority=1, id="z")
        last = dict(first, id="a", recovery_priority=2, source="other")
        self.assertEqual(plan_routes([last, first], "coord")["actions"][0]["id"], "z")
