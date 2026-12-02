import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from cycle_acceptance import ROOT, FixtureWorker, seed
from cycle_destination import ACTIVE, CATALOG, DELIVERED, EVENTS, LocalDestination, STATE
from cycle_migration import prepare, view_requests
from cycle_store import Busy, Journal, coordinator_lock, digest
from library_cycle import Cycle, Unavailable
from run_library import exact_batch


class CycleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.dest = LocalDestination(self.base / "drive")
        self.worker = FixtureWorker(self.base)
        self.cycle = Cycle(self.base / "state", self.dest, self.worker, "test-host")

    def tearDown(self):
        # Read receipts before TemporaryDirectory cleanup; the optional recorder emits only passing cases.
        self.receipt = {"case": self._testMethodName, "books": []}
        for j in sorted(self.rows(), key=lambda x: x["id"]):
            self.receipt["books"].append(
                dict(
                    version=j["id"],
                    source=j["source"],
                    stage=j["stage"],
                    next_page=j.get("next_page"),
                    checkpoint_sha=(j.get("checkpoint") or {}).get("sha"),
                    roles=sorted(j.get("files", {})),
                    evidence=j.get("revision") or j.get("reason"),
                    events=[
                        r["event_type"]
                        for r in sorted(self.dest.rows(EVENTS), key=lambda r: r["occurred_at"])
                        if r["book_version_id"] == j["id"]
                    ],
                )
            )
        if (self.base / "calls.jsonl").exists():
            self.receipt["executed"] = [
                [r["book_version_id"], r["role"], r["next_page"]] for r in self.calls()
            ]
        self.receipt.update(getattr(self, "observed", {}))

    def calls(self):
        return [json.loads(s) for s in (self.base / "calls.jsonl").read_text().splitlines()]

    def rows(self):
        return [json.loads(r["record_json"]) for r in self.dest.rows(STATE)]

    def single(self, kind="persian"):
        pdf = ROOT / "tests/fixtures/v2" / (kind + ".pdf")
        self.dest.put("source", "inbox", "fixture.pdf", pdf)
        return "v-" + digest(pdf)[:16]

    def test_autonomous_three_books_process_death_fresh_wake_and_no_duplicates(self):
        args = [sys.executable, str(ROOT / "tests/cycle_acceptance.py"), str(self.base)]
        import time

        with subprocess.Popen(args + ["interrupt"]) as live:
            try:
                for _ in range(300):
                    if (self.base / "initial-wake").exists() or live.poll() is not None:
                        break
                    time.sleep(0.1)
                self.assertTrue((self.base / "initial-wake").exists())
                # Present all three as one batch between otherwise autonomous host wakes.
                for _ in range(300):
                    try:
                        with coordinator_lock(self.cycle.base):
                            keys = seed(self.dest)
                        break
                    except Busy:
                        time.sleep(0.02)
                else:
                    self.fail("could not insert the synthetic batch between wakes")
                self.assertEqual(live.wait(timeout=180), 73)
            finally:
                if live.poll() is None:
                    live.kill()
        job = next(j for j in self.rows() if j["stage"] == "produce")
        self.assertGreater(job["next_page"], 1)
        self.assertEqual(job["checkpoint"]["next_page"], job["next_page"])
        self.assertEqual(len(list(self.dest.rows(CATALOG))), 1)
        subprocess.run(args, check=True)
        self.assertTrue(exact_batch(self.cycle, keys)["complete"])
        self.assertFalse(exact_batch(self.cycle, keys + ["absent"])["complete"])
        before = self.calls()
        prod = [(r["book_version_id"], r["next_page"]) for r in before if r["role"] == "produce"]
        self.assertEqual(len(prod), len(set(prod)))
        self.assertEqual(len(prod), 7)
        self.assertEqual(
            sorted(len(list(self.dest.members(j["folder"]))) for j in self.rows()), [2, 4, 4]
        )
        self.assertEqual(self.cycle.turn()["steps"], 0)
        self.assertEqual(before, self.calls())

    def test_exit_after_remote_checkpoint_upload_uses_uploaded_result(self):
        key = self.single()
        original = self.dest.put

        class Crash(Exception):
            pass

        def crash(k, parent, name, path):
            original(k, parent, name, path)
            if name.endswith(".zip"):
                raise Crash()

        self.dest.put = crash
        with self.assertRaises(Crash):
            self.cycle.turn()
        self.dest.put = original
        fresh = Cycle(self.base / "recovered", self.dest, self.worker, "test-host")
        self.assertEqual(fresh.turn()["delivered"], [key])
        self.assertEqual(sum(r["role"] == "produce" for r in self.calls()), 1)

    def test_cut_after_destination_registration_and_before_queue_close(self):
        key = self.single()

        class Crash(Exception):
            pass

        original = self.dest.upsert

        def crash(tab, row):
            original(tab, row)
            if tab == CATALOG:
                raise Crash()

        self.dest.upsert = crash
        with self.assertRaises(Crash):
            self.cycle.turn()
        before = self.calls()
        self.assertIsNotNone(self.dest.get(CATALOG, key))
        self.assertEqual(self.rows()[0]["stage"], "register")
        self.dest.upsert = original
        self.assertEqual(self.cycle.turn()["delivered"], [key])
        self.assertEqual(before, self.calls())
        self.assertEqual(len(list(self.dest.rows(CATALOG))), 1)

    def test_ownership_overlap_blocked_neighbor_and_quota_recovery(self):
        keys = seed(self.dest)
        with coordinator_lock(self.cycle.base), self.assertRaises(Busy):
            self.cycle.turn()
        self.cycle.turn(budget=1)
        j = Journal(self.cycle.base / "queue.sqlite")
        foreign = j.get(keys[0])
        foreign["external_owner"] = "unresolved external task"
        j.save(foreign, "foreign_worker_seen")
        j.db.close()
        original = self.worker.run

        def quota(role, ctx, folder):
            if ctx["book_version_id"] == keys[1]:
                raise Unavailable("synthetic tool quota")
            return original(role, ctx, folder)

        self.worker.run = quota
        self.assertEqual(self.cycle.turn()["delivered"], [keys[2]])
        self.assertEqual(next(x for x in self.rows() if x["id"] == keys[0])["stage"], "blocked")
        count = len(self.calls())
        paused = self.cycle.turn()
        self.assertEqual(paused["text_checkpoints"], 0)
        self.assertEqual(count, len(self.calls()))
        self.worker.run = original
        self.assertEqual(self.cycle.turn()["delivered"], [keys[1]])

    def test_duplicate_queue_pagination_and_priority_500(self):
        q = Journal(self.base / "bulk.sqlite")
        self.addCleanup(q.db.close)
        for i in range(500):
            key = f"synthetic-{i:03}"
            q.save(
                dict(id=key, source=key, sha=key, stage="produce" if i in (315, 483) else "queued"),
                "seed",
            )
        ids = list(q.candidates(size=17))
        self.assertEqual(ids[:2], ["synthetic-315", "synthetic-483"])
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(len(ids), 500)
        self.observed = dict(
            count=len(ids), page_size=17, first_resumed=ids[:2], translated_books=0
        )
        with self.assertRaises(sqlite3.IntegrityError):
            q.restore(dict(q.get(ids[0]), id="conflicting"))
        self.assertIsNotNone(q.get(ids[0]))

    def test_missing_html_holds_one_version(self):
        key = self.single("nonfa")

        def stop(j):
            if j["stage"] == "register":
                p = self.dest.path(j["files"]["translation.fa.html"])
                p.rename(self.base / "missing-html")

        self.cycle.turn(after_step=stop)
        self.assertEqual(self.rows()[0]["stage"], "blocked")
        self.assertIsNone(self.dest.get(CATALOG, key))

    def test_only_missing_catalog_link_reuses_existing_files_and_role_reports(self):
        key = self.single("nonfa")
        self.assertEqual(self.cycle.turn()["delivered"], [key])
        before = self.calls()
        j = self.rows()[0]
        self.dest.upsert(CATALOG, dict(book_version_id=key, translation_html_url=""))
        q = Journal(self.cycle.base / "queue.sqlite")
        old = dict(
            id=key,
            source=j["source"],
            sha=j["sha"],
            owner="test-host",
            stage="recover_catalog",
            next_page=1,
            run_id="cycle-" + key,
            legacy_run_id="cycle-" + key,
            legacy={"folder": j["folder"], "revision": j["revision"]},
        )
        q.save(old, "synthetic_legacy_recovery")
        q.db.close()
        self.assertEqual(self.cycle.turn()["delivered"], [key])
        self.assertEqual(before, self.calls())
        self.assertEqual(
            self.dest.get(CATALOG, key)["translation_html_url"],
            self.dest.url(j["files"]["translation.fa.html"]),
        )
        self.assertTrue(exact_batch(self.cycle, [key])["complete"])

    def test_unknown_local_worker_waits_until_proven_host_reboot(self):
        key = self.single()
        original = self.worker.run
        self.worker.boot = ["bound-machine", "original-boot"]

        class LostHost(BaseException):
            pass

        def die(role, context, folder):
            (folder.parent / "result.json").touch()
            raise LostHost()

        self.worker.run = die
        with self.assertRaises(LostHost):
            self.cycle.turn()
        self.worker.run = original
        self.assertEqual(self.cycle.turn(budget=1)["text_checkpoints"], 0)
        self.worker.boot = ["different-machine", "new"]
        self.assertEqual(self.cycle.turn()["delivered"], [])
        self.worker.boot = ["bound-machine", "next-boot"]
        self.assertEqual(self.cycle.turn()["delivered"], [key])

    def test_one_host_probe_per_wake_and_no_false_text(self):
        from library_cycle import HostUnavailable

        seed(self.dest)
        calls = []

        def unavailable(role, ctx, folder):
            calls.append(ctx["book_version_id"])
            raise HostUnavailable("synthetic sandbox unavailable")

        self.worker.run = unavailable
        result = self.cycle.turn()
        self.assertEqual(len(calls), 1)
        self.assertEqual(result["host_limitation"], "synthetic sandbox unavailable")
        self.assertEqual(result["text_checkpoints"], 0)
        self.assertEqual(result["delivered"], [])
        self.assertTrue(all(j["next_page"] == 1 for j in self.rows()))

    def test_processing_orphan_and_healthy_inbox(self):
        root = ROOT / "tests/fixtures/v2"
        self.dest.folder("orphan-folder", "processing", "prior")
        self.dest.put("orphan", "orphan-folder", "prior.pdf", root / "nonfa.pdf")
        healthy = self.single()
        self.assertEqual(self.cycle.turn()["delivered"], [healthy])
        orphan = next(j for j in self.rows() if j["source"] == "orphan")
        self.assertEqual((orphan["stage"], orphan["external_owner"]), ("blocked", "unknown"))
        self.assertFalse(any(c["book_version_id"] == orphan["id"] for c in self.calls()))

    def test_repairable_review_finding_does_not_restart_production(self):
        self.single()
        import zipfile

        original = self.worker.run

        def fix(role, ctx, folder):
            if role == "produce":
                result = original(role, ctx, folder)
                model = json.loads((folder / "spec.json").read_text(encoding="utf-8"))
                model["reconstruction"]["blocks"][0]["level"] = 3
                (folder / "spec.json").write_text(json.dumps(model), encoding="utf-8")
                return result
            if role == "review" and not hasattr(self, "held"):
                self.held = True
                return dict(
                    book_version_id=ctx["book_version_id"],
                    revision=ctx["revision"],
                    hashes=ctx["hashes"],
                    worker_ref=ctx["worker_reference"],
                    scope="fixture",
                    verdict="hold",
                    evidence="missing heading level",
                )
            if role == "fix":
                with zipfile.ZipFile(ctx["previous"]) as z:
                    model = json.loads(z.read("spec.json"))
                    (folder / "progress.json").write_bytes(z.read("progress.json"))
                model["reconstruction"]["blocks"][0]["level"] = 2
                (folder / "spec.json").write_text(json.dumps(model), encoding="utf-8")
                return {"next_page": ctx["pages"] + 1}
            return original(role, ctx, folder)

        self.worker.run = fix
        self.assertEqual(len(self.cycle.turn()["delivered"]), 1)
        self.assertEqual(sum(r["role"] == "produce" for r in self.calls()), 1)

    def test_empty_checkpoint_cannot_advance_page(self):
        self.single()

        def hollow(role, ctx, folder):
            (folder / "progress.json").write_text(
                json.dumps(
                    dict(
                        book_version_id=ctx["book_version_id"],
                        source_sha256=ctx["source_sha256"],
                        next_page=2,
                        raw_blocks=[],
                    )
                )
            )
            return {"next_page": 2}

        self.worker.run = hollow
        result = self.cycle.turn()
        self.assertEqual(result["text_checkpoints"], 0)
        self.assertEqual((self.rows()[0]["stage"], self.rows()[0]["next_page"]), ("blocked", 1))

    def test_queue_migration_groups_by_identity_preserves_history_and_proposes_rollback(self):
        row = {"input_file_id": "file", "وضعیت": "نیمه‌تمام"}
        runs = [
            dict(
                input_file_id="file",
                input_sha256="hash",
                book_version_id="old-version",
                checkpoint_url="checkpoint",
            )
        ]
        plan = prepare([row, row], runs, [], {"file": {"sha256Checksum": "hash"}}, "host")
        self.assertEqual(len(plan["duplicates"]), 1)
        self.observed = dict(
            legacy_rows=plan["legacy_rows"], duplicates=plan["duplicates"], archive=plan["archive"]
        )
        job = plan["jobs"][0]
        self.assertEqual((job["id"], job["legacy"]["checkpoint"]), ("old-version", "checkpoint"))
        self.assertEqual(job["stage"], "blocked")
        changes = view_requests({ACTIVE: 47, CATALOG: 5}, plan)
        self.assertEqual(
            changes["rollback"][-1]["updateSheetProperties"]["properties"],
            {"sheetId": 47, "title": ACTIVE},
        )
        self.assertNotIn("deleteSheet", json.dumps(changes))
        self.assertIn(DELIVERED, json.dumps(changes, ensure_ascii=False))
