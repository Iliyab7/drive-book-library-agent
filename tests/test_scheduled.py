import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, MagicMock
from zipfile import ZipFile

from cycle_acceptance import ROOT, FixtureWorker
from cycle_destination import LocalDestination, CATALOG, STATE, ACTIVE, PARTIAL
from cycle_migration import view_formula
from cycle_store import Busy, coordinator_lock, digest, Journal
from library_cycle import Cycle
from codex_install import layout, read, probe, activate
from codex_scheduled import check_options, report, verify_method
from codex_worker import ranges, ScheduledWorker
from scheduled_support import retry, catalog
from library_state import migrate_config


class Scheduled(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.state = self.base / "state"
        self.dest = LocalDestination(self.base / "drive")
        for k in ["receipts", "partial", "checkpoints"]:
            self.dest.folder(k, "system", k)
            setattr(self.dest, k, k)
        self.opts = read(ROOT / "templates/codex.json")
        self.worker = FixtureWorker(self.base)
        self.cycle = self.make_cycle()

    def make_cycle(self):
        cycle = Cycle(self.state, self.dest, self.worker, "CODEX-01")
        cycle.options = self.opts
        cycle.runbook_commit = "a" * 40
        return cycle

    def seed(self, name="persian"):
        pdf = ROOT / "tests/fixtures/v2" / f"{name}.pdf"
        self.dest.put("input", "inbox", "source.pdf", pdf)
        return pdf

    def job(self):
        return json.loads(next(self.dest.rows(STATE))["record_json"])

    def test_direct_without_github(self):
        pdf = self.seed()
        self.cycle.numbers = {("input", digest(pdf)): "007"}
        with patch("urllib.request.urlopen", side_effect=AssertionError):
            self.assertEqual(len(self.cycle.turn()["delivered"]), 1)
        self.assertEqual(next(self.dest.rows(CATALOG))["catalog_number"], "007")
        self.assertEqual(len(list(self.dest.members("receipts"))), 1)
        self.assertEqual(report(self.state)["delivered_7d"], 1)
        self.assertFalse(self.make_cycle().turn()["delivered"])

    def test_queue_sizes(self):
        for count in (1, 5, 10, 11, 50, 100):
            with self.subTest(count=count):
                j = Journal(self.base / f"{count}.db")
                self.cycle.journal = j
                self.cycle.dest.members = lambda folder: (
                    dict(
                        name="x.pdf",
                        id=str(i),
                        sha256Checksum=hashlib.sha256(str(i).encode()).hexdigest(),
                    )
                    for i in range(count)
                )
                self.cycle.discover()
                self.assertEqual(len(list(j.candidates())), count)
                self.assertTrue(
                    all(
                        j.get(k)["owner"] == "CODEX-01"
                        and not j.get(k).get("dot_assignment")
                        for k in j.candidates()
                    )
                )
                j.db.close()

    def test_delta_recovery(self):
        self.seed("nonfa")
        self.cycle.turn(budget=3)
        job = self.job()
        self.assertEqual(job["next_page"], 3, job.get("reason"))
        with ZipFile(self.dest.path(job["checkpoint"]["id"])) as z:
            self.assertEqual(json.loads(z.read("checkpoint.json"))["depth"], 1)
            self.assertTrue(json.loads(z.read("progress.json"))["translation"])
        self.state = self.base / "empty"
        self.make_cycle().turn(budget=1)
        self.assertEqual(self.job()["stage"], "build", self.job().get("reason"))
        self.assertEqual(report(self.state)["pages"], 3)

    def test_missing_checkpoint(self):
        self.seed("nonfa")
        self.cycle.turn(budget=2)
        self.dest.path(self.job()["checkpoint"]["id"]).rename(self.base / "saved.zip")
        self.make_cycle().turn()
        self.assertEqual(self.job()["recovery_state"], "recovery_failed")
        self.assertEqual(self.job()["stage"], "blocked")

    def test_corruption(self):
        self.seed("nonfa")
        self.cycle.turn(budget=2)
        self.dest.path(self.job()["checkpoint"]["id"]).write_bytes(b"bad")
        self.make_cycle().turn()
        self.assertEqual(self.job()["stage"], "blocked")

    def test_partial(self):
        from pypdf import PdfWriter

        writer = PdfWriter(clone_from=ROOT / "tests/fixtures/v2/persian.pdf")
        writer.add_blank_page(width=595, height=842)
        pdf = self.base / "partial.pdf"
        writer.write(pdf)
        self.dest.put("input", "inbox", "partial.pdf", pdf)
        self.opts["allow_partial"] = True
        gaps = [
            dict(kind="gap", page=2, reason="simulated damage", evidence="synthetic")
        ]

        def run(role, c, f):
            if role == "produce":
                spec = read(ROOT / "tests/fixtures/v2/persian.json")
                spec.update(book_version_id=c["book_version_id"], page_exceptions=gaps)
                (f / "spec.json").write_text(json.dumps(spec))
                (f / "progress.json").write_text(
                    json.dumps(
                        dict(
                            book_version_id=c["book_version_id"],
                            source_sha256=c["source_sha256"],
                            next_page=3,
                            policy="source_persian",
                            raw_blocks=spec["reconstruction"]["raw_blocks"],
                            page_exceptions=gaps,
                        )
                    )
                )
                return dict(next_page=3)
            return dict(
                book_version_id=c["book_version_id"],
                hashes=c["hashes"],
                revision=c["revision"],
                worker_ref=c["worker_reference"],
                scope="synthetic",
                evidence="fixture",
                verdict="pass_with_limitations",
                accepted_gaps=gaps,
            )

        self.worker.run = run
        self.assertFalse(self.cycle.turn()["delivered"])
        self.assertEqual(
            self.job()["stage"], "partial_delivery", self.job().get("reason")
        )
        self.assertEqual(report(self.state)["delivered_7d"], 0)
        self.assertEqual(len(list(self.dest.members("partial"))), 1)
        self.assertEqual(self.make_cycle().turn()["steps"], 0)

    def test_overlap(self):
        with coordinator_lock(self.state), self.assertRaises(Busy):
            self.cycle.turn()

    def test_ranges(self):
        self.assertEqual(ranges(3, 10, 3), [(3, 4), (5, 7), (8, 10)])
        self.assertEqual(ranges(2, 2, 7), [(2, 2)])

    def test_modes_fail_closed(self):
        check_options(self.opts)
        for host in ("ephemeral_host", "distributed_workers"):
            with self.assertRaises(ValueError):
                check_options(dict(self.opts, host_mode=host))

    def test_backoff(self):
        class Response(dict):
            status = 429

        error = RuntimeError()
        error.resp = Response({"retry-after": "7"})
        waits = []
        self.assertEqual(retry(MagicMock(side_effect=[error, 42]), waits.append), 42)
        self.assertEqual(waits, [7])

    def test_catalog(self):
        for ext in ("csv", "json"):
            path = self.base / ("mapping." + ext)
            values = dict(
                input_file_id="item", input_sha256="e" * 64, catalog_number="001"
            )
            path.write_text(
                json.dumps([values])
                if ext == "json"
                else ",".join(values) + "\n" + ",".join(values.values())
            )
            self.assertEqual(catalog(path), {("item", "e" * 64): "001"})

    def test_views(self):
        self.assertIn('<>"partial_delivery"', view_formula(ACTIVE))
        self.assertIn('="partial_delivery"', view_formula(PARTIAL))
        self.assertIn('<>"delivered"', view_formula(ACTIVE))

    def test_upgrade(self):
        old = {"package_version": "2.4.0", "history": [{"book_version_id": "preserve"}]}
        new = migrate_config(old)
        self.assertEqual(new["history"], old["history"])
        self.assertEqual(new["previous_package_version"], "2.4.0")

    def test_install_layout(self):
        dest = MagicMock()
        items = {}

        def add(key, parent, name, mime="application/vnd.google-apps.folder"):
            items[key] = dict(
                id=key,
                parents=[parent],
                name=name,
                mimeType=mime,
                capabilities=dict(canEdit=True),
            )
            return dict(id=key)

        dest.meta = items.__getitem__
        dest.members = lambda parent: [
            m for m in items.values() if m["parents"] == [parent]
        ]
        dest.reserve = lambda: str(len(items))
        dest.folder = add
        dest.drive.create.side_effect = lambda body, **kw: MagicMock(
            execute=lambda: add(
                dest.reserve(), body["parents"][0], body["name"], body["mimeType"]
            )
        )
        one = layout(dest, "root", "CODEX-01")
        self.assertEqual(one, layout(dest, "root", "CODEX-01"))
        two = layout(dest, "root", "CODEX-02")
        self.assertTrue(
            set(one["folders"].values()).isdisjoint(two["folders"].values())
        )
        self.assertNotEqual(one["spreadsheet_id"], two["spreadsheet_id"])
        self.dest.sheet = one["spreadsheet_id"]
        self.dest.folders = one["folders"]
        cfg = dict(
            one, controller="CODEX-01", options=self.opts, pin=dict(commit="a" * 40)
        )
        activate(self.dest, cfg)
        activate(self.dest, cfg)
        verify_method(self.dest, cfg)

    def test_a4_and_cache(self):
        self.assertTrue(probe(self.base)["a4"])
        with patch(
            "codex_install.tempfile.TemporaryDirectory", side_effect=AssertionError
        ):
            self.assertTrue(probe(self.base)["a4"])

    def test_registrar(self):
        from central_registrar import import_receipt

        self.seed()
        self.cycle.turn()
        central = LocalDestination(self.base / "central")
        self.assertTrue(import_receipt(self.dest, central, self.job(), "CODEX-01"))
        self.assertFalse(import_receipt(self.dest, central, self.job(), "CODEX-01"))
        self.assertEqual(len(list(central.rows(CATALOG))), 1)

    def test_parallel_merge(self):
        runner = ScheduledWorker(dict(options=self.opts, worker_command=["codex"]), {})
        runner.count = 2
        out = self.base / "attempt" / "payload"
        out.mkdir(parents=True)

        def run(role, c, folder):
            if role == "draft":
                a, b = c["assigned_pages"]
                return dict(pages=[dict(page=i) for i in range(a, b + 1)])
            return [r["page"] for d in c["drafts"] for r in d["pages"]]

        with patch("cycle_worker.CodexWorker.run", side_effect=run):
            self.assertEqual(
                runner.run(
                    "produce",
                    dict(next_page=1, end_page=7, worker_reference="fixture"),
                    out,
                ),
                list(range(1, 8)),
            )

    def test_interrupted_translation(self):
        self.seed("nonfa")
        self.cycle.turn(budget=2)

        def interrupt(role, c, folder):
            (folder.parent.parent / "child.lock").touch()
            raise KeyboardInterrupt

        self.worker.run = interrupt
        with self.assertRaises(KeyboardInterrupt):
            self.make_cycle().turn()
        self.worker = FixtureWorker(self.base)
        self.worker.ended = ScheduledWorker.ended
        self.make_cycle().turn(budget=1)
        import os

        self.assertEqual(self.job()["next_page"], 3 if os.name == "posix" else 2)

    def test_deadline(self):
        self.seed()
        self.cycle.deadline = 1
        self.assertEqual(self.cycle.turn()["steps"], 0)
        self.assertIsNone(report(self.state)["last_content_at"])

    def test_offline_hash_install(self):
        import bootstrap_codex

        with patch("bootstrap_codex.subprocess.run") as call:
            bootstrap_codex.dependencies(self.base, self.base / "requirements.lock")
            args = call.call_args_list[0].args[0]
            self.assertIn("--require-hashes", args)
            self.assertIn("--no-index", args)

    def test_batch_projection_lost_ack(self):
        from cycle_destination import GoogleDestination, EVENTS, RUNS

        dest = object.__new__(GoogleDestination)
        dest.sheet = "fake"
        dest.sheet_ids = {EVENTS: 1, RUNS: 2}
        dest.indices = {EVENTS: {}, RUNS: {}}
        dest.headers = {EVENTS: ["event_id", "stage"], RUNS: ["run_id", "stage"]}
        dest.sheets = MagicMock()
        stored = {}

        def batch(**kwargs):
            for change in kwargs["body"]["requests"]:
                append = change["appendCells"]
                self.assertNotIn(append["sheetId"], stored)
                stored[append["sheetId"]] = [
                    v["userEnteredValue"]["stringValue"]
                    for v in append["rows"][0]["values"]
                ]
            raise TimeoutError("lost ack")

        dest.sheets.batchUpdate.side_effect = batch
        dest.values = lambda tab, bounds: (
            [[stored[dest.sheet_ids[tab]][0]]]
            if bounds == "A2:A"
            else [stored[dest.sheet_ids[tab]]]
        )
        dest.sheets.values().batchGet.return_value.execute.side_effect = lambda: dict(
            valueRanges=[dict(values=[stored[n]]) for n in (1, 2)]
        )
        dest.project(
            [
                (EVENTS, dict(event_id="e1", stage="qa")),
                (RUNS, dict(run_id="r1", stage="qa")),
            ]
        )
        self.assertEqual(len(stored), 2)
        self.assertEqual(dest.sheets.batchUpdate.call_count, 1)

    def test_legacy_binding(self):
        import platform
        from codex_scheduled import migrate_legacy

        dest = MagicMock()
        dest.meta.return_value = {"parents": ["library"]}
        dest.get.return_value = dict(
            package_version="2.4.0", activation_status="active"
        )
        old = dict(
            hostname=platform.node(),
            state_dir=str(self.state),
            root_id="worker",
            spreadsheet_id="sheet",
            controller="original",
            folders=dict(system="private", processing="processing"),
            allowed_source_ids="all-in-library",
        )
        with patch("codex_scheduled.child", return_value="new"):
            cfg = migrate_legacy(dest, old, self.state, "library", self.opts, {})
            self.assertEqual(cfg["folders"], old["folders"])
            self.assertEqual(cfg["controller"], "original")
            dest.rows.return_value = [dict(stage="qa")]
            with self.assertRaises(ValueError):
                migrate_legacy(dest, old, self.state, "library", self.opts, {})

    def test_schema_incremental(self):
        from codex_install import schema

        sheets = MagicMock()
        tabs = read(ROOT / "templates/sheets.schema.json")["tabs"]
        grid = {t["title"]: [t["fields"].copy()] for t in tabs if t["title"] != PARTIAL}
        grid[CATALOG][0] = grid[CATALOG][0][:-2]
        for tab in tabs:
            if tab.get("read_only") and tab["title"] in grid:
                grid[tab["title"]].append([view_formula(tab["title"])])
        grid[ACTIVE][1][0] = grid[ACTIVE][1][0].replace(
            f",'{STATE}'!C2:C<>\"partial_delivery\"", ""
        )

        def meta():
            return dict(
                sheets=[
                    dict(
                        properties=dict(
                            title=name, sheetId=i, gridProperties=dict(columnCount=50)
                        )
                    )
                    for i, name in enumerate(grid)
                ]
            )

        sheets.get.return_value.execute.side_effect = meta
        sheets.values().batchGet.return_value.execute.side_effect = lambda: dict(
            valueRanges=[dict(values=v) for v in grid.values()]
        )

        def patch_grid(**kw):
            for change in kw["body"]["requests"]:
                if "addSheet" in change:
                    grid[change["addSheet"]["properties"]["title"]] = [[]]
                else:
                    change = change["updateCells"]
                    start = change["start"]
                    rows = list(grid.values())[start["sheetId"]]
                    if start["rowIndex"] == len(rows):
                        rows.append([])
                    row = rows[start["rowIndex"]]
                    col = start["columnIndex"]
                    values = [
                        next(iter(cell["userEnteredValue"].values()))
                        for cell in change["rows"][0]["values"]
                    ]
                    row[col : col + len(values)] = values
            return MagicMock()

        sheets.batchUpdate.side_effect = patch_grid
        dest = MagicMock(sheets=sheets)
        schema(dest)
        schema(dest)
        self.assertEqual(sheets.batchUpdate.call_count, 1)
        self.assertEqual(grid[PARTIAL][1], [view_formula(PARTIAL)])
        self.assertIn("catalog_number", grid[CATALOG][0])
