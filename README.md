# Data Analysis Skill for Scientific Research

A script-first scientific data ingestion, structuring, quality-control and analysis framework.

The project is designed for researcher-supplied experimental, computational and machine-learning data. It is independent of manuscript generation: it prepares trustworthy, traceable data and analysis outputs that can later be consumed by a scientist or by scientific-paper-agent.


## Excel scientific measurement ingestion

Install the optional dependency group:

```bash
python -m pip install -e ".[tabular]"
```

Register the original workbook and inspect it without assigning scientific meaning:

```bash
da-register --project-root PROJECT --input /path/to/measurements.xlsx --source-class instrument_export
da-excel inspect --input /path/to/measurements.xlsx --output-dir PROJECT/data/derived/excel-inspection
```

Legacy BIFF `.xls` is not inspected in place. With the optional `xls` extra (`xlrd`), convert a values-only copy outside the source directory, then inspect the derived `.xlsx`:

```bash
da-xls convert original.xls PROJECT/data/derived/legacy-xls/original.xlsx
da-excel inspect --input PROJECT/data/derived/legacy-xls/original.xlsx --output-dir PROJECT/data/derived/excel-inspection
```

Inspection writes:
- `workbook_inspection.json`: workbook/sheet structure, candidate regions with bounded previews (maximum 8 rows × 12 columns), alternative header hierarchies, unit-text candidates, formulas/caches and stage states.
- `raw_cell_inventory.jsonl`: every non-empty source cell across every sheet, with original cell coordinate, value/type, formula, available cached value, number format and source hash. This includes cells outside candidate measurement regions, such as notes.
- `mapping_template.json`: draft-only region and column map. It never selects a sheet, region or header automatically.

A detected candidate is not a parsed dataset. A single candidate returns `NEEDS_MAPPING`; multiple or absent candidates return `AMBIGUOUS_STRUCTURE`; unsupported extensions/layouts return `UNSUPPORTED_FORMAT`. Review all candidate regions and select exactly what should be analysed. Copy the template to a persistent `mapping_config.json`, then explicitly fill in exact Sheet, Range, Header rows, data start row, mapped columns and each column's `unit_original` (use `null` when unknown or inapplicable), sample/condition/replicate choices, X/Y/time/cycle/channel axes, and missing/formula policies. For unavailable roles, explicitly use `null`, an empty array or `unknown`; do not omit the decision. Set `mapping_status: "confirmed"` and provide `confirmation` with `confirmed_by`, an ISO-8601 `confirmed_at`, and `confirmation_method: "explicit_user_review"`.

AI may use the bounded cell preview and structural candidates to contribute proposals in `ai_suggestions`; each proposal must carry `origin: "ai"`, `status: "unconfirmed"`, and its source evidence. Suggestions are kept separate from confirmed `regions`; the Reader never consumes them as operational mappings. The user must transfer selected choices into the mapping fields and record confirmation.

One command runs the confirmed mapping through parsing, QC, general descriptive statistics and Evidence Package generation:

```bash
da-excel workflow --project-root PROJECT --artifact-id ART-... --mapping mapping_config.json --output-dir PROJECT/data/derived/excel-workflow
```

It produces the persistent mapping copy, Dataset, Observation JSONL, normalized table, full cell provenance, per-region parse/QC reports, descriptive-statistics reports, Evidence Package and a stage/coverage report. The lower-level `parse`, `analyze` and `da-evidence` commands remain available separately.

### Four independent stage contracts

1. **Workbook Reading** reads OOXML workbook structure and preserves original cell records. A successful read does not prove that measurement regions were correctly identified.
2. **Table/Region Detection** emits candidates only. The current detector is conservative and heuristic; it does not claim recall or select the first sheet/region/header.
3. **Scientific Semantic Mapping** requires persistent, source-hash-matched, explicitly user-confirmed mapping. AI suggestions are non-authoritative.
4. **Scientific Analysis** runs only after mapping, numeric type, axis/group/replicate declarations and QC policies are explicit. It delegates descriptive statistics to the existing implementation and does not imply hypothesis testing.

Stage coverage is reported separately. Workbook structure read coverage is the exact Sheet count read divided by the OOXML Sheet count. Region-identification recall is `not_measurable` until annotated reference workbooks exist. Mapping completion is measured against the regions included in the confirmed mapping, not against an unknown count of true regions in the workbook. Analysis completion is measured against confirmed mapped regions.

XLSX and non-macro-reading XLSM are the only implemented workbook containers. Preflight detects charts/drawings/media, pivots, comments/threaded comments, slicers, data-model/connections/query tables, embedded objects and controls; such workbooks are marked `UNSUPPORTED_FORMAT` and scientific parsing is blocked. No formula, VBA or external-link execution, recalculation, unit conversion, outlier deletion, interpolation or smoothing is performed. Formula expressions and cached results remain separate; cached-only results may be missing or stale. No sample, experiment or condition entities are invented. See `docs/SCIENTIFIC_ANALYSIS_CAPABILITY_REPORT.md` for the layout-specific support matrix and validation boundaries.

## Core principles

1. **Scripts before LLMs.** Inventory, hashing, parsing, conversion, numerical calculations, statistics, signal processing, fitting and plotting are deterministic operations whenever a reliable programmatic route exists.
2. **LLM for scientific reasoning.** Models receive compact, source-linked evidence packages and help compare results, identify patterns, formulate interpretations and explain uncertainty. They do not replace numerical computation.
3. **Preserve originals.** Source files are immutable. Every parse, conversion, cleaning operation and analysis writes a separate derived artifact with provenance.
4. **Conservative parsing.** Extensions are hints, not proof. Ambiguous formats stop for clarification or a neutral export rather than guessed binary decoding.
5. **Traceable conclusions.** Results link to input artifacts, selected observations, methods, parameters, software versions and generated outputs.
6. **Upgradeable by design.** Formats, readers, analysis operations and schemas are registered independently. Optional dependencies are loaded only when needed.
7. **No silent scientific decisions.** Parse status, quality, analysis eligibility and scientific use are independent states.

## Hypothesis discovery

The condition-response pipeline provides a deterministic signal index and a separate mandatory scientific-synthesis stage. Small local signals (including one observation per compared level) are retained; complete condition profiles are preserved without exhaustively comparing every bundle pair. The Skill/LLM must then combine related signals into distinct hypothesis families, inspect counterevidence and direction reversals, generate falsifiable predictions and rank hypotheses by scientific value. The machine-generated signal index is not the completed scientific report. The interface consumes normalized observations and confirmed variable roles from any supported reader or modality-specific feature extractor; it is not an Excel-only workflow.

See docs/hypothesis_discovery.md.

## Execution model

| Layer | Primary implementation | Responsibility |
|---|---|---|
| Intake and inventory | Python / filesystem tools | Immutable copies, file listing, hashes, sidecars and duplicate relationships |
| Format detection | Signatures + registry | Conservative candidates, confidence and ambiguity |
| Parsing | Specialist CLI / Python readers | Decode data and metadata into structured outputs |
| Standardization | Python | Units, axes, samples, conditions, replicates and canonical datasets |
| QC and numerical analysis | Python / validated libraries | Deterministic checks, calculations, fitting, statistics and plots |
| Scientific synthesis | LLM, when useful | Pattern interpretation, cross-condition comparison and uncertainty |
| Evidence and provenance | JSON/JSONL + content hashes | Immutable records, analysis lineage and source locators |

Large arrays, trajectories, spectra and image pixels are not copied into model prompts.

## Format coverage

The registry spans tabular data, diffraction, spectroscopy, electrochemistry, thermal analysis, microscopy, scientific imaging, structures, computational chemistry, molecular dynamics and ML outputs. Candidate and planned adapters are clearly distinguished from implemented/tested ones.

See:
- .agents/skills/scientific-data-analysis/SKILL.md
- docs/openreadout.md
- docs/battery_analysis.md
- docs/xrd_analysis.md
- docs/xas_analysis.md
- schemas/xrd_scans.schema.json
- schemas/xrd_peak_report.schema.json
- schemas/xanes_normalization.schema.json
- docs/statistics.md
- schemas/statistics_summary.schema.json
- schemas/battery_metrics.schema.json
- schemas/observation.schema.json
- schemas/decision.schema.json
- schemas/study_design.schema.json
- schemas/analysis_plan.schema.json
- schemas/analysis_result.schema.json
- schemas/scientific_statistics_report.schema.json
- schemas/evidence_package.schema.json
- workflows/intake_parse_analyse.yaml
- docs/parsing_strategy.md
- docs/analysis_policy.md
- docs/architecture.md
- docs/provenance.md
- registries/formats.json
- registries/readers.json
- registries/operations.json

## Quick start

The core currently uses Python's standard library; optional readers are not installed automatically.

```bash
python -m pip install -e ".[dev]"
da-register --project-root ./research_project --input ./incoming --source-class instrument_export
# Or register read-only references to Data_manager-managed files:
da-import-managed --project-root ./research_project --handoff ./analysis_handoff.json --storage-root /path/to/managed-storage
da-inventory --root ./research_project/data/original_received --output ./research_project/metadata/inventory.jsonl
da-tabular --input ./research_project/data/original_received/example.csv --output-dir ./research_project/data/derived/example
da-evidence --dataset-json ./research_project/data/derived/example/dataset.json --question "Compare conditions" --output ./research_project/results/evidence.json
# Or package battery cycle summaries without embedding the full cycle table:
da-evidence --battery-json ./research_project/results/battery_metrics/battery_metrics.json --question "Summarize capacity retention and efficiency" --output ./research_project/results/battery_evidence.json
# Or package grouped statistics, preserving the declared replicate semantics:
da-evidence --statistics-json ./research_project/results/statistics/statistics_summary.json --question "Compare condition groups" --output ./research_project/results/statistics_evidence.json
da-battery-metrics --input ./research_project/data/derived/cycling/table.csv --output-dir ./research_project/results/battery_metrics --cycle-column Cycle --mode-column Mode --capacity-column Capacity --capacity-unit mAh --charge-labels "Charge,CC Charge" --discharge-labels "Discharge,CC Discharge"
da-describe --input ./research_project/data/derived/measurements/table.csv --output-dir ./research_project/results/statistics --value-columns "capacity,conductivity" --group-columns "condition,temperature"
da-xrd parse --input ./research_project/data/original_received/sample.xrdml --output-dir ./research_project/data/derived/xrd
da-xrd peaks --input ./research_project/data/derived/xrd/scan_001.csv --output-dir ./research_project/results/xrd_peaks --min-prominence 10 --x-axis-kind two_theta --wavelength-angstrom 1.5406
da-xas parse --input ./research_project/data/original_received/Fe_K.xdi --output-dir ./research_project/data/derived/xas
da-xas normalize --input ./research_project/data/derived/xas/spectrum.csv --output-dir ./research_project/results/xanes --pre-edge-range 7080,7110 --post-edge-range 7200,7250 --edge-search-range 7140,7180
da-evidence --xrd-json ./research_project/results/xrd_peaks/xrd_peak_report.json --xanes-json ./research_project/results/xanes/xanes_normalization.json --question "Compare diffraction and XANES changes" --output ./research_project/results/spectroscopy_evidence.json
pytest
```

Equivalent module entry points are available with python -m data_analysis.register, data_analysis.inventory and data_analysis.tabular.

For managed Artifacts, use `data_analysis.artifact_store.resolve_artifact_path(project_root, artifact_id)` to resolve and re-hash a source before passing the returned path to an existing Reader. Stream-oriented consumers can use `open_artifact(project_root, artifact_id)`. Managed files are not copied into Data_analysis storage.

## Project workspace layout

Keep research data outside this reusable framework repository.

```text
research_project/
  data/
    original_received/     # immutable supplied bytes
    derived/               # parser and analysis outputs
  registry/
    artifacts/             # one immutable metadata record per received artifact
    events/                # append-only intake events
    datasets/
    decisions/
    analyses/
  results/
    tables/
    figures/
    reports/
  metadata/
    inventory.jsonl
    cache/
```

## Status boundary

The initial foundation includes the Skill, architecture and policy documentation, broad format/reader/operation registries, JSON Schemas for artifacts/datasets/observations/analysis runs/decisions, deterministic inventory, immutable intake registration, a streaming generic delimited-table adapter, a shell-free optional OpenReadout wrapper, a content-addressed cache, a compact evidence-package generator (including bounded battery-cycle and grouped-statistics summaries) and deterministic battery cycling, grouped descriptive-statistics, XRD, XANES and EIS adapters, plus explicit manifest-based cross-modal evidence linking. Specialist formats are mostly candidates or planned routes and require representative fixture validation before they can be called supported. No actual researcher dataset has been bundled or tested in this framework repository.

## License

No license has been selected. Until one is added, default copyright rules apply.



## Condition-aware scientific analysis

Install the optional generic analysis engine:

\`\`\`bash
python -m pip install -e ".[science-analysis]"
\`\`\`

Run it on any normalized delimited table, independent of the Reader that produced the table:

\`\`\`bash
da-science analyze --input PROJECT/data/derived/normalized.csv --study-design PROJECT/metadata/study_design.json --analysis-plan PROJECT/metadata/analysis_plan.json --output-dir PROJECT/results/analysis
\`\`\`

The Study Design assigns each column a researcher-confirmed role (outcome, factor/exposure, covariate, block, time/axis, sample identity, experimental unit, assignment unit, replicate, pairing or cluster). The Analysis Plan records the research question, response variables, factors, covariates, planned comparisons, model predictors, reference levels, interactions and optional causal estimand. Both records require explicit confirmation. AI suggestions marked proposed or unconfirmed are rejected by the execution layer.

The initial release generates categorical condition distributions, continuous-factor scatter plots, a descriptive cell-mean plot for the first two declared factors when both are categorical, and sample-aware time-series analyses. A confirmed `sample_id` links repeated observations; an optional `sample_name` is a display label only. Explicit time units are normalized to seconds with original values and conversion provenance retained; a confirmed variable-role unit is used only as the default for unitless values. Outputs include per-sample observation/summary/interval tables, individual trajectories, single-factor condition trajectories, and combined condition-bundle trajectories when multiple categorical factors remain stable within samples; all condition curves weight sample-time means rather than raw observation row counts. Unitless numeric time axes can be ordered but do not yield physical-time rates. Descriptive endpoint changes and fitted slopes are not automatically chemical reaction rates or kinetic constants. The engine does not expose general faceting or continuous-factor interaction plots. It exports plot data, source row locators, figure hashes, exploratory reports and an Analysis Run. It can perform two-group and multi-group Welch comparisons (with Holm-adjusted pairwise contrasts), paired t-tests, and pre-specified OLS models with categorical/continuous predictors and interaction terms. Causal estimates are restricted to explicit randomized two-arm, blocked ANCOVA, paired and covariate-adjusted binary observational contrasts when their recorded assumptions and design gates pass. Unsupported or insufficient designs stop with a status rather than silently treating observations as independent replicates.

Publication figure formatting is not reimplemented. Configure the existing Figure Annotation Skill through the adapter described in docs/condition_aware_analysis.md. A generated PNG is not considered publication-ready until the Skill is invoked and returns qc_status PASS for every generated figure.

See:
- docs/condition_aware_analysis.md
- schemas/study_design.schema.json
- schemas/analysis_plan.schema.json
- schemas/analysis_result.schema.json
- schemas/scientific_statistics_report.schema.json


## EIS analysis

Install the optional fitting dependencies only when equivalent-circuit fitting is needed:

```bash
python -m pip install -e ".[eis]"
```

Parse a Gamry DTA or generic EIS export, calculate screening metrics and explicitly fit a selected Randles model:

```bash
da-eis parse --input sample.DTA --output-dir ./research_project/data/derived/eis
da-eis metrics --input ./research_project/data/derived/eis/eis_spectrum.csv --output-dir ./research_project/results/eis_metrics\nda-eis plot --input ./research_project/data/derived/eis/eis_spectrum.csv --output-dir ./research_project/results/eis_plots
da-eis fit --input ./research_project/data/derived/eis/eis_spectrum.csv --output-dir ./research_project/results/eis_fit --circuit randles_rc --initial-guess-json ./research_project/metadata/randles_initial_guess.json
```

For generic data without recognizable headers, provide explicit column indices and the imaginary-component sign convention. Fit topology and initial values are always supplied by the researcher. See docs/eis_analysis.md.


## Cross-modal evidence linking

Cross-modal linking uses an author-supplied manifest. Each record must provide a report path, modality, sample ID and condition ID. A replicate ID is optional but, when supplied, is matched strictly. Missing replicate IDs are never treated as matched independent replicates.

Example manifest:

```json
{
  "schema_version": "1.0.0",
  "study_id": "zinc-cell-study",
  "records": [
    {
      "record_id": "sample1-xrd",
      "modality": "xrd",
      "report_path": "reports/sample1_xrd_peak_report.json",
      "sample_id": "S1",
      "condition_id": "cycled",
      "replicate_id": "R1"
    },
    {
      "record_id": "sample1-xanes",
      "modality": "xanes",
      "report_path": "reports/sample1_xanes_normalization.json",
      "sample_id": "S1",
      "condition_id": "cycled",
      "replicate_id": "R1"
    }
  ]
}
```

Run the deterministic linker, then optionally pass its compact result into the general evidence package:

```bash
da-crossmodal --manifest ./research_project/metadata/study_manifest.json --output ./research_project/results/cross_modal_evidence.json
da-evidence --cross-modal-json ./research_project/results/cross_modal_evidence.json --question "Compare cross-modal evidence across conditions" --output ./research_project/results/cross_modal_package.json
```

The linker does not infer identities from filenames, does not correlate unmatched replicates and does not make causal claims. See docs/cross_modal_analysis.md.

## Scientific figure production (v1)

Install the optional plotting engine and its raster-export dependency:

    python -m pip install -e ".[plotting]"

EIS plots use deterministic domain presets and fixed-size output canvases. Width is content-aware: compact one-panel plots use one-third width (5.5 cm), routine plots use half width (8.5 cm), and dense multi-series/multi-panel plots use full width (17.6 cm). The Plot Plan and Manifest record the selected width and reason; data-point count alone never enlarges a plot. Dimensionless axes keep their dimensionless unit in metadata but display the quantity without a fake `(-)` suffix. The default draft writes a 300-DPI RGB TIFF and an SVG, together with the full on-disk Manifest and Preflight JSON:

    da-eis plot --input ./research_project/data/derived/eis/eis_spectrum.csv --output-dir ./research_project/results/figures/eis_draft --analysis-run-id RUN-001 --analysis-run-dir ./research_project/registry/analyses/RUN-001

For publication handoff, request the 600-DPI TIFF + SVG pair:

    da-eis plot --input ./research_project/data/derived/eis/eis_spectrum.csv --output-dir ./research_project/results/figures/eis_publication --analysis-run-id RUN-001 --analysis-run-dir ./research_project/registry/analyses/RUN-001 --export-mode publication

Each figure writes exactly one TIFF and one SVG, plus a complete figure Manifest and an individual Preflight report. Recheck a saved Manifest and all asset hashes with:

    da-figure preflight --manifest ./research_project/results/figures/eis_publication/nyquist_manifest.json

Pass --strict to promote warnings to a non-zero exit status. Full reports remain on disk; CLI responses include only status, paths, and non-PASS findings. See the two figure standards documents for physical dimensions, typography, legend modes, colour persistence and scientific-integrity rules.

## Neware NDAX/NDC and vendor readers

Neware NDAX/NDC ingestion is available through the pinned OpenReadout Python adapter. Install with `python -m pip install -e ".[neware,dev]"`, then run `da-neware-ndax --input <bundle.ndax-or-folder> --output-dir <derived-output>`. The adapter validates NDC version and companion-file consistency, retains source hashes and reader warnings, and does not treat parse success as QC acceptance. See [Neware support](docs/neware_analysis.md) and [OpenReadout routes](docs/openreadout.md).

For one-dimensional XRD, the optional OpenReadout Python binding is used by the XRD adapter. The separate shell-free OpenReadout CLI wrapper remains a distinct inspection route; do not assume one executable installation is required for the other. See [the combined reader contract](docs/openreadout.md).

The default academic figure profile and machine-readable standards are in `configs/figure_styles/default_v1.json`, `docs/universal_academic_figure_standard.md`, and `docs/data_analysis_figure_style.md`. Each delivered figure must retain its manifest and preflight report.



## CP2K projected density of states (PDOS)

The native `cp2k-pdos-native` reader supports CP2K state-resolved `.pdos` weights and CP2K 2026.2+ broadened curve files. Register raw CP2K sources, then use `da-dft pdos-plot --project-root <project> --artifact-id <ART-ID> --projection d` to create a provenance-linked PNG/SVG figure and normalized dataset. Install `python -m pip install -e ".[dev,plotting]"`. See [CP2K PDOS reader and plotting guide](docs/CP2K_PDOS.md) for units, energy references, spin/site scope, validation boundaries and CLI options.


## Pipeline 001 Job-scoped analysis API

A versioned Job-scoped handoff is available as
`data_analysis.pipeline_api.run_job_analysis(request, project_root=...)`
under `pipeline-job-analysis` v1.0.0. It verifies the canonical complete Job Artifact Manifest against registered Artifact IDs, then passes only selected inputs to the existing MD/DFT reader and operation surface. It persists an AnalysisRun, derived Artifact records and a compact Evidence Package. A scheduler Job ID is never used in place of the Job Record ID; the Project Manifest SHA and Job Artifact Manifest SHA are recorded separately.

Request/response contracts: `schemas/pipeline_job_analysis_request.schema.json` and
`schemas/pipeline_job_analysis_response.schema.json`. MD RDF/MSD remain supported through the existing CP2K metadata path. The Job API blocks explicit non-XMOL CP2K trajectory formats presented as XYZ unless a verified same-Job conversion Artifact and parent SHA lineage are present. A missing CP2K trajectory FORMAT is explicitly recorded as XMOL/defaulted.

This is an implementation candidate pending the exact-head GitHub Actions run and upstream Pipeline caller integration. It does not submit jobs or assert scientific QC: AnalysisRun QC remains `not_assessed`.

### CP2K SCF convergence (diagnostic)

The registered `dft.scf.convergence.plot` operation reads a registered CP2K output Artifact and produces source-line-linked SCF records and diagnostic PNG plots. The standalone command is `python -m data_analysis.dft_cli plot-scf --project-root PROJECT --artifact-id ARTIFACT_ID`. It does not run CP2K or establish scientific QC; Analysis Run quality remains `not_assessed`.

### CP2K Cube volumetric fields

The `dft.cube.read` operation delegates numeric parsing to ASE, stores the 3D field as a file-backed NPY derived Artifact, and stores geometry/field provenance in a separate JSON Artifact. `dft.cube.slice.plot` validates the stored byte identity before memory-mapped slice extraction. Field role and units remain `unknown` unless supplied explicitly; a successful parse or figure preflight does not assess scientific quality.
