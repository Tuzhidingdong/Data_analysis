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
7. For Neware, route .ndax or a complete extracted NDC file family through a pinned OpenReadout-based reader (docs/neware_analysis.md). Supported upstream versions are 5, 11, 14, 16 and 17 only. Split versions 11/14/16/17 require data_step.ndc and data_runInfo.ndc plus TestInfo.xml or VersionInfo.xml. On Windows/use environments: (1) prefer the `da-neware-ndax` console script if it is callable; (2) if not callable, locate a Python interpreter/environment where `scientific-data-analysis` and `openreadout==0.4.0` are actually installed and invoke that interpreter with `python -m data_analysis.neware ...`; (3) on this machine the verified interpreter is `D:\Software\Anacoda\python.exe` (known local configuration example only, not a universal default/hardcoded path); (4) do not modify system PATH; (5) do not claim or simulate Neware parsing from any other Python environment where OpenReadout is not installed.
8. Treat NDC page CRC/integrity failures and missing companions as fatal. Do not interpolate logged-only capacity/energy gaps or integrate current to invent values. Reconstructed step times remain assumptions.
9. Keep the pinned reader version in parse provenance; do not silently upgrade it.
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

For Neware raw data, first parse with `da-neware-ndax` (preferred) or, if the console script is unavailable, with the verified Python environment's `python -m data_analysis.neware` fallback as described above; inspect `neware_parse_report.json`, NDC version, integrity, reader findings, source hashes, units and logged-only capacity gaps before downstream analysis. For normalized battery step/segment tables, use da-battery-metrics (src/data_analysis/battery.py) with an explicit cycle/mode/capacity mapping and explicit charge/discharge labels. The first implementation uses the last source-order capacity in each segment; summing multiple segments requires segments_additive=true. It does not integrate current-time traces. See docs/battery_analysis.md and docs/neware_analysis.md.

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


## Figure production (v1.1)

Use the shared figure engine for every new Data_analysis scientific plot; do not create independent Matplotlib rcParams or export logic.

1. Load `configs/figure_styles/default_v1.json` and prefer a registered domain preset.
2. **Do not default every plot to full width.** Use `resolve_figure_width(profile, width_class="auto", series_count=..., panel_count=..., legend_mode=..., axis_labels=..., annotation_count=...)`. Record the returned width class, centimetres and selection reason in the Plot Plan and Manifest.
   - One-third width (5.5 cm): compact, single-panel figures with at most two series, short labels, and no inside legend or annotations.
   - Half width (8.5 cm): normal figures with at most four series and up to two panels.
   - Full width (17.6 cm): only for dense figures that exceed the half-width limits, including five or more series, three or more panels, long labels, dense legends or multiple annotations.
   - Intermediate width (12 cm) is an explicit option when useful.
   - Number of raw data points is not a reason to enlarge a figure.
   - Never hard-code 17.6 cm as a universal figure width. Explicitly choosing full width requires a reason in the Plot Plan.
   - `series_count` means the number of distinct visible curves, not the number of rows or data points.
   - Standard usage:
     ```python
     width = resolve_figure_width(
         profile,
         width_class="auto",
         series_count=number_of_visible_series,
         panel_count=number_of_panels,
         legend_mode=legend_mode,
         axis_labels=axis_label_texts,
         annotation_count=annotation_count,
     )
     fig, axes = create_fixed_figure(
         width["width_cm"], height_cm, profile,
         width_decision=width,
         ...
     )
     plot_plan.update({
         "width_class": width["width_class"],
         "width_cm": width["width_cm"],
         "width_selection_reason": width["selection_reason"],
     })
     ```
3. Set axis labels from semantic axis metadata using `apply_axis_metadata` or `format_axis_label`. Keep dimensionless-unit metadata for provenance if needed, but never display `(-)`, `(1)` or `(dimensionless)`. For example, display `Cycle`, not `Cycle (-)`. Display real units normally, e.g. `Voltage (V)`, `Capacity (mAh)`, and `Efficiency (%)`.
4. Use a fixed physical canvas and constrained layout. Do not use `bbox_inches="tight"`; layout must fit inside the selected width.
5. Default delivery is exactly **TIFF + SVG**. Draft TIFF uses 300 DPI; Publication TIFF uses 600 DPI, RGB, sRGB ICC and LZW. Do not generate PDF or PNG previews.
6. Persist the full Manifest and Preflight JSON beside the assets. The compact response should point to the TIFF preview and report files.
7. Use the Analysis Run palette registry keyed by stable `sample_id`; never assign colours by series position.
8. Treat missing/ambiguous physical units as FAIL. A dimensionless quantity is valid when explicitly marked dimensionless; only its visible unit suffix is omitted. Missing error-bar semantics means raw observations without error bars plus WARN; never invent replicate structure.
9. Inspect the TIFF/SVG output and Preflight deltas before publication handoff. Photoshop_agents owns multi-panel composition and final PSD layout; Data_analysis owns data semantics and plot rendering.
