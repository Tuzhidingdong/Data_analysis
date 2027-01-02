---
name: scientific-data-analysis
description: Script-first intake, parsing, standardization, quality control and analysis of researcher-supplied experimental, computational and machine-learning data, with LLM-based scientific synthesis only after deterministic extraction; also supports an optional read-only mode for direct analysis of a user-specified Data_manager formal archive directory without handoff or import.
---

# Scientific Data Analysis

Use this Skill when a researcher asks to organize, parse, inspect, clean, compare, analyse, visualize or summarize experimental results, computational outputs, simulation trajectories or machine-learning results.

This Skill is a data engineering and scientific analysis system. It is not a manuscript-writing agent and it must not autonomously perform research that the user has not performed.

## 1. Default operating model

**Scripts parse. Scripts calculate. LLMs reason over compact evidence.**

Before using an LLM, ask whether the work can be performed by a deterministic script or an existing reader. If yes, use the script. LLM use is justified mainly for semantic mapping that cannot be safely inferred by code, cross-result scientific interpretation, explanation of contradictions, and planning an analysis that requires scientific judgment.

Do not send full files, large arrays, full spectra, trajectories, microscopy pixels or repetitive calculation logs to an LLM. Send concise metadata, calculated summaries, selected source-linked ranges and explicit warnings.

In addition to the default author-supplied file-import workflow (sections 3–10), this Skill supports an optional **read-only external archive-directory mode** (section 3A) for analyzing files directly inside a user-specified Data_manager formal archive folder. Section 3A adds an input mode; it does not change the default workflow.

## 2. Scope and supported data families

Consult registries/formats.json before routing. The intended coverage includes:

- General tables and records: CSV, TSV, delimited text, Excel, JSON, JSONL, XML, YAML, HDF5/NeXus, NetCDF and database exports.
- Diffraction and scattering: powder XRD, single-crystal/reciprocal-space data, instrument exports, diffraction images and total-scattering/PDF data.
- Spectroscopy: FTIR/IR, Raman, UV-Vis/fluorescence, XPS, XANES/EXAFS/XAFS, NMR, EPR, mass spectrometry and related JCAMP/VAMAS formats.
- Electrochemistry and batteries: CV, LSV, GCD, EIS, chronoamperometry/chronopotentiometry, cycling, rate capability, coulombic efficiency and capacity-retention tables. Neware .ndax archives (including internal .ndc members) route through pinned OpenReadout; isolated .ndc members are not assumed complete.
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
3. Preserve directly supplied files in original_received. Keep the original relative path, filename, size, receipt context, hash, file family and sidecar relationships. For an explicit Data_manager Handoff v1.0.0, register managed files as read-only external references rather than copying them; verify size and SHA-256 at import and again through the Artifact reader.
4. Use source class separately from custody class. A previously processed author file is still original_as_received by this Skill.
5. Record exact duplicates by hash, but retain every source location and record. Same filename or similar numeric values are not proof of duplication.
6. Never modify source files. Write parser outputs and every later transformation into derived.
7. Do not infer sample, batch, experimental condition or independent replicate from a path or filename without confirmation.

Required independent states:
- parse_status: not_attempted, parsed, partial, failed, unsupported, ambiguous.
- quality_status: not_assessed, acceptable, acceptable_with_caveat, suspect, failed_qc, unreadable.
- analysis_eligibility: not_assessed, eligible, eligible_with_caveat, ineligible, pending_author_decision.
- use_status: undecided, candidate, used, not_used, pending_author_decision.

## 3A. Optional read-only analysis of a Data_manager formal archive directory

This section defines an additional **read-only external-directory mode**. It applies only when the user explicitly names a Data_manager formal archive directory to analyze. It does not change the default file-import workflow in sections 3–10: author-supplied files still follow sections 3–10 unchanged.

### 3A.1 Activation, scope and no preconditions

1. Activate this mode only when the user points to a specific formal archive directory (for example `<cloud-root>/<project>/<submitter>_<submission-date>/` or an `_rNN` revision folder) and asks for analysis of its contents.
2. Perform a recursive inventory and format identification **inside that specified folder only**. Reuse section 4 for content-signature detection and registries/readers routing, and section 6 for all analysis.
3. Do not require, generate or read `analysis_handoff.json`. Do not run `dm handoff`. Do not require `da-register` or any prior import into Data_analysis. A user-named archive folder is a valid and sufficient input on its own.
4. Do not recursively scan the whole Cloud Root. Do not read `_待处理`, the management index directory `_管理索引` (SQLite database, manifests or reports), or temporary upload caches. Data_manager's SQLite queries and `dm handoff` may be used later as optional tools for searching by sample, date or experiment type, but they are never a precondition for direct archive analysis.
5. Leave selection of the actual archive data to the user; this mode does not pick an archive on its own.

### 3A.2 Formal archive versus staging buffer

- **Formal archive (allowed input):** the committed submission folder under a project, conventionally `<cloud-root>/<project>/<submitter>_<submission-date>/` (and `<...>_rNN` for an approved revision). It contains the archived V6 workbook and the registered raw data files.
- **`_已归档` staging buffer (excluded):** `<cloud-root>/<project>/_待处理/<student>/_已归档/<submission-id>/` is a short-lived, seven-day upload buffer, not a formal archive. Never treat it as an analysis target unless the user explicitly names it and acknowledges that it is a buffer.
- The pending folder `<cloud-root>/<project>/_待处理/<student>/` and the management index `<cloud-root>/_管理索引/` are out of scope.
- If the user-supplied path cannot be identified as a formal archive folder, report the ambiguity and ask the user to confirm. Do not silently analyze a buffer, pending folder or index directory.

### 3A.3 Read-only protection

1. Archive source files are strictly read-only: never modify, move, rename or delete them, and do not change their permissions or timestamps.
2. Do not copy archive files into Data_analysis `original_received`. The archive remains the custody location; it is not re-ingested as newly received author data.
3. Compute SHA-256 for each file to be read before analysis (bounded-memory streaming) and recompute after analysis. Record both hashes and the comparison result in the provenance record.
4. Stop the affected processing and report explicitly when a file is missing, a post-analysis hash differs, the format is unsupported (`UNSUPPORTED_FORMAT`), identification is ambiguous (`AMBIGUOUS_FORMAT`), the input is corrupt (`CORRUPT_INPUT`), required metadata is absent (`INSUFFICIENT_METADATA`), or an author decision is needed (`AUTHOR_DECISION_REQUIRED`). Never repair, substitute or silently skip the file.
5. Write all derived tables, results, figures and reports only into Data_analysis's own project workspace (for example `derived/` and report/figure folders), never back into the archive.

### 3A.4 Independent source-provenance record

Create a separate source-metadata record (JSON, in the Data_analysis workspace) for each analyzed file. Do not fold it into a fabricated Artifact registration. Record:

- the original archive path as supplied by the user and the file's relative path within the archive;
- the original filename;
- SHA-256 and file size;
- project and archive revision when determinable from the archive directory structure (for example the project folder name and an `_rNN` suffix), otherwise `unknown`;
- sample and experiment information only when explicitly present in records inside the specified archive (for example the `本周信息` / `实验组` fields of a V6 workbook) or provided by the user; empty or absent fields are `unknown`;
- links to the resulting parse results, analysis runs and output files via their Data_analysis output identifiers or paths.

Do not infer sample identity, experimental condition, replicate relationship or duplication from filenames, folder names or numeric similarity. Mark anything not reliably known as `unknown`. Do not fabricate Data_analysis Artifact IDs and do not invent registration facts to fit existing schemas; if a tool requires an artifact identifier, use an explicitly local, clearly-labelled reference or leave it unresolved and report that limitation.

### 3A.5 Reuse existing capabilities

Use existing tooling rather than reimplementing it: `da-inventory` for recursive inventory, `da-tabular` for tables, `da-xrd`, `da-xas`, `da-eis`, battery analysis, statistics, cross-modal and evidence packaging, together with `registries/formats.json` and `registries/readers.json`. For powder-XRD specialist stages (CIF screening, phase search, refinement, QPA, diagnostics, cross-engine review or evidence export), route to the dedicated `xrd-analysis` Skill. The only new behavior in this mode is the read-only external-directory input and its provenance record; parsing, analysis and reporting remain exactly as in sections 4–10.

### 3A.6 Reporting for this mode

In addition to the section 9 deliverables, report: the user-specified archive path and the checked file list, pre/post SHA-256 verification results, which files were not analyzed and why, the provenance-record path, and confirmation that no archive file was modified, moved, copied into `original_received` or deleted.

## 4. Format detection and reader routing

1. Check content signatures before extension hints. Read only a bounded header for initial identification.
2. Compare candidates with registries/formats.json. Ambiguous extensions such as RAW, SPC, DAT, PRJ and numeric suffixes must not be treated as proof.
3. Check registries/readers.json for reader status, supported capability, optional dependency and validation state.
4. Prefer standard library or already-installed specialist tools. Batch compatible files through one process where supported.
5. Never install Origin. Origin project readers remain optional; request a vendor-neutral export if no validated route is available.
6. Use a vendor-neutral CSV/TSV/JCAMP/XDI/MZML/OME-TIFF or other appropriate export when proprietary decoding is unavailable.
7. For Neware, route .ndax or a complete extracted NDC file family through a pinned OpenReadout-based reader (docs/neware_analysis.md). Supported upstream versions are 5, 11, 14, 16 and 17 only. Split versions 11/14/16/17 require data_step.ndc and data_runInfo.ndc plus TestInfo.xml or VersionInfo.xml. Prefer the `da-neware-ndax` console script when it is callable; otherwise use a Python environment where `scientific-data-analysis` and `openreadout==0.4.0` are actually installed (for example `<verified_python_interpreter>`) with `python -m data_analysis.neware`. Do not modify system PATH; do not claim or simulate Neware parsing from an environment where OpenReadout is not installed.
8. Treat NDC page CRC/integrity failures and missing companions as fatal. Do not interpolate logged-only capacity/energy gaps or integrate current to invent values. Reconstructed step times remain assumptions.
9. Keep the pinned reader version in parse provenance; do not silently upgrade it.
10. Preserve the reader's return code, warnings, detected variant, assurance level, undecoded fields, calibration state and metadata gaps.
11. Do not reverse-engineer a proprietary binary format from an extension or a few bytes. Parser development needs known-good reference files and a comparison export.
12. Route files with sidecars as a family when the format requires it. Never split or discard companion metadata silently.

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


## 5.1 Excel workbook workflow (XLSX / XLSM)

Treat Excel interpretation as four independent stages. Success at one stage must never be used to claim success at a later stage.

1. **Workbook Reading.** Use `da-excel inspect` after registering the source with `da-register`. Review workbook and sheet structure, visibility, hidden rows/columns, merged ranges, Tables, defined names, formula/cache metadata and the complete `raw_cell_inventory.jsonl`. The inventory preserves non-empty cell values, formula expressions, available cached values, unit text, Sheet/Cell coordinates and source SHA, including cells outside candidate measurement regions.
2. **Table/Region Detection.** Review every `data_region_candidate`, its bounded `data_preview` (at most 8 rows × 12 columns), alternative header-row candidate and `header_hierarchy_candidate`. The preview carries cell coordinates, raw value/type and separate formula/cache fields so an AI agent can propose candidate semantics from limited evidence. These are proposals only. Do not select the first visible Sheet, first region, first non-empty row or highest-scoring header. For unresolved or competing layouts report `AMBIGUOUS_STRUCTURE`; for one candidate awaiting researcher selection report `NEEDS_MAPPING`.
3. **Scientific Semantic Mapping.** Create a persistent `mapping_config.json` from `mapping_template.json`. Specify exact Sheet and Range, header rows, data start row, mapped columns with an explicit `unit_original` value (use null when unknown/inapplicable), stable sample ID, optional sample display name, conditions, replicate column/kind/definition, X/Y/time/cycle/channel axes, formula policy and missing-value policy. Explicitly set absent roles to null, empty arrays or `unknown`; do not silently omit unresolved decisions. Record explicit user confirmation with `mapping_status: "confirmed"` plus `confirmation.confirmed_by`, ISO-8601 `confirmation.confirmed_at`, and `confirmation_method: "explicit_user_review"`. The parser blocks draft/proposed mappings and source-hash mismatches.
4. **Scientific Analysis.** Only after confirmed mapping, run the numeric analysis and review the QC report. Independent replicate n requires an explicit independence declaration and definition. Use `da-excel workflow` to run parse, Dataset/Observation generation, QC, the existing general descriptive-statistics operation and Evidence Package creation in one traceable output tree.

AI may inspect the workbook structure and bounded preview to propose region/semantic mappings; suggestions may be added to the separate `ai_suggestions` list. Each proposal must say `origin: "ai"`, `status: "unconfirmed"`, and retain source evidence. The Reader never copies suggestions into operational column mappings or Dataset metadata. The user must review and manually promote selected choices into the confirmed mapping fields.

Machine-readable stage states and distinct coverage fields are mandatory:
- Workbook structure reading: Sheets read / Sheets found.
- Region identification: report candidate count; true recall remains `NOT_MEASURABLE_WITHOUT_ANNOTATED_REFERENCE_REGIONS` without labelled reference workbooks.
- Semantic mapping completion: confirmed regions / regions supplied in the mapping config; this is not a claim that every true region in the workbook has been discovered.
- Scientific analysis completion: analysed regions / confirmed mapped regions.

Use `NEEDS_MAPPING`, `AMBIGUOUS_STRUCTURE` or `UNSUPPORTED_FORMAT` when the corresponding conditions apply. OOXML charts/drawings/media, pivots, comments/threaded comments, slicers, data-model/connections/query tables, embedded objects and controls are not interpreted; when detected, inspect marks `UNSUPPORTED_FORMAT`, preserves ordinary cell inventory where possible and blocks scientific parsing. Never drop unresolved content, invent scientific semantics, or silently degrade an unsupported workbook into a plain-text summary.

### Excel semantic and formula safeguards

- Never infer sample identity, conditions, units, replicate independence, variable meanings or causal relationships from filenames, worksheet names, labels or numeric ranges.
- Map a stable sample identifier separately from an optional human-readable sample name. A display name is not an identity key unless the researcher explicitly confirms it as such.
- Preserve source labels and user-confirmed normalized labels side by side.
- Formula text and cached values are stored separately. No formula execution, recalculation, VBA execution or external-link following. A missing cache is not a measured numeric result; cached-only values remain unverified.
- Blank merged metadata is forward-filled only when the mapping explicitly lists that Sample/Condition/Grouping column. Measurement columns are never silently filled.
- Missing and invalid values remain visible in Observation/QC records. No outlier deletion, smoothing or interpolation.
- Workbook parsing preserves original numeric values and unit strings. Do not apply implicit conversions during Excel parsing; dimensionally valid conversions may be performed later by an analysis operation when the quantity and source/target units are confirmed.
- Parsing status, QC status and analysis eligibility remain separate. A successful file read is not proof of correct region recognition, semantic mapping or scientific validity.

## 6. Deterministic data analysis

For grouped descriptive statistics, use da-describe (src/data_analysis/statistics.py) with explicit numeric value columns and grouping columns. Observation-level counts are never labelled as independent experimental n. Replicate means are computed as an independent sample only when the user explicitly declares the replicate mapping independent. See docs/statistics.md.

For exploratory scientific hypotheses, read the optional researcher-confirmed/project-recorded `analysis_plan.scientific_context` (system description, objective, known principles and variable semantics) and distinguish it from model-proposed context. Run the generic Hypothesis Discovery operation after deterministic feature extraction, then **perform an actual LLM scientific synthesis**. The code-generated candidate file is only a signal index; it is not the finished hypothesis report and must never be delivered alone. See the mandatory reasoning protocol in docs/hypothesis_discovery.md. The synthesis must move beyond pairwise comparisons: understand the scientific system and variable semantics, connect multiple signals into coherent explanatory hypotheses, inspect condition interactions and direction reversals, consider thresholds/nonlinearity/optima/trade-offs/batch or measurement effects where the data permit, and actively search for counterevidence. Retain even one-versus-one signals as low-evidence leads, but do not turn every pairwise contrast into a separate hypothesis. Group redundant observations into hypothesis families and rank the distinct, testable hypotheses by explanatory reach, evidence coherence, ability to rule out alternatives, and experimental testability—not by p-value or candidate count. Every important hypothesis must include exact source-linked supporting evidence, contrary evidence, competing explanations, what it predicts in unobserved cases, and a small discriminating validation experiment. Separate empirical patterns from proposed mechanisms and measurement/design artifacts. If scientific context or variable meaning is missing, do not invent it; still generate empirical hypotheses and mark mechanistic interpretation as unresolved. Do not call a direction beneficial unless the Analysis Plan explicitly declares the response preference, or label a candidate statistically significant or causal. The data interface is normalized observations plus researcher-confirmed roles/design/plan, independent of the reader or file format. The reusable Skill must never contain task-specific sample names, IDs, measurements, domain labels or results. See docs/hypothesis_discovery.md.

For repeated measurements, use the confirmed `sample_id` to link observations from the same sample and the optional `sample_name` only as a display label. Generate sample-level observation tables, per-sample summaries, adjacent-timepoint changes, descriptive trends and sample trajectories when the required identity and time fields are available. When multiple categorical conditions are confirmed to remain stable within a sample, compare both individual factors and their combined condition bundle. Never infer identity from a display name, row order or filename. See docs/condition_aware_analysis.md.

For a declared time variable, preserve the original time string/value and parse explicit time-unit suffixes (for example, seconds, minutes, hours or days) into a common canonical scale for comparison and rate denominators. A researcher-confirmed variable-role `unit` is the default only for values without an explicit unit. If a non-zero value has no explicit or declared unit, retain its raw numeric ordering where possible but do not calculate standardized elapsed time or a rate from it. Unsupported units and mixed calendar timestamps/durations must be reported rather than guessed. Record the conversion factor, canonical unit and per-row parse status.

Only calculate an endpoint change or rate when at least two distinct comparable time points exist within the same sample. A single observation is not evidence of zero change. Build condition trajectories only from samples with repeated time points; never stitch different single-observation samples into a pseudo-time-course.

Sample-level endpoint changes, adjacent-interval changes and fitted trend slopes describe the measured response over the observed window. They are not automatically chemical reaction rates, kinetic constants, conversion yields or thermodynamic quantities. Kinetic/thermodynamic interpretation requires suitable measured progress variables, adequate time coverage, relevant conditions and a justified model or equilibrium framework.

For Neware raw data, first parse with `da-neware-ndax` (preferred) or, if the console script is unavailable, with the verified environment's `python -m data_analysis.neware` fallback as described above; inspect `neware_parse_report.json`, NDC version, integrity, reader findings, source hashes, units and logged-only capacity gaps before downstream analysis.

For normalized battery step/segment tables, use da-battery-metrics (src/data_analysis/battery.py) with an explicit cycle/mode/capacity mapping and explicit charge/discharge labels. The first implementation uses the last source-order capacity in each segment; summing multiple segments requires segments_additive=true. It does not integrate current-time traces. See docs/battery_analysis.md.

For 1D XRD, use da-xrd parse for XRDML/XY and the optional OpenReadout route for supported Bruker/Rigaku binaries. Then use da-xrd peaks for conservative local-maxima screening. Do not imply phase identity or Rietveld refinement. d-spacing requires an explicit two_theta axis declaration and wavelength. See docs/xrd_analysis.md. For powder-XRD specialist work (local CIF screening, multi-phase search, Rietveld/Le Bail/Pawley refinement, QPA, diagnostics, cross-engine review, publication plots or XRD Evidence Packages), route to the dedicated `xrd-analysis` Skill; use `da-xrd` in this Skill only for intake, parsing and conservative peak screening.

For XAS, use da-xas parse for XDI and da-xas normalize with explicit pre-edge/post-edge fitting windows and an explicit edge reference or derivative search window. Windows and edge reference are specified in eV; declare --energy-unit keV when importing keV. Preserve raw spectra and normalization settings. No automatic Athena project or EXAFS fitting is implied. See docs/xas_analysis.md.

For EIS tables, use da-eis parse to standardize frequency, real impedance and signed imaginary impedance into a canonical spectrum. Gamry DTA text tables are supported when their EIS object header and columns are recognized. Keep source order and duplicate frequencies. Unit and -Im(Z)/Im(Z) conventions must be explicit or stated by the header. Use da-eis metrics for measured Nyquist/Bode screening endpoints and the most-negative-imaginary frequency. Equivalent-circuit fitting is optional and requires the user to choose randles_rc or randles_cpe and supply initial guesses; never select a circuit automatically. Kramers-Kronig validation and proprietary binary import are not implemented. See docs/eis_analysis.md.

Use scripts and validated numerical libraries for:
- Schema, dimensions, range and missingness checks.
- Unit parsing and conversion, while preserving the supplied unit and conversion provenance.
- Sample identity tracking and replicate grouping as separate concepts; inferential replicate grouping only when independence is declared **and** sample identity is established. Never label observation-level rows as independent experimental n.
- Descriptive statistics, confidence intervals, tests, regression and uncertainty propagation.
- Baseline correction, smoothing, denoising, peak detection/deconvolution and integration.
- XRD peak/profile calculations, spectral comparisons, electrochemical calculations and battery metrics.
- Molecular geometry, trajectory observables, RDF/MSD, energy/force summaries and model metric aggregation.
- Image calibration and measurement, only when scale and acquisition metadata are available.
- Plotting and table export with exact input IDs and analysis parameters.

Do not automatically apply baseline correction, smoothing, normalization, outlier removal, filtering or peak fitting merely because a method is common. Convert units only when the physical quantity and source/target units are known to be dimensionally compatible; preserve the original value/unit, record the conversion factor and target unit, and retain pre- and post-conversion values separately. A unitless numeric value is never assigned a unit by guesswork.

Every numerical method must disclose assumptions, selected ranges, units, missing-data treatment, replicate definition and software version where applicable. The generic tabular reader accepts --source-artifact-id to preserve registry linkage in its dataset summary.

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
- Dataset/sample/sample-name/condition/replicate mapping, including unresolved links.
- Time-unit normalization decisions, unconverted values, sample-level trajectories and within-window response descriptors when applicable.
- QC observations and author decisions still required.
- Analysis methods and key numeric results.
- Derived files and provenance references.
- Scientific interpretation with uncertainty, when requested.
- What was not processed and why.

Do not force a manuscript draft or full project report when the user asked for one table, one dataset or one analysis.

## 10. Optional deep inspection

PDF page rendering, OCR, visual microscopy review, manual parser debugging and specialist GUI-assisted inspection are optional tools. Schedule them only when the requested question cannot be answered reliably from structured extraction or when a validation warning requires visual confirmation. They are not universal intake gates.


For Data_manager-managed sources, use `da-import-managed` only when the user supplies the Handoff and explicitly configured storage root. Do not modify upstream files. Resolve the Artifact with `data_analysis.artifact_store.resolve_artifact_path` before passing it to an existing Reader; missing or hash-mismatched sources must be blocked. Direct user-supplied files and folders continue through `da-register`.

## Publication figure and numerics gates (mandatory)

`docs/publication_figure_and_numerics_gates.md` is normative for every publication-level figure. Run the default gate set from `data_analysis.figure_publication_gates` (exported by the `data_analysis` package) as both a pre-plot and a post-render gate:

1. Pre-plot numerical checks before drawing: integrate the signed net boundary flux (`signed_cumulative_flux`, never `|J|`), verify the cumulative total against the analytic ceiling (`capacity_upper_bound`, `capacity_gate`), confirm the diffusion operator is an M-matrix (`m_matrix_sign_report`), and report a fixed-exponent control fit whenever a multi-parameter power law is fitted (`fixed_exponent_control`).
2. Pre-plot data integrity: run `data_sanity_gate(series_map)` to reject empty series and near-zero high-frequency sign-flipping noise; explicitly list intentional zero series in `allow_zero_keys`.
3. Post-render visual gates on the drawn figure, before export or handoff: `axes_bounds_gate(fig)`, `zero_overlap_gate(fig)` (including error bars and inset frames), `canvas_clip_gate(fig)` and `figure_text_integrity_gate(fig)` (chemical subscripts, Å units, code identifiers and ghost legends).
4. For composite figures, preserve panel semantics with `panel_label_consistency_gate(homogeneous_grid=True)` and `palette_semantic_lock_gate(panel_entity_colors)` where applicable.
5. Record all reports beside the Manifest and Preflight JSON. A hard gate failure blocks export and handoff. Fix layout or data explicitly; never weaken the gate, use `bbox_inches='tight'` to hide overflow, or round values to pass.

## Neware NDAX/NDC reader safeguards

Use `da-neware-ndax` only for a complete supported NDAX archive or extracted NDC family. The adapter validates the `data.ndc` type/version, all required version-specific companion files, and consistent member versions before calling the pinned OpenReadout Python reader. Preserve each source member's name, size and SHA-256; write parsed tables only to a separate derived directory. Never silently combine multiple traces, reconstruct missing logged-only capacity/energy values, or infer scientific QC from parser success. Unsupported NDC versions and incomplete bundles must stop with an explicit error. Representative real NDC samples and comparison with the Neware BTSDA export remain necessary before claiming vendor/sample validation.


## Figure production (standard 5-step workflow)

For TEM / SEM / AFM / EDS / optical micrographs, use crop_microscopy_image then create_microscopy_montage for photo-only layouts; defaults preserve the full view, and auto_trim_footer=True is only for a detected instrument black bar. Keep 1.5–2 mm photo gaps; same-scale AFM/EDS rows use shared_colorbar=True.
For mixed data-plot + microscopy-photo (TEM/SEM/AFM/EDS) multi-row figures, use create_mixed_row_figure() for physical-mm row layout; never put photo and data rows in the same GridSpec or constrained_layout.
If a source micrograph already has a clear scale bar, never call add_scale_bar() again; if burned-in text is at the upper left, use label_loc="outside upper left" and never cover it with a panel letter.
Every Cartesian panel must include explicit x/y axis titles; never place microscopy photos directly into Cartesian data-grid cells.

Use the shared figure engine for every scientific figure. Select templates and layouts
automatically; do not create independent Matplotlib rcParams, export logic or manual
template-selection prompts.

1. **Draw data and visible decorations first.** For standard 2D multi-panel figures, create the Matplotlib axes, draw source-derived data, set axis labels/ticks, and attach the actual colorbar and legend artists. Then declare the rendered topology with `PanelNode` leaves and recursive `RowNode` / `ColNode` containers. Do not estimate text widths or manually guess `figsize`.

2. **Measure, solve and commit actual geometry.** Prefer `solve_figure_layout(fig, root, width_cm=...)` for 2D multi-panel layouts. Supply `PanelNode(ax=..., panel_id=..., aspect=..., weight=..., twin_ax=..., cbar=..., legend=...)`; use `RowNode` / `ColNode` for arbitrary-depth topology and container-level shared decorations. The solver disables Matplotlib layout engines, renders the figure, measures `get_window_extent()` / `get_tightbbox()` with the active renderer, converts extents to physical millimetres, solves aligned core boxes, then commits axes, colorbars, legends and panel letters. Export the committed figure directly. Keep `figure_blueprint.py` available for legacy/predeclared blueprint workflows, but do not mix its post-build sync with the measured solver.

3. **Draw and label the science.** Plot source-derived data and uncertainty only;
   never invent replicates, units or error bars. Set every axis title with
   `format_axis_label(..., format_unit=True)` or semantic axis metadata: do not omit
   axis titles or display dimensionless suffixes. Use mathtext for powers, scientific
   notation, chemical formulae and symbols (for example `$\beta_3$`); never print
   code notation such as `4.4e-16` or bare identifiers such as `beta3`. Use
   Sentence case while preserving conventional tokens (`pH`, `pKa`, `m/z`,
   `d-spacing`, `eV`).
   By default, omit per-panel `ax.set_title()` titles from data plots; use only bold
   `a`, `b`, `c` labels at the upper left and put panel descriptions in the Figure
   Caption, retaining a minimal group name only for small multiples comparing groups
   on the same coordinate system (for example, region-based panels). Keep visible glyphs valid; use braced mathtext for chemical
   scripts/charges, not unsupported macros or bare Unicode scripts. Use the Analysis
   Run palette registry keyed by stable `sample_id`, never curve position. For molecular
   diagrams use `molecular_render`, standard CPK colours, MIC for periodic cells and
   bond < atom < label z-order. For 3D crystals, interfaces, adsorption configurations and MD frames,
   never use Matplotlib mplot3d or 2D scatter; use render_atomic_structure_3d() with backend="blender" (soft-studio Cycles/EEVEE) or backend="ovito"
   for high-resolution transparent PNGs, then add vector legends, scale bars and bond labels
   with compose_structure_with_backdrop() or create_mixed_row_figure().
   For multi-state 3D comparisons, use compose_atomic_series_figure() after render_atomic_series_3d(..., shared_scale=True) for compact 3–5 mm gaps, a shared external top-title band, adaptive physical Å/nm scale bars and a horizontal element legend; never spread structures across wide grid columns or overlay titles on atoms.
   For high-contrast or layered 3D structures, optionally use depth slicing, space-filling/polyhedra representation and bicolor bonds; use compose_atomic_series_figure(..., transparent_background=False) for a white opaque composite.
   Keep each element's color and radius semantics consistent across states and panels.
   For solid/liquid interfaces, use context_indices + context_transparency to soften solvent layers; enable polyhedra_centers for crystal substrates when useful.
   For mechanism schematics, conceptual frameworks,
   and TOC graphics, delegate to the `schematic-figure` skill (pure-code vector Brief
   → Spec → render workflow, zero AI-generated rasters) and convert the final vector
   output to 600 DPI RGB TIFF + editable SVG for manuscript handoff.

4. **Attach and measure legends.** For the measured solver, pass the actual legend artist through `PanelNode(legend=...)` or `RowNode` / `ColNode(shared_legend=...)`; external placement is derived from its rendered bounding box. For the legacy blueprint path, use `draw_blueprint_legend(fig_or_ax, blueprint, key, handles, labels)`. Keep legends frameless and readable; do not use white frames or shrink fonts to force a fit.

5. **Preflight and export before handoff.** Run
   `preflight_figure(...)` and the existing publication preflight checks; do not add,
   bypass or weaken gate functions. Review the completed figure for blank panels,
   clipped text and missing content, and resolve any issue in the declared source
   data or blueprint before export. Do not save temporary PNGs for OCR / multimodal
   gate-and-rework loops. Final publication assets remain TIFF + SVG (Draft TIFF
   300 DPI; Publication TIFF 600 DPI, RGB, sRGB ICC, LZW). Persist the Manifest and
   Preflight JSON; build and schema-validate `figure_table_contract.json` for the
   writing handoff. Never use `bbox_inches="tight"` to conceal layout defects.

## Figure layout and typography
- For standard 2D multi-panel figures, draw the actual axes/data/decorations first, then declare the complete recursive `PanelNode` / `RowNode` / `ColNode` tree and call `solve_figure_layout()` so real rendered bounds determine all physical core rectangles and decoration slots. Use `plan_figure_blueprint()` only when a pre-draw blueprint is specifically required.
- Use `ColNode` for vertical stacks and `RowNode` for horizontal compositions; pass a secondary `twin_ax`, individual `cbar` / `legend`, or container `shared_cbar` / `shared_legend` to the owning node. For legacy blueprints, use `ColSpec`, `RowSpec` and `PanelSpec.right_y_label` / `right_y_ticks`.
- Prefer `place_inset_in_void()`, `place_annotation_in_void()` and `place_legend_in_void()` for in-axis placement; never shrink annotation fonts or bold non-panel text.
- Never hardcode panel-letter coordinates or force legends into data; panel-letter anchors, data-frame alignment and mixed-aspect geometry come from the blueprint. Preserve the existing `audit_figure_spatial_layout(fig)["ok"] is True` check before `export_figure()` where that audit is part of the project workflow.
- For mixed-aspect multi-panel rows, express each panel's aspect and information weight in the blueprint instead of manually tuning `height_ratios`; schematics with circles or equal-scale geometry must use `PanelSpec(equal_mm_coords=True)` and avoid element overlap.
- For the measured solver path, call `solve_figure_layout()` after plotting and do not follow it with `sync_blueprint_layout()` or post-hoc auto-fixing. For legacy blueprint-built figures, retain `sync_blueprint_layout(built)`.
- Adjacent panels sharing a physical quantity and scale range should use `RowNode(shared_cbar=...)` or `ColNode(shared_cbar=...)` for one shared colorbar; legacy blueprint figures use `RowSpec(shared_colorbar=...)`. Continuously colored fields must declare their colorbar; categorical matrices must retain dimension-matched tick counts.
- **Never call `auto_fix_figure_layout()` on a blueprint-built figure**; post-hoc layout changes invalidate the blueprint's physical millimetre coordinates.
- Use `contrast_text_color()` for text inside heatmap/color blocks (never add white text backing patches); assign missing/background entities with `neutral_entities`, and reuse real data artists as legend handles so legend colours exactly match plotted data.
- For six or fewer discrete colour categories, prefer a horizontal swatch legend over dense horizontal tick labels; visually inspect exported figures and confirm zero overlap before delivery.

For figure colours, use the default **Airy Pastel** high-lightness palette via `load_style_profile()`: use `get_palette_fill_pair()` for pale fills with crisp edges, `build_sequential_colormap()` for white-start sequential fields, `contrast_text_color()` for readable text on color blocks, and `format_blueprint_colorbar()` when formatting legacy blueprint colorbars. Fade secondary background traces to low-alpha light grey; choose `load_style_profile(preset="classic")` for traditional saturated colours.
