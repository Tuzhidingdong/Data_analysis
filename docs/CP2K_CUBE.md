# Gaussian Cube volumetric fields and planar slices

## Scope and integration boundary

This implementation is deliberately isolated to four new files:

- \`src/data_analysis/cp2k_cube.py\`
- \`src/data_analysis/dft_cube_slice.py\`
- \`tests/test_cp2k_cube.py\`
- \`docs/CP2K_CUBE.md\`

It does not alter the shared DFT reader router, operation registry, CLI, Pipeline API, Artifact Store, Figure Engine, CI workflow, or existing reader registrations. The integration owner must connect the module APIs at the points listed below. This preserves the non-overlapping boundary while PRs #25, #31 and #32 are independently reviewed.

No new dependency is added. The repository already declares ASE in the optional \`materials\` extra (\`ase>=3.22\`), NumPy is part of that stack, and Matplotlib/Pillow are declared by the optional \`plotting\` extra. The parser checks the actual installed ASE version and the callable \`ase.io.cube.read_cube\` API at runtime; it does not assume a specific installed ASE version.

## Reused reader and data contract

The scalar field is parsed by ASE's public \`ase.io.cube.read_cube(file_obj, read_data=True, ...)\` API. Its documented result contains:

- \`atoms\`: ASE \`Atoms\` structure;
- \`data\`: the complete \`(Nx, Ny, Nz)\` NumPy field array;
- \`origin\`: the volumetric grid origin;
- \`spacing\`: all three voxel vectors as a \(3\times3\) matrix.

ASE also applies the documented \`castep2cube\` duplicate-boundary convention when requested/detected. This module passes \`program="castep"\` when its bounded header inspection identifies that marker, and records the resulting shape convention in metadata. See the [ASE Cube reader documentation](https://ase-lib.org/ase/io/formatoptions.html#cube) and [reader source](https://gitlab.com/ase/ase/-/blob/master/ase/io/cube.py).

A small read-only header pass is used only to bound the input, retain the source convention, validate dataset routing, and map ASE's output axes back to their corresponding voxel vectors. It does not parse the numeric field payload. The actual voxel values always come from ASE.

### Coordinate units

The three grid-count signs are checked together. The common Gaussian Cube storage convention uses Bohr coordinates; positive counts therefore use Bohr by default. Negative grid counts are not treated as a universal unit flag: producer conventions differ, and the Gaussian Cube community specification describes the stored geometry in Bohr while other Cube dialects use sign flags.

- positive counts: source origin, atom coordinates and voxel vectors are interpreted as Bohr by default and normalized to Å;
- negative counts: the caller must explicitly set `coordinate_unit_override="bohr"` or `"angstrom"`. The module normalizes the signed counts only in a temporary stream for ASE, converting only the header coordinates when the explicit unit is Å. The original source is never rewritten;
- mixed positive/negative grid-count signs are rejected.

The source signs, raw origin and raw voxel vectors are retained independently from normalized Å coordinates. When an override is needed, the metadata records `coordinate_unit_basis="explicit_caller_override"` and the result carries a warning. This avoids deriving a physical unit from a writer-specific sign convention. See the non-official [H5Cube community specification](https://h5cube-spec.readthedocs.io/en/latest/cubeformat.html) for the Cube header/NVAL/DSET_IDS layout and the [Gaussian cubegen manual](https://bohr.chem.gac.edu/docs/g03man/g_ur/u_cubegen.htm) for the unit flag used in Cube card input.

### Dataset scope and data ordering

ASE's Cube reader supports loop-order annotations and returns the field in its normalized XYZ array order. The adapter records the axis permutation and reorders the three ASE spacing vectors to match the array axes.

Multi-dataset files are not silently truncated to the first field. A negative atom-count record with more than one dataset label is rejected as \`unsupported_format\`. A single explicitly labelled dataset is retained. Malformed/incomplete dataset-label records fail during header validation.

## Public APIs

### Read and persist a registered Cube Artifact

\`\`\`python
from data_analysis.cp2k_cube import read_cube_artifact

result = read_cube_artifact(
    project_root=r"D:\\\\analysis-project",
    source_artifact_id="ART-...",
    # Supply field identity only from explicit source/project metadata:
    field_role=None,  # remains "unknown"
    field_name=None,
    field_unit=None,
    # For negative grid counts only: explicitly set "bohr" or "angstrom".
    coordinate_unit_override=None,
)
print(result)
\`\`\`

The source Artifact is opened through the existing SHA-verifying, read-only resolver. On success, two derived Artifacts are registered:

1. a memory-mappable \`.npy\` file containing the full 3D ndarray;
2. a compact JSON metadata file containing geometry, atom data, field identity, limits, source SHA and the volume Artifact ID/SHA.

The output paths are under \`data/derived/cube_volumes/\`. The existing Artifact Store records parent Artifact IDs, SHA-256, parser/software versions, warnings and limitations. A DFT Analysis Run is persisted with scientific QC explicitly \`not_assessed\`.

The normal JSON result contains only dimensions, geometry, Artifact IDs and file references; the full ndarray is never embedded in an Artifact or Analysis Run JSON summary.

For a non-project parser-only workflow, \`parse_cube_file(path, ...)\` returns a \`CubeVolume\` with \`values\` in memory and compact metadata. \`persist_cube_volume(volume, output_dir)\` writes a standalone NPY plus JSON pair without creating Artifact records.

### Extract a slice from a volume

\`\`\`python
from data_analysis.dft_cube_slice import extract_cube_slice

selected = extract_cube_slice(
    values,
    metadata,
    axis="z",
    index=20,
)
# Or select the closest available plane by its signed physical coordinate:
selected = extract_cube_slice(
    values,
    metadata,
    axis="z",
    coordinate_angstrom=4.2,
)
\`\`\`

Exactly one of \`index\` or \`coordinate_angstrom\` is required. An axis can be \`"x"\`, \`"y"\`, \`"z"\` or integer \`0\`, \`1\`, \`2\`.

For a skewed voxel basis, an index along one axis does not in general identify a constant Cartesian-X/Y/Z plane. The implementation defines the selected plane using the normal to the other two voxel vectors; the physical coordinate is the signed projection \(r\cdot n\) in Å. The plotted in-plane coordinate grid is computed from the real voxel vectors, not from an orthogonal \`imshow(extent=...)\` approximation. The field plane is rendered with \`pcolormesh\`.


### Reproducible synthetic read → file-backed volume → slice

The following self-contained example uses a generated 2×2×2 Cube fixture. It does not need a project database or user data. It prints the actual ASE version, full-volume geometry/storage identity and the selected slice values/coordinates.

```python
from pathlib import Path
import hashlib
import tempfile

import numpy as np

from data_analysis.cp2k_cube import parse_cube_file, persist_cube_volume
from data_analysis.dft_cube_slice import extract_cube_slice

with tempfile.TemporaryDirectory() as temporary:
    root = Path(temporary)
    cube_path = root / "synthetic.cube"
    cube_path.write_text(
        "synthetic 2x2x2 scalar field\n"
        "field identity intentionally unspecified\n"
        "1 0 0 0 0\n"
        "2 1 0 0\n"
        "2 0 1 0\n"
        "2 0 0 1\n"
        "1 0 0 0 0\n"
        "0 1 2 3 4 5 6 7\n",
        encoding="ascii",
    )
    volume = parse_cube_file(cube_path)
    persisted = persist_cube_volume(volume, root / "derived")
    values_path = Path(persisted["values_path"])
    values = np.load(values_path, mmap_mode="r", allow_pickle=False)
    selected = extract_cube_slice(values, persisted["metadata"], axis="z", index=1)
    print({
        "ase_version": persisted["metadata"]["parser"]["software_version"],
        "shape": list(values.shape),
        "dtype": str(values.dtype),
        "finite_value_count": int(np.isfinite(values).sum()),
        "npy_size_bytes": values_path.stat().st_size,
        "npy_sha256": hashlib.sha256(values_path.read_bytes()).hexdigest(),
        "origin_angstrom": persisted["metadata"]["origin_angstrom"],
        "voxel_vectors_angstrom": persisted["metadata"]["voxel_vectors_angstrom"],
        "slice_axis": selected["axis"],
        "slice_index": selected["index"],
        "slice_coordinate_angstrom": selected["selected_coordinate_angstrom"],
        "slice_values": selected["values"].tolist(),
        "slice_x_angstrom": selected["x_coordinates_angstrom"].tolist(),
        "slice_y_angstrom": selected["y_coordinates_angstrom"].tolist(),
    })
```

For this fixture the grid origin is `(0, 0, 0) Å`, each voxel vector is one Bohr (`0.529177210903 Å`) along its axis, the stored field has shape `(2, 2, 2)` and eight finite values, and the `Z=1` slice contains `[[1, 5], [3, 7]]` at `0.529177210903 Å`. The script reports the installed ASE version rather than assuming one.
### Artifact-to-figure operation core

\`\`\`python
from data_analysis.dft_cube_slice import plot_cube_slice

result = plot_cube_slice(
    project_root=r"D:\\\\analysis-project",
    volume_artifact_id="ART-VOLUME...",
    metadata_artifact_id="ART-METADATA...",
    axis="z",
    index=20,
    export_mode="draft",
)
\`\`\`

The function loads and re-verifies both input Artifacts, memory-maps the NPY array, generates a figure using the existing style profile and Figure Engine, and registers the resulting PNG, TIFF, SVG, slice metadata and preflight report as derived Artifacts. The generated Analysis Run links both volume Artifacts and all output Artifacts. The operation returns \`completed_with_warnings\` when the figure preflight has warnings/failures; it never changes scientific QC from \`not_assessed\`.

PNG is emitted from the same styled figure canvas. The shared Figure Engine currently enforces its established TIFF+SVG export pair; both are retained, with PNG added for convenient preview/consumption.

## Metadata contract

Important top-level JSON fields include:

| Field | Meaning |
| --- | --- |
| \`source_sha256\`, \`source_size_bytes\` | Immutable input identity |
| \`parser.id\`, \`parser.software_version\` | Parser and actual ASE version |
| \`shape\`, \`voxel_count\`, \`finite_value_count\`, \`dtype\` | Full field-array description |
| \`origin_angstrom\` | Normalized grid origin |
| \`voxel_vectors_angstrom\` | Three normalized voxel vectors, in array-axis order |
| \`atom_atomic_numbers\`, \`atom_chemical_symbols\`, \`atom_positions_angstrom\` | Parsed atom geometry |
| \`parsed_composition\` | Composition from Cube atom records only |
| \`external_sample_metadata\` | Independently supplied sample metadata |
| \`external_composition_mismatch\` | Explicit mismatch flag when both compositions are comparable |
| \`field.role/name/unit\` | Explicit caller metadata or \`unknown\`; never inferred from filename |
| \`storage.path/sha256/size_bytes\` | File-backed NPY identity and location |

A composition mismatch adds a warning and retains both records. It does not override either composition, reassign sample identity, or hard-code any expected material.

## Failure and resource limits

Defaults are \`256 MiB\` maximum input size and \`5,000,000\` voxels. Both can be lowered per call. The file-backed NPY is loaded with \`mmap_mode="r"\` by the slice operation.

The parser stops with a structured failure stage for:

- source unavailable or changed while parsing;
- NUL bytes, with exact count and first byte offsets (up to 32); ASE is not called for such a file;
- malformed/truncated headers or atom records;
- unsupported multi-dataset or mixed-sign coordinate convention;
- voxel-count/file-size limit exceeded;
- ASE rejection of truncated or extra voxel values;
- returned shape/spacing/origin mismatch and non-finite field values.

No NUL is stripped, no source byte is normalized in place, and no partial field is reported as parsed. A structurally parsed field remains \`quality_status=not_assessed\`; a successful read or figure preflight is not scientific validation.

## Tests and validation boundary

\`tests/test_cp2k_cube.py\` contains deterministic, redistributable fixtures for:

- non-cubic field shape, exact numeric values and non-orthogonal voxel vectors;
- negative grid-count Å convention with an explicit unit override;
- explicit loop-order transposition and corresponding voxel-vector order;
- rejected NVAL>1 and multi-DSET_IDS input;
- truncated, malformed and non-finite data;
- NUL-byte diagnostics and source immutability;
- NPY round-trip and separation of parsed versus external composition;
- Artifact → ASE Cube reader → file-backed volume → slice operation → PNG/SVG/derived Artifact/Analysis Run;
- physical slice selection on a skewed voxel basis.

The repository's existing full-suite CI job installs the \`md\` extra (which includes ASE), \`plotting\`, and \`dev\`, and therefore discovers the new test module on its normal full-suite step. This task intentionally does not edit the workflow because the Issue's recovery comment restricts changes to the four files above.

No live user Cube directory is read or uploaded by this implementation. Windows/Python 3.12 and the actual local \`aimd-v_hartree-1_0.cube\` remain local acceptance items; they must be reported as pending until executed against the exact implementation commit.

## Later shared wiring points

The following are integration tasks, not changes in this isolated delivery:

1. \`registries/readers.json\`: expose ASE Cube volumetric-field capability and its optional package status.
2. \`registries/formats.json\`: change \`gaussian_cube\` from candidate to the bounded implemented adapter after tests and local acceptance; document the multi-dataset limit.
3. \`src/data_analysis/dft_readers.py\`: route \`gaussian_cube\` to \`read_cube_artifact\` (or the normalized reader result) rather than the old shape/atom-count-only payload.
4. \`registries/operations.json\`: register \`dft.cube.read\` and \`dft.cube.slice.plot\` contracts with parameter schemas and output types.
5. \`src/data_analysis/dft_operations.py\`: dispatch those operation IDs to the two module entry points.
6. \`src/data_analysis/dft_cli.py\`: add explicit volume-read and slice-plot subcommands, if the product CLI requires them.
7. Job-scoped Pipeline API / capabilities: publish the operation schemas and route through the existing project/job authorization and provenance layer.
8. CI: keep ASE available through the test extra and run `python -m py_compile src/data_analysis/cp2k_cube.py src/data_analysis/dft_cube_slice.py`, `python -m compileall -q src`, and the complete `tests/test_cp2k_cube.py` module on the integration candidate.

The integration must keep the same Artifact resolver, derived Artifact registry, Analysis Run provenance and Figure Engine. It must not copy the full ndarray into Pipeline JSON, and it must preserve the source/derived parent IDs and the parser's unknown-field semantics.


## Interactive 3D isosurfaces

The Cube reader already stores the complete volume as a memory-mappable NPY Artifact. The optional 3D operation reuses that NPY and its metadata rather than parsing the original Cube a second time.

Install the optional renderer only in environments that need interactive HTML:

~~~bash
pip install "scientific-data-analysis[dft-visualization]"
~~~

Generate the volume first. Supply field identity and units only when they are supported by the calculation record or explicitly confirmed by the operator:

~~~bash
da-dft cube-read --project-root ./analysis-project --artifact-id ART-CUBE \
  --field-role electron_density --field-name electron_density --field-unit e/bohr^3
~~~

Render an isosurface from the resulting volume and metadata Artifacts:

~~~bash
da-dft cube-3d --project-root ./analysis-project \
  --volume-artifact-id ART-VOLUME-NPY \
  --metadata-artifact-id ART-VOLUME-METADATA \
  --iso-value 0.001
~~~

The output is a self-contained HTML file with Plotly.js embedded, so it can be opened locally without a web connection. A 3D renderer can contain many vertices; the default display cap is 150,000 sampled points. The operation preserves the full NPY volume and records the exact display indices/shape in a separate metadata Artifact. It uses the actual origin and all three voxel vectors to transform voxel indices into Cartesian Å coordinates, including skewed grids. Atom positions are added when the volume metadata contains them.

The iso-value is a scalar-field threshold in the field's declared units. It is not assigned an assumed default because Cube files do not reliably identify the scalar-field meaning or units. For an explicitly identified electron_density_difference field, the renderer shows positive and negative isosurfaces on separate traces (positive = electron accumulation; negative = electron depletion under the declared Δρ convention). This color/label convention is not a scientific-quality assessment.

## Electron-density difference

For frozen fragments A and B, the supported difference is:

\[
\Delta\rho(\mathbf r)=\rho_{AB}(\mathbf r)-\rho_A(\mathbf r)-\rho_B(\mathbf r)
\]

Here positive values mean electron accumulation relative to the isolated fragment densities, and negative values mean electron depletion. This is a difference of volumetric electron-density fields; it is not a Bader charge, atomic charge population, or charge-transfer number assigned to a particular atom.

### Input calculations

Generate three electron-density Cube files from single-point calculations:

- AB: the combined system at the geometry used for the interaction calculation;
- A: fragment A at its coordinates in AB;
- B: fragment B at its coordinates in AB.

For a meaningful comparison, the three densities must use the same functional, basis, pseudopotentials, charge/spin convention, density definition, grid origin, shape, axis ordering and voxel vectors. In particular, do not relax A and B independently for this subtraction. Use the same grid setup (including CP2K grid/cutoff and Cube print settings) for all three calculations. CP2K's E_DENSITY_CUBE print section writes the electronic density; consult the CP2K manual for the exact DENSITY_INCLUDE/density convention for the CP2K version and method in use.

Register and read all three Cube files with explicit density identity and unit metadata. For example:

~~~bash
da-dft cube-read --project-root ./analysis-project --artifact-id ART-AB \
  --field-role electron_density --field-name electron_density --field-unit e/bohr^3
da-dft cube-read --project-root ./analysis-project --artifact-id ART-A \
  --field-role electron_density --field-name electron_density --field-unit e/bohr^3
da-dft cube-read --project-root ./analysis-project --artifact-id ART-B \
  --field-role electron_density --field-name electron_density --field-unit e/bohr^3
~~~

The CLI accepts a JSON calculation-context attestation. This is an explicit caller statement, not proof extracted from the Cube file:

~~~json
{
  "engine": "CP2K",
  "functional": "PBE",
  "basis_set": "DZVP-MOLOPT-SR",
  "pseudopotential": "GTH-PBE",
  "charge_spin": "charge=0; multiplicity=1",
  "density_type": "electron_density",
  "density_definition": "TOTAL_DENSITY",
  "geometry_policy": "frozen_AB_geometry",
  "fragment_basis_policy": "ghost_basis_on_absent_fragment",
  "grid_policy": "same_grid",
  "attestation": "I confirm AB, A and B were calculated with the same settings and grid, with A/B geometries fixed to their positions in AB."
}
~~~

Then calculate:

~~~bash
da-dft cube-diff --project-root ./analysis-project \
  --ab-volume-artifact-id ART-AB-VOLUME --ab-metadata-artifact-id ART-AB-METADATA \
  --a-volume-artifact-id ART-A-VOLUME --a-metadata-artifact-id ART-A-METADATA \
  --b-volume-artifact-id ART-B-VOLUME --b-metadata-artifact-id ART-B-METADATA \
  --calculation-context ./calculation-context.json
~~~

The operation fails closed on any grid shape, normalized axis order, origin, voxel-vector, density-role, unit or fragment-geometry mismatch. It never interpolates or resamples a volume. A and B real atoms must match distinct atoms in AB within the configured Cartesian tolerance and together partition the AB real-atom set. Ghost centers (atomic number zero) are not counted as real atoms; their basis-set treatment must be covered by the caller's calculation-context attestation.

Outputs are a file-backed NPY difference volume, compact metadata, and an ASE-written Cube Artifact. The Cube file can be opened in VESTA or another Cube-capable viewer; the metadata JSON is authoritative for the declared density unit, caller attestation, input Artifact IDs/SHA values and numerical statistics. The integrated difference electron count is reported only for recognized explicit units (e/bohr^3, electron/bohr^3, e/angstrom^3 or electron/angstrom^3). It is not computed for an unrecognized unit.

### Reused tools and limitations

- ASE remains the Cube reader/writer; no second Cube parser is introduced.
- Plotly is an optional Python dependency used for interactive browser-based isosurfaces. HTML output embeds Plotly.js and can therefore be comparatively large.
- CP2K's Cubecruncher is a standalone utility with a subtract option and can be used for an independent manual cross-check. It must be compiled from the CP2K tools tree; the Data_analysis operation instead subtracts the already registered, SHA-verified NPY arrays so it can enforce grid/field checks and retain Artifact lineage in one process.
- VESTA is an external desktop viewer, not bundled or redistributed by Data_analysis. Consult its official license and download page before use in a non-academic or redistributed environment.

Every result records scientific_qc_status=not_assessed. A successful subtraction only establishes that the supplied arrays passed the declared structural checks and arithmetic; it does not independently prove the caller's electronic-structure settings or establish a scientific interpretation.
