"""Explicit, read-only worker audit followed by a single central catalog upsert."""

import argparse
import tempfile
from pathlib import Path
from codex_install import read, verify_scope, pin
from cycle_destination import GoogleDestination, CATALOG, STATE
from cycle_store import coordinator_lock, encode
from batch_scope import read_state
from library_cycle import Cycle


def import_receipt(source, target, job, controller):
    if (
        job["stage"] not in ("delivered", "partial_delivery")
        or job["owner"] != controller
    ):
        raise ValueError("unconfirmed delivery")
    if not source.under(job["receipt"], source.receipts):
        raise ValueError("receipt outside authorized folder")
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        path = folder / "receipt.json"
        source.download(job["receipt"], path)
        receipt = read(path)
        cycle = Cycle(folder, source, None, controller)
        cycle.verify_catalog(job)
        cycle.delivery_proof(job, folder)
        expected = dict(
            controller=controller,
            book_version_id=job["id"],
            quality_status=job["stage"],
            source=job["source"],
            source_sha256=job["sha"],
            current_artifact_revision=job["revision"],
            hashes=job["hashes"],
            review=job["review"],
            qa=job["qa"],
        )
        if any(receipt.get(k) != v for k, v in expected.items()):
            raise ValueError("receipt identity mismatch")
        row = source.get(CATALOG, job["id"])
        for key in ("controller", "source", "source_sha256", "hashes", "review", "qa"):
            receipt.pop(key)
        for k, v in receipt.items():
            value = encode(v) if isinstance(v, (dict, list)) else str(v)
            if v != row.get(k) and value != str(row.get(k, "")):
                raise ValueError("receipt differs from worker catalog")
        prior = target.get(CATALOG, job["id"])
        if prior:
            if (
                prior.get("current_artifact_revision") != job["revision"]
                or prior.get("quality_status") != job["stage"]
            ):
                raise ValueError("central version conflict")
            return False
        target.upsert(
            CATALOG,
            dict(
                book_version_id=job["id"],
                **{k: v for k, v in receipt.items() if k != "book_version_id"}
            ),
        )
        return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--worker-state", type=Path, required=True)
    parser.add_argument("--central-sheet-id", required=True)
    parser.add_argument("--registrar-state", type=Path, required=True)
    args = parser.parse_args()
    cfg = read(args.worker_state / "binding.json")
    pin(cfg["pin"])
    source = GoogleDestination(cfg)
    verify_scope(source, cfg)
    target = GoogleDestination(dict(folders={}, spreadsheet_id=args.central_sheet_id))
    if target.sheet == source.sheet:
        raise ValueError("central sheet must be distinct")
    with coordinator_lock(args.registrar_state):
        print(
            sum(
                import_receipt(source, target, read_state(row), cfg["controller"])
                for row in source.rows(STATE)
                if row["stage"] in ("delivered", "partial_delivery")
            )
        )
