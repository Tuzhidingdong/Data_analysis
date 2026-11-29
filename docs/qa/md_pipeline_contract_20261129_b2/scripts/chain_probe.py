import json, os, urllib.request

TOKEN = os.environ['GITHUB_TOKEN']
API = 'https://api.github.com/repos/Tuzhidingdong/Data_analysis/git/commits/'


def get(sha):
    req = urllib.request.Request(API + sha, headers={
        'Authorization': 'Bearer ' + TOKEN,
        'Accept': 'application/vnd.github+json',
        'User-Agent': 'opencode-local-agent',
    })
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


sha = '970633ae8faad42cf45962ca6d2a0fc627ecaf96'
for i in range(10):
    c = get(sha)
    print(i, sha, c['author']['date'], c['message'].splitlines()[0][:70],
          'parents=', [p['sha'][:8] for p in c.get('parents', [])])
    if not c.get('parents'):
        break
    sha = c['parents'][0]['sha']
