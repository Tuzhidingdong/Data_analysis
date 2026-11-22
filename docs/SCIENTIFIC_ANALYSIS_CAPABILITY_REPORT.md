# Scientific Data Analysis Capability Report

## Scope and baseline

- Repository: `Tuzhidingdong/Data_analysis`
- Development branch: `feat/scientific-measurement-analysis`
- Base: PR #4 head `a19c98a51c574b6d2abb4c6debae8aa4d51b39d0` on `feat/managed-data-interoperability`
- Dependency: existing optional `tabular` extra already declares `openpyxl>=3.1`; no duplicate dependency was introduced.
- All new fixtures are synthetic and generated inside tests. No user research data or local project paths were accessed.

The pre-existing `tabular.py` reader handles delimited text with bounded-memory parsing and summary statistics. The registry described Excel as candidate only and `openpyxl` as a candidate. Existing `statistics.descriptive`, Battery, XRD, XAS, EIS and Evidence Package implementations were reused rather than rewritten.

## Added XLSX/XLSM capability

The new `src/data_analysis/excel.py` exposes `da-excel inspect`, `da-excel parse` and `da-excel analyze`.

- Inspection reports workbook metadata, sheets and visibility, hidden rows/columns, dimensions, merged cells, Excel Tables, defined names, cell type counts, formula/cache counts and samples, error cells, region candidates, header candidates and possible unit strings.
- Region and header proposals remain candidates. `mapping_template.json` is draft-only; parsing requires a source-hash-matched mapping whose `mapping_status` is explicitly `confirmed`.
- Mapping records exact worksheet/range, multirow header rows and data start, normalized labels, semantic roles, data types, original units, optional X/Y, sample, condition, grouping, replicate, time/cycle/channel columns, missing policy and formula policy.
- Parsing creates per-region `dataset.json`, `normalized_table.csv`, `observations.jsonl`, `cell_provenance.jsonl`, `qc_report.json` and `parse_report.json`, with an overall `dataset_manifest.json`.
- Source Artifact resolution uses the existing verified read-only Artifact store. The workbook SHA is checked before and after parsing. Source bytes are never written or saved by openpyxl.
- Observation IDs are deterministic from source SHA, sheet/cell locator and mapped variable. Sample/Condition/Experiment IDs are not invented; original labels remain in Observation metadata.
- `da-excel analyze` delegates to the existing `statistics.summarize_table` (operation `statistics.descriptive`) using explicit numeric value columns and grouping. Independent replicate summaries require explicit mapping confirmation.
- Dataset output contains compact column summaries and source locators and can be passed directly to `da-evidence`; full worksheet arrays are not embedded in the Evidence Package.

## Formula, macro and source safety

- XLSX and XLSM are accepted as OOXML containers; XLSM uses `keep_vba=False` and is never saved. VBA projects are detected, not executed or rewritten.
- Formula source text and cached-value views are read separately. No formulas are executed or recalculated. Mapping must select `exclude`, `cached_only` or `reject`. Cached values are flagged as unverified and may be stale; missing cache is parse-failed, not measured.
- External links are not followed; `keep_links=False`.
- ZIP member paths, duplicate members, entry count, uncompressed bytes, compression ratios, worksheet cell counts, cell coordinates and maximum scanned worksheet rectangle (2,000,000 cells) are bounded and checked before loading.
- Symlink sources are refused; Artifact paths use the existing safe resolver. Derived output cannot be placed under `raw` or `original_received`; output directories are staged and never silently overwritten.
- Missing and invalid values, duplicates, repeated/non-monotonic axes and explicit numeric-bound violations are reported without deleting or modifying source values.
- No automatic unit conversion, smoothing, interpolation, outlier removal or statistical inference is performed.

## Use example

Install the optional group:

```bash
python -m pip install -e ".[tabular]"
```

Register and inspect:

```bash
da-register --project-root PROJECT --input measurements.xlsx --source-class instrument_export
da-excel inspect --input measurements.xlsx --output-dir PROJECT/data/derived/excel-inspection
```

Review `workbook_inspection.json` and `mapping_template.json`; save an explicitly reviewed `mapping_config.json` with `mapping_status: confirmed`, the exact sheet/range/header/data rows and semantic column mapping. Then:

```bash
da-excel parse --project-root PROJECT --artifact-id ART-... --mapping mapping_config.json --output-dir PROJECT/data/derived/excel-parse
da-excel analyze --parse-dir PROJECT/data/derived/excel-parse --region-id R001 --output-dir PROJECT/data/derived/excel-analysis
da-evidence --dataset-json PROJECT/data/derived/excel-parse/regions/R001/dataset.json --statistics-json PROJECT/data/derived/excel-analysis/statistics_summary.json --output PROJECT/data/derived/excel-evidence.json
```

## Capability status matrix at this commit

| Family | Existing implementation / reuse | Test assurance at this stage | Not claimed |
|---|---|---|---|
| Excel XLSX/XLSM | New openpyxl inspection, confirmed mapping, parsing, provenance and QC | 19 synthetic tests authored; not executed (runner not allocated) | No real vendor workbook validation, no XLS support |
| CSV/TSV/text | Existing streaming `tabular.py` | Existing `tests/test_tabular.py` | No automatic scientific semantics |
| Statistics | Existing Welford descriptive statistics; explicit groups and replicate policy | Existing tests plus Excel pipeline synthetic integration | No automatic independent n, no hypothesis tests in this operation |
| Battery | Existing explicit cycle/mode/capacity mapping | Existing battery tests | No current-time integration or automatic segment assumptions |
| XRD | Existing XRDML/XY parser and local-maximum peak screening | Existing XRD tests | No phase identification or Rietveld refinement |
| XAS/XANES | Existing XDI parser and explicit-window normalization | Existing XAS tests | No Athena project or general EXAFS fitting |
| EIS | Existing Gamry DTA/generic table parsing, metrics, explicit Randles RC/CPE fitting and plots | Existing EIS tests | No automatic circuit selection or Kramers-Kronig validation |
| Evidence Package | Existing v1.0.0 builder reuses Dataset and Statistics compact summaries | Excel-to-Evidence synthetic integration test | No raw arrays or scientific conclusion auto-promotion |

For this branch, Excel is marked `implemented` because the Reader code exists; its Registry validation field is `synthetic-tests-authored-not-executed`. It is **not yet synthetic-validated**, sample-validated or vendor-verified. Other registry statuses remain grounded in their source code and existing tests; Candidate and Planned entries are not upgraded.

## Next format roadmap

1. XLSX/XLSM real vendor workbook fixtures and reference comparison, subject to supplied/redistributable examples.
2. Expand FTIR/Raman, XPS and thermal table readers through explicit vendor-neutral exports, each with format-specific fixtures and semantics.
3. Improve XRD background/fit capability only with reference fixtures and separate it from current peak screening.
4. Expand XAS EXAFS and calibration workflows after explicit instrument metadata/reference validation.
5. Extend multidimensional HDF5/NeXus/NetCDF and computational output readers based on actual demand and bounded-memory design.
6. Prioritize microscopy calibration/metadata-preserving image analysis and simulation trajectory readers only when representative test fixtures are available.

## Validation status and limitations

The branch adds synthetic tests only; the Reader currently has 19 Excel-focused synthetic test methods, but they have not executed because no GitHub Actions runner was allocated. These fixtures do not constitute real-world sample or vendor validation. Formula caches can be absent or stale. `openpyxl` reads cell values but does not reproduce Excel's calculation engine. The current parser requires explicit range and column mapping, does not implement unit conversion, does not invent sample/condition entities, and does not run statistical inference. The source-path workflow refuses symbolic-link inputs and derived-output paths so symlink targets are not silently followed.


## Test execution record

- Added `tests/test_excel.py` with 19 synthetic test methods covering workbook inspection, multi-sheet/hidden sheet metadata, merged and multirow headers, Tables and named ranges, formula/cache handling, mapping confirmation, missing/invalid values, QC, explicit replicate identity, two-workbook isolation, Evidence Package generation, source hash preservation and symlink guards.
- The configured CI commands are: `python -m pip install -e ".[dev,eis,tabular]"`, the existing focused register/managed-handoff/evidence tests, `python -m pytest`, and `python -m compileall -q src`.
- GitHub Actions runs `44995261226`, `44995422287`, `44995418398`, `44995483090` and `44995633892` completed before runner allocation. The latest job (`137125939824`) has `runner_id=0` and `steps=[]`; the earlier attempts show the same state. A failed-job retry also returned to runner ID 0 with zero steps. Thus pytest and compileall did **not** start; there is no execution result to report.
- A local checkout attempt was blocked because the execution environment could not resolve `github.com`. Although pytest, openpyxl and jsonschema packages are present in the container, the exact PR source tree was not available locally, so no local test run is claimed.
- This is a runner-allocation/environment blocker, not a test assertion failure. Re-run the full suite when GitHub Actions assigns a runner. Until then, this PR is an implementation candidate awaiting source review and executable CI, not an accepted scientific-data workflow.
