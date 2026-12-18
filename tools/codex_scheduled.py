"""Dedicated Codex entry point. Production never fetches GitHub or dispatches via Dot."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import platform
import time

from batch_scope import METHOD
from codex_install import (
    ROOT,
    SOURCES,
    activate,
    adopt,
    layout,
    child,
    SYSTEM,
    pin,
    probe,
    read,
    schema,
    verify_scope,
    write,
)
from codex_worker import ScheduledWorker
from cycle_destination import GoogleDestination, STATE
from cycle_migration import file_id
from cycle_store import Busy, Journal, coordinator_lock, encode
from library_cycle import Cycle
from scheduled_support import catalog, dashboard, parse_mapping, mapping_records
from profiles import resolve, deadline
from instruction_memory import load_active_config


def check_options(opts):
    resolve(opts)
    if type(opts.get("continuous", False)) != bool:
        raise ValueError("continuous must be boolean")
    if opts["host_mode"] != "single_persistent_host":
        raise ValueError(
            "ephemeral_host/distributed_workers require an atomic coordinator and fenced destination gateway"
        )
    if (
        opts["execution_mode"] != "codex_scheduled_worker"
        or opts["dispatch_mode"] != opts["execution_mode"]
    ):
        raise ValueError("invalid execution mode")
    for key in (
        "processors",
        "parallel_books",
        "pages_per_chunk",
        "max_seconds",
        "reserve_seconds",
        "watchdog_interval_minutes",
    ):
        if type(opts[key]) is not int or opts[key] < 1:
            raise ValueError(key)
    if (
        opts["reserve_seconds"] >= opts["max_seconds"]
        or opts["on_empty"] not in ("monitor", "stop")
        or type(opts["allow_partial"]) is not bool
    ):
        raise ValueError("invalid budget or queue policy")


def migrate_legacy(dest, old, base, library, opts, release):
    # Only an explicitly designated, already isolated and drained CLI installation.
    if (
        old.get("dispatch_mode", "bound_cli") != "bound_cli"
        or old["hostname"] != platform.node()
        or Path(old["state_dir"]).resolve() != base
        or old["allowed_source_ids"] != "all-in-library"
    ):
        raise ValueError(
            "migration requires the original dedicated CLI host and full worker scope"
        )
    dest.folders = old["folders"]
    dest.sheet = old["spreadsheet_id"]
    dest.inspect(old)
    if dest.meta(old["root_id"]).get("parents") != [library]:
        raise ValueError("legacy worker is outside the authorized library")
    pointer = dest.get(METHOD, "active_method") or {}
    if (
        pointer.get("package_version") != "2.4.0"
        or pointer.get("activation_status") != "active"
    ):
        raise ValueError("expected an active 2.4.0 installation")
    if any(row["stage"] != "delivered" for row in dest.rows(STATE)) or list(
        dest.members(dest.folders["processing"])
    ):
        raise ValueError(
            "finish or recover all existing jobs under the original owner first"
        )
    if (base / "queue.sqlite").exists():
        status = report(base)
        if status["pending_events"] or status["total"] != status["counts"]["delivered"]:
            raise ValueError("local journal has pending jobs or events")
    return dict(
        old,
        library_id=library,
        options=opts,
        pin=release,
        dispatch_mode=opts["dispatch_mode"],
        worker_command=opts["worker_command"],
        private={k: child(dest, old["folders"]["system"], k) for k in SYSTEM},
        partial=child(dest, old["root_id"], "Partial Deliveries"),
        receipts=child(dest, old["root_id"], "Delivery Receipts"),
    )


def install(
    base, root, name, opts, release, upgrade=False, legacy=None, workspace=None
):
    check_options(opts)
    binding = base / "binding.json"
    staged = base / "staged.json"
    prior = (
        read(binding) if binding.exists() else read(staged) if staged.exists() else None
    )
    if workspace and legacy:
        raise ValueError("choose a single migration path")
    if workspace and prior:
        from workspace_map import normalize

        if any(prior.get(k) != v for k, v in normalize(workspace).items()):
            raise ValueError("different workspace map")
    if legacy and not upgrade:
        raise ValueError("legacy migration requires upgrade")
    if upgrade and not prior and not legacy:
        raise ValueError("missing prior binding")
    if prior and "library_id" not in prior:
        if not legacy or read(legacy) != prior:
            raise ValueError(
                "provide --legacy-binding for an isolated 2.4.0 installation"
            )
        prior = None
    if prior and (
        prior["library_id"] != root
        or prior["hostname"] != platform.node()
        or prior["controller"] != name
    ):
        raise ValueError("cannot rebind an existing worker")
    if prior and not upgrade and (prior["pin"] != release or prior["options"] != opts):
        raise ValueError("explicit upgrade required")
    dest = GoogleDestination(dict(folders={}, spreadsheet_id=None))
    account = dest.about.get(fields="user(permissionId)").execute()["user"][
        "permissionId"
    ]
    if legacy and not prior:
        original = read(legacy)
        cfg = migrate_legacy(dest, original, base, root, opts, release)
        backup = base / "binding-2.4.0.json"
        if backup.exists() and read(backup) != original:
            raise ValueError("different legacy backup exists")
        write(backup, original)
    elif prior:
        cfg = dict(
            prior, pin=release, options=opts, worker_command=opts["worker_command"]
        )
    else:
        cfg = dict(
            (
                adopt(dest, workspace, root, True)
                if workspace
                else layout(dest, root, name)
            ),
            controller=name,
            hostname=platform.node(),
            state_dir=str(base),
            account_permission_id=account,
            allowed_source_ids="all-in-library",
            worker_command=opts["worker_command"],
            dispatch_mode=opts["dispatch_mode"],
            options=opts,
            pin=release,
        )
    dest.folders = cfg["folders"]
    dest.sheet = cfg["spreadsheet_id"]
    verify_scope(dest, cfg)
    if prior and cfg != prior and (base / "queue.sqlite").exists():
        stats = report(base)
        if stats["pending_events"] or stats["total"] != sum(
            stats["counts"][k] for k in ("delivered", "partial_delivery", "unstarted")
        ):
            raise ValueError("unreconciled local journal")
    if prior and cfg.get("aliases"):
        schema(dest, verify=True, overrides=cfg.get("tab_titles"))
    schema(dest, overrides=cfg.get("tab_titles"))
    if cfg.get("aliases", dest.aliases) != dest.aliases:
        raise ValueError("changed tab binding")
    if any(k != v for k, v in dest.aliases.items()):
        cfg["aliases"] = dest.aliases
    old = dest.get(METHOD, "active_method")
    if old and not prior and not legacy:
        raise ValueError(
            "existing installation: restore trusted binding and journal before takeover"
        )
    if prior and cfg != prior:
        if any(
            row["stage"] not in ("delivered", "partial_delivery", "queued")
            for row in dest.rows(STATE)
        ):
            raise ValueError(
                "finish or explicitly migrate open versions before upgrade"
            )
    write(base / "staged.json", cfg)
    activate(dest, cfg)
    verify_method(dest, cfg)
    write(binding, cfg)
    return cfg


def verify_method(dest, cfg):
    pointer = dest.get(METHOD, "active_method")

    def decode(value):
        return json.loads(value) if isinstance(value, str) else value

    manifest = decode(
        dest.get(METHOD, pointer["memory_revision"] + ":manifest")[
            "record_content_json"
        ]
    )
    row = dest.get(METHOD, manifest["config_record_id"])
    row["record_content_json"] = decode(row["record_content_json"])
    config = load_active_config(
        pointer, manifest, dest.get(METHOD, "active_method"), row
    )
    if config["cycle_binding"] != cfg:
        raise ValueError("active worker binding changed")


def report(base):
    journal = Journal(base / "queue.sqlite")
    try:
        result = dashboard(
            [json.loads(r[0]) for r in journal.db.execute("SELECT payload FROM jobs")]
        )
        result["pending_events"] = journal.db.execute(
            "SELECT COUNT(*) FROM events WHERE synced=0"
        ).fetchone()[0]
        return result
    finally:
        journal.db.close()


def persist_mapping(base, path):
    with coordinator_lock(base):
        cfg = read(base / "binding.json")
        mapping = base / "catalog-map.json"
        old = read(mapping) if mapping.exists() else {}
        identity = [cfg["root_id"], cfg["spreadsheet_id"], cfg["controller"]]
        if old and old["identity"] != identity:
            raise ValueError("foreign worker mapping")
        write(
            mapping,
            dict(
                identity=identity,
                entries=mapping_records(old.get("entries", []), catalog(path)),
            ),
        )


def stored_mapping(base, cfg):
    path = base / "catalog-map.json"
    if not path.exists():
        return {}
    data = read(path)
    if data["identity"] != [cfg["root_id"], cfg["spreadsheet_id"], cfg["controller"]]:
        raise ValueError("foreign worker mapping")
    return parse_mapping(data["entries"])


def wake(base):
    start = time.monotonic()
    cfg = read(base / "binding.json")
    opts = cfg["options"]
    check_options(opts)
    if cfg["hostname"] != platform.node() or Path(cfg["state_dir"]) != base:
        raise ValueError("not the bound persistent host and journal")
    pin(cfg["pin"])
    dest = GoogleDestination(cfg)
    verify_scope(dest, cfg)
    verify_method(dest, cfg)
    documents = {
        k: (ROOT / v).read_text(encoding="utf-8")
        for k, v in SOURCES.items()
        if k != "coordinator"
    }
    documents["coordinator"] = (ROOT / "prompts/CODEX-CONTENT-FA.txt").read_text(
        encoding="utf-8"
    )
    opts = resolve(opts)
    worker = ScheduledWorker(dict(cfg, options=opts), documents)
    cycle = Cycle(base, dest, worker, cfg["controller"])
    cycle.runbook_commit = cfg["pin"]["commit"]
    cycle.options = opts
    cycle.numbers = stored_mapping(base, cfg)
    cycle.deadline = worker.deadline = deadline(opts, start)
    result = cycle.turn()
    while (
        result["steps"]
        and not result["host_limitation"]
        and (cycle.deadline is None or time.monotonic() < cycle.deadline)
    ):
        dest.indices.clear()
        more = cycle.turn()
        for key in ("steps", "delivered", "text_checkpoints"):
            result[key] += more[key]
        result["host_limitation"] = more["host_limitation"]
        if not more["steps"]:
            break
    metrics = report(base)
    drained = (
        not metrics["pending_events"]
        and sum(
            v
            for k, v in metrics["counts"].items()
            if k not in ("delivered", "partial_delivery")
        )
        == 0
    )
    return dict(
        result, dashboard=metrics, stop_schedule=drained and opts["on_empty"] == "stop"
    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "command",
        choices=["install", "upgrade", "run", "watch", "doctor", "report", "schedule"],
    )
    parser.add_argument("--library")
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--worker", default="CODEX-01")
    parser.add_argument("--options", type=Path)
    parser.add_argument("--legacy-binding", type=Path)
    parser.add_argument("--workspace-map", type=Path)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--apply-adoption", action="store_true")
    parser.add_argument("--mapping", type=Path)
    parser.add_argument("--also", action="append", type=Path, default=[])
    parser.add_argument("--trusted-pin", type=Path)
    args = parser.parse_args()
    if (args.dry_run or args.apply_adoption or args.workspace_map) and (
        args.command != "install"
        or not args.workspace_map
        or args.legacy_binding
        or (args.dry_run and args.apply_adoption)
    ):
        parser.error("workspace adoption requires install and --workspace-map")
    base = args.state.resolve()
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    if args.command == "doctor":
        print(encode(probe(base)))
        return
    if args.command == "report":
        print(encode(report(base)))
        return
    if args.command in ("install", "upgrade"):
        if not args.library:
            parser.error("--library requires the authorized Drive folder URL or ID")
        opts = read(ROOT / "templates/codex.json")
        if (base / "binding.json").exists():
            stored = read(base / "binding.json")
            opts.update(stored.get("options", {}))
            args.worker = stored["controller"]
        if args.options:
            opts.update(read(args.options))
        with coordinator_lock(base):
            release = pin(read(args.trusted_pin) if args.trusted_pin else None)
            workspace = read(args.workspace_map) if args.workspace_map else None
            if workspace is not None and not args.apply_adoption:
                print(
                    encode(
                        adopt(
                            GoogleDestination(dict(folders={}, spreadsheet_id=None)),
                            workspace,
                            file_id(args.library),
                        )
                    )
                )
                return
            info = probe(base)
            cfg = install(
                base,
                file_id(args.library),
                args.worker,
                opts,
                release,
                args.command == "upgrade",
                args.legacy_binding,
                workspace,
            )
            print(
                encode(
                    dict(
                        capabilities=info,
                        inbox=cfg["folders"]["inbox"],
                        sheet=cfg["spreadsheet_id"],
                        schedule="unverified",
                    )
                )
            )
        if args.mapping:
            persist_mapping(base, args.mapping)
        return
    cfg = read(base / "binding.json")
    if args.mapping:
        persist_mapping(base, args.mapping)
    opts = cfg["options"]
    interval = opts["watchdog_interval_minutes"]
    if args.command == "schedule":
        pin(cfg["pin"])
        print(
            encode(
                dict(
                    title=f"Library {cfg['controller']} {cfg['root_id']}",
                    prompt=(ROOT / "prompts/CODEX-WAKE-FA.txt").read_text(
                        encoding="utf-8"
                    )
                    + "\nState: "
                    + str(base)
                    + "\nKit: "
                    + str(ROOT),
                    timing_mode="exact_schedule",
                    schedule=f"BEGIN:VEVENT\nRRULE:FREQ=MINUTELY;INTERVAL={interval}\nEND:VEVENT",
                )
            )
        )
        return
    bases = [base, *[p.resolve() for p in args.also]]
    if len(set(read(p / "binding.json")["root_id"] for p in bases)) != len(bases):
        raise ValueError("parallel books require distinct worker roots")

    def run(path):
        try:
            return wake(path)
        except Busy:
            return dict(status="active", dashboard=report(path))

    with coordinator_lock(base / "watch" if args.command == "watch" else base / "once"):
        while True:
            with ThreadPoolExecutor(
                min(resolve(opts)["parallel_books"], os.cpu_count() or 1)
            ) as pool:
                results = list(pool.map(run, bases))
            print(encode(results), flush=True)
            if args.command == "run" or all(r.get("stop_schedule") for r in results):
                return
            time.sleep(interval * 60)


if __name__ == "__main__":
    try:
        main()
    except Busy:
        print(encode(dict(status="active")))
