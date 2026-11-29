"""Verify the API tarball source is byte-identical to the pinned commit tree."""
import hashlib
import json
import os
import subprocess
from pathlib import Path

OUT = Path(r"F:\cp2k practical\outputs\da_pr14_acceptance_20261129")
REPO = OUT / "src"
commit = json.loads((OUT / "commit_metadata.json").read_text(encoding="utf-8"))
tree = json.loads((OUT / "tree_metadata.json").read_text(encoding="utf-8"))

# Rebuild tree objects from the extracted files only (objects already written by reconstruct_git.py).
entries = tree["tree"]
blobs = [e for e in entries if e["type"] == "blob"]
trees = [e for e in entries if e["type"] == "tree"]
mismatch = []
for e in blobs:
    p = REPO / e["path"]
    if not p.is_file():
        mismatch.append({"path": e["path"], "reason": "missing"})
        continue
    actual = hashlib.sha1(
        b"blob " + str(len(p.read_bytes())).encode() + b"\0" + p.read_bytes()
    ).hexdigest()
    if actual != e["sha"]:
        mismatch.append({"path": e["path"], "expected": e["sha"], "actual": actual})

# mktree from local object database (git hash-object -w already done in previous step)
def git(*args, input_text=None):
    payload = input_text.encode("utf-8") if input_text is not None else None
    r = subprocess.run(["git", *args], cwd=REPO, input=payload,
                       capture_output=True)
    if r.returncode:
        raise RuntimeError(r.stderr.decode("utf-8", "replace"))
    return r.stdout.decode("utf-8", "replace").strip()

tree_shas = {}
for tp in sorted({e["path"] for e in trees} | {""}, key=lambda s: 0 if s == "" else s.count("/") + 1, reverse=True):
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
    tree_shas[tp] = git("mktree", input_text="\n".join(lines) + "\n")

result = {
    "target_commit": commit["sha"],
    "upstream_tree_sha": commit["tree"]["sha"],
    "reconstructed_tree_sha": tree_shas[""],
    "tree_exact_match": tree_shas[""] == commit["tree"]["sha"],
    "blob_count": len(blobs),
    "tree_count": len(trees),
    "blob_mismatches": mismatch,
}
(OUT / "source_tree_verification.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
print(json.dumps(result, indent=2)[:6000])
