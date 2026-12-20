"""Bound-host CLI for discovery, execution, migration, recovery and batch accounting."""

from __future__ import annotations

import argparse
import json
import platform
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
from batch_scope import read_scope, read_state

from cycle_destination import ACTIVE, CATALOG, GoogleDestination, RUNS, STATE
from cycle_migration import ARCHIVE, file_id, prepare, view_requests
from cycle_store import Busy, Journal, coordinator_lock, encode
from cycle_worker import CodexWorker
from dot_routing import native_turn
from github_runbook import RunbookUnavailable, read_main
from instruction_memory import load_active_config
from library_cycle import Cycle
from library_state import PACKAGE_VERSION

METHOD = "روش و تصمیم‌ها"


def active(dest, config):
    p = dest.get(METHOD, "active_method") or {}
    rev = p.get("memory_revision", "")
    manifest = json.loads(dest.get(METHOD, rev + ":manifest")["record_content_json"])
    raw = dest.get(METHOD, manifest["config_record_id"]).copy()
    raw["record_content_json"] = json.loads(raw["record_content_json"])
    operational = load_active_config(p, manifest, dest.get(METHOD, "active_method"), raw)
    if manifest["package_version"] not in (PACKAGE_VERSION, "3.1.0", "3.0.0", "2.5.0"):
        raise ValueError(
            f"installed method is {manifest['package_version']}; explicit staged upgrade required"
        )
    expected = operational.get("cycle_binding")
    if not expected or any(
        config.get(k) != expected.get(k)
        for k in (
            "controller",
            "hostname",
            "state_dir",
            "root_id",
            "spreadsheet_id",
            "folders",
            "account_permission_id",
            "allowed_source_ids",
            "worker_command",
            "dispatch_mode",
        )
    ):
        raise ValueError("private host binding disagrees with active installation")
    if (
        file_id(operational["inbox_url"]) != config["folders"]["inbox"]
        or file_id(operational["processing_url"]) != config["folders"]["processing"]
        or file_id(operational["output_url"]) != config["folders"]["output"]
        or file_id(operational["locations"]["catalog"]["reference"]) != config["spreadsheet_id"]
    ):
        raise ValueError("installed operational destinations disagree with host binding")
    return operational


def sheet_ids(dest):
    meta = dest.sheets.get(
        spreadsheetId=dest.sheet, fields="sheets(properties(title,sheetId))"
    ).execute()
    return {s["properties"]["title"]: s["properties"]["sheetId"] for s in meta["sheets"]}


def snapshot(dest, config):
    ids = sheet_ids(dest)
    queue = list(dest.rows(ACTIVE)) if ACTIVE in ids else []
    runs = list(dest.rows(RUNS))
    catalog = list(dest.rows(CATALOG))
    queue = list(queue)
    legacy_count = len(queue)
    known = {q.get("شناسهٔ PDF اصلی") or q.get("input_file_id") for q in queue}
    run_versions = {r.get("book_version_id") for r in runs}
    missing_runs = []
    for r in runs:
        file = r.get("input_file_id")
        if file and file not in known:
            queue.append({"input_file_id": file, "وضعیت": r.get("stage", "")})
            known.add(file)
            missing_runs.append(file)
    for book in catalog:
        if book["book_version_id"] in run_versions:
            continue
        file = file_id(book.get("pdf_url"))
        if file:
            runs.append(dict(input_file_id=file, book_version_id=book["book_version_id"]))
        if file and file not in known:
            queue.append({"input_file_id": file, "وضعیت": book.get("quality_status", "")})
            known.add(file)
    info = {}
    for q in queue:
        key = q.get("شناسهٔ PDF اصلی") or q.get("input_file_id")
        if key and key not in info:
            from googleapiclient.errors import HttpError

            try:
                meta = dest.meta(key)
                info[key] = dict(meta, in_inbox=meta.get("parents") == [dest.folders["inbox"]])
            except HttpError as e:
                if e.resp.status not in (403, 404):
                    raise
    plan = prepare(queue, runs, catalog, info, config["controller"])
    # The archived sheet and the derived legacy versions remain independently addressable.
    plan["outside_legacy_queue"] = sorted(missing_runs)
    plan["legacy_tab_rows"] = legacy_count
    plan["catalog_only_versions"] = sorted(
        {r["book_version_id"] for r in catalog} - {j["id"] for j in plan["jobs"]}
    )
    plan["processing_inventory"] = sorted(r["id"] for r in dest.members(dest.folders["processing"]))
    return dict(spreadsheet_id=dest.sheet, sheets=ids, plan=plan, requests=view_requests(ids, plan))


def exact_batch(cycle, keys):
    if not keys or len(keys) != len(set(keys)):
        raise ValueError("expected nonempty unique version IDs")
    pending = []
    jobs, allowed, pinned = read_scope(cycle.dest, cycle.allowed)
    if pinned is not None and set(keys) != {j["id"] for j in jobs if j["source"] in pinned}:
        raise ValueError("batch keys must match the complete pinned cohort")
    for key in keys:
        row = cycle.dest.get(STATE, key)
        if not row:
            pending.append([key, "missing"])
            continue
        j = read_state(row)
        if allowed is not None and j["source"] not in allowed:
            raise ValueError("batch outside authorized lane")
        if j["stage"] != "delivered":
            pending.append([key, j["stage"]])
            continue
        try:
            cycle.verify_catalog(j)
            with tempfile.TemporaryDirectory() as td:
                cycle.delivery_proof(j, Path(td))
        except (ValueError, OSError, RuntimeError, KeyError) as err:
            pending.append([key, str(err)])
    return {"complete": not pending, "expected": len(keys), "pending": pending}


def adopt(cycle, record):
    """Attach an independently read-back legacy recovery packet to precisely this book."""
    key = record["id"]
    row = cycle.dest.get(STATE, key)
    if not row:
        raise ValueError("recovery ID absent")
    j = read_state(row)
    _, allowed, _ = read_scope(cycle.dest, cycle.allowed)
    if allowed is not None and j["source"] not in allowed:
        raise ValueError("outside authorized lane")
    if j["stage"] != "blocked" or record["source"] != j["source"] or record["sha"] != j["sha"]:
        raise ValueError("blocked version/source mismatch")
    if record.get("verified_worker_state") not in (
        "completed",
        "failed",
        "released",
    ) or not record.get("owner_evidence_id"):
        raise ValueError("require native worker completion/release evidence; age is insufficient")
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        # A scoped coordinator/agent obtains the positively verified host receipt before import.
        cycle.dest.download(record["owner_evidence_id"], base / "ownership.json")
        witness = json.loads((base / "ownership.json").read_text(encoding="utf-8"))
        if any(
            witness.get(k) != record[k] for k in ("id", "source", "sha", "verified_worker_state")
        ) or not witness.get("native_reference"):
            raise ValueError("worker release receipt not bound to this version")
        stage = record["resume_stage"]
        if stage == "produce":
            cp = record["checkpoint"]
            if not cycle.dest.under(
                record["folder"], cycle.folders["processing"]
            ) or not cycle.dest.under(j["source"], record["folder"]):
                raise ValueError("recovery PDF not in verified processing folder")
            pdf = cycle.source(j, base)
            from pypdf import PdfReader

            pages = len(PdfReader(pdf).pages)
            j.update(checkpoint=cp, next_page=cp["next_page"], folder=record["folder"], pages=pages)
            archive = cycle.checkpoint_path(j, base)
            import zipfile

            with zipfile.ZipFile(archive) as z:
                proof = json.loads(z.read("progress.json"))
            if (
                proof.get("book_version_id") != key
                or proof.get("source_sha256") != j["sha"]
                or proof.get("next_page") != j["next_page"]
                or not proof.get("raw_blocks")
                or not 1 < j["next_page"] <= pages + 1
            ):
                raise ValueError("normalized checkpoint lacks prior page content or a valid cursor")
            if j["next_page"] == pages + 1:
                stage = "build"
        elif stage not in (
            "review",
            "qa",
            "register",
            "recover_catalog",
            "close",
            "build",
            "queued",
        ):
            raise ValueError("unknown recovery stage")
        elif stage != j.get("resume_stage") and stage != "recover_catalog":
            raise ValueError("cannot skip unverified stages")
    for field in ("external_owner", "worker", "op", "launched", "reason", "trigger"):
        j.pop(field, None)
    j.update(stage=stage, owner=cycle.controller, ownership_evidence=record["owner_evidence_id"])
    cycle.journal.restore(json.loads(row["record_json"]))
    cycle.journal.save(j, "recovery_evidence_verified")
    cycle.sync()


def doctor(dest, cfg):
    from book_pipeline import build_book

    root = Path(__file__).resolve().parents[1]
    pointer = dest.get(METHOD, "active_method") or {}
    result = dict(
        account_and_folders="read_back",
        method=pointer.get("package_version"),
        scope=cfg["allowed_source_ids"],
        host=cfg["hostname"],
        views=sheet_ids(dest),
        recovery="same bound host; watch or external supervisor must actually wake",
        next_wake_observed=False,
        unattended=False,
        ready_for_pdf=False,
        limitations=[],
    )
    try:
        active(dest, cfg)
        result["method_readback"] = True
    except (ValueError, TypeError, KeyError) as err:
        result["limitations"].append(str(err))
    native = cfg.get("dispatch_mode") == "dot_native_hybrid"
    if native:
        result["recovery"] = "Dot must wake independently and recover the same native task"
        result["limitations"].append(
            "verify Dot direct execution and native Cloud create/follow on isolated books"
        )
    exe = None if native else shutil.which(cfg["worker_command"][0])
    result["worker_executable"] = exe
    if exe:
        try:
            auth = subprocess.run(
                [exe, *cfg["worker_command"][1:], "login", "status"],
                capture_output=True,
                timeout=30,
            )
            result["cli_signed_in"] = auth.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            result["cli_signed_in"] = False
    try:
        with tempfile.TemporaryDirectory() as t:
            tmp = Path(t)
            fixtures = root / "tests" / "fixtures" / "v2"
            spec = json.loads((fixtures / "nonfa.json").read_text(encoding="utf-8"))
            book = build_book(spec, fixtures / "nonfa.pdf", tmp / "output", tmp / "internal")
            cmd = [
                "node",
                str(root / "tools" / "check_reading.mjs"),
                str(tmp / "output" / book["output_filenames"]["translation.fa.html"]),
                str(tmp / "proof"),
            ]
            subprocess.run(cmd, check=True, capture_output=True, timeout=120)
            result["local_browser_print"] = json.loads(
                (tmp / "proof" / "report.json").read_text(encoding="utf-8")
            )["engine"]
    except (OSError, ValueError, subprocess.SubprocessError) as err:
        result["limitations"].append("local browser/print probe failed: " + type(err).__name__)
    result["limitations"].append(
        "independent workers and separate recovery wake require an observed account fixture"
    )
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "command",
        choices=[
            "doctor",
            "plan",
            "apply",
            "rollback",
            "run",
            "watch",
            "batch",
            "adopt",
            "routes",
            "assign",
            "attach",
        ],
    )
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--book", help="stable book version ID for assign or attach")
    parser.add_argument("--task", help="native Codex Cloud task reference verified by Dot")
    parser.add_argument("--token", help="original reservation token for attach")
    parser.add_argument("--model", help="model ID read from native task settings")
    parser.add_argument("--effort", help="reasoning effort read from native task settings")
    parser.add_argument(
        "--file", type=Path, help="private migration plan, ID list or recovery packet"
    )
    parser.add_argument(
        "--budget", type=int, help="max steps per wake; default drains available work"
    )
    parser.add_argument("--interval", type=int, default=300, help="idle/recovery poll seconds")
    arg = parser.parse_args()
    cfg = json.loads(arg.config.read_text(encoding="utf-8"))
    if cfg["hostname"] != platform.node() or not Path(cfg["state_dir"]).is_absolute():
        raise ValueError("use the bound host and absolute private state directory")
    if cfg["allowed_source_ids"] != "all-in-library" and not isinstance(
        cfg["allowed_source_ids"], list
    ):
        raise ValueError("explicit library or file-ID scope required")
    if arg.interval < 1 or (arg.budget is not None and arg.budget < 1):
        raise ValueError("invalid capacity or interval")
    dest = GoogleDestination(cfg)
    dest.inspect(cfg)
    base = Path(cfg["state_dir"])
    if arg.command in ("plan", "apply", "rollback"):
        with coordinator_lock(base):
            if not arg.file:
                parser.error("--file required")
            if arg.command == "plan":
                plan = snapshot(dest, cfg)
                with arg.file.open("x", encoding="utf-8") as handle:
                    handle.write(encode(plan))
                print(
                    encode(
                        dict(
                            rows=plan["plan"]["legacy_rows"],
                            duplicates=plan["plan"]["duplicates"],
                            conflicts=plan["plan"]["conflicts"],
                            file=str(arg.file),
                        )
                    )
                )
                return
            plan = json.loads(arg.file.read_text(encoding="utf-8"))
            if (
                plan["spreadsheet_id"] != dest.sheet
                or cfg["allowed_source_ids"] != "all-in-library"
            ):
                raise ValueError("whole-workbook cutover requires matching dedicated library scope")
            if view_requests(plan["sheets"], plan["plan"]) != plan["requests"]:
                raise ValueError("migration request does not match preserved plan")
            if arg.command == "apply":
                if snapshot(dest, cfg) != plan:
                    raise ValueError("snapshot changed; generate a new plan")
            else:
                ids = sheet_ids(dest)
                expected = {
                    r["addSheet"]["properties"]["title"]: r["addSheet"]["properties"]["sheetId"]
                    for r in plan["requests"]["apply"]
                    if "addSheet" in r
                }
                if any(ids.get(k) != v for k, v in expected.items()) or (
                    ACTIVE in plan["sheets"] and ids.get(ARCHIVE) != plan["sheets"][ACTIVE]
                ):
                    raise ValueError("rollback targets changed")
            dest.sheets.batchUpdate(
                spreadsheetId=dest.sheet, body={"requests": plan["requests"][arg.command]}
            ).execute()
            print(encode(sheet_ids(dest)))
        return

    if arg.command == "doctor":
        print(encode(doctor(dest, cfg)))
        return
    if arg.command not in ("run", "watch"):
        active(dest, cfg)
    scope = cfg["allowed_source_ids"]
    mode = cfg.get("dispatch_mode", "bound_cli")
    if mode not in ("bound_cli", "dot_native_hybrid"):
        raise ValueError("unknown dispatch mode")
    routing = arg.command in ("routes", "assign", "attach")
    if routing and mode != "dot_native_hybrid":
        raise ValueError("native routing requires a verified Dot binding")
    if mode == "dot_native_hybrid" and arg.command in ("run", "watch"):
        raise ValueError("Dot owns this lane; use routes, assign and native Dot task follow-up")
    if arg.command in ("assign", "attach") and not arg.book:
        parser.error("--book required")
    if arg.command == "attach" and not (arg.task and arg.token):
        parser.error("--task and --token required")
    cycle = Cycle(
        base,
        dest,
        CodexWorker(cfg, {}) if arg.command in ("run", "watch") else None,
        cfg["controller"],
        None if scope == "all-in-library" else scope,
    )
    if routing:
        cycle.runbook_commit, _ = read_main()
        result = native_turn(
            cycle,
            arg.command,
            book=arg.book,
            task=arg.task,
            token=arg.token,
            model=arg.model,
            effort=arg.effort,
        )
        print(encode(dict(result, instructions_commit=cycle.runbook_commit)))
        return
    if arg.command in ("batch", "adopt"):
        if not arg.file:
            parser.error("--file required")
        data = json.loads(arg.file.read_text(encoding="utf-8"))
        if arg.command == "batch":
            print(encode(exact_batch(cycle, data)))
        else:
            with coordinator_lock(base):
                cycle.journal = Journal(base / "queue.sqlite")
                try:
                    adopt(cycle, data)
                finally:
                    cycle.journal.db.close()
        return

    def wake():
        dest.indices.clear()
        active(dest, cfg)
        cycle.runbook_commit, cycle.worker.instructions = read_main()
        return dict(cycle.turn(budget=arg.budget), instructions_commit=cycle.runbook_commit)

    serve(wake, arg.command == "watch", arg.interval, arg.budget)


def serve(wake, watch, interval, budget=None):
    previous = None
    while True:
        try:
            result = wake()
        except Busy:
            result = {"outcome": "overlap", "steps": 0}
        except RunbookUnavailable as err:
            if not watch:
                raise
            result = {"outcome": "instructions_unavailable", "reason": str(err), "steps": 0}
        except Exception as err:
            status = getattr(getattr(err, "resp", None), "status", None)
            if not watch or (
                status not in (408, 429, 500, 502, 503, 504)
                and not isinstance(err, (TimeoutError, ConnectionError))
            ):
                raise
            result = {
                "outcome": "destination_temporarily_unavailable",
                "steps": 0,
                "status": status,
            }

        if result != previous or result.get("text_checkpoints") or result.get("delivered"):
            print(encode(result), flush=True)
        previous = result
        if not watch:
            break
        if not budget or result["steps"] < budget:
            time.sleep(interval)


if __name__ == "__main__":
    main()
