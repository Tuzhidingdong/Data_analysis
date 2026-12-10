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
