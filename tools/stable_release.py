"""Stage a public stable release in a private cache. Never execute it or change the active pointer."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import re
import tempfile
import time
from urllib.request import urlopen
from zipfile import ZipFile

REPO = "Iliyab7/drive-book-library-agent"
API = f"https://api.github.com/repos/{REPO}"
LIMIT = 64 * 1024 * 1024


def get(url):
    with urlopen(url, timeout=30) as response:
        data = response.read(LIMIT + 1)
        if len(data) > LIMIT:
            raise ValueError("asset too large")
        return data


def require(ok):
    if not ok:
        raise ValueError("unverified stable release")


def sha(data):
    return hashlib.sha256(data).hexdigest()


def version(v):
    require(re.fullmatch(r'(?:0|[1-9]\d*)(?:\.(?:0|[1-9]\d*)){2}', v))
    return tuple(map(int, v.split('.')))


def verify(cache, fetch=get, active="0.0.0", notice=None):
    release = json.loads(fetch(API + "/releases/latest"))
    tag = release["tag_name"]
    require(tag.startswith("v") and release["draft"] is False and release["prerelease"] is False
            and release["published_at"] and (notice is None or notice == tag))
    v = tag[1:]
    require(version(v) >= version(active))
    ref = json.loads(fetch(API + "/git/ref/tags/" + tag))["object"]
    if ref["type"] == "tag":
        require(re.fullmatch("[a-f0-9]{40}", ref["sha"]))
        ref = json.loads(fetch(API + "/git/tags/" + ref["sha"]))["object"]
    commit = ref["sha"]
    require(ref["type"] == "commit" and re.fullmatch("[a-f0-9]{40}", commit))
    archive, manifest, pin, sums = (f"drive-book-library-agent-{v}.zip", "MANIFEST.json",
                                    f"pin-{v}.json", f"SHA256SUMS-{v}.txt")
    data = {}
    for name in (pin, manifest, sums, archive):
        matches = [a for a in release["assets"] if a["name"] == name]
        require(len(matches) == 1)
        item = matches[0]
        url = f"https://github.com/{REPO}/releases/download/{tag}/{name}"
        require(item["browser_download_url"] == url and item["state"] == "uploaded")
        data[name] = fetch(url)
        require(item["digest"] == "sha256:" + sha(data[name]))
    require(sorted(data[sums].decode().splitlines()) ==
            sorted(sha(data[n]) + "  " + n for n in (archive, manifest, pin)))
    identity = dict(version=v, commit=commit, manifest=sha(data[manifest]))
    require(json.loads(data[pin]) == identity)
    require(fetch(f"https://raw.githubusercontent.com/{REPO}/{commit}/MANIFEST.json") == data[manifest])
    meta = json.loads(data[manifest])
    require(meta["version"] == v and meta["files"] and manifest not in meta["files"])
    expected = {**meta["files"], manifest: identity["manifest"]}
    with ZipFile(io.BytesIO(data[archive])) as z:
        require(len(z.infolist()) == len(expected) and set(z.namelist()) == set(expected)
                and sum(i.file_size for i in z.infolist()) <= LIMIT)
        for name, digest in expected.items():
            require(not any(p in ('', '.', '..') for p in name.split('/')) and
                    '\\' not in name and ':' not in name and sha(z.read(name)) == digest)
    target = cache / (tag + '-' + commit)
    if not target.exists():
        with tempfile.TemporaryDirectory(dir=cache) as temp:
            folder = Path(temp) / "assets"
            folder.mkdir()
            for name, raw in data.items():
                (folder / name).write_bytes(raw)
            folder.rename(target)
    require(all((target / n).read_bytes() == raw for n, raw in data.items()))
    return dict(pin=identity, tag=tag, zip_sha256=sha(data[archive]), directory=str(target))


def poll(cache, active, notice=None, fetch=get, now=time.time):
    """Call only from the single authorized updater. Persist attempts even on network failure."""
    cache.mkdir(parents=True, exist_ok=True)
    state = cache / "last-check.json"
    previous = json.loads(state.read_bytes()) if state.exists() else {}
    stamp = now()
    fresh = notice and version(notice.removeprefix('v')) > version(active) and notice != previous.get('notice')
    if stamp - previous.get("attempt", -86400) < 86400 and not fresh:
        return {"action": "keep", "reason": "cached attempt"}
    tmp = cache / 'last-check.tmp'
    tmp.write_text(json.dumps(dict(attempt=stamp, notice=notice or previous.get('notice'))))
    tmp.replace(state)
    try:
        candidate = verify(cache, fetch, active, notice)
    except Exception as error:
        return dict(action="keep", reason=f"verification failed: {type(error).__name__}")
    return dict(action="keep" if active == candidate["pin"]["version"] else "stage", **candidate)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cache", type=Path)
    parser.add_argument("--active", default="0.0.0")
    parser.add_argument("--notice", help="trusted official release tag notification")
    args = parser.parse_args()
    print(json.dumps(poll(args.cache, args.active, args.notice), indent=2))
