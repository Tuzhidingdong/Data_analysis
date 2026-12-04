# DA-3 Architecture Decision — Reuse Main Artifact and Analysis Run Records

**Decision status:** Accept independent implementation on `main`; PR #4 is not a prerequisite.  
**Reviewed against:** Data_analysis `main` at `5684c6a762ac09caf24661c987b2e7a97eb0e2e7`, and open PR #4 head `a19c98a51c574b6d2abb4c6debae8aa4d51b39d0` (base `main`).  
**Scope:** DFT result provenance and evidence linkage only. No changes to PR #4 or its base/head.

## 1. Capabilities already present on main

- `schemas/artifact.schema.json` already requires Artifact identity, custody/source class, path, size, SHA-256, parse status, quality status, eligibility and use status. It also has `format_id`, `format_variant`, `parent_artifact_ids`, parser identity/version, warnings and limitations. `additionalProperties` is enabled.
- `src/data_analysis/register.py` already copies supplied inputs into the immutable `original_received` area, computes SHA-256 before/after copying, writes per-Artifact JSON records, and appends registration events. It persists `format_id` from `inventory.detect_format`.
- `schemas/analysis_run.schema.json` already supports input/output Artifact IDs, input/output hashes, operation ID/version, parameters, software versions, environment, status, warnings, assumptions, source locators and cache key. `additionalProperties` is enabled.
- `src/data_analysis/evidence.py` already builds compact source-linked Evidence Packages for existing modalities and retains source Artifact IDs and SHA-256 from upstream reports where those reports provide them.
- There is no `artifact_store.py` on this main snapshot. The DA-3 implementation can reference the existing Artifact IDs and hashes directly; it does not need a second storage or resolver subsystem.

## 2. Additional capabilities in open PR #4

PR #4 is titled “Add read-only managed Artifact interoperability and evidence export contract”. Its diff adds:
- `src/data_analysis/artifact_store.py`: safe local/external Artifact path and stream resolution, containment/symlink checks and revalidation of size/SHA-256 at access time.
- `src/data_analysis/managed_handoff.py`: import of read-only external Data_manager handoffs without copying managed files.
- An Artifact schema/storage-mode update for `local_copy` and `external_managed_reference`, including compatibility for legacy local records.
- A versioned `scientific-evidence-export@1.0.0` contract and consistent provenance vocabulary on existing evidence report categories.
- Focused tests and CI steps for the managed handoff and evidence contract.

These are valuable interoperability capabilities, but they address external managed-file resolution, schema/storage-mode alignment and a cross-project evidence exchange contract. They do not supply a DFT-specific provenance algorithm that DA-3 must reuse.

## 3. Minimum DA-3 implementation

Implement a DFT provenance envelope using the existing Artifact and Analysis Run identifiers:
- Require input and output Artifact IDs with 64-character SHA-256 values.
- Preserve structure Artifact ID/hash and approved-model hash when present.
- Record the upstream scheduler/HPC job reference as an opaque identifier only; never store hostnames, accounts, credentials or connection details.
- Record CP2K and parser identity/version, operation identity/version, parameters, units, assumptions, warnings and source locators.
- Record QC status separately from parse status and workflow/job completion.
- Derive a stable cache identity from input hashes, operation/version, parameters, software and relevant environment.
- Add no Artifact Store, database, storage migration or second parser.

## 4. Compatibility decision

Independent implementation on `main` is compatible. New DFT metadata can be carried in the existing Analysis Run record through its additive fields and `additionalProperties`; existing Artifact records, IDs, SHA-256, event ledger, cache and Evidence Package flow remain intact. The implementation must not rename existing fields or change direct-file intake semantics.

## 5. Future dependency conditions

DA-3 would need PR #4 (or an owner-approved equivalent) only if its scope is expanded to require one of:
1. Resolving managed external Artifacts by ID through `resolve_artifact_path` or `open_artifact`.
2. Importing Data_manager handoffs as non-copied, read-only external references.
3. Enforcing PR #4's storage-mode-specific Artifact schema contract and its evidence-export contract.

None of those capabilities is a requirement for the current DFT provenance linkage because the DFT intake path can use existing locally registered Artifact records and their SHA-256 values. If a later DFT workflow requires external managed sources, add a narrow integration against the owner-reviewed PR #4 interfaces after that PR is merged; do not copy its code.

## 6. Existing PR protection

PR #4 remains open, its base remains `main`, its head branch remains `feat/managed-data-interoperability`, and its implementation is not copied into this branch. PR #1–#10 are not edited or retargeted by this decision.
