import json, sys
sys.stdout.reconfigure(encoding='utf-8', errors='replace')
p = r'<WORKSPACE>\outputs\da_issue52_triage_20261130\da\registries\formats.json'
d = json.load(open(p, encoding='utf-8'))
for f in d['formats']:
    if f['format_id'] in ('cp2k_output', 'cp2k_pdos'):
        print(f['format_id'], f['reader_candidates'])
