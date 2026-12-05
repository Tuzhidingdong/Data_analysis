# Publication Figure Source Data Contract

Every registered visualization must publish the exact numeric arrays passed to its plotting calls as a sibling `*_source_data.csv` (or a multi-series workbook when CSV cannot represent the schema cleanly). CSV files are UTF-8, have explicit column names and units in headers, and preserve binary64 numeric values with 17 significant digits.

The common exporter is `data_analysis.figure_source_data.write_source_data_csv`. It does not sort, round, smooth, filter, or interpolate data. Plotting operations must finish their transformations first, then pass the final X/Y arrays to the exporter without recomputation. If a plot contains several panels or series with different X arrays, the source table must retain those arrays independently rather than silently padding or dropping points.

Each Source Data file is registered with `register_derived_artifact`; its Artifact ID and SHA-256 are returned in `outputs` and/or `evidence` as `source_data_artifact_id` and `source_data_sha256`. The Source Data Artifact is included in the same `AnalysisRun` output set as the corresponding figure, and its provenance identifies the parent input Artifacts and the plot operation.

## Operation-specific arrays

- `dft.pdos.plot`: `Energy_minus_EF_eV` plus one Y column per plotted projection. Energies are Gaussian broadened by the pinned `chem-scitoolkit` CP2K adapter, aligned to the Fermi level, and cropped to the selected energy window. Beta-channel Y values are signed negative exactly as plotted. Different energy grids are interpolated onto the first input grid within their common overlap; the CSV contains the post-interpolation arrays.
- `dft.scf.convergence.plot`: one Source Data CSV accompanies each generated SCF figure. The table includes `scf_step`, `total_energy_ha` (when the source energy unit is Hartree), and `delta_energy_ha`; blank delta cells mark iterations not passed to the delta-energy plotting call.
- `dft.cube.slice.plot`: the Source Data contains the actual `pcolormesh` X/Y mesh coordinates and the corresponding flattened scalar plane values, with the field unit from Cube metadata.
- `md.cp2k.ener` when `plot=true`: the exported X array is the time in ps and the Y array is the selected seven-column reader field exactly as passed to Matplotlib.
- `md.rdf`: the Source Data CSV stores the exact distance (angstrom) and radial-distribution-function values passed to the publication plot.
- `md.msd`: the Source Data CSV stores the exact time (ps) and MSD (angstrom²) arrays passed to the publication plot, with the Source Data Artifact in the same MD AnalysisRun as the figure.
- `viz.panel.collage`: the Source Data table preserves input panel order, labels, Artifact IDs, hashes, and row/column placement.
- `eis.plot`: Nyquist Source Data contains the exact source-order `Z_real_ohm` and plotted `-Im(Z)` arrays; Bode Source Data contains the exact increasing-frequency, modulus, and phase arrays. Both CSVs and the corresponding TIFF/SVG figure copies are registered derived Artifacts and linked from the figure manifests.

## Integrity

Source Data registration hashes the completed file and records its parent Artifact IDs. The CSV writer rejects unequal column lengths and non-finite numeric values. A successful export proves data/figure traceability, not scientific validity; scientific QC remains separately assessed.
