import hashlib
import json
import os
import subprocess
import urllib.request
from pathlib import Path

ROOT = Path(r"F:\cp2k practical\outputs\da_issue20_20261130")
SHA = "2a167cd0a432e1925b657e34d9be0e27ad15d0f3"
DEST = ROOT / "checkouts" / "da25"
TOKEN = os.environ["GITHUB_TOKEN"]


def api(path):
    req = urllib.request.Request("https://api.github.com/repos/Tuzhidingdong/Data_analysis" + path, headers={
        "Authorization": "Bearer " + TOKEN,
        "Accept": "application/vnd.github+json",
        "User-Agent": "opencode-local-agent",
    })
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.load(r)


commit = api(f"/git/commits/{SHA}")
tree = api(f"/git/trees/{commit['tree']['sha']}?recursive=1")
mismatch = []
count = 0
for e in tree["tree"]:
    if e["type"] != "blob":
        continue
    count += 1
    p = DEST / e["path"]
    if not p.is_file():
        mismatch.append({"path": e["path"], "reason": "missing"})
        continue
    digest = hashlib.sha1(b"blob " + str(len(p.read_bytes())).encode() + b"\0" + p.read_bytes()).hexdigest()
    if digest != e["sha"]:
        mismatch.append({"path": e["path"], "expected": e["sha"], "actual": digest})
subprocess.run(["git", "-c", "user.name=Local Agent", "-c", "user.email=local-agent@localhost", "add", "-A"], cwd=DEST, check=True)
subprocess.run(["git", "-c", "user.name=Local Agent", "-c", "user.email=local-agent@localhost", "commit", "-q", "-m", f"Local integrity baseline for upstream {SHA}"], cwd=DEST, check=True)
head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=DEST, text=True).strip()
status = subprocess.check_output(["git", "status", "--porcelain"], cwd=DEST, text=True).strip()
result = {"sha": SHA, "tree_sha": commit["tree"]["sha"], "blob_count": count,
          "tree_exact_match": not mismatch, "blob_mismatches": mismatch,
          "local_baseline_head": head, "status": status}
(ROOT / "reports" / "da25_checkout.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
print(json.dumps(result, indent=2)[:4000])
