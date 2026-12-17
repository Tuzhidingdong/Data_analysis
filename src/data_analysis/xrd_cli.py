"""Unified command-line entry point for the XRD analysis subsystem."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from data_analysis.xrd_cif_library import index_cif_library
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
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read {label} JSON from {path}: {exc}") from exc


def _emit(result: Any) -> int:
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str, allow_nan=False))
    return 2 if isinstance(result, dict) and result.get("status") == "BLOCKED" else 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="da-xrd",
        description="Unified XRD CIF indexing, simulation, phase search, refinement and diagnostics.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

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

    return parser


_NEW_SUBCOMMANDS = frozenset({
    "cif-index", "simulate", "phase-search", "phase-review", "refine", "qpa", "diagnose",
    "rietx-refine", "cross-validate", "plot-rietveld", "plot-phase-comparison", "export-evidence",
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
            bragg_positions = (
                _json_file(args.bragg_positions_json, "Bragg-positions")
                if args.bragg_positions_json else None
            )
            return _emit(plot_rietveld_fit(
                args.profile_csv, args.output_dir,
                refinement_report_json=args.refinement_report_json,
                bragg_positions=bragg_positions, title=args.title,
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

    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"da-xrd: {exc}", file=sys.stderr)
        return 1

    parser.error(f"unsupported command: {args.command}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
