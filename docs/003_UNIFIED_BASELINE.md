# 003 Unified Integration Baseline

## Purpose and ownership boundary

This branch integrates the independently developed Data_analysis capabilities into one installable, versioned baseline. It does not implement or duplicate ProjectPipeline orchestration, does not submit HPC jobs, and does not replace the local execution agent. An upstream planner (Pipeline 001) selects the scientific operation and supplies confirmed inputs and parameters; Data_analysis provides registered readers, deterministic operations, Artifact custody, AnalysisRun provenance and Evidence export.

The integration branch is a four-parent merge commit so that the original development heads remain visible in ancestry. No existing PR branch was rewritten, closed or merged into `main`.

## Source PR dependency graph

| Development line | Source order | Role |
|---|---|---|
| Windows / electrochemistry / XRD | #1 | Windows/parser fixes and electrochemistry/XRD adapters |
| Neware / academic figures | #2 → #3 | Neware NDAX/NDC and manifest-based publication figure production |
| Managed Artifact / scientific analysis | #4 → #5 → #6 → #7 → #8 → #9 → #10 | External read-only Artifact references, Excel confirmation workflow, condition-aware analysis, time-series analysis, hypothesis discovery and Evidence export |
| DFT / MD | #11 → #12 → #13 → #14 → #16 | CP2K parsing/provenance, maintained MD post-processing, energy semantics, dispatcher metadata contract |

PR #15 was not present in the repository at the baseline refresh. Existing PRs remain open and unmodified.

## Integration order and ownership

1. Start from the DFT/MD chain head (#16) to retain its AnalysisRun, provenance and MD metadata contracts.
2. Integrate #10's generic Evidence/provenance layer and #4's read-only managed handoff/Artifact schema.
3. Add #1 and #3's non-conflicting parsers, instrument adapters, figure engine, documentation, schemas and tests.
4. Resolve shared registries by stable `reader_id`, `format_id`, and `operation_id`; resolve EIS by retaining the publication figure implementation while normalizing unit-bearing headers before strict quantity matching.
5. Publish the capability registry and upstream request/result schemas. Acceptance remains pending until a real GitHub runner and local real-data fixtures are available.

Shared-file ownership in this baseline:
- `pyproject.toml`: unified optional extras and CLI entry points; project version 0.3.0.
- `registries/readers.json`, `formats.json`, `operations.json`: canonical merged lists; registry presence is not runtime availability.
- `registries/capabilities.json`: authoritative capability state; code presence is not validation evidence.
- `schemas/artifact.schema.json`: Artifact custody and external managed-reference contract.
- `src/data_analysis/artifact_store.py`: safe local/external resolution, hash verification and derived Artifact registration.
- `src/data_analysis/evidence.py` plus `schemas/evidence_package.schema.json`: generic and DFT/MD Evidence.
- `src/data_analysis/eis.py`: EIS parser plus academic figure outputs.
- `.github/workflows/tests.yml`: combined dependency install, focused tests, full pytest and compileall.

## Public model contracts

### Artifact

Artifact schema version remains 1.0.0. An Artifact records immutable identity, source/custody class, byte size, SHA-256, parse state, QC state, analysis eligibility and use state. Storage is explicit:

- `local_copy`: an immutable project-managed copy with `stored_relative_path`.
- `external_managed_reference`: no local copy; `external_reference` declares the upstream system, configured storage root, relative path, read-only mode and managed-file identity.

Resolution validates path containment/symlink constraints, byte size and SHA-256 before exposing a path or stream. A missing, unsafe, writable, size-mismatched or hash-mismatched external reference must fail closed. Derived Artifact records point to parent Artifact IDs and are written to the derived registry; registration does not mutate source bytes.

### AnalysisRun

AnalysisRun schema version remains the PR #16 schema. Each run records operation ID/version, input/output Artifact IDs and hashes, parameters, software/environment, timestamps, status, source locators and modality-specific DFT/MD provenance. A successful process exit is not scientific QC.

### Independent scientific states

Do not collapse these values into one boolean:

- `parse_status`: whether/how the bytes were decoded (not_attempted, parsed, partial, failed, unsupported, ambiguous).
- `quality_status`: data QC assessment (not_assessed, acceptable, acceptable_with_caveat, suspect, failed_qc, unreadable).
- `analysis_eligibility`: whether the artifact/data can enter a specified analysis (not_assessed, eligible, eligible_with_caveat, ineligible, pending_author_decision).
- `use_status`: whether it is selected/used in the study (undecided, candidate, used, not_used, pending_author_decision).

Capability status is a fifth, separate axis. A capability can be implemented while an Artifact remains not assessed or ineligible.

### Evidence Package

Evidence schema version 1.1.0 adds optional DFT and MD sections to the existing generic dataset/battery/statistics/XRD/XANES/EIS/cross-modal package. Existing 1.0.0 package instances remain compatible because DFT/MD sections are additive and are not added to the required list. Every compact report preserves input/output IDs, hashes, operation/version, parameters/software, warnings/limitations and the source run summary hash. Raw arrays, trajectories and full spectra remain on disk.

The Evidence builder rejects malformed report records and refuses to overwrite a prior package. Structural JSON Schema validity does not establish scientific correctness.

## Capability state contract

`registries/capabilities.json` is the authoritative capability state source:

- `implemented`: code path exists; it does not claim tests were executed.
- `synthetic_validated`: exact revision passed a recorded synthetic/reference fixture.
- `sample_validated`: representative real sample was executed and compared with an identified trusted reference.
- `vendor_verified`: exact vendor variant was compared with an authoritative vendor export/reference.
- `blocked`: an explicit prerequisite/acceptance item is missing.
- `unsupported`: the feature is outside the implemented scope.

`data_analysis.capabilities.get_capability()` reads the record. `require_capability()` defaults to implemented/validated states and raises `CapabilityUnavailableError` for blocked/unsupported capabilities. Do not promote a state without revision, test/sample ID and evidence hashes.

## Pipeline 001 public handoff

The request and result are versioned independently of the CLI implementation:

- `schemas/data_analysis_request.schema.json`: Pipeline 001 sends request ID, input Artifact IDs or supplied paths, capability/operation IDs, confirmed parameters/decision IDs, output policy and pipeline task/idempotency context.
- `schemas/data_analysis_response.schema.json`: Data_analysis returns execution status, operation/capability states, AnalysisRun IDs, output Artifact IDs, optional Evidence package path/SHA/schema version, blocking reasons, warnings and independent state summaries.

The response status (`completed | partial | blocked | failed`) describes execution only. It must not replace parse/QC/eligibility/use states.

There is deliberately no new generic orchestration engine in this integration. The caller dispatches to existing operation-specific commands/APIs, for example `da-import-managed`, `da-excel`, `da-neware-ndax`, `da-xrd`, `da-eis`, `da-science`, `da-dft` and `da-evidence`. The contract is the stable handoff boundary, not a second ProjectPipeline.

## Verification and acceptance boundary

The prior PR-triggered Actions runs failed before a runner was assigned: runner ID was 0, runner name was empty and the job had no steps. Those runs are infrastructure failures, not pytest results. The unified workflow installs the complete optional dependency set and runs focused interoperability tests, the full suite and compileall. This branch is not accepted until the workflow produces actual runner/job/step/log evidence and the local Agent executes real-data checks.

No real Neware NDC/BTSDA comparison, vendor XRD comparison file, or other researcher sample was bundled into this repository baseline. Accordingly, no capability is marked sample_validated or vendor_verified.

