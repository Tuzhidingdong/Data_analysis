import sys, tempfile, hashlib
from pathlib import Path
sys.stdout.reconfigure(encoding='utf-8', errors='replace')
QA = Path(r'<WORKSPACE>\outputs\da_issue52_triage_20261130')
sys.path.insert(0, str(QA / 'da' / 'src'))
import numpy as np
from data_analysis.cp2k_cube import parse_cube_file, CubeReadError
from data_analysis.dft_readers import read_dft_file

text = """synthetic redistributable Cube fixture
comment
2 0.1 0.2 0.3
2 1.0 0.0 0.0
2 0.2 1.0 0.0
2 0.0 0.3 1.0
1 1 0 0 0
0.0 1.0 2.0 3.0 4.0 5.0 6.0 7.0
"""
raw = text.encode('ascii').replace(b'0 1 2', b'0\x001 2', 1)
print('NUL_COUNT_IN_RAW', raw.count(b'\x00'))
with tempfile.TemporaryDirectory() as d:
    p = Path(d) / 'nul.cube'
    p.write_bytes(raw)
    print('IS_FILE', p.is_file(), 'SIZE', p.stat().st_size)
    for label, fn in (('parse_cube_file', lambda: parse_cube_file(p)),
                      ('read_dft_file', lambda: read_dft_file(p))):
        try:
            r = fn()
            print(label, 'NO_ERROR', str(r)[:200])
        except CubeReadError as e:
            print(label, 'CubeReadError', e.status, e.stage, str(e)[:160])
        except Exception as e:
            print(label, type(e).__name__, str(e)[:160])
