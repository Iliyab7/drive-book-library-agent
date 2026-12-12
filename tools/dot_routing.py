"""Book-level executor selection for a Dot coordinating its own library lane."""

from __future__ import annotations

import hashlib
import json

from cycle_store import Journal, coordinator_lock, encode
from model_policy import EFFORT, MODEL
from cycle_migration import visible_cursor


DOT_LIMIT = 10
OPEN = {"queued", "produce", "build", "review", "qa", "fix", "recover_catalog", "register", "close"}


def plan_routes(jobs, controller, allowed=None):
    """Consume the complete canonical snapshot, including this Dot's running books."""
    eligible = {}
    for job in jobs:
        if allowed is not None and job["source"] not in allowed:
            continue
        if job["stage"] not in OPEN or job.get("owner") != controller or job.get("external_owner"):
            continue
        # A previous executor must be reconciled before any fresh dispatch.
        if (
            job.get("identity_conflict")
            or job.get("worker")
            or job.get("op")
            or job.get("launched")
        ):
            continue
        key = job["id"]
        if key in eligible and eligible[key] != job:
            raise ValueError("conflicting records for a book version")
        eligible[key] = job

    count = len(eligible)
    preferred = "codex_cloud" if count > DOT_LIMIT else "dot"
    actions = []
    for key, job in sorted(
        eligible.items(), key=lambda item: (
            item[1]["stage"] == "queued",
            item[1].get("recovery_priority", 0),
            int(item[1].get("legacy_queue_number") or 0),
            item[0],
        )
    ):
        route = job.get("dot_assignment")
        if route is None:
            action, executor = "reserve", preferred
        else:
            executor = route["executor"]
            if executor == "dot":
                action = "continue_dot"
            elif executor == "codex_cloud":
                action = "follow_cloud_task" if route.get("task_ref") else "reconcile_cloud_intent"
            else:
                raise ValueError("unknown assigned executor")
        actions.append(
            dict(
                id=key,
                source=job["source"],
                stage=job["stage"],
                next_page=visible_cursor(job) or None,
                checkpoint=job.get("checkpoint"),
                recovery_reference=job.get("recovery_reference"),
                queue_number=job.get("legacy_queue_number"),
                audit_only=job.get("recovery_audit_only", False),
                executor=executor,
                action=action,
                assignment=route,
            )
        )
    return dict(
        eligible_count=count,
        new_executor=preferred if count else None,
        model=MODEL,
        reasoning_effort=EFFORT,
        actions=actions,
    )


def native_turn(cycle, command, *, book=None, task=None, token=None, model=None, effort=None):
    """Serialize intent and read it back before the caller uses its native Dot tools."""
    from cycle_destination import STATE

    with coordinator_lock(cycle.base):
        journal = cycle.journal = Journal(cycle.base / "queue.sqlite")
        try:
            cycle.refresh_queue()
            jobs = (journal.get(key) for key in journal.candidates())
            plan = plan_routes(jobs, cycle.controller, cycle.allowed)
            if command == "routes":
                return plan
            action = next((a for a in plan["actions"] if a["id"] == book), None)
            if not action:
                raise ValueError("version outside eligible work")
            job = journal.get(book)
            if cycle.runbook_commit:
                job["instructions_commit"] = cycle.runbook_commit
            route = job.get("dot_assignment")
            if command == "assign":
                if route:
                    return action
                identity = [
                    cycle.controller,
                    job["id"],
                    job["sha"],
                    job.get("run_id"),
                    job["sequence"],
                ]
                key = hashlib.sha256(encode(identity).encode()).hexdigest()
                route = dict(
                    executor=action["executor"],
                    token=key,
                    eligible_count=plan["eligible_count"],
                    model=MODEL,
                    reasoning_effort=EFFORT,
                )
                job["dot_assignment"] = route
                journal.save(job, "dot_executor_reserved")
                action["action"] = (
                    "create_cloud_task" if route["executor"] == "codex_cloud" else "continue_dot"
                )
            elif command == "attach":
                if (
                    not task
                    or not task.strip()
                    or not route
                    or route["executor"] != "codex_cloud"
                    or route["token"] != token
                ):
                    raise ValueError(
                        "require the matching cloud intent and a native task reference"
                    )
                if (model, effort) != (MODEL, EFFORT):
                    raise ValueError("require native task settings readback: GPT-6.2 Sol / medium")
                if route.get("task_ref") and route["task_ref"] != task:
                    raise ValueError("another native task already owns this version")
                if not route.get("task_ref"):
                    for (data,) in journal.db.execute(
                        "SELECT payload FROM jobs WHERE id != ?", (book,)
                    ):
                        if (json.loads(data).get("dot_assignment") or {}).get("task_ref") == task:
                            raise ValueError("native task already assigned to another book")
                    route["task_ref"] = task
                    journal.save(job, "cloud_task_linked")
                action["action"] = "follow_cloud_task"
            else:
                raise ValueError("unknown routing operation")
            cycle.sync()
            saved = json.loads(cycle.dest.get(STATE, book)["record_json"])
            if saved.get("dot_assignment") != route:
                raise ValueError("assignment readback mismatch")
            action["assignment"] = route
            return action
        finally:
            journal.db.close()
