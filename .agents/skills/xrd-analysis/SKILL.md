---
name: xrd-analysis
description: Deterministic powder XRD intake, local CIF screening, multi-phase search, staged Rietveld refinement, diagnostics, cross-engine review and source-linked Evidence Package export.
---

# XRD Analysis

Use this Skill for powder X-ray diffraction (XRD) data intake, phase screening, profile refinement, quantitative phase analysis (QPA), diagnostic review, publication figures and evidence export. It orchestrates validated command-line tools; it does not replace crystallographic engines or researcher decisions.

## 1. Operating rules

**Read and verify first. Fit with specialist engines. Preserve every limitation.**

- Treat raw scans, CIF libraries, instrument calibration files and persisted reports as read-only inputs. Write all derived products to a new, separate output directory.
- Preserve source paths, file SHA-256 values, operation IDs, software/engine metadata, configuration, warnings and limitations.
- Keep parse success, numerical convergence, deterministic diagnostics and scientific QC as separate states.
- Set and retain `scientific_qc: "not_assessed"` unless a separately documented human scientific review has actually been completed. An LLM review or a converged least-squares fit is not a QC pass.
- Never infer sample identity, chemical composition, wavelength, geometry, calibration status, instrument profile, phase identity or replicate alignment from a filename, directory name, plot appearance or numerical coincidence.
- Do not silently overwrite outputs. Use a new run directory or stop with an explicit overwrite error.
- Do not send full raw profiles, image pixels, CIF bodies or large calculated arrays to an LLM. Use deterministic reports and source-linked summaries.

## 2. Stage A — scan intake and instrument context

Before indexing CIFs or invoking a search/refinement engine, confirm and record:

1. Explicit `sample_id`, source scan file(s), source file SHA-256, scan range, step size, axis convention and counting/normalization channel.
2. X-ray wavelength and radiation components (for example, Kα1 only or a recorded Kα1/Kα2 mixture), with the metadata or researcher decision that establishes them.
3. Measurement geometry (for example, Bragg–Brentano, transmission or Debye–Scherrer), sample/spinner configuration and any known specimen displacement.
4. Instrument profile availability and provenance:
   - GSAS-II calibrated instrument profile: inspect the actual `.instprm` file, its instrument/method compatibility, calibration record and SHA-256.
   - DARA/BGMN device profile: inspect the actual `.geq` file or explicitly selected installed device profile and record its provenance.
   - A file extension or file's mere presence does not prove calibration.
5. Whether zero/background standard, internal standard, preferred-orientation information and independent specimen-preparation/replicate identifiers were supplied.

**Stop with an explicit metadata gap** when wavelength or geometry is unresolved. Never guess Cu Kα or any other radiation. Do not proceed to a calculation that requires missing acquisition context. An `.instprm` file and a `.geq` file serve different engine paths; do not substitute one for the other.

## 3. Stage B — CIF screening and theoretical peak preflight

1. First inspect the project for a researcher-designated local CIF directory or explicit CIF file list. Reuse it read-only when it is available and relevant. Do not overwrite, silently expand, or modify an existing CIF library.
2. **Do not ask the user to manually find or download CIF files from the internet.** When no relevant local CIF directory is available, obtain the allowed element set from the already-confirmed sample composition or project context. If the element system is genuinely unknown, ask only for the sample's chemical element composition; do not infer it from scan filenames, peak positions, or an assumed phase.
3. Fetch bounded candidates directly from the public Crystallography Open Database (COD) using a new, unused derived output directory. For example, for a confirmed Mn–O–H sample system, run:

       da-xrd cif-fetch --source cod --allowed-elements Mn O H --output-dir derived/xrd/cif_cache/run_001

   Pass the complete confirmed element list to --allowed-elements. Add --include-elements only when the analysis specifically requires all listed elements to occur in each candidate, and --exclude-elements only for an explicit exclusion decision. Keep the default download bound (--max-cifs 50, --max-per-phase 2) unless a documented reason supports a narrower bound. Do not use an unbounded or all-database query.
4. The fetch operation locally verifies that every candidate formula contains only elements from allowed_elements; it also applies the requested include/exclude constraints, removes duplicate COD IDs, groups equivalent normalized formulas and space groups, and prefers records with a valid space group and lower R-factor or more complete metadata. Retain fetch_manifest.json, COD IDs, query provenance and SHA-256 values with the downloaded CIFs. Transient URL errors, connection resets/disconnects, timeouts and HTTP 429/502/503/504 are retried (three retries by default). If COD HTTPS is reset by a TLS/network intermediary, an explicit opt-in retry over HTTP is available with --allow-http-fallback; never enable it silently. The manifest records transport_used="http_fallback" and warns "使用了非加密 HTTP 回退，已通过 SHA-256 记录下载字节". If some COD element-subset queries fail while others succeed, retain the successful CIFs, preserve partial status/warnings and inspect failed_queries (failed URL and reason) before proceeding. Only when every subset fails at the network layer should the operation be treated as BLOCKED with reason_code network_unavailable and no output directory. If the result is BLOCKED (for example, network_unavailable), record that state and do not ask the user to perform a manual web download. Materials Project (--source mp) is optional and must not be used unless an MP_API_KEY is already configured or explicitly supplied through an authorized workflow.
5. Index the fetched cache with da-xrd cif-index --cif-dir ... --allowed-elements ...; preserve the fetch manifest alongside the index so that each candidate remains traceable to its COD ID and SHA-256. Then continue the ordinary preflight in sequence: run da-xrd simulate --cif ... --wavelength-angstrom ... --two-theta-range ... for candidate structures, assemble the candidate simulations for da-xrd plot-phase-comparison, and pass the same bounded local cache to da-xrd phase-search and later da-xrd refine only after the acquisition context and candidate review gates are satisfied.
6. An online CIF is only a provenance-tracked candidate reference. It does not establish that a phase is present, does not confirm the structure's suitability for the sample, and does not pass scientific QC. Check CIF contents and structural metadata; keep scientific_qc: "not_assessed" and evidence_level: "candidate_screening_only". Continue to inspect all high-intensity unmatched experimental peaks and retain unexplained peaks, warnings and limitations in the reports.
7. Keep simulated patterns separate from observed data. Peak overlap or agreement in a plot is a theoretical preflight only, never a phase assignment.

## 4. Stage C — multi-phase candidate search and review

1. Run `da-xrd phase-search` with the observed scan, explicit local CIF database, confirmed wavelength and geometry, element constraints and a bounded maximum phase count. Supply a calibrated `.geq` instrument profile where applicable.
2. Preserve the complete `candidates.json`, CIF hashes, engine version, input hash, unmatched peaks and all warnings.
3. Run `da-xrd phase-review --candidates-json ...` immediately after search.
4. Inspect every high-intensity unmatched experimental peak, abnormal peak width, lattice-strain flag and elevated screening Rwp. Review whether the peak may be caused by an omitted phase, impurity, overlap, background, instrument/profile mismatch or specimen effects.
5. Keep every search result at `evidence_level: "candidate_screening_only"`. Candidate rank, low Rwp, CIF match or visual resemblance never confirms a phase. Unexplained peaks must remain visible in the report and final discussion.

## 5. Stage D — staged refinement strategy

Select the method and fit profile according to the actual question and available calibration:

1. **Fast troubleshooting:** begin with `da-xrd refine --profile-mode fast` to test basic model compatibility, phase list, axis/range, background and parameter stability. Treat this as a diagnostic fit, not a quantitative endpoint.
2. **Balanced refinement:** after resolving fast-stage problems, use `--profile-mode balanced` for the primary refinement. Prefer Rietveld only when the phase structures and model are justified. Use Le Bail/Pawley for profile/structure-factor tasks; their fitted intensities must not be relabelled as validated Rietveld phase scale factors.
3. **High-accuracy refinement:** use `--profile-mode high_accuracy` only when a compatible, calibrated GSAS-II `.instprm` file and its calibration provenance are present and verified. Pass the actual profile and the explicit calibrated flag. Without this evidence, do not select this mode.
4. Enable preferred-orientation/March–Dollase, residual-asymmetry or other corrections only when supported by the data and an explicit model choice. Record the rationale and compare before/after diagnostics.
5. Add an internal standard only when its identity, weighed fraction and uncertainty are known and recorded. Do not infer an internal standard from a phase name or a fitted fraction.
6. Run QPA only on a completed Rietveld result with valid phase scale factors. Retain the normalization basis and uncertainty. Without a valid internal standard, state exactly: **“crystalline phases only; amorphous content not assessed.”**

For an uncalibrated instrument profile, the refinement defaults deliberately lock `Zero` and release only the geometry-specific sample offset (`Shift` for Bragg-Brentano, `DisplaceX` for Debye-Scherrer). In balanced/high-accuracy mode, automatic profile broadening releases only `W`; a calibrated profile permits `U/V/W/X/Y`. Keep these conservative defaults unless calibration evidence supports the larger parameter set. Use `--refine-zero` to explicitly release Zero, or `--lock-zero` to explicitly lock it; only release Zero together with sample shift for a deliberate ablation and retain the resulting collinearity warning. Use `--lock-shift` or `--lock-cell` for controlled displacement/lattice comparisons, and `--initial-shift` (GSAS-II displacement unit: μm) when the starting model is visibly displaced from the measured peak positions. The explicit `--profile-broadening-mode single_w|single_x|full_uvwxy` switch is for controlled broadening ablations; `auto` is preferred for routine work.

GSAS-II refinements export `refinement/bragg_positions.json` with phase-specific 2θ sticks in the measured range, including the refined Zero/sample-position offset. `da-xrd plot-rietveld` discovers this file beside `calculated_profile.csv` or under the matching report's `refinement/` directory. Review the report warning when no Bragg file is available. For noisy screening patterns, `da-xrd plot-phase-comparison --min-prominence VALUE` filters low-prominence automatically detected unmatched peaks; leaving it unset preserves the legacy detector.

A successful process exit, finite Rwp or numerical convergence does not establish a scientifically adequate structural model.

## 6. Stage E — deterministic diagnostic audit

Run `da-xrd diagnose` on the persisted refinement diagnostics and review every finding. The minimum audit checklist is:

- **Positive residual peaks:** inspect significant local positive residual maxima as possible missing phases, omitted reflections or model/profile mismatch.
- **Cell shifts:** flag and investigate any refined lattice parameter shifted by more than 3% from the supplied starting value. Check indexing, phase/CIF choice, composition, strain and model constraints; do not silently reset the cell.
- **Negative displacement parameters:** reject/inspect negative \(B_{iso}\) (and equivalent isotropic displacement parameters) as non-physical.
- **Parameter correlations:** review absolute parameter correlation greater than 0.90; highly correlated parameters may be poorly identifiable.
- **Preferred orientation:** inspect March–Dollase deviation and residual asymmetry. State the possible QPA bias; do not present the correction as proof that texture has been resolved.
- **Amorphous fraction:** without a valid internal standard, do not estimate, claim or compare amorphous content. Include the explicit crystalline-only limitation in claims and limitations.
- **Crystallite size and microstrain:** without a compatible calibrated instrument profile, do not report absolute crystallite-size or microstrain values. At most discuss qualitative relative trends, and only with a justified model.
- **Scientific QC:** retain `scientific_qc: "not_assessed"`; list all warnings and limitations without filtering them out.

Also inspect fit range, background, peak overlap, profile asymmetry, zero/displacement, phase fraction uncertainty and physical plausibility. A diagnostics status of `clear` is not a scientific QC pass.

## 7. Stage F — independent-engine comparison

Where both implementations are available and validated, run an independent refinement with GSAS-II and the rietx adapter using the same observed scan, wavelength, geometry, phase/CIF model and compatible profile/calibration assumptions.

Compare the actual reported quantities: phase list, lattice parameters, phase fractions, uncertainty, profile residuals, constraints, parameter correlations and convergence/stage history. Explain disagreements; do not average unlike results or treat agreement as proof of correctness.

If rietx is absent, blocked, unvalidated or uses incompatible assumptions, mark cross-engine validation as `not_run` with the reason. Never silently substitute one engine for the other or claim an adapter is available because its name appears in a plan.

## 8. Stage G — Evidence Package and cross-modal archive

Call `data_analysis.xrd_evidence.build_xrd_evidence_package` after reports have been persisted. Supply the explicit sample ID and paths to the scan manifest, phase-search report, refinement report, QPA report, diagnostics JSON and figure manifest that actually exist.

The exporter must:
- read source JSON and linked reports without modifying them;
- compute summary-file SHA-256 and verify declared path/hash pairs and producer output hashes;
- preserve every upstream warning and limitation;
- write `xrd_evidence_package.json` and, when explicit links are supplied, `cross_modal_xrd_evidence.json`;
- preserve `scientific_qc: "not_assessed"`, candidate-only evidence levels and the no-internal-standard amorphous-content boundary;
- reject missing/mismatched artifacts, malformed hashes, non-finite numbers and existing output files.

The cross-modal manifest must declare a `sample_id` matching the function argument and `xrd_condition_id` for the XRD scan (and may declare `xrd_replicate_id`). Each external record belongs to that explicit manifest-level sample/condition; any per-record `sample_id` or `condition_id` supplied must match. Records also declare a modality (`xanes`, `eis` or `dft`) and report JSON path. Assert replicate alignment only when both the XRD scan and external record explicitly supply the same `replicate_id`; when either is missing, retain sample/condition-level association only, and reject conflicting explicit IDs. Use source-reported DFT lattice and formation-energy fields only. A total energy is not formation energy unless the source labels it as such. The link denotes evidence association, not causality or physical coupling.

## 9. Prohibited actions

- Do not let an LLM “confirm by eye” a phase from a diffraction plot, simulated peak list or refinement overlay. Phase search/review and crystallographic engines provide evidence; human review owns scientific decisions.
- Do not invent wavelength, geometry, CIF composition, phase identity, calibration, internal-standard fraction, replicate identity or DFT energy semantics.
- Do not suppress unmatched peaks, diagnostic findings, warnings or limitations.
- Do not overwrite source data, CIFs, instrument profiles, reports or previous output directories.
- Do not use `scientific_qc: "passed"` (or equivalent) without an actual, documented human scientific QC process.
- Do not claim amorphous content without an internal standard, or absolute crystallite size/microstrain without a compatible calibrated instrument profile.
- Do not describe search candidates as confirmed phases, Le Bail/Pawley intensities as quantitative Rietveld fractions, or cross-modal association as causation.

## 10. Minimum deliverables

Retain source scan and instrument context, CIF index/preflight outputs, all phase-search candidates and review, every refinement engine report and output hash, QPA and diagnostics reports, publication figure manifest, Evidence Package, cross-modal evidence (when linked), plus a concise human-readable summary of unresolved issues. The summary must distinguish observed evidence, engine-derived results, candidate hypotheses, author decisions and limitations.
