# Data Analysis Skill for Scientific Research

A script-first scientific data ingestion, structuring, quality-control and analysis framework.

The project is designed for researcher-supplied experimental, computational and machine-learning data. It is independent of manuscript generation: it prepares trustworthy, traceable data and analysis outputs that can later be consumed by a scientist or by scientific-paper-agent.


## Excel scientific measurement ingestion

Install the existing optional Excel dependency group:

```bash
python -m pip install -e ".[tabular]"
```

Register a workbook, then inspect it without assuming its scientific meaning:

```bash
da-register --project-root PROJECT --input /path/to/measurements.xlsx --source-class instrument_export
da-excel inspect --input /path/to/measurements.xlsx --output-dir PROJECT/data/derived/excel-inspection
```

Review `workbook_inspection.json` and copy `mapping_template.json` to `mapping_config.json`. Explicitly select the sheet/range, header rows and data start row, and map each used column to a researcher-confirmed normalized name, role, data type and original unit. Set `mapping_status` to `confirmed` only after review. Then parse the registered Artifact:

```bash
da-excel parse --project-root PROJECT --artifact-id ART-... --mapping mapping_config.json --output-dir PROJECT/data/derived/excel-parse
da-excel analyze --parse-dir PROJECT/data/derived/excel-parse --region-id R001 --output-dir PROJECT/data/derived/excel-analysis
da-evidence --dataset-json PROJECT/data/derived/excel-parse/regions/R001/dataset.json --statistics-json PROJECT/data/derived/excel-analysis/statistics_summary.json --output PROJECT/data/derived/excel-evidence.json
```

The reader supports XLSX and XLSM as non-macro-reading OOXML workbooks. It does not execute formulas, VBA or external links, and it does not recalculate formulas or convert units. Formula text and cached values remain separate. Header, region and unit candidates require researcher confirmation. Missing/invalid values and QC observations are retained, not deleted. Numeric analysis delegates to the existing replicate-aware descriptive statistics implementation; independent replicate n is only produced after explicit independent-replicate declaration. See `docs/SCIENTIFIC_ANALYSIS_CAPABILITY_REPORT.md` for current assurance and limitations.


## Core principles

1. **Scripts before LLMs.** Inventory, hashing, parsing, conversion, numerical calculations, statistics, signal processing, fitting and plotting are deterministic operations whenever a reliable programmatic route exists.
2. **LLM for scientific reasoning.** Models receive compact, source-linked evidence packages and help compare results, identify patterns, formulate interpretations and explain uncertainty. They do not replace numerical computation.
3. **Preserve originals.** Source files are immutable. Every parse, conversion, cleaning operation and analysis writes a separate derived artifact with provenance.
4. **Conservative parsing.** Extensions are hints, not proof. Ambiguous formats stop for clarification or a neutral export rather than guessed binary decoding.
5. **Traceable conclusions.** Results link to input artifacts, selected observations, methods, parameters, software versions and generated outputs.
6. **Upgradeable by design.** Formats, readers, analysis operations and schemas are registered independently. Optional dependencies are loaded only when needed.
7. **No silent scientific decisions.** Parse status, quality, analysis eligibility and scientific use are independent states.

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
