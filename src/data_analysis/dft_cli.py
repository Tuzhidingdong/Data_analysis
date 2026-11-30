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

    args = parser.parse_args()
    try:
        if args.command == "readers":
            _emit(list_dft_readers(args.format))
            return 0
        if args.command == "operations":
            _emit(list_dft_operations())
            return 0
        if args.command == "capabilities":
            _emit(dft_capabilities(args.format))
            return 0
        if args.command == "plot-scf":
            result = run_dft_operation(
                "dft.scf.convergence.plot",
                project_root=args.project_root,
                source_artifact_id=args.artifact_id,
                dpi=args.dpi,
            )
            _emit(result)
            return 0 if result.get("status") == "completed" else 2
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
