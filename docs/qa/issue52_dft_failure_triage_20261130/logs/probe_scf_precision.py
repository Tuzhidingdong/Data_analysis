import sys, tempfile, json
from pathlib import Path
sys.stdout.reconfigure(encoding='utf-8', errors='replace')
QA = Path(r'<WORKSPACE>\outputs\da_issue52_triage_20261130')
sys.path.insert(0, str(QA / 'da' / 'src'))
from data_analysis.dft_readers import read_dft_file
text = (
    " CP2K| version string: CP2K version 2025.2\n GLOBAL| Run type ENERGY\n"
    " PROGRAM STARTED AT fixture\n SCF WAVEFUNCTION OPTIMIZATION\n"
    "  Step     Update method      Time    Convergence         Total energy    Change\n"
    "     1 OT DIIS     0.15E+00  10.1  0.02378927  -453.3605987256 -4.53E+02\n"
    "     2 OT DIIS     0.26E+00   6.9  0.00001000  -453.4123456789 -5.17E-02\n"
    "*** SCF run converged in    2 steps ***\n"
    "ENERGY| Total FORCE_EVAL ( QS ) energy [hartree] -453.3605987256\n"
    "PROGRAM ENDED AT fixture\n"
)
with tempfile.TemporaryDirectory() as d:
    p = Path(d) / 'calc.out'
    p.write_text(text, encoding='utf-8')
    r = read_dft_file(p)
    seg = r['data']['scf_segments'][0]
    print('source_change_token', '-5.17E-02', '=> float', float('-5.17E-02'))
    print('derived_energy_difference', -453.4123456789 - (-453.3605987256))
    print('parsed_change', seg['iterations'][1]['energy_change'], 'source', seg['iterations'][1]['energy_change_source'])
    print('test_expected', -0.0517469533)
