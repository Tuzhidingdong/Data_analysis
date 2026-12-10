"""Reproduce the SCF recovery duplicate-artifact assertion with synthetic fixture only."""
import json, sys, tempfile
from pathlib import Path
sys.stdout.reconfigure(encoding='utf-8', errors='replace')
QA = Path(r'<WORKSPACE>\outputs\da_issue52_triage_20261130')
sys.path.insert(0, str(QA / 'da' / 'src'))
from data_analysis import artifact_store, dft_provenance
from data_analysis.dft_operations import run_dft_operation
from data_analysis.register import register_inputs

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
    root = Path(d)
    incoming = root / 'incoming'; incoming.mkdir()
    src = incoming / 'retry.out'; src.write_text(text, encoding='utf-8')
    project = root / 'project'
    sid = register_inputs(project, src, source_class='computational_output')['artifact_ids'][0]
    real_register = artifact_store.register_derived_artifact
    count = {'n': 0, 'injected': False}
    def faulty_register(*args, **kwargs):
        r = real_register(*args, **kwargs)
        count['n'] += 1
        if count['n'] == 1 and not count['injected']:
            count['injected'] = True
            raise RuntimeError('injected fault: after_first_artifact_registration')
        return r
    artifact_store.register_derived_artifact = faulty_register
    try:
        failed = run_dft_operation('dft.scf.convergence.plot', project_root=project, source_artifact_id=sid)
        print('FAILED_STATUS', failed.get('status'), 'JOURNAL', failed.get('recovery_journal_path'))
        adir = project / 'registry' / 'artifacts'
        print('AFTER_FAULT_RECORDS', len(list(adir.glob('*.json'))),
              [json.loads(p.read_text(encoding='utf-8'))['artifact_id'] for p in adir.glob('*.json')])
    finally:
        artifact_store.register_derived_artifact = real_register
    recovered = run_dft_operation('dft.scf.convergence.plot', project_root=project, source_artifact_id=sid)
    adir = project / 'registry' / 'artifacts'
    recs = [json.loads(p.read_text(encoding='utf-8')) for p in adir.glob('*.json')]
    print('RECOVERED_STATUS', recovered.get('status'))
    print('AFTER_RETRY_RECORDS', len(recs))
    for r in recs:
        print(' ', r['artifact_id'], r.get('custody_class'), r.get('relative_path'))
