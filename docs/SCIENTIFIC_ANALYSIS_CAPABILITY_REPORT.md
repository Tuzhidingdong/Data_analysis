# Scientific Data Analysis Capability Report

## 1. Scope and assurance boundary

- Repository: `Tuzhidingdong/Data_analysis`
- Layered Excel development branch: `feat/excel-layered-understanding`
- Parent implementation: PR #5, branch `feat/scientific-measurement-analysis`
- Original integration baseline: PR #4, branch `feat/managed-data-interoperability`
- Excel dependency: the existing optional `tabular` extra declares `openpyxl>=3.1`.
- No real user workbook or research dataset was accessed or used as a test fixture.
- This report distinguishes code implemented, synthetic test fixtures authored, tests executed, local real-workbook acceptance and vendor verification. These are not interchangeable.

**Current assurance status:** implementation is present; 32 synthetic Excel test methods are authored; the tests have not executed because GitHub Actions runners have not been allocated. There is no real local workbook acceptance and no vendor workbook verification. Do not label this branch Synthetic-validated, Sample-validated or Vendor-verified.

## 2. Four independent stages

A successful earlier stage is not evidence that a later stage succeeded.

### Stage A — Workbook Reading

The bounded XLSX/XLSM reader performs OOXML preflight and reads workbook metadata, sheet names/states, dimensions, hidden rows/columns, merged ranges, Tables, defined names, data types, formula expressions and available cached-value views.

The `da-excel inspect` output directory contains:

- `workbook_inspection.json`: workbook and per-sheet structure, region candidates, header candidates, header-hierarchy candidates, unit-text candidates, formula/cache counts and stage statuses.
- `raw_cell_inventory.jsonl`: one record for every non-empty cell across every worksheet, not only selected measurement regions. Records retain the original typed value as exposed by openpyxl, formula expression, available cached-value view, cell data type, number format, Sheet/Cell coordinate and original source SHA-256. Text cells containing units and experimental notes are retained as cell values.
- `mapping_template.json`: an unconfirmed draft generated from the inspection.

The source workbook is not saved or modified by openpyxl. It is hash-checked before and after reading. The byte-identical registered Artifact remains the source of truth; the inventory is a source-linked representation, not a replacement for that original file.

### Stage B — Table/Region Detection

Detection is heuristic. It groups occupied row/column spans and emits candidates; it does not prove that each candidate is a scientific table or that no true table was missed. It does not select the first worksheet, first region, first non-empty row or highest-scoring header.

Each candidate includes a proposed range, non-empty cell count, an 8-row × 12-column maximum cell preview, candidate header rows, alternative multi-row header hierarchies with per-column cell coordinates, and unit-text candidates. Preview values retain raw cell type, formula expression, available cache and source coordinates for AI suggestions; the preview is proposal-only and never a parsed Dataset. All remain unconfirmed.

Machine-readable inspection status:
- `NEEDS_MAPPING`: exactly one candidate was identified, but a researcher must still select/confirm the region and meaning.
- `AMBIGUOUS_STRUCTURE`: there are zero or multiple candidate regions; the output preserves the candidate set and does not choose one.
- `UNSUPPORTED_FORMAT`: the file extension/container or a bounded structural preflight cannot be processed by this Reader.

### Stage C — Scientific Semantic Mapping

A persistent `mapping_config.json` must explicitly bind a source SHA-256 and specify exact Sheet, Range, Header rows, data start row, column names/roles/types/units, X and Y axes, sample, experimental conditions, grouping, replicate kind/definition, time/cycle/channel fields, missing-value policy, formula policy and merged-cell policy.

The mapping must set `mapping_status: "confirmed"` and include a separate confirmation record:
- `confirmed_by`
- ISO-8601 `confirmed_at`
- `confirmation_method: "explicit_user_review"`

The parse operation saves the exact mapping content used as `mapping_config.json` and records its SHA-256 and confirmation record in each Dataset and the parse manifest. This makes the applied semantic choices inspectable and reproducible. The confirmation record is an explicit audit assertion, not a cryptographic identity service.

AI may inspect the workbook structure plus the bounded `data_preview` to propose candidate regions and semantic mappings. Proposals are carried separately in `ai_suggestions`. Each suggestion must declare `origin: "ai"`, `status: "unconfirmed"` and source evidence. Suggestions do not populate or override the operational `regions`/column mapping fields. This implementation provides a place for runtime AI proposals to be recorded, but it does not itself invoke an LLM. A researcher must review selected choices, copy them into the confirmed mapping fields and explicitly confirm the resulting configuration.

### Stage D — Scientific Analysis

After confirmed mapping, the parser creates per-region:
- `dataset.json`
- `normalized_table.csv`
- `observations.jsonl`
- `cell_provenance.jsonl`
- `parse_report.json`
- `qc_report.json`

Each Observation has a deterministic ID tied to source SHA, sheet/cell locator and mapped variable. Sample/Condition/Experiment entity IDs are not invented. Cell provenance carries raw values, formulas, available caches, effective value origin, coordinates and source hash. Formula expressions are never executed. Formula cache values are only accepted with explicit `cached_only` policy and remain unverified; absent caches are not measurements.

Numeric analysis delegates to the existing `statistics.summarize_table` implementation. It requires explicitly numeric dependent-variable columns. Grouping and units come from the confirmed mapping. Independent replicate n requires a declared independent replicate design, an explicit confirmation and a definition. No hypothesis tests, smoothing, interpolation, unit conversion or outlier deletion are performed by this operation.

## 3. One-command executable workflow

The new `da-excel workflow` command orchestrates the actual closed loop:

```bash
da-register --project-root PROJECT --input measurements.xlsx --source-class instrument_export
da-excel inspect --input measurements.xlsx --output-dir PROJECT/data/derived/excel-inspection
# Researcher reviews and completes a persistent mapping_config.json.
da-excel workflow --project-root PROJECT --artifact-id ART-... --mapping mapping_config.json --output-dir PROJECT/data/derived/excel-workflow
```

The workflow output includes:
- `parse/mapping_config.json` and `parse/dataset_manifest.json`
- per-region Dataset, Observation JSONL, normalized table, cell provenance, parse report and QC report
- `analysis/<region_id>/statistics_summary.json`
- `evidence_package.json`
- `workflow_report.json` with the independent stage states and coverage measures

A parse success does not imply analysis success. The workflow marks these stages independently and publishes the Evidence Package only after the per-region analysis step completes. Existing lower-level `parse`, `analyze` and `da-evidence` commands remain available.

## 4. Coverage metrics — no blended Excel support percentage

| Measure | Operational definition | Current report semantics |
|---|---|---|
| Workbook structure read coverage | Sheets successfully read / OOXML worksheets found | Measured for each inspected workbook |
| Data-region identification coverage | True regions detected / annotated true regions | `NOT_MEASURABLE_WITHOUT_ANNOTATED_REFERENCE_REGIONS`; there is no labelled real-workbook denominator |
| Semantic mapping completion rate | Confirmed regions / regions included in the submitted mapping config | Measured for the explicitly submitted mapping only; it is not workbook-wide discovery recall |
| Scientific analysis completion rate | Analysed regions / confirmed mapped regions | Measured by `da-excel workflow` |

A candidate count is not a recall score. A 100% mapping completion rate for one supplied mapping does not prove every true data region in that workbook was discovered. This Reader must not publish one blended “Excel supported” percentage.

## 5. Layout-specific capability levels

| Layout family | Current bounded behavior | Assurance boundary |
|---|---|---|
| Simple rectangular measurement table | Candidate detection; exact range and semantics still require confirmed mapping; numeric analysis and QC after mapping | Synthetic fixture authored; not executed |
| Multi-sheet workbook | Reads and inventories each worksheet, including hidden sheets; detects candidates per sheet; does not infer relationships between sheets | Synthetic fixture authored; not executed |
| Multi-level / merged headers | Emits alternative header hierarchies with source coordinates; user selects exact header rows; parser preserves header path | Synthetic fixture authored; not executed |
| Multiple data regions | Heuristic contiguous row/column spans become separate candidates; every region requires review and explicit mapping | Synthetic fixture includes separated note/table regions; not executed |
| Workbook with experimental notes | Raw cell inventory preserves note cells and coordinates, including cells outside candidate regions; note meaning is not automatically interpreted or silently converted into dataset metadata | Only a separated note-region fixture is authored; interleaved experimental narratives are not validated |
| Cross-sheet / multi-table scientific relationships | No automatic sample/condition linking, joins or semantic inference | Not supported; explicit mapping and a future linking contract required |
| PivotTables, dashboards, charts, embedded images, shapes, Excel cell/threaded comments, connections/query tables, slicers, controls and Excel Data Model | Not converted into measurements by this Reader | Not covered |
| Legacy binary XLS, XLSB, encrypted/protected or vendor-specific workbook extensions | No parser fallback to text summary | Unsupported unless a separate validated adapter is added |

## 6. Synthetic fixture inventory and test execution

The current test file contains **32 synthetic Excel test methods**. The workbook fixture authoring covers:
- multiple worksheets, including a hidden worksheet;
- hidden rows and columns;
- merged cells and two-row hierarchical headers;
- an Excel Table and a defined name;
- a separated secondary region and note cells;
- formula expressions with no available cached result;
- missing and invalid values, QC findings and explicit replicate semantics;
- source-hash, provenance, source mutation, symlink and output-path safeguards;
- register → confirmed mapping → Dataset/Observation → descriptive statistics → Evidence Package;
- the new single-command workflow, mapping persistence, AI-suggestion separation and stage-specific inspection statuses.

These are **authored synthetic fixture cases**, not completed test results. No real instrument/vendor workbook was used. In particular, this fixture set does not establish support for interleaved experimental notes, complex cross-sheet layouts, pivot/dashboard workbooks, embedded visual objects, cached formula results generated by Excel, or vendor-specific workbook behavior.

### Execution record

- Tests authored: 32 Excel test methods.
- Pytest execution: **not verified as started** on the current branch.
- Compile check: **not verified as started** on the current branch.
- An inspected PR #6 Actions attempt: run `44997446660`, job `137131432989`, is marked failed but returned `steps: null` and no job log URL. Earlier branch attempts (`44996518894`, `44996708034`, `44996947328`, `44997027452`, `44997224305`) exposed the same no-step/no-log condition. There is no evidence that pytest or compileall started on these attempts. They are recorded as Actions execution/runner blockers with no test assertion result, not as code-test failures or passes.
- Earlier Actions attempts on the parent PR failed before runner allocation (`runner_id=0`, zero executed steps); those attempts are also not test failures or passes.
- Exact local PR checkout and execution were previously blocked by the environment's DNS resolution to github.com. No local execution result is claimed.
- The new branch's CI must be inspected after each material code change; a job that returns no step records or test logs is not a test result. A new CI run that also fails before allocating a runner must remain an execution blocker, not be reported as a test result.

**No test result is inferred from test source code, synthetic fixture construction, code review, or a workflow definition.** Do not change validation status to `synthetic-validated`, `sample-validated` or `vendor-verified` until the corresponding tests or real-file verification actually complete.

## 7. Safety and known technical limits

- Preflight explicitly detects chart/drawing/media, pivot, comment/threaded-comment, slicer, data-model/connections/query, embedded-object and control OOXML members. Inspection preserves ordinary cell inventory where readable but marks such workbooks `UNSUPPORTED_FORMAT`; scientific parsing is blocked.

- XLSX and non-macro-reading XLSM are the only containers accepted directly by `da-excel`. Legacy `.xls` is read through the optional xlrd-based `da-xls` converter (values only), which writes a derived `.xlsx` outside the source directory before inspection; `.xls` itself is not inspected in place.
- VBA projects are detected but not executed or preserved by this reader; workbook files are not re-saved.
- Formula expressions and cached values are read from separate openpyxl views; Excel's formula engine is never invoked. A cache may be missing or stale.
- External links are not followed.
- The Reader does not convert units, infer scientific meanings, fabricate sample/condition/replicate identifiers, remove outliers, interpolate, smooth or perform hypothesis testing.
- Region grouping is heuristic and may split or join regions incorrectly when tables have no separating blank rows/columns, when notes are interleaved, or when a workbook uses visual layout rather than rectangular cell structure.
- Cell inventory is a typed, source-hash-linked interpretation of the stored workbook, not a replacement for the byte-identical raw workbook.

## 8. Next validation gates

1. Execute the new 32-method synthetic suite and full repository tests in a functioning CI/local environment; record the exact commit and result.
2. Have the user supply representative local research workbooks for acceptance. Keep them outside the Skill and public test fixtures unless explicitly approved for redistribution.
3. For each supplied workbook, compare the Reader's candidate regions/header hierarchy against a researcher-labelled map; only then calculate region-identification recall/precision.
4. Add separate fixtures and acceptance gates for interleaved notes, adjacent regions, complex multi-sheet linking, formula cache presence/staleness and each demanded vendor export.
5. Only after those independent gates pass, upgrade the matching stage/layout validation status. Do not upgrade unrelated Excel layout families.

