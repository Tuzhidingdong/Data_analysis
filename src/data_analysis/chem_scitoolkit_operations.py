"""Artifact-backed adapters for the pinned chem-scitoolkit post-processing API."""
from __future__ import annotations

import importlib
import importlib.metadata
import json
import math
import re
import shutil
import uuid
from pathlib import Path
from typing import Any, Mapping, Sequence

from .artifact_store import load_artifact_record, register_derived_artifact, resolve_artifact_path
from .dft_provenance import create_dft_analysis_run_from_project
from .figure_source_data import artifact_summary, write_source_data_csv

OPERATION_VERSION = "1.0.0"


def _safe(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, bool)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if hasattr(value, "to_dict") and callable(value.to_dict):
        try:
            return _safe(value.to_dict(orient="records"))
        except TypeError:
            return _safe(value.to_dict())
    if hasattr(value, "tolist") and callable(value.tolist):
        return _safe(value.tolist())
    if isinstance(value, Mapping):
        return {str(key): _safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_safe(item) for item in value]
    if hasattr(value, "item") and callable(value.item):
        return _safe(value.item())
    if isinstance(value, Path):
        return str(value)
    return str(value)


def _toolkit_modules() -> dict[str, Any]:
    """Verify PEP 610 direct-url commit provenance before importing toolkit operations."""
    from .md_readers import CHEM_SCI_TOOLKIT_SOURCE_SHA, md_reader_capabilities

    capabilities = md_reader_capabilities()
    actual_sha = capabilities.get("chem_scitoolkit_source_sha")
    if (
        capabilities.get("chem_scitoolkit_source_verified") is not True
        or not isinstance(actual_sha, str)
        or actual_sha.lower() != CHEM_SCI_TOOLKIT_SOURCE_SHA.lower()
    ):
        raise RuntimeError(
            "chem-scitoolkit source is unavailable or not verified at the repository's exact pinned commit"
        )
    cp2k = importlib.import_module("my_sci_toolkit.simulation.cp2k")
    multiwfn = importlib.import_module("my_sci_toolkit.simulation.multiwfn")
    md_analysis = importlib.import_module("my_sci_toolkit.md.analysis")
    viz = importlib.import_module("my_sci_toolkit.viz")
    return {
        "cp2k": cp2k,
        "multiwfn": multiwfn,
        "md_analysis": md_analysis,
        "viz": viz,
        "source_sha": actual_sha,
        "version": importlib.metadata.version("chem-scitoolkit"),
    }


def _load_chem_scitoolkit() -> dict[str, Any]:
    """Compatibility entry point for DFT adapters using the verified toolkit loader."""
    return _toolkit_modules()


def _input_artifacts(project_root: Path, parameters: Mapping[str, Any]) -> tuple[list[str], list[dict[str, Any]], list[Path]]:
    raw = parameters.get("artifact_ids") or parameters.get("input_artifact_ids")
    if raw is None:
        one = parameters.get("artifact_id") or parameters.get("input_artifact_id")
        raw = [one] if one else []
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, Sequence) or not raw:
        raise ValueError("one or more registered input Artifact IDs are required")
    artifact_ids = list(dict.fromkeys(str(item) for item in raw))
    records, paths = [], []
    for artifact_id in artifact_ids:
        record = load_artifact_record(project_root, artifact_id)
        path = resolve_artifact_path(project_root, artifact_id)
        if not path.is_file() or path.is_symlink():
            raise ValueError(f"input Artifact is not a regular verified file: {artifact_id}")
        records.append(record)
        paths.append(path)
    return artifact_ids, records, paths


def _write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.write_text(
        json.dumps(_safe(payload), ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )


def _register(
    root: Path,
    path: Path,
    source_ids: Sequence[str],
    operation_id: str,
    *,
    format_id: str | None = None,
    provenance: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    return register_derived_artifact(
        root,
        path,
        source_artifact_ids=source_ids,
        format_id=format_id,
        source_class="manuscript_asset" if format_id in {"png_image", "svg_document"} else "computational_output",
        parser_id=f"chem-scitoolkit.{operation_id}",
        parser_version=OPERATION_VERSION,
        provenance={
            "operation_id": operation_id,
            "operation_version": OPERATION_VERSION,
            **dict(provenance or {}),
        },
        parse_status="not_attempted" if format_id in {"png_image", "svg_document"} else "parsed",
        parse_assurance="not_applicable" if format_id in {"png_image", "svg_document"} else "structurally_validated",
        quality_status="not_assessed",
        analysis_eligibility="not_assessed",
        use_status="undecided",
    )


def _frame_csv(frame: Any, output: Path) -> None:
    frame.to_csv(output, index=False, encoding="utf-8", lineterminator="\n")


def _make_publication_figure(viz: Any, fig: Any, output_stem: Path) -> list[Path]:
    profile = {
        "background": "white",
        "width_in": 7.0,
        "height_in": 5.0,
        "font_family": "Arial",
        "font_size": 8,
        "axis_line_width": 0.8,
        "line_width": 1.0,
        "tick_direction": "in",
        "tick_size": 3.0,
        "palette": "nature",
        "dpi": 600,
    }
    viz.apply_figure_profile(profile)
    paths = [
        viz.save_figure_profiled(fig, output_stem.with_suffix(".png"), profile),
        viz.save_figure_profiled(fig, output_stem.with_suffix(".svg"), profile),
    ]
    return [Path(item) for item in paths]


def _unavailable(operation_id: str, message: str, *, reason: str = "optional_dependency_unavailable") -> dict[str, Any]:
    return {
        "status": "unavailable",
        "operation_id": operation_id,
        "operation_version": OPERATION_VERSION,
        "unavailable": {"reason": reason, "message": message},
        "outputs": [],
        "evidence": {},
    }


def _run_cp2k_pdos_toolkit(
    root: Path,
    source_ids: Sequence[str],
    source_records: Sequence[Mapping[str, Any]],
    source_paths: Sequence[Path],
    parameters: Mapping[str, Any],
    modules: Mapping[str, Any],
) -> dict[str, Any]:
    """Gaussian-broaden state-resolved PDOS with exact plotting-array Source Data."""
    import re
    import numpy as np
    import matplotlib.pyplot as plt
    from .dft_readers import read_dft_file
    from .dft_pdos_plot import _label_for_dataset, _resolve_calculation_family

    if not 1 <= len(source_ids) <= 12:
        raise ValueError("dft.pdos.plot requires one to twelve registered CP2K PDOS Artifacts")
    datasets: list[dict[str, Any]] = []
    lineage_ids = list(source_ids)
    for artifact_id, record, path in zip(source_ids, source_records, source_paths):
        if record.get("format_id") != "cp2k_pdos":
            raise ValueError(f"Artifact {artifact_id} is not registered as cp2k_pdos")
        parsed = read_dft_file(path, format_id="cp2k_pdos", reader_id="cp2k-pdos-native")
        if parsed.get("status") != "parsed":
            raise ValueError(f"CP2K PDOS parse failed for {artifact_id}: {parsed.get('error') or parsed.get('status')}")
        if str(parsed.get("source_sha256", "")).lower() != str(record.get("sha256", "")).lower():
            raise ValueError(f"source Artifact SHA-256 changed during parsing: {artifact_id}")
        dataset = dict(parsed["data"])
        family, evidence, linked_input = _resolve_calculation_family(
            root, dict(record), path, parameters.get("calculation_family")
        )
        if family != "ground_state_dft":
            raise ValueError(
                f"Artifact {artifact_id} task family is {family} ({str(family).upper()}); "
                "only verified ground-state Kohn-Sham PDOS can be plotted"
            )
        dataset["calculation_family"] = family
        dataset["calculation_family_evidence"] = evidence
        dataset["artifact_id"] = artifact_id
        dataset["artifact_sha256"] = record["sha256"]
        dataset["source_file_name"] = str(record.get("original_name") or path.name)
        dataset["spin_channel"] = str(dataset.get("spin_channel") or "unspecified").upper()
        if linked_input and linked_input not in lineage_ids:
            lineage_ids.append(linked_input)
        datasets.append(dataset)

    requested_spins = {str(item).strip().upper() for item in (parameters.get("spin_channels") or []) if str(item).strip()}
    if requested_spins and not requested_spins.issubset({"ALPHA", "BETA"}):
        raise ValueError("spin_channels may contain only ALPHA and/or BETA")
    if requested_spins:
        selected = [
            (idx, dataset) for idx, dataset in enumerate(datasets)
            if dataset["spin_channel"] in requested_spins
        ]
        if not selected:
            raise ValueError(f"no PDOS Artifacts match spin channel(s) {sorted(requested_spins)}")
        datasets = [item[1] for item in selected]
        selected_indices = [item[0] for item in selected]
        source_ids = [source_ids[idx] for idx in selected_indices]
        source_records = [source_records[idx] for idx in selected_indices]
        source_paths = [source_paths[idx] for idx in selected_indices]
        lineage_ids = list(source_ids)
        for dataset in datasets:
            input_id = (dataset.get("calculation_family_evidence") or {}).get("input_artifact_id")
            if input_id and input_id not in lineage_ids:
                lineage_ids.append(str(input_id))

    sigma = float(parameters.get("sigma_hartree", 0.02))
    grid_step = float(parameters.get("grid_step_hartree", 0.001))
    energy_window = parameters.get("energy_window_ev", (-10.0, 5.0))
    if not isinstance(energy_window, Sequence) or isinstance(energy_window, (str, bytes)) or len(energy_window) != 2:
        raise ValueError("energy_window_ev must be a two-value [minimum, maximum] sequence")
    lower, upper = float(energy_window[0]), float(energy_window[1])
    if not np.isfinite([sigma, grid_step, lower, upper]).all() or sigma <= 0 or grid_step <= 0 or lower >= upper:
        raise ValueError("PDOS broadening and energy-window values must be finite; widths positive and minimum < maximum")

    requested = [str(item).strip().casefold() for item in (parameters.get("projection_selectors") or []) if str(item).strip()]
    if len(requested) != len(set(requested)):
        raise ValueError("projection_selectors contains duplicate labels")
    normalized_frames = []
    for dataset, path in zip(datasets, source_paths):
        channel = dataset["spin_channel"]
        normalized = modules["cp2k"].normalize_cp2k_pdos(
            [path],
            sigma_hartree=sigma,
            grid_step_hartree=grid_step,
            energy_alignment="fermi",
            spin_channels=[channel],
        )
        frame = normalized["data"]
        energy_column = next(
            (column for column in frame.columns if str(column).strip().casefold() in {"energy_[ev]", "energy_ev", "energy (ev)"}),
            None,
        )
        if energy_column is None:
            raise ValueError(f"chem-scitoolkit PDOS output for {path.name} has no energy column in eV")
        energy = frame[energy_column].to_numpy(dtype=float)
        if len(energy) < 2 or not np.isfinite(energy).all() or not np.all(np.diff(energy) > 0):
            raise ValueError(f"chem-scitoolkit returned an invalid energy grid for {path.name}")
        columns = []
        for column in frame.columns:
            if column == energy_column:
                continue
            label = str(column)
            orbital_match = re.search(r"(?<![a-z])[spdf](?![a-z])", label.casefold())
            orbital = orbital_match.group(0) if orbital_match else None
            if requested and not any(
                selector == label.casefold()
                or selector == (orbital or "")
                or label.casefold().startswith(selector)
                for selector in requested
            ):
                continue
            if not requested and orbital is None:
                continue
            values = frame[column].to_numpy(dtype=float)
            if values.shape != energy.shape or not np.isfinite(values).all():
                raise ValueError(f"chem-scitoolkit returned invalid projection values for {path.name}:{label}")
            # Spin-down is displayed below the baseline; Source Data stores this signed Y array.
            if channel == "BETA":
                values = -values
            columns.append((label, orbital or "other", values))
        if not columns:
            raise ValueError(f"no s/p/d/f projection columns were selected from {path.name}")
        normalized_frames.append((energy, columns, dataset, normalized.get("metadata") or {}))

    # The final x array is a common-grid crop. Curves on different toolkit grids are
    # interpolated onto that common grid before plotting; Source Data records those
    # exact post-interpolation arrays, not the pre-alignment inputs.
    common_min = max(float(item[0][0]) for item in normalized_frames)
    common_max = min(float(item[0][-1]) for item in normalized_frames)
    reference_energy = normalized_frames[0][0]
    energy_mask = (reference_energy >= max(lower, common_min)) & (reference_energy <= min(upper, common_max))
    plot_energy = reference_energy[energy_mask]
    if len(plot_energy) < 2:
        raise ValueError("normalized PDOS files have insufficient common energy coverage within the requested window")

    plot_series: list[dict[str, Any]] = []
    for energy, columns, dataset, metadata in normalized_frames:
        base_label = _label_for_dataset(dataset, dataset["artifact_id"])
        for label, orbital, values in columns:
            y = values[energy_mask] if np.array_equal(energy, reference_energy) else np.interp(plot_energy, energy, values)
            if not np.isfinite(y).all():
                raise ValueError("final PDOS plotting array contains non-finite values")
            series_label = f"{base_label} / {label}"
            plot_series.append({
                "artifact_id": dataset["artifact_id"],
                "source_file_name": dataset["source_file_name"],
                "label": series_label,
                "projection": label,
                "orbital": orbital,
                "spin_channel": dataset["spin_channel"],
                "energy_values_ev": plot_energy.tolist(),
                "values": y.tolist(),
                "projection_unit": "states/eV",
                "normalization_metadata": metadata,
            })
    if not plot_series:
        raise ValueError("no PDOS plotting series were produced")

    output_dir = root / "data" / "derived" / "chem_scitoolkit" / "dft_pdos_plot" / uuid.uuid4().hex[:12]
    output_dir.mkdir(parents=True, exist_ok=False)
    profile = {
        "background": "white", "width_in": 7.0, "height_in": 5.0,
        "font_family": "Arial", "font_size": 8, "axis_line_width": 0.8,
        "line_width": 1.0, "tick_direction": "in", "tick_size": 3.0,
        "palette": "nature", "dpi": 600,
    }
    modules["viz"].apply_figure_profile(profile)
    fig, ax = plt.subplots()
    try:
        for series in plot_series:
            ax.plot(series["energy_values_ev"], series["values"], label=series["label"])
        ax.axvline(0.0, linestyle="--", linewidth=0.8, color="black", label="E − E_F = 0 eV")
        ax.set_xlim(lower, upper)
        ax.set_xlabel("Energy − Fermi level (eV)")
        ax.set_ylabel("Projected density of states (states/eV)")
        ax.legend(frameon=False, fontsize="small")
        png_path = Path(modules["viz"].save_figure_profiled(fig, output_dir / "pdos.png", profile))
        svg_path = Path(modules["viz"].save_figure_profiled(fig, output_dir / "pdos.svg", profile))
    finally:
        plt.close(fig)

    columns: dict[str, list[Any]] = {"Energy_minus_EF_eV": plot_energy.tolist()}
    units = {"Energy_minus_EF_eV": "eV"}
    source_column_map = []
    used_names = {"Energy_minus_EF_eV"}
    for idx, series in enumerate(plot_series, start=1):
        base = re.sub(r"[^A-Za-z0-9_.-]+", "_", series["label"]).strip("_") or f"series_{idx}"
        name = base
        if name in used_names:
            name = f"{base}_{idx}"
        used_names.add(name)
        columns[name] = list(series["values"])
        units[name] = series["projection_unit"]
        source_column_map.append({
            "source_column": name,
            "label": series["label"],
            "artifact_id": series["artifact_id"],
            "projection": series["projection"],
            "orbital": series["orbital"],
            "spin_channel": series["spin_channel"],
        })
    source_path = output_dir / "pdos_source_data.csv"
    source_descriptor = write_source_data_csv(
        root, source_path,
        columns=columns, units=units,
        source_artifact_ids=lineage_ids,
        operation_id="dft.pdos.plot",
        operation_version=OPERATION_VERSION,
        provenance={
            "sigma_hartree": sigma,
            "grid_step_hartree": grid_step,
            "energy_alignment": "E_minus_Efermi",
            "energy_window_ev": [lower, upper],
            "source_column_map": source_column_map,
            "interpolation": "linear interpolation onto first input's energy grid within the common overlap; no extrapolation",
        },
    )
    descriptors = [
        _register(root, png_path, lineage_ids, "dft.pdos.plot", format_id="png_image",
                  provenance={"dpi": 600, "background": "white", "source_data_artifact_id": source_descriptor["artifact_id"]}),
        _register(root, svg_path, lineage_ids, "dft.pdos.plot", format_id="svg_document",
                  provenance={"source_data_artifact_id": source_descriptor["artifact_id"]}),
        source_descriptor,
    ]
    payload = {
        "operation_id": "dft.pdos.plot",
        "sigma_hartree": sigma,
        "grid_step_hartree": grid_step,
        "energy_alignment": "E_minus_Efermi",
        "energy_window_ev": [lower, upper],
        "source_artifacts": [
            {
                "artifact_id": dataset["artifact_id"],
                "sha256": dataset["artifact_sha256"],
                "source_file_name": dataset["source_file_name"],
                "spin_channel": dataset["spin_channel"],
                "calculation_family": dataset["calculation_family"],
                "calculation_family_evidence": dataset["calculation_family_evidence"],
            }
            for dataset in datasets
        ],
        "spin_channels": sorted({item["spin_channel"] for item in plot_series}),
        "projection_selectors": requested or ["all_detected_s_p_d_f"],
        "series": [
            {key: item[key] for key in ("label", "artifact_id", "projection", "orbital", "spin_channel")}
            for item in plot_series
        ],
        "source_data_column_map": source_column_map,
        "source_data_artifact_id": source_descriptor["artifact_id"],
        "source_data_sha256": source_descriptor["sha256"],
        "figure_outputs": [
            {"artifact_id": descriptors[0]["artifact_id"], "sha256": descriptors[0]["sha256"], "path": descriptors[0]["relative_path"], "source_data_artifact_id": source_descriptor["artifact_id"], "source_data_sha256": source_descriptor["sha256"]},
            {"artifact_id": descriptors[1]["artifact_id"], "sha256": descriptors[1]["sha256"], "path": descriptors[1]["relative_path"], "source_data_artifact_id": source_descriptor["artifact_id"], "source_data_sha256": source_descriptor["sha256"]},
        ],
    }
    result_path = output_dir / "result.json"
    _write_json(result_path, payload)
    result_descriptor = _register(root, result_path, lineage_ids, "dft.pdos.plot", format_id="json_records")
    descriptors.append(result_descriptor)
    analysis = create_dft_analysis_run_from_project(
        project_root=str(root),
        input_artifact_ids=lineage_ids,
        output_artifacts=descriptors,
        operation_id="dft.pdos.plot",
        operation_version=OPERATION_VERSION,
        parameters={
            "artifact_ids": list(source_ids),
            "sigma_hartree": sigma,
            "grid_step_hartree": grid_step,
            "energy_window_ev": [lower, upper],
            "energy_alignment": "fermi",
            "projection_selectors": requested,
        },
        software={
            "data-analysis": "0.3.0",
            "chem-scitoolkit": modules["version"],
            "chem-scitoolkit_source_sha": modules["source_sha"],
        },
        parser_id="chem-scitoolkit.normalize_cp2k_pdos",
        parser_version=OPERATION_VERSION,
        units={"energy": "eV", "projection": "states/eV"},
        status="completed",
        qc_status="not_assessed",
    )
    payload["analysis_run_id"] = analysis["analysis_run"]["analysis_run_id"]
    payload["analysis_run_path"] = analysis["record_path"]
    return {
        "status": "completed",
        "operation_id": "dft.pdos.plot",
        "operation_version": OPERATION_VERSION,
        "result": payload,
        "outputs": [
            {
                **artifact_summary(item),
                **({"source_data_artifact_id": source_descriptor["artifact_id"], "source_data_sha256": source_descriptor["sha256"]} if item in descriptors[:2] else {}),
            }
            for item in descriptors
        ],
        "output_artifacts": descriptors,
        "analysis_run_id": analysis["analysis_run"]["analysis_run_id"],
        "analysis_run_path": analysis["record_path"],
        "evidence": {
            "source_data_artifact_id": source_descriptor["artifact_id"],
            "source_data_sha256": source_descriptor["sha256"],
            "figure_artifact_ids": [descriptors[0]["artifact_id"], descriptors[1]["artifact_id"]],
        },
    }


def _run_chem_scitoolkit_operation_impl(operation_id: str, **parameters: Any) -> dict[str, Any]:
    """Execute a pinned chem-scitoolkit operation through verified Artifacts and AnalysisRun."""
    root = Path(parameters.get("project_root", "")).expanduser().resolve()
    if not root.is_dir():
        raise NotADirectoryError(root)
    try:
        modules = _toolkit_modules()
    except (ImportError, ModuleNotFoundError, RuntimeError, importlib.metadata.PackageNotFoundError) as exc:
        return _unavailable(operation_id, str(exc), reason="chem_scitoolkit_unavailable_or_unverified")

    source_ids, source_records, source_paths = _input_artifacts(root, parameters)
    if operation_id == "dft.pdos.plot":
        try:
            return _run_cp2k_pdos_toolkit(
                root, source_ids, source_records, source_paths, parameters, modules
            )
        except FileNotFoundError as exc:
            return _unavailable(operation_id, str(exc), reason="cp2k_pdos_executable_unavailable")

    output_dir = root / "data" / "derived" / "chem_scitoolkit" / operation_id.replace(".", "_") / (
        uuid.uuid4().hex[:12]
    )
    output_dir.mkdir(parents=True, exist_ok=False)
    cp2k, multiwfn, md_analysis, viz = (
        modules["cp2k"], modules["multiwfn"], modules["md_analysis"], modules["viz"]
    )
    payload: dict[str, Any]
    frame = None
    generated: list[Path] = []
    source_data = None

    if operation_id == "dft.charge.hirshfeld":
        frame = cp2k.parse_cp2k_hirshfeld_charges(source_paths[0])
        if frame.empty:
            raise ValueError("CP2K output contains no parseable Hirshfeld charge records")
        calibrated = False
        if parameters.get("valence_electrons") is not None or parameters.get("scaling_factors") is not None:
            if parameters.get("valence_electrons") is None or parameters.get("scaling_factors") is None:
                raise ValueError("valence_electrons and scaling_factors must be supplied together")
            frame = cp2k.estimate_hirshfeld_charges(
                frame,
                valence_electrons=parameters["valence_electrons"],
                scaling_factors=parameters["scaling_factors"],
            )
            calibrated = True
        frame = frame.copy()
        frame["charge_interpretation"] = (
            "approximate_calibrated_hirshfeld_estimate" if calibrated else "hirshfeld_not_bader"
        )
        payload = {
            "method": "hirshfeld",
            "is_bader": False,
            "approximate_calibrated_estimate": calibrated,
            "rows": len(frame),
            "limitations": [
                "Hirshfeld charges are not Bader density-basin charges.",
                "Calibrated estimates are approximate and depend on explicitly supplied valence/scaling values.",
            ],
        }

    elif operation_id == "dft.charge.bader":
        if parameters.get("expected_atoms") is None or parameters.get("valence_electrons") is None:
            raise ValueError(
                "dft.charge.bader requires explicit expected_atoms and valence_electrons "
                "to validate true Bader electron populations"
            )
        work_input = output_dir / ("_input_" + source_paths[0].name)
        shutil.copy2(source_paths[0], work_input)
        result = multiwfn.run_bader_charge_analysis(
            work_input,
            multiwfn_path=parameters.get("multiwfn_path"),
            grid_quality=int(parameters.get("grid_quality", 3)),
            valence_electrons=parameters.get("valence_electrons"),
        )
        message = str(result.get("message") or "")
        if result.get("status") == "unavailable" or (
            result.get("status") in {"error", "timeout"}
            and ("not found" in message.lower() or "executable" in message.lower())
        ):
            return _unavailable(
                operation_id,
                message or "Multiwfn is unavailable",
                reason="multiwfn_executable_unavailable",
            )
        if result.get("status") != "success":
            raise RuntimeError(message or f"Multiwfn Bader returned {result.get('status')}")
        frame = cp2k.parse_multiwfn_bader_output(
            str(result.get("stdout", "")),
            valence_electrons=parameters.get("valence_electrons"),
        )
        parsed_path = output_dir / "_bader_parsed.csv"
        _frame_csv(frame, parsed_path)
        frame = cp2k.load_bader_charges(
            parsed_path, valence_electrons=parameters.get("valence_electrons")
        )
        validation = cp2k.validate_bader_true_results(
            frame,
            expected_atoms=[(int(item[0]), str(item[1])) for item in parameters["expected_atoms"]],
            expected_electron_count=parameters.get("expected_electron_count"),
            tolerance=float(parameters.get("tolerance", 1.0e-3)),
            expected_total_charge=parameters.get("expected_total_charge"),
            charge_tolerance=parameters.get("charge_tolerance"),
        )
        payload = {
            "method": "true_multiwfn_density_basin",
            "validation": validation,
            "stdout": result.get("stdout"),
            "stderr": result.get("stderr"),
        }

    elif operation_id == "dft.cube.diff":
        if len(source_paths) != 2:
            raise ValueError("dft.cube.diff requires exactly two registered Cube Artifacts")
        first = cp2k.read_cube(source_paths[0], field_quantity=parameters.get("field_quantity", "unspecified"))
        second = cp2k.read_cube(source_paths[1], field_quantity=parameters.get("field_quantity", "unspecified"))
        compatibility = cp2k.validate_cube_compatibility(
            first, second, tolerance=float(parameters.get("tolerance", 1.0e-8))
        )
        if not compatibility.get("compatible"):
            raise ValueError("Cube grids are incompatible: " + ", ".join(compatibility["reasons"]))
        difference = cp2k.subtract_cube_fields(first, second, tolerance=float(parameters.get("tolerance", 1.0e-8)))
        array_path = output_dir / "cube_difference.npy"
        import numpy as np
        np.save(array_path, difference, allow_pickle=False)
        generated.append(array_path)
        payload = {
            "grid_dimensions": list(first["grid_dimensions"]),
            "field_quantity": first.get("field_quantity"),
            "compatibility": compatibility,
            "difference_shape": list(difference.shape),
            "difference_min": float(np.min(difference)),
            "difference_max": float(np.max(difference)),
            "difference_mean": float(np.mean(difference)),
            "array_artifact": array_path.name,
        }

    elif operation_id == "dft.vacuum.reference":
        import numpy as np
        cube = cp2k.read_cube(source_paths[0], field_quantity="electrostatic_potential")
        axis = int(parameters.get("axis", 2))
        if axis not in (0, 1, 2):
            raise ValueError("axis must be 0, 1 or 2")
        values = np.asarray(cube["values"], dtype=float)
        vectors = np.asarray(cube["voxel_vectors"], dtype=float)
        origin = np.asarray(cube["origin"], dtype=float)
        in_plane = [idx for idx in range(3) if idx != axis]
        normal = np.cross(vectors[in_plane[0]], vectors[in_plane[1]])
        normal /= np.linalg.norm(normal)
        direction = float(np.dot(vectors[axis], normal))
        coords = np.asarray([np.dot(origin + index * vectors[axis], normal) for index in range(values.shape[axis])])
        profile = values.mean(axis=tuple(idx for idx in range(3) if idx != axis))
        if str(cube.get("coordinate_unit", "angstrom")).lower() == "bohr":
            coords = coords * 0.529177210903
        if direction < 0:
            coords, profile = coords[::-1], profile[::-1]
        plateau = cp2k.detect_vacuum_plateau(
            coords,
            profile,
            z_min=float(parameters["z_min"]),
            z_max=float(parameters["z_max"]),
            max_spread=float(parameters["max_spread"]),
            max_abs_slope=float(parameters["max_abs_slope"]),
        )
        reference = cp2k.validate_vacuum_energy_reference(
            potential_quantity="electrostatic_potential",
            reference_zero=str(parameters["reference_zero"]),
            plateau_report=plateau,
            reference_energy_eV=float(parameters["reference_energy_eV"]),
            potential_source=str(parameters["potential_source"]),
            electronic_method=str(parameters["electronic_method"]),
            basis_formalism=str(parameters["basis_formalism"]),
            poisson_solver=str(parameters["poisson_solver"]),
            poisson_periodicity=str(parameters["poisson_periodicity"]),
            potential_sign_corrected=parameters.get("potential_sign_corrected") is True,
        )
        payload = {
            "axis": axis,
            "profile_coordinate_angstrom": coords.tolist(),
            "coordinate_unit": "angstrom",
            "profile_potential_hartree": profile.tolist(),
            "plateau_report": plateau,
            **reference,
        }

    elif operation_id == "md.cp2k.ener":
        frame = cp2k.read_cp2k_energy_file(source_paths[0])
        payload = {
            "columns": list(frame.columns),
            "units": {
                "step": "1", "time_fs": "fs", "kinetic_energy_au": "Ha",
                "temperature_k": "K", "potential_energy_au": "Ha",
                "conserved_quantity_au": "Ha", "used_time_s": "s",
            },
            "row_count": len(frame),
        }
        if parameters.get("plot") is True:
            import matplotlib.pyplot as plt
            x = frame["time_fs"].to_numpy(dtype=float) / 1000.0
            y_name = str(parameters.get("y_column", "conserved_quantity_au"))
            if y_name not in frame.columns or y_name in {"step", "time_fs"}:
                raise ValueError("y_column must select a physical CP2K energy/temperature/time field")
            y = frame[y_name].to_numpy(dtype=float)
            fig, ax = plt.subplots()
            try:
                ax.plot(x, y, label=y_name)
                ax.set_xlabel("Time [ps]")
                unit = "K" if y_name == "temperature_k" else "Ha" if y_name.endswith("_au") else "s"
                ax.set_ylabel(f"{y_name} [{unit}]")
                ax.legend()
                generated.extend(_make_publication_figure(viz, fig, output_dir / "cp2k_energy"))
            finally:
                plt.close(fig)
            source_data = {
                "columns": {"time_ps": x.tolist(), y_name: y.tolist()},
                "units": {"time_ps": "ps", y_name: unit},
            }

    elif operation_id == "md.cp2k.colvar":
        frame = cp2k.read_cp2k_colvar(source_paths[0])
        if frame.shape[1] == 0:
            raise ValueError("CP2K COLVAR input contains no data columns")
        if frame.shape[1] == 1:
            frame.columns = ["colvar_1"]
        elif frame.shape[1] == 2:
            frame.columns = ["step", "time_fs"]
        elif frame.shape[1] == 3:
            frame.columns = ["step", "time_fs", "metadynamics_potential"]
        else:
            frame.columns = [
                "step", "time_fs",
                *[f"colvar_{i}" for i in range(1, frame.shape[1] - 2)],
                "metadynamics_potential",
            ]
        payload = {"columns": list(frame.columns), "row_count": len(frame), "units": "CP2K native COLVAR units; column header metadata preserved when present"}

    elif operation_id == "md.diffusion.fit":
        time_ps = parameters.get("time_ps")
        msd_angstrom2 = parameters.get("msd_angstrom2")
        if time_ps is None or msd_angstrom2 is None:
            import pandas as pd
            frame_in = pd.read_csv(source_paths[0])
            time_column = str(parameters.get("time_column", "time_ps"))
            msd_column = str(parameters.get("msd_column", "msd_angstrom2"))
            if time_column not in frame_in or msd_column not in frame_in:
                raise ValueError("MSD input CSV must expose the explicitly selected time and MSD columns")
            time_ps = frame_in[time_column].to_list()
            msd_angstrom2 = frame_in[msd_column].to_list()
        diffusion, r_squared = md_analysis.calculate_diffusion_coefficient(
            time_ps, msd_angstrom2,
            dim=int(parameters.get("dim", 3)),
            fit_range_fraction=tuple(parameters.get("fit_range_fraction", (0.2, 0.8))),
        )
        payload = {
            "diffusion_coefficient_1e-9_m2_s": diffusion,
            "r_squared": r_squared,
            "time_unit": "ps",
            "msd_unit": "angstrom^2",
            "fit_range_fraction": list(parameters.get("fit_range_fraction", (0.2, 0.8))),
        }

    elif operation_id == "dft.vibrations.ase":
        from ase.io import read as ase_read
        atoms = ase_read(source_paths[0], index=parameters.get("index", -1))
        if getattr(atoms, "calc", None) is None:
            raise ValueError("ASE structure Artifact has no attached calculator; finite-difference vibrations cannot run")
        vibration_result = cp2k.ase_vibrational_analysis(
            atoms,
            mode_scope=str(parameters["mode_scope"]),
            selected_atom_indices=parameters.get("selected_atom_indices", ()),
            frozen_atom_indices=parameters.get("frozen_atom_indices", ()),
            name=output_dir / "ase-vibrations",
            delta=float(parameters.get("delta", 0.01)),
            nfree=int(parameters.get("nfree", 2)),
            method=str(parameters.get("method", "standard")),
            direction=str(parameters.get("direction", "central")),
            cleanup=bool(parameters.get("cleanup", False)),
        )
        payload = _safe(vibration_result)
        generated.extend(item for item in output_dir.rglob("*") if item.is_file() and item.name != "result.json")

    elif operation_id == "dft.thermochemistry.harmonic":
        frequencies = parameters.get("frequencies_cm1")
        if frequencies is None:
            import pandas as pd
            frame_in = pd.read_csv(source_paths[0])
            frequency_column = str(parameters.get("frequency_column", "frequency_cm1"))
            if frequency_column not in frame_in:
                raise ValueError("frequency Artifact must contain the explicitly selected frequency column")
            frequencies = frame_in[frequency_column].astype(float).tolist()
        payload = cp2k.ase_harmonic_thermochemistry(
            frequencies,
            temperature_K=float(parameters["temperature_K"]),
            mode_scope=str(parameters["mode_scope"]),
            selected_atom_indices=parameters.get("selected_atom_indices", ()),
            frozen_atom_indices=parameters.get("frozen_atom_indices", ()),
            masses_amu=parameters.get("masses_amu"),
            constraint_metadata=parameters.get("constraint_metadata"),
            imaginary_mode_policy=str(parameters.get("imaginary_mode_policy", "error")),
            near_zero_cm1=float(parameters.get("near_zero_cm1", 1.0)),
        )

    elif operation_id in {
        "dft.multiwfn.esp", "dft.multiwfn.elf", "dft.multiwfn.cohp", "dft.multiwfn.ldos"
    }:
        work_input = output_dir / ("_input_" + source_paths[0].name)
        shutil.copy2(source_paths[0], work_input)
        if operation_id == "dft.multiwfn.esp":
            result = multiwfn.run_esp_surface_analysis(
                work_input, multiwfn_path=parameters.get("multiwfn_path")
            )
        elif operation_id == "dft.multiwfn.elf":
            result = multiwfn.generate_elf_grid(
                work_input,
                grid_quality=int(parameters.get("grid_quality", 2)),
                multiwfn_path=parameters.get("multiwfn_path"),
            )
        elif operation_id == "dft.multiwfn.cohp":
            result = multiwfn.calculate_cohp_fragments(
                work_input,
                fragment_1=str(parameters["fragment_1"]),
                fragment_2=str(parameters["fragment_2"]),
                energy_range=str(parameters.get("energy_range", "-12,4,2")),
                multiwfn_path=parameters.get("multiwfn_path"),
            )
        else:
            result = multiwfn.calculate_ldos_atom(
                work_input,
                atom_index=int(parameters["atom_index"]),
                multiwfn_path=parameters.get("multiwfn_path"),
            )
        message = str(result.get("message") or "")
        if result.get("status") == "unavailable" or (
            result.get("status") in {"error", "timeout"}
            and ("not found" in message.lower() or "executable" in message.lower())
        ):
            return _unavailable(
                operation_id,
                message or "Multiwfn is unavailable",
                reason="multiwfn_executable_unavailable",
            )
        if result.get("status") != "success" or result.get("returncode") != 0:
            raise RuntimeError(message or f"Multiwfn operation failed: {result.get('status')}")
        payload = {
            "status": result.get("status"),
            "returncode": result.get("returncode"),
            "stdout": result.get("stdout"),
            "stderr": result.get("stderr"),
            "working_directory": str(output_dir),
        }
        generated.extend(item for item in output_dir.rglob("*") if item.is_file() and not item.name.startswith("_input_"))

    elif operation_id == "viz.panel.collage":
        import matplotlib.pyplot as plt
        rows = int(parameters["rows"])
        cols = int(parameters["cols"])
        labels = parameters.get("labels")
        fig = viz.create_panel_collage(
            source_paths, rows=rows, cols=cols, labels=labels,
            figsize=tuple(parameters.get("figsize", (7.0, 5.0))),
        )
        try:
            generated.extend(_make_publication_figure(viz, fig, output_dir / "panel_collage"))
        finally:
            plt.close(fig)
        labels_effective = list(labels or [f"({chr(97 + i)})" for i in range(len(source_paths))])
        if len(labels_effective) != len(source_paths):
            raise ValueError("labels must contain exactly one label per panel input")
        payload = {
            "panel_count": len(source_paths),
            "rows": rows,
            "cols": cols,
            "labels": labels_effective,
            "layout_order": "input_artifact_ids order",
        }
        source_data = {
            "columns": {
                "panel_index": list(range(1, len(source_paths) + 1)),
                "source_artifact_id": source_ids,
                "source_sha256": [str(item.get("sha256")) for item in source_records],
                "panel_label": labels_effective[:len(source_paths)],
                "row": [(i // cols) + 1 for i in range(len(source_paths))],
                "column": [(i % cols) + 1 for i in range(len(source_paths))],
            },
            "units": {
                "panel_index": "1", "source_artifact_id": "identifier",
                "source_sha256": "sha256", "panel_label": "label", "row": "1", "column": "1",
            },
            "provenance": {"rows": rows, "cols": cols, "panel_order": "input_artifact_ids order"},
        }

    else:
        return {
            "status": "unsupported_operation", "operation_id": operation_id,
            "error": "No chem-scitoolkit adapter is registered for this operation.",
        }

    # External tools write only inside the per-run staging directory. Preserve their
    # emitted tables/images and register all of them as children of verified inputs.
    if frame is not None:
        payload["table_columns"] = list(frame.columns)
    source_descriptor = None
    if source_data is not None:
        source_path = output_dir / "cp2k_energy_source_data.csv"
        source_descriptor = write_source_data_csv(
            root, source_path,
            columns=source_data["columns"],
            units=source_data.get("units", {}),
            source_artifact_ids=source_ids,
            operation_id=operation_id,
            operation_version=OPERATION_VERSION,
            provenance=source_data.get("provenance", {}),
        )
        payload.update({
            "source_data_artifact_id": source_descriptor["artifact_id"],
            "source_data_sha256": source_descriptor["sha256"],
        })
    result_path = output_dir / "result.json"
    _write_json(result_path, payload)
    descriptors = [_register(root, result_path, source_ids, operation_id, format_id="json_records")]
    if frame is not None:
        table_path = output_dir / "results.csv"
        _frame_csv(frame, table_path)
        descriptors.append(_register(root, table_path, source_ids, operation_id, format_id="csv_table"))
    for path in generated:
        if not path.is_file() or path.name.startswith("_input_") or path == result_path:
            continue
        fmt = {
            ".png": "png_image", ".svg": "svg_document", ".tif": "tiff_image",
            ".tiff": "tiff_image", ".cube": "gaussian_cube", ".npy": "numpy_array",
            ".csv": "csv_table", ".dat": "text_table", ".txt": "text_document",
            ".out": "text_document", ".json": "json_records",
        }.get(path.suffix.lower())
        if fmt is not None:
            descriptors.append(_register(root, path, source_ids, operation_id, format_id=fmt))
    if source_descriptor is not None:
        descriptors.append(source_descriptor)

    analysis = create_dft_analysis_run_from_project(
        project_root=str(root),
        input_artifact_ids=source_ids,
        output_artifacts=descriptors,
        operation_id=operation_id,
        operation_version=OPERATION_VERSION,
        parameters=_safe(dict(parameters)),
        software={
            "data-analysis": "0.3.0",
            "chem-scitoolkit": modules["version"],
            "chem-scitoolkit_source_sha": modules["source_sha"],
        },
        parser_id=f"chem-scitoolkit.{operation_id}",
        parser_version=OPERATION_VERSION,
        status="completed",
        qc_status="not_assessed",
        warnings=list(payload.get("warnings") or []),
    )
    response = {
        "status": "completed",
        "operation_id": operation_id,
        "operation_version": OPERATION_VERSION,
        "result": _safe(payload),
        "outputs": [artifact_summary(item) for item in descriptors],
        "output_artifacts": descriptors,
        "analysis_run_id": analysis["analysis_run"]["analysis_run_id"],
        "analysis_run_path": analysis["record_path"],
        "evidence": {},
    }
    if source_data is not None:
        response["evidence"] = {
            "source_data_artifact_id": source_descriptor["artifact_id"],
            "source_data_sha256": source_descriptor["sha256"],
        }
    response["result"]["analysis_run_id"] = analysis["analysis_run"]["analysis_run_id"]
    response["result"]["analysis_run_path"] = analysis["record_path"]
    return response


def run_chem_scitoolkit_operation(operation_id: str, **parameters: Any) -> dict[str, Any]:
    """Translate absent optional runtimes into explicit fail-closed availability states."""
    try:
        return _run_chem_scitoolkit_operation_impl(operation_id, **parameters)
    except ImportError as exc:
        return _unavailable(
            operation_id,
            str(exc),
            reason="optional_dependency_unavailable",
        )


def attach_scf_source_data(project_root: str | Path, result: dict[str, Any]) -> dict[str, Any]:
    """Attach one exact CSV per SCF PNG using the rows passed to each plotted series."""
    root = Path(project_root).expanduser().resolve()
    source_id = str(result["source_artifact_id"])
    records_artifact = next(
        item for item in result.get("derived_artifacts", [])
        if str(item.get("relative_path", "")).endswith("scf_records.json")
    )
    records_path = resolve_artifact_path(root, records_artifact["artifact_id"])
    payload = json.loads(records_path.read_text(encoding="utf-8"))
    source_descriptors = []
    source_data_links = []
    for plot in payload.get("plots", []):
        raw_unit = str(plot["energy_unit"])
        unit_key = "ha" if raw_unit.casefold() in {"hartree", "a.u.", "au", "atomic_unit"} else re.sub(r"[^a-z0-9]+", "_", raw_unit.casefold()).strip("_")
        unit_label = "Ha" if unit_key == "ha" else raw_unit
        segment_lookup = {
            item["segment_id"]: item for item in payload.get("scf_segments", [])
        }
        columns: dict[str, list[Any]] = {
            "segment_id": [], "series_index": [], "source_line_number": [], "scf_step": [],
            f"total_energy_{unit_key}": [], "delta_scf_step": [], f"delta_energy_{unit_key}": [],
        }
        for plotted in plot.get("segments", []):
            segment = segment_lookup.get(plotted["segment_id"])
            if segment is None:
                raise ValueError(f"SCF plot refers to missing segment {plotted['segment_id']}")
            selected_lines = {int(item) for item in plotted.get("source_line_numbers", [])}
            for row in segment.get("iterations", []):
                line_number = int(row["source_line_number"])
                if selected_lines and line_number not in selected_lines:
                    continue
                columns["segment_id"].append(segment["segment_id"])
                columns["series_index"].append(plotted["series_index"])
                columns["source_line_number"].append(line_number)
                columns["scf_step"].append(int(row["iteration"]))
                columns[f"total_energy_{unit_key}"].append(float(row["total_energy"]))
                delta = row.get("energy_change")
                columns["delta_scf_step"].append(None if delta is None else int(row["iteration"]))
                columns[f"delta_energy_{unit_key}"].append(None if delta is None else float(delta))
        stem = Path(str(plot["relative_path"])).stem
        target = root / Path(str(plot["relative_path"])).with_name(
            f"{stem}-{uuid.uuid4().hex[:8]}_source_data.csv"
        )
        descriptor = write_source_data_csv(
            root, target,
            columns=columns,
            units={
                "segment_id": "identifier", "series_index": "1", "source_line_number": "1",
                "scf_step": "1", f"total_energy_{unit_key}": unit_label,
                "delta_scf_step": "1", f"delta_energy_{unit_key}": unit_label,
            },
            source_artifact_ids=[source_id],
            operation_id="dft.scf.convergence.plot",
            provenance={"figure_path": plot["relative_path"], "source_records_artifact_id": records_artifact["artifact_id"]},
        )
        source_descriptors.append(descriptor)
        source_data_links.append({
            "figure_path": plot["relative_path"],
            "source_data_artifact_id": descriptor["artifact_id"],
            "source_data_sha256": descriptor["sha256"],
            "source_data_path": descriptor["relative_path"],
        })
    all_outputs = list(result.get("derived_artifacts", [])) + source_descriptors
    analysis = create_dft_analysis_run_from_project(
        project_root=str(root),
        input_artifact_ids=[source_id],
        output_artifacts=all_outputs,
        operation_id="dft.scf.convergence.plot",
        operation_version="1.0.0",
        parameters={"source_data_artifact_ids": [item["artifact_id"] for item in source_descriptors]},
        software={"data-analysis": "0.3.0", "source_data_exporter": "1.0.0"},
        parser_id="data_analysis.figure_source_data",
        parser_version="1.0.0",
        status="completed",
        qc_status="not_assessed",
    )
    result["source_data_artifacts"] = [
        {
            **artifact_summary(descriptor),
            **link,
        }
        for descriptor, link in zip(source_descriptors, source_data_links)
    ]
    result["derived_artifacts"] = all_outputs
    result["evidence"] = {
        "source_data_artifact_links": source_data_links,
        "source_data_artifact_ids": [item["artifact_id"] for item in source_descriptors],
        "source_data_sha256": [item["sha256"] for item in source_descriptors],
        "analysis_run_id": analysis["analysis_run"]["analysis_run_id"],
        "analysis_run_path": analysis["record_path"],
    }
    if len(source_data_links) == 1:
        result["evidence"].update({
            "source_data_artifact_id": source_data_links[0]["source_data_artifact_id"],
            "source_data_sha256": source_data_links[0]["source_data_sha256"],
        })
    result["analysis_run_id"] = analysis["analysis_run"]["analysis_run_id"]
    result["analysis_run_path"] = analysis["record_path"]
    return result


def attach_cube_slice_source_data(
    project_root: str | Path,
    result: dict[str, Any],
    parameters: Mapping[str, Any],
) -> dict[str, Any]:
    """Re-extract the exact slice arrays and publish a table matching the pcolormesh Z grid."""
    import numpy as np
    from .dft_cube_slice import extract_cube_slice

    root = Path(project_root).expanduser().resolve()
    volume_id = str(result["volume_artifact_id"])
    metadata_id = str(parameters["metadata_artifact_id"])
    volume_path = resolve_artifact_path(root, volume_id)
    metadata_path = resolve_artifact_path(root, metadata_id)
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    volume = np.load(volume_path, mmap_mode="r", allow_pickle=False)
    extracted = extract_cube_slice(
        volume,
        metadata,
        axis=parameters["axis"],
        index=parameters.get("index"),
        coordinate_angstrom=parameters.get("coordinate_angstrom"),
    )
    xx = np.asarray(extracted["x_coordinates_angstrom"], dtype=float)
    yy = np.asarray(extracted["y_coordinates_angstrom"], dtype=float)
    zz = np.asarray(extracted["values"], dtype=float)
    if xx.shape != zz.shape or yy.shape != zz.shape:
        raise ValueError("slice plotting grid and extracted scalar data have inconsistent shapes")
    field_unit = str(metadata.get("field", {}).get("unit") or "unknown")
    output_dir = root / "data" / "derived" / "cube_slices"
    output_dir.mkdir(parents=True, exist_ok=True)
    target = output_dir / (
        f"cube-slice-{volume_id}-{extracted['axis'].lower()}-{extracted['index']}-"
        f"{uuid.uuid4().hex[:8]}_source_data.csv"
    )
    descriptor = write_source_data_csv(
        root, target,
        columns={
            "X_angstrom": xx.ravel(order="C").tolist(),
            "Y_angstrom": yy.ravel(order="C").tolist(),
            "slice_value": zz.ravel(order="C").tolist(),
        },
        units={"X_angstrom": "angstrom", "Y_angstrom": "angstrom", "slice_value": field_unit},
        source_artifact_ids=[volume_id, metadata_id],
        operation_id="dft.cube.slice.plot",
        provenance={"slice": result["slice"], "plot_grid_shape": list(zz.shape)},
    )
    output_descriptors = [
        item for item in result.get("output_artifacts", {}).values()
        if isinstance(item, Mapping) and item.get("artifact_id")
    ]
    output_descriptors.append(descriptor)
    analysis = create_dft_analysis_run_from_project(
        project_root=str(root),
        input_artifact_ids=[volume_id, metadata_id],
        output_artifacts=output_descriptors,
        operation_id="dft.cube.slice.plot",
        operation_version="1.0.0",
        parameters={
            "axis": extracted["axis"], "index": extracted["index"],
            "selected_coordinate_angstrom": extracted["selected_coordinate_angstrom"],
            "source_data_artifact_id": descriptor["artifact_id"],
        },
        software={"data-analysis": "0.3.0", "source_data_exporter": "1.0.0"},
        parser_id="data_analysis.figure_source_data",
        parser_version="1.0.0",
        status="completed",
        qc_status="not_assessed",
    )
    result["output_artifacts"]["source_data"] = descriptor
    result["evidence"] = {
        "source_data_artifact_id": descriptor["artifact_id"],
        "source_data_sha256": descriptor["sha256"],
        "analysis_run_id": analysis["analysis_run"]["analysis_run_id"],
        "analysis_run_path": analysis["record_path"],
    }
    result["analysis_run_id"] = analysis["analysis_run"]["analysis_run_id"]
    result["analysis_run_path"] = analysis["record_path"]
    return result
