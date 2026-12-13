import json, sys, tempfile
from pathlib import Path
sys.stdout.reconfigure(encoding='utf-8', errors='replace')
QA = Path(r'<WORKSPACE>\outputs\da_issue52_triage_20261130')
sys.path.insert(0, str(QA / 'da' / 'src'))
from data_analysis import artifact_store
from data_analysis.dft_operations import run_dft_operation
from data_analysis.register import register_inputs

text = (" CP2K| version string: CP2K version 2025.2\n GLOBAL| Run type ENERGY\n"
        " PROGRAM STARTED AT fixture\n SCF WAVEFUNCTION OPTIMIZATION\n"
        "  Step     Update method      Time    Convergence         Total energy    Change\n"
        "     1 OT DIIS     0.15E+00  10.1  0.02378927  -453.3605987256 -4.53E+02\n"
        "     2 OT DIIS     0.26E+00   6.9  0.00001000  -453.4123456789 -5.17E-02\n"
        "*** SCF run converged in    2 steps ***\n"
        "ENERGY| Total FORCE_EVAL ( QS ) energy [hartree] -453.3605987256\n"
        "PROGRAM ENDED AT fixture\n")
with tempfile.TemporaryDirectory() as d:
    root = Path(d); inc = root/'incoming'; inc.mkdir()
    src = inc/'retry.out'; src.write_text(text, encoding='utf-8')
    project = root/'project'
    sid = register_inputs(project, src, source_class='computational_output')['artifact_ids'][0]
    real = artifact_store.register_derived_artifact
    state = {'n':0,'done':False}
    def faulty(*a, **k):
        r = real(*a, **k); state['n'] += 1
        if state['n']==1 and not state['done']:
            state['done']=True; raise RuntimeError('injected fault')
        return r
    artifact_store.register_derived_artifact = faulty
    try:
        failed = run_dft_operation('dft.scf.convergence.plot', project_root=project, source_artifact_id=sid)
    finally:
        artifact_store.register_derived_artifact = real
    jp = project / failed['recovery_journal_path']
    j = json.loads(jp.read_text(encoding='utf-8'))
    print('JOURNAL_KEYS', sorted(j.keys()))
    for k in ('status','registered_artifacts','output_files','outputs','resolved_outputs','staged_outputs','outputs_manifest'):
        if k in j:
            print(k, json.dumps(j[k], ensure_ascii=False)[:1200])
