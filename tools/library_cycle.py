"""Run one productive turn. Same state machine for the Google adapter and isolated tests."""

from __future__ import annotations

import checkpoint
import time
from datetime import datetime
import hashlib
import json
import os
import shutil
import tempfile
import zipfile
from pathlib import Path

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from book_pipeline import build_book
from cycle_destination import CATALOG, EVENTS, REVIEWS, ROLES, RUNS, STATE
from cycle_store import Journal, coordinator_lock, digest, encode, stamp
from cycle_migration import file_id, visible_cursor
from batch_scope import read_scope


class Unavailable(Exception):
    """Known service/host limitation. Keep the same operation for a later wake."""


class HostUnavailable(Unavailable):
    """Observed loss of this shared worker environment. Other stages can still run."""


class Hold(ValueError):
    """A book-specific conflict or incomplete evidence."""


def extract(archive, target):
    with zipfile.ZipFile(archive) as z:
        names = set()
        for item in z.infolist():
            dest = (target / item.filename).resolve()
            if not dest.is_relative_to(target.resolve()) or dest in names:
                raise Hold("invalid checkpoint member")
            names.add(dest)
        z.extractall(target)


def pack(folder, path):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(folder.rglob("*")):
            if p.is_symlink():
                raise Hold("symlink in result")
            if p.is_file():
                z.write(p, p.relative_to(folder))


class Cycle:
    def __init__(self, base, dest, worker, controller, allowed=None):
        self.base, self.dest, self.worker, self.controller = (
            Path(base),
            dest,
            worker,
            controller,
        )
        self.folders = dest.folders
        self.runbook_commit = None
        self.options = {}
        self.numbers = {}
        self.deadline = None
        self.allowed = None if allowed is None else frozenset(allowed)
        self.bound_sources = self.allowed

    def sync(self):
        for seq, payload in self.journal.db.execute(
            "SELECT seq,payload FROM events WHERE synced=0 ORDER BY seq"
        ):
            j = json.loads(payload)
            if self.allowed is not None and j["source"] not in self.allowed:
                raise ValueError("pending journal event outside authorized batch")
            key, stage = j["id"], j["stage"]
            rid = j.get("run_id") or "cycle-" + key
            eid = f"{rid}:{j['sequence']}"
            cp = j.get("checkpoint") or {}
            action = j.get("reason") or stage
            route = j.get("dot_assignment") or {}
            worker = (
                j.get("external_owner")
                or j.get("worker")
                or route.get("task_ref")
                or self.controller
            )
            changes = []

            def project(tab, row):
                changes.append((tab, row))

            project(
                EVENTS,
                dict(
                    event_id=eid,
                    book_version_id=key,
                    run_id=rid,
                    occurred_at=j["updated"],
                    timezone="UTC",
                    actor=self.controller,
                    role="coordinator",
                    event_type=j["last_event"],
                    stage=stage,
                    result=action,
                    artifact_revision=j.get("revision", ""),
                    evidence_or_checkpoint=encode(
                        dict(
                            cp or {"source": j["source"]},
                            **(
                                {"instructions_commit": j["instructions_commit"]}
                                if j.get("instructions_commit")
                                else {}
                            ),
                        )
                    ),
                    next_action=j.get("trigger") or action,
                ),
            )
            project(
                RUNS,
                dict(
                    run_id=rid,
                    book_version_id=key,
                    input_file_id=j["source"],
                    input_sha256=j["sha"],
                    stage=stage,
                    owner=worker,
                    checkpoint_url=(
                        self.dest.url(cp["id"])
                        if cp
                        else j.get("recovery_reference", "")
                    ),
                    next_action=j.get("trigger") or action,
                    last_progress_at=j.get("last_text_at", ""),
                    artifact_revision=j.get("revision", ""),
                    worker_task_or_session_reference=worker,
                    last_event_id=eid,
                ),
            )
            remote = self.dest.get(STATE, key)
            if (
                not remote
                or json.loads(remote["record_json"])["sequence"] <= j["sequence"]
            ):
                visible = {}
                if stage in ("close", "delivered", "partial_delivery"):
                    catalog = self.dest.get(CATALOG, key) or {}
                    visible = {
                        k: catalog[k]
                        for k in ("folder_url", *ROLES.values())
                        if catalog.get(k)
                    }
                    visible["title"] = (
                        catalog.get("title_fa") or catalog.get("title_original") or key
                    )
                else:
                    visible["title"] = j.get("source_name", key)
                project(
                    STATE,
                    dict(
                        book_version_id=key,
                        input_file_id=j["source"],
                        stage=stage,
                        next_page=visible_cursor(j),
                        worker_reference=worker,
                        checkpoint=cp.get("id") or j.get("recovery_reference", ""),
                        next_action=j.get("trigger") or action,
                        updated=j["updated"],
                        revision=j.get("revision", ""),
                        record_json=payload,
                        **visible,
                    ),
                )
            if self.options and hasattr(self.dest, "project"):
                self.dest.project(changes)
            else:
                for tab, row in changes:
                    self.dest.upsert(tab, row)
            with self.journal.db:
                self.journal.db.execute(
                    "UPDATE events SET synced=1 WHERE seq=?", (seq,)
                )

    def discover(self):
        for item in self.dest.members(self.folders["inbox"]):
            if self.allowed is not None and item["id"] not in self.allowed:
                continue
            if item.get("folder") or not item["name"].lower().endswith(".pdf"):
                continue
            sha = item.get("sha256Checksum")
            if not sha:
                with tempfile.TemporaryDirectory() as tmp:
                    p = Path(tmp) / "source.pdf"
                    self.dest.download(item["id"], p)
                    sha = digest(p)
            if self.journal.by_hash(sha):
                continue
            existing = self.journal.db.execute(
                "SELECT id FROM jobs WHERE source=? AND stage NOT IN ('delivered','partial_delivery')",
                (item["id"],),
            ).fetchone()
            if existing:
                # The old source changed in place. Never use its old checkpoint for new bytes.
                prior = self.journal.get(existing[0])
                self.hold(
                    prior, "source changed in place", "verify old version independently"
                )
            key = "v-" + sha[:16]
            if self.journal.get(key):
                raise ValueError("version ID collision")
            self.journal.save(
                dict(
                    id=key,
                    source=item["id"],
                    sha=sha,
                    source_name=item["name"],
                    stage="queued",
                    next_page=1,
                    owner=self.controller,
                ),
                "discovered",
            )

    def reconcile_processing(self):
        # A legacy move or an interrupted older installation can leave a PDF off the queue.
        known = {
            j.get("folder")
            for (payload,) in self.journal.db.execute("SELECT payload FROM jobs")
            if (j := json.loads(payload))
        }
        history = None
        for work in self.dest.members(self.folders["processing"]):
            if work["id"] in known:
                continue
            inputs = self.dest.members(work["id"]) if work.get("folder") else (work,)
            for item in inputs:
                if item.get("folder") or not item["name"].lower().endswith(".pdf"):
                    continue
                sha = item.get("sha256Checksum")
                if not sha:
                    with tempfile.TemporaryDirectory() as tmp:
                        pdf = Path(tmp) / "source.pdf"
                        self.dest.download(item["id"], pdf)
                        sha = digest(pdf)
                if self.journal.by_hash(sha):
                    continue
                if history is None:
                    history = list(self.dest.rows(RUNS))
                matches = [
                    r
                    for r in history
                    if r.get("input_sha256") == sha
                    or r.get("input_file_id") == item["id"]
                ]
                run = matches[0] if len(matches) == 1 else {}
                source = run.get("input_file_id") or item["id"]
                if self.allowed is not None and source not in self.allowed:
                    continue
                key = run.get("book_version_id") or "v-" + sha[:16]
                if self.journal.get(key):
                    continue
                self.journal.save(
                    dict(
                        id=key,
                        source=source,
                        sha=sha,
                        source_name=item["name"],
                        owner=self.controller,
                        stage="blocked",
                        resume_stage="produce",
                        next_page=1,
                        folder=work["id"] if work.get("folder") else None,
                        working_pdf=item["id"],
                        external_owner=run.get("worker_task_or_session_reference")
                        or run.get("owner")
                        or "unknown",
                        legacy=dict(
                            checkpoint=run.get("checkpoint_url"),
                            next_action=run.get("next_action"),
                        ),
                        reason="processing PDF found outside authoritative queue",
                        trigger="verify owner and latest checkpoint",
                    ),
                    "unregistered_processing_found",
                )

    def hold(self, j, reason, trigger):
        if j["stage"] != "blocked":
            j["resume_stage"] = j["stage"]
        j.update(stage="blocked", reason=reason, trigger=trigger)
        self.journal.save(j, "blocked")

    def read_blob(self, blob, path):
        self.dest.download(blob["id"], path)
        if digest(path) != blob["sha"]:
            raise Hold("remote checkpoint or artifact hash changed")

    def checkpoint_path(self, j, temp):
        cp = j.get("checkpoint")
        if not cp:
            return None
        if (
            cp["source_sha256"] != j["sha"]
            or cp["version"] != j["id"]
            or cp["next_page"] != j["next_page"]
        ):
            raise Hold("checkpoint does not match version or cursor")
        path = temp / "previous.zip"
        try:
            self.read_blob(cp, path)
            if cp.get("format") == 2:
                path, meta = checkpoint.materialize(path, self.read_blob, j)
                if meta["next_page"] != j["next_page"]:
                    raise Hold("cursor mismatch")
                j["recovery_state"] = "recoverable"
            return path
        except (ValueError, KeyError, FileNotFoundError, zipfile.BadZipFile):
            j["recovery_state"] = "recovery_failed"
            raise

    def source(self, j, folder):
        path = folder / "source.pdf"
        self.dest.download(j["source"], path)
        if digest(path) != j["sha"]:
            raise Hold("source hash differs from discovered version")
        return path

    def step(self, j, tmp):
        stage = j["stage"]
        if j.get("recovery_audit_only"):
            raise Hold(
                "read-only recovery requires independent evidence before release"
            )
        if self.options and stage not in ("queued", "recover_catalog"):
            if not self.dest.under(j["folder"], self.folders["processing"]) and not (
                stage in ("register", "close")
                and self.dest.under(
                    j["folder"],
                    self.dest.partial if j.get("gaps") else self.folders["output"],
                )
            ):
                raise Hold("unexpected book location")
            if not self.dest.under(j["private_folder"], self.dest.checkpoints):
                raise Hold("checkpoint folder outside worker scope")
        if j.get("external_owner") or j["owner"] != self.controller:
            raise Hold("worker ownership is external or unknown")
        if stage == "recover_catalog":
            self.recover_catalog(j, tmp)
            return
        if stage == "queued":
            if "folder" not in j:
                j["folder"] = self.dest.reserve()
                self.journal.save(j, "intake_intent")
                self.sync()
            if "private_folder" not in j:
                j["private_folder"] = self.dest.reserve()
                self.journal.save(j, "checkpoint_archive_intent")
                self.sync()
            self.dest.folder(
                j["private_folder"],
                getattr(self.dest, "checkpoints", self.folders["system"]),
                j["id"] + " evidence",
            )
            self.dest.folder(j["folder"], self.folders["processing"], j["id"])
            self.dest.move(
                j["source"], self.folders["inbox"], j["folder"], j["source_name"]
            )
            pdf = self.source(j, tmp)
            j.update(stage="produce", pages=len(PdfReader(pdf).pages))
            if not j["pages"]:
                raise Hold("empty PDF")
            self.journal.save(j, "source_verified")
            return
        if stage == "register":
            self.register(j, tmp)
            return
        if stage == "close":
            try:
                self.verify_catalog(j)
            except Hold:
                old = self.dest.get(CATALOG, j["id"]) or {}
                if old.get("current_artifact_revision") not in (
                    None,
                    "",
                    j["revision"],
                ):
                    raise
                j["stage"] = "register"
                self.journal.save(j, "repair_registration_only")
                return
            self.delivery_proof(j, tmp)
            self.retire_local(j)
            j["stage"] = "partial_delivery" if j.get("gaps") else "delivered"
            self.journal.save(j, "delivery_readback_closed")
            return
        if stage not in ("produce", "build", "review", "qa", "fix"):
            raise Hold("legacy checkpoint needs verified format/ownership")
        pdf = self.source(j, tmp)
        cp = self.checkpoint_path(j, tmp)
        if stage == "build":
            model = tmp / "model"
            model.mkdir()
            extract(cp, model)
            spec = json.loads((model / "spec.json").read_text(encoding="utf-8"))
            if spec["book_version_id"] != j["id"]:
                raise Hold("worker returned another version")
            # build_book resolves figure assets relative to the source file.
            model_pdf = model / ".cycle-source.pdf"
            shutil.copyfile(pdf, model_pdf)
            out = tmp / "artifacts"
            if self.options:
                j["gaps"] = [
                    x
                    for x in spec.get("page_exceptions", [])
                    if x.get("kind") != "blank"
                ]
                if j["gaps"]:
                    if not self.options["allow_partial"]:
                        raise Hold("partial delivery not authorized")
                    spec.setdefault("limitations", []).extend(
                        f"صفحه {x['page']} — {x['reason']}" for x in j["gaps"]
                    )
            record = build_book(spec, model_pdf, out, tmp / "private")
            hashes = {
                role: digest(out / name)
                for role, name in record["output_filenames"].items()
            }
            j["revision"] = hashlib.sha256(encode(hashes).encode()).hexdigest()
            if j["revision"] == j.get("supersedes"):
                raise Hold("correction produced unchanged artifact bytes; see finding")
            record["current_artifact_revision"] = j["revision"]
            if "files" not in j:
                j["files"] = {
                    role: (
                        j["source"] if role == "original.pdf" else self.dest.reserve()
                    )
                    for role in hashes
                }
                j["catalog_blob"] = self.dest.reserve()
                self.journal.save(j, "build_intent")
                self.sync()
            for role, key in j["files"].items():
                name = record["output_filenames"][role]
                if role == "original.pdf":
                    self.dest.move(key, j["folder"], j["folder"], name)
                elif j.get("previous_hashes"):
                    self.dest.replace(
                        key, j["folder"], name, out / name, j["previous_hashes"][role]
                    )
                else:
                    self.dest.put(key, j["folder"], name, out / name)
                record[ROLES[role]] = self.dest.url(key)
            record["folder_url"] = self.dest.url(j["folder"], True)
            path = tmp / "catalog.json"
            path.write_text(encode(record), encoding="utf-8")
            self.dest.put(
                j["catalog_blob"],
                self.folders["system"],
                j["id"] + "-catalog.json",
                path,
            )
            j.update(stage="review", hashes=hashes, catalog_sha=digest(path))
            self.journal.save(j, "artifacts_built")
            return

        outputs, record = (
            self.open_outputs(j, tmp) if stage in ("review", "qa", "fix") else ({}, {})
        )
        if "op" not in j:
            j.update(
                op=self.dest.reserve(),
                worker=self.controller + "/" + stage + "/" + self.dest.reserve(),
            )
            self.journal.save(j, "worker_assigned")
            self.sync()
        ref = j["op"]
        # Remote operation ID is durable before dispatch; a sealed result survives a lost ACK.
        op_dir = self.base / "operations" / hashlib.sha256(ref.encode()).hexdigest()
        op_dir.mkdir(parents=True, exist_ok=True)
        sealed = op_dir / "sealed.zip"
        identity = {
            k: j.get(k)
            for k in ("op", "id", "sha", "stage", "worker", "next_page", "revision")
        }
        if not sealed.exists():
            remote = self.dest.blob(
                ref, j.get("private_folder", self.folders["system"])
            )
            if remote:
                self.read_blob(remote, op_dir / "download.zip")
                os.replace(op_dir / "download.zip", sealed)
        if not sealed.exists() and j.get("launched"):
            # A completed CLI writes its final JSON last; it may have outlived its controller.
            attempt = op_dir / "attempt"
            response = attempt / "result.json"
            old_boot = j.get("launch_boot")
            new_boot = getattr(self.worker, "boot", None)
            # Codex can create an empty output-last-message file before doing any work.
            try:
                result = json.loads(response.read_text(encoding="utf-8"))
            except (FileNotFoundError, UnicodeError, json.JSONDecodeError):
                result = None
            ended = (
                self.options
                and hasattr(self.worker, "ended")
                and self.worker.ended(attempt)
            )
            if self.options and (op_dir / "child.lock").exists() and not ended:
                raise Unavailable("prior worker is still active")
            if isinstance(result, dict) and (attempt / "payload").is_dir():
                (attempt / "payload" / ".cycle-result.json").write_text(
                    encode(result), encoding="utf-8"
                )
                (attempt / "payload" / ".operation.json").write_text(
                    encode(identity), encoding="utf-8"
                )
                if self.options and stage in ("produce", "fix"):
                    if not (attempt / "payload" / "checkpoint.json").exists():
                        checkpoint.prepare(j, attempt / "payload", cp)
                pack(attempt / "payload", attempt / "recovered.zip")
                os.replace(attempt / "recovered.zip", sealed)
            elif ended or (
                old_boot
                and new_boot
                and old_boot[0] == new_boot[0]
                and old_boot[1] != new_boot[1]
            ):
                if attempt.exists():
                    attempt.rename(op_dir / ("previous-boot-" + self.dest.reserve()))
                j.pop("launched")
                self.journal.save(
                    j,
                    "local_worker_exited" if ended else "local_worker_ended_on_reboot",
                )
                self.sync()
            else:
                raise Unavailable(
                    "dispatched worker status unknown; awaiting its durable result"
                )
        if not sealed.exists():
            if self.host_issue:
                raise Unavailable(self.host_issue)
            attempt = op_dir / "attempt"
            attempt.mkdir(exist_ok=True)
            result_dir = attempt / "payload"
            result_dir.mkdir()
            context = dict(
                book_version_id=j["id"],
                next_page=j["next_page"],
                pages=j["pages"],
                source_sha256=j["sha"],
                source_path=str(pdf),
                previous=str(cp) if cp else None,
                revision=j.get("revision"),
                hashes=j.get("hashes", {}),
                outputs=outputs,
                worker_reference=j["worker"],
                instructions_commit=self.runbook_commit,
                catalog=record,
            )
            if self.options:
                context.update(
                    scheduled=True,
                    glossary=self.options["glossary"],
                    style=self.options["style"],
                    end_page=min(
                        j["pages"], j["next_page"] + self.options["pages_per_chunk"] - 1
                    ),
                )
            if stage == "fix":
                self.read_blob(j["finding"], tmp / "finding.zip")
                with zipfile.ZipFile(tmp / "finding.zip") as report:
                    context["finding"] = json.loads(report.read(".cycle-result.json"))
            j["launched"] = True
            j["launch_boot"] = getattr(self.worker, "boot", None)
            self.journal.save(j, "worker_dispatched")
            self.sync()
            try:
                result = self.worker.run(stage, context, result_dir)
            except Unavailable:
                # The adapter positively observed a failed/never-started local process.
                j.pop("launched")
                diagnostic = op_dir / ("failed-" + self.dest.reserve())
                attempt.rename(diagnostic)
                raise
            if not isinstance(result, dict):
                raise Hold("invalid worker result")
            (result_dir / ".cycle-result.json").write_text(
                encode(result), encoding="utf-8"
            )
            (result_dir / ".operation.json").write_text(
                encode(identity), encoding="utf-8"
            )
            if self.options and stage in ("produce", "fix"):
                j["recovery_state"] = "local_unverified"
                checkpoint.prepare(j, result_dir, cp)
                j["recovery_state"] = "local_verified"
            pack(result_dir, attempt / "result.zip")
            os.replace(attempt / "result.zip", sealed)
        with zipfile.ZipFile(sealed) as z:
            if json.loads(z.read(".operation.json")) != identity:
                raise Hold("sealed operation belongs to another request")
            result = json.loads(z.read(".cycle-result.json"))
        content = sealed
        if self.options and stage in ("produce", "fix"):
            content, meta = checkpoint.materialize(sealed, self.read_blob, j)
            if not meta or meta["next_page"] != result.get("next_page"):
                raise Hold("missing checkpoint envelope")
        if stage == "produce":
            cursor = result.get("next_page")
            if type(cursor) is not int or not j["next_page"] < cursor <= j["pages"] + 1:
                raise Hold("worker produced no verifiable forward cursor")
            with zipfile.ZipFile(content) as z:
                proof = json.loads(z.read("progress.json"))
                raw = proof.get("raw_blocks", [])
                if (
                    proof.get("book_version_id") != j["id"]
                    or proof.get("source_sha256") != j["sha"]
                    or proof.get("next_page") != cursor
                    or not raw
                    or not any(
                        b.get("text") or b.get("rows") or b.get("asset")
                        for b in raw
                        if j["next_page"] <= b.get("pdf_page", 0) < cursor
                    )
                ):
                    raise Hold(
                        "checkpoint has no bound source content for advanced range"
                    )
                covered = {
                    b["pdf_page"]
                    for b in raw
                    if b.get("text") or b.get("rows") or b.get("asset")
                }
                exemptions = {
                    x["page"]
                    for x in proof.get("page_exceptions", [])
                    if x.get("reason") and x.get("evidence")
                }
                needed = set(range(j["next_page"], cursor)) - exemptions
                if not needed <= covered:
                    raise Hold("checkpoint skipped physical source pages")
                policy = proof.get("policy")
                if policy not in (
                    "source_persian",
                    "translate_to_fa",
                    "mixed_selective",
                ):
                    raise Hold("checkpoint language decision absent")
                if policy != "source_persian":
                    translated = {
                        p
                        for b in proof.get("translation", [])
                        if b.get("text") or b.get("rows") or b.get("asset")
                        for p in b.get("pdf_pages", [])
                    }
                    if not needed <= translated:
                        raise Hold(
                            "source pages advanced without corresponding translated content"
                        )
                if cp:
                    with zipfile.ZipFile(cp) as old:
                        prior = json.loads(old.read("progress.json"))
                    if self.options and prior["policy"] != proof["policy"]:
                        raise Hold("checkpoint language changed")
                    for field in ("raw_blocks", "translation", "page_exceptions"):
                        prefix = prior.get(field, [])
                        if proof.get(field, [])[: len(prefix)] != prefix:
                            raise Hold("checkpoint lost or changed earlier text")
                if cursor == j["pages"] + 1 and "spec.json" not in z.namelist():
                    raise Hold("checkpoint content or final model missing")
        elif stage == "fix":
            with zipfile.ZipFile(sealed) as z:
                if (
                    "spec.json" not in z.namelist()
                    or "progress.json" not in z.namelist()
                    or result.get("next_page") != j["pages"] + 1
                ):
                    raise Hold("correction needs the complete version-bound model")
        else:
            if result.get("verdict") not in (
                "pass",
                "pass_with_limitations",
                "hold",
            ) or not result.get("evidence"):
                raise Hold(f"{stage} needs an actionable version-bound finding")
            if (
                result.get("worker_ref") != j["worker"]
                or result.get("book_version_id") != j["id"]
                or result.get("revision") != j["revision"]
                or result.get("hashes") != j["hashes"]
            ):
                raise Hold("review/QA report is stale or unbound")
        self.dest.put(
            ref, j.get("private_folder", self.folders["system"]), ref + ".zip", sealed
        )
        blob = {"id": ref, "sha": digest(sealed)}
        self.read_blob(blob, tmp / "readback.zip")
        if self.options and stage in ("produce", "fix"):
            j["recovery_state"] = "persistent_verified"
            restored, _ = checkpoint.materialize(
                tmp / "readback.zip", self.read_blob, j
            )
            verify = tmp / "verified"
            verify.mkdir()
            extract(restored, verify)
            checked = checkpoint.describe(j, verify)
            if checked["completed"] != meta["completed"]:
                raise Hold("checkpoint readback mismatch")
            j.update(
                recovery_state="recoverable",
                verified_pages=sum(b - a + 1 for a, b in checked["completed"]),
            )
            blob.update(format=2, depth=meta.get("depth", 0))
        if stage == "produce":
            j.update(
                next_page=cursor,
                checkpoint=dict(
                    blob,
                    version=j["id"],
                    source_sha256=j["sha"],
                    next_page=cursor,
                    worker=j["worker"],
                ),
                stage="build" if cursor > j["pages"] else "produce",
            )
            event = "text_checkpoint_verified"
        elif stage == "fix":
            j.update(
                checkpoint=dict(
                    blob,
                    version=j["id"],
                    source_sha256=j["sha"],
                    next_page=j["next_page"],
                    worker=j["worker"],
                ),
                stage="build",
                supersedes=j["revision"],
                previous_hashes=j["hashes"],
                catalog_blob=self.dest.reserve(),
            )
            j.pop("review", None)
            j.pop("qa", None)
            event = "correction_checkpoint_verified"
        elif result["verdict"] == "hold":
            fingerprint = hashlib.sha256(
                encode([stage, j["revision"], result["evidence"]]).encode()
            ).hexdigest()
            if fingerprint == j.get("finding_key"):
                raise Hold("same unresolved finding on the same bytes")
            if j.get("existing_output"):
                raise Hold(
                    "legacy delivery requires a separately staged correction: "
                    + self.dest.url(ref)
                )
            j.update(stage="fix", finding=blob, finding_key=fingerprint)
            event = "correction_requested"
        else:
            j[stage] = blob
            j["stage"] = "qa" if stage == "review" and not j.get("qa") else "register"
            event = stage + "_recorded"
        j.pop("launched", None)
        j.pop("op")
        j.pop("worker")
        j.pop("reason", None)
        j.pop("trigger", None)
        self.journal.save(j, event)

    def recover_catalog(self, j, tmp):
        """Reopen an existing version at its files/QA stage, even when a catalog URL is absent."""
        from book_pipeline import output_filenames, reading_html

        row = self.dest.get(CATALOG, j["id"]) or {}
        for field in ("authors", "limitations"):
            value = row.get(field)
            if isinstance(value, str) and value.startswith("["):
                try:
                    parsed = json.loads(value)
                    if isinstance(parsed, list):
                        row[field] = parsed
                except ValueError:
                    pass
        limits = row.get("limitations") or []
        if isinstance(limits, str):
            limits = [limits]
        folder = j["legacy"]["folder"]
        if not self.dest.under(folder, self.folders["output"]):
            raise Hold("legacy folder needs a verified output parent")
        policy = row.get("translation_policy")
        if policy not in ("source_persian", "translate_to_fa", "mixed_selective"):
            raise Hold("legacy language decision unavailable")
        names, _ = output_filenames(row)
        roles = list(ROLES)[:2] if policy == "source_persian" else list(ROLES)
        files = list(self.dest.members(folder))
        indexed = {f["name"]: f for f in files}
        if len(indexed) != len(files) or set(indexed) - {names[k] for k in roles}:
            raise Hold("legacy output inventory needs role/name reconciliation")
        record = dict(
            row,
            language_decision={"policy": policy},
            output_filenames={k: names[k] for k in roles},
        )
        ids, hashes = {}, {}
        for role in roles:
            name = names[role]
            path = tmp / name
            if name in indexed:
                key = indexed[name]["id"]
                self.dest.download(key, path)
            elif role == "translation.fa.html":
                # Only reconstruct the missing reading artifact from the exact version's Markdown.
                if "repair_id" not in j:
                    j["repair_id"] = self.dest.reserve()
                    self.journal.save(j, "html_repair_intent")
                    self.sync()
                key = j["repair_id"]
                md = (tmp / names["translation.fa.md"]).read_text(encoding="utf-8")
                path.write_text(
                    reading_html(
                        md, row.get("title_fa") or row["title_original"], tmp, limits
                    ),
                    encoding="utf-8",
                    newline="\n",
                )
                self.dest.put(key, folder, name, path)
            else:
                raise Hold("required legacy artifact unavailable: " + role)
            ids[role], hashes[role] = key, digest(path)
            link = row.get(ROLES[role])
            record[ROLES[role]] = (
                link
                if link and "://" in link and file_id(link) == key
                else self.dest.url(key)
            )
        if hashes["original.pdf"] != j["sha"]:
            raise Hold("legacy output PDF differs from the original source")
        source = self.source(j, tmp)
        j["pages"] = len(PdfReader(source).pages)
        revision = (
            row.get("current_artifact_revision") if not j.get("repair_id") else None
        )
        revision = revision or hashlib.sha256(encode(hashes).encode()).hexdigest()
        record.update(
            pdf_pages=j["pages"],
            hashes={names[k]: v for k, v in hashes.items()},
            folder_url=self.dest.url(folder, True),
            current_artifact_revision=revision,
        )
        if "catalog_blob" not in j:
            j["catalog_blob"] = self.dest.reserve()
            self.journal.save(j, "legacy_catalog_intent")
            self.sync()
        data = tmp / "catalog.json"
        data.write_text(encode(record), encoding="utf-8")
        self.dest.put(
            j["catalog_blob"], self.folders["system"], j["id"] + "-catalog.json", data
        )
        j.update(
            stage="review",
            folder=folder,
            existing_output=True,
            files=ids,
            hashes=hashes,
            revision=revision,
            catalog_sha=digest(data),
            next_page=j["pages"] + 1,
        )
        # Reuse independently stored evidence when it opens and binds to these exact bytes.
        for r in self.dest.rows(REVIEWS):
            role = str(r.get("role", "")).lower()
            if role not in ("review", "qa") or r.get("run_id") not in (
                j.get("run_id"),
                j.get("legacy_run_id"),
            ):
                continue
            binding = r.get("artifact_revision_or_hashes", "")
            if role == "qa" and not j.get("repair_id") and binding.startswith("{"):
                # Older independent QA often stores a hash object instead of a portable report ZIP.
                # It can establish the identity of a missing catalog link without translating again.
                try:
                    evidence = json.loads(binding)
                except ValueError:
                    evidence = {}
                labels = {
                    "original.pdf": "source_pdf_sha256",
                    "original.md": "original_md_sha256",
                    "translation.fa.md": "translation_fa_md_sha256",
                    "translation.fa.html": "translation_fa_html_sha256",
                }
                if all(evidence.get(labels[k]) == v for k, v in hashes.items()):
                    missing = {
                        ROLES[k]: self.dest.url(v)
                        for k, v in ids.items()
                        if not row.get(ROLES[k])
                    }
                    if missing:
                        self.dest.upsert(
                            CATALOG, dict(book_version_id=j["id"], **missing)
                        )
            if binding != revision:
                continue
            key = file_id(r.get("evidence"))
            if not key:
                continue
            archive = tmp / (role + "-candidate.zip")
            try:
                self.dest.download(key, archive)
                with zipfile.ZipFile(archive) as z:
                    report = json.loads(z.read(".cycle-result.json"))
                if (
                    report.get("book_version_id") == j["id"]
                    and report.get("revision") == revision
                    and report.get("hashes") == hashes
                    and report.get("verdict") in ("pass", "pass_with_limitations")
                ):
                    j[role] = {"id": key, "sha": digest(archive)}
            except (OSError, ValueError, KeyError, zipfile.BadZipFile):
                continue
        if j.get("review"):
            j["stage"] = "register" if j.get("qa") else "qa"
        self.journal.save(j, "existing_content_recovered")

    def open_outputs(self, j, tmp):
        path = tmp / "catalog.json"
        self.read_blob(dict(id=j["catalog_blob"], sha=j["catalog_sha"]), path)
        record = json.loads(path.read_text(encoding="utf-8"))
        if (
            record["book_version_id"] != j["id"]
            or record["current_artifact_revision"] != j["revision"]
        ):
            raise Hold("catalog identity mismatch")
        inventory = {f["id"]: f["name"] for f in self.dest.members(j["folder"])}
        expected = {
            key: record["output_filenames"][role] for role, key in j["files"].items()
        }
        if inventory != expected or any(
            Path(n).name != n or n in (".", "..") for n in inventory.values()
        ):
            raise Hold("book folder roles, names or links incomplete")
        outputs = {}
        for role, key in j["files"].items():
            dst = tmp / expected[key]
            self.read_blob(dict(id=key, sha=j["hashes"][role]), dst)
            outputs[role] = str(dst)
        return outputs, record

    def delivery_proof(self, j, tmp):
        from delivery_proof import verify_files

        outputs, record = self.open_outputs(j, tmp)
        reports = {}
        for role in ("review", "qa"):
            archive = tmp / (role + ".zip")
            self.read_blob(j[role], archive)
            directory = tmp / role
            directory.mkdir()
            extract(archive, directory)
            reports[role] = json.loads(
                (directory / ".cycle-result.json").read_text(encoding="utf-8")
            )
        if j.get("gaps") and any(
            r.get("accepted_gaps") != j["gaps"]
            or r["verdict"] != "pass_with_limitations"
            for r in reports.values()
        ):
            raise Hold("independent gap acceptance missing")
        verify_files(
            j["sha"],
            j["id"],
            record,
            {k: Path(v) for k, v in outputs.items()},
            reports["review"],
            reports["qa"],
            tmp / "qa",
        )
        return record, reports

    def register(self, j, tmp):
        record, reports = self.delivery_proof(j, tmp)
        if j.get("existing_output"):
            if not self.dest.under(
                j["folder"],
                (self.dest.partial if j.get("gaps") else self.folders["output"]),
            ):
                raise Hold("existing delivery folder left the authorized output tree")
        else:
            self.dest.move(
                j["folder"],
                self.folders["processing"],
                (self.dest.partial if j.get("gaps") else self.folders["output"]),
                j.get("folder_name", j["id"]),
            )
        rid = j.get("run_id") or "cycle-" + j["id"]
        for role, report in reports.items():
            self.dest.upsert(
                REVIEWS,
                dict(
                    report_id=f"{rid}:{j['revision']}:{role}",
                    run_id=rid,
                    role=role,
                    session_reference=report["worker_ref"],
                    artifact_revision_or_hashes=j["revision"],
                    verdict=report["verdict"],
                    coverage_and_selection=report["scope"],
                    evidence=self.dest.url(j[role]["id"]),
                ),
            )
        fields = [
            "title_original",
            "title_fa",
            "authors",
            "language",
            "pdf_pages",
            "summary",
            "edition_if_known",
            "main_problem_and_thesis",
            "chapter_outline",
            "concepts",
            "topic_tree",
            "tags_fa",
            "tags_original_language",
            "use_and_distinction",
            "limitations",
            "translation_status",
            "folder_url",
            "output_filenames",
            "current_artifact_revision",
            *ROLES.values(),
        ]
        row = dict(
            book_version_id=j["id"],
            quality_status="partial_delivery" if j.get("gaps") else "delivered",
            translation_policy=record["language_decision"]["policy"],
            reading_print_status=reports["qa"]["verdict"],
        )
        row.update({k: v for k in fields if (v := record.get(k)) is not None})
        existing = self.dest.get(CATALOG, j["id"]) or {}
        number = self.numbers.get((j["source"], j["sha"]))
        if number:
            if existing.get("catalog_number") not in (None, "", number):
                raise Hold("catalog number conflict")
            row["catalog_number"] = number
        if j.get("gaps"):
            row["delivery_gaps"] = j["gaps"]
        prior_revision = existing.get("current_artifact_revision")
        if prior_revision not in (
            None,
            "",
            j["revision"],
            j.get("legacy", {}).get("revision"),
        ):
            raise Hold("destination catalog changed to another revision")
        self.dest.upsert(CATALOG, row)
        self.verify_catalog(j)
        if self.options:
            if not j.get("receipt"):
                j["receipt"] = self.dest.reserve()
                self.journal.save(j, "receipt_intent")
                self.sync()
            receipt = tmp / "receipt.json"
            receipt.write_text(
                encode(
                    dict(
                        row,
                        hashes=j["hashes"],
                        source=j["source"],
                        source_sha256=j["sha"],
                        controller=self.controller,
                        review=j["review"],
                        qa=j["qa"],
                    )
                ),
                encoding="utf-8",
            )
            self.dest.put(j["receipt"], self.dest.receipts, j["id"] + ".json", receipt)
            self.read_blob(
                dict(id=j["receipt"], sha=digest(receipt)), tmp / "receipt-check.json"
            )
        j["stage"] = "close"
        self.journal.save(j, "delivery_registered")

    def retire_local(self, j):
        # Only retire local operation directories whose identities are in this book's journal.
        retired = self.base / "retired" / hashlib.sha256(j["id"].encode()).hexdigest()
        retired.mkdir(parents=True, exist_ok=True)
        for (payload,) in self.journal.db.execute(
            "SELECT payload FROM events WHERE id LIKE ?", (j["id"] + ":%",)
        ):
            item = json.loads(payload)
            op = item.get("op")
            if item["id"] != j["id"] or not op:
                continue
            key = hashlib.sha256(op.encode()).hexdigest()
            src = self.base / "operations" / key
            if src.is_dir():
                src.rename(retired / key)
            if src.exists():
                raise Hold("local temporary folder still active")

    def verify_catalog(self, j):
        if not self.dest.under(
            j["folder"],
            (self.dest.partial if j.get("gaps") else self.folders["output"]),
        ):
            raise Hold("registered folder is outside the verified output tree")
        row = self.dest.get(CATALOG, j["id"]) or {}
        if (
            row.get("current_artifact_revision") != j["revision"]
            or row.get("quality_status")
            != ("partial_delivery" if j.get("gaps") else "delivered")
            or file_id(row.get("folder_url")) != j["folder"]
            or any(
                "://" not in (row.get(ROLES[role]) or "")
                or file_id(row.get(ROLES[role])) != key
                for role, key in j["files"].items()
            )
        ):
            raise Hold("destination catalog version/links incomplete")

    def refresh_queue(self):
        self.journal.bind("controller", self.controller)
        self.journal.bind("folders", encode(self.folders))
        if self.runbook_commit and not self.options:
            with self.journal.db:
                self.journal.db.execute(
                    "INSERT OR REPLACE INTO binding(name,value) VALUES ('last_github_check',?)",
                    (encode(dict(commit=self.runbook_commit, checked_at=stamp())),),
                )
        jobs, self.allowed, pinned = read_scope(self.dest, self.bound_sources)
        if pinned is not None:
            versions = {j["source"]: j["id"] for j in jobs if j["source"] in pinned}
            for (payload,) in self.journal.db.execute("SELECT payload FROM jobs"):
                old = json.loads(payload)
                if old["source"] in pinned and versions[old["source"]] != old["id"]:
                    raise ValueError("different local version for pinned source")
        for job in jobs:
            if self.allowed is None or job["source"] in self.allowed:
                self.journal.restore(job)
        self.sync()
        if pinned is not None:
            return  # All pinned IDs are already accounted for. Do not discover extra books.
        self.reconcile_processing()
        self.discover()
        self.sync()

    def turn(self, *, budget=None, after_step=None):
        with coordinator_lock(self.base):
            self.host_issue = None
            self.journal = Journal(self.base / "queue.sqlite")
            try:
                self.refresh_queue()
                attempted, steps, delivered, text_steps = set(), 0, [], 0
                ids = list(self.journal.candidates())
                for key in ids:
                    while budget is None or steps < budget:
                        j = self.journal.get(key)
                        if j.get("dot_assignment") or j.get("recovery_audit_only"):
                            break
                        if self.allowed is not None and j["source"] not in self.allowed:
                            break
                        if self.host_issue and j["stage"] == "queued":
                            break
                        if (
                            j["stage"] in ("delivered", "partial_delivery", "blocked")
                            or key in attempted
                        ):
                            break
                        if self.deadline and time.monotonic() >= self.deadline:
                            budget = steps
                            break
                        old = j["stage"]
                        if self.options:
                            if j.get("instructions_commit") not in (
                                None,
                                self.runbook_commit,
                            ):
                                self.hold(
                                    j, "commit changed", "explicit migration required"
                                )
                                self.sync()
                                break
                            j.setdefault("started", stamp())
                            j["attempts"] = j.get("attempts", 0) + 1
                            self.journal.timing = (old, time.monotonic())
                            durations = j.setdefault("seconds", {})
                            if j.get("stopped"):
                                durations["stopped"] = (
                                    durations.get("stopped", 0)
                                    + (
                                        datetime.fromisoformat(stamp())
                                        - datetime.fromisoformat(j.pop("stopped"))
                                    ).total_seconds()
                                )
                        if self.runbook_commit:
                            j["instructions_commit"] = self.runbook_commit
                        try:
                            with tempfile.TemporaryDirectory(dir=self.base) as tmp:
                                self.step(j, Path(tmp))
                            steps += 1
                        except Unavailable as e:
                            if self.options:
                                j.update(
                                    stopped=stamp(),
                                    tool_errors=j.get("tool_errors", 0) + 1,
                                )
                            if isinstance(e, HostUnavailable):
                                self.host_issue = str(e)
                            j.update(
                                reason=str(e),
                                trigger="next supported host wake after service recovery",
                            )
                            self.journal.save(j, "worker_unavailable")
                            attempted.add(key)
                        except (
                            ValueError,
                            KeyError,
                            FileNotFoundError,
                            zipfile.BadZipFile,
                            PdfReadError,
                        ) as e:
                            self.hold(
                                j, str(e), "verify owner/evidence and resume this stage"
                            )
                        except Exception as e:
                            status = getattr(getattr(e, "resp", None), "status", None)
                            if status in (403, 404, 410):
                                self.hold(
                                    j,
                                    f"book destination inaccessible ({status})",
                                    "verify scoped file access",
                                )
                            else:
                                raise
                        self.sync()
                        if j["stage"] == "delivered":
                            delivered.append(key)
                        if (
                            old == "produce"
                            and j.get("last_event") == "text_checkpoint_verified"
                        ):
                            text_steps += 1
                        if after_step:
                            after_step(dict(j))
                    if budget is not None and steps >= budget:
                        break
                return dict(
                    steps=steps,
                    host_limitation=self.host_issue,
                    text_checkpoints=text_steps,
                    delivered=delivered,
                    outcome=(
                        "delivered"
                        if delivered
                        else "text_progress" if text_steps else "no_text_or_delivery"
                    ),
                )
            finally:
                self.journal.db.close()
