"""Reconstruct the exact pinned git commit locally from the GitHub API + source tarball.

Needed because git-over-HTTPS to github.com is blocked in this environment while the
authenticated GitHub API is reachable. The resulting HEAD is verified against the
target SHA and is used only as a clean test checkout.
"""
import base64
import json
import os
import subprocess
import urllib.request
from datetime import datetime
from pathlib import Path

TARGET = "970633ae8faad42cf45962ca6d2a0fc627ecaf96"
REPO = Path(r"F:\cp2k practical\outputs\da_pr14_acceptance_20261129\src")
OUT = REPO.parent
TOKEN = os.environ["GITHUB_TOKEN"]
API = "https://api.github.com/repos/Tuzhidingdong/Data_analysis"


def api(path):
    req = urllib.request.Request(API + path, headers={
        "Authorization": f"Bearer {TOKEN}",
        "Accept": "application/vnd.github+json",
        "User-Agent": "opencode-local-agent",
    })
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.load(r)


def git(*args, input_text=None):
    p = subprocess.run(["git", *args], cwd=REPO, input=input_text, text=True,
                       capture_output=True, encoding="utf-8", errors="replace")
    if p.returncode:
        raise RuntimeError(f"git {args}: {p.stderr}")
    return p.stdout.strip()


commit = api(f"/git/commits/{TARGET}")
tree_sha = commit["tree"]["sha"]
tree = api(f"/git/trees/{tree_sha}?recursive=1")
(OUT / "commit_metadata.json").write_text(json.dumps(commit, indent=2), encoding="utf-8")
(OUT / "tree_metadata.json").write_text(json.dumps(tree, indent=2), encoding="utf-8")

git("init", "-q")
git("config", "core.autocrlf", "false")

entries = tree["tree"]
blobs = [e for e in entries if e["type"] == "blob"]
trees = [e for e in entries if e["type"] == "tree"]
mismatches = []
for e in blobs:
    path = REPO / e["path"]
    if not path.is_file():
        mismatches.append({"path": e["path"], "reason": "missing"})
        continue
    actual = git("hash-object", "-w", str(path))
    if actual != e["sha"]:
        mismatches.append({"path": e["path"], "expected": e["sha"], "actual": actual})

# Build tree objects bottom-up.
all_tree_paths = sorted({e["path"] for e in trees} | {""}, key=lambda s: 0 if s == "" else s.count("/") + 1, reverse=True)
tree_shas = {}
for tp in all_tree_paths:
    lines = []
    prefix = tp + "/" if tp else ""
    for e in blobs:
        parent = e["path"].rsplit("/", 1)[0] if "/" in e["path"] else ""
        if parent == tp:
            lines.append(f"{e['mode']} blob {e['sha']}\t{e['path'].rsplit('/', 1)[-1]}")
    for e in trees:
        parent = e["path"].rsplit("/", 1)[0] if "/" in e["path"] else ""
        if parent == tp:
            lines.append(f"040000 tree {tree_shas[e['path']]}\t{e['path'].rsplit('/', 1)[-1]}")
    result = git("mktree", input_text="\n".join(lines) + "\n")
    tree_shas[tp] = result

def env_date(s):
    dt = datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ")
    return str(int(dt.replace(tzinfo=None).timestamp())) + " +0000"

env = os.environ.copy()
env.update({
    "GIT_AUTHOR_NAME": commit["author"]["name"],
    "GIT_AUTHOR_EMAIL": commit["author"]["email"],
    "GIT_AUTHOR_DATE": env_date(commit["author"]["date"]),
    "GIT_COMMITTER_NAME": commit["committer"]["name"],
    "GIT_COMMITTER_EMAIL": commit["committer"]["email"],
    "GIT_COMMITTER_DATE": env_date(commit["committer"]["date"]),
})
cmd = ["git", "commit-tree", tree_shas[""]]
for parent in commit.get("parents", []):
    cmd += ["-p", parent["sha"]]
p = subprocess.run(cmd, cwd=REPO, input=commit["message"], text=True,
                   capture_output=True, encoding="utf-8", errors="replace", env=env)
if p.returncode:
    raise RuntimeError(p.stderr)
new_sha = p.stdout.strip()
git("reset", "--mixed", new_sha)

result = {
    "target_sha": TARGET,
    "reconstructed_sha": new_sha,
    "exact_match": new_sha == TARGET,
    "blob_count": len(blobs),
    "tree_count": len(trees),
    "blob_mismatches": mismatches,
    "head": git("rev-parse", "HEAD"),
    "status_porcelain": git("status", "--porcelain"),
}
(OUT / "git_reconstruction.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
print(json.dumps(result, indent=2, ensure_ascii=False)[:8000])
