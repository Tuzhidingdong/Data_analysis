# ORCA / LAMMPS post-processing contract

## Pipeline API

The public entry points in \`data_analysis.pipeline_api\` are explicit:

- \`analyze(engine_name, output_path, output_dir, summary=None)\`
- \`plot(engine_name, output_path, output_dir, *, project_root, source_artifact_ids, summary=None, export_mode="publication")\`

Only \`engine_name="orca"\` and \`engine_name="lammps"\` are accepted. An unknown engine raises \`EngineResultError\`; dispatch never falls back to CP2K.

## Analyze outputs

Both engines write normalized JSON and CSV under the caller's \`output_dir\`.

ORCA summaries include task stage, convergence and normal termination, energy records, thermochemistry, optimization-cycle records, frequencies and imaginary-frequency status. A recognized \`summary.task_type\` (\`SP\`, \`OPT\`, \`FREQ\`, \`OPT+FREQ\`, or \`STATIC_SINGLE_POINT\`) is authoritative for stage classification. Numeric source values are not synthesized. Frequency absence is represented by an empty frequency series and \`imaginary_frequency_check="not_available"\`.

LAMMPS summaries include the detected or explicitly supplied \`lammps_version\`, thermo series, full-run statistics, second-half mean and population standard deviation, ensemble, compile package metadata and potential-file SHA-256 values.

## Plot outputs and provenance

Every figure is written through the repository's versioned figure style and fixed-canvas export engine. TIFF and editable-text SVG, CSV Source Data, a hash-backed \`figure_manifest.json\`, and a \`preflight_report.json\` are created. Source Data and all figure/manifest outputs are registered as derived Artifacts linked to the supplied \`source_artifact_ids\`. Plot calls require registered source Artifact IDs and a project root.

ORCA OPT plots energy and maximum gradient by explicit optimization cycle. ORCA FREQ plots the signed normal-mode frequencies as a stick spectrum and annotates the imaginary-frequency check. Missing frequency data returns \`not_available\`, not a fabricated zero spectrum.

LAMMPS thermo plots include each available member of Temperature, Potential Energy, Total Energy and Pressure, plotted against Step with full-run and second-half mean annotations. Units are taken from explicit \`summary.units\` declarations or recognized LAMMPS unit styles; unknown units remain explicitly labelled as source units.

## RDF / MSD data

Precomputed RDF/MSD tables may be supplied as \`rdf_path\` / \`msd_path\` (CSV, whitespace-delimited table or JSON arrays); column overrides can be passed as \`{"path":"...","x_column":"...","y_column":"..."}\`. The table must contain at least two finite x/y points.

For trajectory-derived RDF/MSD, supply \`summary.trajectory\` with registered \`input_artifacts\` and the applicable \`rdf_parameters\` / \`msd_parameters\`. The adapter delegates to \`md_operations.run_md_operation\` and therefore retains its existing requirements: content-validated multi-frame XYZ, verified registered Artifact hashes, stable topology, explicit fully periodic cell/PBC, units, selection, time step and coordinate-wrapping declaration. A trajectory by itself does not waive these requirements. If no trajectory or precomputed curves are supplied, the result explicitly reports \`trajectory_not_provided\`; it never invents RDF/MSD arrays.

Successful parsing, statistics or figure preflight do not establish scientific validity; QC remains \`not_assessed\`.
