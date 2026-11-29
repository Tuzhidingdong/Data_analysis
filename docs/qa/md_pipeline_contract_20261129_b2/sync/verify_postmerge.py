import json
import os
import urllib.request

TOKEN = os.environ["GITHUB_TOKEN"]
API = "https://api.github.com/repos/Tuzhidingdong/Data_analysis"


def get(path):
    req = urllib.request.Request(API + path, headers={
        "Authorization": "Bearer " + TOKEN,
        "Accept": "application/vnd.github+json",
        "User-Agent": "opencode-local-agent",
    })
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.load(r)


B1 = "8236244ad23e6fb7ad8d6ba48c02028df6b28b69"
B2_OLD = "9f600bc5672d5f6379c255d4d188bda1a1d2d477"
NEW = "f82c8447117b95bb8618069b3c81b4e160088d73"
P12 = "d29418c94f838b8ddc9d571d6d8bc8662389bf13"

c1 = get(f"/compare/{B1}...{NEW}")
c2 = get(f"/compare/{B2_OLD}...{NEW}")
c3 = get(f"/compare/{P12}...{NEW}")
new_commit = get(f"/commits/{NEW}")
result = {
    "new_head": NEW,
    "parents": [p["sha"] for p in new_commit["parents"]],
    "b1_to_new": {
        "status": c1["status"], "ahead_by": c1["ahead_by"], "behind_by": c1["behind_by"],
        "merge_base": c1["merge_base_commit"]["sha"],
        "commits": [x["sha"] for x in c1["commits"]],
        "files": [x["filename"] for x in c1["files"]],
    },
    "b2_old_to_new": {
        "status": c2["status"], "ahead_by": c2["ahead_by"], "behind_by": c2["behind_by"],
        "merge_base": c2["merge_base_commit"]["sha"],
        "commits": [x["sha"] for x in c2["commits"]],
        "files": [x["filename"] for x in c2["files"]],
    },
    "p12_to_new": {
        "status": c3["status"], "ahead_by": c3["ahead_by"], "behind_by": c3["behind_by"],
        "merge_base": c3["merge_base_commit"]["sha"],
    },
}
out = r"F:\cp2k practical\outputs\da_pr14_acceptance_20261129\postmerge_verification.json"
with open(out, "w", encoding="utf-8") as f:
    json.dump(result, f, indent=2, ensure_ascii=False)
print(json.dumps(result, indent=2, ensure_ascii=False)[:12000])
