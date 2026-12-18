"""Incremental text archives. Each chain ends at an immutable full snapshot."""

import hashlib
import json
import zipfile
from pathlib import Path
from cycle_store import digest, encode, stamp


def describe(job, folder):
    proof = json.loads((folder / "progress.json").read_text(encoding="utf-8"))
    cursor = proof["next_page"]
    exceptions = proof.get("page_exceptions", [])
    excluded = {x["page"] for x in exceptions}
    if (
        proof["book_version_id"] != job["id"]
        or proof["source_sha256"] != job["sha"]
        or not 1 < cursor <= job["pages"] + 1
    ):
        raise ValueError("invalid checkpoint identity")
    if (
        not excluded <= set(range(1, cursor))
        or len(excluded) != len(exceptions)
        or any(not x.get("reason") or not x.get("evidence") for x in exceptions)
    ):
        raise ValueError("invalid page exceptions")
    blocks = proof["raw_blocks"]
    for block in blocks + proof.get("translation", []):
        if block.get("asset"):
            asset = (folder / block["asset"]).resolve()
            if not asset.is_relative_to(folder.resolve()) or not asset.is_file():
                raise ValueError("missing checkpoint asset")
    pages = [
        b["pdf_page"]
        for b in blocks
        if b.get("text", "").strip() or b.get("rows") or b.get("asset")
    ]
    if (
        not pages
        or pages != sorted(pages)
        or set(pages) != set(range(1, cursor)) - excluded
        or len({b["id"] for b in blocks}) != len(blocks)
    ):
        raise ValueError("incomplete or overlapping page map")
    translation = proof.get("translation", [])
    if proof["policy"] != "source_persian" and {
        n
        for b in translation
        if b.get("text", "").strip() or b.get("rows") or b.get("asset")
        for n in b["pdf_pages"]
    } != set(pages):
        raise ValueError("translation coverage mismatch")
    if cursor > job["pages"]:
        spec = json.loads((folder / "spec.json").read_text(encoding="utf-8"))
        if (
            spec["reconstruction"]["raw_blocks"] != blocks
            or spec.get("translation", []) != translation
            or spec.get("page_exceptions", []) != exceptions
            or spec["language_decision"]["policy"] != proof["policy"]
        ):
            raise ValueError("final spec differs from checkpoint")
    ranges = []
    for page in sorted(set(pages)):
        if ranges and ranges[-1][1] + 1 == page:
            ranges[-1][1] = page
        else:
            ranges.append([page, page])
    return dict(
        source_id=job["source"],
        source_sha256=job["sha"],
        book_version_id=job["id"],
        run_id=job.get("run_id") or "cycle-" + job["id"],
        working_version=job["op"],
        instructions_commit=job.get("instructions_commit"),
        completed=ranges,
        incomplete=[x for x in exceptions if x.get("kind") != "blank"],
        blank=[x["page"] for x in exceptions if x.get("kind") == "blank"],
        next_page=cursor,
        next_stage="build" if cursor > job["pages"] else "produce",
        glossary=proof.get("glossary", {}),
        structure=proof.get("structure", []),
        content_at=stamp(),
        content_sha256=hashlib.sha256(encode(proof).encode()).hexdigest(),
        hashes={
            p.relative_to(folder).as_posix(): digest(p)
            for p in folder.rglob("*")
            if p.is_file()
        },
    )


def prepare(job, folder, previous):
    if any(p.is_symlink() for p in folder.rglob("*")):
        raise ValueError("unsafe checkpoint entry")
    meta = describe(job, folder)
    parent = job.get("checkpoint") or {}
    path = folder / "progress.json"
    if (
        previous
        and job["stage"] == "produce"
        and meta["next_stage"] == "produce"
        and parent.get("depth", 0) < 7
    ):
        with zipfile.ZipFile(previous) as archive:
            prior = json.loads(archive.read("progress.json"))
        data = json.loads(path.read_text(encoding="utf-8"))
        if prior["policy"] != data["policy"]:
            raise ValueError("policy changed")
        for field in ("raw_blocks", "translation", "page_exceptions"):
            prefix = prior.get(field, [])
            if data.get(field, [])[: len(prefix)] != prefix:
                raise ValueError("previous checkpoint changed")
            if field in data:
                data[field] = data[field][len(prefix) :]
        meta["parent"] = {k: parent[k] for k in ("id", "sha")}
        meta["depth"] = parent.get("depth", 0) + 1
        path.write_text(encode(data), encoding="utf-8")
    meta["hashes"]["progress.json"] = digest(path)
    (folder / "checkpoint.json").write_text(encode(meta), encoding="utf-8")


def materialize(path, read_blob, job):
    chain = []
    current = Path(path)
    while True:
        with zipfile.ZipFile(current) as archive:
            data = json.loads(archive.read("progress.json"))
            meta = (
                json.loads(archive.read("checkpoint.json"))
                if "checkpoint.json" in archive.namelist()
                else {}
            )
            if (
                data["source_sha256"] != job["sha"]
                or data["book_version_id"] != job["id"]
                or (meta and meta["source_id"] != job["source"])
            ):
                raise ValueError("checkpoint chain identity changed")
            if meta:
                for name, expected in meta["hashes"].items():
                    if hashlib.sha256(archive.read(name)).hexdigest() != expected:
                        raise ValueError("checkpoint file hash mismatch")
            chain.append(data)
            if len(chain) == 1:
                head = meta
            if "parent" not in meta:
                break
            if len(chain) >= 8:
                raise ValueError("invalid incremental chain")
            current = path.with_name(f"parent-{len(chain)}.zip")
            read_blob(meta["parent"], current)
    if len(chain) > 1:
        data = chain.pop()
        for delta in reversed(chain):
            for field in ("raw_blocks", "translation", "page_exceptions"):
                if field in delta:
                    delta[field] = data.get(field, []) + delta[field]
            data = delta
        target = path.with_suffix(".full.zip")
        with zipfile.ZipFile(path) as src, zipfile.ZipFile(
            target, "w", zipfile.ZIP_DEFLATED
        ) as out:
            for name in src.namelist():
                out.writestr(
                    name, encode(data) if name == "progress.json" else src.read(name)
                )
        path = target
    if (
        head
        and head["content_sha256"] != hashlib.sha256(encode(data).encode()).hexdigest()
    ):
        raise ValueError("checkpoint reconstruction mismatch")
    return path, head
