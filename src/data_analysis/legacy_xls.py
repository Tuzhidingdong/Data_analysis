"""Legacy BIFF ``.xls`` reading and conversion (optional ``xlrd`` dependency).

``.xls`` is an OLE2/BIFF workbook, which the openpyxl-based Excel workflow cannot
read. This module exposes a narrow, values-only reader and a converter to
``.xlsx`` so the existing Excel workflow can continue on a derived copy.

It never writes next to the source: callers must choose a destination outside
the source directory. Formulas are returned as the cached results stored in the
file; formatting, charts, images, merged ranges and macros are not preserved.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

READER_ID = "xlrd-legacy-xls"


class LegacyXlsUnavailable(RuntimeError):
    """Raised when the optional xlrd package is not installed."""


def _require_xlrd():
    try:
        import xlrd
    except ImportError as exc:  # pragma: no cover - depends on optional install
        raise LegacyXlsUnavailable(
            "xlrd is required to read legacy .xls workbooks; "
            "install the optional 'xls' extra (pip install -e .[xls])"
        ) from exc
    return xlrd


def _require_openpyxl():
    try:
        import openpyxl
    except ImportError as exc:  # pragma: no cover - depends on optional install
        raise LegacyXlsUnavailable(
            "openpyxl is required to write the converted .xlsx workbook"
        ) from exc
    return openpyxl


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _is_ole2(path: Path) -> bool:
    with open(path, "rb") as handle:
        return handle.read(8) == bytes.fromhex("d0cf11e0a1b11ae1")


def coerce_cell_value(xlrd, cell, datemode: int) -> Any:
    """Return the stored value with an explicit, documented type conversion."""
    if cell.ctype == xlrd.XL_CELL_EMPTY:
        return None
    if cell.ctype == xlrd.XL_CELL_TEXT:
        return cell.value
    if cell.ctype == xlrd.XL_CELL_NUMBER:
        value = cell.value
        return int(value) if float(value).is_integer() else value
    if cell.ctype == xlrd.XL_CELL_DATE:
        return xlrd.xldate_as_datetime(cell.value, datemode)
    if cell.ctype == xlrd.XL_CELL_BOOLEAN:
        return bool(cell.value)
    if cell.ctype == xlrd.XL_CELL_ERROR:
        return f"#XL_ERROR({cell.value})"
    return str(cell.value)


def read_xls_info(path: str | Path) -> dict[str, Any]:
    """Describe sheets and non-empty cells without converting the workbook."""
    source = Path(path).expanduser()
    if not source.is_file():
        raise FileNotFoundError(source)
    if not _is_ole2(source):
        raise ValueError("not an OLE2 compound document (legacy .xls expected)")
    xlrd = _require_xlrd()
    sha_before = _sha256(source)
    book = xlrd.open_workbook(str(source), on_demand=True)
    try:
        sheets = []
        for sheet in book.sheets():
            non_empty = sum(
                1 for row in range(sheet.nrows) for col in range(sheet.ncols)
                if sheet.cell_type(row, col) != xlrd.XL_CELL_EMPTY
            )
            sheets.append({
                "name": sheet.name,
                "rows": sheet.nrows,
                "columns": sheet.ncols,
                "non_empty_cells": non_empty,
            })
    finally:
        book.release_resources()
    sha_after = _sha256(source)
    return {
        "path": str(source),
        "reader_id": READER_ID,
        "reader_version": xlrd.__version__,
        "sha256_before": sha_before,
        "sha256_after": sha_after,
        "read_only": sha_before == sha_after,
        "sheet_count": len(sheets),
        "sheets": sheets,
        "notes": [
            "BIFF values only: formulas are returned as their cached results.",
            "Formatting, merged ranges, charts, images and macros are not read.",
        ],
    }


def convert_xls_to_xlsx(source_path: str | Path, destination_path: str | Path) -> dict[str, Any]:
    """Write a values-only ``.xlsx`` copy and return a conversion record."""
    source = Path(source_path).expanduser().resolve()
    destination = Path(destination_path).expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(source)
    if not _is_ole2(source):
        raise ValueError("not an OLE2 compound document (legacy .xls expected)")
    if destination == source:
        raise ValueError("destination must differ from the source file")
    if destination.parent == source.parent:
        raise ValueError(
            "destination must be outside the source directory; "
            "keep archive/source custody read-only and write derived copies elsewhere"
        )
    if destination.suffix.casefold() != ".xlsx":
        raise ValueError("destination must end with .xlsx")

    xlrd = _require_xlrd()
    openpyxl = _require_openpyxl()
    sha_before = _sha256(source)
    book = xlrd.open_workbook(str(source), on_demand=True)
    workbook = openpyxl.Workbook(write_only=False)
    workbook.remove(workbook.active)
    converted_sheets = []
    try:
        for sheet in book.sheets():
            target = workbook.create_sheet(title=sheet.name[:31])
            empty_rows = 0
            for row in range(sheet.nrows):
                values = [
                    coerce_cell_value(xlrd, sheet.cell(row, col), book.datemode)
                    for col in range(sheet.ncols)
                ]
                if all(value is None for value in values):
                    empty_rows += 1
                    continue
                target.append(values)
            converted_sheets.append({
                "name": sheet.name,
                "source_rows": sheet.nrows,
                "source_columns": sheet.ncols,
                "skipped_empty_rows": empty_rows,
            })
    finally:
        book.release_resources()
    destination.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(str(destination))
    sha_after = _sha256(source)
    if sha_before != sha_after:
        raise RuntimeError("source .xls changed during conversion; the result is not trustworthy")
    return {
        "source_path": str(source),
        "destination_path": str(destination),
        "source_sha256": sha_before,
        "destination_sha256": _sha256(destination),
        "reader_id": READER_ID,
        "reader_version": xlrd.__version__,
        "source_read_only": True,
        "converted_sheets": converted_sheets,
        "lossy_conversion": True,
        "notes": [
            "Values only: formulas become their cached results.",
            "Cell formatting, merged ranges, charts, images and macros are not preserved.",
            "The source file is never modified.",
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="da-xls",
        description="Read and convert legacy BIFF .xls workbooks (values only).",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    info = sub.add_parser("info", help="describe sheets without converting")
    info.add_argument("path")
    convert = sub.add_parser("convert", help="write a values-only .xlsx copy")
    convert.add_argument("source")
    convert.add_argument("destination")
    args = parser.parse_args(argv)
    if args.command == "info":
        print(json.dumps(read_xls_info(args.path), ensure_ascii=False, indent=2))
    else:
        print(json.dumps(convert_xls_to_xlsx(args.source, args.destination), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
