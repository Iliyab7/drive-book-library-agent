"""Synthetic connector observations. No network, credentials or scheduler required."""

import json
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from cycle_acceptance import ROOT
import cycle_fixture_worker
import cycle_fixture_qa
import codex_native as native
from codex_install import adopt, verify_scope, read, write, FOLDER, SHEET
from codex_scheduled import persist_mapping, stored_mapping
from cycle_destination import ACTIVE, STATE, GoogleDestination
from cycle_store import digest
from profiles import resolve, deadline
from scheduled_support import catalog
from workspace_map import FIELDS, titles, formula, equivalent, normalize


def workspace(prefix="synthetic"):
    return {name: prefix + str(index) for index, name in enumerate(FIELDS)}


class NativeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.pdf = ROOT / "tests/fixtures/v2/persian.pdf"
        self.map = workspace()
        self.state = native.initialize(
            dict(principal="fixture", worker="worker", workspace=self.map),
            dict(commit="a" * 40),
            {("input", digest(self.pdf)): "701"},
        )
        self.obs = dict(
            installation=self.state["installation"],
            worker="worker",
            principal="fixture",
            workspace=self.map,
            complete_listing=True,
            inbox=[],
            grant=dict(
                installation=self.state["installation"],
                kind="serialized_host",
                owner="session",
                exclusive=True,
                valid=True,
                epoch=1,
                evidence="synthetic",
                previous_stopped=True,
            ),
        )

    def step(self, **ack):
        obs = dict(self.obs, state_sha256=native.checksum(self.state))
        if ack:
            obs["ack"] = dict(
                event_id=self.state["pending"]["event_id"], readback=True, **ack
            )
        result = native.transition(self.state, obs, self.root)
        self.state = result.get("state", self.state)
        return result

    def begin(self):
        self.obs["inbox"] = [
            dict(
                name="book.pdf",
                parent=self.map["inbox_folder_id"],
                sha256=digest(self.pdf),
                id="input",
            )
        ]
        self.step()
        self.assertEqual(self.state["pending"]["action"], "intake")
        self.obs["inbox"] = []
        shutil.copyfile(self.pdf, self.root / "source.pdf")
        self.step(
            source="input", folder="book", parent=self.map["processing_folder_id"]
        )

    def current(self):
        return next(iter(self.state["jobs"].values()))

    def produce(self):
        j = self.current()
        ctx = dict(
            book_version_id=j["id"],
            source_sha256=j["sha"],
            source_path=self.pdf,
            next_page=1,
            pages=1,
        )
        cycle_fixture_worker.run("produce", ctx, self.root / "payload")
        meta = native.seal(self.state, self.root)
        shutil.copyfile(self.root / "upload.zip", self.root / "readback.zip")
        self.step(
            checkpoint=dict(meta, id="archive", parent=self.map["system_folder_id"])
        )

    def test_native_selection_without_adc(self):
        probes = {key: True for key in native.REQUIRED}
        self.assertEqual(
            native.select(dict(probes, adc=False))["mode"], "codex_native_connector"
        )
        self.assertEqual(
            native.select(dict(probes, drive_move=False))["mode"], "observe"
        )
        self.assertEqual(
            native.select(
                dict(adc=True, python=True, codex_cli=True, persistent_host=True)
            )["mode"],
            "codex_scheduled_worker",
        )

    def test_new_pdf_after_empty(self):
        self.assertFalse(self.step()["stop_schedule"])
        self.assertIsNone(self.state["pending"])
        self.begin()
        self.assertEqual(self.current()["catalog_number"], "701")

    def test_no_concurrent_wake(self):
        self.begin()
        before = native.checksum(self.state)
        self.obs["grant"]["owner"] = "other"
        self.assertEqual(self.step()["action"], "observe")
        self.obs["grant"].update(epoch=2, previous_stopped=False)
        self.assertEqual(self.step()["action"], "observe")
        self.assertEqual(native.checksum(self.state), before)
        self.obs["grant"].update(previous_stopped=True)
        self.step()
        self.assertEqual(self.state["owner"], "other")
        self.obs["grant"]["epoch"] = 1
        self.assertEqual(self.step()["action"], "observe")

    def test_observe_without_lease(self):
        self.obs.pop("grant")
        self.assertNotIn("state", self.step())

    def test_loss_then_recover_and_no_duplicate(self):
        self.begin()
        self.produce()
        # A fresh directory contains only connector downloads and the read-back state.
        self.state = json.loads(json.dumps(self.state))
        self.obs["grant"].update(epoch=2, owner="new", previous_stopped=True)
        previous = self.root
        self.root = previous / "new"
        self.root.mkdir()
        shutil.copyfile(previous / "readback.zip", self.root / "previous.zip")
        shutil.copyfile(self.pdf, self.root / "source.pdf")
        self.step()
        self.step(record=native.build(self.current(), self.root))
        j = self.current()
        ctx = dict(
            outputs=native.artifacts(j, self.root),
            hashes=j["hashes"],
            book_version_id=j["id"],
            revision=j["revision"],
            source_sha256=j["sha"],
            source_path=self.pdf,
            pages=1,
        )
        self.step(report=cycle_fixture_worker.run("review", ctx, self.root / "review"))
        self.step(report=cycle_fixture_qa.run("qa", ctx, self.root / "qa"))
        prefix = "https://drive.google.com/open?id="
        links = {"original.pdf": prefix + "input", "original.md": prefix + "text"}
        self.step(links=links, parent=self.map["output_folder_id"], folder="book")
        receipt = self.state["pending"]["receipt"]
        ack = dict(
            sheet="central",
            receipt=receipt,
            catalog=receipt,
            receipt_id="receipt",
            parent=self.map["receipts_folder_id"],
        )
        with self.assertRaises(ValueError):
            self.step(**ack)
        ack.update(sheet=self.map["spreadsheet_id"])
        self.assertFalse(self.step(**ack)["stop_schedule"])
        self.assertEqual(self.current()["stage"], "delivered")
        self.assertEqual(self.step()["action"], "observe")
        self.assertIsNone(self.state["pending"])

    def test_corrupt_content_rejected(self):
        self.begin()
        self.produce()
        (self.root / "previous.zip").write_bytes(b"bad")
        with self.assertRaisesRegex(ValueError, "recovery_failed"):
            native.build(self.current(), self.root)

    def test_persistent_mapping_after_wake(self):
        cfg = dict(root_id="a", controller="w", spreadsheet_id="sheet")
        write(self.root / "binding.json", cfg)
        path = self.root / "input.json"
        rows = [
            dict(source_file_id=f"source{i}", sha256=f"{i:064x}", catalog_number=i)
            for i in range(701, 706)
        ]
        write(path, dict(books=rows))
        persist_mapping(self.root, path)
        write(
            path,
            dict(
                entries=[
                    dict(
                        source_file_id="another", sha256="f" * 64, catalog_number="706"
                    )
                ]
            ),
        )
        persist_mapping(self.root, path)
        stored = stored_mapping(self.root, read(self.root / "binding.json"))
        for i in range(701, 706):
            self.assertEqual(stored[(f"source{i}", f"{i:064x}")], str(i))
        self.assertEqual(len(stored), 6)
        self.assertNotIn(("another", "e" * 64), stored)
        with self.assertRaises(ValueError):
            stored_mapping(self.root, dict(cfg, root_id="b"))

    def test_mapping_alias_conflict(self):
        p = self.root / "input.json"
        write(
            p,
            dict(
                entries=[
                    dict(
                        input_file_id="input",
                        source_file_id="other",
                        sha256="a" * 64,
                        catalog_number="1",
                    )
                ]
            ),
        )
        with self.assertRaises(ValueError):
            catalog(p)

    def test_independent_workers(self):
        self.obs["workspace"] = workspace("other")
        with self.assertRaises(ValueError):
            self.step()

    def test_throughput(self):
        opts = dict(
            read(ROOT / "templates/codex.json"),
            performance_profile="throughput",
            continuous=True,
        )
        self.assertEqual(resolve(opts)["processors"], 1)
        opts.update(verified_processors=4)
        self.assertEqual(resolve(opts, capacity=2)["processors"], 2)
        self.assertIsNone(deadline(resolve(opts)))
        opts.update(host_limit_seconds=7200)
        self.assertEqual(deadline(resolve(opts), 0), 7110)
        self.assertEqual(
            resolve(dict(opts, performance_profile="conservative"))["processors"], 1
        )

    def test_existing_workspace(self):
        cfg = normalize(self.map)
        dest = MagicMock()

        def meta(key):
            parent = cfg["root_id"]
            if key == cfg["root_id"]:
                parent = cfg["library_id"]
            if key == cfg["partial"]:
                parent = cfg["folders"]["output"]
            if key == "backup" or key.startswith("private"):
                parent = cfg["folders"]["system"]
            return dict(
                name="A different title",
                parents=[parent],
                ownedByMe=True,
                mimeType=SHEET if key in (cfg["spreadsheet_id"], "backup") else FOLDER,
                capabilities=dict(canEdit=True),
            )

        dest.meta = meta
        dest.about.get.return_value.execute.return_value = dict(
            user=dict(permissionId="principal")
        )
        dest.sheets.get.return_value.execute.return_value = dict(
            sheets=[dict(properties=dict(sheetId=1, title="Other"))]
        )
        dest.drive.copy.return_value.execute.return_value = dict(id="backup")
        plan = adopt(dest, self.map, cfg["library_id"])
        self.assertTrue(plan["requests"])
        dest.drive.copy.assert_not_called()
        with patch(
            "codex_install.child", side_effect=lambda d, parent, name: "private" + name
        ):
            adopted = adopt(dest, self.map, cfg["library_id"], True)
        verify_scope(dest, adopted)
        self.assertEqual(dest.sheet, cfg["spreadsheet_id"])
        self.assertEqual(dest.partial, cfg["partial"])
        dest.drive.copy.assert_called_once()
        dest.drive.create.assert_not_called()

    def test_localized_tabs_and_formulas(self):
        tabs = read(ROOT / "templates/sheets.schema.json")["tabs"]
        aliases = titles(tabs, ["Version State", "Open"], {"active_queue": "Open"})
        self.assertEqual(aliases[STATE], "Version State")
        f = formula(ACTIVE, aliases)
        self.assertTrue(
            equivalent(
                f.replace(",", "; ").replace("FILTER", "filter"), f, aliases[STATE]
            )
        )
        self.assertFalse(equivalent(f.replace("delivered", "other"), f, aliases[STATE]))
        dest = object.__new__(GoogleDestination)
        dest.aliases = aliases
        self.assertEqual(dest.title(ACTIVE), "Open")

    def test_no_number_invented(self):
        self.state["mapping"] = []
        self.begin()
        self.assertIsNone(self.current()["catalog_number"])

    def test_partial_translation_with_real_print(self):
        from pypdf import PdfWriter, PdfReader
        import subprocess

        source = ROOT / "tests/fixtures/v2/nonfa.pdf"
        writer = PdfWriter(clone_from=source)
        writer.add_blank_page(width=595, height=842)
        self.pdf = self.root / "gap.pdf"
        writer.write(self.pdf)
        self.state["options"]["allow_partial"] = True
        self.begin()
        j = self.current()
        payload = self.root / "payload"
        payload.mkdir()
        spec = read(source.with_suffix(".json"))
        gaps = [dict(kind="gap", page=4, reason="synthetic gap", evidence="fixture")]
        spec.update(page_exceptions=gaps, book_version_id=j["id"])
        write(payload / "spec.json", spec)
        write(
            payload / "progress.json",
            dict(
                book_version_id=j["id"],
                source_sha256=j["sha"],
                next_page=5,
                page_exceptions=gaps,
                raw_blocks=spec["reconstruction"]["raw_blocks"],
                translation=spec["translation"],
                policy=spec["language_decision"]["policy"],
            ),
        )
        meta = native.seal(self.state, self.root)
        for filename in ("previous.zip", "readback.zip"):
            shutil.copyfile(self.root / "upload.zip", self.root / filename)
        self.step(
            checkpoint=dict(meta, id="archive", parent=self.map["system_folder_id"])
        )
        self.step(record=native.build(self.current(), self.root))
        j = self.current()
        files = native.artifacts(j, self.root)
        self.assertEqual(len(files), 4)
        report = dict(
            book_version_id=j["id"],
            revision=j["revision"],
            hashes=j["hashes"],
            scope="fixture",
            evidence="synthetic",
            verdict="pass_with_limitations",
            accepted_gaps=gaps,
        )
        self.step(report=dict(report, worker_ref="review"))
        proof = self.root / "qa"
        subprocess.run(
            [
                "node",
                ROOT / "tools/check_reading.mjs",
                files["translation.fa.html"],
                proof,
            ],
            check=True,
        )
        evidence = dict(
            report_sha256=digest(proof / "report.json"),
            viewed_print_ranges=[[1, len(PdfReader(proof / "reading-test.pdf").pages)]],
            inspection_method="synthetic automated test",
        )
        self.step(report=dict(report, worker_ref="qa", reading_print=evidence))
        self.assertEqual(
            self.state["pending"]["destination"],
            self.map["partial_deliveries_folder_id"],
        )
        links = {
            k: "https://drive.google.com/open?id="
            + ("input" if k == "original.pdf" else str(i))
            for i, k in enumerate(files)
        }
        self.step(
            folder="book", parent=self.map["partial_deliveries_folder_id"], links=links
        )
        receipt = self.state["pending"]["receipt"]
        self.step(
            sheet=self.map["spreadsheet_id"],
            parent=self.map["receipts_folder_id"],
            receipt_id="receipt",
            receipt=receipt,
            catalog=receipt,
        )
        self.assertEqual(self.current()["stage"], "partial_delivery")
        self.assertIsNone(self.state["pending"])

    def test_native_migration_rejects_unknown_formula(self):
        tabs = read(ROOT / "templates/sheets.schema.json")["tabs"]
        active = next(t for t in tabs if t["title"] == ACTIVE)
        cfg = normalize(self.map)
        resources = {}
        for key in list(self.map.values())[1:]:
            parent = cfg["library_id"] if key == cfg["root_id"] else cfg["root_id"]
            resources[key] = dict(
                id=key,
                parents=[parent],
                ownedByMe=True,
                trashed=False,
                mimeType=SHEET if key == cfg["spreadsheet_id"] else FOLDER,
                capabilities=dict(canEdit=True),
            )
        data = dict(
            workspace=self.map,
            resources=resources,
            sheet=cfg["spreadsheet_id"],
            tabs=[dict(title=ACTIVE, sheetId=0, gridProperties=dict(columnCount=30))],
            rows={ACTIVE: [active["fields"], ["=UNRECOGNIZED()"]]},
        )
        with self.assertRaisesRegex(ValueError, "projection"):
            native.native_plan(data)
        data["rows"][ACTIVE].pop()
        self.assertTrue(native.native_plan(data)["requests"])

    def test_native_schedule_has_no_local_paths(self):
        payload = native.schedule(self.state)
        self.assertIn("INTERVAL=30", payload["schedule"])
        self.assertIn(self.state["installation"], payload["prompt"])
        self.assertNotIn(str(ROOT), payload["prompt"])
        self.assertEqual(payload, native.schedule(self.state))

    def test_no_stop_with_pending_work(self):
        self.state["options"]["on_empty"] = "stop"
        self.obs["unreconciled"] = ["processing"]
        self.assertFalse(self.step()["stop_schedule"])
        self.obs["unreconciled"] = []
        self.assertTrue(self.step()["stop_schedule"])
        self.begin()
        self.assertFalse(self.step()["stop_schedule"])

    def test_expired_fence_and_orphan_are_observe_only(self):
        self.obs["grant"].update(
            kind="fenced_gateway", expires_at="2000-01-01T00:00:00+00:00"
        )
        self.assertNotIn("state", self.step())
        self.obs["grant"].update(kind="serialized_host")
        self.obs["unreconciled"] = ["processing"]
        self.assertNotIn("state", self.step())
