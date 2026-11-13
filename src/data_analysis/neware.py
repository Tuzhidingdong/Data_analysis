"""Neware NDAX/NDC intake using the pinned upstream OpenReadout reader."""

from __future__ import annotations

import argparse
import csv
import hashlib
import importlib.metadata
import json
import re
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Sequence

SUPPORTED_VERSIONS = {5, 11, 14, 16, 17}
SPLIT_VERSIONS = {11, 14, 16, 17}
CORE = {"data.ndc", "data_step.ndc", "data_runInfo.ndc", "data_log.ndc", "data_es.ndc"}
XML = {"TestInfo.xml", "VersionInfo.xml", "Step.xml"}
AUX = re.compile(r"data_AUX_\d+_\d+_\d+\.ndc$", re.I)


class NewareInputError(ValueError):
    """The supplied Neware file family is incomplete or unsupported."""


class NewareReaderUnavailable(RuntimeError):
    """The optional OpenReadout reader is not installed."""


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _header(path: Path) -> tuple[int, int]:
    with path.open("rb") as f:
        b = f.read(4096)
    if len(b) != 4096:
        raise NewareInputError(f"{path.name}: NDC header must be 4096 bytes.")
    return b[0], b[2]


def _archive(source: Path) -> tuple[Path, Any, list[Path]]:
    if source.is_file() and source.suffix.lower() == ".ndax":
        if not zipfile.is_zipfile(source):
            raise NewareInputError(".ndax is not a valid ZIP archive.")
        return source, None, [source]
    if source.is_dir():
        folder = source
    elif source.is_file() and source.suffix.lower() == ".ndc":
        folder = source.parent
    else:
        raise NewareInputError(
            "Pass a .ndax archive, extracted Neware folder, or an .ndc member inside that folder."
        )
    files = [
        p
        for p in sorted(folder.iterdir(), key=lambda x: x.name.casefold())
        if p.is_file() and (p.name in CORE or p.name in XML or AUX.fullmatch(p.name))
    ]
    by = {p.name: p for p in files}
    if "data.ndc" not in by:
        raise NewareInputError("No data.ndc found; an isolated auxiliary/step/runInfo NDC is incomplete.")
    kind, version = _header(by["data.ndc"])
    if kind != 1:
        raise NewareInputError(f"data.ndc type {kind}; expected type 1.")
    if version not in SUPPORTED_VERSIONS:
        raise NewareInputError(
            f"Unsupported NDC version {version}; supported: {sorted(SUPPORTED_VERSIONS)}."
        )
    if version in SPLIT_VERSIONS:
        for name in ("data_step.ndc", "data_runInfo.ndc"):
            if name not in by:
                raise NewareInputError(f"NDC version {version} requires {name}.")
    if not ({"TestInfo.xml", "VersionInfo.xml"} & set(by)):
        raise NewareInputError("Both TestInfo.xml and VersionInfo.xml are missing.")
    expected = {"data.ndc": 1, "data_step.ndc": 7, "data_runInfo.ndc": 18}
    for name, k in expected.items():
        if name in by:
            actual, ver = _header(by[name])
            if actual != k:
                raise NewareInputError(f"{name} type {actual}; expected {k}.")
            if ver != version:
                raise NewareInputError(
                    f"{name} version {ver} differs from data.ndc version {version}."
                )
    tmp = tempfile.TemporaryDirectory(prefix="data-analysis-neware-")
    target = Path(tmp.name) / "repacked.ndax"
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as z:
        for p in files:
            z.write(p, arcname=p.name)
    return target, tmp, files


def _names(columns: Any, prefix: str) -> list[str]:
    out = []
    for i, col in enumerate(columns or []):
        if isinstance(col, dict):
            name = col.get("name") or col.get("label") or col.get("id") or f"{prefix}_{i}"
            unit = col.get("unit")
            out.append(f"{name} [{unit}]" if unit else str(name))
        else:
            out.append(str(col))
    return out


def _write_csv(path: Path, headers: list[str], data: Any, channel_major: bool) -> int:
    matrix = data.tolist() if hasattr(data, "tolist") else data
    if not isinstance(matrix, list):
        raise NewareInputError(f"Reader did not return a matrix for {path.name}.")
    if matrix and not isinstance(matrix[0], (list, tuple)):
        matrix = [[x] for x in matrix]
    if channel_major:
        if len(matrix) != len(headers):
            raise NewareInputError("Trace channel count differs from metadata.")
        rows = zip(*matrix)
    else:
        if any(not isinstance(r, (list, tuple)) or len(r) != len(headers) for r in matrix):
            raise NewareInputError("Non-rectangular table returned.")
        rows = iter(matrix)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(headers)
        n = 0
        for row in rows:
            vals = []
            for x in row:
                if hasattr(x, "item"):
                    x = x.item()
                if isinstance(x, float) and (x != x or x in (float("inf"), float("-inf"))):
                    x = ""
                vals.append(x)
            w.writerow(vals)
            n += 1
    return n


def _safe(x: Any) -> Any:
    if isinstance(x, dict):
        return {str(k): _safe(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_safe(v) for v in x]
    if hasattr(x, "tolist"):
        return _safe(x.tolist())
    if hasattr(x, "item"):
        try:
            return _safe(x.item())
        except (TypeError, ValueError):
            pass
    if isinstance(x, float) and (x != x or x in (float("inf"), float("-inf"))):
        return None
    if x is None or isinstance(x, (str, int, float, bool)):
        return x
    return str(x)


def parse_neware_ndax(input_path: str | Path, output_dir: str | Path) -> dict[str, Any]:
    """Read Neware NDC through OpenReadout, writing records/tables and provenance."""
    source = Path(input_path).expanduser().resolve()
    out = Path(output_dir).expanduser().resolve()
    if not source.exists():
        raise FileNotFoundError(source)
    source_folder = source if source.is_dir() else source.parent
    if out == source_folder or source_folder in out.parents:
        raise ValueError("Output must be outside the original Neware source folder.")
    if out.exists() and not out.is_dir():
        raise ValueError("Output path is not a directory.")
    try:
        import openreadout
    except ImportError as e:
        raise NewareReaderUnavailable("Install with python -m pip install -e '.[neware]'.") from e
    archive, tmp, source_files = _archive(source)
    out.mkdir(parents=True, exist_ok=True)
    try:
        with zipfile.ZipFile(archive) as z:
            header = z.read("data.ndc")[:4096]
        version = header[2]
        info = openreadout.info(str(archive))
        if isinstance(info, dict) and isinstance(info.get("data"), dict):
            info = info["data"]
        outputs = []
        with openreadout.File(str(archive)) as reader:
            detected = getattr(reader, "format", None)
            if detected not in {"neware-ndax", "neware_ndax"}:
                raise NewareInputError(f"OpenReadout detected {detected!r}, not Neware NDAX.")
            check = reader.check()
            if isinstance(check, dict) and check.get("ok") is False:
                raise NewareInputError(f"OpenReadout integrity check failed: {check}")
            traces = list(getattr(reader, "traces", []) or [])
            tables = list(getattr(reader, "tables", []) or [])
            if len(traces) != 1:
                raise NewareInputError(
                    f"Expected one Neware trace, found {len(traces)}; refusing to merge."
                )
            headers = _names(traces[0].get("channels", []), "channel")
            if not headers:
                raise NewareInputError("Neware trace has no channel metadata.")
            p = out / "records_trace_00.csv"
            n = _write_csv(p, headers, reader.read_trace(0), True)
            if not n:
                raise NewareInputError("OpenReadout returned an empty measurement trace.")
            outputs.append({"kind": "trace", "path": str(p), "rows": n, "columns": headers})
            for i, table in enumerate(tables):
                cols = _names(table.get("columns", []), "column")
                if not cols:
                    continue
                p = out / f"table_{i:02d}.csv"
                n = _write_csv(p, cols, reader.read_table(i), False)
                outputs.append(
                    {
                        "kind": "table",
                        "name": table.get("name"),
                        "path": str(p),
                        "rows": n,
                        "columns": cols,
                    }
                )
        report = {
            "schema_version": "1.0.0",
            "format_id": "neware-ndax",
            "ndc_version": version,
            "reader": {
                "name": "OpenReadout",
                "version": importlib.metadata.version("openreadout"),
                "format_detected": detected,
            },
            "source": {
                "path": str(source),
                "source_type": "ndax_archive"
                if source.is_file() and source.suffix.lower() == ".ndax"
                else "extracted_ndc_family",
                "files": [
                    {"name": p.name, "size_bytes": p.stat().st_size, "sha256": _sha256(p)}
                    for p in source_files
                ],
            },
            "integrity_check": _safe(check),
            "reader_info": _safe(info),
            "parse_status": "parsed",
            "quality_status": "not_assessed",
            "analysis_eligibility": "not_assessed",
            "use_status": "undecided",
            "outputs": outputs,
            "limitations": [
                "Logged-only capacities/energies remain blank; no interpolation or current integration is performed.",
                "Step-time reconstruction from logging intervals remains an explicit reader assumption.",
                "Successful parsing is not scientific QC or author approval.",
            ],
        }
        report_path = out / "neware_parse_report.json"
        report_path.write_text(
            json.dumps(_safe(report), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        report["report_path"] = str(report_path)
        return report
    finally:
        if tmp is not None:
            tmp.cleanup()


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Parse Neware NDAX/NDC using OpenReadout.")
    parser.add_argument(
        "--input", required=True, help="Neware .ndax, extracted folder, or .ndc member"
    )
    parser.add_argument(
        "--output-dir", required=True, help="Derived output folder outside source"
    )
    args = parser.parse_args(argv)
    try:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8")
        if hasattr(sys.stderr, "reconfigure"):
            sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass
    try:
        report = parse_neware_ndax(args.input, args.output_dir)
    except (OSError, ValueError, RuntimeError) as e:
        print(
            json.dumps({"status": "FAILED", "error": str(e)}, ensure_ascii=False, indent=2),
            file=sys.stderr,
        )
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
