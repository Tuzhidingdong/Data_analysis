"""Command-line discovery and dispatch for the DFT MVP."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .dft_operations import dft_capabilities, list_dft_operations, run_dft_operation
from .dft_readers import list_dft_readers


def _emit(payload: Any, output: Path | None = None) -> None:
    rendered = json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n"
    if output:
        if output.exists():
            raise FileExistsError(f"refusing to overwrite existing output: {output}")
        output.parent.mkdir(parents=True, exist_ok=True)
        temporary = output.with_name(output.name + ".tmp")
        temporary.write_text(rendered, encoding="utf-8")
        temporary.replace(output)
    else:
        sys.stdout.write(rendered)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    readers = sub.add_parser("readers", help="list DFT reader registration and availability")
    readers.add_argument("--format")

    operations = sub.add_parser("operations", help="list registered DFT operations")

    capabilities = sub.add_parser("capabilities", help="show DFT operations and reader availability")
    capabilities.add_argument("--format")

    pdos_plot = sub.add_parser("pdos-plot", help="normalize registered CP2K PDOS Artifacts and create an academic figure")
    pdos_plot.add_argument("--project-root", required=True, type=Path)
    pdos_plot.add_argument("--artifact-id", action="append", required=True, dest="artifact_ids")
    pdos_plot.add_argument("--projection", action="append", dest="projection_selectors")
    pdos_plot.add_argument("--spin", action="append", choices=("ALPHA", "BETA"), dest="spin_channels")
    pdos_plot.add_argument("--energy-reference", choices=("auto", "absolute", "E_minus_Efermi"), default="auto")
    pdos_plot.add_argument("--width-class", choices=("auto", "one_third", "half", "intermediate", "full"), default="auto")
    pdos_plot.add_argument("--width-reason")
    pdos_plot.add_argument("--export-mode", choices=("draft", "publication"), default="draft")
    pdos_plot.add_argument("--output", type=Path)

    read = sub.add_parser("read", help="read one content-identified DFT file")
    read.add_argument("--input", required=True, type=Path)
    read.add_argument("--format")
    read.add_argument("--reader")
    read.add_argument("--force-unit")
    read.add_argument("--max-records", type=int, default=2000)
    read.add_argument("--timeout", type=int, default=120)
    read.add_argument("--pdos-sigma-hartree", type=float, default=0.02)
    read.add_argument("--pdos-step-hartree", type=float, default=0.001)
    read.add_argument("--output", type=Path)

    plot_scf = sub.add_parser("plot-scf", help="plot SCF convergence from a registered CP2K output Artifact")
    plot_scf.add_argument("--project-root", required=True, type=Path)
    plot_scf.add_argument("--artifact-id", required=True)
    plot_scf.add_argument("--dpi", type=int, default=180)

    cube_read = sub.add_parser("cube-read", help="read a registered CP2K Gaussian Cube into file-backed volume Artifacts")
    cube_read.add_argument("--project-root", required=True, type=Path)
    cube_read.add_argument("--artifact-id", required=True)
    cube_read.add_argument("--coordinate-unit-override", choices=("bohr", "angstrom"))
    cube_read.add_argument("--field-role")
    cube_read.add_argument("--field-name")
    cube_read.add_argument("--field-unit")
    cube_read.add_argument("--max-file-bytes", type=int, default=256 * 1024 * 1024)
    cube_read.add_argument("--max-voxels", type=int, default=5_000_000)

    cube_slice = sub.add_parser("cube-slice", help="plot a physical plane from a file-backed Cube volume Artifact")
    cube_slice.add_argument("--project-root", required=True, type=Path)
    cube_slice.add_argument("--volume-artifact-id", required=True)
    cube_slice.add_argument("--metadata-artifact-id", required=True)
    cube_slice.add_argument("--axis", required=True, choices=("x", "y", "z"))
    selection = cube_slice.add_mutually_exclusive_group(required=True)
    selection.add_argument("--index", type=int)
    selection.add_argument("--coordinate-angstrom", type=float)
    cube_slice.add_argument("--output-dir", type=Path)
    cube_slice.add_argument("--export-mode", choices=("draft", "publication"), default="draft")
    cube_slice.add_argument("--colormap", default="viridis")

    cube_3d = sub.add_parser("cube-3d", help="render a registered Cube volume as an interactive offline 3D isosurface")
    cube_3d.add_argument("--project-root", required=True, type=Path)
    cube_3d.add_argument("--volume-artifact-id", required=True)
    cube_3d.add_argument("--metadata-artifact-id", required=True)
    cube_3d.add_argument("--iso-value", required=True, type=float)
    cube_3d.add_argument("--max-render-points", type=int, default=150_000)
    cube_3d.add_argument(
        "--surface-count",
        type=int,
        default=1,
        help="exact-isovalue mode only supports 1 surface; multiple levels require a separately defined range operation",
    )
    cube_3d.add_argument("--output-dir", type=Path)
    cube_3d.add_argument("--title")

    cube_diff = sub.add_parser("cube-diff", help="compute guarded electron-density difference rho_AB-rho_A-rho_B")
    cube_diff.add_argument("--project-root", required=True, type=Path)
    cube_diff.add_argument("--ab-volume-artifact-id", required=True)
    cube_diff.add_argument("--ab-metadata-artifact-id", required=True)
    cube_diff.add_argument("--a-volume-artifact-id", required=True)
    cube_diff.add_argument("--a-metadata-artifact-id", required=True)
    cube_diff.add_argument("--b-volume-artifact-id", required=True)
    cube_diff.add_argument("--b-metadata-artifact-id", required=True)
    cube_diff.add_argument("--calculation-context", required=True, type=Path, help="JSON file containing caller attestations for the three calculations")
    cube_diff.add_argument("--atom-tolerance-angstrom", type=float, default=1.0e-4)
    cube_diff.add_argument("--output-dir", type=Path)

    args = parser.parse_args()
    try:
        if args.command == "plot-scf":
            result = run_dft_operation(
                "dft.scf.convergence.plot",
                project_root=args.project_root,
                source_artifact_id=args.artifact_id,
                dpi=args.dpi,
            )
            _emit(result)
            return 0 if result.get("status") == "completed" else 2
        if args.command == "cube-read":
            result = run_dft_operation(
                "dft.cube.read",
                project_root=args.project_root,
                source_artifact_id=args.artifact_id,
                coordinate_unit_override=args.coordinate_unit_override,
                field_role=args.field_role,
                field_name=args.field_name,
                field_unit=args.field_unit,
                max_file_bytes=args.max_file_bytes,
                max_voxels=args.max_voxels,
            )
            _emit(result)
            return 0 if result.get("status") == "parsed" else 2
        if args.command == "cube-slice":
            result = run_dft_operation(
                "dft.cube.slice.plot",
                project_root=args.project_root,
                volume_artifact_id=args.volume_artifact_id,
                metadata_artifact_id=args.metadata_artifact_id,
                axis=args.axis,
                index=args.index,
                coordinate_angstrom=args.coordinate_angstrom,
                output_dir=args.output_dir,
                export_mode=args.export_mode,
                colormap=args.colormap,
            )
            _emit(result)
            return 0 if result.get("status") in {"completed", "completed_with_warnings"} else 2

        if args.command == "cube-3d":
            result = run_dft_operation(
                "dft.cube.isosurface.plot",
                project_root=args.project_root,
                volume_artifact_id=args.volume_artifact_id,
                metadata_artifact_id=args.metadata_artifact_id,
                iso_value=args.iso_value,
                max_render_points=args.max_render_points,
                surface_count=args.surface_count,
                output_dir=args.output_dir,
                title=args.title,
            )
            _emit(result)
            return 0 if result.get("status") == "completed" else 2
        if args.command == "cube-diff":
            context = json.loads(args.calculation_context.read_text(encoding="utf-8"))
            if not isinstance(context, dict):
                raise ValueError("calculation-context JSON must contain an object")
            result = run_dft_operation(
                "dft.cube.charge_density_difference",
                project_root=args.project_root,
                ab_volume_artifact_id=args.ab_volume_artifact_id,
                ab_metadata_artifact_id=args.ab_metadata_artifact_id,
                a_volume_artifact_id=args.a_volume_artifact_id,
                a_metadata_artifact_id=args.a_metadata_artifact_id,
                b_volume_artifact_id=args.b_volume_artifact_id,
                b_metadata_artifact_id=args.b_metadata_artifact_id,
                calculation_context=context,
                atom_tolerance_angstrom=args.atom_tolerance_angstrom,
                output_dir=args.output_dir,
            )
            _emit(result)
            return 0 if result.get("status") == "completed" else 2
        if args.command == "pdos-plot":
            result = run_dft_operation(
                "dft.pdos.plot",
                project_root=args.project_root,
                artifact_ids=args.artifact_ids,
                projection_selectors=args.projection_selectors,
                spin_channels=args.spin_channels,
                energy_reference=args.energy_reference,
                width_class=args.width_class,
                width_selection_reason=args.width_reason,
                export_mode=args.export_mode,
            )
            _emit(result, args.output)
            return 0 if result.get("status") == "completed" else 2
        if args.command == "readers":
            _emit(list_dft_readers(args.format))
            return 0
        if args.command == "operations":
            _emit(list_dft_operations())
            return 0
        if args.command == "capabilities":
            _emit(dft_capabilities(args.format))
            return 0
        result = run_dft_operation(
            "dft.artifact.read",
            path=args.input,
            format_id=args.format,
            reader_id=args.reader,
            force_unit=args.force_unit,
            max_records=args.max_records,
            timeout_seconds=args.timeout,
            pdos_sigma_hartree=args.pdos_sigma_hartree,
            pdos_step_hartree=args.pdos_step_hartree,
        )
        _emit(result, args.output)
        return 0 if result.get("status") in {"parsed", "validated"} else 2
    except (OSError, ValueError, RuntimeError) as exc:
        _emit({"status": "failed", "error": f"{type(exc).__name__}: {exc}"})
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
