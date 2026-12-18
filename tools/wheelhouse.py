"""Resolve wheels on a connected machine matching the intended offline interpreter."""

import argparse
import hashlib
from pathlib import Path
import subprocess
import sys
import zipfile
from email.parser import BytesParser


def build(target, mode, xlsx=False):
    if sys.version_info < (3, 11):
        raise SystemExit("use Python 3.11+")
    target.mkdir(parents=True, exist_ok=False)
    req = Path(__file__).resolve().parents[1] / f"requirements-{mode}.txt"
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "download",
            "--only-binary=:all:",
            "--dest",
            str(target),
            "-r",
            str(req),
            *(["openpyxl>=3.1,<4"] if xlsx else []),
        ],
        check=True,
    )
    lines = []
    for path in sorted(target.glob("*.whl")):
        with zipfile.ZipFile(path) as z:
            (name,) = [n for n in z.namelist() if n.endswith(".dist-info/METADATA")]
            meta = BytesParser().parsebytes(z.read(name))
        with path.open("rb") as f:
            sha = hashlib.file_digest(f, "sha256").hexdigest()
        lines.append(f"{meta['Name']}=={meta['Version']} --hash=sha256:{sha}")
    lock = target / "requirements.lock"
    lock.write_text("\n".join(lines) + "\n", encoding="utf-8")
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--dry-run",
            "--ignore-installed",
            "--no-index",
            "--find-links",
            str(target),
            "--require-hashes",
            "-r",
            str(lock),
        ],
        check=True,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("target", type=Path)
    parser.add_argument("--mode", choices=("native", "google"), required=True)
    parser.add_argument("--xlsx", action="store_true")
    args = parser.parse_args()
    build(args.target, args.mode, args.xlsx)
