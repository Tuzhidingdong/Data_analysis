---
name: scientific-data-analysis
description: Script-first intake, parsing, standardization, quality control and analysis of researcher-supplied experimental, computational and machine-learning data, with LLM-based scientific synthesis only after deterministic extraction.
---

# Scientific Data Analysis

Use this Skill when a researcher asks to organize, parse, inspect, clean, compare, analyse, visualize or summarize experimental results, computational outputs, simulation trajectories or machine-learning results.

This Skill is a data engineering and scientific analysis system. It is not a manuscript-writing agent and it must not autonomously perform research that the user has not performed.

## 1. Default operating model

**Scripts parse. Scripts calculate. LLMs reason over compact evidence.**

Before using an LLM, ask whether the work can be performed by a deterministic script or an existing reader. If yes, use the script. LLM use is justified mainly for semantic mapping that cannot be safely inferred by code, cross-result scientific interpretation, explanation of contradictions, and planning an analysis that requires scientific judgment.

Do not send full files, large arrays, full spectra, trajectories, microscopy pixels or repetitive calculation logs to an LLM. Send concise metadata, calculated summaries, selected source-linked ranges and explicit warnings.

## 2. Scope and supported data families

Consult registries/formats.json before routing. The intended coverage includes:

- General tables and records: CSV, TSV, delimited text, Excel, JSON, JSONL, XML, YAML, HDF5/NeXus, NetCDF and database exports.
- Diffraction and scattering: powder XRD, single-crystal/reciprocal-space data, instrument exports, diffraction images and total-scattering/PDF data.
- Spectroscopy: FTIR/IR, Raman, UV-Vis/fluorescence, XPS, XANES/EXAFS/XAFS, NMR, EPR, mass spectrometry and related JCAMP/VAMAS formats.
- Electrochemistry and batteries: CV, LSV, GCD, EIS, chronoamperometry/chronopotentiometry, cycling, rate capability, coulombic efficiency and capacity-retention tables.
- Thermal analysis: TGA, DTG, DSC, STA and coupled gas-analysis exports.
- Microscopy and imaging: optical, SEM, TEM, STEM, AFM, EDS/EDX, EBSD, tomography, hyperspectral maps and calibrated image-derived measurements.
- Computational chemistry and materials: CP2K, VASP, Quantum ESPRESSO, ORCA, Gaussian, xTB, ASE/pymatgen structures, DFT outputs, charge/spin/density grids and calculated spectra.
- Molecular simulation: LAMMPS, GROMACS, CP2K AIMD, XYZ, PDB, CIF, POSCAR/CONTCAR, DCD, XTC, TRR, NetCDF and H5MD trajectories.
- Machine learning: training/evaluation logs, metrics, predictions, model metadata, checkpoints and structured outputs from MACE, DeepMD and other user-run workflows.
- Documents and archives: method files, instrument reports, PDFs and supplementary tables when specifically requested. Page rendering/OCR is optional and task-scoped, never a mandatory step for every analysis.

A registry entry may be planned or candidate only. Do not claim an adapter is implemented, installed, complete or validated unless the registry and test evidence support that status.

## 3. Intake and preservation

1. Confirm the active project root and task scope. Do not scan unrelated directories.
2. Inventory recursively and compute SHA-256 in bounded memory. Do not follow symlinks by default.
3. Preserve all supplied files in original_received. Keep the original relative path, filename, size, receipt context, hash, file family and sidecar relationships.
4. Use source class separately from custody class. A previously processed author file is still original_as_received by this Skill.
5. Record exact duplicates by hash, but retain every source location and record. Same filename or similar numeric values are not proof of duplication.
6. Never modify source files. Write parser outputs and every later transformation into derived.
7. Do not infer sample, batch, experimental condition or independent replicate from a path or filename without confirmation.

Required independent states:
- parse_status: not_attempted, parsed, partial, failed, unsupported, ambiguous.
- quality_status: not_assessed, acceptable, acceptable_with_caveat, suspect, failed_qc, unreadable.
- analysis_eligibility: not_assessed, eligible, eligible_with_caveat, ineligible, pending_author_decision.
- use_status: undecided, candidate, used, not_used, pending_author_decision.

## 4. Format detection and reader routing

1. Check content signatures before extension hints. Read only a bounded header for initial identification.
2. Compare candidates with registries/formats.json. Ambiguous extensions such as RAW, SPC, DAT, PRJ and numeric suffixes must not be treated as proof.
3. Check registries/readers.json for reader status, supported capability, optional dependency and validation state.
4. Prefer standard library or already-installed specialist tools. Batch compatible files through one process where supported.
5. Never install Origin. Origin project readers remain optional; request a vendor-neutral export if no validated route is available.
6. Use a vendor-neutral CSV/TSV/JCAMP/XDI/MZML/OME-TIFF or other appropriate export when proprietary decoding is unavailable.
7. Preserve the reader's return code, warnings, detected variant, assurance level, undecoded fields, calibration state and metadata gaps.
8. Do not reverse-engineer a proprietary binary format from an extension or a few bytes. Parser development needs known-good reference files and a comparison export.
9. Route files with sidecars as a family when the format requires it. Never split or discard companion metadata silently.

Use machine-readable stop statuses: UNSUPPORTED_FORMAT, AMBIGUOUS_FORMAT, CORRUPT_INPUT, INSUFFICIENT_METADATA and AUTHOR_DECISION_REQUIRED.

## 5. Standardized data model

Maintain separate but linked records for:

- Artifact: one received or generated file, its custody, hash, format, path and provenance.
- Dataset: one logical collection of measurements; it can span many files.
- Sample: a physical or computational sample, with explicit aliases.
- Experiment/run: a measurement or calculation execution.
- Condition: controlled variables and their values/units.
- Observation: an individual measurement, spectrum, image-derived value, calculated property or trajectory frame/series point.
- Analysis run: an operation applied to specific input artifacts/datasets with parameters and outputs.
- Decision: human-approved quality, eligibility, grouping, exclusion or use decisions.

Do not flatten all entities into one giant table if that destroys sample, run, replicate, axis or provenance relationships. Use stable IDs and explicit links. Preserve original labels alongside normalized labels. Keep observations, analysis runs and decisions as separate records. The observation schema carries exact source locators; the decision schema records author or pre-approved-rule authority and is append-only.

For spectra and trajectories, store arrays in files suitable for numerical access, with metadata and source locators in JSON/JSONL. Do not serialize huge arrays into chat messages or oversized JSON records.

### Tabular import safeguards

- Preserve source cell strings and original units in the parsed table.
- Do not infer decimal-comma convention solely from a delimiter. Report the pattern as a candidate and require explicit confirmation before converting it for numeric calculations.
- Detect header presence conservatively and report uncertainty. Do not invent column labels as if they came from the source.
- Record all irregular row widths and do not silently shift columns or discard overflow cells.

## 6. Deterministic data analysis

For grouped descriptive statistics, use da-describe (src/data_analysis/statistics.py) with explicit numeric value columns and grouping columns. Observation-level counts are never labelled as independent experimental n. Replicate means are computed as an independent sample only when the user explicitly declares the replicate mapping independent. See docs/statistics.md.

For normalized battery step/segment tables, use da-battery-metrics (src/data_analysis/battery.py) with an explicit cycle/mode/capacity mapping and explicit charge/discharge labels. The first implementation uses the last source-order capacity in each segment; summing multiple segments requires segments_additive=true. It does not integrate current-time traces. See docs/battery_analysis.md.

For 1D XRD, use da-xrd parse for XRDML/XY and the optional OpenReadout route for supported Bruker/Rigaku binaries. Then use da-xrd peaks for conservative local-maxima screening. Do not imply phase identity or Rietveld refinement. d-spacing requires an explicit two_theta axis declaration and wavelength. See docs/xrd_analysis.md.

For XAS, use da-xas parse for XDI and da-xas normalize with explicit pre-edge/post-edge fitting windows and an explicit edge reference or derivative search window. Windows and edge reference are specified in eV; declare --energy-unit keV when importing keV. Preserve raw spectra and normalization settings. No automatic Athena project or EXAFS fitting is implied. See docs/xas_analysis.md.

For EIS tables, use da-eis parse to standardize frequency, real impedance and signed imaginary impedance into a canonical spectrum. Gamry DTA text tables are supported when their EIS object header and columns are recognized. Keep source order and duplicate frequencies. Unit and -Im(Z)/Im(Z) conventions must be explicit or stated by the header. Use da-eis metrics for measured Nyquist/Bode screening endpoints and the most-negative-imaginary frequency. Equivalent-circuit fitting is optional and requires the user to choose randles_rc or randles_cpe and supply initial guesses; never select a circuit automatically. Kramers-Kronig validation and proprietary binary import are not implemented. See docs/eis_analysis.md.

Use scripts and validated numerical libraries for:
- Schema, dimensions, range and missingness checks.
- Unit parsing and conversion, while preserving the supplied unit and conversion provenance.
- Replicate grouping only when independence and sample identity are known.
- Descriptive statistics, confidence intervals, tests, regression and uncertainty propagation.
- Baseline correction, smoothing, denoising, peak detection/deconvolution and integration.
- XRD peak/profile calculations, spectral comparisons, electrochemical calculations and battery metrics.
- Molecular geometry, trajectory observables, RDF/MSD, energy/force summaries and model metric aggregation.
- Image calibration and measurement, only when scale and acquisition metadata are available.
- Plotting and table export with exact input IDs and analysis parameters.

Do not automatically apply baseline correction, smoothing, normalization, outlier removal, filtering, peak fitting or unit conversion merely because a method is common. Record each operation as a named analysis step. Keep pre- and post-operation data separately.

Every numerical method must disclose assumptions, selected ranges, units, missing-data treatment, replicate definition and software version where applicable. The generic tabular reader accepts --source-artifact-id to preserve registry linkage in its dataset summary.


### Project initialization

For a new research project, create a local-first workspace with `da-init-project --project-root <path> --name <project-name>`. The command refuses to overwrite a non-empty directory. It creates immutable-source and derived-data folders, registry areas, a sample inventory CSV, project metadata, a starter parse → descriptive-statistics → evidence batch template and a project README. The starter batch contains placeholders: the researcher must enter real sample IDs, source paths, value columns and grouping columns before execution. Never auto-populate sample identity or scientific mappings from filenames.

### Batch processing across samples

When the same explicit parsing/analysis sequence applies to multiple samples, prefer the shared batch runner over hand-writing one task graph per sample. Use `da-run-batch` with a researcher-authored JSON batch manifest: one shared `workflow` template plus a `samples` list containing unique `sample_id` values and per-sample scalar `variables`. The template may use `${sample_id}` and `${sample.variable_name}` placeholders in string values. Each sample gets an isolated workflow run, state, attempt history and derived-output directory. A failed sample must not stop the remaining samples. A batch is successful only when every sample succeeds; partial/failed samples must be listed explicitly. Resume with the same batch definition and `--resume`; the underlying workflow runner reuses only tasks whose declared input and output hashes still match. Never infer sample IDs, conditions, replicate identity or input paths from filenames without explicit researcher confirmation. Batch v1 is sequential and uses one shared workflow template; samples requiring materially different operations should be split into separate batches until the workflow format is extended.

## 7. LLM scientific synthesis

For cross-modal comparison, use da-crossmodal only when the researcher provides a study manifest that explicitly maps each report to sample_id, condition_id and (where available) replicate_id. The linker associates compact XRD, XANES, EIS, battery and descriptive-statistics reports; it does not infer identity from filenames or numerical similarity. Missing replicate IDs remain unaligned. Feed the resulting cross_modal_evidence.json into da-evidence with --cross-modal-json. Interpret associations as evidence organization, not causality or statistical correlation. See docs/cross_modal_analysis.md.

Only after deterministic extraction/analysis, use da-evidence (src/data_analysis/evidence.py), validated against schemas/evidence_package.schema.json, to package dataset, battery, grouped-statistics, XRD peak, XANES edge EIS and explicit cross-modal evidence summaries into a compact evidence JSON. It reads parser/analysis summary files, not raw numerical arrays; battery-cycle evidence is sampled and summarized with a bounded number of cycle points and statistic groups. Then build or enrich the evidence package with:
- Task question and scientific context supplied by the user.
- Dataset, sample, condition and replicate definitions.
- Key statistics and comparison tables.
- Selected values/ranges with source artifact IDs and source locators.
- Analysis methods, parameters, units and software versions.
- QC warnings, missing metadata, excluded items and unresolved decisions.
- Links to generated tables/figures and provenance records.

Ask the model to distinguish:
1. Direct observation.
2. Script-derived numerical result.
3. Interpretation supported by those results.
4. Alternative explanations or uncertainty.
5. Hypothesis or proposed next analysis.

Never ask an LLM to recreate numerical calculations from a large pasted array when code can calculate them. The LLM must not invent a measurement, instrument setting, sample identity, unit, statistical significance or mechanism.

## 8. Cache and incremental updates

Use a content-addressed cache key composed of source SHA-256, reader/adapter ID and version, parser configuration and schema version. A cache hit is valid only when every output still exists and its hash matches. Re-run only changed or invalidated inputs. A cache hit does not validate the science.

## 9. Deliverables

A completed task should report:
- Scope and files processed.
- Parse coverage: complete, partial, unsupported and ambiguous.
- Dataset/sample/condition/replicate mapping, including unresolved links.
- QC observations and author decisions still required.
- Analysis methods and key numeric results.
- Derived files and provenance references.
- Scientific interpretation with uncertainty, when requested.
- What was not processed and why.

Do not force a manuscript draft or full project report when the user asked for one table, one dataset or one analysis.

## 10. Optional deep inspection

PDF page rendering, OCR, visual microscopy review, manual parser debugging and specialist GUI-assisted inspection are optional tools. Schedule them only when the requested question cannot be answered reliably from structured extraction or when a validation warning requires visual confirmation. They are not universal intake gates.


## Runnable batch demonstration

For a known-good starting point, use the copyable synthetic project at
`examples/synthetic_demo_project/`. Copy it to a writable directory before
execution, then run:

```bash
python -c "import shutil; shutil.copytree('examples/synthetic_demo_project', 'synthetic_demo_project')"
da-run-batch --project-root ./synthetic_demo_project --batch-json ./synthetic_demo_project/workflows/demo_batch.json --run-id demo-001
```

The fixture contains three synthetic samples and a shared parse → grouped
statistics → evidence-package workflow. One missing capacity value is
intentional: the batch is expected to complete while flagging `DEMO-02` for
review. Treat this as a software-path demonstration, not scientific data or
evidence of measurement validity.


## Generate sample batches from explicit metadata

When the user has populated `metadata/sample_manifest.csv`, prefer
`da-build-batch` over manually copying sample objects. Supply the
researcher-authored workflow JSON and a deliberate batch ID. Use `--set
KEY=VALUE` only for shared defaults; manifest values for the same variable
take precedence. Custom manifest columns become variables under their exact
column names.

Never infer sample IDs, condition IDs, replicate IDs or file-to-sample
relationships from filenames, folder proximity or file order. The builder
validates required placeholders, task DAGs and project-relative file paths,
but it does not select scientific columns, units, fitting parameters or
replicate semantics. Ask the researcher or leave those fields explicitly
unfilled rather than guessing.


## Review-only sample-file mapping

For an intake directory with many source files, use
`da-suggest-sample-mappings` to create a hashed inventory and candidate
report against the researcher-maintained sample manifest. The tool can use
only explicit `sample_id` and optional `sample_name` text to rank filename
and path-token matches. It does not read filenames as authoritative sample
identity and does not change the manifest.

A candidate enters a new manifest only after a researcher reviews
`metadata/mapping_review.csv` and sets `selected=true` and
`confirmed=true` on the chosen candidate row, then invokes
`da-apply-sample-mappings --confirmations-csv`. The applier verifies that
the selected path was listed for that sample, still exists inside the
project, and is not replacing the source manifest. Use the resulting
confirmed manifest with `da-build-batch`. The edited JSON report path
remains supported as an alternative. For multimodal data, keep explicit
per-modality columns (e.g. `xrd_file`, `xas_file`, `eis_file`) and review
each mapping separately.

Do not infer relationships from folder proximity, file order, date, matching
sample-name fragments alone, or instrument conventions. Uncertain candidates
remain unassigned for researcher review.


The applier writes a `*.mapping_audit.json` sidecar with source, report and
output hashes plus applied sample/path pairs. If the inventory was generated
with `--no-hash`, treat candidate bytes as unverified and consider regenerating
a hashed inventory before applying mappings where file integrity matters.


## Batch review and handoff

After a batch execution, use `da-review-batch` to produce both a Markdown
review and a flat CSV for researcher triage. Report attention samples,
registered findings, warnings, task failures and state-file paths. Preserve
the source batch summary hash in the review record. Do not convert a clean
operational summary into a claim of scientific validity; the researcher
decides calibration, data eligibility, replicate interpretation and use in
the manuscript.

The review command checks that recorded task outputs still exist. Rehashing
all outputs is optional via `--verify-output-hashes`, especially when the
project contains very large files. Missing outputs, unsafe paths, missing
workflow state or verified hash mismatches must be reported as integrity
issues, not silently ignored.


The applier's audit sidecar records the hash of the edited review CSV when
CSV confirmations are used. Do not replace a missing or stale audit record
with an inferred one.
