import sys, tempfile
from pathlib import Path
sys.stdout.reconfigure(encoding='utf-8', errors='replace')
QA = Path(r'<WORKSPACE>\outputs\da_issue52_triage_20261130')
sys.path.insert(0, str(QA / 'da' / 'src'))
from data_analysis.cp2k_cube import parse_cube_file, CubeReadError

text = """synthetic redistributable Cube fixture
comment
2 0.1 0.2 0.3
2 1.0 0.0 0.0
2 0.2 1.0 0.0
2 0.0 0.3 1.0
1 1 0 0 0
0.0 1.0 2.0 3.0 4.0 5.0 6.0 7.0
"""
raw = text.encode('ascii').replace(b'0.0 1.0 2.0', b'0.0\x001.0 2.0', 1)
for name in ('nul.cube', 'cube_with_nul.cube'):
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / name
        p.write_bytes(raw)
        print(name, 'exists', p.exists(), 'is_file', p.is_file(), 'nul', raw.count(b'\x00'))
        try:
            parse_cube_file(p)
            print('  parsed unexpectedly')
        except CubeReadError as e:
            print('  status', e.status, 'stage', e.stage)
