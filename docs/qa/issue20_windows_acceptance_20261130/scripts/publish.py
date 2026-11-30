import base64
import json
import os
import urllib.request
from pathlib import Path

ROOT = Path(r"F:\cp2k practical\outputs\da_issue20_20261130")
BRANCH = "acceptance/issue20-job-analysis-windows-20261130"
PREFIX = "docs/qa/issue20_windows_acceptance_20261130"
API = "https://api.github.com/repos/Tuzhidingdong/Data_analysis"
TOKEN = os.environ["GITHUB_TOKEN"]


def request(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(API + path, data=data, method=method, headers={
        "Authorization": "Bearer " + TOKEN,
        "Accept": "application/vnd.github+json",
        "Content-Type": "application/json",
        "User-Agent": "opencode-local-agent",
    })
    import time
    last = None
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                return json.load(r)
        except Exception as exc:
            last = exc
            if attempt == 3:
                raise
            time.sleep(2 + attempt * 2)
    raise last


try:
    parent = request("GET", f"/git/ref/heads/{BRANCH}")["object"]["sha"]
    print("BRANCH_EXISTS parent=" + parent)
except urllib.error.HTTPError as exc:
    if exc.code != 404:
        raise
    parent = request("GET", "/git/ref/heads/main")["object"]["sha"]
    request("POST", "/git/refs", {"ref": "refs/heads/" + BRANCH, "sha": parent})

FILES = {
    "acceptance_report.md": ROOT / "reports" / "acceptance_report.md",
    "acceptance_summary.json": ROOT / "reports" / "acceptance_summary.json",
    "sha_inventory.json": ROOT / "reports" / "sha_inventory.json",
    "environment_inventory.txt": ROOT / "reports" / "environment_inventory.txt",
    "dispatch_comment.md": ROOT / "comment_7269314629.md",
}
for p in (ROOT / "logs").glob("*.txt"):
    FILES["logs/" + p.name] = p
for p in (ROOT / "reports").glob("*.json"):
    FILES["reports/" + p.name] = p
for name in ("inspect_config.py", "workflow_dump.py", "fetch_da.py", "finish_da25.py",
             "inventory_real.py", "list_artifacts.py", "run_tests.ps1", "summarize_tests.py",
             "publish.py"):
    FILES["scripts/" + name] = ROOT / "reports" / name

entries = []
for rel, local in FILES.items():
    if not local.exists():
        continue
    blob = request("POST", "/git/blobs", {
        "content": base64.b64encode(local.read_bytes()).decode("ascii"),
        "encoding": "base64",
    })
    entries.append({"path": f"{PREFIX}/{rel}", "mode": "100644", "type": "blob", "sha": blob["sha"]})
tree = request("POST", "/git/trees", {"tree": entries})
commit = request("POST", "/git/commits", {
    "message": "docs(qa): Issue #20 one-shot Windows candidate acceptance evidence",
    "tree": tree["sha"],
    "parents": [parent],
})
request("PATCH", f"/git/refs/heads/{BRANCH}", {"sha": commit["sha"], "force": False})
print(json.dumps({
    "branch": BRANCH, "base": main, "report_commit_sha": commit["sha"],
    "report_url": f"https://github.com/Tuzhidingdong/Data_analysis/blob/{BRANCH}/{PREFIX}/acceptance_report.md",
    "evidence_dir": f"https://github.com/Tuzhidingdong/Data_analysis/tree/{BRANCH}/{PREFIX}",
    "file_count": len(entries),
}, indent=2))
