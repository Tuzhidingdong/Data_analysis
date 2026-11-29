# DA development, architecture decision and CI status

**Base:** `main` at `5684c6a762ac09caf24661c987b2e7a97eb0e2e7`  
**Development branch:** `cp2k-dft-artifact-and-evidence-support`  
**Current implementation head at report creation:** `11c3b1c3e535d63da51de962e9d2b47096437d94`  
**Draft PR:** https://github.com/Tuzhidingdong/Data_analysis/pull/11

## Feature mapping

- **DA-1:** Content-signature identification for CP2K input/output, CP2K PDOS, single-field Gaussian cube headers and finite-displacement force tables; associated entries in `registries/formats.json`.
- **DA-2:** Candidate reader registrations for `cp2k-input-tools` and `cp2k-output-tools`; deterministic DFT provenance and normalized-result operation entries in `registries/operations.json`. The external parsers are not duplicated and remain candidates pending runtime fixture validation.
- **DA-3:** `src/data_analysis/dft_provenance.py` creates source-linked Analysis Run records using existing registered Artifact IDs and SHA-256 values. Additive fields and `schemas/dft_provenance.schema.json` formalize DFT lineage. No second Artifact Store or database is introduced.

## DA-3 architecture decision

See [DA3_ARCHITECTURE_DECISION.md](DA3_ARCHITECTURE_DECISION.md).

**Decision:** PR #4 is not a prerequisite for the scoped DA-3 implementation. Main already exposes Artifact IDs, SHA-256, immutable intake/records, Analysis Run inputs/outputs/parameters/software/cache metadata and source-linked evidence packages. PR #4 adds a separate managed external-file resolution and handoff/export contract. Those interfaces are not needed for the current DFT provenance record. If DFT scope later requires read-only external managed Artifact resolution or Data_manager handoffs, integrate against owner-reviewed PR #4 interfaces only after it is merged.

PR #4's code was not copied. Its branch/base were not changed. Existing PR #1–#10 were not modified, retargeted or used as a dependency.

## Commits

- `c89cbdad3cd687a902a46d87cad198133c896133` — DA-1/DA-2 registries, provenance package, synthetic tests and DA-3 architecture decision.
- `b98043ea6d272e4477ef2e86d2c9dc2b6d227ab5` — CP2K content-signature regex correction.
- `694712ae76465e432cb61162b6f2d2f6a4bd9e44` — implementation progress note.
- `11c3b1c3e535d63da51de962e9d2b47096437d94` — formal DFT provenance schema and operation ID test alignment.

## Actions status and limits

Existing workflow: `.github/workflows/tests.yml`  
Commands configured by the repository: `python -m pip install -e ".[dev,eis]"`, `python -m pytest`, and `python -m compileall -q src`.

Latest PR-triggered run for head `11c3b1c3e535d63da51de962e9d2b47096437d94`:
https://github.com/Tuzhidingdong/Data_analysis/actions/runs/45924412925

- Job ID: `140262308389`
- Initial attempt: failure; no step list returned.
- One authorized rerun of the failed job was performed through the GitHub Actions API.
- Attempt 2: failure; the job still returns an empty step list.
- Job log retrieval: HTTP 404 `BlobNotFound` (GitHub Actions log archive missing/unavailable).
- Therefore there is no evidence that dependency installation, pytest or compileall started. This is an Actions diagnostic/runner evidence gap; the code is **not** marked tested or passed.

The user-requested `workflow_dispatch` on the current `main` baseline was not triggered: the available GitHub connector exposes workflow/run/job reads and reruns but no `workflow_dispatch` dispatch action. No write to `main` and no substitute branch/commit trigger was used. Historical main run `42734373166` (head `5684c6a762ac09caf24661c987b2e7a97eb0e2e7`) was a push run that failed on 2026-11-10; it is historical evidence only and is not treated as a diagnosis of the current branch.

## Current limitations

- DA code requires a successful Runner execution before any testing claim; the existing run failure cannot be attributed to the new code while the Job has no steps/log archive.
- The target CP2K parser/reader packages require fixture-based compatibility validation before changing their registry status from candidate.
- No production DFT/HPC job or Slurm task was run.
- BeiLong_HPC and UCAS_hpc were not modified.
- Draft PR #11 remains open and unmerged.


## Latest Runner evidence after the initial status note

The status-note commit placed the branch at `ab9fbc7d960fb4f5c79ea0d1d10814dc6241c485` and triggered PR run:
https://github.com/Tuzhidingdong/Data_analysis/actions/runs/45924781801

- PR run head: `ab9fbc7d960fb4f5c79ea0d1d10814dc6241c485`
- Attempt 1: Job ID `140263468845`, conclusion `failure`, empty steps.
- Attempt 2 (one GitHub Actions API rerun): Job ID `140264367231`, conclusion `failure`, empty steps.
- The Job Steps API returned an empty list for both attempts.
- The Job Logs API returned HTTP 404 `BlobNotFound` for both attempts.

No pytest or compileall result can be inferred from these runs; the test commands have not been evidenced as started. The failure is retained as a Runner/log-archive diagnostic limitation and is not attributed to the DFT code.

No `workflow_dispatch` request was sent to `main`: the available connector exposes GET/run/job inspection and rerun actions, but no workflow-dispatch trigger operation. No main-branch workaround was used.


## Subsequent PR run for the diagnostic report commit

The current status-report commit `0335812d8dffc6d7fd5b2b67b2e7de1c95793bc8` itself triggered PR run:
https://github.com/Tuzhidingdong/Data_analysis/actions/runs/45925270736

- Job ID: `140265011868`
- Conclusion: `failure`
- Job Steps API: empty array.
- Job Logs API: HTTP 404 `BlobNotFound`.

This run is not a pytest failure report: no step-level evidence is available to show that pytest or compileall started. It repeats the existing Actions runner/log-archive diagnostic limitation.


## DFT MVP usage and interface follow-up

The original public `create_dft_analysis_run()` and `package_normalized_dft_result()` signatures and payload fields remain unchanged. The current branch adds an opt-in registry-backed entry point:

- `src/data_analysis/dft_readers.py`: `list_dft_readers()` reports registered reader state and local availability; `read_dft_file()` dispatches content-identified formats and returns `parsed`, `validated` (syntax check without a returned tree), `reader_unavailable`, `unsupported_format`, `parse_failed` or `source_unavailable` (missing/non-file input).
- `src/data_analysis/dft_operations.py`: `list_dft_operations()`, `get_dft_operation()`, `run_dft_operation()` and `dft_capabilities()` are backed by `registries/operations.json`.
- `src/data_analysis/dft_cli.py` adds the `da-dft` command:
  - `da-dft readers [--format cp2k_input]`
  - `da-dft operations`
  - `da-dft capabilities [--format cp2k_pdos]`
  - `da-dft read --input calculation.inp`
- `create_dft_analysis_run_from_project()` resolves existing registered Artifact IDs, re-verifies their stored SHA-256, records parser/operation versions, parameters, units, warnings, assumptions and source locations, then persists the Analysis Run under `registry/analysis_runs` and appends an event to the existing `registry/events/events.jsonl`. Identical repeat calls are idempotent.
- `build_evidence_package(..., dft_analysis_runs=[...])` and `da-evidence --dft-run-json ...` include compact DFT provenance. Raw arrays and normalized numeric payloads are not copied into the Evidence Package.

Optional tools can be installed separately with `python -m pip install -e ".[dft]"`. The stdlib force-table reader is available without this extra. CP2K input/output, PDOS and Cube external routes remain registry candidates until tested against representative files with the relevant optional tools installed. An absent optional tool returns `reader_unavailable`; it is not presented as a parse error or successful parse.

The Actions diagnostic limitation remains unchanged. The latest observed PR run for the previous code head had no step list; this follow-up does not retry that job. New test coverage added in this follow-up remains pending a Runner result with readable steps/logs.


## Public Artifact resolver and derived-output registration

The DFT integration now exposes two owner-side functions in
data_analysis.artifact_store. This module is a thin façade over the existing
registry/artifacts records, data/derived files and registry/events/events.jsonl;
it is not a second Artifact Store.

- resolve_artifact_path(project_root, artifact_id) returns a Path. It resolves the
  Artifact record internally, rejects unsafe IDs, path traversal and symlink
  components, confirms the file remains inside the project root, and recomputes
  SHA-256 before returning the path. Pipeline should call this API rather than read
  registry JSON.
- register_derived_artifact(project_root, file_path, *, source_artifact_ids, ...)
  registers an already-persisted ordinary file under data/derived. It verifies
  each parent Artifact and its hash, computes the output hash and detected/declared
  format, stores source IDs, parser metadata and caller-supplied provenance, then
  appends the registration event. It never creates or copies the output file.
  The returned mapping includes artifact_id, sha256, format_id and source_locator,
  and can be passed directly as an output_artifacts item to
  create_dft_analysis_run_from_project.

Minimal example:

~~~python
from pathlib import Path
from data_analysis.artifact_store import register_derived_artifact, resolve_artifact_path
from data_analysis.dft_provenance import create_dft_analysis_run_from_project

project = Path("my-project")
# parsed.json must already exist beneath project/data/derived/.
derived = register_derived_artifact(
    project,
    project / "data/derived/parsed.json",
    source_artifact_ids=["ART-INPUT-ID"],
    format_id="json_records",
    parser_id="my-parser",
    parser_version="1.0",
    parse_status="parsed",
    provenance={"operation_id": "dft.artifact.read", "operation_version": "1.0.0"},
)
verified_path = resolve_artifact_path(project, derived["artifact_id"])
run = create_dft_analysis_run_from_project(
    project_root=str(project),
    input_artifact_ids=["ART-INPUT-ID"],
    output_artifacts=[derived],
    operation_id="dft.analysis.process",
    operation_version="1.0.0",
    parameters={},
    software={"data-analysis": "0.1.0"},
)
# run["analysis_run"]["output_artifact_ids"] now contains derived["artifact_id"].
~~~

The registration API deliberately requires at least one already-registered source
Artifact and an on-disk output under data/derived; an in-memory reader result,
missing file, outside-project path or unregistered source cannot be promoted to an
Artifact. The resolver revalidates SHA-256 on every resolution. Focused tests are
in tests/test_dft_artifact_api.py; execution remains subject to the repository
Runner evidence noted above.

## Agent B continuation — verified DFT Analysis Run outputs

**Continuation commits on the existing PR #11 branch**
- `4aff2e8c0900576353676321b6f9865161011b63`: route project Artifact lookup through the public `resolve_artifact_path` API and verify every supplied output Artifact against the registered record and resolved bytes before constructing an Analysis Run.
- `b52a370ea996e38352a62ad9240f17081c433c4e`: add synthetic regression coverage for unregistered output IDs, forged output hashes, modified registered bytes, and a partial/truncated output provenance record.
- `27857b7ac8af292b648d3c819c915670276aa4f7`: update the project-provenance storage fixture to register a real derived output Artifact instead of passing an unregistered placeholder ID.
- `d4175848e0d445b3405c31d3e359601939059bf7`: calculate verified output digests in bounded memory.

The project-backed DFT Analysis Run path now validates both inputs and outputs against the same existing Artifact registry. The output descriptor's Artifact ID must resolve, its registered SHA-256 must match the caller-supplied SHA-256, and its bytes are rechecked by the public resolver. The output role supplied by the caller is retained; format and source locator are taken from the registered record. No second registry or database was added.

The new synthetic test exercises a partial result with an explicit blocked QC status, parser warnings and a truncation limitation. It verifies persisted input/output IDs and hashes, rejection of unregistered and forged output descriptors, and rejection after the registered output bytes are modified.

## CI recheck after Agent B changes

- Code head exercised by this CI run: `d4175848e0d445b3405c31d3e359601939059bf7`
- Push/PR workflow run: https://github.com/Tuzhidingdong/Data_analysis/actions/runs/46216916168
- Job ID: `141202990746`
- Conclusion: `failure`
- Job Steps API: empty array.
- Job Logs API: HTTP 404 `BlobNotFound`.

The new run reproduces the same observability failure as the earlier runs. GitHub exposes no completed step record and no downloadable job log. Consequently there is still no evidence that dependency installation, pytest or compileall started. **The CI failure root cause remains unresolved**; it is not attributed to the DFT implementation, dependency installation or Actions infrastructure without step/log evidence. No test pass is claimed from this run.

The configured hosted test commands remain:
`python -m pip install -e ".[dev,eis]"`,
`python -m pytest`, and
`python -m compileall -q src`.
The `dft` extra remains optional and is not installed by this workflow; therefore this CI workflow does not validate live compatibility with the optional CP2K parser packages.

## Pipeline API contract review — runtime execution still pending

The Pipeline PR #10 adapter was inspected against the pinned Data_analysis source contract:
- `register_inputs(project_root, input_path, source_class=..., received_from=...)` returns a manifest containing `registered_count`, `artifact_ids` and `failures`.
- `register_derived_artifact(project_root, file_path, *, source_artifact_ids, format_id, source_class, parser_id, parser_version, provenance, parse_status, parse_assurance, limitations, ...)` returns a descriptor containing `artifact_id`, `sha256`, `format_id`, `source_locator` and the stored Artifact record.
- `resolve_artifact_path(project_root, artifact_id)` returns a `Path` after registry identity, path safety and SHA-256 verification.

These parameter names and return fields match the Pipeline adapter's call sites and the existing Pipeline integration test assertions. However, Pipeline PR #10's own hosted report records its pinned real Data_analysis Artifact-chain integration test as **1 skipped**. This source-level contract review is not an executed integration test. The required Windows command and exact pinned checkout are documented in Pipeline's `docs/qa/LITERATURE_ACQUISITION_WINDOWS_ACCEPTANCE_RUNBOOK.md`; no local Windows runner was available in this execution, so the actual Pipeline → Data_analysis API call-through remains **NOT RUN / NOT ACCEPTED**.

## Current DA disposition

- DA-1: content-aware DFT signatures and format registry coverage are implemented with synthetic detection tests. CP2K output, CP2K PDOS, cube and force-table detection do not infer unsupported physical meaning from suffixes alone.
- DA-2: operation dispatch is implemented; `cp2k-input-tools` and `cp2k-output-tools` remain explicitly `candidate`. Mocked adapter tests are not claimed as compatibility verification against real CP2K output variants.
- DA-3: provenance and Evidence Package linkage reuse the existing Artifact and Analysis Run records. Both input and output Artifact references are now checked against registered bytes before project-backed Analysis Run creation.
- No production CP2K calculation, Slurm submission or HPC connection was performed. BeiLong_HPC and UCAS_hpc were not changed.


## Final output-hash recheck

- Final continuation head: `ac7916ed43b2d5f8d3c2d8fa81f5d170b8863a85`.
- After resolving an Artifact path, the project-backed Analysis Run helper streams the bytes and compares the digest again with the registry SHA-256 before constructing the run. This closes the interval between the resolver's own integrity check and provenance record creation.
- No new test result is attributed to this change until the corresponding Hosted workflow exposes readable job steps/logs.
