# Managed-data interoperability upgrade report

## 1. Baseline and delivery

- Repository: \`Tuzhidingdong/Data_analysis\`
- Original branch: \`main\`
- Original HEAD: \`5684c6a762ac09caf24661c987b2e7a97eb0e2e7\`
- Development branch: \`feat/managed-data-interoperability\`
- Final functional implementation commit before this report-only test-status amendment: `e0612877e5bb0d18b187c6dc35a999251ef13bec`. The current branch tip is the subsequent report amendment commit shown in the PR commit history.
- Scope: this repository only. No Data_manager or Paper_plan repository was changed.

## 2. Artifact model and Schema repair

New local registrations declare \`storage_mode: local_copy\`, preserve \`received_relative_path\`, and record \`stored_relative_path\` relative to the Data_analysis project root. The ambiguous common Schema requirement for \`relative_path\` is removed. Conditional schema rules require \`stored_relative_path\` for a local copy and \`external_reference\` for an external managed reference. The existing copy, SHA-256-before/after-copy and directory-preservation behavior remains in the local registration path.

Managed files declare \`storage_mode: external_managed_reference\`; their source path is recorded only in \`external_reference.relative_path\`, relative to the user-configured \`external_reference.storage_root\`. They have no Data_analysis stored path. Legacy Artifact records remain readable through their historical \`stored_relative_path\` or \`relative_path\`; no Registry migration is required.

## 3. Handoff v1.0.0 compatibility and import receipt

The importer requires Handoff \`schema_version=1.0.0\`, \`source_system=Data_manager\`, \`target_system=Data_analysis\`, \`read_only=true\`, and an exact \`record_count\`. It consumes manager record/version IDs, \`submission_id\`, raw test/sample labels, \`v6_source\`, and file-level \`managed_file_id\`, \`relative_path\`, \`sha256\`, \`size_bytes\` and \`access_mode\`.

\`\`\`bash
da-import-managed --project-root ./analysis-project --handoff ./analysis_handoff.json --storage-root /path/to/managed-storage
\`\`\`

The importer verifies size and SHA-256; rejects absolute/drive-qualified paths, traversal, symlinks, missing/non-regular files, unsupported access modes and size/hash mismatches; and never copies, moves, renames or modifies managed originals. Deterministic Artifact identity uses \`managed_file_id\`, \`manager_record_version_id\` and SHA-256. A repeat import skips an existing identity, whereas distinct managed IDs, versions or hashes remain separate. The machine-readable receipt is saved under \`registry/handoffs/\` and includes imported, skipped, failed and mapping arrays.

## 4. External Artifact storage and Reader access

The record stores the configured absolute storage root and upstream relative path inside \`external_reference\`; it does not fabricate a Data_analysis local path. \`data_analysis.artifact_store.resolve_artifact_path(project_root, artifact_id)\` resolves local/external Artifacts and rechecks size/SHA-256 before returning a path accepted by existing Reader functions and \`--input\` arguments. \`open_artifact(project_root, artifact_id)\` exposes a read-only stream only after verifying bytes on the opened descriptor.

## 5. Evidence Package export contract

Evidence Package output adds the optional exchange marker:

\`\`\`json
{
  "contract_id": "scientific-evidence-export",
  "contract_version": "1.0.0",
  "source_system": "Data_analysis"
}
\`\`\`

The existing \`schema_version\` remains \`1.0.0\`. Dataset, Battery, Statistics, XRD, XANES, EIS and cross-modal summaries expose a common vocabulary: \`source_artifact_ids\`, \`dataset_id\`, \`analysis_run_id\`, \`operation_id\`, \`source_sha256\` / \`source_hashes\`, \`summary_sha256\`, \`analysis_parameters\`, \`warnings\` and \`limitations\`. Unavailable fields remain null/empty; no Observation IDs or source locators are invented. Existing report-specific fields and bounded evidence sampling are retained. Full raw measurement arrays, spectra, trajectories, image pixels and large raw tables remain excluded.

## 6. Complete modified/new file list

- Added: \`src/data_analysis/artifact_store.py\`, \`src/data_analysis/managed_handoff.py\`, \`tests/test_managed_handoff.py\`.
- Modified: \`src/data_analysis/register.py\`, \`src/data_analysis/evidence.py\`.
- Modified: \`schemas/artifact.schema.json\`, \`schemas/evidence_package.schema.json\`.
- Modified: \`tests/test_register.py\`, \`tests/test_evidence.py\`.
- Modified: \`pyproject.toml\`, \`README.md\`, \`docs/data_model.md\`, \`docs/provenance.md\`.
- Modified: \`.agents/skills/scientific-data-analysis/SKILL.md\`, \`AGENTS.md\`.
- Added: \`docs/INTEROPERABILITY_UPGRADE_REPORT.md\`.

## 7. Test commands and results

Targeted commands:

\`\`\`bash
python -m pytest tests/test_register.py -q
python -m pytest tests/test_managed_handoff.py -q
python -m pytest tests/test_evidence.py -q
\`\`\`

Full CI regression:

\`\`\`bash
python -m pip install -e ".[dev,eis]"
python -m pytest
python -m compileall -q src
\`\`\`

### Test collection represented in the changed modules

- \`tests/test_register.py\`: 5 test cases in the file; the existing local registration test now validates the complete Artifact record against the formal Schema, and one legacy resolver test was added.
- \`tests/test_managed_handoff.py\`: 13 cases after expanding the four path-safety parametrizations.
- \`tests/test_evidence.py\`: 15 test cases; two new checks validate the complete exchange provenance contract and legacy package compatibility.
- Focused total represented by these three modules: 33 test cases.

### Actual execution outcome

No pytest or compileall test case was executed by GitHub Actions in this run. The push workflow run \`44983668379\` failed before runner allocation; its retry (attempt 2) also terminated with \`runner_id=0\` and \`steps=[]\`. The PR-triggered run \`44983676051\` had the same pre-runner failure. The job log endpoint returned no log object. Therefore:

| Command | Actual result | Executed test count |
|---|---|---:|
| \`python -m pytest tests/test_register.py -q\` | Not started: runner unavailable | 0 |
| \`python -m pytest tests/test_managed_handoff.py -q\` | Not started: runner unavailable | 0 |
| \`python -m pytest tests/test_evidence.py -q\` | Not started: runner unavailable | 0 |
| \`python -m pip install -e ".[dev,eis]"\` | Not started: runner unavailable | 0 |
| \`python -m pytest\` | Not started: runner unavailable | 0 |
| \`python -m compileall -q src\` | Not started: runner unavailable | 0 |

These are workflow infrastructure failures, not pytest assertions. The code-level test status is **unverified** until a GitHub Actions runner or a local Python environment executes the commands. The workflow now includes the requested targeted commands before the full suite. All fixtures added for this task are synthetic. This GitHub-connected editing session did not run a local checkout or the user's laboratory paths.

## 8. Reproducible synthetic usage example

Create \`managed/sample.csv\` in a temporary storage directory, calculate its byte size and SHA-256, and create a Handoff v1.0.0 JSON envelope with \`source_system=Data_manager\`, \`target_system=Data_analysis\`, \`read_only=true\`, and \`record_count\` equal to the records array length. Each record contains manager record/version IDs plus a \`files\` array with \`managed_file_id\`, relative path, hash, size and \`access_mode=read_only\`.

Run:

\`\`\`bash
da-import-managed --project-root ./analysis-project --handoff ./analysis_handoff.json --storage-root ./managed
\`\`\`

The JSON receipt reports the Artifact mapping and \`source_files_copied=false\`. Resolve an Artifact for an existing Reader:

\`\`\`python
from data_analysis.artifact_store import resolve_artifact_path
source = resolve_artifact_path("./analysis-project", "ART-MNG-...")
\`\`\`

Any subsequent source modification is rejected by the resolver's hash/size check.

## 9. Compatibility

- Direct file/folder intake remains available and continues copying into \`data/original_received/\`.
- Existing Readers retain their ordinary path inputs; verified Artifact resolution bridges the Artifact ID to that same input interface.
- Existing \`da-evidence\` arguments and all report categories remain supported.
- Legacy Artifact records are readable without rewriting the Registry.
- Legacy Evidence Packages remain valid without exchange metadata.
- No Data_manager, Paper_plan, V6 workbook/rules, Reader algorithm or scientific calculation semantics were changed.

## 10. Paper_plan follow-up

Paper_plan should consume \`scientific-evidence-export\` contract version \`1.0.0\`, preserve source IDs and hashes as provenance, interpret null/empty values as unavailable, and not require Data_manager metadata for Evidence Packages produced from direct local files. It should retain the distinction between supplied observations, deterministic derived results and scientific interpretation. It must not infer Observation IDs or source locators absent from source reports.

## 11. Limitations and acceptance boundary

- External references depend on the configured managed storage root remaining accessible; remote transport/replication is not implemented.
- Size and SHA-256 are revalidated at import and Artifact access. Storage-level permissions, backups and availability remain the managed store's responsibility.
- A path-based third-party Reader has a small time-of-check/time-of-use window after path resolution; stream-oriented readers should use \`open_artifact\` where feasible.
- CI is not a substitute for the user's final local-instance acceptance with their own storage configuration.
