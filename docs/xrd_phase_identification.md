# XRD phase identification: local CIF references and theoretical patterns

This document describes the Phase 0 XRD reference-data boundary. It introduces a
read-only local CIF index and an optional pymatgen theoretical powder-diffraction
backend. These facilities provide candidate references for later matching; they
do not replace expert review or establish a confirmed phase by themselves.

## 1. Local CIF library specification

### Explicit source selection

Callers must provide either an explicit `cif_dir` or an explicit sequence of
`cif_files`. There is no default database location, no search from the process
working directory, and no implicit network/database download. Directory mode
recursively discovers files whose suffix is `.cif` (case-insensitive). File-list
mode indexes only the supplied entries.

The indexer treats every CIF as a read-only source. It does not rewrite CIF text,
normalize line endings, create sidecar files, store an index in the source tree,
or modify file timestamps intentionally. Each record contains:

| Field | Meaning |
|---|---|
| `cif_id` | Stable file-derived identifier combining the stem and a SHA-256 prefix |
| `path` | Resolved path to the source file |
| `sha256` | SHA-256 digest of the exact source bytes |
| `formula` | Formula available from the CIF or a successfully parsed structure |
| `elements` | Sorted unique element symbols |
| `space_group` | Space-group symbol when present or parsed |
| `source_tag` | Optional caller-supplied provenance label |

When pymatgen is available, a successful `Structure.from_file` parse can supply
composition and space-group metadata. When the dependency is unavailable or the
structure parser rejects a file, the indexer falls back to a limited text-header
reader for formula, atom-site element symbols, and space-group tags. The fallback
never claims to have parsed atomic coordinates or reconstructed a structure.
Unknown metadata remains `null` or empty rather than being inferred.

### Element-constraint semantics

`include_elements` is an inclusion requirement: every requested element must occur
in the indexed record. `allowed_elements` is a strict chemical-system constraint:
all elements in a candidate CIF must belong to the allowed set. Records with no
known element set are excluded under this strict constraint. `exclude_elements`
removes any record containing at least one excluded element. Filters are applied
to parsed element symbols, not formula substrings.

The returned `CifLibraryIndex` and `CifRecord` dataclasses are immutable. Their
`to_dict()` methods expose standard JSON-compatible dictionaries and lists for
serialization or later adaptation to the XRD subsystem protocols.

## 2. Theoretical powder-pattern simulation

The optional backend imports `pymatgen.core.Structure` and
`pymatgen.analysis.diffraction.xrd.XRDCalculator` only when simulation is called.
If pymatgen is unavailable, it returns a machine-readable `BLOCKED` result with
`reason_code: tool_unavailable`, `dependency: pymatgen`, and
`install_extra: materials`.

The radiation wavelength is a mandatory scientific input. Callers must supply
`wavelength_angstrom` explicitly; the backend does not silently assume Cu K-alpha
(or any other source). The caller also specifies the inclusive 2-theta range.
The result includes the source CIF SHA-256, pymatgen version, lattice parameters
(`a`, `b`, `c`, `alpha`, `beta`, `gamma`, `volume`), and normalized theoretical
peak rows containing `two_theta_deg`, `d_spacing_angstrom`,
`relative_intensity`, and `hkls`.

Relative intensity is scaled so the strongest returned theoretical line is 100.
Theoretical intensities depend on the structure model, wavelength, and calculator
settings. They are reference calculations, not measured intensities and not a
substitute for refinement.

## 3. Peak matching and interpretation boundary

`match_experimental_peaks` compares experimental peak positions with calculated
lines using a caller-visible 2-theta tolerance. An optional relative d-spacing
tolerance can be applied as an additional condition. Assignment is one-to-one:
one experimental peak cannot explain multiple theoretical lines. Each calculated
line receives a matched/unmatched state and, when matched, a signed
`delta_two_theta_deg` defined as experimental minus theoretical position.

Coverage is the fraction of theoretical lines assigned to experimental peaks.
The result separately lists experimental `unmatched_peaks`, which are important
for detecting extra reflections, impurities, unmodelled phases, artefacts, or
measurement/metadata problems. A good coverage value is only candidate-match
evidence. It must not be labelled “confirmed phase” without additional scientific
review, checks for unexplained reflections, and appropriate validation/refinement.

## 4. DARA integration (reserved)

This section is reserved for the future DARA-assisted phase-identification
workflow. No DARA model, service, API, or automated phase-confirmation behavior is
implemented by this Phase 0B change.