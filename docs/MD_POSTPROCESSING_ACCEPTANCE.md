# MD post-processing reuse and Windows acceptance

## Purpose and boundaries

This implementation adds registry-backed md.rdf and md.msd operations without implementing new scientific algorithms. MDAnalysis supplies InterRDF, EinsteinMSD, the XYZ reader and NoJump; the pinned chem-scitoolkit source supplies the CP2K energy reader and calculate_diffusion_coefficient fitter. ASE provides streaming XYZ/extxyz frame access, including optional force arrays. Plot output uses the existing chem-scitoolkit publication style and export APIs.

The adapter is deliberately limited to fixed-topology, multi-frame XYZ position trajectories with a caller-supplied constant, fully periodic cell. Where extended XYZ embeds a cell/PBC, ASE verifies that they are present in every frame and match the supplied constant cell and full-PBC declaration; trajectories with changing or incomplete embedded cell/PBC metadata are blocked. When a separate topology is used, the caller must provide topology_atom_mapping='identity_verified' after checking atom order; non-identity remapping is not implemented. It does not infer topology, atom selections, coordinate roles, units, timestep, cell or PBC. It does not read a CP2K .out file wholesale. The upstream pandas-backed .ener parser has a 16 MiB file-size guard. MSD execution has frame and estimated-memory limits.

No real CP2K/HPC job is run by this code or by its synthetic tests. Synthetic fixtures establish adapter behavior only; they are not scientific validation.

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
- run_md_operation(...) accepts only registered input Artifact IDs and verifies their SHA-256 before and after processing.

## RDF example

    parameters = {
        "trajectory_artifact_id": "ART-...",
        "trajectory_role": "positions",
        "topology_mode": "xyz_atom_labels",
        "position_unit": "angstrom",
        "cell_mode": "constant",
        "cell_dimensions_angstrom": [a, b, c, alpha, beta, gamma],
        "pbc": [True, True, True],
        "selection_a": "index 0:20",
        "selection_b": "index 20:40",
        "range_angstrom": [0.1, 5.0],
        "nbins": 100,
        "generate_plot": True,
    }
    result = run_md_operation(
        project_root=project_root,
        operation_id="md.rdf",
        input_artifact_ids=["ART-..."],
        parameters=parameters,
    )

The RDF cutoff must not exceed half the shortest cell height. Both selections must match atoms. Identical selections are passed to MDAnalysis with exclusion_block=(1, 1) so atom-self pairs are omitted; partially overlapping but non-identical selections are blocked because the maintained API cannot safely express arbitrary index-pair exclusions. Identical selections are passed to MDAnalysis with exclusion_block=(1, 1) so atom-self pairs are omitted; partially overlapping but non-identical selections are blocked because the maintained API cannot safely express arbitrary index-pair exclusions. Topology may instead be supplied using topology_mode="separate_artifact", topology_artifact_id included in input_artifact_ids, and topology_atom_mapping="identity_verified" after external atom-order verification.

## MSD example

    parameters = {
        "trajectory_artifact_id": "ART-...",
        "topology_mode": "xyz_atom_labels",
        "position_unit": "angstrom",
        "cell_mode": "constant",
        "cell_dimensions_angstrom": [a, b, c, alpha, beta, gamma],
        "pbc": [True, True, True],
        "selection": "index 0:20",
        "msd_type": "xyz",
        "time_step_ps": 0.5,
        "coordinates_unwrapped": False,
        "max_frames": 2000,
        "max_coordinate_memory_mb": 256,
        "generate_plot": True,
    }
    result = run_md_operation(
        project_root=project_root,
        operation_id="md.msd",
        input_artifact_ids=["ART-..."],
        parameters=parameters,
    )

coordinates_unwrapped=False applies MDAnalysis NoJump to successive saved frames; this mode requires frame window start=0 and step=1. A non-sequential frame window is blocked so boundary unwrapping is never silently applied to skipped frames. This is only defensible when the saved-frame cadence is sufficient to resolve boundary crossings; the adapter records this limitation. Already-unwrapped coordinates must be declared with coordinates_unwrapped=True. The explicit source timestep is in ps; a selected frame stride is included in the effective lag-time basis. The diffusion fit delegates to the chem-scitoolkit API and records its source SHA, installed version, dimensionality and fit fraction.

## Expected records and failure behavior

Successful operations write compact JSON curves and, when plotting is available, publication figures under data/derived/md/. Both are registered using register_derived_artifact() with the true source Artifact IDs. An Analysis Run is stored under registry/analysis_runs/ and the existing registry/events/events.jsonl ledger; it records input/output IDs and hashes, exact parser/library versions, selections and atom-index mapping, units, time basis, cell/PBC, parameters, warnings and limitations.

Missing cell/PBC/topology/units/timestep/selection, unavailable optional tools, corrupt source hashes, unsupported trajectory formats and exceeded resource limits return a typed status=blocked result. No fallback guesses or synthetic values are supplied. A successful parse or curve calculation does not set scientific QC to passed.

## Synthetic tests

tests/test_md_postprocessing.py covers content recognition of CP2K .ener and multi-frame XYZ, energy-reader adapter provenance and memory cap, streaming force-field access, missing topology/units/cell/PBC/time/wrapping metadata, unavailable MDAnalysis, source SHA tampering, RDF/MSD dispatch, output Artifact parent lineage and Analysis Run hashes.

## Local Agent real-data acceptance (separate from synthetic tests)

Use the existing UCAS-C1 / Job 172158 project data first, only when already present and registered in the researcher-authorized workspace. Use other already-downloaded data only if that target sample is not available. Do not SSH to HPC, submit or re-run Slurm/CP2K, copy raw files into this public repository, alter source files or change scientific parameters to force a pass.

1. Verify the exact Data_analysis child-PR implementation SHA and chem-scitoolkit SHA recorded in the PR and this runbook.
2. In the existing project workspace, identify the registered CP2K .ener, position XYZ and force XYZ Artifact IDs. Record each original SHA-256, file size and format-detection result.
3. Run only the .ener reader and XYZ frame iterator first. Confirm parser versions, frame/atom counts, force-field source, units supplied by project metadata and that source SHAs are unchanged.
4. Only run RDF/MSD when the project already contains explicit topology/atom mapping, position units, time basis, constant cell and PBC, and a reviewed atom selection. Do not derive or guess these values from filenames, magnitudes or .out text.
5. Save acceptance logs, compact output summaries, key figures and diagnostics outside raw/source directories. Publish a report to the child PR containing workspace description (no secrets), OS/Python version, exact commit SHAs, Artifact IDs and hashes (not raw data), commands, outputs, blockers and links to diagnostic artifacts.
6. Mark real-data execution and scientific QC separately. If metadata is incomplete, report the exact typed blocker and stop; do not substitute synthetic data.

The Local Agent is the tester only. It must not modify algorithms, code, registries or this PR. Any implementation defect must be reported with a minimal reproducer for the online developer.
