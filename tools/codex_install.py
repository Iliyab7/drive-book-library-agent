"""Single-writer provisioning, pinned local runbook and scoped destination checks."""

import hashlib
import importlib.metadata
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from cycle_destination import ACTIVE, STATE, STATE_FIELDS
from cycle_migration import write_rows
from cycle_store import digest, encode, stamp
from instruction_memory import prepare_instructions, SOURCES
from library_state import PACKAGE_VERSION
from validate_kit import validate

ROOT = Path(__file__).resolve().parents[1]
FOLDER = "application/vnd.google-apps.folder"
SHEET = "application/vnd.google-apps.spreadsheet"
METHOD = "روش و تصمیم‌ها"
SYSTEM = (
    "Checkpoints Recovery Logs Package Config Review QA Instructions Reports".split()
)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, data):
    temp = path.with_suffix(".tmp")
    temp.write_text(encode(data), encoding="utf-8")
    temp.replace(path)


def pin(expected=None):
    errors = validate(ROOT)
    if errors:
        raise ValueError(errors)
    manifest = ROOT / "MANIFEST.json"
    if (ROOT / ".git").exists():

        def git(*args):
            return subprocess.check_output(["git", *args], cwd=ROOT)

        commit = git("rev-parse", "HEAD").decode().strip()
        if git("show", commit + ":MANIFEST.json") != manifest.read_bytes():
            raise ValueError("manifest differs from commit")
    else:
        if not expected:
            raise ValueError(
                "archive requires externally verified commit and manifest digest"
            )
        commit = expected["commit"]
    actual = dict(commit=commit, manifest=digest(manifest), version=PACKAGE_VERSION)
    if not re.fullmatch("[0-9a-f]{40}", commit) or (expected and actual != expected):
        raise ValueError("installation pin changed")
    return actual


def probe(base):
    from pypdf import PdfReader

    cache = base / "capabilities.json"
    tools = {}
    for name in ("node", "codex", "pdftoppm", "pdfinfo", "tesseract"):
        exe = shutil.which(name)
        tools[name] = [exe, Path(exe).stat().st_mtime_ns] if exe else None

    def version(name):
        try:
            return importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            return None

    versions = {
        name: version(name)
        for name in (
            "pypdf",
            "markdown-it-py",
            "mdit-py-plugins",
            "google-api-python-client",
            "PyMuPDF",
            "openpyxl",
        )
    }
    info = dict(
        python=sys.version,
        environment=sys.executable,
        tools=tools,
        packages=versions,
        manifest=digest(ROOT / "MANIFEST.json"),
        fonts=[p.name for p in (ROOT / "assets/fonts").glob("*.ttf")],
    )
    if tools["tesseract"]:
        info["ocr"] = subprocess.run(
            ["tesseract", "--list-langs"], capture_output=True, text=True
        ).stdout.splitlines()[1:]
    cmd = ["node", str(ROOT / "tools/browser.mjs")]
    try:
        info["browser"] = json.loads(
            subprocess.check_output(cmd, stderr=subprocess.PIPE, timeout=20)
        )
        if exe := info["browser"].get("executable"):
            info["browser"]["mtime"] = Path(exe).stat().st_mtime_ns
        if cache.exists() and read(cache) == dict(info, a4=True):
            return read(cache)
        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / "fa.pdf"
            subprocess.run(
                [*cmd, str(pdf)], check=True, capture_output=True, timeout=60
            )
            pages = PdfReader(pdf).pages
            info["a4"] = (
                len(pages) == 1
                and abs(float(pages[0].mediabox.width) - 595) < 2
                and abs(float(pages[0].mediabox.height) - 842) < 2
                and bool(pages[0].extract_text().strip())
            )
    except (OSError, ValueError, subprocess.SubprocessError):
        info["a4"] = False
    write(cache, info)
    return info


def child(dest, parent, name, mime=FOLDER):
    matches = [m for m in dest.members(parent) if m["name"] == name]
    if len(matches) > 1 or (matches and matches[0]["mimeType"] != mime):
        raise ValueError("ambiguous worker resource: " + name)
    if matches:
        key = matches[0]["id"]
    elif mime == FOLDER:
        key = dest.reserve()
        dest.folder(key, parent, name)
    else:
        # Workspace documents do not support pre-generated IDs. Re-list after an ambiguous response.
        key = dest.drive.create(
            body=dict(name=name, mimeType=mime, parents=[parent]),
            fields="id",
            supportsAllDrives=True,
        ).execute()["id"]
    check_child(dest, key, parent, mime)
    return key


def check_child(dest, key, parent, mime=FOLDER):
    m = dest.meta(key)
    if (
        m.get("parents") != [parent]
        or m.get("trashed")
        or m["mimeType"] != mime
        or not m["capabilities"]["canEdit"]
    ):
        raise ValueError("invalid resource scope")


def layout(dest, root, worker):
    if not re.fullmatch("CODEX-[0-9]+", worker) or not re.fullmatch(
        "[a-zA-Z0-9_-]+", root
    ):
        raise ValueError("invalid worker or library ID")
    base = child(dest, root, worker)
    folders = {
        name.lower().strip("_"): child(dest, base, name)
        for name in ("Inbox", "Processing", "Output", "_system")
    }
    private = {name: child(dest, folders["system"], name) for name in SYSTEM}
    return dict(
        library_id=root,
        root_id=base,
        folders=folders,
        private=private,
        partial=child(dest, base, "Partial Deliveries"),
        receipts=child(dest, base, "Delivery Receipts"),
        spreadsheet_id=child(dest, base, worker + " Library", SHEET),
    )


def schema(dest, verify=False, *, plan=False, overrides=None):
    from workspace_map import titles

    tabs = read(ROOT / "templates/sheets.schema.json")["tabs"]
    api = dest.sheets
    sid = dest.sheet
    props = api.get(
        spreadsheetId=sid,
        fields="sheets(properties(title,sheetId,gridProperties(columnCount)))",
    ).execute()
    existing = {s["properties"]["title"]: s["properties"] for s in props["sheets"]}
    aliases = titles(tabs, existing, overrides or {})
    dest.aliases = aliases
    ranges = [f"'{name}'!1:2" for name in aliases.values() if name in existing]
    values = (
        api.values()
        .batchGet(spreadsheetId=sid, ranges=ranges, valueRenderOption="FORMULA")
        .execute()["valueRanges"]
        if ranges
        else []
    )
    rows = {
        r.split("'")[1]: v.get("values", [])
        for r, v in zip(ranges, values, strict=True)
    }
    requests = schema_requests(tabs, aliases, existing, rows)
    if plan:
        return requests
    if requests:
        if verify:
            raise ValueError("schema readback failed")
        api.batchUpdate(spreadsheetId=sid, body=dict(requests=requests)).execute()
        schema(dest, True, overrides=overrides)


def verify_scope(dest, cfg):
    dest.inspect(cfg)
    dest.aliases = cfg.get("aliases", {})
    dest.worker_root = cfg["root_id"]
    check_child(dest, cfg["root_id"], cfg["library_id"])
    for name in ("partial", "receipts"):
        parent = cfg["root_id"]
        if name == "partial" and dest.meta(cfg[name]).get("parents") == [
            cfg["folders"]["output"]
        ]:
            parent = cfg["folders"]["output"]
        check_child(dest, cfg[name], parent)
        setattr(dest, name, cfg[name])
    for key in cfg["private"].values():
        check_child(dest, key, cfg["folders"]["system"])
    if cfg["private"]:
        dest.checkpoints = cfg["private"]["Checkpoints"]
    if cfg.get("backup_id"):
        validate_ownership(dest, cfg)


def activate(dest, cfg):
    rev = "codex-" + hashlib.sha256(encode(cfg).encode()).hexdigest()[:24]
    old = dest.get(METHOD, "active_method") or {}
    if old.get("memory_revision") == rev and old.get("activation_status") == "active":
        return
    config = dict(
        package_version=PACKAGE_VERSION,
        cycle_binding=cfg,
        runtime=cfg["options"],
        schedule=dict(interval=cfg["options"]["watchdog_interval_minutes"]),
        coordination=dict(controller=cfg["controller"]),
        locations={
            name: dict(reference=dest.url(key))
            for name, key in dict(
                catalog=dest.sheet,
                shared_memory=dest.sheet,
                files=cfg["root_id"],
                checkpoints=dest.checkpoints,
            ).items()
        },
        **{name + "_url": dest.url(key, True) for name, key in dest.folders.items()},
    )
    packet = prepare_instructions(cfg["pin"]["commit"], rev, config)
    for row in [
        *packet["rows"],
        packet["config"],
        dict(record_id=rev + ":manifest", record_content_json=packet["manifest"]),
    ]:
        dest.upsert(METHOD, row)
    dest.upsert(
        METHOD,
        dict(
            packet["pointer"],
            activation_status="active",
            previous_memory_revision=old.get("memory_revision", ""),
        ),
    )


def adopt(dest, workspace, root, apply=False):
    """Plan with reads only. Never take over an active controller."""
    from workspace_map import normalize

    cfg = normalize(workspace)
    if root != cfg["library_id"]:
        raise ValueError("library mismatch")
    cfg.update(
        private={},
        account_permission_id=dest.about.get(fields="user(permissionId)").execute()[
            "user"
        ]["permissionId"],
    )
    dest.sheet = cfg["spreadsheet_id"]
    dest.folders = cfg["folders"]
    verify_scope(dest, cfg)
    validate_ownership(dest, cfg)
    changes = schema(dest, plan=True, overrides=cfg["tab_titles"])
    cfg["aliases"] = dest.aliases
    properties = dest.sheets.get(
        spreadsheetId=dest.sheet, fields="sheets(properties(title))"
    ).execute()
    found = {row["properties"]["title"] for row in properties["sheets"]}
    if dest.aliases[METHOD] in found and dest.get(METHOD, "active_method"):
        raise ValueError("restore the existing controller binding instead of adopting")
    if dest.aliases[STATE] in found and any(
        r.get("stage") not in ("delivered", "partial_delivery")
        for r in dest.rows(STATE)
    ):
        raise ValueError("resolve existing jobs with their original owner")
    children = list(dest.members(cfg["folders"]["system"]))
    missing = []
    for name in SYSTEM:
        matches = [m for m in children if m["name"] == name]
        if len(matches) > 1 or (matches and matches[0]["mimeType"] != FOLDER):
            raise ValueError("ambiguous system resource")
        if not matches:
            missing.append(name)
    if not apply:
        return dict(
            aliases=dest.aliases,
            backup_required=True,
            requests=changes,
            missing_folders=missing,
        )
    backup = dest.drive.copy(
        fileId=dest.sheet,
        supportsAllDrives=True,
        fields="id",
        body=dict(name="Pre-adoption " + stamp(), parents=[dest.folders["system"]]),
    ).execute()["id"]
    check_child(dest, backup, dest.folders["system"], SHEET)
    cfg.update(
        backup_id=backup,
        private={name: child(dest, dest.folders["system"], name) for name in SYSTEM},
    )
    if changes != schema(dest, plan=True, overrides=cfg["tab_titles"]):
        raise ValueError("workspace changed after plan")
    return cfg


def validate_ownership(dest, cfg):
    keys = [
        cfg["root_id"],
        *cfg["folders"].values(),
        cfg["partial"],
        cfg["receipts"],
        dest.sheet,
        *cfg["private"].values(),
    ]
    if len(set(keys)) != len(keys):
        raise ValueError("worker resources overlap")
    for key in keys:
        if dest.meta(key).get("ownedByMe") is not True:
            raise ValueError("adoption requires verified resource ownership")


def schema_requests(tabs, aliases, existing, rows):
    """Pure migration plan shared with the connector-only path."""
    from workspace_map import equivalent, formula as projection

    requests = []
    new = max(p["sheetId"] for p in existing.values()) + 1
    for tab in tabs:
        name = aliases[tab["title"]]
        fields = tab["fields"]
        old = rows.get(name, [])
        header = old[0] if old else []
        if name not in existing:
            key = new
            new += 1
            requests.append(
                dict(
                    addSheet=dict(
                        properties=dict(
                            title=name,
                            sheetId=key,
                            rightToLeft=True,
                            gridProperties=dict(
                                columnCount=max(26, len(fields)),
                                rowCount=1000,
                                frozenRowCount=1,
                            ),
                        )
                    )
                )
            )
        else:
            key = existing[name]["sheetId"]
            if not header and len(old) > 1:
                raise ValueError("unrecognized worksheet")
            if header and (
                header[0] != fields[0]
                or len(set(header)) != len(header)
                or (tab.get("read_only") or tab["title"] == STATE)
                and header[: len(fields)] != fields
            ):
                raise ValueError("incompatible schema: " + name)
            missing = [v for v in fields if v not in header]
            extra = (
                len(header)
                + len(missing)
                - existing[name]["gridProperties"]["columnCount"]
            )
            if extra > 0:
                requests.append(
                    dict(
                        appendDimension=dict(
                            sheetId=key, dimension="COLUMNS", length=extra
                        )
                    )
                )
        missing = [v for v in fields if v not in header]
        if missing:
            update = write_rows(key, [missing])
            update["updateCells"]["start"]["columnIndex"] = len(header)
            requests.append(update)
        if tab.get("read_only"):
            formula = projection(tab["title"], aliases)
            current = old[1][0] if len(old) > 1 and old[1] else ""
            if not equivalent(current, formula, aliases[STATE]):
                legacy = formula.replace(
                    f",'{aliases[STATE]}'!C2:C<>\"partial_delivery\"", ""
                )
                if current and (
                    tab["title"] != ACTIVE
                    or not equivalent(current, legacy, aliases[STATE])
                ):
                    raise ValueError("unrecognized projection")
                update = write_rows(key, [[dict(formulaValue=formula)]])
                update["updateCells"]["start"]["rowIndex"] = 1
                requests.append(update)
    return requests
