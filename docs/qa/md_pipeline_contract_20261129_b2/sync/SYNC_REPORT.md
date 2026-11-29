# PR #14 stacked-branch sync report (Agent B2) — 2026-11-29

Trigger: PR #14 comment `issuecomment-7253661271`. Task: after PR #12 and PR #13 publish their fixed SHAs, sync the latest B1 branch into PR #14 and publish the final combined SHA. This is a branch-sync task; no algorithm rewrite, no merge into main, no test-only retest claim.

## Start conditions (verified before acting)

| Condition | Evidence | Result |
|---|---|---|
| PR #12 Agent A inventory duplicate-parser cleanup published new exact HEAD | PR #12 comment `7253789140`: `d29418c94f838b8ddc9d571d6d8bc8662389bf13` | MET |
| PR #13 B1 Reader fixes + ASE Cell API published new exact HEAD and included latest PR #12 | PR #13 comment `7253799565`: `8236244ad23e6fb7ad8d6ba48c02028df6b28b69`; commit parents include `d29418c…` | MET |

Additional pre-merge checks: B1 parent list = [`4e28c07b…`, `d29418c9…`]; PR #14 old head `9f600bc5672d5f6379c255d4d188bda1a1d2d477` has a single `def _load_mdanalysis():` at line 499 (syntax fix present). Evidence: `premerge_verification.json`.

## Action and merge graph

Auditable merge via GitHub REST `POST /repos/Tuzhidingdong/Data_analysis/merges` (git-over-HTTPS to github.com is blocked in this environment):

- base: `feat/md-pipeline-contract-20261129` @ `9f600bc5672d5f6379c255d4d188bda1a1d2d477`
- head: `8236244ad23e6fb7ad8d6ba48c02028df6b28b69` (B1, includes PR #12 `d29418c9…`)
- conflicts: **none** (API returned 201; no manual conflict resolution, no ownership trade-off)
- new PR #14 exact HEAD: **`f82c8447117b95bb8618069b3c81b4e160088d73`**
- merge commit parents: `9f600bc5672d5f6379c255d4d188bda1a1d2d477` (B2 old) and `8236244ad23e6fb7ad8d6ba48c02028df6b28b69` (B1 latest)

Graph (newest first):

```
f82c844  merge B1 -> B2            (PR #14 final combined SHA)
├─ 9f600bc  B2 old head (dispatcher, evidence, schemas, tests, syntax fix)
└─ 8236244  B1 head (Reader fixes, ASE Cell API)
   ├─ 4e28c07  B1 history
   └─ d29418c  PR #12 Agent A inventory fix
```

## Ancestry / no lost commits

| Compare | Status | ahead / behind | merge-base | Interpretation |
|---|---|---|---|---|
| B1 `8236244` → final `f82c844` | ahead | 41 / 0 | `8236244` | full B1 tree is ancestor; B2 commits preserved |
| PR #12 `d29418c` → final `f82c844` | ahead | 55 / 0 | `d29418c` | latest parent chain included |
| B2 old `9f600bc` → final `f82c844` | ahead | 7 / 0 | `9f600bc` | no B2 commit dropped |

The 7 commits added on the B2 side are the PR #12 fix (`29df894`), B1 fixes (`59268d9`, `4886773`), B1/PR #12 merge commits (`4e28c07`, `d29418c`, `8236244`) and the final merge commit (`f82c844`).

## Changed files

Relative to B1 `8236244` (B2 contributions retained): `docs/MD_PIPELINE_DISPATCHER_CONTRACT.md`, `schemas/analysis_run.schema.json`, `schemas/evidence_package.schema.json`, `src/data_analysis/evidence.py`, `src/data_analysis/md_operations.py`, `tests/test_md_pipeline_contract.py`, `tests/test_md_postprocessing.py`, `tests/test_md_real_numerics.py`.

Relative to B2 old `9f600bc` (upstream fixes incorporated): `src/data_analysis/inventory.py`, `src/data_analysis/md_readers.py`, `tests/test_inventory.py`, `tests/test_md_energy_semantics.py`, `tests/test_md_postprocessing.py`.

`tests/test_md_postprocessing.py` changed on both sides and was merged automatically; both ownership sets were retained (verified by source markers below).

## Post-merge verification on the final tree

Source fetched via authenticated GitHub API tarball of `f82c844` (no PR branch modification):

- `python -m compileall -q src` → exit **0**, no errors. (`logs/final_compileall.txt`)
- `ruff` is not installed in this environment, so no ruff static result is claimed; `compileall` is the static/syntax check reported.
- B2 syntax fix retained: `md_operations.py` has exactly one `def _load_mdanalysis():` (line 498); `NONCANONICAL_CELL_ORIENTATION_UNSUPPORTED`, `run_md_operation()`, `build_evidence_package()` and both schemas are present.
- PR #12 fix retained: `inventory.py` uses `ase.io.iread`.
- B1 fixes retained: `test_md_energy_semantics.py` uses `resolve_artifact_path(project, artifact_id)` for the registered copy and stubs `_distribution_version` for the capability test.

Evidence: `postmerge_verification.json`, `premerge_verification.json`, `final_compileall.txt`, `verify_premerge.py`, `verify_postmerge.py`.

## Status and handoff

- PR #14 remains **Draft / open / unmerged**; PR metadata was not changed; PR #12/#13 branches and main untouched.
- No HPC/SSH/Slurm/CP2K, no user scientific data, no algorithm rewrite.
- Final exact SHA for the Local Windows Agent to accept: **`f82c8447117b95bb8618069b3c81b4e160088d73`**. Earlier intermediate SHAs (`9f600bc…`, `970633ae…`) do not represent this combined tree.
