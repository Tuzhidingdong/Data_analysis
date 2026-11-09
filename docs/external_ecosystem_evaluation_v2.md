# External Ecosystem Evaluation Matrix

- Date: 2026-11-09
- Parent design: [Architecture Redesign v2](architecture_redesign_v2.md)
- Status: shortlist for technical due diligence; not an approval to install, vendor, copy or redistribute code.

## Evaluation rules

Repository popularity is not a compatibility guarantee. Star counts are intentionally omitted because they change and are weak proxies for scientific correctness. Before integration, inspect the exact upstream release/tag, license file, dependency licenses, supported Python versions, API documentation, test suite, release history and representative fixture behavior.

Ratings below are qualitative design judgments, not benchmark results:
- **High**: strong candidate for a focused proof of concept.
- **Medium**: useful candidate; scope/compatibility must be verified.
- **Reference only**: borrow architecture or concepts, not a runtime dependency yet.

## Shortlist

| Project | Domain | Candidate capability | Proposed use in Data_analysis | Preliminary fit | Key validation questions |
|---|---|---|---|---|---|
| [impedance.py](https://github.com/ECSHackWeek/impedance.py) | EIS | impedance spectra, circuit fitting, plotting and validation workflows | primary candidate for standard EIS backend | High | supported circuits, weighting, KK implementation/version, initial-guess behavior, output parameter uncertainties, current Python compatibility |
| [PyEIS](https://github.com/kbknudsen/PyEIS) | EIS | equivalent-circuit analysis and related impedance methods | optional alternative for specific capabilities | Medium | release/maintenance state, API stability, dependency compatibility, method definitions and fixture agreement |
| [pyDRTtools](https://github.com/ciuccislab/pyDRTtools) | EIS/DRT | regularized DRT analysis | optional DRT backend | Medium | exact license, API/CLI, regularization selection, uncertainty semantics, synthetic and reference validation |
| [xraylarch](https://github.com/xraypy/xraylarch) | XAS | XAS/XANES/EXAFS processing and analysis | preferred XAS backend candidate | High | XDI/Athena support, batch API, parameter reproducibility, metadata preservation, optional GUI dependencies |
| [NOMAD Measurements](https://github.com/FAIRmat-NFDI/nomad-measurements) | Instrument parsing | vendor measurement format parsers | evaluate parser-by-parser for XRD and other instrument data | High | exact supported format/version, parser dependencies, metadata completeness, how to invoke outside NOMAD |
| [xrayutilities](https://github.com/dkriegner/xrayutilities) | XRD/X-ray | diffraction, reciprocal-space and detector-related calculations | optional specialized numerical backend | Medium | task-specific fit, raw format coverage, calibration requirements, current API |
| [pymatgen](https://github.com/materialsproject/pymatgen) | Materials science | structures, phase diagrams and materials analysis | optional structure/material analysis backend | High for matching tasks | avoid conflating structure analysis with raw instrument parsing; verify data assumptions |
| [cellpy](https://github.com/jepegit/cellpy) | Battery cycling | battery cycler data import and analysis | battery adapter candidate | High | exact instrument formats, channel/step semantics, cycle segmentation, maintenance and export behavior |
| [BEEP](https://github.com/boegel/beep) | Battery cycling | battery cycling data processing and features | evaluate against actual cell formats | Medium | current upstream and maintenance, supported cyclers, pipeline assumptions, data licensing |
| [PyProBE](https://github.com/robertslab/pyprobe) | Battery cycling | battery data processing/analysis | evaluate as alternative backend | Medium | current repository identity/status, supported inputs, API and validation data |
| [ixdat](https://github.com/ixdat/ixdat) | Electrochemistry | electrochemical data objects and instrument workflows | evaluate for compatible techniques/formats | Medium | supported instruments, canonical model fit, export/provenance, API stability |
| [yadg](https://github.com/echemdb/yadg) | Electrochemistry | data gathering/conversion from instrument files | evaluate as reader/conversion route | Medium | current supported file list, format/version coverage, conversion fidelity and schema |
| [Pint](https://github.com/hgrecco/pint) | Units | unit parsing and conversion | shared unit-service implementation | High | custom unit registry policy, ambiguous electrochemical units, serialization and deterministic conversions |
| [xarray](https://github.com/pydata/xarray) | Multidimensional data | labeled dimensions and coordinates | optional array representation | High for multidimensional datasets | file-backed/lazy behavior, storage choice, metadata round-trip |
| [h5py](https://github.com/h5py/h5py) | Scientific containers | HDF5 read/write | optional low-level container adapter | High | vendor-specific HDF5 conventions, chunking, metadata and large-file handling |
| [pynxtools](https://github.com/FAIRmat-NFDI/pynxtools) | NeXus | NeXus application definitions and parsing | optional standard-aware parser | Medium | application definition coverage, file validation and conversion semantics |
| [AiiDA](https://github.com/aiidateam/aiida-core) | Workflow/provenance | graph-based provenance and computational workflow execution | architecture reference; no direct dependency planned | Reference only | operational/database overhead exceeds current local-first need |
| [NOMAD](https://github.com/FAIRmat-NFDI/nomad) | Scientific data platform | parser/plugin/schema/data platform architecture | architecture reference; selective parser reuse | Reference only | platform coupling and deployment cost |

## Required due-diligence record

For each candidate that reaches proof-of-concept, add a record with:

```yaml
project: upstream/repository
checked_at: YYYY-MM-DD
checked_ref: tag-or-commit-sha
license:
  declared: SPDX-or-unknown
  license_file_url: https://...
  transitive_review: pending
maintenance:
  latest_release: unknown
  latest_release_date: unknown
  recent_commit_date: unknown
  archived: false
compatibility:
  python: []
  operating_systems: []
  dependency_constraints: []
capabilities:
  formats: []
  operations: []
  metadata_preservation: unknown
  provenance_support: unknown
integration:
  mode: python_api | cli | subprocess | file_exchange
  optional_extra: null
  adapter_contract_version: null
validation:
  synthetic: not_run
  public_reference: not_run
  private_real_sample: not_run
decision: investigate | prototype | adopt | reject | defer
limitations: []
```

Do not fill unknown fields from memory or marketing pages. Link evidence for each nontrivial claim.

## Pilot comparison protocol

### EIS pilot

Compare the current in-repository EIS implementation with impedance.py on:
1. ideal synthetic Randles RC and CPE spectra;
2. noisy spectra with known generation parameters;
3. spectra with nonuniform frequency spacing and duplicate/missing points;
4. at least one public/reference spectrum with published or independently reproduced fit;
5. private instrument export(s), when available.

Compare input parsing separately from numerical analysis. Use identical input arrays, frequency units, imaginary-sign convention, circuit topology, initial parameters, weighting and bounds. Compare residual definitions, convergence, parameter estimates, uncertainty calculation and failure reporting. A numerically different result is not automatically wrong; document method differences.

### XAS pilot

Use an openly redistributable XDI/reference spectrum. Compare normalization windows and edge-step settings explicitly. Verify that output arrays, metadata, normalization parameters and source locators can be recovered from the AnalysisRun.

### XRD pilot

Choose one specific instrument format/version first. Compare parser output against vendor-neutral export from the same acquisition. Confirm axis units, intensity values, scan metadata, detector/sample geometry where present, and multi-scan handling. Only then select a downstream analysis library.

### Battery pilot

Select one instrument/export format from actual user projects. Compare cycle/step segmentation, charge/discharge assignment, capacity units, time base and channel identity against vendor software exports or an independently reviewed reference. Do not assume a cycle definition from row order alone.

## Adoption decision template

A dependency is accepted only if all are true:

- license and attribution obligations are compatible with the repository's chosen license and intended distribution;
- supported Python/runtime versions fit the project;
- API/CLI can be wrapped without coupling core models to vendor-specific classes;
- input and output can be traced to immutable source artifacts;
- a minimal fixture passes contract and numerical regression tests;
- known limitations are documented;
- optional dependency installation does not burden unrelated users;
- a fallback or explicit unsupported state exists.

Otherwise keep the project as a documented candidate, or reject/defer it. Never copy code into the repository as a shortcut around an incompatible or unclear license.
