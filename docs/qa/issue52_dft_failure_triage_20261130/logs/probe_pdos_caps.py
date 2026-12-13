import sys, tempfile
from pathlib import Path
sys.stdout.reconfigure(encoding='utf-8', errors='replace')
QA = Path(r'<WORKSPACE>\outputs\da_issue52_triage_20261130')
sys.path.insert(0, str(QA / 'da' / 'src'))
from data_analysis.cp2k_pdos import parse_cp2k_pdos, Cp2kPdosParseError

src_lines = (QA / 'da' / 'tests' / 'test_cp2k_pdos.py').read_text(encoding='utf-8').splitlines()
line = src_lines[486]
print('SOURCE_LINE_REPR', repr(line))
content = ("# Projected DOS for atomic kind H at iteration step i = 1\n"
           "# E(Fermi) = 0.100000 a.u. = 2.721139 eV\n"
           "# E(HOCO)  = 0.100000 a.u. = 2.721139 eV\n"
           "#          MO Energy[a.u.]      Occupation      Total s\n"
           "1 -0.5 2.0 1.0 1.0\n2 0.2 0.0 0.5 0.5\n")
extra = "       3   0.300000        0.000000  0.20000000  0.10000000\\n"
print('EXTRA_REPR', repr(extra))
with tempfile.TemporaryDirectory() as d:
    p = Path(d) / 'bounded.pdos'
    p.write_text(content + extra, encoding='utf-8')
    try:
        parse_cp2k_pdos(p, max_rows=2)
        print('NO_ERROR')
    except Cp2kPdosParseError as e:
        print('ERROR', str(e))
