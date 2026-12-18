"""Portable worker utilities. None of these functions selects a remote executor."""

import csv
import json
import random
import re
import time
from collections import Counter
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Protocol


class AtomicCoordinator(Protocol):
    """External implementations must also fence the actual write gateway."""

    def claim(self, scope: str, owner: str, ttl_seconds: int) -> int: ...
    def heartbeat(
        self, scope: str, owner: str, fence: int, ttl_seconds: int
    ) -> None: ...
    def commit_once(
        self, scope: str, owner: str, fence: int, event_id: str, operation: dict
    ) -> dict: ...
    def release(self, scope: str, owner: str, fence: int) -> None: ...


def retry(call, sleep=time.sleep):
    for attempt in range(5):
        try:
            return call()
        except Exception as exc:
            response = getattr(exc, "resp", None)
            if attempt == 4 or (
                getattr(response, "status", None) not in (429, 500, 502, 503, 504)
                and not isinstance(exc, (TimeoutError, ConnectionError))
            ):
                raise
            delay = (
                response.get("retry-after", response.get("Retry-After", "0"))
                if response is not None
                else "0"
            )
            try:
                seconds = float(delay)
            except ValueError:
                seconds = parsedate_to_datetime(delay).timestamp() - time.time()
            sleep(max(seconds, random.uniform(0.5, 1.5) * 2**attempt))


def catalog(path):
    if path.suffix.lower() == ".xlsx":
        import openpyxl

        book = openpyxl.load_workbook(path, read_only=True, data_only=True)
        try:
            values = book.active.values
            header = next(values)
            rows = [dict(zip(header, row)) for row in values]
        finally:
            book.close()
    elif path.suffix.lower() == ".json":
        rows = json.loads(path.read_text(encoding="utf-8-sig"))
    else:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.DictReader(stream))
    return parse_mapping(rows)


def parse_mapping(rows):
    if isinstance(rows, dict):
        fields = [k for k in ("books", "entries") if k in rows]
        if len(fields) != 1:
            raise ValueError("expected books or entries")
        rows = rows[fields[0]]
    if not isinstance(rows, list):
        raise ValueError("expected mapping array")
    result = {}
    for row in rows:

        def identity(*names):
            values = [row[k] for k in names if k in row]
            if not values or any(
                not isinstance(v, str) or not v.strip() or v != values[0]
                for v in values
            ):
                raise ValueError("missing or ambiguous mapping identity")
            return values[0].strip()

        key = (
            identity("input_file_id", "source_file_id"),
            identity("input_sha256", "sha256").lower(),
        )
        value = row["catalog_number"]
        if (
            not key[0]
            or not re.fullmatch("[a-f0-9]{64}", key[1])
            or type(value) not in (str, int)
            or not str(value).strip()
            or key in result
        ):
            raise ValueError("invalid or ambiguous catalog mapping")
        result[key] = str(value).strip()
    return result


def dashboard(jobs, now=None):
    now = now or datetime.now(timezone.utc)
    status = Counter()
    durations = Counter()
    ages = []
    latency = []
    recovery = Counter()
    pages = errors = calls = 0
    last = None
    for j in jobs:
        stage = j["stage"]
        status[
            {
                "queued": "unstarted",
                "produce": "processing",
                "build": "processing",
                "fix": "processing",
                "register": "delivery_pending",
                "close": "delivery_pending",
                "recover_catalog": "recovery_pending",
            }.get(stage, stage)
        ] += 1
        recovery[j.get("recovery_state", "unknown")] += 1
        pages += j.get("verified_pages", 0)
        if j.get("last_text_at"):
            last = max(last or "", j["last_text_at"])
        durations.update(j.get("seconds", {}))
        calls += j.get("attempts", 0)
        errors += j.get("tool_errors", 0)
        if stage == "delivered":
            finish = datetime.fromisoformat(j["updated"])
            ages.append((now - finish).total_seconds())
            if j.get("started"):
                latency.append(
                    (finish - datetime.fromisoformat(j["started"])).total_seconds()
                )
    week = sum(0 <= a < 604800 for a in ages)
    return dict(
        total=sum(status.values()),
        counts={
            k: status[k]
            for k in "unstarted processing review qa delivered partial_delivery blocked delivery_pending recovery_pending".split()
        },
        pages=pages,
        seconds={k: durations[k] for k in ("production", "review", "qa", "stopped")},
        mean_delivery_seconds=sum(latency) / len(latency) if latency else None,
        delivered_24h=sum(0 <= a < 86400 for a in ages),
        delivered_7d=week,
        target_7d=100,
        remaining_to_target=max(0, 100 - week),
        last_content_at=last,
        recovery=dict(recovery),
        tool_error_rate=errors / calls if calls else None,
    )


def mapping_records(current, additions):
    merged = parse_mapping(current)
    for key, value in additions.items():
        if merged.setdefault(key, value) != value:
            raise ValueError("historical catalog number conflict")
    return [
        dict(input_file_id=k[0], input_sha256=k[1], catalog_number=v)
        for k, v in sorted(merged.items())
    ]
