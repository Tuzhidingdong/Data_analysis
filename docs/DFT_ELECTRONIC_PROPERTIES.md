# DFT electronic-property operations

These operations consume only SHA-verified registered Artifacts and persist results
under the existing data/derived tree. Every output is registered in the Artifact
Store, records all parent Artifact IDs and SHA-256 values, and is linked to an
Analysis Run. No structure name, molecule name, job identifier or local data path
is embedded in production logic.

## Three-body charge-density difference

Call run_dft_operation("dft.cube.cdd", ...) with three registered gaussian_cube
Artifact IDs in complex_ab, fragment_a, fragment_b order, or provide the three
named artifact_id parameters. All inputs must explicitly declare
field_quantity="electron_density" and a supported field_unit (e/angstrom^3
or e/bohr^3). Density units are normalized to electrons per cubic angstrom.

The operation validates dimensions, origin, voxel step vectors and derived cell
vectors before arithmetic. It never interpolates or regrids. axis is x, y or z
(default z), and tolerance is an absolute angstrom tolerance (default 1e-8).

Outputs are:
- cdd.cube: native Gaussian Cube with the AB geometry/header and the difference
  field in e/angstrom^3;
- cdd_planar_average.csv: selected physical coordinate, plane-integrated
  density (e/angstrom) and forward cumulative charge transfer (e);
- cdd_summary.json: grid validation, signed/net integral, accumulation and
  depletion extrema, input hashes and derived-file hashes.

The planar profile integrates the transverse plane at each grid index. Its
cumulative transfer multiplies each plane integral by the normal voxel spacing;
the final sum therefore uses the same voxel-sum quadrature as the 3D integral.

## Spin-resolved d-band center

Call run_dft_operation("dft.pdos.d_band_center", ...) with one or more registered
cp2k_pdos Artifact IDs. Each source must have verified ground-state task-family
evidence and either an explicit Fermi energy or a declared Fermi-zeroed energy axis.
Optional group_label and scope filters restrict aggregation.

sigma_ev (default 0.1) is the Gaussian standard deviation in eV. Supply both
e_min_ev and e_max_ev for a relative-to-Fermi integration window; omit both
to use the detected full range. grid_step_ev controls numerical quadrature
(default 0.01). The JSON reports alpha, beta, unpolarized and combined centers,
second-moment widths, d-projection occupations, input scope/spin and SHA lineage.
pdos_broadened.csv contains the exact exported energy and per-source d-projection
curves.

## Bader electron-density hard gate

The existing dft.charge.bader operation now requires
field_quantity="electron_density", bader_eligible=true, an explicit density
unit, and a whole-volume integral consistent with the expected valence-electron
count. Supply expected_valence_electrons directly, or provide expected_atoms
plus a valence_electrons element map. The default relative tolerance is
electron_count_relative_tolerance=0.02.

total_charge_density and Cube artifacts identified as TOT_DENSITY_CUBE are
rejected before calling Multiwfn. A near-zero integrated field is also rejected.
An optional core_density_cube_artifact_id is reserved for an explicitly
registered field_quantity="core_density" reference. The original Bader
algorithm and output validation remain delegated to the existing backend.


## Frozen-geometry Fukui functions

Call run_dft_operation("dft.fukui.analysis", ...) with the frozen
electronic_properties_handoff.v1.0.0 state keys neutral_n,
cation_n_minus_1 and/or anion_n_plus_1. The Cube mode requires the neutral
state plus at least one charged state. All supplied fields must be registered
Gaussian Cube Artifacts with field_quantity="electron_density"; an explicitly
identified TOT_DENSITY_CUBE or total_charge_density is rejected. Unit conversion
uses the declared density unit and the inherited Cube grid gate compares the
origin, three voxel vectors and voxel dimensions without interpolation.

The real-space definitions are f+(r)=rho(N+1)-rho(N),
f-(r)=rho(N)-rho(N-1), and, when all states are supplied,
f0(r)=0.5*(f+(r)+f-(r)). Outputs are native Gaussian Cubes named
fukui_plus.cube, fukui_minus.cube and optionally fukui_zero.cube.
Non-periodic WAVELET boundary leakage metadata above
boundary_charge_leakage_threshold (default 1e-3 e) is recorded in
boundary_charge_leakage_warnings; it is not silently discarded.

For condensed functions, each fukui_states entry may additionally contain
atom_charges (or charges), a registered artifact_id and a population_method.
CP2K-native data identifies population_method="cp2k_hirshfeld". External
population tables must declare validated=true and be backed by registered
source_artifact_ids. Atom indices and element sequences must match exactly.
The required sign convention is q_k=Z_k-N_elec:
f_k+=q_k(N)-q_k(N+1), f_k-=q_k(N-1)-q_k(N), and
f_k0=0.5*(f_k++f_k-). Outputs are condensed_fukui.csv and
fukui_summary.json with deterministic Top-site ordering.

## CP2K GTH Molden audit and bond orders

The pure-Python validate_cp2k_gth_molden(path, ...) audit parses [Atoms]
(including the standard [Atoms] Angs header) and [MO] Occup records. Supply
the handoff molden.pseudopotential_family and molden.effective_core_charges
map to reconcile each element's GTH q value. The occupied-MO sum is checked
against expected_total_valence_electrons (or the reconciled sum of effective
core charges less molecular_charge) using electron_count_tolerance (default
0.05 e). A mismatch is reported as electron_count_mismatch.

Call run_dft_operation("dft.multiwfn.bond_order", ...) with a registered
.molden Artifact and its handoff molden.path/sha256 metadata. Multiwfn is run
in batch mode for Mayer and Fuzzy bond orders. Pass atom_pairs for a
specific list, or bond_order_threshold to select all parsed pairs. Outputs
are bond_orders.csv and bond_orders_summary.json, both registered with
the input Molden SHA-256 lineage. CM5/ADCH tables, when supplied, are checked
for exact atom identity and total-charge conservation (default tolerance
0.05 e). This bond-order operation does not claim to calculate CM5/ADCH
charges: when a request flag is set but no corresponding table is supplied,
the JSON explicitly records "not_generated_by_bond_order_operation" and
the GTH trust status; no charge values are fabricated. For GTH valence-only Molden data,
cm5_adch_trust_status="UNVERIFIED_GTH_VALENCE_ONLY" and the recommended
primary charge method is CP2K native &HIRSHFELD; Multiwfn is used for bond
orders and ESP rather than silently trusted for CM5/ADCH.
