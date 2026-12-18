"""Unified command-line entry point for the XRD analysis subsystem."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from data_analysis.xrd_backends.protocols import build_blocked_result
from data_analysis.xrd_backends.pyfai_adapter import integrate_2d_frame, integrate_2d_series
from data_analysis.xrd_series import (
    analyze_xrd_series,
    plot_xrd_series_heatmap,
    run_batch_xrd_workflow,
)

from data_analysis.xrd_cif_library import index_cif_library
from data_analysis.xrd_cif_fetch import fetch_cifs_online
from data_analysis.xrd_diagnostics import diagnose_refinement
from data_analysis.xrd_phase_search import review_phase_search, run_phase_search
from data_analysis.xrd_qpa import quantitative_phase_analysis
from data_analysis.xrd_refinement import refine_xrd
from data_analysis.xrd_backends.pymatgen_sim import simulate_pattern
from data_analysis.xrd_backends.rietx_adapter import run_rietx_refinement
from data_analysis.xrd_cross_validate import compare_refinement_runs
from data_analysis.xrd_evidence import build_xrd_evidence_package
from data_analysis.xrd_plotting import plot_phase_comparison, plot_rietveld_fit


def _range(value: str) -> tuple[float, float]:
    try:
        low_text, high_text = value.split(",", maxsplit=1)
        low, high = float(low_text), float(high_text)
    except (TypeError, ValueError) as exc:
        raise argparse.ArgumentTypeError("range must be LOWER,UPPER") from exc
    if not (0 <= low < high <= 180):
        raise argparse.ArgumentTypeError("range must satisfy 0 <= LOWER < UPPER <= 180")
    return low, high


def _json_file(path: Path, label: str) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read {label} JSON from {path}: {exc}") from exc


def _json_list(payload: Any, field: str, label: str) -> list[Any]:
    values = payload.get(field) if isinstance(payload, dict) else payload
    if not isinstance(values, list):
        raise ValueError(f"{label} JSON must be a list or contain a {field} list")
    return values


def _azimuth_range(value: str) -> tuple[float, float]:
    try:
        lower_text, upper_text = value.split(",", maxsplit=1)
        lower, upper = float(lower_text), float(upper_text)
    except (TypeError, ValueError) as exc:
        raise argparse.ArgumentTypeError("azimuth range must be LOWER,UPPER") from exc
    if not (-180.0 <= lower < upper <= 180.0):
        raise argparse.ArgumentTypeError(
            "azimuth range must satisfy -180 <= LOWER < UPPER <= 180"
        )
    return lower, upper


def _calibration_kwargs(args: argparse.Namespace) -> dict[str, Any]:
    if args.poni_file is not None:
        return {"poni_file": args.poni_file}
    calibration = _json_file(args.calibration_json, "pyFAI calibration")
    if not isinstance(calibration, dict):
        raise ValueError("pyFAI calibration JSON must contain an object")
    return {"calibration": calibration}


def _add_2d_options(command: argparse.ArgumentParser) -> None:
    calibration = command.add_mutually_exclusive_group(required=True)
    calibration.add_argument("--poni-file", type=Path)
    calibration.add_argument("--calibration-json", type=Path)
    command.add_argument("--npt", type=int, default=2000)
    command.add_argument(
        "--radial-unit", choices=("2th_deg", "q_A^-1", "q_nm^-1"), default="2th_deg"
    )
    command.add_argument("--mask-file", type=Path)
    command.add_argument("--dark-file", type=Path)
    command.add_argument("--flat-file", type=Path)
    command.add_argument("--polarization-factor", type=float)
    command.add_argument("--azimuth-range", type=_azimuth_range)


def _emit(result: Any) -> int:
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str, allow_nan=False))
    return 2 if isinstance(result, dict) and result.get("status") == "BLOCKED" else 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="da-xrd",
        description="Unified XRD CIF indexing, simulation, phase search, refinement and diagnostics.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    cif_fetch = sub.add_parser("cif-fetch", help="fetch bounded candidate CIFs from COD or Materials Project")
    cif_fetch.add_argument("--output-dir", required=True, type=Path)
    cif_fetch.add_argument("--allowed-elements", required=True, nargs="+")
    cif_fetch.add_argument("--include-elements", nargs="+")
    cif_fetch.add_argument("--exclude-elements", nargs="+")
    cif_fetch.add_argument("--source", choices=("cod", "mp"), default="cod")
    cif_fetch.add_argument("--max-cifs", type=int, default=50)
    cif_fetch.add_argument("--max-per-phase", type=int, default=2)
    cif_fetch.add_argument("--retries", type=int, default=3)
    cif_fetch.add_argument("--cod-base-url", default="https://www.crystallography.net/cod")
    cif_fetch.add_argument("--allow-http-fallback", action="store_true")

    cif = sub.add_parser("cif-index", help="index an explicitly supplied local CIF library (read-only)")
    cif_source = cif.add_mutually_exclusive_group(required=True)
    cif_source.add_argument("--cif-dir", type=Path)
    cif_source.add_argument("--cif-file", type=Path, action="append")
    cif.add_argument("--include-elements", nargs="+")
    cif.add_argument("--allowed-elements", nargs="+")
    cif.add_argument("--exclude-elements", nargs="+")
    cif.add_argument("--source-tag")

    simulate = sub.add_parser("simulate", help="simulate a theoretical powder pattern from one CIF")
    simulate.add_argument("--cif", required=True, type=Path)
    simulate.add_argument("--wavelength-angstrom", required=True, type=float)
    simulate.add_argument("--two-theta-range", type=_range, default=(5.0, 90.0))
    simulate.add_argument("--symprec", type=float, default=0.01)

    search = sub.add_parser("phase-search", help="run DARA/BGMN multi-phase candidate search")
    search.add_argument("--input", required=True, type=Path)
    search.add_argument("--cif-dir", required=True, type=Path)
    search.add_argument("--output-dir", required=True, type=Path)
    search.add_argument("--wavelength-angstrom", required=True, type=float)
    search.add_argument("--geometry", required=True)
    search.add_argument("--allowed-elements", nargs="+")
    search.add_argument("--max-phases", type=int, default=4)
    search.add_argument("--instrument-profile", type=Path)
    search.add_argument("--bgmn-executable", type=Path)

    review = sub.add_parser("phase-review", help="review persisted phase-search candidate evidence")
    review.add_argument("--candidates-json", required=True, type=Path)

    refine = sub.add_parser("refine", help="run staged GSAS-II Rietveld, Le Bail or Pawley refinement")
    refine.add_argument("--input", required=True, type=Path)
    refine.add_argument("--phase", required=True, type=Path, action="append")
    refine.add_argument("--output-dir", required=True, type=Path)
    refine.add_argument("--wavelength-angstrom", required=True, type=float)
    refine.add_argument("--geometry", required=True)
    refine.add_argument("--method", choices=("rietveld", "le_bail", "pawley"), default="rietveld")
    refine.add_argument("--profile-mode", choices=("fast", "balanced", "high_accuracy"), default="balanced")
    refine.add_argument("--instrument-profile", type=Path)
    refine.add_argument("--instrument-profile-calibrated", action="store_true")
    refine.add_argument("--initial-shift", type=float)
    zero_group = refine.add_mutually_exclusive_group()
    zero_group.add_argument("--refine-zero", dest="refine_zero", action="store_true")
    zero_group.add_argument("--lock-zero", dest="refine_zero", action="store_false")
    refine.set_defaults(refine_zero=None)
    refine.add_argument("--lock-shift", action="store_true")
    refine.add_argument("--lock-cell", action="store_true")
    refine.add_argument(
        "--profile-broadening-mode",
        choices=("auto", "single_w", "single_x", "full_uvwxy"),
        default="auto",
    )
    refine.add_argument("--gsas2-path", type=Path)
    refine.add_argument("--gsas2-python", type=Path)
    refine.add_argument("--internal-standard-json", type=Path)
    refine.add_argument("--march-dollase-json", type=Path)
    refine.add_argument("--preferred-orientation", action="store_true")
    refine.add_argument("--residual-asymmetry", action="store_true")

    qpa = sub.add_parser("qpa", help="calculate quantitative phase fractions from refined phase results")
    qpa.add_argument("--phase-results-json", required=True, type=Path)
    qpa.add_argument("--output-dir", required=True, type=Path)
    qpa.add_argument("--internal-standard-json", type=Path)
    qpa.add_argument("--method", choices=("rietveld", "le_bail", "pawley"), default="rietveld")

    diagnose = sub.add_parser("diagnose", help="run deterministic refinement diagnostics from JSON inputs")
    diagnose.add_argument("--input-json", required=True, type=Path)
    diagnose.add_argument("--output-dir", type=Path)

    rietx = sub.add_parser("rietx-refine", help="run rietx refinement in an isolated Python 3.11+ runtime")
    rietx.add_argument("--request-json", required=True, type=Path)
    rietx.add_argument("--output-dir", required=True, type=Path)
    rietx.add_argument("--rietx-python", type=Path)

    cross = sub.add_parser("cross-validate", help="compare two persisted refinement reports")
    cross.add_argument("--primary-report", required=True, type=Path)
    cross.add_argument("--secondary-report", required=True, type=Path)
    cross.add_argument("--output-dir", required=True, type=Path)
    cross.add_argument("--cell-rel-tolerance", type=float, default=0.005)
    cross.add_argument("--qpa-abs-tolerance-pct", type=float, default=3.0)
    cross.add_argument("--rwp-diff-threshold", type=float, default=3.0)

    plot_rietveld = sub.add_parser("plot-rietveld", help="export publication-grade Rietveld fit plots")
    plot_rietveld.add_argument("--profile-csv", required=True, type=Path)
    plot_rietveld.add_argument("--output-dir", required=True, type=Path)
    plot_rietveld.add_argument("--refinement-report-json", type=Path)
    plot_rietveld.add_argument("--bragg-positions-json", type=Path)
    plot_rietveld.add_argument("--title")
    plot_rietveld.add_argument("--wavelength-angstrom", type=float)
    plot_rietveld.add_argument("--two-theta-range", type=_range)

    plot_phase = sub.add_parser("plot-phase-comparison", help="plot experimental data against candidate peak references")
    plot_phase.add_argument("--pattern", required=True, type=Path, help="experimental CSV or JSON pattern")
    plot_phase.add_argument("--simulated-patterns-json", required=True, type=Path)
    plot_phase.add_argument("--output-dir", required=True, type=Path)
    plot_phase.add_argument("--wavelength-angstrom", required=True, type=float)
    plot_phase.add_argument("--title")
    plot_phase.add_argument("--two-theta-range", type=_range)
    plot_phase.add_argument("--min-prominence", type=float)

    evidence = sub.add_parser("export-evidence", help="export a source-linked XRD Evidence Package")
    evidence.add_argument("--output-dir", required=True, type=Path)
    evidence.add_argument("--sample-id", required=True)
    evidence.add_argument("--scan-manifest-json", type=Path)
    evidence.add_argument("--phase-search-json", type=Path)
    evidence.add_argument("--refinement-report-json", type=Path)
    evidence.add_argument("--qpa-report-json", type=Path)
    evidence.add_argument("--diagnostics-json", type=Path)
    evidence.add_argument("--figure-manifest-json", type=Path)
    evidence.add_argument("--cross-modal-links-json", type=Path)

    batch = sub.add_parser(
        "batch", help="run explicitly configured per-sample XRD workflows"
    )
    batch.add_argument("--samples-json", required=True, type=Path)
    batch.add_argument("--output-dir", required=True, type=Path)

    series = sub.add_parser(
        "series", help="track explicit ordered in-situ XRD frames and ROIs"
    )
    series.add_argument("--frames-json", required=True, type=Path)
    series.add_argument("--roi-json", required=True, type=Path)
    series.add_argument("--output-dir", required=True, type=Path)
    series.add_argument("--wavelength-angstrom", required=True, type=float)
    series.add_argument("--state-variable", required=True)
    series.add_argument("--state-unit", required=True)
    series.add_argument("--peak-match-tolerance-deg", type=float, default=0.15)
    series.add_argument("--peak-prominence-threshold", type=float, default=0.0)
    series.add_argument("--instrument-profile-calibrated", action="store_true")

    heatmap = sub.add_parser(
        "series-heatmap", help="export the heatmap from a serialized series result"
    )
    heatmap.add_argument("--series-result-json", required=True, type=Path)
    heatmap.add_argument("--output-dir", required=True, type=Path)
    heatmap.add_argument("--title")
    heatmap.add_argument("--intensity-unit", default="counts")

    integrate = sub.add_parser(
        "integrate-2d", help="integrate one explicitly calibrated detector image"
    )
    integrate.add_argument("--frame", required=True, type=Path)
    integrate.add_argument("--output-dir", required=True, type=Path)
    _add_2d_options(integrate)

    integrate_series = sub.add_parser(
        "integrate-2d-series", help="integrate an explicit list of detector images"
    )
    integrate_series.add_argument("--frames-json", required=True, type=Path)
    integrate_series.add_argument("--output-dir", required=True, type=Path)
    _add_2d_options(integrate_series)

    return parser


_NEW_SUBCOMMANDS = frozenset({
    "cif-index", "cif-fetch", "simulate", "phase-search", "phase-review", "refine", "qpa", "diagnose",
    "rietx-refine", "cross-validate", "plot-rietveld", "plot-phase-comparison", "export-evidence",
    "batch", "series", "series-heatmap", "integrate-2d", "integrate-2d-series",
})


def main(argv: Sequence[str] | None = None) -> int:
    """Run the requested XRD operation; preserve the legacy parse/peaks CLI."""
    arguments = list(argv) if argv is not None else list(sys.argv[1:])
    if arguments and arguments[0] not in _NEW_SUBCOMMANDS and arguments[0] not in {"-h", "--help"}:
        from data_analysis import xrd as legacy_xrd

        # The legacy entry point reads sys.argv directly and intentionally keeps
        # its no-argument signature; bridge the supplied arguments without changing xrd.py.
        original_argv = sys.argv
        try:
            sys.argv = [original_argv[0], *arguments]
            return legacy_xrd.main()
        finally:
            sys.argv = original_argv

    parser = _parser()
    args = parser.parse_args(arguments)
    try:
        if args.command == "cif-fetch":
            return _emit(fetch_cifs_online(
                args.output_dir,
                allowed_elements=args.allowed_elements,
                include_elements=args.include_elements,
                exclude_elements=args.exclude_elements,
                source=args.source,
                max_cifs=args.max_cifs,
                max_per_phase=args.max_per_phase,
                retries=args.retries,
                cod_base_url=args.cod_base_url,
                allow_http_fallback=args.allow_http_fallback,
            ))

        if args.command == "cif-index":
            index = index_cif_library(
                args.cif_dir,
                cif_files=args.cif_file,
                include_elements=args.include_elements,
                allowed_elements=args.allowed_elements,
                exclude_elements=args.exclude_elements,
                source_tag=args.source_tag,
            )
            return _emit(index.to_dict())

        if args.command == "simulate":
            result = simulate_pattern(
                args.cif,
                wavelength_angstrom=args.wavelength_angstrom,
                two_theta_range=args.two_theta_range,
                symprec=args.symprec,
            )
            return _emit(result)

        if args.command == "phase-search":
            result = run_phase_search(
                args.input,
                args.output_dir,
                cif_database_dir=args.cif_dir,
                wavelength_angstrom=args.wavelength_angstrom,
                geometry=args.geometry,
                allowed_elements=args.allowed_elements,
                max_phases=args.max_phases,
                instrument_profile_path=args.instrument_profile,
                bgmn_executable=args.bgmn_executable,
            )
            return _emit(result)

        if args.command == "phase-review":
            return _emit(review_phase_search(args.candidates_json))

        if args.command == "refine":
            internal_standard = (
                _json_file(args.internal_standard_json, "internal-standard")
                if args.internal_standard_json else None
            )
            march_dollase = (
                _json_file(args.march_dollase_json, "March-Dollase")
                if args.march_dollase_json else None
            )
            result = refine_xrd(
                args.input,
                args.phase,
                args.output_dir,
                wavelength_angstrom=args.wavelength_angstrom,
                geometry=args.geometry,
                method=args.method,
                profile_mode=args.profile_mode,
                instrument_profile_path=args.instrument_profile,
                gsas2_path=args.gsas2_path,
                gsas2_python=args.gsas2_python,
                preferred_orientation=args.preferred_orientation,
                instrument_profile_calibrated=args.instrument_profile_calibrated,
                internal_standard=internal_standard,
                march_dollase=march_dollase,
                residual_asymmetry=args.residual_asymmetry,
                initial_shift=args.initial_shift,
                refine_zero=args.refine_zero,
                lock_shift=args.lock_shift,
                lock_cell=args.lock_cell,
                profile_broadening_mode=args.profile_broadening_mode,
            )
            return _emit(result)

        if args.command == "qpa":
            phase_payload = _json_file(args.phase_results_json, "phase-results")
            if isinstance(phase_payload, dict):
                phase_payload = phase_payload.get("phase_results")
            if not isinstance(phase_payload, list):
                raise ValueError("phase-results JSON must be a list or contain a phase_results list")
            internal_standard = (
                _json_file(args.internal_standard_json, "internal-standard")
                if args.internal_standard_json else None
            )
            return _emit(quantitative_phase_analysis(
                phase_payload,
                args.output_dir,
                internal_standard=internal_standard,
                method=args.method,
            ))

        if args.command == "diagnose":
            diagnostic_input = _json_file(args.input_json, "diagnostic-input")
            if not isinstance(diagnostic_input, dict):
                raise ValueError("diagnostic-input JSON must contain an object")
            allowed = {
                "y_obs", "y_calc", "y_diff", "cells_before", "cells_after",
                "parameters", "parameter_correlations", "parameter_names",
                "instrument_profile_calibrated", "march_dollase",
                "residual_asymmetry", "converged", "peak_sigma_threshold",
                "cell_shift_threshold", "correlation_threshold",
            }
            unexpected = set(diagnostic_input) - allowed
            if unexpected:
                raise ValueError(f"unsupported diagnostic input keys: {sorted(unexpected)}")
            return _emit(diagnose_refinement(
                **diagnostic_input,
                output_dir=args.output_dir,
            ))

        if args.command == "rietx-refine":
            request = _json_file(args.request_json, "rietx-request")
            if not isinstance(request, dict):
                raise ValueError("rietx request JSON must contain an object")
            return _emit(run_rietx_refinement(request, args.output_dir, rietx_python=args.rietx_python))

        if args.command == "cross-validate":
            return _emit(compare_refinement_runs(
                args.primary_report, args.secondary_report, args.output_dir,
                cell_rel_tolerance=args.cell_rel_tolerance,
                qpa_abs_tolerance_pct=args.qpa_abs_tolerance_pct,
                rwp_diff_threshold=args.rwp_diff_threshold,
            ))

        if args.command == "plot-rietveld":
            return _emit(plot_rietveld_fit(
                args.profile_csv, args.output_dir,
                refinement_report_json=args.refinement_report_json,
                bragg_positions_json=args.bragg_positions_json, title=args.title,
                wavelength_angstrom=args.wavelength_angstrom,
                two_theta_range=args.two_theta_range,
            ))

        if args.command == "plot-phase-comparison":
            pattern = (
                _json_file(args.pattern, "experimental-pattern")
                if args.pattern.suffix.casefold() == ".json" else args.pattern
            )
            simulated_patterns = _json_file(args.simulated_patterns_json, "simulated-patterns")
            return _emit(plot_phase_comparison(
                pattern, simulated_patterns, args.output_dir,
                wavelength_angstrom=args.wavelength_angstrom,
                title=args.title, two_theta_range=args.two_theta_range,
                min_prominence=args.min_prominence,
            ))

        if args.command == "export-evidence":
            return _emit(build_xrd_evidence_package(
                args.output_dir, sample_id=args.sample_id,
                scan_manifest=args.scan_manifest_json,
                phase_search_json=args.phase_search_json,
                refinement_report_json=args.refinement_report_json,
                qpa_report_json=args.qpa_report_json,
                diagnostics_json=args.diagnostics_json,
                figure_manifest_json=args.figure_manifest_json,
                cross_modal_links=args.cross_modal_links_json,
            ))

        if args.command == "batch":
            payload = _json_file(args.samples_json, "sample-list")
            samples = _json_list(payload, "samples", "sample-list")
            workflow = payload.get("workflow") if isinstance(payload, dict) else None
            if not isinstance(workflow, dict) or workflow.get("type") != "phase-search":
                return _emit(build_blocked_result(
                    "xrd.batch.workflow", "configured built-in workflow", "materials",
                    "No supported built-in workflow was configured; select workflow.type='phase-search'.",
                    reason_code="workflow_not_configured",
                ))
            cif_database_dir = workflow.get("cif_database_dir")
            if not cif_database_dir:
                raise ValueError("phase-search workflow requires an explicit cif_database_dir")

            def sample_runner(sample, sample_output_dir):
                parameters = sample["parameters"]
                supported = (
                    "allowed_elements", "max_phases",
                    "instrument_profile_path", "bgmn_executable",
                )
                options = {
                    key: parameters.get(key, workflow.get(key))
                    for key in supported
                    if parameters.get(key, workflow.get(key)) is not None
                }
                return run_phase_search(
                    sample["pattern_path"], sample_output_dir,
                    cif_database_dir=cif_database_dir,
                    wavelength_angstrom=sample["wavelength_angstrom"],
                    geometry=sample["geometry"], **options,
                )

            return _emit(run_batch_xrd_workflow(
                samples, args.output_dir, sample_runner=sample_runner
            ))

        if args.command == "series":
            frames = _json_list(
                _json_file(args.frames_json, "series-frames"), "frames", "series-frames"
            )
            rois = _json_list(
                _json_file(args.roi_json, "series-ROI"), "roi_windows", "series-ROI"
            )
            return _emit(analyze_xrd_series(
                frames, args.output_dir,
                wavelength_angstrom=args.wavelength_angstrom,
                state_variable=args.state_variable, state_unit=args.state_unit,
                roi_windows=rois,
                instrument_profile_calibrated=args.instrument_profile_calibrated,
                peak_match_tolerance_deg=args.peak_match_tolerance_deg,
                peak_prominence_threshold=args.peak_prominence_threshold,
            ))

        if args.command == "series-heatmap":
            series_result = _json_file(args.series_result_json, "series-result")
            if not isinstance(series_result, dict):
                raise ValueError("series-result JSON must contain an object")
            return _emit(plot_xrd_series_heatmap(
                series_result, args.output_dir,
                title=args.title, intensity_unit=args.intensity_unit,
            ))

        if args.command == "integrate-2d":
            options = _calibration_kwargs(args)
            options.update({
                "npt": args.npt, "radial_unit": args.radial_unit,
                "mask_file": args.mask_file, "dark_file": args.dark_file,
                "flat_file": args.flat_file, "polarization_factor": args.polarization_factor,
                "azimuth_range": args.azimuth_range,
            })
            return _emit(integrate_2d_frame(args.frame, args.output_dir, **options))

        if args.command == "integrate-2d-series":
            frames = _json_list(
                _json_file(args.frames_json, "2D frame-list"), "frames", "2D frame-list"
            )
            options = _calibration_kwargs(args)
            options.update({
                "npt": args.npt, "radial_unit": args.radial_unit,
                "mask_file": args.mask_file, "dark_file": args.dark_file,
                "flat_file": args.flat_file, "polarization_factor": args.polarization_factor,
                "azimuth_range": args.azimuth_range,
            })
            return _emit(integrate_2d_series(frames, args.output_dir, **options))

    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"da-xrd: {exc}", file=sys.stderr)
        return 1

    parser.error(f"unsupported command: {args.command}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
