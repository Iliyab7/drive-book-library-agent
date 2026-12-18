"""Shared canonical identities for the Google adapter and agent-side observations."""

import re
from cycle_destination import STATE
from cycle_migration import view_formula

FIELDS = (
    "library_root_id",
    "worker_root_id",
    "inbox_folder_id",
    "processing_folder_id",
    "output_folder_id",
    "partial_deliveries_folder_id",
    "receipts_folder_id",
    "system_folder_id",
    "spreadsheet_id",
)


def normalize(data):
    if "folders" in data:
        data = dict(
            zip(
                FIELDS,
                [
                    data["library_id"],
                    data["root_id"],
                    *[data["folders"][k] for k in ("inbox", "processing", "output")],
                    data["partial"],
                    data["receipts"],
                    data["folders"]["system"],
                    data["spreadsheet_id"],
                ],
            ),
            tab_titles=data.get("tab_titles", {}),
        )
    ids = [data[k] for k in FIELDS]
    if any(
        not isinstance(i, str) or not re.fullmatch(r"[a-zA-Z0-9_-]+", i) for i in ids
    ) or len(set(ids)) != len(ids):
        raise ValueError("invalid or overlapping workspace IDs")
    return dict(
        library_id=ids[0],
        root_id=ids[1],
        folders=dict(
            zip(("inbox", "processing", "output", "system"), [*ids[2:5], ids[7]])
        ),
        partial=ids[5],
        receipts=ids[6],
        spreadsheet_id=ids[8],
        tab_titles=data.get("tab_titles", {}),
    )


def titles(tabs, existing, overrides):
    if set(overrides) - {t["key"] for t in tabs}:
        raise ValueError("unknown workspace tab key")

    def key(s):
        return " ".join(
            s.replace("_", " ")
            .replace("\u200c", " ")
            .replace("ي", "ی")
            .replace("ك", "ک")
            .split()
        ).casefold()

    result = {}
    for tab in tabs:
        default = tab["title"]
        preferred = overrides.get(tab["key"], default)
        if (
            not isinstance(preferred, str)
            or not preferred.strip()
            or re.search(r"['!\[\]*?:/\\]", preferred)
        ):
            raise ValueError("unsafe tab name")
        names = {key(preferred), key(default), key(tab["key"])}
        matches = [name for name in existing if key(name) in names]
        if len(matches) > 1:
            raise ValueError("ambiguous sheet aliases")
        result[default] = matches[0] if matches else preferred
    if len(set(map(key, result.values()))) != len(result):
        raise ValueError("overlapping sheet aliases")
    return result


def equivalent(current, expected, state):
    # Accept only known syntax. Never normalize string literals or a different sheet.
    def canonical(text):
        if not isinstance(text, str):
            return None
        text = text.replace("'" + state + "'!", "@!").replace(state + "!", "@!")
        parts = text.split('"')
        for i in range(0, len(parts), 2):
            parts[i] = re.sub(r"\s+", "", parts[i]).replace(";", ",").upper()
            parts[i] = re.sub(r"\$(?=[A-Z]|[0-9])", "", parts[i])
        return '"'.join(parts)

    return canonical(current) == canonical(expected)


def formula(name, aliases):
    return view_formula(name).replace("'" + STATE + "'!", "'" + aliases[STATE] + "'!")
