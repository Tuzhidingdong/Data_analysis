# Data_analysis PR #14 — Agent B2 Windows acceptance execution (tester only)

Target repository: `Tuzhidingdong/Data_analysis` (private)
Target PR: #14 (Draft, open/unmerged), branch `feat/md-pipeline-contract-20261129`
Exact target HEAD under test: `970633ae8faad42cf45962ca6d2a0fc627ecaf96`
Stacked base: PR #13 `fix/md-ener-semantic-adapter-20261129` at `790dc0240ab92a44c86a50a2aa07cabf51bbc813`
Expected CST source pin: `9fdc9d8010b854fd0a79daf912738150d4044f05`
Role: independent tester. No source file, test, schema, dependency, workflow, PR branch, PR metadata, or B1-owned file was edited. No HPC/SSH/Slurm/CP2K and no user scientific data used.

## 0. Overall result

| Item | Result |
|---|---|
| Exact source identity | VERIFIED (upstream tree SHA `de4b72cacd157816c8540116813cf7c4763be81f`, 85/85 blobs identical) |
| `pip install -e ".[md,dev,eis]"` | FAIL (blocked by git HTTPS; exact error below) |
| CST exact source verification | FAIL / unavailable (installed distribution is local editable, no VCS commit) |
| `test_md_pipeline_contract.py` | FAIL — collection error, 0 tests ran |
| `test_md_real_numerics.py` | FAIL — collection error, 0 real numerical tests ran (no skips either) |
| `test_md_postprocessing.py` | FAIL — collection error, 0 tests ran |
| `test_md_energy_semantics.py` | FAIL — 10 passed, 2 failed |
| Full `pytest -q -rs` | FAIL — 3 collection errors, 0 tests ran |
| `compileall -q src` | FAIL — 1 syntax error |
| Schema parse/meta-schema check | PASS for both schemas; Evidence Package fixture NOT BUILT |
| Source checkout integrity after tests | CLEAN (same local baseline HEAD, empty `git status --porcelain`) |

## 1. Environment (captured before tests)

- Windows 10 Enterprise G, build 19044 (`Microsoft Windows NT 10.0.19044.0`)
- Python 3.12.4; pip 24.0; Git 2.56.0.windows.4
- ASE 3.29.0; MDAnalysis 2.11.0; chem-scitoolkit 0.1.0; jsonschema 4.26.0
- All pytest runs used `TEMP/TMP=C:\t` and repository-root cwd.
- Full output: `logs/environment.txt`

### Checkout method and deviation (network)

Git-over-HTTPS to `github.com` is unusable in this environment: `Empty reply from server`, `Recv failure: Connection was reset`, and a 300 s connect timeout were observed for `git ls-remote`/`git fetch`, including for the exact target branch. The authenticated GitHub REST API is reachable. Therefore:

- Source was obtained from `GET /repos/Tuzhidingdong/Data_analysis/tarball/970633ae8faad42cf45962ca6d2a0fc627ecaf96`.
- `GET /git/commits/970633ae...` and `GET /git/trees/<tree>?recursive=1` were used to reconstruct and compare tree objects.
- Result: reconstructed root tree SHA `de4b72cacd157816c8540116813cf7c4763be81f` == upstream commit tree SHA; 85/85 blob SHA-256/SHA-1 checks matched; no blob mismatches. Evidence: `source_tree_verification.json`, `commit_metadata.json`.
- A local integrity baseline commit `487cf04818312a198f794a781cd9698c731d7546` was created **only** so that `git rev-parse HEAD` / `git status --porcelain` can detect modifications. It is NOT the upstream SHA; upstream identity is established by the tree/blob match above. This deviation is reported rather than hidden.

## 2. Dependency and source-verification evidence

Command (exact, from repository root, isolated venv `F:\cp2k practical\outputs\da_pr14_acceptance_20261129\venv`):

```
python -m pip install -e ".[md,dev,eis]"
```

Exit code `1`. Exact failure:

```
Collecting chem-scitoolkit@ git+https://github.com/Tuzhidingdong/chem-scitoolkit.git@9fdc9d8010b854fd0a79daf912738150d4044f05
  Cloning https://github.com/Tuzhidingdong/chem-scitoolkit.git (to revision 9fdc9d80...) ...
  Running command git clone --filter=blob:none --quiet https://github.com/Tuzhidingdong/chem-scitoolkit.git ...
  fatal: unable to access 'https://github.com/Tuzhidingdong/chem-scitoolkit.git/': Empty reply from server
  error: subprocess-exited-with-error ... git clone ... did not run successfully. exit code: 128
```

Evidence: `logs/pip_install_extras.txt`.

To still exercise the repository, two clearly labelled partial steps were run (not a substitute for the pinned dependency):

```
python -m pip install -e . --no-deps            # exit 0
python -m pip install "MDAnalysis>=2.9,<3" "pandas>=2.0" "scipy>=1.11" "numpy>=1.26"   # exit 0
```

Evidence: `logs/pip_partial_deps.txt`. The pip-generated `src/scientific_data_analysis.egg-info/` was removed afterwards to restore source cleanliness.

B1 public capability output (`python -c "from data_analysis.md_readers import md_reader_capabilities; print(md_reader_capabilities())"`):

- `chem_scitoolkit_expected_source_sha = 9fdc9d8010b854fd0a79daf912738150d4044f05`
- `chem_scitoolkit_source_sha = None`
- `chem_scitoolkit_source_verified = False`
- CP2K energy reader `available=False`, `registered_status='unavailable'`, reason: `chem-scitoolkit source revision is unverifiable: installed source is not https://github.com/Tuzhidingdong/chem-scitoolkit`
- MDAnalysis reader `available=True` (MDAnalysis 2.11.0); ASE reader `available=True` (3.29.0)

Installed CST PEP 610 `direct_url.json` (no credentials):

```
{"dir_info": {"editable": true}, "url": "file:///C:/Users/Administrator/.gemini/config/skills/chem-scitoolkit"}
```

There is no `vcs_info.commit_id`, so exact source verification cannot succeed. Per instruction, no fake fitter was substituted; exact-pinned CST fitter tests were left to skip/block (in practice they never reached execution because of the syntax error below).

## 3. Required commands, exit codes and counts

| Command | Exit | Result |
|---|---|---|
| `python -m pytest tests/test_md_pipeline_contract.py -q -rs` | 2 | `1 error during collection`, 0 tests run |
| `python -m pytest tests/test_md_real_numerics.py -q -rs` | 2 | `1 error during collection`, 0 tests run |
| `python -m pytest tests/test_md_postprocessing.py -q -rs` | 2 | `1 error during collection`, 0 tests run |
| `python -m pytest tests/test_md_energy_semantics.py -q -rs` | 1 | `2 failed, 10 passed in 0.16s` |
| `python -m pytest -q -rs` | 2 | `3 errors during collection`, 0 tests run |
| `python -m compileall -q src` | 1 | `*** Error compiling 'src\data_analysis\md_operations.py'... IndentationError` |

Raw logs: `logs/test_md_pipeline_contract.txt`, `logs/test_md_real_numerics.txt`, `logs/test_md_postprocessing.txt`, `logs/test_md_energy_semantics.txt`, `logs/pytest_full.txt`, `logs/compileall.txt`, console transcript `logs/test_run_console.txt`.

### Real numerical tests

`tests/test_md_real_numerics.py` failed during **import**, so **zero** real MDAnalysis InterRDF orthogonal/triclinic, identical-selection, EinsteinMSD, or exact-pinned CST fitter tests executed, and zero were reported as skipped. FakeRDF/FakeMSD contract tests are not counted as real algorithm regressions. This is a collection failure, not a numerical pass/fail result.

## 4. Exact failure details and attribution

### F-1 — Syntax error in B2-owned file (introduced by tested SHA)

- Nodes affected: collection of `tests/test_md_pipeline_contract.py`, `tests/test_md_real_numerics.py`, `tests/test_md_postprocessing.py`; `python -m compileall -q src`.
- Exact error: `IndentationError: expected an indented block after function definition on line 499 (md_operations.py, line 500)`.
- Cause in source: `src/data_analysis/md_operations.py` lines 499–500 contain a duplicated `def _load_mdanalysis():` line:

  ```python
  499: def _load_mdanalysis():
  500: def _load_mdanalysis():
  501:     try:
  ```

- Environment: Python 3.12.4; the same error occurs in `compileall` without pytest. The source blob is byte-identical to the pinned upstream commit (tree verification in §1), so this is attributable to the tested SHA, not to this Windows environment. No repair was applied.

### F-2 — `test_md_energy_semantics.py::test_reader_rechecks_source_sha_after_structured_parse`

- Exit 1; exact failure at `tests/test_md_energy_semantics.py:203`: `with pytest.raises(ValueError, match="ARTIFACT_CHANGED_DURING_READ"): Failed: DID NOT RAISE ValueError`.
- Runtime: Python 3.12.4, pytest 9.2.0, jsonschema 4.26.0, chem-scitoolkit unverified (see §2). The test monkeypatches `_installed_chem_scitoolkit_source_sha` and `_load_cp2k_energy_reader` with a mutating reader, so the missing exception is a reader-side recheck issue rather than a CST install issue.
- Attribution: **pre-existing**. The same test node fails identically (`2 failed, 10 passed`) on stacked base PR #13 head `790dc0240ab92a44c86a50a2aa07cabf51bbc813`. Evidence: `logs/base_md_energy_semantics.txt`.

### F-3 — `test_md_energy_semantics.py::test_reader_capability_marks_unverified_source_unavailable`

- Exit 1; exact failure: `AttributeError: '_Distribution' object has no attribute 'version'` at `src/data_analysis/md_readers.py:25` (`_distribution_version`) via `D:\Anaconda\Lib\importlib\metadata\__init__.py:889`.
- The test monkeypatches `md_readers.importlib.metadata.distribution` with a stub class that implements only `read_text`, but `list_md_readers()` also calls `_distribution_version(package)` → `importlib.metadata.version()` → `distribution(name).version`.
- Attribution: **pre-existing** (same node and exception on B1 base `790dc024`). Evidence: `logs/base_md_energy_semantics.txt`.

No failure was labelled generically as "tests failed"; each has node, command, exit code, traceback excerpt, versions and attribution above. Hosted Actions `runner_id=0` / `steps=[]` / `BlobNotFound` logs were not used as pass/fail evidence.

## 5. Schema validation (contract only, not scientific validation)

Both schemas parse as JSON and pass meta-schema validation with `jsonschema` 4.26.0 (`Draft202012Validator`):

- `schemas/analysis_run.schema.json`, SHA-256 `e120f48026f85952f084f1e9bf7e71a8593917f2a11fe5fff823c21370cde9f1`
- `schemas/evidence_package.schema.json`, SHA-256 `05e3fc6761699e04fb85d8b9e46670322cabb0f4649909cd37799aca423c3692`

Attempt to build one successful synthetic Evidence Package through the repository's dispatcher helper `tests/test_md_pipeline_contract.py::_run_pipeline` was **blocked** by the same F-1 `IndentationError` on module import. No fixture was invented and no instance-level schema validation is claimed. Evidence: `schema_validation.json`.

## 6. Post-test integrity

- `git rev-parse HEAD` after tests: `487cf04818312a198f794a781cd9698c731d7546` (same local baseline as before).
- `git status --porcelain` after tests: empty (generated `__pycache__` directories and pip egg-info were removed; no tracked file changed).
- No PR branch, PR metadata, B1 file, main, or Pipeline PR was modified. PR #14 remains Draft/open/unmerged.

## 7. Paths

All paths below are relative to this diagnostics branch directory `docs/qa/md_pipeline_contract_20261129_b2/`:

- `REPORT.md` (this file), `results.json` (machine-readable)
- `logs/environment.txt`, `logs/pip_install_extras.txt`, `logs/pip_partial_deps.txt`, `logs/test_run_console.txt`
- `logs/test_md_pipeline_contract.txt`, `logs/test_md_real_numerics.txt`, `logs/test_md_postprocessing.txt`, `logs/test_md_energy_semantics.txt`, `logs/pytest_full.txt`, `logs/compileall.txt`, `logs/base_md_energy_semantics.txt`
- `source_tree_verification.json`, `commit_metadata.json`, `schema_validation.json`
- `scripts/env_evidence.ps1`, `scripts/run_tests.ps1`, `scripts/schema_check.py`, `scripts/verify_tree.py`, `scripts/reconstruct_git.py`, `scripts/chain_probe.py`
