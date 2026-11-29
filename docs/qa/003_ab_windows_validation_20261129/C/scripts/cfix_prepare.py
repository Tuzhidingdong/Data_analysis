"""Fetch exact C-FIX commit via GitHub API tarball and verify tree identity.

git-over-HTTPS to github.com is blocked; API is reachable. No local repo is reset/cleaned.
"""
import hashlib
import io
import json
import os
import tarfile
import urllib.request
from pathlib import Path

OUT = Path(r"F:\cp2k practical\outputs\da_pr14_acceptance_20261129\cfix_src")
ROOT = OUT.parent
SHA = "18cc63908da1766d2c019ab5cda7347751771f3f"
TOKEN = os.environ["GITHUB_TOKEN"]
API = "https://api.github.com/repos/Tuzhidingdong/Data_analysis"


def api(path, raw=False):
    req = urllib.request.Request(API + path, headers={
        "Authorization": "Bearer " + TOKEN,
        "Accept": "application/vnd.github.raw+json" if raw else "application/vnd.github+json",
        "User-Agent": "opencode-local-agent",
    })
    with urllib.request.urlopen(req, timeout=180) as r:
        data = r.read()
        return data if raw else json.loads(data)


commit = api(f"/git/commits/{SHA}")
tree = api(f"/git/trees/{commit['tree']['sha']}?recursive=1")
tarball = api(f"/tarball/{SHA}", raw=True)

OUT.mkdir(parents=True, exist_ok=False)
with tarfile.open(fileobj=io.BytesIO(tarball), mode="r:gz") as tf:
    members = tf.getmembers()
    for m in members:
        parts = m.name.split("/")
        if len(parts) < 2:
            continue
        m.name = "/".join(parts[1:])
        if m.name:
            tf.extract(m, path=OUT)

blobs = [e for e in tree["tree"] if e["type"] == "blob"]
mismatch = []
for e in blobs:
    p = OUT / e["path"]
    if not p.is_file():
        mismatch.append({"path": e["path"], "reason": "missing"})
        continue
    digest = hashlib.sha1(b"blob " + str(len(p.read_bytes())).encode() + b"\0" + p.read_bytes()).hexdigest()
    if digest != e["sha"]:
        mismatch.append({"path": e["path"], "expected": e["sha"], "actual": digest})

result = {
    "target_sha": SHA,
    "target_branch": "fix/md-test-contract-regressions-20261129",
    "upstream_tree_sha": commit["tree"]["sha"],
    "commit_author_date": commit["author"]["date"],
    "commit_message_first_line": commit["message"].splitlines()[0],
    "parents": [p["sha"] for p in commit.get("parents", [])],
    "blob_count": len(blobs),
    "blob_mismatches": mismatch,
    "tree_exact_match": not mismatch,
    "extracted_to": str(OUT),
}
(ROOT / "reports" / "cfix_source_verification.json").write_text(
    json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
print(json.dumps(result, indent=2)[:6000])
