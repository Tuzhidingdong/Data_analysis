# Current Module Inventory — Architecture Redesign v2

**Audit date:** 2026-11-09  
**Audited ref:** docs/architecture-redesign-v2  
**Audited commit:** 3c7e4b30ac74a7a041fb3d07717f0099da02fbdd  
**Scope:** repository tree, package metadata, registries, schemas, implementation modules, tests, CI and architecture documentation.  
**Nature of audit:** static source/document inspection through GitHub. No local checkout, runtime test, private research data or instrument fixture was available in this audit.

## 1. Repository snapshot

| Area | Observed inventory | Interpretation |
|---|---:|---|
| Python package modules | 12 implementation modules + package initializer | Existing functional core; not yet a plugin framework |
| Test files | 12 | One test module per major existing capability |
| JSON Schemas | 16 | Good initial contract coverage, but not the full target entity model |
| Format registry | 58 formats: 6 implemented, 35 candidate, 17 planned | Coverage catalog, not a claim of 58 supported formats |
| Reader registry | 38 reader entries: 4 implemented, 31 candidate, 3 available with Python | Candidate does not mean installed or fixture-validated |
| Operation registry | 27 operations: 13 implemented, 14 planned | Registry is descriptive; execution is still direct module/CLI calls |
| Workflow definitions | 1 YAML workflow | Describes intake/parse/analyse sequence; no general DAG runtime identified |
| CI workflows | 1 | Installs dev + EIS extras, runs pytest and compileall |
| Project license | None selected / no LICENSE file in audited tree | Do not distribute or relicense dependencies on an assumed license |

Counts are from the current JSON registries and repository tree at the audited ref. They describe declared inventory, not independent verification of every feature.

## 2. Existing implementation map

| Module | Current responsibility | Current disposition | Migration notes |
|---|---|---|---|
| inventory.py | Bounded file inventory, SHA-256, format detection, JSONL output | **Keep; extract shared contracts later** | Reuse as L1 intake foundation. Separate format detection rules from inventory traversal when the adapter contract is introduced. |
| register.py | Immutable intake copy, artifact record, duplicate linkage, append-only receipt event | **Keep; strengthen** | Preserve byte-for-byte custody behavior. Later connect to canonical Artifact/Relationship/Decision records and transactional failure reporting. |
| tabular.py | Streaming delimited text parsing, normalized CSV, bounded numeric summaries | **Keep; first reference adapter** | Avoid replacing streaming behavior with eager dataframe loading. Make parser output conform to a shared adapter result contract. |
| openreadout.py | Shell-free optional CLI wrapper; JSON/JSONL, return code and partial status | **Keep; generalize carefully** | Strong starting point for a subprocess adapter. Add executable version/capability probing, timeout/diagnostic policy and output hashing at a shared boundary. |
| cache.py | Content-addressed extraction cache and output integrity checks | **Keep; evolve** | Reuse key concepts; extend to task fingerprints and dependency invalidation only after task contracts exist. Cache hit remains separate from scientific approval. |
| evidence.py | Builds compact, modality-aware evidence package | **Keep; refactor behind serializers** | Modality-specific loaders are currently centralized. Preserve output compatibility while moving modality summaries to registered serializers/adapters. |
| battery.py | Battery cycling table metrics | **Keep; specialist adapter later** | Existing deterministic calculations remain baseline. Evaluate cellpy/BEEP/PyProBE only behind an adapter and compare output parity. |
| statistics.py | Streaming grouped descriptive statistics | **Keep; extend only on demand** | Do not introduce inferential statistics without declared design/replicate semantics and explicit operation configuration. |
| xrd.py | XRDML and XY parsing; peak analysis | **Keep; wrap and validate** | Retain existing path as baseline. Specialist reader adoption must be format-variant-specific and compared with trusted exports. |
| xas.py | XDI parsing and XANES normalization | **Keep; wrap and validate** | Preserve current normalization behavior as a reference. Evaluate xraylarch for broader XAFS capability, not as a silent replacement. |
| eis.py | Generic EIS/Gamry DTA parsing, screening metrics, plots and explicit Randles fit | **Keep; adapter pilot** | Do not replace before synthetic and real-file parity. Evaluate impedance.py for fit/DRT capabilities behind an optional adapter. |
| crossmodal.py | Manifest-based evidence linking across modalities | **Keep semantics; refactor dependencies** | Strict explicit key matching is a safety property. It currently imports evidence internals; move to public summary contracts without weakening match rules. |

### Current public execution surface

The package exposes these console scripts:

- da-inventory, da-register, da-tabular, da-evidence
- da-battery-metrics, da-describe
- da-xrd, da-xas, da-eis, da-crossmodal

These are useful user-facing entry points and should remain stable during internal migration. A future unified command may be additive; do not remove or rename existing commands in the first migration.

## 3. Test and validation map

| Test module | Primary scope inferred from test names/source | Evidence level |
|---|---|---|
| test_inventory.py | Signature precedence, ambiguous extensions, hashes, duplicates, symlinks, stable JSONL | Synthetic/unit |
| test_register.py | Exact source-byte preservation, duplicate receipts, protected storage paths | Synthetic/unit |
| test_tabular.py | Header detection, delimiter/decimal behavior, preamble, irregular rows, output safety | Synthetic/unit |
| test_openreadout.py | Optional subprocess wrapper behavior and mocked CLI integration | Wrapper/unit; not vendor-format validation |
| test_cache.py | Key identity, output existence/hash, path and hash validation | Synthetic/unit |
| test_battery.py | Battery cycle metric behavior | Synthetic/unit |
| test_statistics.py | Grouped descriptive summaries | Synthetic/unit |
| test_xrd.py | XRDML/XY parsing and peak calculations | Synthetic fixture; no vendor-supplied instrument sample declared |
| test_xas.py | XDI parsing and XANES normalization | Synthetic fixture; no beamline sample declared |
| test_eis.py | Generic/Gamry parsing, units/sign, metrics, Randles fit, plots | Synthetic fixture; real instrument sample pending |
| test_evidence.py | Evidence-package serialization and bounded summaries | Synthetic/unit |
| test_crossmodal.py | Manifest validation, path containment, exact-key linking and warnings | Synthetic/unit |

The repository README and modality docs explicitly state that no actual researcher dataset is bundled or validated. Therefore the current test map must not be presented as vendor-certified or real-sample validation.

The CI workflow currently specifies Python 3.11, installs .[dev,eis], runs python -m pytest and python -m compileall -q src. The most recent previously inspected Actions run had no runner assignment and no executed steps; this audit does not upgrade that status to pass.

## 4. Dependency and packaging findings

Current pyproject.toml declares Python >=3.10 and no mandatory runtime dependencies. Optional groups:

- dev: pytest, ruff
- tabular: pandas, openpyxl
- spectroscopy: numpy, scipy, lmfit, pybaselines, ramanspy
- materials: ase, pymatgen
- microscopy: tifffile, scikit-image
- eis: numpy, scipy, matplotlib

Findings:

1. The stdlib-first base is a good design choice; keep it.
2. spectroscopy and eis overlap in NumPy/SciPy requirements. This is not necessarily harmful, but dependency groups need a documented capability matrix and tested version bounds.
3. The registry lists many optional readers that are not declared as installable extras in this project. This is acceptable while they remain candidates, but the registry must distinguish candidate upstream, extra defined here, installed, and validated.
4. No lockfile or compatibility matrix was identified in the audited tree. Avoid claiming reproducible dependency resolution until a supported lock/constraints strategy exists.
5. No license is selected. Keep this an explicit owner decision; do not add a license by assumption.

## 5. Architectural gaps confirmed by source inventory

### G1 — Registries are not yet executable plugin registries

The JSON registries describe formats, readers and operations. The package does not yet expose a shared plugin loader or Python entry-point group. Routing remains implemented in modality modules and CLI branches. This is the highest-priority structural gap.

### G2 — No shared adapter / operation / task result contracts

Existing modules return dictionaries with module-specific keys. There is no common typed contract for capability checks, parse status, assurance, outputs, warnings, source locators, software identity and output hashes. This causes integration logic to accumulate in evidence and cross-modal code.

### G3 — Canonical model is only partially schema-backed

Schemas exist for Artifact, Dataset, Observation, AnalysisRun and Decision, plus modality reports and evidence. The target architecture also requires explicit schemas/contracts for Sample, Experiment/MeasurementRun, Condition, Relationship, WorkflowRun and TaskRun. Do not create all entities blindly; define the minimal v1 semantics and migration rules first.

### G4 — No general workflow runtime

The YAML workflow and cache are foundations, not a DAG engine. There is no demonstrated task graph validation, state machine, resume/retry policy, dependency-aware stale propagation or task-level cache orchestration.

### G5 — Shared utilities and cross-module dependencies need cleanup

Several modules independently implement SHA-256 helpers, output-directory safety checks, JSON writing and source metadata. crossmodal.py imports private helpers from evidence.py. Centralize only stable mechanics in a small core; avoid a premature utils.py dumping ground.

### G6 — Validation evidence is uneven

Synthetic tests cover important code paths, but there are no declared private real-sample fixtures, public reference fixtures or per-format assurance records. “Implemented” must remain distinct from “sample validated”.

### G7 — Broad format catalog can overstate perceived coverage

The 58-format catalog is useful as a roadmap. The UI/CLI and docs must always display implementation status and assurance, never flatten candidate/planned entries into supported formats.

## 6. Recommended module disposition

- **Preserve as core:** inventory, register, cache, tabular, evidence, crossmodal semantics.
- **Preserve as modality implementations behind adapters:** battery, statistics, XRD, XAS, EIS.
- **Preserve as external-process foundation:** OpenReadout wrapper.
- **Introduce incrementally:** contracts, capability registry, adapter loader, operation registry execution, task runner, workflow state.
- **Do not introduce yet:** distributed workers, service mesh, remote job queue, full database server, broad mandatory dependencies, automatic sample identity inference.

## 7. Audit limitations

This is a static repository audit. It does not establish:
- whether every declared registry entry is accurate against upstream package releases;
- whether every function passes its tests on a clean environment;
- whether CI is currently green;
- compatibility with every vendor software/version;
- scientific validity of any model fit, normalization or metric on real samples.

Those require separate runtime, upstream due-diligence and representative-data validation gates.
