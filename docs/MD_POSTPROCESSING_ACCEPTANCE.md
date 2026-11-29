# MD post-processing reuse and Windows acceptance

## Purpose and boundaries

This implementation adds registry-backed md.rdf and md.msd operations without implementing new scientific algorithms. MDAnalysis supplies InterRDF, EinsteinMSD, the XYZ reader and NoJump; the pinned chem-scitoolkit source supplies the CP2K energy reader and calculate_diffusion_coefficient fitter. ASE provides streaming XYZ/extxyz frame access, including optional force arrays. Plot output uses the existing chem-scitoolkit publication style and export APIs.

The adapter is deliberately limited to fixed-topology, multi-frame XYZ position trajectories with a constant, fully periodic cell. It now accepts an explicit Job-scoped set of registered CP2K Artifacts and resolves metadata from that same Job: .inp is primary, .out and .restart are consistency sources, .ener is read only through the existing source-verified B1 adapter, and the position XYZ is streamed to verify atom order, embedded cell/PBC and frame cadence. It does not scan the project directory or correlate files by filename. It still blocks variable-cell and partial-PBC inputs; it does not rotate cell frames or rescale non-Angstrom coordinates. If CP2K metadata is unavailable, the legacy interface still requires explicit caller metadata. Coordinate wrapping is never inferred; MSD requires an explicit coordinates_unwrapped declaration. When a separate topology is used, the caller must provide topology_atom_mapping='identity_verified' after checking atom order; non-identity remapping is not implemented. The CP2K .out scanner reads incrementally rather than loading the complete file. The upstream pandas-backed .ener parser retains its 16 MiB file-size guard. MSD execution has frame and estimated-memory limits.

No real CP2K/HPC job is run by this code or by its synthetic tests. Synthetic fixtures establish adapter behavior only; they are not scientific validation.


## Upstream Pipeline adapter integration boundary

The Data_analysis API now accepts `job_artifacts`, but the currently inspected `Computation--pipeline` `RealMDDataAnalysisAdapter` only forwards its selected `input_artifacts`; its existing request/manifest does not yet carry the complete same-Job Artifact membership. Thus the existing Pipeline workflow is **not yet automatically wired** to this resolver. A follow-up change in Computation--pipeline must populate `job_artifacts` from its authoritative Job Record and call Data_analysis with the selected position XYZ alone in `input_artifacts`. Keep all supplementary CP2K files and force XYZ out of the coordinate-analysis input list. Direct callers of Data_analysis can already use the new API. Do not report the current Pipeline adapter as end-to-end integrated until that upstream contract change is completed and tested against the real Data_analysis checkout.

## Pinned sources

- Parent MD adapter baseline: 11e9d2a4c151b14a81364c8b697a9eef0411e554. For acceptance, use the exact child-PR head SHA shown on GitHub after all B1 changes are committed.
- chem-scitoolkit source: 9fdc9d8010b854fd0a79daf912738150d4044f05 (CST PR #5 structured CP2K energy reader fix). The md extra pins this exact Git commit.
- MDAnalysis optional dependency: MDAnalysis>=2.9,<3, distributed under LGPLv3+. Version 2.11.0 (released 21 October 2026) supports Python 3.11–3.14 and Windows; the 2.9 series is available for Python 3.10. The resolver chooses a release compatible with the active Python.
- ASE optional dependency: ase>=3.22, distributed under the GNU LGPL. ASE 3.30.0 was released 27 November 2026; the project requires Python 3.10 or newer.

The .ener reader records the installed package version and verifies the actual chem-scitoolkit source SHA from PEP 610 direct_url.json before parsing. A declared dependency pin by itself is not proof of the runtime source. The existing MD operation/diffusion provenance path must apply the same runtime verification before claiming that the fitter came from this source. Reader and operation metadata are loaded from the repository's shared readers.json and operations.json registries rather than maintained in a parallel in-code registry. Do not treat a registry entry as runtime-available until md_capabilities() confirms it.

## Windows setup

From the Data_analysis repository root, use the same Python interpreter/environment as the Pipeline acceptance:

    python -m pip install -e ".[md,dev]"
    python -m pytest tests/test_md_postprocessing.py -q
    python -m pytest -q

For an offline or controlled environment, pre-provision the pinned Git source and wheel dependencies, then install without changing the pins in pyproject.toml.

## API discovery

    from data_analysis.md_operations import (
        list_md_operations, get_md_operation, md_capabilities, run_md_operation
    )
    from data_analysis.md_readers import (
        list_md_readers, read_cp2k_energy_artifact, iter_cp2k_xyz_artifact_frames
    )

- list_md_operations() reads operations.json; list_md_readers() reads readers.json; md_capabilities() reports registry status and actual local package availability. A registry candidate is not the same as an installed or sample-validated reader.
- read_cp2k_energy_artifact(project_root, artifact_id) reads all seven named .ener columns via read_cp2k_energy_file(), with a 16 MiB default input limit. It returns step, time_fs/time_ps, kinetic energy (Hartree), temperature (K), potential energy (Hartree), conserved quantity (Hartree) and used time (s). The potential and ensemble-dependent conserved quantity remain separate; neither is renamed to a generic total-energy field. Before importing the API, the reader verifies the installed CST Git commit from PEP 610 direct_url.json against the pinned SHA. Missing, non-VCS or mismatched provenance blocks the read.
- iter_cp2k_xyz_artifact_frames(...) streams frames through ASE. The caller must declare trajectory_role as positions or forces and provide value_unit. CP2K force-only XYZ vector columns are not distinguishable from coordinates by XYZ syntax alone; set the role explicitly.
- run_md_operation(...) accepts only registered Artifact IDs and verifies their SHA-256 before and after processing. For CP2K Job-aware dispatch, pass input_artifacts for the selected trajectory plus job_artifacts for the complete same-Job Artifact set; every descriptor must carry the same job_reference as upstream_job_reference.

## RDF example

For a CP2K Job, the Job Record adapter supplies the complete same-Job Artifact descriptors (input, optional output/restart/energy, and position XYZ) in the job_artifacts argument. The selected position Artifact is also passed as input_artifacts. Do not duplicate metadata already available in the Job files:

    parameters = {
        "selection_a": "index 0:20",
        "selection_b": "index 20:40",
        "range_angstrom": [0.1, 5.0],
        "nbins": 100,
        "generate_plot": True,
    }
    result = run_md_operation(
        project_root=project_root,
        operation_id="md.rdf",
        input_artifacts=[position_xyz_descriptor],
        job_artifacts=job_artifact_descriptors,
        parameters=parameters,
        upstream_job_reference=upstream_job_reference,
    )

The resolver supplies a cell/PBC, trajectory unit, atom topology, and source provenance when the same Job's registered Artifacts establish them. Verified CP2K/XYZ element order is attached to the MDAnalysis `elements` topology attribute, so `element H` and `element O` selections work without a separate topology Artifact. Keep caller-provided values only for fields missing from the Job evidence; disagreement with a resolved value blocks the operation.
The RDF cutoff must not exceed half the shortest cell height. Both selections must match atoms. Identical selections are passed to MDAnalysis with exclusion_block=(1, 1) so atom-self pairs are omitted; partially overlapping but non-identical selections are blocked because the maintained API cannot safely express arbitrary index-pair exclusions. Topology may instead be supplied using topology_mode="separate_artifact", topology_artifact_id included in input_artifact_ids, and topology_atom_mapping="identity_verified" after external atom-order verification.

## MSD example

For CP2K Job-aware dispatch, the parser derives TIMESTEP and saved-frame cadence where the same Job's registered inputs establish them. Coordinate wrapping is not established by these sources and must remain an explicit scientific declaration:

    parameters = {
        "selection": "index 0:20",
        "msd_type": "xyz",
        "coordinates_unwrapped": False,
        "max_frames": 2000,
        "max_coordinate_memory_mb": 256,
        "generate_plot": True,
    }
    result = run_md_operation(
        project_root=project_root,
        operation_id="md.msd",
        input_artifacts=[position_xyz_descriptor],
        job_artifacts=job_artifact_descriptors,
        parameters=parameters,
        upstream_job_reference=upstream_job_reference,
    )

coordinates_unwrapped=False applies MDAnalysis NoJump to successive saved frames; this mode requires frame window start=0 and step=1. A non-sequential frame window is blocked so boundary unwrapping is never silently applied to skipped frames. This is only defensible when the saved-frame cadence is sufficient to resolve boundary crossings; the adapter records this limitation. Already-unwrapped coordinates must be declared with coordinates_unwrapped=True. The explicit source timestep is in ps; a selected frame stride is included in the effective lag-time basis. The diffusion fit delegates to the chem-scitoolkit API and records its source SHA, installed version, dimensionality and fit fraction.

## Expected records and failure behavior

Successful operations write compact JSON curves and, when plotting is available, publication figures under data/derived/md/. Both are registered using register_derived_artifact() with the true source Artifact IDs. An Analysis Run is stored under registry/analysis_runs/ and the existing registry/events/events.jsonl ledger; it records input/output IDs and hashes, exact parser/library versions, selections and atom-index mapping, units, time basis, cell/PBC, parameters, warnings and limitations. Job-aware runs also persist md_provenance.cp2k_md_context: same-Job source Artifact IDs/SHA values, CP2K parser versions, per-field extracted/defaulted/cross_validated/unavailable status, compact .ener time-axis summary and output completion/interruption state. The original caller source_metadata remains separate and unchanged.

Missing cell/PBC/topology/units/timestep/selection, unavailable optional tools, corrupt source hashes, unsupported trajectory formats and exceeded resource limits return a typed status=blocked result. No fallback guesses or synthetic values are supplied. A successful parse or curve calculation does not set scientific QC to passed.

## Synthetic tests

tests/test_md_postprocessing.py and tests/test_cp2k_md_metadata.py cover content recognition, the existing .ener reader, CP2K .inp/.out/.restart parsing, CP2K KIND-alias-to-element mapping, streaming XYZ frame validation, default-vs-explicit provenance, cell/PBC/timestep conflicts, energy-axis cross-checks, variable-cell blockers, restart-only cell handling, cross-Job Artifact rejection, force trajectory exclusion, dispatcher metadata injection and conflicts, explicit MSD wrapping requirements, output Artifact lineage and Analysis Run hashes.

## Local Agent real-data acceptance (separate from synthetic tests)

Use the existing UCAS-C1 / Job 172158 project data first, only when already present and registered in the researcher-authorized workspace. Use other already-downloaded data only if that target sample is not available. Do not SSH to HPC, submit or re-run Slurm/CP2K, copy raw files into this public repository, alter source files or change scientific parameters to force a pass.

1. Verify the exact Data_analysis child-PR implementation SHA and chem-scitoolkit SHA recorded in the PR and this runbook.
2. From the authoritative Pipeline Job Record, collect the registered CP2K input, output, optional motion restart, optional .ener, position XYZ and force XYZ Artifact IDs. Pass only Artifacts explicitly listed for that Job, including each SHA-256, format, role, resolved path and matching Job reference.
3. Run the Job-aware resolver/dispatcher preflight. Confirm field-level extracted/defaulted/cross_validated/unavailable statuses, cell/PBC/timestep/stride cross-checks, position topology, energy time-axis comparison, output termination state and unchanged source SHAs. Force XYZ must remain excluded from position trajectory selection.
4. Only run RDF/MSD when the resolver establishes a constant fully periodic cell and supported position unit, and the researcher supplies the atom selections and (for MSD) explicit coordinate-wrapping declaration. Do not derive wrapping from filenames, magnitudes or restart presence.
5. Save acceptance logs, compact output summaries, key figures and diagnostics outside raw/source directories. Publish a report to the child PR containing workspace description (no secrets), OS/Python version, exact commit SHAs, Artifact IDs and hashes (not raw data), commands, outputs, blockers and links to diagnostic artifacts.
6. Mark real-data execution and scientific QC separately. If metadata is incomplete, report the exact typed blocker and stop; do not substitute synthetic data.

The Local Agent is the tester only. It must not modify algorithms, code, registries or this PR. Any implementation defect must be reported with a minimal reproducer for the online developer.
