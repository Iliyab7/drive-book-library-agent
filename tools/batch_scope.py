"""An optional, explicitly pinned source cohort in the existing master workbook."""

import hashlib
import json

from cycle_destination import STATE
from cycle_migration import ARCHIVE

METHOD = "روش و تصمیم‌ها"
BATCH = "active_batch"


def fingerprint(pairs):
    """Stable across Sheet sorts. Pin each ordinal to its source, version and full digest."""
    rows = sorted(pairs)
    payload = json.dumps(rows, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def read_state(row):
    job = json.loads(row["record_json"])
    for column, field in (("book_version_id", "id"), ("input_file_id", "source"), ("stage", "stage")):
        if column in row and row[column] != job[field]:
            raise ValueError(f"{column} disagrees with record_json for {job['id']}")
    return job


def pinned_sources(dest, jobs):
    policy = dest.get(METHOD, BATCH)
    if not policy or policy.get("activation_status") == "archived":
        return None
    if policy.get("activation_status") != "active":
        raise ValueError("ambiguous batch activation")
    config = json.loads(policy["record_content_json"])
    expected = config["expected_count"]
    if type(expected) is not int or expected < 1:
        raise ValueError("invalid batch size")
    mapping = {}
    for row in dest.rows(ARCHIVE):
        queue = int(row["شمارهٔ صف"])
        source = row["شناسهٔ PDF اصلی"]
        if queue in mapping or not source or not 1 <= queue <= expected:
            raise ValueError("invalid batch queue mapping")
        mapping[queue] = source
    sources = set(mapping.values())
    if len(sources) != expected:
        raise ValueError("missing or duplicate batch source")
    pairs = []
    for job in jobs:
        if job["source"] not in sources:
            continue
        queue = int(job["legacy_queue_number"])
        if mapping.get(queue) != job["source"]:
            raise ValueError("batch source identity changed")
        pairs.append((queue, job["source"], job["id"], job["sha"]))
    if (len(pairs) != expected or len({p[1] for p in pairs}) != expected
            or len({p[2] for p in pairs}) != expected
            or fingerprint(pairs) != config["identity_sha256"]):
        raise ValueError("batch identity mismatch")
    return frozenset(sources)


def read_scope(dest, allowed):
    jobs = [read_state(row) for row in dest.rows(STATE)]
    pinned = pinned_sources(dest, jobs)
    if pinned is not None:
        allowed = pinned if allowed is None else pinned.intersection(allowed)
    return jobs, allowed, pinned
