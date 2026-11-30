"""Fetch pinned Data_analysis commits via API tarball (git HTTPS blocked) and verify trees."""
import hashlib
import io
import json
import os
import subprocess
import tarfile
import urllib.request
from pathlib import Path

ROOT = Path(r"F:\cp2k practical\outputs\da_issue20_20261130")
TOKEN = os.environ["GITHUB_TOKEN"]
API = "https://api.github.com/repos/Tuzhidingdong/Data_analysis"
CASES = [
    ("da25", "2a167cd0a432e1925b657e34d9be0e27ad15d0f3"),
    ("da22", "613fcf6d0e6fad5d78b158d813c8ffa9a0e8d764"),
]


def api(path, raw=False):
    req = urllib.request.Request(API + path, headers={
        "Authorization": "Bearer " + TOKEN,
        "Accept": "application/vnd.github.raw+json" if raw else "application/vnd.github+json",
        "User-Agent": "opencode-local-agent",
    })
    with urllib.request.urlopen(req, timeout=180) as r:
        data = r.read()
        return data if raw else json.loads(data)


out = {}
for label, sha in CASES:
    dest = ROOT / "checkouts" / label
    if dest.exists():
        out[label] = {"status": "already_exists"}
        continue
    commit = api(f"/git/commits/{sha}")
    tree = api(f"/git/trees/{commit['tree']['sha']}?recursive=1")
    tarball = api(f"/tarball/{sha}", raw=True)
    dest.mkdir(parents=True)
    with tarfile.open(fileobj=io.BytesIO(tarball), mode="r:gz") as tf:
        for m in tf.getmembers():
            parts = m.name.split("/")
            if len(parts) < 2:
                continue
            m.name = "/".join(parts[1:])
            if not m.name:
                continue
            target = dest / m.name
            if m.isdir():
                target.mkdir(parents=True, exist_ok=True)
            elif m.isfile():
                target.parent.mkdir(parents=True, exist_ok=True)
                src = tf.extractfile(m)
                if src:
                    target.write_bytes(src.read())
    mismatches = []
    for e in tree["tree"]:
        if e["type"] != "blob":
            continue
        p = dest / e["path"]
        if not p.is_file():
            mismatches.append({"path": e["path"], "reason": "missing"})
            continue
        digest = hashlib.sha1(b"blob " + str(len(p.read_bytes())).encode() + b"\0" + p.read_bytes()).hexdigest()
        if digest != e["sha"]:
            mismatches.append({"path": e["path"], "expected": e["sha"], "actual": digest})
    # local baseline only for status tracking
    subprocess.run(["git", "init", "-q"], cwd=dest, check=True)
    subprocess.run(["git", "-c", "user.name=Local Agent", "-c", "user.email=local-agent@localhost", "add", "-A"], cwd=dest, check=True)
    subprocess.run(["git", "-c", "user.name=Local Agent", "-c", "user.email=local-agent@localhost", "commit", "-q", "-m", f"Local integrity baseline for upstream {sha}"], cwd=dest, check=True)
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=dest, text=True).strip()
    status = subprocess.check_output(["git", "status", "--porcelain"], cwd=dest, text=True).strip()
    out[label] = {
        "sha": sha, "tree_sha": commit["tree"]["sha"],
        "tree_exact_match": not mismatches, "blob_mismatches": mismatches,
        "local_baseline_head": head, "status": status,
    }
(ROOT / "reports" / "da_checkouts.json").write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
print(json.dumps(out, indent=2)[:6000])
