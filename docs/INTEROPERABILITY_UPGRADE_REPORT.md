# Managed-data interoperability upgrade report

## 1. Baseline and delivery

- Repository: `Tuzhidingdong/Data_analysis`
- Original branch: `main`
- Original HEAD: `5684c6a762ac09caf24661c987b2e7a97eb0e2e7`
- Development branch: `feat/managed-data-interoperability`
- Final functional implementation commit before this report-only status amendment: `5d7774384101885a03c5c1100497863119df70b7`
- Scope: only Data_analysis was modified. Data_manager and Paper_plan were read-only/not modified.

## 2. Artifact Schema repair

New local registrations declare `storage_mode: local_copy`, retain `received_relative_path`, and record `stored_relative_path` relative to the Data_analysis project root. The ambiguous common Schema requirement for `relative_path` was removed. Conditional Schema rules require `stored_relative_path` for a local copy and `external_reference` for an externally managed reference.

The local intake copy, original directory layout, and SHA-256 verification path are preserved. New local registration records are validated against the formal Artifact Schema in `tests/test_register.py`. Historical records are not migrated; the Artifact resolver still accepts the historical `stored_relative_path` or `relative_path` form.

## 3. Data_manager Handoff v1.0.0 compatibility

The implementation was checked read-only against the current Data_manager files `schemas/analysis-handoff.schema.json` and `src/data_manager/handoff.py`. The importer requires:

- Root: `schema_version=1.0.0`, exact `source_system=Data_manager`, exact `target_system=Data_analysis`, `read_only=true`, and `record_count == len(records)`.
- Each record: `manager_record_id`, `manager_record_version_id`, `submission_id`, present `test_type_raw` and `sample_id_raw` (string or null), `v6_source` containing `sheet` and `row`, and a `files` array.
- Each file: `managed_file_id`, upstream `artifact_id` (string or null; ignored and never reused), `relative_path`, `sha256`, and exact `access_mode=read_only`.

The current Data_manager exporter also writes `size_bytes`, which Data_analysis requires for its integrity check, and `original_name`, which is retained as the Artifact's original name. The current upstream `v6_source` carries its workbook name, sheet, and row. Available manager record/version IDs, submission ID, raw test/sample labels, V6 source, and per-file record location are retained.

**Storage-root convention:** Data_manager's `LocalFolderAdapter` emits each `relative_path` relative to its configured `LocalFolderAdapter.root`. The user must supply that same managed-storage root to `--storage-root`; it is never hard-coded in Data_analysis.

## 4. External Artifact storage, safety, and Reader access

External references use `storage_mode=external_managed_reference`. The Artifact stores the configured absolute storage root and upstream relative path only under `external_reference`; no Data_analysis stored path is fabricated.

- `src/data_analysis/managed_handoff.py` validates Handoff metadata, managed file identity, read-only mode, relative path, declared size and SHA-256, then persists a machine-readable receipt in `registry/handoffs/`.
- `src/data_analysis/artifact_store.py` resolves both local and external Artifacts. It rejects absolute/drive-qualified paths, traversal, symlink components, missing/non-regular files and paths outside the configured root.
- The importer does not copy, move, rename, chmod, modify or delete managed source files.
- Size and SHA-256 are checked during import and rechecked by the Artifact access interface. `open_artifact(project_root, artifact_id)` opens a read-only stream and verifies the opened bytes before yielding. Existing path-based Readers can receive the verified path returned by `resolve_artifact_path(project_root, artifact_id)`.
- Artifact IDs are deterministic over `managed_file_id`, `manager_record_version_id` and SHA-256. Identical re-imports are skipped; different managed IDs, upstream versions or hashes remain distinct. The receipt records imported, skipped, failed items and the managed-file-to-Artifact mapping.

CLI:

```bash
da-import-managed --project-root ./analysis-project --handoff ./analysis_handoff.json --storage-root /path/to/the/data-manager-managed-root
```

## 5. Evidence Package exchange contract

Evidence Package output adds these top-level fields, independent of the existing `schema_version`:

```json
{
  "contract_id": "scientific-evidence-export",
  "contract_version": "1.0.0",
  "source_system": "Data_analysis"
}
```

The existing package `schema_version` remains unchanged. Dataset, Battery, Statistics, XRD, XANES, EIS and cross-modal summaries expose a shared provenance vocabulary:

- `source_artifact_ids`
- `dataset_id`, `analysis_run_id`, `operation_id`
- `source_sha256` and/or `source_hashes`
- `summary_sha256`
- `analysis_parameters`
- `warnings` and `limitations`

Values absent from source reports remain null/empty; no Observation IDs, source locators or other missing metadata are invented. Existing report-specific fields, `da-evidence` arguments and all seven report categories are retained. Full raw measurement arrays, spectra, trajectories, image pixels and large raw tables remain excluded.

## 6. Complete changed-file list

Added:
- `src/data_analysis/artifact_store.py`
- `src/data_analysis/managed_handoff.py`
- `tests/test_managed_handoff.py`
- `docs/INTEROPERABILITY_UPGRADE_REPORT.md`

Modified:
- `.agents/skills/scientific-data-analysis/SKILL.md`
- `.github/workflows/tests.yml`
- `AGENTS.md`
- `README.md`
- `docs/data_model.md`
- `docs/provenance.md`
- `pyproject.toml`
- `schemas/artifact.schema.json`
- `schemas/evidence_package.schema.json`
- `src/data_analysis/evidence.py`
- `src/data_analysis/register.py`
- `tests/test_evidence.py`
- `tests/test_register.py`

Total: 17 paths.

## 7. Test commands, case counts, and actual results

The repository CI workflow was amended to run the three focused test modules before the full regression:

```bash
python -m pytest tests/test_register.py -q
python -m pytest tests/test_managed_handoff.py -q
python -m pytest tests/test_evidence.py -q
python -m pytest
python -m compileall -q src
```

The changed test modules contain the following cases:

- `tests/test_register.py`: 5 test cases; includes full local Artifact Schema validation and historical Artifact resolver compatibility.
- `tests/test_managed_handoff.py`: 14 cases after expanding the four path-safety parametrizations; includes valid handoff, no-copy, idempotency, distinct managed IDs, revised version/hash identity, missing files, mismatched hashes, post-import tampering, read-only stream access and symlink/path rejection.
- `tests/test_evidence.py`: 15 test cases; includes all-category provenance contract validation and legacy Evidence Package compatibility.
- Total represented by the three focused modules: 34 test cases.

**Actual execution status: not run.** GitHub Actions did not allocate a runner for the feature commits. On the latest functional implementation commit, push run `44983910153` and PR run `44983914184` both terminated before job startup with `runner_id=0` and `steps=[]`. Earlier attempts and the report-update push run had the same result. No pytest, dependency installation or compileall command was started; the executed test count is therefore **0**, not a pass and not an assertion failure. There were no runner logs to diagnose further.

This is an Actions runner/infrastructure blocker. The code-level pytest result remains unverified until the workflow can obtain a runner or the commands are run in a local Python environment. All added fixtures are synthetic. This session did not run a local checkout or any laboratory data directory.

## 8. Reproducible synthetic example

Create a temporary directory `managed/` and write a synthetic file `managed/sample.csv`. Compute its byte size and SHA-256. Create an `analysis_handoff.json` with the v1.0.0 root fields; one record with manager record/version IDs, submission ID, test/sample labels, `v6_source={"workbook_name":"synthetic.xlsx","sheet":"Synthetic","row":2}` and a `files` list; and one file item containing `managed_file_id`, `artifact_id: null`, `original_name`, relative path `sample.csv`, SHA-256, size and `access_mode: read_only`.

Run:

```bash
da-import-managed --project-root ./analysis-project --handoff ./analysis_handoff.json --storage-root ./managed
```

The JSON receipt reports the new Artifact ID and `source_files_copied=false`. Resolve the Artifact before using an existing Reader:

```python
from data_analysis.artifact_store import resolve_artifact_path

source_path = resolve_artifact_path("./analysis-project", "ART-MNG-...")
# Pass source_path to an existing Reader's normal input/path argument.
```

If the managed source is subsequently changed or removed, resolution rejects it on the size/hash or missing-file check.

## 9. Compatibility

- Direct file/folder intake remains supported and still copies into `data/original_received/`.
- Existing Reader input/path APIs and analysis algorithms are unchanged; the verified Artifact resolver bridges Artifact IDs to normal Reader paths.
- Existing `da-evidence` arguments, report fields and report categories remain supported.
- Legacy Artifact records are read without Registry migration.
- Legacy Evidence Packages remain readable without exchange metadata.
- No Data_manager, Paper_plan, V6 workbook/rules or raw-data archive responsibilities were changed.

## 10. Paper_plan follow-up

Paper_plan should consume `scientific-evidence-export` contract version `1.0.0`, preserve Artifact IDs and hashes as source lineage, interpret null/empty fields as unavailable, and not require Data_manager metadata for packages created solely from direct local files. It should preserve the distinction between supplied observations, deterministic derived results and scientific interpretation; it must not infer Observation IDs or source locators absent from the Evidence Package.

## 11. Limitations and acceptance boundary

- External references require the same configured Data_manager managed-storage root to remain available; remote transport/replication is not implemented.
- Integrity is checked at import and Artifact access. Storage-level permissions, backups and availability remain the managed store's responsibility.
- A path-based third-party Reader has a small time-of-check/time-of-use window after path resolution; stream-oriented consumers should use `open_artifact` when feasible.
- GitHub Actions could not start a runner, so automated test execution remains outstanding.
- CI and synthetic tests do not substitute for the user's final local-instance acceptance with their actual Data_manager storage root and handoff.


---

# 12. Evidence Export v1.0.0 contract defect correction (PR #4 addendum, 2026-11-22)

## Files changed by this addendum

- Modified: \`schemas/evidence_package.schema.json\`.
- Modified: \`src/data_analysis/evidence.py\`.
- Modified: \`tests/test_evidence.py\`.
- Added: \`docs/examples/dataset_only_evidence_package.json\`.
- Added: \`docs/examples/battery_only_evidence_package.json\`.
- Added: \`docs/PAPER_PLAN_EVIDENCE_EXPORT_HANDOFF.md\`.
- Updated: this engineering report.

No Data_manager or Paper_plan files were modified. No analysis algorithm or \`da-evidence\` CLI argument changed.

## Schema difference before and after

### Dataset-only and report-only packages

Before this addendum, \`schemas/evidence_package.schema.json\` declared \`datasets.minItems=1\`. That incorrectly rejected real Battery-only, XRD-only, and other report-only outputs, even though \`build_evidence_package()\` accepted those combinations and emitted \`datasets=[]\`.

Now:

- \`datasets.minItems=0\`.
- The existing top-level \`allOf/anyOf\` remains and includes all seven count fields, each requiring a minimum of one in at least one branch.
- A package with all seven counts zero is rejected by the Schema; \`build_evidence_package()\` also continues to raise \`ValueError\` when all seven inputs are empty.
- No synthetic Dataset is injected.

### Seven-category count/array contract

The seven count fields remain required. The Schema now documents the matching array for every count in both \`$comment\` and the count property's \`description\`. The generator builds each count directly from \`len(output_array)\`; production tests assert all seven equalities, including a case with two entries in every category.

JSON Schema Draft 2020-12 does not provide a standard way to compare a scalar property with the length of a sibling array. For that reason this contract uses a standard Schema plus an explicit producer/consumer invariant, not a non-standard \`$data\` extension. Paper_plan must check each count against its corresponding array length at ingestion.

## Provenance Schema aligned with actual generation

The production Schema and \`_standard_provenance()\` now use consistent semantics across all seven item arrays:

- \`source_artifact_ids\`: array or null. A missing source field remains null; an explicitly supplied empty array remains empty.
- \`dataset_id\`: non-empty string for a Dataset summary; string or null for an analysis report.
- \`analysis_run_id\`: non-empty string or null. Cross-modal and Dataset summaries may legitimately have no run ID.
- \`operation_id\`: null for a Dataset summary when no operation applies; non-empty string for each of the six report categories.
- \`source_sha256\`: SHA-256 for a single source data file when applicable. Cross-modal evidence uses null because it has no single source-file SHA slot.
- \`source_hashes\`: array of available SHA-256 source hashes.
- \`summary_sha256\`: SHA-256 of the exact JSON summary/report file read by Evidence Export.
- \`analysis_parameters\`: object or null, preserving absence.
- \`warnings\` and \`limitations\`: array of strings or null. Missing is not converted into an asserted empty list.

The provenance helper rejects malformed IDs, malformed source hashes, and invalid warning/limitation types rather than silently emitting a package that contradicts the Schema. The code does not create Observation IDs, source locators, run IDs, parameters, or hash values that were not supplied or calculable from the actual input file.

\`source_sha256\` and \`source_hashes\` describe source data/source lineage. \`summary_sha256\` is the hash of the input JSON report/summary file. Neither field is the hash of the final serialized Evidence Package. The \`evidence_package_id\` is an identity derived from package identity inputs, not a file checksum.

## Production-generated contract tests

\`tests/test_evidence.py\` now contains 27 test functions (12 newly added contract tests). The new tests call the real \`build_evidence_package()\`, then validate the returned object with the production \`schemas/evidence_package.schema.json\`. They cover:

| Required scenario | Test coverage |
|---|---|
| Dataset-only | \`test_production_schema_accepts_dataset_only_package\` |
| Battery-only, \`datasets=[]\` | \`test_production_schema_accepts_battery_only_package_with_empty_datasets\` |
| XRD-only, \`datasets=[]\` | \`test_production_schema_accepts_xrd_only_package_with_empty_datasets\` |
| Statistics + XANES | \`test_production_schema_accepts_statistics_and_xanes_combination\` |
| All seven categories together | \`test_production_schema_accepts_all_seven_evidence_categories\` |
| All seven counts equal their array lengths | \`test_all_seven_count_fields_equal_actual_array_lengths\` |
| All seven categories empty | \`test_empty_evidence_package_is_rejected_by_builder_and_schema\` |
| Nullable/absent source metadata | \`test_report_provenance_schema_models_actual_nullable_fields\` |
| Non-empty Dataset identity and non-invented Dataset IDs | \`test_generated_dataset_id_is_nonempty_and_not_synthesized\` |
| Legacy package without exchange metadata | \`test_legacy_evidence_package_without_exchange_fields_remains_valid\` |
| Checked-in Dataset-only and Battery-only examples | Corresponding \`test_checked_in_*_example_matches_real_builder_output\` tests |

The test helper \`_assert_generated_package_matches_contract()\` validates with the production Schema and asserts all seven count/array length invariants. The checked-in examples are compared against real builder output, ignoring only the generated \`created_at\` timestamp.

These are implemented test assertions and coverage; because the runner was not allocated (see actual execution status below), they must not be represented as executed PASS results.

## Dataset-only and Battery-only examples

- Dataset-only: [\`docs/examples/dataset_only_evidence_package.json\`](examples/dataset_only_evidence_package.json). It contains \`dataset_count=1\` and six empty report arrays.
- Battery-only: [\`docs/examples/battery_only_evidence_package.json\`](examples/battery_only_evidence_package.json). It has exactly \`datasets=[]\`, \`dataset_count=0\`, \`battery_report_count=1\`, and zero/empty values for the other five report categories.

The Battery-only example retains its Battery \`analysis_run_id\`, \`operation_id\`, \`dataset_id\`, \`source_artifact_ids\`, source SHA, input report SHA, parameter object, warnings and limitations. It does not contain a fabricated Dataset or raw battery measurement array.

## Paper_plan contract handoff

The consumer-facing handoff is documented in [\`docs/PAPER_PLAN_EVIDENCE_EXPORT_HANDOFF.md\`](PAPER_PLAN_EVIDENCE_EXPORT_HANDOFF.md). It provides the full production Schema by reference to the sole authoritative JSON file, schema checksum, seven array/count field pairs, report identity fields, null semantics, source-vs-summary hash semantics, and the two compact examples.

Frozen identity:
- \`contract_id=scientific-evidence-export\`
- \`contract_version=1.0.0\`
- \`source_system=Data_analysis\`

Final production Schema:
- Path: \`schemas/evidence_package.schema.json\`
- SHA-256: \`d6a925f608044fad0ed7bfe350de6485d4098d7804c72a77a8021fe6ab847a14\`

Paper_plan must consume the whole Schema unchanged, accept \`datasets=[]\` when another category is present, check the seven count/array equalities, accept legacy packages without the three exchange metadata keys, preserve null as unavailable, and not invent Observation IDs or source locators.

## Commands and actual execution status

Targeted Evidence tests:

\`\`\`bash
python -m pytest tests/test_evidence.py -q
\`\`\`

Other required targeted and full regression commands:

\`\`\`bash
python -m pytest tests/test_register.py -q
python -m pytest tests/test_managed_handoff.py -q
python -m pytest
python -m compileall -q src
\`\`\`

**Actual result: none of these commands has executed in this session.** GitHub Actions runs on the addendum commits continue to fail before runner allocation. The latest PR/push runs for branch tip \`a8731944763363b138b7e3ebbdf3c55851a7e19c\` both show \`runner_id=0\` and \`steps=[]\`; therefore the test runner did not start and executed test count is zero. An independent local checkout was also unavailable because the container could not resolve \`github.com\` (\`git ls-remote\` returned \`Could not resolve host: github.com\`). The code-level status remains unverified, not PASS and not a pytest assertion failure.

## Implementation and PR reference

- Final functional Schema/code change commit: \`d7f480e8d36d25572d7b03fa9469e74a0df0a0f7\` (followed by handoff/report documentation commits).
- PR: https://github.com/Tuzhidingdong/Data_analysis/pull/4
- PR remains open and unmerged.
- The final branch HEAD is the authoritative final commit SHA shown on PR #4; the report-update commit itself cannot embed its own hash without creating a self-reference.
