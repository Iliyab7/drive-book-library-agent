"""Resolve the public library's main once per wake and verify all run instructions."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
from http.client import HTTPException
import json
import re
from urllib.error import URLError
from urllib.request import Request, urlopen

from instruction_memory import SOURCES
from library_state import PACKAGE_VERSION

REPOSITORY = "Iliyab7/drive-book-library-agent"
DOCUMENTS = {
    **SOURCES,
    "repo_rules": "AGENTS.md",
    "startup": "START-HERE.md",
    "readme": "README.md",
    "schedule": "prompts/SCHEDULE-FA.txt",
    "hybrid": "docs/HYBRID-FA.md",
    "cycle": "docs/RELEASE-2.3-FA.md",
}


class RunbookUnavailable(Exception):
    """No new work can use this wake's GitHub instructions."""


def fetch(url):
    request = Request(
        url, headers={"User-Agent": "drive-book-library-agent", "Cache-Control": "no-cache"}
    )
    with urlopen(request, timeout=25) as response:
        return response.read()


def read_main(read=fetch):
    try:
        # Git's public ref advertisement avoids spending an anonymous REST call per book.
        refs = read(f"https://github.com/{REPOSITORY}.git/info/refs?service=git-upload-pack")
        matches = re.findall(rb"(?m)^[0-9a-f]{4}([0-9a-f]{40}) refs/heads/main(?:\x00|\n)", refs)
        if len(matches) != 1:
            raise ValueError("missing or ambiguous main commit")
        commit = matches[0].decode("ascii")
        base = f"https://raw.githubusercontent.com/{REPOSITORY}/{commit}/"
        manifest = json.loads(read(base + "MANIFEST.json"))
        if manifest["version"] != PACKAGE_VERSION:
            raise ValueError(
                f"main is {manifest['version']}; upgrade the installed runner {PACKAGE_VERSION}"
            )

        def document(entry):
            role, path = entry
            data = read(base + path)
            if hashlib.sha256(data).hexdigest() != manifest["files"][path]:
                raise ValueError(f"instruction hash mismatch: {path}")
            content = data.decode("utf-8-sig")
            if not content.strip():
                raise ValueError(f"empty instructions: {path}")
            return role, content

        with ThreadPoolExecutor(max_workers=5) as pool:
            return commit, dict(pool.map(document, DOCUMENTS.items()))
    except (OSError, URLError, HTTPException, ValueError, KeyError, TypeError) as err:
        raise RunbookUnavailable(f"GitHub runbook unavailable: {err}") from err
