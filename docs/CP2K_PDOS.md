# CP2K projected density of states (PDOS)

## Supported source layouts

The built-in `cp2k-pdos-native` reader handles two documented CP2K `.pdos` layouts without invoking an external executable:

1. **State-resolved output** uses a header such as `MO Energy[a.u.] Occupation Total s p d`. Each row is one molecular orbital. The MO energy and occupation are kept as state metadata; `Total` and the orbital columns are discrete Löwdin projection weights (dimensionless). This form is plotted as points, not interpolated into a continuous DOS.
2. **Broadened curve output** (the CP2K 2026.2+ `&DFT%PRINT%DOS%CURVE` interface) uses a header such as `Energy[eV] total s p d`. Each row is an energy-grid sample; the curve is plotted on that original grid. CP2K's per-kind/list `total` is not the total DOS of the whole system.

A file is accepted by its PDOS content header, not just by the `.pdos` extension. Unknown or missing energy units are retained as unknown in the Reader result; they are never assumed to be eV. Plotting requires an explicitly supported eV or Hartree energy unit. Hartree energies are converted to eV. For broadened curves the density axis is scaled reciprocally, so states/Hartree becomes states/eV; state-resolved projection weights remain dimensionless.

## Scope, spin and energy references

The Reader preserves the original column names and one-based source column numbers. It records source SHA-256, source line spans, file name, spin token (`ALPHA`/`BETA` where declared), CP2K atomic-kind label/index (for `k1`, `k2`, …) or atom-list index/count (for `list1`, …), Fermi/HOCO values and the declared curve energy-zero label. Unknown spin or scope is not inferred from the atomic-kind name.

Energy-axis handling is deliberately conservative:

- State-resolved MO eigenvalues are absolute Kohn–Sham energies in their source unit.
- A curve explicitly declaring FERMI (including `AUTO -> FERMI`) is converted/retained as (E-E_F).
- A curve declaring ABSOLUTE remains on its absolute Kohn–Sham axis.
- HOCO-relative and otherwise unrecognized curve zeros remain explicitly identified as source-relative/unknown. A Fermi line can be shown only when the source Fermi and HOCO metadata determine its position.
- Multiple files are combined only when their variant, projection units and energy reference can be reconciled. The operation refuses mixed state-resolved and broadened curves, missing requested projection columns, unknown spin when a spin filter is requested, or incompatible/unknown energy references. It does not imply vacuum or electrostatic-potential alignment between separate calculations.

A shell selector such as `--projection p` selects all source columns beginning with that shell (for example `py`, `pz`, `px`). Exact source labels can also be selected. The source columns are never silently re-mapped.

## Installation

The native PDOS reader uses the Python standard library. For the plotting operation, install the project's existing optional plotting extra:

    python -m pip install -e ".[dev,plotting]"

The figure path uses the same Matplotlib (>=3.8) and Pillow (>=10) dependencies as the existing Figure Engine. The built-in reader does not require pymatgen or cp2k-output-tools. The separate `dft` extra remains available for the project's other CP2K routes:

    python -m pip install -e ".[dev,dft,plotting]"

The package metadata declares Python >=3.10. The dedicated Windows Actions job exercises the PDOS Reader/plot path on Python 3.12; local CP2K builds, their version and the source file's origin are not inferred by this adapter. Use the same environment and pin set recorded in the CI run when reproducing a validated environment.

## Register source files and create a plot

Register original CP2K PDOS source files with the normal Artifact intake path. Do not replace them with a screenshot, processed TIFF, spreadsheet or an externally broadened table:

    da-register --project-root ./research_project --input ./cp2k_output --source-class computational_output

Inspect the registered IDs in the returned intake manifest, then pass one or more PDOS Artifact IDs to the DFT command:

    da-dft pdos-plot --project-root ./research_project --artifact-id ART-... --projection d --projection p --spin ALPHA --energy-reference auto --export-mode draft

Repeat `--artifact-id` to compare several source files. Repeat `--projection` to select more than one source channel. `--spin` accepts ALPHA or BETA and can be repeated; unknown spin is not filtered by guessing. `--energy-reference` accepts `auto`, `absolute`, or `E_minus_Efermi`. `auto` chooses a common supported reference or refuses an unsafe combination. A deliberate full-width figure requires `--width-class full --width-reason "<scientific/layout reason>"`.

## Outputs and quality boundary

The operation writes under `data/derived/dft/cp2k_pdos/<run-stamp>/` and registers all persisted outputs in the existing Artifact Store:

- `normalized_pdos.json`: numeric arrays, units, energy reference, projection columns, spin/kind/list scope and source locators.
- `cp2k_pdos.png` and `cp2k_pdos.svg`: the project's required paired raster/vector outputs (sRGB/DPI/physical-size-validated PNG and editable-text SVG). The general Figure Engine default remains TIFF+SVG; this PDOS operation explicitly selects the PNG+SVG pair required by Issue #27.
- `figure_manifest.json`: source Artifact IDs/hashes, selected columns, alignment decision, style hash, canvas, output hashes and Preflight summary.
- `preflight_report.json`: the complete Figure Engine integrity/layout report.
- A persisted DFT Analysis Run and append-only registry event containing input/output Artifact IDs and hashes, operation/parser versions, parameters, software, units, warnings and source locators.

All derived files link to the original registered Artifact IDs as parents. The operation does not modify or copy over source bytes. Parse success and Figure Preflight success are not scientific-QC approval: the Analysis Run keeps QC as `not_assessed`. SCF convergence, k-point adequacy, functional/basis suitability, projection interpretation and energy alignment between different electrostatic references remain the researcher's responsibility.

## Validation status

The test suite covers both source layouts and the native Reader-to-Artifact-to-figure workflow with deterministic fixtures, plus malformed columns, non-finite values, descending curve grids, missing units and appended data blocks. Those fixtures validate parser contracts and code paths; they are not real-sample, CP2K-vendor or scientific-reference validation. Record real-sample acceptance separately with the exact CP2K version, raw source SHA-256 and an identified trusted reference.
