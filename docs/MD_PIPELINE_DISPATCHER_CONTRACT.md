# Data_analysis MD dispatcher contract for Computation--pipeline

## Public call surface

~~~python
from data_analysis.md_operations import (
    list_md_operations,
    md_capabilities,
    run_md_operation,
)

operations = list_md_operations()
capability = md_capabilities(format_id="xyz_trajectory")
result = run_md_operation(
    "md.rdf",
    project_root=project_root,
    input_artifacts=[
        {
            "artifact_id": trajectory_artifact_id,
            "sha256": verified_sha256,
            "format_id": "xyz_trajectory",
            "role": "trajectory",
            "path": resolved_artifact_path,
        }
    ],
    parameters=operation_parameters,
    metadata=source_metadata,
    pipeline_task_id=pipeline_task_id,
    idempotency_key=idempotency_key,
    upstream_job_reference=existing_job_reference,
)
~~~

## Job-scoped CP2K metadata resolution (new Pipeline contract)

For a CP2K molecular-dynamics Job, the caller passes the complete Artifact membership from that one Job Record in addition to the selected trajectory input. The Job Record adapter must map its explicit membership to descriptors in this shape:

~~~python
job_artifacts = [
    {
        "artifact_id": cp2k_input_id,
        "sha256": cp2k_input_sha256,
        "format_id": "cp2k_input",
        "role": "input",
        "path": cp2k_input_resolved_path,
        "job_reference": upstream_job_reference,
    },
    {
        "artifact_id": cp2k_output_id,
        "sha256": cp2k_output_sha256,
        "format_id": "cp2k_output",
        "role": "output",
        "path": cp2k_output_resolved_path,
        "job_reference": upstream_job_reference,
    },
    {
        "artifact_id": cp2k_restart_id,
        "sha256": cp2k_restart_sha256,
        "format_id": restart_registered_format_id,
        "role": "restart",
        "path": cp2k_restart_resolved_path,
        "job_reference": upstream_job_reference,
    },
    {
        "artifact_id": cp2k_energy_id,
        "sha256": cp2k_energy_sha256,
        "format_id": "cp2k_energy_trajectory",
        "role": "energy_trajectory",
        "path": cp2k_energy_resolved_path,
        "job_reference": upstream_job_reference,
    },
    {
        "artifact_id": position_xyz_id,
        "sha256": position_xyz_sha256,
        "format_id": "xyz_trajectory",
        "role": "position_trajectory",
        "path": position_xyz_resolved_path,
        "job_reference": upstream_job_reference,
    },
]

result = run_md_operation(
    "md.rdf",
    project_root=project_root,
    input_artifacts=[job_artifacts[-1]],
    job_artifacts=job_artifacts,
    parameters={
        "selection_a": "name H",
        "selection_b": "name O",
        "range_angstrom": [0.1, 5.0],
        "nbins": 100,
    },
    pipeline_task_id=pipeline_task_id,
    idempotency_key=idempotency_key,
    upstream_job_reference=upstream_job_reference,
)
~~~

For the restart descriptor, `restart_registered_format_id` must be copied from that Artifact's existing registry record exactly; do not relabel it as `cp2k_input` merely because the parser can read its CP2K restart text. The restart semantic role comes from the authoritative Job Record. The resolver recognizes it by role and verifies the actual registered format unchanged.

The roles above are semantic Job Record roles, not filename guesses. The input role may be input, cp2k_input, input_deck or job_input; a restart uses restart, cp2k_restart, motion_restart or restart_file; the output and energy are recognized by their registered format IDs; a coordinate Artifact must be registered as position_trajectory, positions or trajectory, and force_trajectory/forces are rejected for RDF/MSD. When role is only trajectory, the CP2K input must also contain MOTION/PRINT/TRAJECTORY settings to establish that it is a position trajectory.

Every descriptor must have the same job_reference as upstream_job_reference. The dispatcher resolves each Artifact again through the Artifact Store and checks its ID, SHA-256, format, semantic role and path. The selected input Artifacts must be members of this Job Record. A descriptor from another Job, an Artifact absent from the Job Record, or a conflicting identity is a typed blocker. No project-directory scan, basename match, suffix match or “nearest file” fallback is performed. All verified Job Artifacts (including metadata-only .inp/.out/.restart/.ener files) are retained in the operation's input integrity check, lineage and Analysis Run sources.

### Sources, precedence and explicit limitations

- CP2K .inp is the primary source for RUN_TYPE, CELL vectors or ABC/angles, CELL/PERIODIC, MOTION/MD/TIMESTEP and ENSEMBLE, trajectory output UNIT and EACH/MD cadence, and KIND/ELEMENT plus optional starting COORD labels. Only literal numeric values are evaluated; arithmetic expressions are not interpreted by this adapter. CP2K 2025.2 defaults are recorded as defaulted, not extracted: TIMESTEP=0.5 fs and ENSEMBLE=NVE ([MD reference](https://manual.cp2k.org/cp2k-2025_2-branch/CP2K_INPUT/MOTION/MD.html)); CELL/PERIODIC=XYZ ([CELL reference](https://manual.cp2k.org/cp2k-2025_2-branch/CP2K_INPUT/FORCE_EVAL/SUBSYS/CELL.html)); trajectory UNIT=angstrom ([TRAJECTORY reference](https://manual.cp2k.org/cp2k-2025_2-branch/CP2K_INPUT/MOTION/PRINT/TRAJECTORY.html)); EACH/MD=1 ([EACH reference](https://manual.cp2k.org/cp2k-2025_2-branch/CP2K_INPUT/MOTION/PRINT/TRAJECTORY/EACH.html)).
- CP2K .out is streamed line-by-line. Recognized run type, timestep, ensemble, periodicity and repeated cell vectors are cross-checked against the input; a changing cell is blocked. Program completion, failure or incomplete/unknown termination is retained in the context and warnings.
- A motion .restart is parsed only as an auxiliary consistency source for cell/PBC and atom order. A restart cell alone is not selected as the constant initial cell. Missing restart fields remain unavailable rather than receiving invented defaults.
- A same-Job .ener is read only through the existing source-verified B1 reader. When a valid time/step axis is available, its slope is compared with CP2K TIMESTEP. .ener is supplementary; failure to read it is recorded as a warning and does not replace the guarded reader.
- The position XYZ is streamed frame-by-frame. Atom count and label order must remain stable. Element identity is mapped through CP2K KIND/ELEMENT where possible. The verified element order is attached to MDAnalysis's `elements` topology attribute, enabling ordinary `element H`/ `element O` selections without a duplicate topology file. Embedded extxyz cell/PBC metadata and step indexes are checked across frames and against the CP2K sources.
- Current RDF/MSD still require a constant, fully periodic XYZ cell. Partial PBC, variable-cell ensembles (NPT_F, NPT_I, NPT_IA, NPE_F, NPE_I, MSST and HYDROSTATICSHOCK), changing per-frame cells, and non-Angstrom position trajectories are blocked. No cell rotation or coordinate rescaling is introduced.
- Coordinate wrapping is deliberately unavailable unless established elsewhere by an explicit caller declaration. In particular, MSD still requires coordinates_unwrapped=True/False; this resolver never infers it from coordinate magnitudes, output names or restart presence. If a field is unavailable in the registered sources, an independently verified caller value may still be supplied through the existing metadata/parameter interface. For MSD, this includes an explicit `coordinates_unwrapped=True|False` declaration; the resolver returns `CP2K_COORDINATE_WRAPPING_UNSPECIFIED` otherwise. If both exist and disagree, dispatch is blocked.

The resolved context is stored in md_provenance.cp2k_md_context with source Artifact IDs, SHA-256, parser IDs/versions, per-field extracted/defaulted/cross_validated/unavailable status, cross-source checks, output termination status, warnings and limitations. It is separate from the caller's original metadata mapping, which remains preserved as source_metadata. The CP2K context's normalized operation_metadata is merged before caller metadata; caller values are accepted only when they do not conflict with resolved source evidence.

For callers that do not supply job_artifacts, the existing legacy API is unchanged. list_md_operations()/md_capabilities() report legacy_required_metadata separately from required_job_artifacts; an empty required_metadata list means the new Job-scoped source contract can provide those fields, not that legacy calls may omit them.

The old keyword form remains supported for callers that have not migrated:

~~~python
run_md_operation(
    project_root=project_root,
    operation_id="md.rdf",
    input_artifact_ids=[trajectory_artifact_id],
    parameters=operation_parameters,
)
~~~

The Pipeline form is the authoritative cross-repository contract. Each input descriptor must contain a registered Artifact ID, its SHA-256, the exact registered format_id, an explicit semantic role and the path returned by resolve_artifact_path(project_root, artifact_id). Data_analysis re-resolves the Artifact ID itself and verifies registry identity, byte hash, format and path equality before dispatch. A caller path is never treated as Artifact identity.


### Current upstream Pipeline adapter status

This Data_analysis change adds the public `job_artifacts` input and documents the descriptor contract. The existing `Computation--pipeline` `RealMDDataAnalysisAdapter` currently forwards the selected trajectory through `input_artifacts` and does **not yet populate `job_artifacts` from the authoritative Job Record**. Therefore this Data_analysis PR alone does not make the upstream Pipeline workflow automatic end-to-end. The upstream adapter must next extend its request/manifest contract to carry the same Job Record's registered Artifact membership and pass it as `job_artifacts`, while keeping only the selected position XYZ in `input_artifacts`. Do not pass `.inp`, `.out`, `.restart`, `.ener` or force XYZ as coordinate-analysis inputs. Until that upstream change is made, direct callers can use the new Data_analysis API, but the existing Pipeline adapter remains on the legacy call path.

## Cell orientation and coordinate-frame boundary

The dispatcher does not implement cell-matrix decomposition, cell standardization, coordinate rotation or periodic-distance geometry. It delegates cell orientation validation to ASE's public `ase.cell.Cell.standard_form(form="lower")` API and uses ASE's `Cell.cellpar()` to obtain the six cell parameters. MDAnalysis represents its box through `Timestep.dimensions` or `Timestep.triclinic_dimensions`; its triclinic vectors use the lower-triangular representation with the first vector along x and the second in the x/y plane. The ASE lower standard form is checked against the supplied vectors before the MDAnalysis reader is allowed to proceed.

For a 3×3 metadata cell or embedded extxyz cell, a noncanonical orientation is rejected with `NONCANONICAL_CELL_ORIENTATION_UNSUPPORTED`. This adapter deliberately does not apply the returned ASE rotation matrix `Q`; therefore it never changes a cell without applying the same transform to every frame's Cartesian coordinates. Six-parameter input is an explicit caller declaration that positions are already in the MDAnalysis canonical Cartesian frame. Exact input metadata (including a supplied 3×3 matrix) remains in `source_metadata`; the Analysis Run also records the cell input form and ASE library version/API. Canonical cells and fully periodic fixed-cell constraints remain required.


## Capabilities and status semantics

- list_md_operations() returns registered md.* operations with status="implemented", operation_version, required_metadata, required_parameters and separate runtime availability fields. A missing optional library does not rewrite the registry implementation status.
- md_capabilities(format_id=...) returns a format-level mapping with supported, available, status, reader availability and required metadata.
- xyz_trajectory is an RDF/MSD-compatible multi-frame position format when ASE and MDAnalysis are importable.
- md.msd additionally requires the installed chem-scitoolkit source to be verified by the shared B1 md_reader_capabilities() result against the exact pinned Git commit. An importable module or package version alone is not sufficient. A failed or unverifiable source check makes md.msd unavailable and blocks before MDAnalysis is imported or output artifacts are created. md.rdf does not depend on the diffusion fitter.
- cp2k_energy_trajectory remains parseable only when the B1 registered energy reader is actually available and its installed CST source is verified; it is not a coordinate trajectory and is not supported as an RDF/MSD input. reader_available / parsing_supported communicate source-verified reader status separately from operation support.
- Single-frame xyz and unknown formats are unsupported for RDF/MSD. Missing optional tools are reported as unavailable, not as a successful capability.

## Metadata boundary

The top-level source metadata mapping is preserved exactly in the Analysis Run metadata and md_provenance.source_metadata fields. The dispatcher only maps explicit, documented values into operation parameters:

| Source metadata key | Dispatcher use |
|---|---|
| pbc | Must be an explicit three-boolean full-periodic declaration for the current RDF/MSD implementation |
| cell | Accepts six [a,b,c,alpha,beta,gamma] values or a 3×3 cell-vector matrix in Å. Six values explicitly declare that coordinates already use the MDAnalysis canonical Cartesian cell frame. A 3×3 matrix must itself match the canonical right-handed row-vector basis; rotated/noncanonical matrices are blocked rather than reduced to lengths/angles. |
| units.length / units.position / units.distance | Supplies the explicit XYZ position unit; current coordinate analysis requires Å |
| units.time or time_basis.unit | If supplied for MSD, must declare ps |
| topology | Must explicitly describe xyz_atom_labels / source trajectory atom order, or a separate registered topology Artifact with identity mapping verified externally |
| time_basis.time_step_ps | Supplies the explicit MSD timestep in ps |
| coordinate_wrapping | Must explicitly say wrapped or unwrapped (or provide coordinates_unwrapped) for MSD |

Every embedded extxyz cell is read as its original ASE 3×3 vector matrix. Its orientation and each frame's matrix must match the declared canonical constant cell; matching lengths/angles alone are insufficient. No coordinate rotation is performed. Noncanonical orientation returns NONCANONICAL_CELL_ORIENTATION_UNSUPPORTED, and cell/PBC/constant-cell checks occur before MDAnalysis analysis or derived Artifact / Analysis Run creation.

Direct metadata fields such as trajectory_artifact_id, trajectory_role, position_unit, time_step_ps, topology_mode and topology_artifact_id may also be provided. If a normalized metadata value conflicts with a caller-supplied operation parameter, the dispatcher returns a typed blocker; it never silently chooses one value. Missing metadata is not synthesized from filenames, output magnitudes or an unrelated input.

## Successful return and provenance

A successful result returns:

- status, operation_id, operation_version and the bounded numerical result;
- registered output_artifacts, each with Artifact ID, SHA-256, format and role;
- analysis_run_id, persisted analysis_run_record and the compatibility alias analysis_run;
- evidence_package_id and the compact evidence_package;
- warnings and exact library_versions.

The persisted Analysis Run uses the existing registry/analysis_runs/ and registry/events/events.jsonl ledger. It records the exact ordered input/output Artifact IDs and SHA-256 maps, caller parameters, software versions, source metadata, units, time basis, cell/PBC, cell input form and canonical-frame handling, topology and selection/atom mapping provenance, plus Pipeline task/idempotency/upstream references. For MSD, diffusion_fit_library.source_sha is the actual installed CST commit returned by the shared B1 verifier, and source_verified is true only after the exact pin is confirmed. If a publication plot uses CST plotting APIs, plot_library records the version and verified source SHA, or explicitly records source_verified=false with no claimed SHA. qc_status is explicitly not_assessed; successful parsing or calculation is not scientific QC.

The Evidence Package reuses build_evidence_package(md_analysis_runs=[...]). It includes compact provenance and hashes, not trajectories, raw coordinate arrays or complete numerical series. It does not create a parallel Evidence database or Artifact Store.

## Idempotency and failure behavior

When both pipeline_task_id and idempotency_key are supplied, the dispatcher fingerprints the operation/version, ordered Artifact identities and hashes, roles, caller/effective parameters, source metadata and upstream job reference. An identical retry restores the prior output Artifacts, Analysis Run and Evidence Package without re-running MD. Reusing the same task/key with a different fingerprint returns IDEMPOTENCY_CONFLICT; ambiguous prior records or changed output bytes fail closed.

Invalid Artifact identity/hash/format/path, missing metadata, invalid selections, corrupt trajectories and resource-limit failures return typed status="blocked" results before result registration when detected during preflight/analysis. Unsupported trajectory formats and unsupported operations return status="unsupported_format" and status="unsupported_operation", respectively. Missing optional analysis tools or an unavailable/unverifiable exact-pinned diffusion fitter return status="tool_unavailable". In every case, blocker.code and blocker.message explain the reason; no fabricated metadata or output is returned. Upstream HPC job references are opaque provenance only: this dispatcher does not connect to HPC, submit jobs or run CP2K.

The legacy API remains available so existing local callers are not forced to migrate in the same change.
