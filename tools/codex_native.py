"""Offline transition verifier for an agent using native tools. No connector credentials.

The trusted controller obtains fresh platform evidence and performs all remote calls.
Only persisted, read-back intentions may be executed. This module cannot grant a lease.
"""

import argparse
from copy import deepcopy
import hashlib
import re
import shutil
import tempfile
import uuid
from pathlib import Path

from pypdf import PdfReader
from book_pipeline import build_book
from checkpoint import describe
from codex_install import ROOT, pin, read
from codex_worker import ranges
from cycle_destination import ROLES
from cycle_migration import file_id
from cycle_store import digest, encode
from delivery_proof import verify_files
from library_cycle import extract, pack
from profiles import resolve
from scheduled_support import catalog, mapping_records, parse_mapping
from workspace_map import normalize, titles

MODE = "codex_native_connector"
REQUIRED = {
    "drive_list",
    "drive_download",
    "drive_upload",
    "drive_move",
    "sheets_read",
    "sheets_write",
    "python",
    "files",
}
FINAL = {"delivered", "partial_delivery"}


def require(test, reason):
    if not test:
        raise ValueError(reason)


def checksum(value):
    return hashlib.sha256(encode(value).encode()).hexdigest()


def select(probes):
    available = {k for k, v in probes.items() if v is True}
    native = REQUIRED <= available
    bound = {"adc", "codex_cli", "persistent_host", "python"} <= available
    return dict(
        mode=MODE if native else "codex_scheduled_worker" if bound else "observe",
        native_missing=sorted(REQUIRED - available),
        automations="automations" in available,
        independent="independent_roles" in available,
        print_ready="persian_a4" in available,
        ownership_required=native,
    )


def native_plan(config):
    from codex_install import schema_requests, FOLDER, SHEET

    scope = normalize(config["workspace"])
    resources = config["resources"]
    for key in [
        scope["root_id"],
        *scope["folders"].values(),
        scope["partial"],
        scope["receipts"],
        scope["spreadsheet_id"],
    ]:
        meta = resources[key]
        parents = [scope["library_id"] if key == scope["root_id"] else scope["root_id"]]
        if key == scope["partial"]:
            parents.append(scope["folders"]["output"])
        mime = SHEET if key == scope["spreadsheet_id"] else FOLDER
        require(
            meta["id"] == key
            and meta["parents"] in [[p] for p in parents]
            and meta["mimeType"] == mime
            and meta["ownedByMe"] is True
            and not meta["trashed"]
            and meta["capabilities"]["canEdit"] is True,
            "unverified resource",
        )
    tabs = read(ROOT / "templates/sheets.schema.json")["tabs"]
    existing = {t["title"]: t for t in config["tabs"]}
    aliases = titles(tabs, existing, scope["tab_titles"])
    require(
        config["sheet"] == scope["spreadsheet_id"]
        and set(aliases.values()).intersection(existing) <= set(config["rows"]),
        "incomplete workbook snapshot",
    )
    return dict(
        aliases=aliases,
        backup_required=True,
        requests=schema_requests(tabs, aliases, existing, config["rows"]),
    )


def schedule(state):
    interval = state["options"]["watchdog_interval_minutes"]
    anchors = {
        k: state[k] for k in ("installation", "worker", "principal", "pin", "scope")
    }
    return dict(
        title="Library " + state["installation"],
        timing_mode="exact_schedule",
        schedule=f"BEGIN:VEVENT\nRRULE:FREQ=MINUTELY;INTERVAL={interval}\nEND:VEVENT",
        prompt=(ROOT / "prompts/NATIVE-WAKE-FA.txt").read_text(encoding="utf-8")
        + "\n"
        + encode(anchors),
    )


def initialize(config, release, numbers):
    scope = normalize(config["workspace"])
    opts = dict(read(ROOT / "templates/codex.json"), **config.get("options", {}))
    opts.update(execution_mode=MODE, dispatch_mode=MODE, host_mode="ephemeral_host")
    opts.pop("worker_command", None)
    require(
        opts["on_empty"] in ("monitor", "stop") and type(opts["allow_partial"]) is bool,
        "invalid policy",
    )
    require(
        all(
            type(opts[k]) is int and opts[k] > 0
            for k in (
                "processors",
                "watchdog_interval_minutes",
                "pages_per_chunk",
                "reserve_seconds",
                "max_seconds",
            )
        ),
        "invalid capacity",
    )
    resolve(opts)
    require(
        config.get("worker") and config.get("principal"),
        "verified worker and principal required",
    )
    return dict(
        installation=uuid.uuid4().hex,
        worker=config["worker"],
        principal=config["principal"],
        scope=scope,
        pin=release,
        options=opts,
        mapping=mapping_records([], numbers),
        sequence=0,
        epoch=0,
        owner=None,
        jobs={},
        pending=None,
    )


def authorize(state, obs):
    """Check consistency of live attestations, never infer exclusivity from stored data."""
    require(obs.get("state_sha256") == checksum(state), "stale or divergent state")
    for k in ("installation", "worker", "principal"):
        require(obs.get(k) == state[k], "foreign " + k)
    require(normalize(obs["workspace"]) == state["scope"], "workspace changed")
    grant = obs.get("grant", {})
    if not (
        grant.get("kind") in ("serialized_host", "fenced_gateway")
        and grant.get("exclusive") is True
        and grant.get("valid") is True
        and grant.get("owner")
        and type(grant.get("epoch")) is int
        and grant.get("installation") == state["installation"]
        and grant.get("evidence")
    ):
        return False
    if grant["kind"] == "fenced_gateway":
        from datetime import datetime, timezone

        if not grant.get("expires_at") or datetime.fromisoformat(
            grant["expires_at"]
        ) <= datetime.now(timezone.utc):
            return False
    if grant["epoch"] == state["epoch"]:
        return state["owner"] == grant["owner"]
    if grant["epoch"] < state["epoch"] or grant.get("previous_stopped") is not True:
        return False
    state.update(owner=grant["owner"], epoch=grant["epoch"])
    return True


def discover(state, obs):
    require(obs.get("complete_listing") is True, "incomplete inventory")
    for item in obs["inbox"]:
        if not item["name"].lower().endswith(".pdf"):
            continue
        sha = item["sha256"]
        require(
            item["parent"] == state["scope"]["folders"]["inbox"]
            and item["id"]
            and re.fullmatch("[a-f0-9]{64}", sha),
            "unverified source",
        )
        key = "v-" + sha[:16]
        if key in state["jobs"]:
            require(state["jobs"][key]["sha"] == sha, "version collision")
            continue
        require(
            not any(
                j["source"] == item["id"] and j["stage"] not in FINAL
                for j in state["jobs"].values()
            ),
            "source changed",
        )
        state["jobs"][key] = dict(
            id=key,
            source=item["id"],
            sha=sha,
            stage="intake",
            next_page=1,
            run_id=uuid.uuid4().hex,
            instructions_commit=state["pin"]["commit"],
            catalog_number=parse_mapping(state["mapping"]).get((item["id"], sha)),
        )


def reopen(job, archive, target):
    cp = job["checkpoint"]
    require(digest(archive) == cp["sha256"], "recovery_failed: checkpoint hash")
    extract(archive, target)
    meta = read(target / "checkpoint.json")
    checked = describe(dict(job, op=meta["working_version"]), target)
    for k in (
        "source_id",
        "source_sha256",
        "run_id",
        "book_version_id",
        "instructions_commit",
        "content_sha256",
        "completed",
        "incomplete",
        "blank",
        "next_page",
        "glossary",
        "structure",
    ):
        require(meta[k] == checked[k], "recovery_failed: " + k)
    require(meta["next_page"] == cp["next_page"], "checkpoint cursor")
    return meta


def seal(state, folder):
    pending = state["pending"]
    job = state["jobs"][pending["book"]]
    require(pending["action"] == "produce", "no production intent")
    payload = folder / "payload"
    require(not any(p.is_symlink() for p in payload.rglob("*")), "symlink")
    meta = describe(dict(job, op=pending["event_id"]), payload)
    require(
        job["next_page"] < meta["next_page"] <= pending["end_page"] + 1,
        "invalid page advance",
    )
    if job.get("checkpoint"):
        with tempfile.TemporaryDirectory() as tmp:
            reopen(job, folder / "previous.zip", Path(tmp))
            prior = read(Path(tmp) / "progress.json")
            current = read(payload / "progress.json")
            require(prior["policy"] == current["policy"], "changed language policy")
            for key in ("raw_blocks", "translation", "page_exceptions"):
                prefix = prior.get(key, [])
                require(
                    current.get(key, [])[: len(prefix)] == prefix,
                    "changed verified prefix",
                )
    (payload / "checkpoint.json").write_text(encode(meta), encoding="utf-8")
    archive = folder / "upload.zip"
    pack(payload, archive)
    return dict(
        sha256=digest(archive),
        next_page=meta["next_page"],
        event_id=pending["event_id"],
    )


def build(job, folder):
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp)
        reopen(job, folder / "previous.zip", target)
        pdf = target / ".source.pdf"
        require(digest(folder / "source.pdf") == job["sha"], "changed source")
        shutil.copyfile(folder / "source.pdf", pdf)
        spec = read(target / "spec.json")
        require(spec["book_version_id"] == job["id"], "wrong spec")
        for gap in job["gaps"]:
            spec.setdefault("limitations", []).append(
                f"صفحه {gap['page']} — {gap['reason']}"
            )
        record = build_book(spec, pdf, folder / "outputs", folder / "private")
    hashes = {
        role: record["hashes"][name]
        for role, name in record["output_filenames"].items()
    }
    record["current_artifact_revision"] = checksum(hashes)
    return record


def artifacts(job, folder):
    record = job["record"]
    paths = {}
    require(
        {p.name for p in (folder / "outputs").iterdir()}
        == set(record["output_filenames"].values()),
        "unexpected delivery inventory",
    )
    for role, name in record["output_filenames"].items():
        require(Path(name).name == name and role in ROLES, "invalid output")
        path = folder / "outputs" / name
        require(digest(path) == job["hashes"][role], "changed artifact")
        paths[role] = path
    return paths


def verify(job, folder):
    verify_files(
        job["sha"],
        job["id"],
        job["record"],
        artifacts(job, folder),
        job["review"],
        job["qa"],
        folder / "qa",
    )


def receipt(job):
    return dict(
        book_version_id=job["id"],
        run_id=job["run_id"],
        source=job["source"],
        source_sha256=job["sha"],
        revision=job["revision"],
        hashes=job["hashes"],
        catalog_number=job.get("catalog_number"),
        gaps=job["gaps"],
        status="partial_delivery" if job["gaps"] else "delivered",
        folder_id=job["folder"],
        links=job["links"],
        review_sha256=checksum(job["review"]),
        qa_sha256=checksum(job["qa"]),
    )


def acknowledge(state, ack, folder):
    p = state["pending"]
    j = state["jobs"][p["book"]]
    action = p["action"]
    scope = state["scope"]
    require(
        ack["event_id"] == p["event_id"] and ack["readback"] is True,
        "unconfirmed operation",
    )
    if action == "intake":
        pdf = folder / "source.pdf"
        require(
            ack["source"] == j["source"]
            and digest(pdf) == j["sha"]
            and ack["folder"]
            and ack["parent"] == scope["folders"]["processing"],
            "intake mismatch",
        )
        pages = len(PdfReader(pdf).pages)
        require(pages > 0, "empty PDF")
        j.update(stage="produce", pages=pages, folder=ack["folder"])
    elif action == "produce":
        cp = ack["checkpoint"]
        require(
            cp["id"] and cp["parent"] == scope["folders"]["system"],
            "foreign checkpoint",
        )
        with tempfile.TemporaryDirectory() as tmp:
            meta = reopen(dict(j, checkpoint=cp), folder / "readback.zip", Path(tmp))
            require(
                meta["working_version"] == p["event_id"]
                and j["next_page"] < meta["next_page"] <= p["end_page"] + 1,
                "wrong operation",
            )
            # Verify the prefix again after transfer or a lost response.
            if j.get("checkpoint"):
                with tempfile.TemporaryDirectory() as prev:
                    reopen(j, folder / "previous.zip", Path(prev))
                    old = read(Path(prev) / "progress.json")
                    new = read(Path(tmp) / "progress.json")
                    require(old["policy"] == new["policy"], "changed policy")
                    for field in ("raw_blocks", "translation", "page_exceptions"):
                        prefix = old.get(field, [])
                        require(
                            new.get(field, [])[: len(prefix)] == prefix, "lost content"
                        )
        j.update(
            checkpoint=cp,
            next_page=meta["next_page"],
            gaps=meta["incomplete"],
            last_text_at=meta["content_at"],
            recovery_state="recoverable",
        )
        if j["next_page"] > j["pages"]:
            j["stage"] = (
                "blocked"
                if j["gaps"] and not state["options"]["allow_partial"]
                else "build"
            )
    elif action == "build":
        record = ack["record"]
        hashes = {
            role: record["hashes"][name]
            for role, name in record["output_filenames"].items()
        }
        require(
            record["book_version_id"] == j["id"]
            and hashes["original.pdf"] == j["sha"]
            and record["current_artifact_revision"] == checksum(hashes),
            "artifact revision mismatch",
        )
        require(
            [x for x in record.get("page_exceptions", []) if x.get("kind") != "blank"]
            == j["gaps"],
            "changed gap list",
        )
        j.update(
            stage="review", record=record, revision=checksum(hashes), hashes=hashes
        )
        artifacts(j, folder)
    elif action in ("review", "qa"):
        r = ack["report"]
        require(
            r["worker_ref"]
            and r["worker_ref"]
            not in (state["owner"], j.get("review", {}).get("worker_ref"))
            and r["book_version_id"] == j["id"]
            and r["revision"] == j["revision"]
            and r["hashes"] == j["hashes"]
            and r["scope"]
            and r["evidence"],
            "unbound role",
        )
        if r["verdict"] == "hold":
            j.update(stage="blocked", finding=r)
        else:
            require(
                r["verdict"] in ("pass", "pass_with_limitations"), "invalid verdict"
            )
            if j["gaps"]:
                require(
                    r["verdict"] == "pass_with_limitations"
                    and r["accepted_gaps"] == j["gaps"],
                    "gaps not accepted",
                )
            j[action] = r
            j["stage"] = "qa" if action == "review" else "delivery_pending"
            if action == "qa":
                verify(j, folder)
    elif action == "delivery_pending":
        require(
            ack["folder"] == j["folder"]
            and ack["parent"] == p["destination"]
            and set(ack["links"]) == set(j["hashes"])
            and file_id(ack["links"]["original.pdf"]) == j["source"],
            "delivery mismatch",
        )
        require(
            all(
                link.startswith("https://drive.google.com/") and file_id(link)
                for link in ack["links"].values()
            ),
            "invalid links",
        )
        verify(j, folder)
        j.update(stage="register", links=ack["links"])
    elif action == "register":
        require(
            ack["sheet"] == scope["spreadsheet_id"]
            and ack["parent"] == scope["receipts"]
            and ack["receipt_id"]
            and ack["receipt"] == receipt(j)
            and ack["catalog"] == receipt(j),
            "receipt or registration mismatch",
        )
        j.update(
            stage=receipt(j)["status"],
            receipt=ack["receipt"],
            receipt_id=ack["receipt_id"],
        )
    else:
        raise ValueError("unknown action")
    state["pending"] = None


def transition(snapshot, obs, folder):
    state = deepcopy(snapshot)
    if obs.get("unreconciled"):
        return dict(
            action="observe",
            reason="reconcile orphan resources first",
            stop_schedule=False,
        )
    if not authorize(state, obs):
        return dict(
            action="observe", reason="no verified exclusive owner", stop_schedule=False
        )
    pending = state.get("pending")
    if pending:
        job = state["jobs"][pending["book"]]
        require(
            pending["sheet"] == state["scope"]["spreadsheet_id"]
            and pending["action"] == job["stage"],
            "invalid pending scope",
        )
        if pending["action"] == "delivery_pending":
            require(
                pending["destination"]
                == (
                    state["scope"]["partial"]
                    if job["gaps"]
                    else state["scope"]["folders"]["output"]
                ),
                "foreign delivery destination",
            )
    if obs.get("ack"):
        require(state["pending"], "unsolicited acknowledgment")
        acknowledge(state, obs["ack"], folder)
    if obs.get("mapping") is not None:
        state["mapping"] = mapping_records(
            state["mapping"], parse_mapping(obs["mapping"])
        )
    discover(state, obs)
    if not state["pending"]:
        jobs = [
            j for j in state["jobs"].values() if j["stage"] not in FINAL | {"blocked"}
        ]
        if jobs:
            j = min(jobs, key=lambda j: j["stage"] == "intake")
            p = dict(
                action=j["stage"],
                book=j["id"],
                event_id=f"{state['installation']}:{state['sequence']+1}",
                sheet=state["scope"]["spreadsheet_id"],
            )
            if j["stage"] == "produce":
                opts = resolve(state["options"], capacity=obs.get("capacity", 1))
                p["end_page"] = min(
                    j["pages"], j["next_page"] + opts["pages_per_chunk"] - 1
                )
                p["ranges"] = ranges(j["next_page"], p["end_page"], opts["processors"])
            if j["stage"] == "delivery_pending":
                p["destination"] = (
                    state["scope"]["partial"]
                    if j["gaps"]
                    else state["scope"]["folders"]["output"]
                )
            if j["stage"] == "register":
                p["receipt"] = receipt(j)
            state["pending"] = p
    if state != snapshot:
        state["sequence"] += 1
    drained = not obs.get("unreconciled") and all(
        j["stage"] in FINAL for j in state["jobs"].values()
    )
    return dict(
        action=(
            "persist_before_execution"
            if state != snapshot
            else "reconcile" if state["pending"] else "observe"
        ),
        state=state,
        state_sha256=checksum(state),
        stop_schedule=drained
        and not state["pending"]
        and state["options"]["on_empty"] == "stop",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "command",
        choices=[
            "select",
            "plan",
            "schedule",
            "init",
            "step",
            "seal",
            "build",
            "recover",
        ],
    )
    parser.add_argument("input", type=Path)
    parser.add_argument("--observation", type=Path)
    parser.add_argument("--files", type=Path, default=Path.cwd())
    parser.add_argument("--mapping", type=Path)
    args = parser.parse_args()
    data = read(args.input)
    if args.command == "select":
        result = select(data)
    elif args.command == "plan":
        result = native_plan(data)
    elif args.command == "init":
        result = initialize(
            data, pin(data.get("pin")), catalog(args.mapping) if args.mapping else {}
        )
        result = dict(state=result, state_sha256=checksum(result))
    else:
        pin(data["pin"])
        if args.command == "schedule":
            result = schedule(data)
        elif args.command == "step":
            result = transition(data, read(args.observation), args.files)
        else:
            job = data["jobs"][data["pending"]["book"]]
            if args.command == "seal":
                result = seal(data, args.files)
            elif args.command == "build":
                result = build(job, args.files)
            else:
                result = reopen(
                    job, args.files / "previous.zip", args.files / "recovered"
                )
    print(encode(result))
