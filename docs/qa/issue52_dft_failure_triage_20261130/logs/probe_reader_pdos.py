import sys, tempfile, json, subprocess
from pathlib import Path
sys.stdout.reconfigure(encoding='utf-8', errors='replace')
QA = Path(r'<WORKSPACE>\outputs\da_issue52_triage_20261130')
sys.path.insert(0, str(QA / 'da' / 'src'))
from data_analysis import dft_readers

with tempfile.TemporaryDirectory() as d:
    p = Path(d) / 'H.pdos'
    p.write_text('# Projected DOS for atomic kind H at iteration step i = 1\n', encoding='utf-8')
    def fake_run(command, **kwargs):
        return subprocess.CompletedProcess(command, 0, "Energy_[eV] s p\n-1.0 0.1 0.2\n0.0 0.3 0.4\n", "sigma diagnostic\n")
    orig_which, orig_run = dft_readers.shutil.which, dft_readers.subprocess.run
    dft_readers.shutil.which = lambda name: 'cp2k_pdos' if name == 'cp2k_pdos' else None
    dft_readers.subprocess.run = fake_run
    try:
        r = dft_readers.read_dft_file(p, pdos_sigma_hartree=0.03)
        print(json.dumps({k: v for k, v in r.items() if k in ('status','reader_id','error','candidates')}, ensure_ascii=False, indent=2))
    finally:
        dft_readers.shutil.which = orig_which
        dft_readers.subprocess.run = orig_run
