import json
import os
import urllib.request

TOKEN = os.environ["GITHUB_TOKEN"]
ROOT = r"F:\cp2k practical\outputs\da_issue20_20261130"


def api(repo, path, raw=False):
    url = f"https://api.github.com/repos/{repo}/{path}"
    req = urllib.request.Request(url, headers={
        "Authorization": "Bearer " + TOKEN,
        "Accept": "application/vnd.github.raw+json" if raw else "application/vnd.github+json",
        "User-Agent": "opencode-local-agent",
    })
    with urllib.request.urlopen(req, timeout=120) as r:
        data = r.read()
        return data.decode("utf-8", "replace") if raw else json.loads(data)


targets = [
    ("Tuzhidingdong/Data_analysis", "2a167cd0a432e1925b657e34d9be0e27ad15d0f3", "da25"),
    ("Tuzhidingdong/Computation--pipeline", "c47382d82a8f95b6f9e2aff8ccd9779913fdcd52", "cp57"),
    ("Tuzhidingdong/chem-scitoolkit", "2f5a65d62529ba1477a185dd6d13c9a233fbdf06", "cst"),
]
for repo, sha, label in targets:
    try:
        text = api(repo, f"contents/pyproject.toml?ref={sha}", raw=True)
        open(ROOT + "/reports/" + label + "_pyproject.toml", "w", encoding="utf-8").write(text)
        print(label, "pyproject bytes", len(text))
    except Exception as exc:
        print(label, "pyproject FAIL", exc)
    try:
        items = api(repo, f"contents/.github/workflows?ref={sha}")
        print(label, "workflows", [i["name"] for i in items])
    except Exception as exc:
        print(label, "workflows FAIL", exc)
