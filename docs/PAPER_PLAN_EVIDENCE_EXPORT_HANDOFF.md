# Paper_plan handoff: Scientific Evidence Export v1.0.0

## Contract identity

- \`contract_id\`: \`scientific-evidence-export\`
- \`contract_version\`: \`1.0.0\`
- \`source_system\`: \`Data_analysis\`

## Authoritative production Schema

The complete, authoritative production Schema is:

[\`schemas/evidence_package.schema.json\`](../schemas/evidence_package.schema.json)

This JSON file is the sole production contract definition. Do not copy it into a second editable Schema, narrow its properties, or construct a Paper_plan-only substitute. Pin or record the Schema SHA-256 when implementing the consumer.

- Schema SHA-256: \`c80c1bcd14564f5389dbe377d96aaa22d17c660a790aa328f45ec3c28bd71fd2\`
- Schema contract: JSON Schema Draft 2020-12
- Exchange metadata is optional for legacy packages. New Data_analysis exports always contain the three contract identity fields above.

## Seven report categories and count/array pairs

| Category | Count field | Array field | Identifying fields |
|---|---|---|---|
| Dataset | \`dataset_count\` | \`datasets\` | \`dataset_id\` |
| Battery | \`battery_report_count\` | \`battery_reports\` | \`analysis_run_id\`, \`operation_id\` |
| Statistics | \`statistics_report_count\` | \`statistics_reports\` | \`analysis_run_id\`, \`operation_id\` |
| XRD | \`xrd_report_count\` | \`xrd_reports\` | \`analysis_run_id\`, \`operation_id\` |
| XANES | \`xanes_report_count\` | \`xanes_reports\` | \`analysis_run_id\`, \`operation_id\` |
| EIS | \`eis_report_count\` | \`eis_reports\` | \`analysis_run_id\`, \`operation_id\` |
| Cross-modal | \`cross_modal_report_count\` | \`cross_modal_reports\` | \`cross_modal_evidence_id\`, \`operation_id\`, \`study_id\` |

A legal package may have an empty \`datasets\` array. At least one of the seven category arrays must contain an item. A package with all seven arrays empty is invalid.

For each package, Data_analysis sets every count directly from the length of its corresponding output array. The production tests check all seven equalities. JSON Schema Draft 2020-12 has no standard keyword for comparing a scalar property to the length of a sibling array; Paper_plan must also check \`count_field == len(array_field)\` when ingesting external JSON rather than relying on an invented non-standard Schema extension.

## Shared provenance semantics

Every item in all seven arrays contains these fields:

| Field | Meaning and nullability |
|---|---|
| \`source_artifact_ids\` | IDs explicitly carried by the source report. \`null\` means no value was supplied; an explicit empty array remains empty. No IDs are invented. |
| \`dataset_id\` | Associated Dataset ID when present; otherwise \`null\`. Dataset summary items require a non-empty string ID. |
| \`analysis_run_id\` | Source analysis run identifier when present; otherwise \`null\`. |
| \`operation_id\` | \`null\` for Dataset summaries; a validated, non-empty operation string for the six analysis-report categories. |
| \`source_sha256\` | SHA-256 of the underlying source data when one source file is applicable. Cross-modal packages set this to \`null\` because they do not have one single source file. |
| \`source_hashes\` | Explicit source SHA-256 values available to the report. Cross-modal summaries include the manifest hash and source-report hashes. |
| \`summary_sha256\` | SHA-256 of the exact JSON summary/report file consumed by Evidence Export. It is not the Evidence Package file hash. |
| \`analysis_parameters\` | Actual recorded parameter/configuration object; \`null\` when none is available. |
| \`warnings\` | The source report's warnings; \`null\` means the source did not provide the field, while \`[]\` means it explicitly provided an empty list. |
| \`limitations\` | The source report's limitations; \`null\` means absent, while \`[]\` means explicitly empty. |

The package's \`evidence_package_id\` is a stable identifier derived from the package identity inputs. It is not a SHA-256 checksum of the serialized Evidence Package. No \`observation_id\` is synthesized. The compact package excludes raw measurement arrays, full spectra, trajectories, image pixels, and large original tables.

## Synthetic examples

Both checked-in examples are compact JSON and validate against the authoritative production Schema:

- [Dataset-only Evidence Package](examples/dataset_only_evidence_package.json): \`datasets\` contains one item; all six report arrays are empty.
- [Battery-only Evidence Package](examples/battery_only_evidence_package.json): \`datasets=[]\`, \`dataset_count=0\`, \`battery_report_count=1\`, and the other five report categories have zero count and empty arrays.

The production test module calls the actual \`build_evidence_package()\` for both cases, validates the generated object using \`schemas/evidence_package.schema.json\`, and compares it with the checked-in example after excluding only the generated timestamp.

## Consumer requirements

1. Validate input against the full production Schema linked above.
2. Check all seven count/array length equalities.
3. Treat null provenance values as unavailable; do not infer an Observation ID, Dataset ID, Artifact ID, source path, run ID, or analysis parameter.
4. Preserve the distinction between \`source_sha256\` (source data), \`source_hashes\` (available source hash set), and \`summary_sha256\` (input report JSON).
5. Accept report-only packages where \`datasets=[]\`.
6. Continue accepting legacy Evidence Packages where \`contract_id\`, \`contract_version\`, and \`source_system\` are absent.
