"""Drive/Sheets destination and file-backed integration test double (same coordinator)."""

from __future__ import annotations

import json
import mimetypes
import os
import shutil
import uuid
from pathlib import Path

from cycle_store import digest, encode

STATE = "وضعیت نسخه‌ها"
PARTIAL = "تحویل ناقص"
ACTIVE = "صف پردازش"
DELIVERED = "تحویل‌شده‌ها"
CATALOG = "کتاب‌ها"
RUNS = "پردازش‌ها"
REVIEWS = "بازبینی و QA"
EVENTS = "رویدادها"
STATE_FIELDS = [
    "book_version_id",
    "input_file_id",
    "stage",
    "next_page",
    "worker_reference",
    "checkpoint",
    "next_action",
    "updated",
    "title",
    "folder_url",
    "pdf_url",
    "original_md_url",
    "translation_md_url",
    "translation_html_url",
    "revision",
    "record_json",
]
ROLES = {
    "original.pdf": "pdf_url",
    "original.md": "original_md_url",
    "translation.fa.md": "translation_md_url",
    "translation.fa.html": "translation_html_url",
}


class LocalDestination:
    """Isolated directory, never presented as a Google account."""

    def __init__(self, base):
        self.base = Path(base)
        self.base.mkdir(parents=True, exist_ok=True)
        for folder in ("inbox", "processing", "output", "system", "tables"):
            (self.base / folder).mkdir(exist_ok=True)
        self.folders = {k: k for k in ("inbox", "processing", "output", "system")}

    def under(self, key, ancestor):
        return self.path(key).is_relative_to(self.path(ancestor))

    def reserve(self):
        return uuid.uuid4().hex

    def path(self, key):
        for p in self.base.rglob("*"):
            if (
                not p.is_relative_to(self.base / "tables")
                and p.name.split("~")[0] == key
            ):
                return p
        raise FileNotFoundError(key)

    def members(self, folder):
        for p in sorted(self.path(folder).iterdir()):
            if "~" in p.name:
                key, name = p.name.split("~", 1)
                yield dict(
                    id=key,
                    name=name,
                    folder=p.is_dir(),
                    sha256Checksum=digest(p) if p.is_file() else None,
                )

    def folder(self, key, parent, name):
        p = self.path(parent) / (key + "~" + name)
        p.mkdir(exist_ok=True)
        return key

    def put(self, key, parent, name, path):
        p = self.path(parent) / (key + "~" + name)
        if p.exists():
            if digest(p) != digest(path):
                raise ValueError("immutable artifact collision")
        else:
            tmp = p.with_name(".pending-" + key)
            shutil.copyfile(path, tmp)
            os.replace(tmp, p)

    def replace(self, key, parent, name, path, expected):
        p = self.path(key)
        if p.parent != self.path(parent) or digest(p) not in (expected, digest(path)):
            raise ValueError("revision changed before repair")
        tmp = p.with_name(".repair-" + key)
        shutil.copyfile(path, tmp)
        os.replace(tmp, p)
        self.move(key, parent, parent, name)

    def blob(self, key, parent):
        try:
            p = self.path(key)
        except FileNotFoundError:
            return None
        if p.parent != self.path(parent):
            raise ValueError("reserved blob in unexpected folder")
        return {"id": key, "sha": digest(p)}

    def download(self, key, path):
        shutil.copyfile(self.path(key), path)

    def move(self, key, old, new, name):
        p = self.path(key)
        target = self.path(new) / (key + "~" + name)
        if p != target:
            if p.parent not in (self.path(old), self.path(new)):
                raise ValueError("unexpected source parent")
            p.rename(target)
        if self.path(key) != target:
            raise ValueError("move readback failed")

    def url(self, key, folder=False):
        return "fixture://" + key

    def rows(self, tab):
        p = self.base / "tables" / tab
        if p.exists():
            for child in sorted(p.glob("*.json")):
                yield json.loads(child.read_text(encoding="utf-8"))

    def get(self, tab, key):
        return next((r for r in self.rows(tab) if next(iter(r.values())) == key), None)

    def upsert(self, tab, row):
        if tab in (ACTIVE, DELIVERED, PARTIAL):
            raise ValueError("derived views are read-only")
        import hashlib

        key = str(next(iter(row.values())))
        path = (
            self.base
            / "tables"
            / tab
            / (hashlib.sha256(key.encode()).hexdigest() + ".json")
        )
        path.parent.mkdir(exist_ok=True)
        old = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        old.update(row)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(old, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)


class GoogleDestination:
    """Authenticated user OAuth/ADC on the single configured host. No credential provisioning."""

    def __init__(self, config, credentials=None):
        import google.auth
        from googleapiclient.http import HttpRequest
        from scheduled_support import retry

        class Request(HttpRequest):
            def execute(self, *args, **kwargs):
                send = super().execute
                # Appends, provisioning and structural changes need rediscovery on lost ACK.
                if (
                    self.method == "GET"
                    or self.method == "PUT"
                    or "values:batchUpdate" in self.uri
                ):
                    return retry(lambda: send(*args, **kwargs))
                return send(*args, **kwargs)

        from googleapiclient.discovery import build

        if credentials is None:
            credentials, _ = google.auth.default(
                scopes=[
                    "https://www.googleapis.com/auth/drive",
                    "https://www.googleapis.com/auth/spreadsheets",
                ]
            )
        self.drive = build(
            "drive",
            "v3",
            credentials=credentials,
            requestBuilder=Request,
            cache_discovery=False,
        ).files()
        self.about = build(
            "drive",
            "v3",
            credentials=credentials,
            requestBuilder=Request,
            cache_discovery=False,
        ).about()
        self.sheets = build(
            "sheets",
            "v4",
            credentials=credentials,
            requestBuilder=Request,
            cache_discovery=False,
        ).spreadsheets()
        self.sheet = config["spreadsheet_id"]
        self.folders = config["folders"]
        self.headers = {}
        self.indices = {}

    def inspect(self, config):
        principal = self.about.get(fields="user(permissionId,emailAddress)").execute()[
            "user"
        ]
        if principal.get("permissionId") != config["account_permission_id"]:
            raise ValueError("connected Google account differs from bound account")
        if (
            set(self.folders) != {"inbox", "processing", "output", "system"}
            or len(set(self.folders.values())) != 4
        ):
            raise ValueError("distinct inbox/processing/output/system required")
        for key in [*self.folders.values(), self.sheet]:
            m = self.meta(key)
            mime = (
                "application/vnd.google-apps.spreadsheet"
                if key == self.sheet
                else "application/vnd.google-apps.folder"
            )
            if (
                config["root_id"] not in m.get("parents", [])
                or m["mimeType"] != mime
                or m.get("trashed")
            ):
                raise ValueError("destination type or root mismatch")
            if not m.get("capabilities", {}).get("canEdit") or (
                key != self.sheet and not m["capabilities"].get("canAddChildren")
            ):
                raise ValueError(
                    "destination lacks edit/add capability for the bound controller"
                )
        return principal["permissionId"]

    def under(self, key, ancestor):
        seen = set()
        while key not in seen:
            if key == ancestor:
                return True
            seen.add(key)
            parents = self.meta(key).get("parents", [])
            if len(parents) != 1:
                return False
            key = parents[0]
        return False

    def meta(self, key):
        return self.drive.get(
            fileId=key,
            supportsAllDrives=True,
            fields="id,name,parents,ownedByMe,trashed,mimeType,sha256Checksum,size,capabilities(canEdit,canAddChildren)",
        ).execute()

    def reserve(self):
        return self.drive.generateIds(count=1, space="drive").execute()["ids"][0]

    def members(self, folder):
        token = None
        while True:
            page = self.drive.list(
                q=f"'{folder}' in parents and trashed=false",
                pageToken=token,
                supportsAllDrives=True,
                includeItemsFromAllDrives=True,
                pageSize=100,
                fields="nextPageToken,incompleteSearch,files(id,name,mimeType,sha256Checksum)",
            ).execute()
            if page.get("incompleteSearch"):
                raise RuntimeError("Drive reported incomplete search")
            for item in page.get("files", []):
                yield dict(
                    item,
                    folder=item["mimeType"] == "application/vnd.google-apps.folder",
                )
            token = page.get("nextPageToken")
            if not token:
                return

    def _create(self, key, parent, name, mime, media=None):
        from googleapiclient.errors import HttpError

        self.guard(parent)
        body = dict(id=key, name=name, parents=[parent], mimeType=mime)
        try:
            self.drive.create(
                body=body, media_body=media, fields="id", supportsAllDrives=True
            ).execute()
        except HttpError as err:
            if err.resp.status != 409:
                raise
        m = self.meta(key)
        if (
            m["name"] != name
            or parent not in m.get("parents", [])
            or m.get("trashed")
            or m["mimeType"] != mime
        ):
            raise ValueError("reserved ID readback mismatch")
        return m

    def folder(self, key, parent, name):
        self._create(key, parent, name, "application/vnd.google-apps.folder")

    def put(self, key, parent, name, path):
        from googleapiclient.http import MediaFileUpload

        mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
        m = self._create(
            key,
            parent,
            name,
            mime,
            MediaFileUpload(str(path), mimetype=mime, resumable=True),
        )
        if m.get("sha256Checksum") != digest(path):
            raise ValueError("uploaded file hash mismatch")

    def replace(self, key, parent, name, path, expected):
        from googleapiclient.http import MediaFileUpload

        self.guard(parent)
        m = self.meta(key)
        new = digest(path)
        if (
            m.get("parents") != [parent]
            or m.get("trashed")
            or m.get("sha256Checksum") not in (new, expected)
        ):
            raise ValueError("destination revision changed before repair")
        if m.get("sha256Checksum") != new or m["name"] != name:
            self.drive.update(
                fileId=key,
                body={"name": name},
                supportsAllDrives=True,
                media_body=MediaFileUpload(str(path), resumable=True),
            ).execute()
        if self.meta(key).get("sha256Checksum") != new:
            raise ValueError("corrected artifact readback failed")

    def blob(self, key, parent):
        from googleapiclient.errors import HttpError

        try:
            m = self.meta(key)
        except HttpError as err:
            if err.resp.status == 404:
                return None
            raise
        if (
            m.get("parents") != [parent]
            or m.get("trashed")
            or not m.get("sha256Checksum")
        ):
            raise ValueError("remote operation location or hash invalid")
        return {"id": key, "sha": m["sha256Checksum"]}

    def download(self, key, path):
        from googleapiclient.http import MediaIoBaseDownload

        with Path(path).open("wb") as out:
            reader = MediaIoBaseDownload(
                out, self.drive.get_media(fileId=key, supportsAllDrives=True)
            )
            done = False
            while not done:
                _, done = reader.next_chunk(num_retries=2)

    def move(self, key, old, new, name):
        self.guard(old)
        self.guard(new)
        m = self.meta(key)
        parents = m.get("parents", [])
        if m.get("trashed") or parents not in ([old], [new]):
            raise ValueError("unexpected source location")
        updates = {} if parents == [new] else {"addParents": new, "removeParents": old}
        if updates or m["name"] != name:
            self.drive.update(
                fileId=key, body={"name": name}, supportsAllDrives=True, **updates
            ).execute()
        m = self.meta(key)
        if m["parents"] != [new] or m["name"] != name:
            raise ValueError("move readback failed")

    def url(self, key, folder=False):
        return (
            "https://drive.google.com/drive/folders/"
            if folder
            else "https://drive.google.com/open?id="
        ) + key

    def title(self, tab):
        return getattr(self, "aliases", {}).get(tab, tab)

    def values(self, tab, bounds):
        tab = self.title(tab)
        a1 = "'" + tab.replace("'", "''") + "'!" + bounds
        return (
            self.sheets.values()
            .get(spreadsheetId=self.sheet, range=a1)
            .execute()
            .get("values", [])
        )

    def header(self, tab):
        if tab not in self.headers:
            self.headers[tab] = self.values(tab, "1:1")[0]
        return self.headers[tab]

    def rows(self, tab):
        header = self.header(tab)
        props = self.sheets.get(
            spreadsheetId=self.sheet,
            fields="sheets(properties(title,gridProperties(rowCount)))",
        ).execute()
        count = next(
            x["properties"]["gridProperties"]["rowCount"]
            for x in props["sheets"]
            if x["properties"]["title"] == self.title(tab)
        )
        for first in range(2, count + 1, 150):
            for row in self.values(tab, f"{first}:{min(count, first + 149)}"):
                if row and row[0]:
                    yield dict(zip(header, row))

    def index(self, tab):
        if tab not in self.indices:
            index = {}
            for n, row in enumerate(self.values(tab, "A2:A"), 2):
                if row and row[0]:
                    if row[0] in index:
                        index[row[0]] = None
                    else:
                        index[row[0]] = n
            self.indices[tab] = index
        return self.indices[tab]

    def get(self, tab, key):
        idx = self.index(tab)
        if key not in idx:
            return None
        if idx[key] is None:
            raise ValueError(f"duplicate identity in {tab}")
        row = self.values(tab, f"{idx[key]}:{idx[key]}")
        if not row or not row[0] or row[0][0] != key:
            raise ValueError("row moved while controller running")
        return dict(zip(self.header(tab), row[0]))

    def upsert(self, tab, row):
        if tab in (ACTIVE, DELIVERED, PARTIAL):
            raise ValueError("derived views are read-only")
        from scheduled_support import retry

        def reconcile():
            try:
                self._upsert(tab, row)
            except Exception:
                self.indices.pop(tab, None)
                raise

        retry(reconcile)

    def guard(self, parent):
        if getattr(self, "worker_root", None) and not self.under(
            parent, self.worker_root
        ):
            raise ValueError("outside bound worker root")

    def _upsert(self, tab, row):
        key = next(iter(row.values()))
        old = self.get(tab, key)
        header = self.header(tab)
        if header[0] != next(iter(row)) or not set(row).issubset(header):
            raise ValueError(f"destination header mismatch: {tab}")
        values = {**(old or {}), **row}

        def cell(v):
            return encode(v) if isinstance(v, (dict, list)) else v

        cells = [cell(values.get(h, "")) for h in header]
        if tab == EVENTS and old:
            if any(
                str(old.get(k, "")) != str(cell(v))
                for k, v in row.items()
                if v is not None
            ):
                raise ValueError("event ID collision")
            return
        if old is None:
            # One bound writer; re-index after an ambiguous response before ANY retry.
            self.indices.pop(tab, None)
            self.sheets.values().append(
                spreadsheetId=self.sheet,
                range=f"'{self.title(tab)}'!A:A",
                valueInputOption="RAW",
                insertDataOption="INSERT_ROWS",
                body={"values": [cells]},
            ).execute()
        else:
            n = self.index(tab)[key]

            # Touch only owned fields. Rewriting formatted values across an old row destroys
            # formulas, rich links and unrelated owner-entered columns.
            def letter(index):
                value = ""
                while index:
                    index, remainder = divmod(index - 1, 26)
                    value = chr(65 + remainder) + value
                return value

            edits = [
                {
                    "range": f"'{self.title(tab)}'!{letter(header.index(k) + 1)}{n}",
                    "values": [[cell(v)]],
                }
                for k, v in row.items()
                if v is not None and str(old.get(k, "")) != str(cell(v))
            ]
            if edits:
                self.sheets.values().batchUpdate(
                    spreadsheetId=self.sheet,
                    body={"valueInputOption": "RAW", "data": edits},
                ).execute()
        check = self.get(tab, key)
        if not check or any(
            str(check.get(h, "")) != str(cell(v))
            for h, v in row.items()
            if v not in (None, "")
        ):
            raise ValueError(f"registration readback failed: {tab}")

    def project(self, rows):
        """One atomic batch for event/run/state, with exact readback before outbox ACK."""
        from scheduled_support import retry

        def apply():
            if not hasattr(self, "sheet_ids"):
                data = self.sheets.get(
                    spreadsheetId=self.sheet, fields="sheets(properties(title,sheetId))"
                ).execute()
                self.sheet_ids = {
                    s["properties"]["title"]: s["properties"]["sheetId"]
                    for s in data["sheets"]
                }
            changes = []
            ranges = []
            expected = []
            for tab, row in rows:
                key = next(iter(row.values()))
                header = self.header(tab)
                if header[0] != next(iter(row)) or not set(row) <= set(header):
                    raise ValueError("projection header mismatch")
                index = self.index(tab)
                sid = self.sheet_ids[self.title(tab)]
                if key not in index:
                    number = max([1, *[n for n in index.values() if n]]) + 1
                    cells = [
                        dict(userEnteredValue=dict(stringValue=str(row.get(k, ""))))
                        for k in header
                    ]
                    changes.append(
                        dict(
                            appendCells=dict(
                                sheetId=sid,
                                rows=[dict(values=cells)],
                                fields="userEnteredValue",
                            )
                        )
                    )
                    index[key] = number
                else:
                    number = index[key]
                    if not number:
                        raise ValueError("ambiguous projection identity")
                    if tab != EVENTS:
                        old = self.get(tab, key)
                        for k, v in row.items():
                            if str(old.get(k, "")) != str(v):
                                start = dict(
                                    sheetId=sid,
                                    rowIndex=number - 1,
                                    columnIndex=header.index(k),
                                )
                                changes.append(
                                    dict(
                                        updateCells=dict(
                                            start=start,
                                            rows=[
                                                dict(
                                                    values=[
                                                        dict(
                                                            userEnteredValue=dict(
                                                                stringValue=str(v)
                                                            )
                                                        )
                                                    ]
                                                )
                                            ],
                                            fields="userEnteredValue",
                                        )
                                    )
                                )
                ranges.append(f"'{self.title(tab)}'!{number}:{number}")
                expected.append((header, row))
            if changes:
                self.sheets.batchUpdate(
                    spreadsheetId=self.sheet, body=dict(requests=changes)
                ).execute()
            actual = (
                self.sheets.values()
                .batchGet(spreadsheetId=self.sheet, ranges=ranges)
                .execute()["valueRanges"]
            )
            for (header, row), value in zip(expected, actual, strict=True):
                result = dict(zip(header, (value.get("values") or [[]])[0]))
                if any(str(result.get(k, "")) != str(v) for k, v in row.items()):
                    raise ValueError(
                        "projection readback mismatch; re-index before retry"
                    )

        def reconcile():
            try:
                apply()
            except Exception:
                for tab, _ in rows:
                    self.indices.pop(tab, None)
                raise

        retry(reconcile)
