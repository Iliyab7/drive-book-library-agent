"""Standard-library installer. Use inside a dedicated, persistent virtual environment."""

import argparse
import hashlib
import importlib.metadata
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def dependencies(wheels=None, lock=None, mode="google"):
    if sys.version_info < (3, 11):
        raise SystemExit("Python 3.11+ required")
    if bool(wheels) != bool(lock):
        raise SystemExit("Supply both --wheels and --lock")
    if wheels:
        args = [
            "--no-index",
            "--only-binary=:all:",
            "--find-links",
            str(wheels),
            "--require-hashes",
            "-r",
            str(lock),
        ]
    else:
        args = ["-r", str(ROOT / f"requirements-{mode}.txt")]
    subprocess.run([sys.executable, "-m", "pip", "install", *args], check=True)
    subprocess.run([sys.executable, "-m", "pip", "check"], check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--native", action="store_true")
    parser.add_argument("--wheels", type=Path)
    parser.add_argument("--lock", type=Path)
    parser.add_argument("--state", type=Path, required=True)
    args, remaining = parser.parse_known_args()
    base = args.state.resolve()
    mode = "native" if args.native else "google"
    base.mkdir(exist_ok=True, parents=True, mode=0o700)
    cache = base / "dependencies.json"

    def fingerprint():
        return dict(
            python=sys.version,
            mode=mode,
            path=sys.executable,
            manifest=hashlib.sha256((ROOT / "MANIFEST.json").read_bytes()).hexdigest(),
            lock=(
                hashlib.sha256(args.lock.read_bytes()).hexdigest()
                if args.lock
                else None
            ),
            packages={p.name: p.version for p in importlib.metadata.distributions()},
        )

    if not cache.exists() or json.loads(cache.read_text()) != fingerprint():
        dependencies(args.wheels, args.lock, mode)
        cache.write_text(json.dumps(fingerprint()))
    if args.native:
        if remaining:
            parser.error(
                "native bootstrap only installs dependencies; use codex_native.py"
            )
        raise SystemExit(0)
    subprocess.run(
        [
            sys.executable,
            str(ROOT / "tools/codex_scheduled.py"),
            "install",
            "--state",
            str(base),
            *remaining,
        ],
        check=True,
    )
