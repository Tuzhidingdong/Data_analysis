# Issue #72 — tester-only Windows evidence (PR #71 / Issue #70 fixes)

Tester-only: no production code/test/schema/dependency/workflow edit, no cherry-pick or merge, no real/user Cube data, no CP2K/HPC/SSH/Slurm.

## Exact code identity

- PR #71 head re-read from GitHub API: `cc7c8b4ae49ea2453b0e09c2b4feb3fa4f6ddd5e` (base PR #67 `7c389a3e83d060c9f43ce09509d8e239c54d63e5`).
- Git HTTPS transport was reset repeatedly on this Windows host, so the exact commit object could not be checked out via git. The exact-commit tarball was fetched through the GitHub API; its local `git write-tree` result is `1e34d2d528ee6e1a7f75b41e4a5ac5e0ad4bf93f`, identical to the API commit's tree SHA. Content is byte-identical to the target SHA; local `git rev-parse HEAD` was therefore not available (exit 1). No source was edited.

## Environment

Windows 10 Enterprise G, build 10.0.19044, 64-bit; Python 3.12.4; pytest 9.2.0; Ruff 0.17.6; ASE 3.30.0; NumPy 2.5.5; SciPy 1.18.1; Plotly 7.2.0. Installed exactly `.[dev,materials,plotting,science-analysis,dft-visualization]`.

## Commands / exit codes

See `exit_codes.txt`. Full stdout/stderr are preserved verbatim in this folder. Pytest was run with the default pytest temp root (no `--basetemp`).

## Result summary

- Required four-file pytest: **23 failed, 71 passed** (exit 1). All 23 failures are Windows long-path `FileNotFoundError` / `WinError 3` in `.delta-rho-*.staging` or `.cube-isosurface-*.staging` / `.recovery.json` paths under the default pytest temp root; verbatim messages are in `pytest_stdout.txt`. This includes the title/tolerance fingerprint tests, staged-write/recovery tests, missing-event retry tests and two Job output-path tests.
- Long-path recovery-owner test (`240 <= len(path) <= 247`): **PASSED** — create/update/injected-failure cleanup/retry with no temp leftovers.
- Windows `mklink /J` junction to a sibling Job: **PASSED** — `CROSS_JOB_ARTIFACT`, sibling sentinel and all sibling bytes unchanged.
- Concurrent same-AnalysisRun retries (24 threads): **PASSED** for both artifact and analysis_run event kinds — exactly one appended event and one run file.
- Changed title / tolerance fingerprints and missing-AnalysisRun-event retry: **FAILED** at this SHA under the default temp root, with the exact staging-path `FileNotFoundError` shown in logs.
- Ruff: **All checks passed** (exit 0). `compileall`: exit 0. CLI `operations`, `cube-3d --help`, `cube-diff --help`: exit 0.
- Synthetic difference + isosurfaces were successfully generated only when the project root was shortened to `C:\p72\p` (staging path length dropped below MAX_PATH); with normal workspace/temp paths the same code failed. HTML/metadata copies and their SHA-256 manifest are included as evidence only. Scientific QC remains `not_assessed`.

No code was changed to make failing tests pass.
