import base64
import json
import os
import urllib.request

TOKEN = os.environ["GITHUB_TOKEN"]
API = "https://api.github.com/repos/Tuzhidingdong/Data_analysis"


def get(path, raw=False):
    req = urllib.request.Request(API + path, headers={
        "Authorization": "Bearer " + TOKEN,
        "Accept": "application/vnd.github.raw+json" if raw else "application/vnd.github+json",
        "User-Agent": "opencode-local-agent",
    })
    with urllib.request.urlopen(req, timeout=120) as r:
        data = r.read()
        return data.decode("utf-8", "replace") if raw else json.loads(data)


b1 = "8236244ad23e6fb7ad8d6ba48c02028df6b28b69"
b2 = "9f600bc5672d5f6379c255d4d188bda1a1d2d477"
p12 = "d29418c94f838b8ddc9d571d6d8bc8662389bf13"
commit = get(f"/git/commits/{b1}")
md = get(f"/contents/src/data_analysis/md_operations.py?ref={b2}", raw=True)
lines = md.splitlines()
result = {
    "b1_head": b1,
    "b1_parents": [p["sha"] for p in commit["parents"]],
    "p12_head": p12,
    "b1_contains_p12_parent": p12 in [p["sha"] for p in commit["parents"]],
    "b2_head": b2,
    "b2_md_operations_lines_497_504": lines[496:504],
}
out = r"F:\cp2k practical\outputs\da_pr14_acceptance_20261129\premerge_verification.json"
with open(out, "w", encoding="utf-8") as f:
    json.dump(result, f, indent=2, ensure_ascii=False)
print(json.dumps(result, indent=2, ensure_ascii=False))
