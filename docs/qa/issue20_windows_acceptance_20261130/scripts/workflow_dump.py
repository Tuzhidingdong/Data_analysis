import json
import os
import urllib.request

TOKEN = os.environ["GITHUB_TOKEN"]
ROOT = r"F:\cp2k practical\outputs\da_issue20_20261130"
TARGETS = [
    ("Tuzhidingdong/Data_analysis", "2a167cd0a432e1925b657e34d9be0e27ad15d0f3", ".github/workflows/tests.yml", "da25_tests.yml"),
    ("Tuzhidingdong/Computation--pipeline", "c47382d82a8f95b6f9e2aff8ccd9779913fdcd52", ".github/workflows/contract-tests.yml", "cp57_contract-tests.yml"),
]
for repo, sha, path, name in TARGETS:
    url = f"https://api.github.com/repos/{repo}/contents/{path}?ref={sha}"
    req = urllib.request.Request(url, headers={
        "Authorization": "Bearer " + TOKEN,
        "Accept": "application/vnd.github.raw+json",
        "User-Agent": "opencode-local-agent",
    })
    with urllib.request.urlopen(req, timeout=120) as r:
        text = r.read().decode("utf-8", "replace")
    open(ROOT + "/reports/" + name, "w", encoding="utf-8").write(text)
    print(name, len(text))
