## Agent B2 — Windows acceptance execution (tester only; no source edits)

Repository: `Tuzhidingdong/Data_analysis`
Target PR: #14 (Draft)
Target branch: `feat/md-pipeline-contract-20261129`
Exact target HEAD to test: `970633ae8faad42cf45962ca6d2a0fc627ecaf96`
Stacked base: PR #13 `fix/md-ener-semantic-adapter-20261129` at `790dc0240ab92a44c86a50a2aa07cabf51bbc813`
Diagnostics branch already created: `agent-test-report/md-pipeline-contract-20261129-b2`

### Role boundary

You are the independent tester. Do not edit, format, refactor, repair, or commit any source file, test, schema, dependency, workflow, PR branch, PR metadata, or B1-owned file. Do not change `feat/md-pipeline-contract-20261129`, PR #13, PR #12, main, or Pipeline PRs #27/#28. Do not run HPC/SSH/Slurm/CP2K and do not use any user scientific data. Test in a clean checkout of the exact SHA above.

### Environment and dependency evidence

Record Windows version/build, `python --version`, `python -m pip --version`, Git version, and `git rev-parse HEAD` / `git status --short` before tests. Reproduce the MD test dependencies:

```powershell
python -m pip install -e ".[md,dev,eis]"
python -c "import importlib.metadata as m; print('ASE=',m.version('ase')); print('MDAnalysis=',m.version('MDAnalysis')); print('chem-scitoolkit=',m.version('chem-scitoolkit'))"
python -c "from data_analysis.md_readers import md_reader_capabilities; print(md_reader_capabilities())"
```

The CST source must be verified as `9fdc9d8010b854fd0a79daf912738150d4044f05`. Capture the B1 public capability output and the installed distribution's PEP 610 `direct_url.json` facts (repository URL, VCS type, exact commit; no credentials). If exact source verification fails, report the reason and let the real CST tests skip/block; do not substitute a fake fitter.

### Required commands

Capture complete stdout/stderr and the exit code for each command separately:

```powershell
python -m pytest tests/test_md_pipeline_contract.py -q -rs
python -m pytest tests/test_md_real_numerics.py -q -rs
python -m pytest tests/test_md_postprocessing.py -q -rs
python -m pytest tests/test_md_energy_semantics.py -q -rs
python -m pytest -q -rs
python -m compileall -q src
```

Report actual executions separately from skipped tests. The real numerical suite must identify which real MDAnalysis InterRDF orthogonal/triclinic, identical-selection, EinsteinMSD, and exact-pinned CST fitter tests ran versus skipped. Do not count FakeRDF/FakeMSD contract tests as real algorithm regressions.

Also parse both `schemas/analysis_run.schema.json` and `schemas/evidence_package.schema.json`. If `jsonschema` is installed, build one successful synthetic Evidence Package through the existing dispatcher test helper and validate it against `schemas/evidence_package.schema.json`; clearly label this as schema/contract validation, not scientific validation.

### Failure diagnosis

For every failure, include the exact test/node, command, exit code, traceback, runtime/dependency versions, and whether it can be attributed to this tested SHA. A workflow job with `runner_id=0`, `steps=[]` or a missing `BlobNotFound` log is not a pytest pass or fail. If the dependencies cannot be installed, record the exact pip error and still report all commands that could be executed.

### Post-test integrity and evidence delivery

After testing, record `git rev-parse HEAD` and `git status --short` again and confirm source checkout remained unchanged. Put the Markdown report and raw command logs only on diagnostics branch `agent-test-report/md-pipeline-contract-20261129-b2`, never on the PR branch. Report must contain repo, tested SHA, environment, dependency/source-verification evidence, every command/exit code, pass/fail/skip counts, exact failure details, and paths to all logs. Push the diagnostics branch and then comment on PR #14 with its report commit SHA and direct GitHub links to the report and logs. Do not merge or mark PR #14 ready.
