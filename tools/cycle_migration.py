"""Plan a non-destructive, same-workbook cutover. Execute only an explicitly reviewed plan."""

from __future__ import annotations

from collections import defaultdict
import hashlib
import re
from urllib.parse import parse_qs, urlparse

from cycle_destination import PARTIAL, ACTIVE, DELIVERED, STATE, STATE_FIELDS
from cycle_store import encode

ARCHIVE = "صف پردازش پیش از ۲٫۳"


def visible_cursor(job):
    """A placeholder cursor from the importer is never a restart instruction."""
    if job["stage"] in ("blocked", "recover_catalog") and not job.get("checkpoint"):
        return job.get("verified_resume_page") or ""
    return job.get("next_page", 1)


def file_id(url):
    if not url:
        return None
    if url.startswith("fixture://"):
        return url.split("://", 1)[1]
    if "/" not in url and "?" not in url:
        return url
    u = urlparse(url)
    if u.scheme != "https" or u.hostname not in ("drive.google.com", "docs.google.com"):
        return None
    return (
        re.search(r"/(?:folders|d)/([^/]+)", u.path).group(1)
        if re.search(r"/(?:folders|d)/([^/]+)", u.path)
        else parse_qs(u.query).get("id", [None])[0]
    )


def prepare(queue, runs, catalog, source_info, controller, normalized=()):
    """source_info is a readback by stable file ID. Never derive identity from titles or row numbers."""
    by_file, books, by_version = defaultdict(list), defaultdict(list), defaultdict(list)
    for row in runs:
        by_file[row.get("input_file_id")].append(row)
    for row in catalog:
        books[row.get("book_version_id")].append(row)
    for row in normalized:
        by_version[row["id"]].append(row)
    result, conflicts, duplicates, unresolved = {}, [], [], []
    for q in queue:
        file = q.get("شناسهٔ PDF اصلی") or q.get("input_file_id")
        if not file:
            fingerprint = hashlib.sha256(encode(q).encode()).hexdigest()
            unresolved.append(fingerprint)
            file = "unresolved-" + fingerprint
        info = source_info.get(file, {})
        sha = info.get("sha256Checksum")
        matching = [
            r for r in by_file[file] if not r.get("input_sha256") or r["input_sha256"] == sha
        ]
        versions = {r["book_version_id"] for r in matching if r.get("book_version_id")}
        if q.get("book_version_id"):
            versions.add(q["book_version_id"])
        key = (
            next(iter(versions))
            if len(versions) == 1
            else "v-" + (sha or hashlib.sha256(file.encode()).hexdigest())[:16]
        )
        stage, reason = "blocked", "verify source version, existing worker and checkpoint"
        j = dict(
            id=key,
            source=file,
            sha=sha or "unverified-" + file,
            owner=controller,
            source_name=info.get("name", file),
            next_page=1,
            stage=stage,
            sequence=1,
            updated=q.get("زمان به‌روزرسانی") or "legacy",
            last_event="migration_staged",
            legacy_status=q.get("وضعیت", ""),
            legacy_queue_number=q.get("شمارهٔ صف", ""),
            trigger=reason,
            reason=reason,
        )
        if key in result:
            duplicates.append(dict(version=key, files=[result[key]["source"], file]))
            if file != result[key]["source"] or result[key]["sha"] != j["sha"]:
                conflicts.append(key)
                result[key].update(
                    stage="blocked",
                    reason="conflicting legacy identities",
                    trigger="resolve source IDs",
                )
            continue
        result[key] = j
        if not sha or len(versions) > 1 or len(books[key]) > 1 or len(by_version[key]) > 1:
            conflicts.append(key)
            continue
        if by_version[key]:
            prior = by_version[key][0]
            if prior["source"] != file or prior["sha"] != sha:
                conflicts.append(key)
                continue
            # Only earlier authoritative coordinator snapshots, never a delivery label.
            j.update(prior)
            continue
        if len(matching) > 1:
            j.update(
                reason="multiple run attempts", trigger="reconcile version, revision and worker"
            )
            conflicts.append(key)
            continue
        run = matching[0] if matching else {}
        book = books[key][0] if books[key] else {}
        j["run_id"] = "cycle-" + key
        j["legacy_run_id"] = run.get("run_id")
        folder = file_id(book.get("folder_url") or q.get("پوشهٔ کار/خروجی"))
        checkpoint = run.get("checkpoint_url")
        if checkpoint:
            j["recovery_reference"] = checkpoint
        j["legacy"] = dict(
            folder=folder,
            checkpoint=checkpoint,
            stage=run.get("stage"),
            revision=run.get("artifact_revision") or book.get("current_artifact_revision"),
            worker=run.get("worker_task_or_session_reference") or run.get("owner"),
            verified_state=run.get("worker_verified_state"),
            next_action=run.get("next_action") or q.get("نقطهٔ ادامه"),
            review=run.get("review_report_url_or_id"),
            qa=run.get("qa_report_url_or_id"),
        )
        if (
            book
            and folder
            and (
                book.get("quality_status", "").lower().startswith(("ready", "delivered"))
                or "تحویل" in j["legacy_status"]
            )
        ):
            j.update(
                stage="recover_catalog",
                reason="open existing artifacts and complete evidence/links",
                trigger="verify destination proof",
            )
        elif checkpoint:
            j.update(
                resume_stage="produce",
                reason="legacy checkpoint",
                trigger="verify owner and import checkpoint",
                external_owner=j["legacy"]["worker"] or "unknown",
            )
        elif not run and j["legacy_status"] in ("queued", "در صف") and info.get("in_inbox"):
            j.update(stage="queued", reason="", trigger="")
        else:
            j["external_owner"] = j["legacy"]["worker"] or "unknown"
    # Same bytes across source IDs must not schedule duplicate work.
    first = {}
    for key, j in result.items():
        sha = j["sha"]
        if sha in first:
            conflicts.extend([first[sha], key])
            duplicates.append(dict(version=key, same_bytes_as=first[sha]))
        first[sha] = key
    for key in set(conflicts):
        result[key].update(
            stage="blocked",
            identity_conflict=True,
            reason="legacy identity conflict",
            trigger="reconcile stable versions and file evidence",
        )
    return dict(
        jobs=list(result.values()),
        duplicates=duplicates,
        conflicts=sorted(set(conflicts)),
        archive=ARCHIVE,
        legacy_rows=len(queue),
        unresolved=unresolved,
    )


def rename(sheet_id, title):
    return {
        "updateSheetProperties": {
            "properties": {"sheetId": sheet_id, "title": title},
            "fields": "title",
        }
    }


def write_rows(sheet_id, rows):
    return {
        "updateCells": {
            "start": {"sheetId": sheet_id, "rowIndex": 0, "columnIndex": 0},
            "rows": [
                {
                    "values": [
                        {"userEnteredValue": v if isinstance(v, dict) else {"stringValue": str(v)}}
                        for v in row
                    ]
                }
                for row in rows
            ],
            "fields": "userEnteredValue",
        }
    }


def view_requests(sheets, plan):
    """One native atomic batch; rollback only renames tabs and retains all new evidence."""
    if any(t in sheets for t in (STATE, DELIVERED, PARTIAL, ARCHIVE)):
        raise ValueError("views already exist or a migration is staged; inspect by sheet ID")
    if len({j["id"] for j in plan["jobs"]}) != len(plan["jobs"]):
        raise ValueError("duplicate canonical row identity")
    next_id = max([0, *sheets.values()]) + 1
    if next_id + 4 >= 2**31:
        next_id = next(
            i
            for i in range(1, len(sheets) * 4 + 6)
            if not set(range(i, i + 4)) & set(sheets.values())
        )
    apply, rollback = [], []
    if ACTIVE in sheets:
        apply.append(rename(sheets[ACTIVE], ARCHIVE))
    for idx, title in enumerate((STATE, ACTIVE, DELIVERED, PARTIAL)):
        sid = next_id + idx
        apply.append(
            {
                "addSheet": {
                    "properties": {
                        "sheetId": sid,
                        "title": title,
                        "rightToLeft": True,
                        "gridProperties": {
                            "rowCount": max(1000, len(plan["jobs"]) + 501),
                            "columnCount": 26,
                            "frozenRowCount": 1,
                        },
                    }
                }
            }
        )
        if title == STATE:
            rows = [STATE_FIELDS]
            for j in plan["jobs"]:
                cp = j.get("checkpoint") or {}
                rows.append(
                    [
                        j["id"],
                        j["source"],
                        j["stage"],
                        visible_cursor(j),
                        j.get("external_owner") or j.get("worker") or j["owner"],
                        cp.get("id") or j.get("recovery_reference", ""),
                        j.get("trigger") or j["stage"],
                        j["updated"],
                        j.get("source_name", ""),
                        "",
                        "",
                        "",
                        "",
                        "",
                        j.get("revision", ""),
                        encode(j),
                    ]
                )
        else:
            rows = [STATE_FIELDS[:-1], [{"formulaValue": view_formula(title)}]]
        apply.append(write_rows(sid, rows))
        retired = title + " (۲٫۳)"
        rollback.append(rename(sid, retired if retired not in sheets else f"{retired} {sid}"))
    if ACTIVE in sheets:
        rollback.append(rename(sheets[ACTIVE], ACTIVE))
    return dict(apply=apply, rollback=rollback)


def view_formula(title):
    column = f"'{STATE}'!C2:C"
    predicate = {
        ACTIVE: f'{column}<>"delivered",{column}<>"partial_delivery"',
        DELIVERED: f'{column}="delivered"',
        PARTIAL: f'{column}="partial_delivery"',
    }[title]
    return f'=IFNA(FILTER(\'{STATE}\'!A2:O,\'{STATE}\'!A2:A<>"",{predicate}),"")'
