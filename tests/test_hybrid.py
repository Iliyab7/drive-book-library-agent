import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from cycle_destination import LocalDestination, STATE
from cycle_store import Busy, coordinator_lock
from cycle_worker import CodexWorker, ROLE
from dot_routing import native_turn, plan_routes
from github_runbook import DOCUMENTS, RunbookUnavailable, read_main
from library_cycle import Cycle
from library_state import PACKAGE_VERSION


def job(i, **fields):
    return dict(
        dict(
            id=f"v{i}", source=f"pdf{i}", sha=f"{i:064x}", stage="queued", owner="dot-1", sequence=1
        ),
        **fields,
    )


class RoutingTests(unittest.TestCase):
    def test_exact_threshold_and_full_hundred(self):
        for n, wanted in (
            (0, None),
            (1, "dot"),
            (9, "dot"),
            (10, "dot"),
            (11, "codex_cloud"),
            (100, "codex_cloud"),
            (500, "codex_cloud"),
        ):
            with self.subTest(n=n):
                result = plan_routes((job(i) for i in range(n)), "dot-1")
                self.assertEqual((result["eligible_count"], result["new_executor"]), (n, wanted))

    def test_only_unique_scoped_actionable_work_counts(self):
        rows = [job(i) for i in range(10)]
        rows += [
            rows[0],
            job(10, stage="delivered"),
            job(11, stage="blocked"),
            job(12, external_owner="unknown"),
            job(13, owner="other"),
            job(14, worker="old-task"),
            job(15, stage="fix"),
        ]
        result = plan_routes(rows, "dot-1", {f"pdf{i}" for i in range(15)})
        self.assertEqual(result["eligible_count"], 10)
        rows[0] = job(27, stage="produce", next_page=699)
        self.assertEqual(plan_routes(rows, "dot-1")["actions"][0]["stage"], "fix")
        resume = next(a for a in plan_routes(rows, "dot-1")["actions"] if a["id"] == "v27")
        self.assertEqual(resume["next_page"], 699)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.dest = LocalDestination(self.base / "drive")
        self.cycle = Cycle(self.base / "journal", self.dest, None, "dot-1")
        self.cycle.runbook_commit = "1" * 40

    def put_job(self, item):
        self.dest.upsert(STATE, {"book_version_id": item["id"], "record_json": json.dumps(item)})

    def test_cross_threshold_both_directions_preserves_owner_after_restart(self):
        for i in range(10):
            self.put_job(job(i))
        first = native_turn(self.cycle, "assign", book="v0")
        self.assertEqual(first["action"], "continue_dot")
        self.put_job(job(10))
        cloud = native_turn(self.cycle, "assign", book="v1")
        self.assertEqual(cloud["action"], "create_cloud_task")
        token = cloud["assignment"]["token"]
        self.assertEqual(native_turn(self.cycle, "assign", book="v0")["executor"], "dot")
        restarted = Cycle(self.cycle.base, self.dest, None, "dot-1")
        self.put_job(job(10, stage="delivered", sequence=2))
        self.assertEqual(
            native_turn(restarted, "assign", book="v1")["action"], "reconcile_cloud_intent"
        )
        args = dict(
            book="v1", task="cloud-task-1", token=token, model="gpt-6.2-sol", effort="medium"
        )
        for change in ({"token": "wrong"}, {"model": "luna"}, {"effort": "high"}):
            with self.assertRaises(ValueError):
                native_turn(restarted, "attach", **(args | change))
        attached = native_turn(restarted, "attach", **args)
        self.assertEqual(attached, native_turn(restarted, "attach", **args))
        self.assertEqual(
            native_turn(restarted, "assign", book="v1")["assignment"]["task_ref"], "cloud-task-1"
        )
        self.assertEqual(native_turn(restarted, "assign", book="v2")["executor"], "dot")
        with self.assertRaises(ValueError):
            native_turn(restarted, "attach", **(args | {"task": "second-cloud-task"}))

    def test_lock_and_local_runner_respect_native_assignment(self):
        self.put_job(job(0))
        with coordinator_lock(self.cycle.base), self.assertRaises(Busy):
            native_turn(self.cycle, "assign", book="v0")
        native_turn(self.cycle, "assign", book="v0")
        self.assertEqual(self.cycle.turn()["steps"], 0)

    def test_all_cli_roles_receive_actual_model_and_effort_flags(self):
        with patch("cycle_worker.local_boot", return_value=None):
            worker = CodexWorker({"worker_command": ["codex"]}, {"reading_tools": "fixture"})
        for role in ROLE:
            work = self.base / role
            out = work / "output"
            out.mkdir(parents=True)
            (work / "result.json").write_text("{}", encoding="utf-8")
            with patch("cycle_worker.subprocess.run") as run:
                run.return_value.returncode = 0
                worker.run(
                    role,
                    dict(
                        source_path=ROOT / "tests/fixtures/v2/persian.pdf",
                        outputs={},
                        previous=None,
                        worker_reference="fixture",
                    ),
                    out,
                )
            argv = run.call_args.args[0]
            self.assertEqual(argv[argv.index("--model") + 1], "gpt-6.2-sol")
            self.assertEqual(argv[argv.index("-c") + 1], 'model_reasoning_effort="medium"')


class GitHubWakeTests(unittest.TestCase):
    def test_watch_uses_current_github_text_and_runs_no_step_on_outage(self):
        import platform
        import run_library

        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "binding.json"
            cfg.write_text(
                json.dumps(
                    dict(
                        hostname=platform.node(),
                        state_dir=tmp,
                        allowed_source_ids="all-in-library",
                        controller="dot",
                        worker_command=["codex"],
                    )
                ),
                encoding="utf-8",
            )
            observed = []

            def simulated_wakes(wake, *_):
                observed.extend([wake(), wake()])
                with self.assertRaises(RunbookUnavailable):
                    wake()

            first, second = {"coordinator": "new rule A"}, {"coordinator": "new rule B"}
            with (
                patch.object(sys, "argv", ["tool", "watch", "--config", str(cfg)]),
                patch.object(run_library, "GoogleDestination"),
                patch.object(run_library, "CodexWorker"),
                patch.object(run_library, "active", return_value={"coordinator": "old sheet text"}),
                patch.object(run_library, "Cycle") as cycle,
                patch.object(run_library, "serve", side_effect=simulated_wakes),
                patch.object(
                    run_library,
                    "read_main",
                    side_effect=[
                        ("a" * 40, first),
                        ("b" * 40, second),
                        RunbookUnavailable("offline"),
                    ],
                ),
            ):
                instance = cycle.return_value
                instance.turn.side_effect = lambda **_: {"used": instance.worker.instructions}
                run_library.main()
                self.assertEqual(instance.turn.call_count, 2)
            self.assertEqual([r["used"] for r in observed], [first, second])
            self.assertEqual([r["instructions_commit"] for r in observed], ["a" * 40, "b" * 40])

    def test_each_wake_reads_all_files_from_its_own_main_commit(self):
        instructions = {path: (ROOT / path).read_bytes() for path in DOCUMENTS.values()}
        commit = ["a" * 40]
        seen = []

        def read(url):
            seen.append(url)
            if url.endswith("?service=git-upload-pack"):
                return f"003d{commit[0]} refs/heads/main\n".encode()
            self.assertIn("/" + commit[0] + "/", url)
            path = url.split("/" + commit[0] + "/", 1)[1]
            if path == "MANIFEST.json":
                hashes = {
                    key: hashlib.sha256(data).hexdigest() for key, data in instructions.items()
                }
                return json.dumps(dict(version=PACKAGE_VERSION, files=hashes)).encode()
            return instructions[path]

        for version in ("a" * 40, "b" * 40):
            commit[0] = version
            actual, result = read_main(read)
            self.assertEqual(actual, version)
            self.assertEqual(set(result), set(DOCUMENTS))
        self.assertEqual(len(seen), 2 * (len(DOCUMENTS) + 2))
        with self.assertRaises(RunbookUnavailable):
            read_main(lambda url: b"damaged" if url.endswith("RUN-FA.txt") else read(url))
        with self.assertRaises(RunbookUnavailable):
            read_main(lambda url: (_ for _ in ()).throw(ConnectionError("offline")))
