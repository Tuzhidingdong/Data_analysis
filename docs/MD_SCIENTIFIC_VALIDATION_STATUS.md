# DFT / MD Reader Scientific Validation Status

**Snapshot date:** 2026-11-30  
**Work branch:** `fix/003-reader-scientific-qc-20261130`  
**Implementation base:** Data_analysis PR #14, `18cc63908da1766d2c019ab5cda7347751771f3f`  
**Related but not integrated:** PR #16, `562ac689610387bc5076ec9f0087762056423b7b`

This is an evidence/status inventory, not a claim that every listed reader has passed acceptance. It deliberately separates code existence, synthetic test coverage, runtime execution, representative-sample validation, and scientific suitability.

## Status vocabulary

- **implemented** — an executable adapter exists in the inspected source.
- **synthetic_validated** — synthetic/controlled fixtures have actually been executed against the pinned implementation and passed.
- **sample_validated** — an existing representative scientific/vendor sample has been read and independently checked, with source SHA and runtime recorded.
- **vendor_verified** — the applicable vendor format/version contract has been checked against authoritative vendor documentation or reference output.
- **blocked** — a necessary verification gate is known to fail or cannot currently execute.
- **unsupported** — the current adapter deliberately rejects the input class.

A test file or CI workflow definition alone does not establish `synthetic_validated`. A GitHub Actions run with no runner/steps/logs is not an executed test.

## Reader matrix

| Input class | Current executable path | Current status | Important limits / next evidence |
|---|---|---|---|
| CP2K `.inp` | DFT `read_dft_file()` routes to `cp2k-input-tools==0.9.3`; `cp2klint` is a syntax-only fallback. PR #16 also has a separate narrow in-repository metadata extractor for MD fields (it does not call the DFT `read_dft_file()` parser route). | implemented adapter; candidate; no representative sample validated | The CLI fallback does not return a parsed input tree. Verify the Python parser and the actual CP2K 2025.2 constructs used by projects. Do not treat format recognition as semantic validation. |
| CP2K `.out` | DFT path uses `cp2k-output-tools==0.5.0`; PR #16 separately streams selected MD fields from the output using its own parser path. | implemented adapter; candidate; runtime/sample validation pending | Existing registry explicitly warns that this upstream release needs representative CP2K 2025.2 fixtures. The MD metadata extractor is not evidence of complete output parsing. It is a second parser path for overlapping CP2K fields; its results must be compared against the DFT reader/authoritative CP2K records so the two paths cannot silently diverge. |
| CP2K `.ener` | MD Reader calls pinned `chem-scitoolkit.read_cp2k_energy_file()`; checks PEP 610 Git URL + exact commit `9fdc9d8010b854fd0a79daf912738150d4044f05`, a 16 MiB bound, seven named columns, finite values, strictly increasing time, and before/after source SHA. | implemented; synthetic adapter fixtures exist; Data_analysis real-sample validation pending; the authorized Windows workspace has an existing UCAS-C1 / Job 172158 candidate Artifact with source SHA `0453242c3e054d0e97868d69fba580ea4019cddafca2fdebefa7757fc07dd54a` (151 records in the prior inventory) | The seven fields are step, time, kinetic energy, temperature, potential energy, conserved quantity, and used time. Conserved quantity is ensemble-dependent; it must not be relabelled universal `total_energy`. CST's own real-sample evidence is upstream evidence, not a substitute for executing this Data_analysis adapter on a registered `.ener` Artifact. |
| CP2K motion `.restart` | PR #16 accepts an authoritative same-Job descriptor with a restart semantic role and extracts selected CELL/COORD metadata. | implemented narrow metadata path; sample validation pending | `registries/formats.json` has no dedicated `cp2k_restart` format entry/content detector. The current path relies on Job Record role + registered Artifact identity; do not claim independent format classification or general restart parsing. |
| CP2K position `.xyz` / `.extxyz` | Inventory recognizes multi-frame `xyz_trajectory`; ASE `iread` streams frames; MDAnalysis consumes XYZ for RDF/MSD. | implemented; synthetic fixture coverage; real CP2K sample validation pending | Position/force role and value units are explicit inputs. Standard XYZ does not establish cell/PBC. ExtXYZ cell/PBC can be cross-checked. Atom count/order must remain stable. |
| CP2K force `.xyz` / `.extxyz` | Same `xyz_trajectory` format; Job Record semantic role distinguishes force trajectory; ASE reader uses an extxyz `forces` property when present or treats numeric XYZ columns as forces only when the caller explicitly declares that role. | implemented narrow path; sample validation pending | Format ID alone cannot distinguish positions from forces. Never feed force trajectory into RDF/MSD; it is excluded from the position-analysis lineage. |
| Gaussian `.cube` | ASE `read_cube_data()` adapter. | implemented adapter; candidate; fixture/runtime validation pending | Cube syntax cannot distinguish electron density from electrostatic potential. Field role must come from explicit source metadata. |
| CP2K `.pdos` | `cp2k-output-tools` CLI adapter. | implemented adapter; candidate; runtime fixture validation pending | Spin, projection, energy-grid, and broadening conventions require separate verification. |
| Finite-displacement force table | Header-based CSV/TSV/text reader with displacement, atom index, force vector, and units columns. | implemented; synthetic tests present | Recognition is not force-array reassembly or physical validation; structure/atom mapping and force units remain mandatory. |

## MD numerical behavior and scientific gates

### RDF

The calculation path delegates pair distances, periodic geometry, histogramming, and normalization to MDAnalysis `InterRDF`; it does not implement a second RDF kernel. The current adapter requires a constant cell and fully periodic XYZ (`pbc=[true,true,true]`). Identical selections use `exclusion_block=(1,1)` to remove same-index self-pairs. Partially overlapping but non-identical selections are blocked rather than silently mis-normalized.

The A3 controlled near-edge trace (Windows 10 build 19044; Python 3.12.4; MDAnalysis 2.11.0; ASE 3.30.0; NumPy 2.5.5) isolates a floating-point boundary effect:

- For the second-frame directed pair (0,2)/(2,0), MDAnalysis' periodic distance path produced approximately **5.000000149 Å**.
- The same MDAnalysis coordinates through its non-periodic Cartesian distance path produced **5.000000000 Å**.
- ASE's independent minimum-image calculation produced approximately **4.999999881 Å**.
- With a bin edge exactly at 5 Å, the periodic MDAnalysis result belongs to the upper bin while the ASE result belongs to the lower bin. The corresponding aggregate histograms therefore differ only in those adjacent bins.

This is not evidence of a self-pair exclusion or RDF-normalization defect: the trace independently records the directed pairs, removed diagonal pairs, per-frame histograms, MDAnalysis raw counts, volume, and ASE reference. It is also not a basis for relaxing all numerical tolerances. The primary cross-engine numerical fixtures must keep distances safely away from bin edges; the near-edge fixture remains a separate characterization test asserting the exact backend behavior and preserving the trace.

The numerical path is consistent with an upstream implementation constraint: MDAnalysis 2.11.0 documents that its distance-array coordinate inputs are converted internally to `numpy.float32`, while `InterRDF` uses periodic minimum-image distances. The independent ASE calculation evaluates the same MDAnalysis-read coordinates separately, so this fixture distinguishes the backend's periodic distance arithmetic from the reference calculation rather than comparing different source coordinates. See [MDAnalysis 2.11.0 distance-array API](https://docs.mdanalysis.org/2.11.0/documentation_pages/lib/distances.html) and [InterRDF API](https://docs.mdanalysis.org/2.11.0/documentation_pages/analysis/rdf.html).

The A3 tester run on code SHA `6a96cf2e9daaaaddfc9524856ae69bb7fb631ae8` executed 9 real-library nodes: 8 passed and the near-edge node failed before reaching its numeric assertions because the test compared tuple pairs returned by MDAnalysis with list pairs. The production result and the numeric trace were not changed by that failure. This B branch corrects the representation comparison only (tuple-to-tuple); all 5 Å backend-distance and adjacent-bin assertions remain intact. This correction still requires exact-SHA Windows re-execution before the test is marked passed.

### MSD

The calculation path delegates MSD to MDAnalysis `EinsteinMSD`; the pinned chem-scitoolkit diffusion fitter is source-verified at runtime before fitting. The adapter requires an explicit time basis, frame stride, selection, coordinate unit, and explicit wrapped/unwrapped declaration. If wrapped coordinates require `NoJump`, the supported path is restricted to a complete sequential trajectory starting at frame zero with unit stride. Missing or contradictory scientific metadata blocks the operation before derived outputs are created.

The A3 Windows run's controlled EinsteinMSD reference node and the pinned CST 1D/2D/3D fit-window/unit nodes passed. These are controlled numerical tests using the real installed libraries, not a representative experimental/production trajectory sample. They do not establish scientific QC for an arbitrary user dataset.

### QC and interpretation

The MD Analysis Run currently records `qc_status=not_assessed`. A completed parser/analysis call is not a validated scientific conclusion. Missing topology/atom mapping, cell/PBC, units, time basis, wrapping convention, or conflicting Job metadata must remain explicit blockers/warnings; no downstream report may upgrade `not_assessed` to a passed scientific QC state by inference.

## Cross-project Job metadata boundary

PR #16 adds a Job-scoped `job_artifacts` input to Data_analysis and verifies every supplied Artifact ID, registered path, format, SHA-256, semantic role, and `upstream_job_reference`. It parses only files explicitly supplied as members of one Job; it does not scan a project directory or correlate files by name. It reuses the B1 `.ener` reader rather than adding a second energy parser.

The current Computation--pipeline `RealMDDataAnalysisAdapter` was found not to pass the authoritative full Job Artifact membership list; it passes selected `input_artifacts` only. Therefore PR #16's automatic metadata path is not end-to-end reachable until the upstream Job Record contract/adapter is updated (tracked separately by Pipeline task C). Data_analysis must not fabricate missing Job membership.

## Verification records and blockers

- A3 Windows report, exact code SHA `6a96cf2e9daaaaddfc9524856ae69bb7fb631ae8`: [report](https://github.com/Tuzhidingdong/Data_analysis/blob/agent-test-report/003-A3-windows-validation-20261129/docs/qa/003_a3_windows_validation_20261129/A3_REPORT.md), [raw evidence directory](https://github.com/Tuzhidingdong/Data_analysis/tree/agent-test-report/003-A3-windows-validation-20261129/docs/qa/003_a3_windows_validation_20261129).
- A3 results: `test_md_real_numerics.py` 1 failed / 8 passed; targeted identical-self-pair contract test passed; `compileall` passed. Failure was tuple/list representation mismatch. All other numeric nodes, including controlled EinsteinMSD and CST 1D/2D/3D fitting, passed.
- PR #16 exact HEAD `562ac689610387bc5076ec9f0087762056423b7b`: 25 synthetic test nodes are authored, but its hosted runs had no runner/steps/logs; no pytest node is verified executed on that HEAD.
- Evidence Schema count/array correction is on a separate branch and remains unverified by full pytest/schema/compile commands. It is deliberately not modified here pending A's shared-schema ownership decision.

## Required next gates

1. Re-run the corrected A3 near-edge suite on Windows at the new exact B branch HEAD; retain trace and all node states.
2. Run the full MD focused suites and full repository suite with actual runner logs; do not infer success from a no-step Actions run.
3. Run the Data_analysis `.ener` adapter against an already registered real CP2K `.ener` Artifact at exact CST PEP 610 commit; compare all seven fields to the upstream reader and retain the Artifact SHA (do not copy raw data into GitHub).
4. Reuse the existing UCAS-C1 / Job 172158 registered `.ener` Artifact (source SHA above); locate its local Artifact ID by SHA and perform field-by-field adapter comparison. Separately validate registered CP2K 2025.2 `.inp`, `.out`, and motion `.restart` samples, comparing PR #16's metadata extraction with the DFT Reader route where both expose the same field. Add a dedicated restart format ID/detector only after its content signature is supported by real samples.
5. Validate position and force trajectory files separately, including role, units, element order, cell/PBC and SHA provenance; confirm force trajectories never enter RDF/MSD input lineage.
6. Keep Evidence Schema/Builder changes under A's single owner and perform the actual Builder-instance-vs-schema validation on the eventual unified integration branch.

## CP2K 2025.2 default-value audit

The narrow Job metadata parser has documented defaults for fields that CP2K itself defaults. These are tagged `defaulted`, not `extracted`. The MD defaults are applied while parsing a `RUN_TYPE=MD` input; cell and trajectory defaults are scoped to their corresponding `&CELL` and `&TRAJECTORY` sections:

| Field | Parser default | CP2K 2025.2 manual | Status handling |
|---|---|---|---|
| `MOTION/MD/ENSEMBLE` | `NVE` | `NVE` | `ensemble_status=defaulted` |
| `MOTION/MD/TIMESTEP` | `0.5 fs` | `0.5 fs` | `timestep_status=defaulted` |
| `SUBSYS/CELL/PERIODIC` | `XYZ` | `XYZ` | `periodic_status=defaulted` |
| `MOTION/PRINT/TRAJECTORY/FORMAT` | `XMOL` (XYZ with element labels) | `XMOL` | parser treats missing FORMAT as label-bearing, but does not emit a dedicated format-status field |
| `MOTION/PRINT/TRAJECTORY/UNIT` | `angstrom` | `angstrom` | `trajectory_unit_status=defaulted` |
| `MOTION/PRINT/TRAJECTORY/EACH/MD` | `1` | `1` | `trajectory_stride_status=defaulted` |

Authoritative CP2K 2025.2 references:
- [MOTION/MD](https://manual.cp2k.org/cp2k-2025_2-branch/CP2K_INPUT/MOTION/MD.html) documents the NVE and 0.5 fs defaults.
- [FORCE_EVAL/SUBSYS/CELL](https://manual.cp2k.org/cp2k-2025_2-branch/CP2K_INPUT/FORCE_EVAL/SUBSYS/CELL.html) documents the XYZ periodicity default and external cell-file semantics.
- [MOTION/PRINT/TRAJECTORY](https://manual.cp2k.org/cp2k-2025_2-branch/CP2K_INPUT/MOTION/PRINT/TRAJECTORY.html) documents XMOL/XYZ as the default format and Angstrom as the default coordinate unit.
- [MOTION/PRINT/TRAJECTORY/EACH](https://manual.cp2k.org/cp2k-2025_2-branch/CP2K_INPUT/MOTION/PRINT/TRAJECTORY/EACH.html) documents MD stride default 1.

These manual defaults do not establish that a particular Job used them: the associated input, output, trajectory and Job Artifact records remain the source of its provenance. The parser's `defaulted` state must remain visible in every downstream metadata/evidence record. A missing `&CELL` is not converted into an invented cell; a `CELL_FILE_NAME` external-cell declaration remains blocked because external-file parsing is not implemented.

## Additional static-audit findings for PR #16

- The PR #16 Job metadata resolver uses its own narrow `_parse_cp2k_text()` and `_scan_cp2k_output()` paths. These are separate from the PR #11 DFT Reader integrations (`cp2k-input-tools` / `cp2k-output-tools`). Where both paths report the same field (RUN_TYPE, TIMESTEP, ENSEMBLE, CELL, atom identity), they need real-sample cross-validation; passing one parser's synthetic tests does not establish parity.
- The resolver rejects an input `RUN_TYPE` other than MD, rejects an associated output that explicitly reports a non-MD RUN_TYPE, and rejects an explicit input/output ENSEMBLE conflict. Cell, PBC, timestep, trajectory stride and atom element order are cross-checked when corresponding same-Job sources exist.
- It refuses RDF/MSD for variable-cell ensembles, non-XYZ PBC, external `CELL_FILE_NAME` with unresolved external data, force-role trajectories, incomplete/variable embedded XYZ cell/PBC, unstable element order, and unsupported non-Angstrom position units. It does not infer wrapped/unwrapped coordinates; MSD requires a caller declaration.
- The parser currently recognizes motion restart by semantic role / selected format aliases, but `registries/formats.json` has no dedicated `cp2k_restart` content signature. Until a real registered CP2K restart sample and detector exist, restart support is narrow metadata extraction only, not a generally validated format Reader.
- The resolver records an explicit input `TRAJECTORY/FORMAT` but currently uses it only to infer whether labels exist; it does not compare that declaration with the selected same-Job `xyz_trajectory` Artifact or require a verified conversion lineage. In particular, `FORMAT PDB` is treated as label-bearing. This can admit an Artifact/declared-format mismatch unless the Artifact is a documented transformed derivative. PR #16 review comment [7265831038](https://github.com/Tuzhidingdong/Data_analysis/pull/16#issuecomment-7265831038) requests fail-closed format/lineage validation and explicit `XMOL/defaulted` provenance for an omitted format.
- A completed parser call is not scientific QC. The returned AnalysisRun QC remains `not_assessed`; no static-audit finding upgrades sample or scientific validation status.
