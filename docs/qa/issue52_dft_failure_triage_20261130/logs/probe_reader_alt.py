import sys, tempfile, json
from pathlib import Path
from types import SimpleNamespace
sys.stdout.reconfigure(encoding='utf-8', errors='replace')
QA = Path(r'<WORKSPACE>\outputs\da_issue52_triage_20261130')
sys.path.insert(0, str(QA / 'da' / 'src'))
from data_analysis import dft_readers

source_text = (
    "CP2K| version string: CP2K version 2025.2\n"
    "GLOBAL| Run type ENERGY\n"
    "PROGRAM STARTED AT fixture\n"
    "SCF WAVEFUNCTION OPTIMIZATION\n"
    "Step Update method Time Convergence Total energy Change\n"
    "1 Broy./Diag. 0.1 0.2 0.3 -10.0 -1.0\n"
    "*** SCF run converged in 1 steps ***\n"
    "ENERGY| Total FORCE_EVAL ( QS ) energy [hartree] -10.0\n"
    "PROGRAM ENDED AT fixture\n"
)
with tempfile.TemporaryDirectory() as d:
    p = Path(d) / 'demo.out'
    p.write_text(source_text, encoding='utf-8')
    print('BASE', json.dumps({k: v for k, v in dft_readers.read_dft_file(p).items()
                              if k in ('status','reader_id','error')}, ensure_ascii=False))
    def match_program_info(text, *, end=None):
        return None
    fake_package = SimpleNamespace(__version__="0.5.0")
    fake_parser = SimpleNamespace(parse_iter_blocks=lambda content, *, matchers, key_mangling: [
        SimpleNamespace(data={"run_type": "ENERGY"}, spans=[(0, len(content))])])
    fake_blocks = SimpleNamespace(match_program_info=match_program_info, builtin_matchers=[match_program_info])
    def fake_import(name):
        return {"cp2k_output_tools": fake_package,
                "cp2k_output_tools.parser": fake_parser,
                "cp2k_output_tools.blocks": fake_blocks}[name]
    orig_ma, orig_im = dft_readers._module_available, dft_readers.importlib.import_module
    dft_readers._module_available = lambda name: name == "cp2k_output_tools"
    dft_readers.importlib.import_module = fake_import
    try:
        r = dft_readers.read_dft_file(p)
        print('PATCHED', json.dumps({k: v for k, v in r.items()
                                     if k in ('status','reader_id','error','stderr','returncode')}, ensure_ascii=False))
    finally:
        dft_readers._module_available = orig_ma
        dft_readers.importlib.import_module = orig_im
