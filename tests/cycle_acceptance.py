"""Synthetic worker wake/restart harness; invoked as a new OS process on each wake."""

import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from cycle_destination import LocalDestination, CATALOG
from cycle_store import digest
from library_cycle import Cycle
import cycle_fixture_worker
import cycle_fixture_qa


class FixtureWorker:
    def __init__(self, base):
        self.base = base

    def run(self, role, context, folder):
        call = {
            k: context.get(k)
            for k in ("book_version_id", "next_page", "worker_reference", "revision")
        }
        with (self.base / "calls.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(dict(role=role, **call)) + "\n")
        adapter = cycle_fixture_qa if role == "qa" else cycle_fixture_worker
        return adapter.run(role, context, folder)


def seed(dest):
    from pypdf import PdfWriter

    fixtures = ROOT / "tests/fixtures/v2"
    source = dest.base.parent / "edition.pdf"
    writer = PdfWriter(clone_from=fixtures / "nonfa.pdf")
    writer.add_metadata(
        {"/Subject": "Synthetic metadata-only edition for durable cycle acceptance"}
    )
    writer.write(source)
    books = [fixtures / "persian.pdf", fixtures / "nonfa.pdf", source]
    for i, p in enumerate(books, 1):
        dest.put("source" + str(i), "inbox", f"test-{i}.pdf", p)
    return ["v-" + digest(p)[:16] for p in books]


def main():
    base = Path(sys.argv[1])
    dest = LocalDestination(base / "drive")
    if len(sys.argv) > 2 and sys.argv[2] == "seed":
        print(json.dumps(seed(dest)))
        return

    def interrupt(j):
        if (
            len(sys.argv) > 2
            and sys.argv[2] == "interrupt"
            and j["stage"] == "produce"
            and j["next_page"] > 1
            and len(list(dest.rows(CATALOG))) == 1
        ):
            # Simulate host loss after a committed middle-book checkpoint.
            os._exit(73)

    cycle = Cycle(base / "state", dest, FixtureWorker(base), "test-host")
    if len(sys.argv) > 2 and sys.argv[2] == "interrupt":
        from run_library import serve

        def wake():
            result = cycle.turn(after_step=interrupt)
            (base / "initial-wake").touch()
            return result

        serve(wake, True, 0.1)
    else:
        print(json.dumps(cycle.turn()))


if __name__ == "__main__":
    main()
