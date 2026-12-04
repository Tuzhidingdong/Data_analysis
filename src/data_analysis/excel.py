"""Conservative XLSX/XLSM inspection and source-linked scientific table parsing.

This reader never executes workbook formulas, VBA macros, external links or embedded scripts.
A mapping is usable only after a researcher changes mapping_status to "confirmed".
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import importlib.metadata
import json
import math
import os
import re
import shutil
import tempfile
import zipfile
from collections import Counter
from contextlib import contextmanager
from datetime import date, datetime, time
from pathlib import Path
from typing import Any, Iterator
from xml.etree import ElementTree as ET

from .artifact_store import load_artifact_record, resolve_artifact_path

SCHEMA_VERSION = "1.0.0"
READER_ID = "openpyxl-excel"
OPERATION_PARSE = "excel.parse"
MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 1024 * 1024 * 1024
MAX_ZIP_ENTRIES = 10_000
MAX_TOTAL_CELLS = 300_000
MAX_INSPECT_GRID_CELLS = 2_000_000
MAX_SHEET_CELLS = 250_000
MAX_ROW_INDEX = 200_000
MAX_COLUMN_INDEX = 512
MAX_MERGED_AREA = 1_000_000
MAX_FORMULA_SAMPLES = 100
MAX_REGION_PREVIEW_ROWS = 8
MAX_REGION_PREVIEW_COLUMNS = 12
CELL_REF = re.compile(r"^([A-Z]{1,3})([1-9][0-9]*)$")
NUMBER = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")
SAFE_ID = re.compile(r"^[A-Za-z0-9._-]{1,80}$")
HEADER_UNIT = re.compile(r"[\(\[]\s*([^\)\]]{1,24})\s*[\)\]]")
VALID_DATA_TYPES = {"number", "integer", "string", "datetime", "boolean", "unknown"}
VALID_ROLES = {
    "sample", "condition", "independent_variable", "dependent_variable",
    "replicate", "time", "cycle", "channel", "group", "metadata", "ignore",
}


class ExcelStageStatusError(ValueError):
    """Machine-readable stage stop; later stages must not run after this status."""

    def __init__(self, status: str, stage: str, message: str):
        super().__init__(message)
        self.status = status
        self.stage = stage
        self.message = message

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "failed_stage": self.stage,
            "message": self.message,
            "later_stages_run": False,
        }


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _json_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, bool)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _json_value(item) for key, item in value.items()}
    return str(value)


def _display_value(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (datetime, date, time)):
        return value.isoformat()
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, float):
        if not math.isfinite(value):
            return str(value)
        return format(value, ".15g")
    return str(value)


def _column_number(letters: str) -> int:
    value = 0
    for char in letters.upper():
        if not ("A" <= char <= "Z"):
            raise ValueError(f"invalid Excel column reference: {letters!r}")
        value = value * 26 + ord(char) - 64
    return value


def _cell_ref(ref: str) -> tuple[int, int]:
    match = CELL_REF.fullmatch(ref.upper())
    if not match:
        raise ValueError(f"invalid Excel cell reference: {ref!r}")
    col = _column_number(match.group(1))
    row = int(match.group(2))
    if row > MAX_ROW_INDEX or col > MAX_COLUMN_INDEX:
        raise ValueError(f"cell reference exceeds configured safety limits: {ref}")
    return row, col


def _range_bounds(ref: str) -> tuple[int, int, int, int]:
    from openpyxl.utils.cell import range_boundaries

    try:
        min_col, min_row, max_col, max_row = range_boundaries(ref.replace("$", ""))
    except Exception as exc:
        raise ValueError(f"invalid worksheet range {ref!r}: {exc}") from exc
    if not all(isinstance(value, int) and value > 0 for value in (min_col, min_row, max_col, max_row)):
        raise ValueError(f"worksheet range must be a finite cell range: {ref!r}")
    if min_row > max_row or min_col > max_col:
        raise ValueError(f"reversed worksheet range: {ref!r}")
    if max_row > MAX_ROW_INDEX or max_col > MAX_COLUMN_INDEX:
        raise ValueError(f"worksheet range exceeds reader limits: {ref!r}")
    if max_row * max_col > MAX_INSPECT_GRID_CELLS:
        raise ValueError(f"worksheet range exceeds the bounded worksheet grid-scan limit: {ref!r}")
    return min_col, min_row, max_col, max_row


def _require_openpyxl():
    try:
        import openpyxl
    except ImportError as exc:
        raise RuntimeError(
            "XLSX/XLSM support requires the existing optional dependency; install with "
            "python -m pip install -e .[tabular]"
        ) from exc
    return openpyxl


def _unsupported_ooxml_features(member_names: list[str]) -> dict[str, list[str]]:
    """Return workbook components whose semantics this cell-based Reader does not parse."""
    feature_rules = {
        "charts": lambda name: name.startswith("xl/charts/"),
        "drawings": lambda name: name.startswith("xl/drawings/"),
        "media": lambda name: name.startswith("xl/media/"),
        "pivot_tables_and_caches": lambda name: name.startswith(("xl/pivotTables/", "xl/pivotCache/")),
        "comments_and_threaded_comments": lambda name: (
            name.startswith(("xl/comments", "xl/threadedComments/", "xl/persons/"))
        ),
        "slicers": lambda name: name.startswith(("xl/slicers/", "xl/slicerCaches/")),
        "data_model": lambda name: name.startswith(("xl/model/", "xl/connections.xml")),
        "query_tables": lambda name: name.startswith("xl/queryTables/"),
        "embedded_objects": lambda name: name.startswith(("xl/embeddings/", "xl/activeX/")),
        "controls_and_web_extensions": lambda name: name.startswith(
            ("xl/ctrlProps/", "xl/webExtensions/")
        ),
    }
    return {
        feature: sorted(name for name in member_names if predicate(name))
        for feature, predicate in feature_rules.items()
        if any(predicate(name) for name in member_names)
    }


def _preflight_workbook(path: Path) -> dict[str, Any]:
    if path.is_symlink():
        raise ValueError("refusing to read a symbolic link as an Excel source")
    if not path.is_file():
        raise FileNotFoundError(path)
    if path.suffix.lower() not in {".xlsx", ".xlsm"}:
        raise ValueError("only .xlsx and non-macro-reading .xlsm workbooks are supported")
    size = path.stat().st_size
    if size <= 0 or size > MAX_FILE_BYTES:
        raise ValueError(f"workbook size must be between 1 byte and {MAX_FILE_BYTES} bytes")
    with path.open("rb") as stream:
        if stream.read(4) != b"PK\x03\x04":
            raise ValueError("Excel workbook is not a valid ZIP/OOXML container")
    try:
        archive = zipfile.ZipFile(path, "r")
    except zipfile.BadZipFile as exc:
        raise ValueError(f"corrupt Excel ZIP container: {exc}") from exc

    with archive:
        infos = archive.infolist()
        if len(infos) > MAX_ZIP_ENTRIES:
            raise ValueError(f"workbook contains too many ZIP members ({len(infos)})")
        names = [info.filename for info in infos]
        unsupported_features = _unsupported_ooxml_features(names)
        if len(names) != len(set(names)):
            raise ValueError("workbook ZIP contains duplicate member names")
        required = {"[Content_Types].xml", "xl/workbook.xml"}
        missing = required - set(names)
        if missing:
            raise ValueError(f"ZIP container is missing required Office members: {sorted(missing)}")
        total_uncompressed = sum(info.file_size for info in infos)
        if total_uncompressed > MAX_UNCOMPRESSED_BYTES:
            raise ValueError("workbook exceeds the configured uncompressed-size limit")
        for info in infos:
            parts = info.filename.replace("\\", "/").split("/")
            if info.filename.startswith("/") or ".." in parts:
                raise ValueError("workbook contains an unsafe ZIP member path")
            if info.file_size and info.file_size / max(info.compress_size, 1) > 1000:
                raise ValueError(f"workbook member has an excessive compression ratio: {info.filename}")

        sheet_members = sorted(
            name for name in names
            if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", name)
        )
        if not sheet_members:
            raise ValueError("OOXML workbook contains no worksheet XML")
        total_cells = 0
        sheet_xml_stats: dict[str, dict[str, int]] = {}
        for member in sheet_members:
            count = 0
            max_row = 0
            max_col = 0
            merged_area = 0
            try:
                with archive.open(member, "r") as stream:
                    for event, element in ET.iterparse(stream, events=("start", "end")):
                        local = element.tag.rsplit("}", 1)[-1]
                        if event == "start":
                            if local == "c":
                                ref = element.attrib.get("r")
                                if ref:
                                    row, col = _cell_ref(ref)
                                    max_row = max(max_row, row)
                                    max_col = max(max_col, col)
                                count += 1
                                if count > MAX_SHEET_CELLS:
                                    raise ValueError(f"{member} exceeds the per-sheet cell limit")
                            elif local == "dimension":
                                ref = element.attrib.get("ref")
                                if ref and ":" in ref:
                                    _, _, dim_col, dim_row = _range_bounds(ref)
                                    if dim_row > MAX_ROW_INDEX or dim_col > MAX_COLUMN_INDEX:
                                        raise ValueError(f"{member} has an oversized worksheet dimension")
                                    if dim_row * dim_col > MAX_INSPECT_GRID_CELLS:
                                        raise ValueError(f"{member} exceeds the bounded worksheet grid-scan limit")
                            elif local == "mergeCell":
                                ref = element.attrib.get("ref")
                                if ref and ":" in ref:
                                    min_col, min_row, max_col2, max_row2 = _range_bounds(ref)
                                    merged_area += (max_col2 - min_col + 1) * (max_row2 - min_row + 1)
                                    if merged_area > MAX_MERGED_AREA:
                                        raise ValueError(f"{member} has excessive merged-cell coverage")
                        else:
                            element.clear()
            except ET.ParseError as exc:
                raise ValueError(f"invalid worksheet XML in {member}: {exc}") from exc
            if max_row * max_col > MAX_INSPECT_GRID_CELLS:
                raise ValueError(f"{member} exceeds the bounded worksheet grid-scan limit")
            total_cells += count
            sheet_xml_stats[member] = {
                "cell_count": count, "max_row": max_row, "max_column": max_col,
                "merged_area": merged_area,
            }
            if total_cells > MAX_TOTAL_CELLS:
                raise ValueError("workbook exceeds the configured total cell limit")
        return {
            "file_size_bytes": size,
            "zip_member_count": len(infos),
            "uncompressed_size_bytes": total_uncompressed,
            "worksheet_xml_stats": sheet_xml_stats,
            "total_cells": total_cells,
            "unsupported_features": unsupported_features,
            "vba_project_present": "xl/vbaProject.bin" in names,
            "external_link_member_count": sum(name.startswith("xl/externalLinks/") for name in names),
            "macros_executed": False,
            "external_links_followed": False,
            "formulas_executed": False,
        }


@contextmanager
def _loaded_workbooks(path: Path) -> Iterator[tuple[Any, Any]]:
    openpyxl = _require_openpyxl()
    formula_book = openpyxl.load_workbook(
        path, read_only=False, data_only=False, keep_vba=False, keep_links=False
    )
    cached_book = None
    try:
        cached_book = openpyxl.load_workbook(
            path, read_only=False, data_only=True, keep_vba=False, keep_links=False
        )
        yield formula_book, cached_book
    finally:
        formula_book.close()
        if cached_book is not None:
            cached_book.close()


def _is_blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _cell_kind(cell: Any) -> str:
    if getattr(cell, "data_type", None) == "f":
        return "formula"
    if getattr(cell, "data_type", None) == "e":
        return "error"
    value = cell.value
    if value is None:
        return "blank"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (datetime, date, time)):
        return "datetime"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number" if math.isfinite(value) else "non_finite_number"
    if isinstance(value, str):
        return "text"
    return "unknown"


def _cell_json_record(cell: Any, cached_cell: Any | None = None) -> dict[str, Any]:
    value = cell.value
    formula = value if getattr(cell, "data_type", None) == "f" else None
    cached = cached_cell.value if formula is not None and cached_cell is not None else None
    return {
        "value": _json_value(value),
        "data_type": getattr(cell, "data_type", None),
        "value_kind": _cell_kind(cell),
        "formula": formula,
        "cached_value": _json_value(cached),
        "cached_value_available": formula is not None and cached is not None,
        "number_format": getattr(cell, "number_format", None),
    }


def _contiguous_groups(values: list[int]) -> list[list[int]]:
    if not values:
        return []
    ordered = sorted(set(values))
    groups: list[list[int]] = [[ordered[0]]]
    for value in ordered[1:]:
        if value == groups[-1][-1] + 1:
            groups[-1].append(value)
        else:
            groups.append([value])
    return groups


def _header_candidates(ws: Any, min_col: int, min_row: int, max_col: int, max_row: int) -> list[dict[str, Any]]:
    candidates = []
    stop = min(max_row, min_row + 5)
    for row_index in range(min_row, stop + 1):
        values = [ws.cell(row_index, col).value for col in range(min_col, max_col + 1)]
        nonempty = [value for value in values if not _is_blank(value)]
        if not nonempty:
            continue
        text_count = sum(isinstance(value, str) for value in nonempty)
        numeric_count = sum(
            isinstance(value, (int, float)) and not isinstance(value, bool)
            for value in nonempty
        )
        formula_count = sum(
            getattr(ws.cell(row_index, col), "data_type", None) == "f"
            for col in range(min_col, max_col + 1)
        )
        text_fraction = text_count / len(nonempty)
        candidates.append({
            "row": row_index,
            "non_empty_cells": len(nonempty),
            "text_cells": text_count,
            "numeric_cells": numeric_count,
            "formula_cells": formula_count,
            "text_fraction": round(text_fraction, 4),
            "candidate_score": round(text_fraction - 0.25 * formula_count / len(values), 4),
            "decision": "candidate_only_user_confirmation_required",
        })
    return sorted(candidates, key=lambda item: (-item["candidate_score"], item["row"]))


def _header_hierarchy_candidates(
    ws: Any, min_col: int, min_row: int, max_col: int, max_row: int
) -> list[dict[str, Any]]:
    """Expose plausible header layers with source coordinates; never choose one."""
    from openpyxl.utils import get_column_letter

    candidates: list[dict[str, Any]] = []
    top = min(max_row, min_row + 5)
    max_depth = min(3, top - min_row + 1)
    for depth in range(1, max_depth + 1):
        last_start = min(top - depth + 1, min_row + 3)
        for start in range(min_row, last_start + 1):
            header_rows = list(range(start, start + depth))
            columns = []
            for col in range(min_col, max_col + 1):
                cells = []
                for row in header_rows:
                    cell = ws.cell(row, col)
                    value = cell.value
                    merged_parent = None
                    if _is_blank(value):
                        for merged in ws.merged_cells.ranges:
                            if merged.min_row <= row <= merged.max_row and merged.min_col <= col <= merged.max_col:
                                merged_parent = f"{get_column_letter(merged.min_col)}{merged.min_row}"
                                if row == merged.min_row:
                                    value = ws.cell(merged.min_row, merged.min_col).value
                                break
                    cells.append({
                        "cell": cell.coordinate,
                        "value": _json_value(value),
                        "merged_parent_cell": merged_parent,
                    })
                if any(not _is_blank(item["value"]) for item in cells):
                    columns.append({
                        "column": get_column_letter(col),
                        "cells": cells,
                        "composite_label_candidate": _header_label(
                            [item["value"] for item in cells]
                        ),
                    })
            if columns:
                candidates.append({
                    "header_rows": header_rows,
                    "columns": columns,
                    "decision": "candidate_only_user_confirmation_required",
                })
    return candidates[:24]


def _detect_data_regions(ws: Any, cached_ws: Any | None = None) -> list[dict[str, Any]]:
    if ws.max_row * ws.max_column > MAX_INSPECT_GRID_CELLS:
        raise ValueError("worksheet dimensions exceed the bounded grid-scan limit")
    occupied_rows: list[int] = []
    row_columns: dict[int, list[int]] = {}
    for row_index in range(1, ws.max_row + 1):
        occupied = [
            col for col in range(1, ws.max_column + 1)
            if not _is_blank(ws.cell(row_index, col).value)
        ]
        if occupied:
            occupied_rows.append(row_index)
            row_columns[row_index] = occupied
    row_groups = _contiguous_groups(occupied_rows)
    from openpyxl.utils import get_column_letter

    regions = []
    for row_group in row_groups:
        occupied_cols = sorted({
            col for row_index in row_group for col in row_columns[row_index]
        })
        for col_group in _contiguous_groups(occupied_cols):
            min_row, max_row = row_group[0], row_group[-1]
            min_col, max_col = col_group[0], col_group[-1]
            cell_count = sum(
                1 for row_index in row_group
                for col in col_group
                if not _is_blank(ws.cell(row_index, col).value)
            )
            ref = (
                f"{get_column_letter(min_col)}{min_row}:"
                f"{get_column_letter(max_col)}{max_row}"
            )
            units = []
            for row_index in range(min_row, min(max_row, min_row + 2) + 1):
                for col in col_group:
                    value = ws.cell(row_index, col).value
                    if isinstance(value, str):
                        for match in HEADER_UNIT.finditer(value):
                            units.append({
                                "cell": ws.cell(row_index, col).coordinate,
                                "unit_text_candidate": match.group(1).strip(),
                                "not_confirmed": True,
                            })
            preview_rows = []
            preview_end_row = min(max_row, min_row + MAX_REGION_PREVIEW_ROWS - 1)
            preview_end_col = min(max_col, min_col + MAX_REGION_PREVIEW_COLUMNS - 1)
            for preview_row in range(min_row, preview_end_row + 1):
                preview_cells = []
                for preview_col in range(min_col, preview_end_col + 1):
                    cell = ws.cell(preview_row, preview_col)
                    if _is_blank(cell.value) and getattr(cell, "data_type", None) != "f":
                        continue
                    raw = _cell_json_record(
                        cell,
                        cached_ws.cell(preview_row, preview_col) if cached_ws is not None else None,
                    )
                    preview_cells.append({
                        "cell": cell.coordinate,
                        "raw_value": raw["value"],
                        "data_type": raw["data_type"],
                        "value_kind": raw["value_kind"],
                        "formula": raw["formula"],
                        "cached_value": raw["cached_value"],
                        "cached_value_available": raw["cached_value_available"],
                        "number_format": raw["number_format"],
                    })
                if preview_cells:
                    preview_rows.append({
                        "row_index": preview_row,
                        "cells": preview_cells,
                    })
            regions.append({
                "source_range": ref,
                "data_preview": {
                    "rows": preview_rows,
                    "row_limit": MAX_REGION_PREVIEW_ROWS,
                    "column_limit": MAX_REGION_PREVIEW_COLUMNS,
                    "rows_truncated": max_row - min_row + 1 > MAX_REGION_PREVIEW_ROWS,
                    "columns_truncated": max_col - min_col + 1 > MAX_REGION_PREVIEW_COLUMNS,
                    "proposal_only": True,
                },
                "min_row": min_row, "max_row": max_row,
                "min_column": min_col, "max_column": max_col,
                "non_empty_cell_count": cell_count,
                "header_candidates": _header_candidates(
                    ws, min_col, min_row, max_col, max_row
                ),
                "header_hierarchy_candidates": _header_hierarchy_candidates(
                    ws, min_col, min_row, max_col, max_row
                ),
                "unit_text_candidates": units[:100],
                "decision": "candidate_only_user_confirmation_required",
            })
    return regions


def _defined_names(workbook: Any) -> list[dict[str, Any]]:
    result = []
    try:
        names = workbook.defined_names.items()
    except AttributeError:
        names = []
    for name, item in names:
        result.append({
            "name": str(name),
            "definition": getattr(item, "attr_text", None),
            "local_sheet_id": getattr(item, "localSheetId", None),
            "hidden": getattr(item, "hidden", None),
        })
    return result


def _workbook_metadata(workbook: Any) -> dict[str, Any]:
    props = workbook.properties
    return {
        "creator": props.creator,
        "last_modified_by": props.lastModifiedBy,
        "created": _json_value(props.created),
        "modified": _json_value(props.modified),
        "title": props.title,
        "subject": props.subject,
        "description": props.description,
        "keywords": props.keywords,
        "category": props.category,
        "calculation_mode": getattr(workbook.calculation, "calcMode", None),
        "calculation_full_precision": getattr(workbook.calculation, "fullPrecision", None),
        "calculation_force_full": getattr(workbook.calculation, "forceFullCalc", None),
    }


def inspect_workbook(
    source: str | Path,
    *,
    source_artifact_id: str | None = None,
) -> dict[str, Any]:
    path = Path(source).expanduser()
    if path.is_symlink():
        raise ValueError("refusing to inspect a symbolic-link source")
    path = path.resolve(strict=True)
    preflight = _preflight_workbook(path)
    hash_before = _sha256(path)
    sheets: list[dict[str, Any]] = []
    with _loaded_workbooks(path) as (formula_book, cached_book):
        workbook_metadata = _workbook_metadata(formula_book)
        defined_names = _defined_names(formula_book)
        for ws in formula_book.worksheets:
            cached_ws = cached_book[ws.title]
            type_counts: Counter[str] = Counter()
            nonempty_count = 0
            formula_count = 0
            cached_formula_count = 0
            error_count = 0
            formula_samples = []
            error_samples = []
            occupied_rows = set()
            occupied_cols = set()
            for row in ws.iter_rows(
                min_row=1, max_row=ws.max_row, min_col=1, max_col=ws.max_column
            ):
                for cell in row:
                    kind = _cell_kind(cell)
                    type_counts[kind] += 1
                    if not _is_blank(cell.value):
                        nonempty_count += 1
                        occupied_rows.add(cell.row)
                        occupied_cols.add(cell.column)
                    if kind == "formula":
                        formula_count += 1
                        cached_value = cached_ws.cell(cell.row, cell.column).value
                        if cached_value is not None:
                            cached_formula_count += 1
                        if len(formula_samples) < MAX_FORMULA_SAMPLES:
                            formula_samples.append({
                                "cell": cell.coordinate,
                                "formula": cell.value,
                                "cached_value": _json_value(cached_value),
                                "cached_value_available": cached_value is not None,
                            })
                    elif kind == "error":
                        error_count += 1
                        if len(error_samples) < MAX_FORMULA_SAMPLES:
                            error_samples.append({
                                "cell": cell.coordinate, "error": _json_value(cell.value)
                            })
            hidden_rows = sorted(
                int(index) for index, dimension in ws.row_dimensions.items()
                if dimension.hidden and str(index).isdigit()
            )
            hidden_columns = sorted(
                str(index) for index, dimension in ws.column_dimensions.items()
                if dimension.hidden
            )
            tables = []
            for table_name, table in ws.tables.items():
                tables.append({
                    "name": str(table_name),
                    "display_name": getattr(table, "displayName", str(table_name)),
                    "ref": getattr(table, "ref", None),
                })
            sheets.append({
                "sheet_name": ws.title,
                "sheet_state": ws.sheet_state,
                "visible": ws.sheet_state == "visible",
                "max_row": ws.max_row,
                "max_column": ws.max_column,
                "dimension": ws.calculate_dimension(),
                "non_empty_cell_count": nonempty_count,
                "cell_type_counts": dict(type_counts),
                "used_row_count": len(occupied_rows),
                "used_column_count": len(occupied_cols),
                "hidden_rows": hidden_rows[:500],
                "hidden_row_count": len(hidden_rows),
                "hidden_columns": hidden_columns[:500],
                "hidden_column_count": len(hidden_columns),
                "merged_cells": sorted(str(item) for item in ws.merged_cells.ranges),
                "tables": tables,
                "formula_count": formula_count,
                "formula_cached_value_count": cached_formula_count,
                "formula_without_cached_value_count": formula_count - cached_formula_count,
                "formula_samples": formula_samples,
                "error_cell_count": error_count,
                "error_cell_samples": error_samples,
                "data_region_candidates": _detect_data_regions(ws, cached_ws),
            })
    hash_after = _sha256(path)
    if hash_before != hash_after:
        raise RuntimeError("source workbook changed during inspection")
    expected_sheet_count = len(preflight["worksheet_xml_stats"])
    candidate_region_count = sum(len(sheet["data_region_candidates"]) for sheet in sheets)
    unsupported_features = preflight.get("unsupported_features", {})
    has_unsupported_features = bool(unsupported_features)
    if has_unsupported_features:
        inspection_status = "UNSUPPORTED_FORMAT"
        region_status = "BLOCKED_UNSUPPORTED_COMPONENTS"
    elif candidate_region_count == 1:
        inspection_status = "NEEDS_MAPPING"
        region_status = "ONE_CANDIDATE_REQUIRES_CONFIRMATION"
    else:
        inspection_status = "AMBIGUOUS_STRUCTURE"
        region_status = "AMBIGUOUS_CANDIDATE_SET"
    workbook_coverage = len(sheets) / expected_sheet_count if expected_sheet_count else None
    return {
        "schema_version": SCHEMA_VERSION,
        "status": inspection_status,
        "stages": {
            "workbook_reading": {
                "status": "PARTIAL_UNSUPPORTED_COMPONENTS" if has_unsupported_features else "COMPLETED",
                "sheets_read": len(sheets),
                "sheets_expected": expected_sheet_count,
            },
            "table_region_detection": {
                "status": region_status,
                "candidate_region_count": candidate_region_count,
                "does_not_select_a_region": True,
                "unsupported_components": unsupported_features,
            },
            "scientific_semantic_mapping": {
                "status": "BLOCKED_UNSUPPORTED_COMPONENTS" if has_unsupported_features else "NEEDS_MAPPING",
                "confirmed_region_count": 0,
                "ai_suggestions_are_non_authoritative": True,
            },
            "scientific_analysis": {
                "status": "NOT_RUN_UNSUPPORTED_COMPONENTS" if has_unsupported_features else "NOT_RUN",
                "reason": (
                    "Unsupported OOXML components block reliable downstream interpretation."
                    if has_unsupported_features else
                    "Analysis is a later stage and cannot be inferred from successful workbook reading."
                ),
            },
        },
        "coverage": {
            "workbook_structure_read_coverage": {
                "numerator": len(sheets),
                "denominator": expected_sheet_count,
                "ratio": workbook_coverage,
                "status": "MEASURED_WITH_UNSUPPORTED_COMPONENTS" if has_unsupported_features else "MEASURED",
            },
            "data_region_identification_coverage": {
                "ratio": None,
                "status": (
                    "BLOCKED_BY_UNSUPPORTED_COMPONENTS" if has_unsupported_features
                    else "NOT_MEASURABLE_WITHOUT_ANNOTATED_REFERENCE_REGIONS"
                ),
                "candidate_region_count": candidate_region_count,
            },
            "semantic_mapping_completion_rate": {
                "numerator": 0,
                "denominator": candidate_region_count,
                "ratio": 0.0 if candidate_region_count else None,
                "status": "BLOCKED_BY_UNSUPPORTED_COMPONENTS" if has_unsupported_features else "AWAITING_USER_CONFIRMATION",
            },
            "scientific_analysis_completion_rate": {
                "numerator": 0,
                "denominator": 0,
                "ratio": None,
                "status": "BLOCKED_BY_UNSUPPORTED_COMPONENTS" if has_unsupported_features else "NOT_STARTED",
            },
        },
        "reader_id": READER_ID,
        "reader_version": importlib.metadata.version("openpyxl"),
        "format_id": "excel_workbook",
        "source_workbook": path.name,
        "source_size_bytes": path.stat().st_size,
        "source_sha256": hash_before,
        "source_artifact_ids": [source_artifact_id] if source_artifact_id else [],
        "preflight": preflight,
        "unsupported_features": unsupported_features,
        "workbook_metadata": workbook_metadata,
        "defined_names": defined_names,
        "sheets": sheets,
        "warnings": [
            "Header and data-region proposals are candidates only; confirm them in mapping_config.json.",
            *(
                [f"Unsupported OOXML components detected: {', '.join(sorted(unsupported_features))}"]
                if has_unsupported_features else []
            ),
            "Workbook formulas, VBA macros and external links are not executed or followed.",
            "Formula text and cached values are recorded separately; cached values may be absent or stale.",
            "Hidden sheets, rows and columns are reported and are not silently discarded.",
            "Excel calculation settings are recorded but formulas are never recalculated.",
        ],
    }


def build_mapping_template(inspection: dict[str, Any]) -> dict[str, Any]:
    regions = []
    index = 0
    for sheet in inspection["sheets"]:
        for candidate in sheet["data_region_candidates"]:
            index += 1
            regions.append({
                "region_id": f"R{index:03d}",
                "sheet_name": sheet["sheet_name"],
                "sheet_state_at_inspection": sheet["sheet_state"],
                "source_range": candidate["source_range"],
                "data_preview": candidate.get("data_preview", {"rows": [], "proposal_only": True}),
                "header_candidates": candidate["header_candidates"],
                "header_hierarchy_candidates": candidate.get("header_hierarchy_candidates", []),
                "header_rows": [],
                "data_start_row": None,
                "column_mappings": {},
                "sample_column": None,
                "condition_columns": [],
                "x_column": None,
                "y_columns": [],
                "grouping_columns": [],
                "replicate_column": None,
                "replicate_kind": "unknown",
                "replicate_definition": None,
                "replicate_independence_confirmed": False,
                "time_column": None,
                "cycle_column": None,
                "channel_column": None,
                "observation_type": None,
                "missing_value_policy": None,
                "formula_value_policy": None,
                "merged_cell_policy": "preserve_blanks",
                "forward_fill_columns": [],
                "numeric_limits": {},
                "region_review_required": True,
            })
    return {
        "schema_version": SCHEMA_VERSION,
        "mapping_status": "draft",
        "confirmation": None,
        "ai_suggestion_state": "not_requested",
        "ai_suggestions": [],
        "source_workbook": inspection["source_workbook"],
        "source_sha256": inspection["source_sha256"],
        "source_artifact_ids": inspection["source_artifact_ids"],
        "instructions": [
            "Review workbook_inspection.json and choose the exact sheet and range.",
            "Set mapping_status to confirmed only after all region mappings are reviewed.",
            "Set header_rows and data_start_row explicitly; header suggestions are not accepted automatically.",
            "Map Excel column letters to researcher-confirmed normalized names, roles, data types and units.",
            "Choose formula_value_policy: exclude, cached_only or reject. Formulas are never evaluated.",
            "Choose missing_value_policy: preserve_as_missing or skip_row. No values are silently filled.",
            "Declare replicate_kind=independent only when the study design confirms independent experimental units.",
        ],
        "regions": regions,
    }


def _header_path(ws: Any, column: int, header_rows: list[int]) -> list[Any]:
    values = []
    for row in header_rows:
        value = ws.cell(row, column).value
        if _is_blank(value):
            for merged in ws.merged_cells.ranges:
                if merged.min_row <= row <= merged.max_row and merged.min_col <= column <= merged.max_col:
                    value = ws.cell(merged.min_row, merged.min_col).value if row == merged.min_row else None
                    break
        values.append(_json_value(value))
    return values


def _header_label(path: list[Any]) -> str | None:
    pieces = [str(item).strip() for item in path if item is not None and str(item).strip()]
    return " / ".join(pieces) if pieces else None


def _validate_mapping_confirmation(mapping: dict[str, Any]) -> dict[str, Any]:
    """Require explicit human confirmation; AI proposals remain non-operational."""
    if mapping.get("mapping_status") != "confirmed":
        raise ExcelStageStatusError(
            "NEEDS_MAPPING", "scientific_semantic_mapping",
            "mapping_config is draft/proposed; review candidates and explicitly confirm the semantic mapping",
        )
    confirmation = mapping.get("confirmation")
    required = ("confirmed_by", "confirmed_at", "confirmation_method")
    if not isinstance(confirmation, dict) or any(
        not isinstance(confirmation.get(key), str) or not confirmation[key].strip()
        for key in required
    ):
        raise ExcelStageStatusError(
            "NEEDS_MAPPING", "scientific_semantic_mapping",
            "confirmed mapping requires confirmation.confirmed_by, confirmed_at and confirmation_method",
        )
    if confirmation["confirmation_method"] != "explicit_user_review":
        raise ExcelStageStatusError(
            "NEEDS_MAPPING", "scientific_semantic_mapping",
            "confirmation_method must be explicit_user_review",
        )
    try:
        datetime.fromisoformat(confirmation["confirmed_at"].replace("Z", "+00:00"))
    except ValueError as exc:
        raise ExcelStageStatusError(
            "NEEDS_MAPPING", "scientific_semantic_mapping",
            "confirmation.confirmed_at must be an ISO-8601 timestamp",
        ) from exc
    suggestions = mapping.get("ai_suggestions", [])
    if not isinstance(suggestions, list):
        raise ValueError("ai_suggestions must be an array separate from confirmed regions")
    for index, suggestion in enumerate(suggestions):
        if not isinstance(suggestion, dict) or suggestion.get("status") != "unconfirmed":
            raise ValueError(
                f"ai_suggestions[{index}] must remain an object with status='unconfirmed'; "
                "AI proposals are never consumed as confirmed mappings"
            )
        if suggestion.get("origin") != "ai":
            raise ValueError(f"ai_suggestions[{index}] must declare origin='ai'")
    return confirmation


def _validate_region_mapping(region: dict[str, Any]) -> dict[str, Any]:
    required = (
        "region_id", "sheet_name", "source_range", "header_rows", "data_start_row",
        "column_mappings", "sample_column", "condition_columns", "x_column", "y_columns",
        "grouping_columns", "replicate_column", "replicate_kind", "replicate_definition",
        "replicate_independence_confirmed", "time_column", "cycle_column", "channel_column",
        "observation_type", "missing_value_policy", "formula_value_policy",
        "merged_cell_policy", "forward_fill_columns",
    )
    missing = [key for key in required if key not in region]
    if missing:
        raise ValueError(f"region mapping is missing required fields: {missing}")
    region_id = region["region_id"]
    if not isinstance(region_id, str) or not SAFE_ID.fullmatch(region_id):
        raise ValueError(f"invalid region_id: {region_id!r}")
    if not isinstance(region["sheet_name"], str) or not region["sheet_name"]:
        raise ValueError("sheet_name must be an exact non-empty worksheet name")
    min_col, min_row, max_col, max_row = _range_bounds(region["source_range"])
    header_rows = region["header_rows"]
    if (
        not isinstance(header_rows, list) or not header_rows
        or any(type(row) is not int or row < min_row or row > max_row for row in header_rows)
        or len(header_rows) != len(set(header_rows))
    ):
        raise ValueError(f"{region_id}: header_rows must be explicit unique row numbers inside source_range")
    data_start = region["data_start_row"]
    if type(data_start) is not int or data_start <= max(header_rows) or data_start > max_row:
        raise ValueError(f"{region_id}: data_start_row must follow the selected header rows and be inside source_range")
    if not isinstance(region["column_mappings"], dict) or not region["column_mappings"]:
        raise ValueError(f"{region_id}: column_mappings must explicitly map at least one Excel column")
    normalized_names = []
    mapping_by_number = {}
    for letter, mapping in region["column_mappings"].items():
        if not isinstance(letter, str) or not re.fullmatch(r"[A-Z]{1,3}", letter):
            raise ValueError(f"{region_id}: invalid mapped Excel column {letter!r}")
        number = _column_number(letter)
        if number < min_col or number > max_col:
            raise ValueError(f"{region_id}: mapped column {letter} is outside source_range")
        if not isinstance(mapping, dict):
            raise ValueError(f"{region_id}: mapping for column {letter} must be an object")
        name = mapping.get("normalized_name")
        role = mapping.get("role")
        data_type = mapping.get("data_type")
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"{region_id}: column {letter} needs a normalized_name")
        if role not in VALID_ROLES:
            raise ValueError(f"{region_id}: column {letter} role must be one of {sorted(VALID_ROLES)}")
        if data_type not in VALID_DATA_TYPES:
            raise ValueError(f"{region_id}: column {letter} data_type must be one of {sorted(VALID_DATA_TYPES)}")
        if "unit_original" not in mapping:
            raise ValueError(
                f"{region_id}: column {letter} must explicitly declare unit_original "
                "(use null when no unit applies or the unit is unknown)"
            )
        unit = mapping["unit_original"]
        normalized_unit = mapping.get("unit_normalized")
        if unit is not None and not isinstance(unit, str):
            raise ValueError(f"{region_id}: unit_original for {letter} must be a string or null")
        if normalized_unit is not None and normalized_unit != unit:
            raise ValueError(
                f"{region_id}: automatic unit conversion is not implemented; "
                "unit_normalized must be null or equal unit_original"
            )
        normalized_names.append(name.strip())
        mapping_by_number[number] = {
            **mapping,
            "normalized_name": name.strip(),
            "role": role,
            "data_type": data_type,
            "unit_original": unit,
        }
    if len(normalized_names) != len(set(normalized_names)):
        raise ValueError(f"{region_id}: normalized column names must be unique")
    y_columns = region["y_columns"]
    if not isinstance(y_columns, list) or not y_columns:
        raise ValueError(f"{region_id}: y_columns must select at least one dependent-variable column")
    for letter in y_columns:
        number = _column_number(letter) if isinstance(letter, str) else -1
        if number not in mapping_by_number:
            raise ValueError(f"{region_id}: dependent-variable column {letter!r} is not mapped")
        if mapping_by_number[number]["role"] != "dependent_variable":
            raise ValueError(f"{region_id}: y column {letter} must have role dependent_variable")
        if mapping_by_number[number]["data_type"] not in {"number", "integer", "string"}:
            raise ValueError(f"{region_id}: y column {letter} needs an explicit numeric, integer or string data type")
    x_column = region.get("x_column")
    if x_column is not None:
        number = _column_number(x_column)
        if number not in mapping_by_number or mapping_by_number[number]["role"] != "independent_variable":
            raise ValueError(f"{region_id}: x_column must be mapped with role independent_variable")
    for key in ("sample_column", "replicate_column", "time_column", "cycle_column", "channel_column"):
        letter = region.get(key)
        if letter is not None and _column_number(letter) not in mapping_by_number:
            raise ValueError(f"{region_id}: {key} {letter} is not mapped")
    for key in ("condition_columns", "grouping_columns", "forward_fill_columns"):
        values = region.get(key, [])
        if not isinstance(values, list):
            raise ValueError(f"{region_id}: {key} must be an array")
        for letter in values:
            number = _column_number(letter)
            if number not in mapping_by_number:
                raise ValueError(f"{region_id}: {key} contains unmapped column {letter}")
    if region.get("replicate_kind", "unknown") not in {"unknown", "technical", "independent"}:
        raise ValueError(f"{region_id}: replicate_kind must be unknown, technical or independent")
    if region.get("replicate_column") and region.get("replicate_kind", "unknown") == "independent":
        if region.get("replicate_independence_confirmed") is not True:
            raise ValueError(f"{region_id}: independent replicates require explicit replicate_independence_confirmed=true")
        if not isinstance(region.get("replicate_definition"), str) or not region["replicate_definition"].strip():
            raise ValueError(f"{region_id}: independent replicates require replicate_definition")
    if region["observation_type"] not in {
        "measured", "calculated", "image_derived", "model_prediction", "simulation", "reference", "unknown"
    }:
        raise ValueError(f"{region_id}: observation_type must be explicitly selected")
    if region["missing_value_policy"] not in {"preserve_as_missing", "skip_row"}:
        raise ValueError(f"{region_id}: missing_value_policy must be preserve_as_missing or skip_row")
    if region["formula_value_policy"] not in {"exclude", "cached_only", "reject"}:
        raise ValueError(f"{region_id}: formula_value_policy must be exclude, cached_only or reject")
    if region.get("merged_cell_policy", "preserve_blanks") not in {"preserve_blanks", "forward_fill_metadata"}:
        raise ValueError(f"{region_id}: unsupported merged_cell_policy")
    allowed_forward_fill = set(
        ([region.get("sample_column")] if region.get("sample_column") else [])
        + list(region.get("condition_columns", []))
        + list(region.get("grouping_columns", []))
    )
    if not set(region.get("forward_fill_columns", [])) <= allowed_forward_fill:
        raise ValueError(f"{region_id}: forward_fill_columns may contain only explicitly mapped sample/condition/group columns")
    limits = region.get("numeric_limits", {})
    if not isinstance(limits, dict):
        raise ValueError(f"{region_id}: numeric_limits must be an object")
    for letter, bounds in limits.items():
        if letter not in region["column_mappings"] or not isinstance(bounds, dict):
            raise ValueError(f"{region_id}: numeric_limits has an unmapped column or invalid bounds")
        lower, upper = bounds.get("minimum"), bounds.get("maximum")
        if lower is not None and (isinstance(lower, bool) or not isinstance(lower, (int, float))):
            raise ValueError(f"{region_id}: numeric minimum must be numeric")
        if upper is not None and (isinstance(upper, bool) or not isinstance(upper, (int, float))):
            raise ValueError(f"{region_id}: numeric maximum must be numeric")
        if lower is not None and upper is not None and lower > upper:
            raise ValueError(f"{region_id}: numeric minimum cannot exceed maximum")
    return {
        "region_id": region_id,
        "bounds": (min_col, min_row, max_col, max_row),
        "header_rows": header_rows,
        "data_start_row": data_start,
        "mapping_by_number": mapping_by_number,
        "y_columns": [_column_number(letter) for letter in y_columns],
        "x_column": _column_number(x_column) if x_column else None,
    }


def _typed_value(value: Any, data_type: str) -> tuple[Any, float | None, str]:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None, None, "missing"
    if data_type in {"number", "integer"}:
        if isinstance(value, bool):
            return _json_value(value), None, "parse_failed"
        if isinstance(value, (int, float)):
            number = float(value)
        elif isinstance(value, str) and NUMBER.fullmatch(value.strip()):
            number = float(value.strip())
        else:
            return _json_value(value), None, "parse_failed"
        if not math.isfinite(number) or (data_type == "integer" and not number.is_integer()):
            return _json_value(value), None, "parse_failed"
        typed = int(number) if data_type == "integer" else number
        return typed, number, "observed"
    if data_type == "datetime":
        if isinstance(value, (datetime, date, time)):
            return value.isoformat(), None, "observed"
        return _json_value(value), None, "parse_failed"
    if data_type == "boolean":
        if isinstance(value, bool):
            return value, None, "observed"
        return _json_value(value), None, "parse_failed"
    if data_type == "string":
        return _display_value(value), None, "observed"
    return _json_value(value), None, "observed"


def _atomic_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    temporary.replace(path)


@contextmanager
def _staging_directory(target: Path) -> Iterator[Path]:
    raw_target = target.expanduser().absolute()
    for ancestor in (raw_target, *raw_target.parents):
        if ancestor.exists() and ancestor.is_symlink():
            raise ValueError(f"refusing output through a symbolic link: {ancestor}")
    target = raw_target.resolve()
    if target.exists():
        raise FileExistsError(f"refusing to overwrite an existing output directory: {target}")
    if any(part.casefold() in {"raw", "original_received"} for part in target.parts):
        raise ValueError("derived output must not be written inside raw/original_received")
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=target.name + ".tmp-", dir=target.parent))
    try:
        yield staging
        if target.exists():
            raise FileExistsError(f"output directory appeared during processing: {target}")
        os.replace(staging, target)
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def _write_raw_cell_inventory(
    source: Path,
    output_path: Path,
    expected_hash: str,
    candidate_ranges: list[tuple[str, str]] | None = None,
) -> int:
    """Preserve every non-empty cell across all sheets, including cells outside candidate regions.

    Merged cells carry their anchor cell's value into the covered coordinates so
    that multi-row headers remain auditable; the anchor is recorded explicitly.
    Candidate-region membership is annotation only and never causes removal.
    """
    ranges = list(candidate_ranges or [])
    count = 0
    with _loaded_workbooks(source) as (formula_book, cached_book):
        with output_path.open("w", encoding="utf-8", newline="\n") as stream:
            for ws in formula_book.worksheets:
                cached_ws = cached_book[ws.title]
                from openpyxl.utils import get_column_letter

                merged_lookup: dict[str, str] = {}
                for merged in ws.merged_cells.ranges:
                    min_c, min_r, max_c, max_r = _range_bounds(
                        str(merged.coord).replace("$", "")
                    )
                    anchor = f"{get_column_letter(min_c)}{min_r}"
                    for row_number in range(min_r, max_r + 1):
                        for column_number in range(min_c, max_c + 1):
                            merged_lookup[f"{get_column_letter(column_number)}{row_number}"] = anchor
                for row in ws.iter_rows(
                    min_row=1, max_row=ws.max_row, min_col=1, max_col=ws.max_column
                ):
                    for cell in row:
                        raw = _cell_json_record(cell, cached_ws.cell(cell.row, cell.column))
                        merged_parent = None
                        if _is_blank(raw["value"]) and raw["formula"] is None:
                            anchor = merged_lookup.get(cell.coordinate)
                            if anchor is None or anchor == cell.coordinate:
                                continue
                            parent = ws[anchor]
                            raw = _cell_json_record(parent, cached_ws.cell(parent.row, parent.column))
                            merged_parent = anchor
                        outside = not any(
                            sheet == ws.title
                            and _range_bounds(ref)[0] <= cell.column <= _range_bounds(ref)[2]
                            and _range_bounds(ref)[1] <= cell.row <= _range_bounds(ref)[3]
                            for sheet, ref in ranges
                        )
                        record = {
                            "source_sha256": expected_hash,
                            "sheet_name": ws.title,
                            "sheet_state": ws.sheet_state,
                            "cell": cell.coordinate,
                            "row_index": cell.row,
                            "column_index": cell.column,
                            "raw_value": raw["value"],
                            "raw_data_type": raw["data_type"],
                            "raw_value_kind": raw["value_kind"],
                            "formula": raw["formula"],
                            "cached_value": raw["cached_value"],
                            "cached_value_available": raw["cached_value_available"],
                            "number_format": raw["number_format"],
                            "merged_parent_cell": merged_parent,
                            "outside_candidate_regions": outside if ranges else None,
                        }
                        stream.write(json.dumps(record, ensure_ascii=False, allow_nan=False) + "\n")
                        count += 1
    if _sha256(source) != expected_hash:
        raise RuntimeError("source workbook changed during raw cell inventory export")
    return count


def _unsupported_inspection(source_path: Path, output_dir: Path, message: str) -> dict[str, Any]:
    result = {
        "schema_version": SCHEMA_VERSION,
        "status": "UNSUPPORTED_FORMAT",
        "source_workbook": source_path.name,
        "source_sha256": _sha256(source_path) if source_path.is_file() else None,
        "message": message,
        "stages": {
            "workbook_reading": {"status": "UNSUPPORTED_FORMAT"},
            "table_region_detection": {"status": "NOT_RUN"},
            "scientific_semantic_mapping": {"status": "NOT_RUN"},
            "scientific_analysis": {"status": "NOT_RUN"},
        },
        "coverage": {
            "workbook_structure_read_coverage": {"ratio": None, "status": "NOT_MEASURABLE"},
            "data_region_identification_coverage": {"ratio": None, "status": "NOT_RUN"},
            "semantic_mapping_completion_rate": {"ratio": None, "status": "NOT_RUN"},
            "scientific_analysis_completion_rate": {"ratio": None, "status": "NOT_RUN"},
        },
    }
    with _staging_directory(output_dir) as staging:
        _atomic_json(staging / "workbook_inspection.json", result)
    return result


def inspect_to_directory(
    source: str | Path,
    output_dir: str | Path,
    *,
    source_artifact_id: str | None = None,
) -> dict[str, Any]:
    source_path = Path(source).expanduser()
    if source_path.is_symlink():
        raise ValueError("refusing to inspect a symbolic-link source")
    path = source_path.resolve(strict=True)
    if path.suffix.lower() not in {".xlsx", ".xlsm"}:
        return _unsupported_inspection(
            path, Path(output_dir),
            "Only XLSX and non-macro-reading XLSM OOXML workbooks are implemented; legacy XLS is unsupported.",
        )
    try:
        inspection = inspect_workbook(path, source_artifact_id=source_artifact_id)
    except ValueError as exc:
        return _unsupported_inspection(path, Path(output_dir), str(exc))
    template = build_mapping_template(inspection)
    with _staging_directory(Path(output_dir)) as staging:
        inventory_path = staging / "raw_cell_inventory.jsonl"
        candidate_ranges = [
            (sheet["sheet_name"], candidate["source_range"])
            for sheet in inspection["sheets"]
            for candidate in sheet.get("data_region_candidates", [])
        ]
        inventory_count = _write_raw_cell_inventory(
            path, inventory_path, inspection["source_sha256"], candidate_ranges
        )
        inspection["raw_cell_inventory"] = {
            "path": "raw_cell_inventory.jsonl",
            "non_empty_cell_count": inventory_count,
            "sha256": _sha256(inventory_path),
            "preserves_values_formulas_caches_units_and_cell_coordinates": True,
        }
        _atomic_json(staging / "workbook_inspection.json", inspection)
        _atomic_json(staging / "mapping_template.json", template)
    return {
        "status": inspection["status"],
        "source_sha256": inspection["source_sha256"],
        "sheet_count": len(inspection["sheets"]),
        "region_candidate_count": len(template["regions"]),
        "output_dir": str(Path(output_dir).expanduser().resolve()),
        "mapping_status": (
            "blocked_unsupported_components"
            if inspection["status"] == "UNSUPPORTED_FORMAT"
            else "draft_requires_researcher_confirmation"
        ),
        "stage_statuses": inspection["stages"],
        "coverage": inspection["coverage"],
    }


def _resolve_source(project_root: str | Path, artifact_id: str) -> tuple[Path, dict[str, Any]]:
    record = load_artifact_record(project_root, artifact_id)
    if record.get("format_id") != "excel_workbook" and Path(record.get("original_name", "")).suffix.lower() not in {".xlsx", ".xlsm"}:
        raise ValueError(f"Artifact {artifact_id} is not registered as an XLSX/XLSM workbook")
    path = resolve_artifact_path(project_root, artifact_id)
    return path, record


def _parse_region(
    ws: Any,
    cached_ws: Any,
    region: dict[str, Any],
    source_record: dict[str, Any],
    source_hash: str,
    output_dir: Path,
) -> tuple[dict[str, Any], dict[str, Any]]:
    from openpyxl.utils import get_column_letter

    from .evidence import strip_preview_fields

    validated = _validate_region_mapping(region)
    min_col, min_row, max_col, max_row = validated["bounds"]
    if max_row > ws.max_row or max_col > ws.max_column:
        raise ValueError(f"{region['region_id']}: selected source_range exceeds the populated worksheet dimension")
    mapped = validated["mapping_by_number"]
    formula_columns = set(mapped)
    if region["formula_value_policy"] == "reject":
        for row in range(validated["data_start_row"], max_row + 1):
            for col in formula_columns:
                if getattr(ws.cell(row, col), "data_type", None) == "f":
                    raise ValueError(
                        f"{region['region_id']}: formula found in selected data cell "
                        f"{ws.title}!{ws.cell(row, col).coordinate}; formula policy is reject"
                    )

    out = output_dir / "regions" / region["region_id"]
    out.mkdir(parents=True, exist_ok=False)
    columns = sorted(mapped)
    normalized_names = [mapped[col]["normalized_name"] for col in columns]
    header_paths = {
        col: _header_path(ws, col, validated["header_rows"])
        for col in columns
    }
    labels = {
        col: _header_label(header_paths[col])
        for col in columns
    }
    data_rows = 0
    skipped_rows = 0
    formula_count = 0
    formula_missing_cache_count = 0
    missing_counts: Counter[str] = Counter()
    invalid_counts: Counter[str] = Counter()
    nonempty_counts: Counter[str] = Counter()
    duplicate_rows = 0
    duplicate_seen: set[str] = set()
    numeric_state: dict[str, dict[str, Any]] = {
        mapped[col]["normalized_name"]: {
            "count": 0, "mean": 0.0, "m2": 0.0, "minimum": None, "maximum": None,
            "below_minimum": 0, "above_maximum": 0,
        }
        for col in columns if mapped[col]["data_type"] in {"number", "integer"}
    }
    numeric_limits = region.get("numeric_limits", {})
    x_repeat_count = 0
    x_seen: set[str] = set()
    x_non_monotonic_count = 0
    previous_x: float | None = None
    sample_missing_count = 0
    condition_missing_count = 0
    warnings: list[str] = []
    forward_fill_values: dict[int, tuple[Any, str | None]] = {}
    formula_policy = region["formula_value_policy"]
    fill_columns = {_column_number(letter) for letter in region.get("forward_fill_columns", [])}
    base_locator = {
        "source_artifact_id": source_record["artifact_id"],
        "source_workbook": source_record["original_name"],
        "source_sha256": source_hash,
        "sheet_name": ws.title,
        "region_id": region["region_id"],
    }
    normalized_path = out / "normalized_table.csv"
    observations_path = out / "observations.jsonl"
    provenance_path = out / "cell_provenance.jsonl"
    with normalized_path.open("w", encoding="utf-8", newline="") as table_stream, \
            observations_path.open("w", encoding="utf-8", newline="\n") as observations_stream, \
            provenance_path.open("w", encoding="utf-8", newline="\n") as provenance_stream:
        table_writer = csv.DictWriter(
            table_stream, fieldnames=["_source_row", "_source_sheet"] + normalized_names
        )
        table_writer.writeheader()
        for row_index in range(min_row, max_row + 1):
            is_header = row_index in validated["header_rows"]
            is_data = row_index >= validated["data_start_row"]
            row_values: dict[int, Any] = {}
            row_status: dict[int, str] = {}
            inherited_from: dict[int, str | None] = {}
            for col in range(min_col, max_col + 1):
                cell = ws.cell(row_index, col)
                cached_cell = cached_ws.cell(row_index, col)
                raw_record = _cell_json_record(cell, cached_cell)
                effective_value = cell.value
                value_origin = "source_cell"
                formula = getattr(cell, "data_type", None) == "f"
                if formula:
                    cached_value = cached_cell.value
                    if is_data and col in mapped:
                        formula_count += 1
                        if formula_policy == "exclude":
                            effective_value = None
                            row_status[col] = "parse_failed"
                        elif formula_policy == "cached_only":
                            effective_value = cached_value
                            if cached_value is None:
                                formula_missing_cache_count += 1
                                row_status[col] = "parse_failed"
                            else:
                                value_origin = "formula_cached_value_unverified"
                if (
                    is_data and col in fill_columns and _is_blank(effective_value)
                    and region.get("merged_cell_policy") == "forward_fill_metadata"
                    and col in forward_fill_values
                ):
                    effective_value, inherited_from_cell = forward_fill_values[col]
                    value_origin = "forward_filled_metadata"
                    inherited_from[col] = inherited_from_cell
                elif is_data and col in fill_columns and not _is_blank(effective_value):
                    forward_fill_values[col] = (effective_value, cell.coordinate)
                if is_data and col in mapped:
                    typed, _, status = _typed_value(effective_value, mapped[col]["data_type"])
                    if col in row_status:
                        status = row_status[col]
                    row_values[col] = typed
                    row_status[col] = status
                    name = mapped[col]["normalized_name"]
                    if status == "missing":
                        missing_counts[name] += 1
                    else:
                        nonempty_counts[name] += 1
                        if status == "parse_failed":
                            invalid_counts[name] += 1
                    if status == "observed" and name in numeric_state:
                        value_numeric = float(typed)
                        state = numeric_state[name]
                        state["count"] += 1
                        delta = value_numeric - state["mean"]
                        state["mean"] += delta / state["count"]
                        state["m2"] += delta * (value_numeric - state["mean"])
                        state["minimum"] = value_numeric if state["minimum"] is None else min(state["minimum"], value_numeric)
                        state["maximum"] = value_numeric if state["maximum"] is None else max(state["maximum"], value_numeric)
                        limit = numeric_limits.get(get_column_letter(col), {})
                        if limit.get("minimum") is not None and value_numeric < limit["minimum"]:
                            state["below_minimum"] += 1
                        if limit.get("maximum") is not None and value_numeric > limit["maximum"]:
                            state["above_maximum"] += 1
                if row_index >= validated["data_start_row"]:
                    provenance = {
                        **base_locator,
                        "cell": cell.coordinate,
                        "row_index": row_index,
                        "column_index": col,
                        "column_letter": get_column_letter(col),
                        "mapped_column": mapped[col]["normalized_name"] if col in mapped else None,
                        "role": mapped[col]["role"] if col in mapped else None,
                        "raw_value": raw_record["value"],
                        "raw_data_type": raw_record["data_type"],
                        "raw_value_kind": raw_record["value_kind"],
                        "formula": raw_record["formula"],
                        "cached_value": raw_record["cached_value"],
                        "cached_value_available": raw_record["cached_value_available"],
                        "effective_value": _json_value(effective_value) if col in mapped else None,
                        "value_origin": value_origin if col in mapped else None,
                        "inherited_from_cell": inherited_from.get(col),
                        "number_format": raw_record["number_format"],
                    }
                    provenance_stream.write(json.dumps(provenance, ensure_ascii=False, allow_nan=False) + "\n")
                elif is_header:
                    provenance_stream.write(json.dumps({
                        **base_locator,
                        "cell": cell.coordinate,
                        "row_index": row_index,
                        "column_letter": get_column_letter(col),
                        "mapped_column": mapped[col]["normalized_name"] if col in mapped else None,
                        "raw_value": raw_record["value"],
                        "raw_data_type": raw_record["data_type"],
                        "raw_value_kind": raw_record["value_kind"],
                        "formula": raw_record["formula"],
                        "cached_value": raw_record["cached_value"],
                        "header_row": True,
                    }, ensure_ascii=False, allow_nan=False) + "\n")
            if not is_data:
                continue
            y_statuses = [row_status.get(col, "missing") for col in validated["y_columns"]]
            if region["missing_value_policy"] == "skip_row" and all(status != "observed" for status in y_statuses):
                skipped_rows += 1
                continue
            data_rows += 1
            output_row = {"_source_row": row_index, "_source_sheet": ws.title}
            for col in columns:
                name = mapped[col]["normalized_name"]
                value = row_values.get(col)
                output_row[name] = _display_value(value) if value is not None else ""
            table_writer.writerow(output_row)

            if region.get("sample_column"):
                sample_col = _column_number(region["sample_column"])
                sample_value = row_values.get(sample_col)
                if sample_value is None:
                    sample_missing_count += 1
            if any(row_values.get(_column_number(letter)) is None for letter in region.get("condition_columns", [])):
                condition_missing_count += 1

            if validated["x_column"] is not None:
                x_value = row_values.get(validated["x_column"])
                x_number = None
                if isinstance(x_value, (int, float)) and not isinstance(x_value, bool):
                    x_number = float(x_value)
                elif isinstance(x_value, str):
                    try:
                        x_number = datetime.fromisoformat(x_value).timestamp()
                    except ValueError:
                        x_number = None
                if x_value is not None:
                    token = json.dumps(_json_value(x_value), sort_keys=True, ensure_ascii=False)
                    if token in x_seen:
                        x_repeat_count += 1
                    x_seen.add(token)
                if x_number is not None:
                    if previous_x is not None and x_number <= previous_x:
                        x_non_monotonic_count += 1
                    previous_x = x_number

            duplicate_key = json.dumps(
                {mapped[col]["normalized_name"]: _json_value(row_values.get(col)) for col in columns},
                sort_keys=True, ensure_ascii=False, separators=(",", ":"),
            )
            if duplicate_key in duplicate_seen:
                duplicate_rows += 1
            else:
                duplicate_seen.add(duplicate_key)

            for col in validated["y_columns"]:
                value = row_values.get(col)
                status = row_status.get(col, "missing")
                ymap = mapped[col]
                x_entry = None
                if validated["x_column"] is not None:
                    x_col = validated["x_column"]
                    xmap = mapped[x_col]
                    x_entry = {
                        "variable": xmap["normalized_name"],
                        "value": _json_value(row_values.get(x_col)),
                        "unit_original": xmap.get("unit_original"),
                        "source_cell": ws.cell(row_index, x_col).coordinate,
                    }
                sample_value = row_values.get(_column_number(region["sample_column"])) if region.get("sample_column") else None
                condition_values = {
                    mapped[_column_number(letter)]["normalized_name"]:
                    _json_value(row_values.get(_column_number(letter)))
                    for letter in region.get("condition_columns", [])
                }
                replicate_value = row_values.get(_column_number(region["replicate_column"])) if region.get("replicate_column") else None
                cell = ws.cell(row_index, col)
                identity_input = f"{source_hash}|{ws.title}|{cell.coordinate}|{ymap['normalized_name']}"
                observation_id = "OBS-" + hashlib.sha256(identity_input.encode("utf-8")).hexdigest()[:20]
                flags = []
                if status == "missing":
                    flags.append("missing_source_cell")
                elif status == "parse_failed":
                    flags.append("value_not_usable_for_selected_data_type")
                if getattr(cell, "data_type", None) == "f":
                    flags.append("formula_not_executed")
                    if formula_policy == "cached_only" and status == "observed":
                        flags.append("cached_formula_value_not_recalculated_or_independently_verified")
                if inherited_from:
                    flags.append("metadata_value_forward_filled_from_merged_or_blank_cell")
                observation = {
                    "schema_version": SCHEMA_VERSION,
                    "observation_id": observation_id,
                    "dataset_id": "DS-" + hashlib.sha256(
                        f"{source_hash}|{region['region_id']}".encode("utf-8")
                    ).hexdigest()[:16],
                    "sample_id": None,
                    "experiment_id": None,
                    "condition_id": None,
                    "replicate_id": _display_value(replicate_value) if replicate_value is not None else None,
                    "observation_type": region["observation_type"],
                    "variable": ymap["normalized_name"],
                    "value_status": status,
                    "value": _json_value(value),
                    "value_numeric": (
                        float(value) if isinstance(value, (int, float)) and not isinstance(value, bool)
                        else None
                    ),
                    "unit_original": ymap.get("unit_original"),
                    "unit_normalized": ymap.get("unit_normalized"),
                    "uncertainty": None,
                    "uncertainty_type": None,
                    "axis_values": [x_entry] if x_entry else [],
                    "source_artifact_ids": [source_record["artifact_id"]],
                    "source_locator": {
                        **base_locator,
                        "cell": cell.coordinate,
                        "row_index": row_index,
                        "column_letter": get_column_letter(col),
                        "source_range": region["source_range"],
                    },
                    "derived_from_observation_ids": [],
                    "analysis_run_id": None,
                    "quality_flags": flags,
                    "metadata": {
                        "identity_origin": "deterministic_id_from_source_hash_and_cell_locator",
                        "sample_label_raw": _json_value(sample_value),
                        "condition_values_raw": condition_values,
                        "group_values_raw": {
                            mapped[_column_number(letter)]["normalized_name"]:
                            _json_value(row_values.get(_column_number(letter)))
                            for letter in region.get("grouping_columns", [])
                        },
                        "replicate_kind": region.get("replicate_kind", "unknown"),
                        "source_row": row_index,
                    },
                }
                observations_stream.write(json.dumps(observation, ensure_ascii=False, allow_nan=False) + "\n")

    source_locator_columns = []
    for col in columns:
        source_locator_columns.append({
            "column_letter": get_column_letter(col),
            "normalized_name": mapped[col]["normalized_name"],
            "source_header_path": header_paths[col],
            "source_label": labels[col],
            "header_cell_coordinates": [f"{get_column_letter(col)}{row}" for row in validated["header_rows"]],
            "data_cell_range": f"{get_column_letter(col)}{validated['data_start_row']}:{get_column_letter(col)}{max_row}",
        })
    axes = []
    if validated["x_column"] is not None:
        xmap = mapped[validated["x_column"]]
        axes.append({
            "name": xmap["normalized_name"],
            "unit_original": xmap.get("unit_original"),
            "unit_normalized": xmap.get("unit_normalized"),
            "role": "independent_variable",
        })
    for col in validated["y_columns"]:
        ymap = mapped[col]
        axes.append({
            "name": ymap["normalized_name"],
            "unit_original": ymap.get("unit_original"),
            "unit_normalized": ymap.get("unit_normalized"),
            "role": "dependent_variable",
        })
    dataset_id = "DS-" + hashlib.sha256(
        f"{source_hash}|{region['region_id']}".encode("utf-8")
    ).hexdigest()[:16]
    reader_version = importlib.metadata.version("openpyxl")
    for col in validated["y_columns"]:
        name = mapped[col]["normalized_name"]
        if mapped[col].get("unit_original") is None:
            warnings.append(f"unit is not confirmed for dependent variable {name}")
    if validated["x_column"] is not None and mapped[validated["x_column"]].get("unit_original") is None:
        warnings.append(f"unit is not confirmed for independent variable {mapped[validated['x_column']]['normalized_name']}")
    if region.get("replicate_column") and region.get("replicate_kind", "unknown") != "independent":
        warnings.append("replicate observations are not declared independent; no independent-replicate n is asserted")
    if formula_count:
        warnings.append(f"{formula_count} selected data cells contain formulas; formulas were not executed")
    if formula_missing_cache_count:
        warnings.append(f"{formula_missing_cache_count} formula cells had no cached value and were not treated as measurements")
    if invalid_counts:
        warnings.append("One or more source values could not be interpreted using the user-confirmed column data type")
    if duplicate_rows:
        warnings.append("Repeated mapped rows were detected and retained; no automatic deduplication was applied")
    if x_repeat_count:
        warnings.append("Repeated independent-axis values were detected and retained")
    if x_non_monotonic_count:
        warnings.append("Independent-axis values are non-monotonic in source row order; source order was preserved")
    for name, state in numeric_state.items():
        if state["below_minimum"] or state["above_maximum"]:
            warnings.append(f"Values outside user-supplied numeric limits were retained for {name}")
    if not region.get("sample_column"):
        warnings.append("No sample label column was mapped; sample identity remains unknown")
    if not region.get("condition_columns"):
        warnings.append("No experimental condition columns were mapped; condition identity remains unknown")
    parse_status = "partial" if formula_count or invalid_counts else "parsed"
    qc = {
        "schema_version": SCHEMA_VERSION,
        "parse_status": parse_status,
        "operation_id": "excel.qc",
        "source_artifact_ids": [source_record["artifact_id"]],
        "source_sha256": source_hash,
        "dataset_id": dataset_id,
        "region_id": region["region_id"],
        "sheet_name": ws.title,
        "source_range": region["source_range"],
        "row_count_in_source_range": max_row - validated["data_start_row"] + 1,
        "parsed_row_count": data_rows,
        "skipped_row_count": skipped_rows,
        "formula_cell_count_in_selected_columns": formula_count,
        "formula_missing_cached_value_count": formula_missing_cache_count,
        "duplicate_mapped_row_count": duplicate_rows,
        "repeated_x_value_count": x_repeat_count,
        "non_monotonic_x_step_count": x_non_monotonic_count,
        "sample_missing_row_count": sample_missing_count,
        "condition_missing_row_count": condition_missing_count,
        "missing_counts_by_column": dict(missing_counts),
        "invalid_counts_by_column": dict(invalid_counts),
        "numeric_summary_by_column": numeric_state,
        "warnings": list(dict.fromkeys(warnings)),
        "status": "completed",
        "interpretation": "QC findings are reported without modifying, deleting or excluding source values.",
    }
    dataset_columns = []
    for col in columns:
        name = mapped[col]["normalized_name"]
        numeric = numeric_state.get(name)
        count = numeric["count"] if numeric else 0
        nonempty = nonempty_counts[name]
        dataset_columns.append({
            "name": name,
            "source_label": labels[col],
            "data_type": mapped[col]["data_type"],
            "unit_original": mapped[col].get("unit_original"),
            "unit_normalized": mapped[col].get("unit_normalized"),
            "source_column_letter": get_column_letter(col),
            "source_header_path": header_paths[col],
            "role": mapped[col]["role"],
            "non_empty": nonempty,
            "missing_count": missing_counts[name],
            "numeric_fraction": count / nonempty if nonempty else 0.0,
            "numeric_candidate": bool(numeric and count and count / max(nonempty, 1) >= 0.95),
            "minimum": numeric["minimum"] if numeric else None,
            "maximum": numeric["maximum"] if numeric else None,
            "mean": numeric["mean"] if count else None,
            "sample_std": math.sqrt(numeric["m2"] / (count - 1)) if count > 1 else None,
        })
    dataset = {
        "schema_version": SCHEMA_VERSION,
        "dataset_id": dataset_id,
        "dataset_name": region.get("dataset_name") or f"{source_record['original_name']} — {ws.title} — {region['source_range']}",
        "source_path": source_record.get("stored_relative_path") or source_record["original_name"],
        "row_count": data_rows,
        "irregular_row_count": 0,
        "irregular_rows_sample": [],
        "delimiter": None,
        "encoding": None,
        "has_header": True,
        "decimal_comma_candidate": False,
        "decimal_comma_applied": False,
        "modality": "tabular_excel",
        "artifact_ids": [source_record["artifact_id"]],
        "sample_ids": [],
        "experiment_ids": [],
        "condition_ids": [],
        "observation_ids": [],
        "axes": axes,
        "columns": dataset_columns,
        "replicate_definition": region.get("replicate_definition"),
        "independence_assessed": (
            region.get("replicate_kind") == "independent"
            and region.get("replicate_independence_confirmed") is True
        ),
        "metadata_completeness": "partial",
        "source_locators": [
            {
                "source_artifact_id": source_record["artifact_id"],
                "source_workbook": source_record["original_name"],
                "source_sha256": source_hash,
                "sheet_name": ws.title,
                "sheet_state": ws.sheet_state,
                "source_range": region["source_range"],
                "header_rows": validated["header_rows"],
                "data_start_row": validated["data_start_row"],
                "columns": source_locator_columns,
            }
        ],
        "created_by": "data_analysis.excel",
        "created_at": datetime.now().astimezone().isoformat(),
        "source_sha256": source_hash,
        "source_artifact_ids": [source_record["artifact_id"]],
        "analysis_run_id": None,
        "operation_id": OPERATION_PARSE,
        "analysis_parameters": {
            # Strip inspection-only previews/candidates before the mapping
            # becomes formal Dataset provenance (defence in depth with the
            # whitelist applied again by evidence._analysis_parameters()).
            "region_mapping": strip_preview_fields(region),
            "formula_policy": formula_policy,
            "missing_value_policy": region["missing_value_policy"],
            "source_worksheet_state": ws.sheet_state,
            "reader_id": READER_ID,
            "reader_version": reader_version,
        },
        "normalized_table_path": "normalized_table.csv",
        "observations_path": "observations.jsonl",
        "cell_provenance_path": "cell_provenance.jsonl",
        "observation_count": data_rows * len(validated["y_columns"]),
        "warnings": qc["warnings"],
        "limitations": [
            "Workbook formulas are never executed; cached values are accepted only when the mapping explicitly selects cached_only.",
            "VBA macros and external links are not executed or followed.",
            "No sample, experiment or condition IDs are invented from labels.",
            "No unit conversion is performed by this reader.",
        ],
    }
    _atomic_json(out / "dataset.json", dataset)
    _atomic_json(out / "qc_report.json", qc)
    parse_report = {
        "schema_version": SCHEMA_VERSION,
        "parse_status": parse_status,
        "parse_assurance": "structurally_validated",
        "reader_id": READER_ID,
        "reader_version": reader_version,
        "operation_id": OPERATION_PARSE,
        "source_artifact_ids": [source_record["artifact_id"]],
        "source_sha256": source_hash,
        "dataset_id": dataset_id,
        "region_id": region["region_id"],
        "sheet_name": ws.title,
        "source_range": region["source_range"],
        "header_rows": validated["header_rows"],
        "data_start_row": validated["data_start_row"],
        "parsed_row_count": data_rows,
        "skipped_row_count": skipped_rows,
        "formula_cell_count": formula_count,
        "formula_missing_cached_value_count": formula_missing_cache_count,
        "source_cell_provenance_path": "cell_provenance.jsonl",
        "observations_path": "observations.jsonl",
        "normalized_table_path": "normalized_table.csv",
        "qc_report_path": "qc_report.json",
        "warnings": qc["warnings"],
        "limitations": dataset["limitations"],
    }
    _atomic_json(out / "parse_report.json", parse_report)
    return dataset, qc


def _record_parse_completion(
    project_root: str | Path,
    artifact_id: str,
    record: dict[str, Any],
    source_hash: str,
    parser_version: str,
    summary_regions: list[dict[str, Any]],
    warnings: list[str],
) -> None:
    """Commit registry state only after the corresponding parse artifacts exist."""
    record_path = Path(project_root).expanduser().resolve() / "registry" / "artifacts" / f"{artifact_id}.json"
    updated_record = dict(record)
    updated_record.update({
        "parse_status": "partial" if any(item["parse_status"] == "partial" for item in summary_regions) else "parsed",
        "parse_assurance": "structurally_validated",
        "parser_id": READER_ID,
        "parser_version": parser_version,
        "quality_status": "acceptable_with_caveat" if warnings else "acceptable",
        "analysis_eligibility": "pending_author_decision",
        "warnings": list(dict.fromkeys(warnings)),
    })
    _atomic_json(record_path, updated_record)
    event_path = Path(project_root).expanduser().resolve() / "registry" / "events" / "events.jsonl"
    event_path.parent.mkdir(parents=True, exist_ok=True)
    with event_path.open("a", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps({
            "event_type": "artifact_parsed",
            "timestamp": datetime.now().astimezone().isoformat(),
            "artifact_id": artifact_id,
            "source_sha256": source_hash,
            "reader_id": READER_ID,
            "parser_version": parser_version,
            "parse_status": updated_record["parse_status"],
            "dataset_ids": [item["dataset_id"] for item in summary_regions],
        }, ensure_ascii=False, sort_keys=True) + "\n")


def parse_registered_workbook(
    project_root: str | Path,
    artifact_id: str,
    mapping_config: str | Path | dict[str, Any],
    output_dir: str | Path,
    *,
    _record_registry_state: bool = True,
) -> dict[str, Any]:
    source_path, record = _resolve_source(project_root, artifact_id)
    if isinstance(mapping_config, (str, Path)):
        mapping_text = Path(mapping_config).read_text(encoding="utf-8")
        mapping = json.loads(mapping_text)
    else:
        mapping = mapping_config
        mapping_text = json.dumps(mapping, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if not isinstance(mapping, dict) or mapping.get("schema_version") != SCHEMA_VERSION:
        raise ValueError("mapping_config must be a v1.0.0 JSON object")
    confirmation = _validate_mapping_confirmation(mapping)
    mapping_config_sha256 = hashlib.sha256(mapping_text.encode("utf-8")).hexdigest()
    if mapping.get("source_sha256") != record.get("sha256"):
        raise ValueError("mapping source_sha256 does not match the registered Artifact")
    supplied_ids = mapping.get("source_artifact_ids")
    if supplied_ids and artifact_id not in supplied_ids:
        raise ValueError("mapping source_artifact_ids does not contain the selected Artifact ID")
    regions = mapping.get("regions")
    if not isinstance(regions, list) or not regions:
        raise ValueError("mapping_config needs at least one explicitly confirmed region")
    region_ids = [item.get("region_id") for item in regions if isinstance(item, dict)]
    if len(region_ids) != len(regions) or len(region_ids) != len(set(region_ids)):
        raise ValueError("region mappings must be objects with unique region_id values")

    preflight = _preflight_workbook(source_path)
    if preflight.get("unsupported_features"):
        feature_names = ", ".join(sorted(preflight["unsupported_features"]))
        raise ExcelStageStatusError(
            "UNSUPPORTED_FORMAT",
            "workbook_reading",
            f"unsupported workbook components block scientific parsing: {feature_names}",
        )
    source_hash_before = _sha256(source_path)
    if source_hash_before != record["sha256"]:
        raise ValueError("registered Artifact SHA-256 mismatch before parsing")
    summary_regions = []
    warnings: list[str] = []
    with _loaded_workbooks(source_path) as (formula_book, cached_book):
        with _staging_directory(Path(output_dir)) as staging:
            (staging / "mapping_config.json").write_text(
                mapping_text if mapping_text.endswith("\n") else mapping_text + "\n",
                encoding="utf-8",
            )
            for region in regions:
                if region.get("sheet_name") not in formula_book.sheetnames:
                    raise ValueError(f"unknown worksheet in mapping: {region.get('sheet_name')!r}")
                dataset, qc = _parse_region(
                    formula_book[region["sheet_name"]],
                    cached_book[region["sheet_name"]],
                    region,
                    record,
                    source_hash_before,
                    staging,
                )
                dataset["mapping_config_sha256"] = mapping_config_sha256
                dataset["mapping_confirmation"] = confirmation
                _atomic_json(
                    staging / "regions" / region["region_id"] / "dataset.json",
                    dataset,
                )
                summary_regions.append({
                    "region_id": region["region_id"],
                    "dataset_id": dataset["dataset_id"],
                    "dataset_json": f"regions/{region['region_id']}/dataset.json",
                    "normalized_table": f"regions/{region['region_id']}/normalized_table.csv",
                    "qc_report": f"regions/{region['region_id']}/qc_report.json",
                    "parse_report": f"regions/{region['region_id']}/parse_report.json",
                    "row_count": qc["parsed_row_count"],
                    "quality_status": "acceptable_with_caveat" if qc["warnings"] else "acceptable",
                    "parse_status": qc["parse_status"],
                })
                warnings.extend(qc["warnings"])
            source_hash_after = _sha256(source_path)
            if source_hash_before != source_hash_after:
                raise RuntimeError("registered source workbook changed while it was parsed")
            parser_version = importlib.metadata.version("openpyxl")
            result = {
                "schema_version": SCHEMA_VERSION,
                "status": "PARSED" if not warnings else "PARSED_WITH_WARNINGS",
                "source_artifact_id": artifact_id,
                "source_workbook": record["original_name"],
                "source_sha256": source_hash_before,
                "reader_id": READER_ID,
                "reader_version": parser_version,
                "preflight": preflight,
                "mapping_status": "confirmed",
                "mapping_config_path": "mapping_config.json",
                "mapping_config_sha256": mapping_config_sha256,
                "mapping_confirmation": confirmation,
                "stages": {
                    "workbook_reading": {
                        "status": "COMPLETED",
                        "sheets_read": len(formula_book.sheetnames),
                        "sheets_expected": len(preflight["worksheet_xml_stats"]),
                    },
                    "table_region_detection": {
                        "status": "RESEARCHER_CONFIRMED_REGION_SET",
                        "confirmed_region_count": len(regions),
                        "recall_status": "NOT_MEASURABLE_WITHOUT_ANNOTATED_REFERENCE_REGIONS",
                    },
                    "scientific_semantic_mapping": {
                        "status": "CONFIRMED",
                        "confirmed_region_count": len(regions),
                        "confirmation_method": confirmation["confirmation_method"],
                    },
                    "scientific_analysis": {
                        "status": "NOT_RUN",
                        "reason": "Parsing/QC completion does not imply scientific analysis completion.",
                    },
                },
                "coverage": {
                    "workbook_structure_read_coverage": {
                        "numerator": len(formula_book.sheetnames),
                        "denominator": len(preflight["worksheet_xml_stats"]),
                        "ratio": (
                            len(formula_book.sheetnames) / len(preflight["worksheet_xml_stats"])
                            if preflight["worksheet_xml_stats"] else None
                        ),
                        "status": "MEASURED",
                    },
                    "data_region_identification_coverage": {
                        "ratio": None,
                        "status": "NOT_MEASURABLE_WITHOUT_ANNOTATED_REFERENCE_REGIONS",
                    },
                    "semantic_mapping_completion_rate": {
                        "numerator": len(regions),
                        "denominator": len(regions),
                        "ratio": 1.0,
                        "status": "CONFIRMED_MAPPING_CONFIG",
                    },
                    "scientific_analysis_completion_rate": {
                        "numerator": 0,
                        "denominator": len(regions),
                        "ratio": 0.0 if regions else None,
                        "status": "NOT_STARTED",
                    },
                },
                "regions": summary_regions,
                "warnings": list(dict.fromkeys(warnings)),
                "raw_file_modified": False,
                "output_dir": str(Path(output_dir).expanduser().resolve()),
            }
            result["parse_manifest_sha256"] = hashlib.sha256(
                json.dumps(result, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            ).hexdigest()
            _atomic_json(staging / "dataset_manifest.json", result)

    if _record_registry_state:
        _record_parse_completion(
            project_root, artifact_id, record, source_hash_before, parser_version,
            summary_regions, list(dict.fromkeys(warnings)),
        )
    return result


def analyze_parsed_region(
    parse_dir: str | Path,
    output_dir: str | Path,
    *,
    region_id: str | None = None,
) -> dict[str, Any]:
    parse_root = Path(parse_dir).expanduser().resolve(strict=True)
    manifest = json.loads((parse_root / "dataset_manifest.json").read_text(encoding="utf-8"))
    regions = manifest.get("regions", [])
    if region_id is None:
        if len(regions) != 1:
            raise ValueError("parse directory has multiple regions; specify --region-id")
        selected = regions[0]
    else:
        matches = [item for item in regions if item.get("region_id") == region_id]
        if len(matches) != 1:
            raise ValueError(f"region_id not found in parse manifest: {region_id}")
        selected = matches[0]
    region_dir = parse_root / "regions" / selected["region_id"]
    dataset = json.loads((region_dir / "dataset.json").read_text(encoding="utf-8"))
    mapping = dataset.get("analysis_parameters", {}).get("region_mapping", {})
    by_letter = mapping.get("column_mappings", {})
    values = []
    for letter in mapping.get("y_columns", []):
        item = by_letter.get(letter, {})
        if item.get("data_type") not in {"number", "integer"}:
            raise ValueError(
                f"dependent variable {item.get('normalized_name', letter)} is not explicitly mapped as numeric; "
                "descriptive numerical analysis was not run"
            )
        values.append(item["normalized_name"])
    if not values:
        raise ValueError("region has no numeric dependent-variable columns")
    group_columns = [
        by_letter[letter]["normalized_name"]
        for letter in mapping.get("grouping_columns", [])
    ]
    replicate_letter = mapping.get("replicate_column")
    replicate_column = by_letter[replicate_letter]["normalized_name"] if replicate_letter else None
    replicate_kind = mapping.get("replicate_kind", "unknown")
    units = {
        by_letter[letter]["normalized_name"]: by_letter[letter].get("unit_original")
        for letter in mapping.get("y_columns", [])
        if by_letter[letter].get("unit_original") is not None
    }
    normalized_path = region_dir / "normalized_table.csv"
    source_record_hash = manifest["source_sha256"]
    source_artifact_id = manifest["source_artifact_id"]

    from .statistics import summarize_table

    report = summarize_table(
        normalized_path,
        output_dir,
        value_columns=values,
        group_columns=group_columns,
        replicate_column=replicate_column,
        replicate_kind=replicate_kind,
        source_artifact_id=source_artifact_id,
        delimiter=",",
        units=units,
    )
    normalized_hash = _sha256(normalized_path)
    report["dataset_id"] = dataset["dataset_id"]
    report["upstream_source_sha256"] = source_record_hash
    report["normalized_input_sha256"] = normalized_hash
    report["source_hashes"] = sorted({source_record_hash, normalized_hash})
    report["analysis_parameters"] = {
        "region_id": selected["region_id"],
        "dataset_id": dataset["dataset_id"],
        "value_columns": values,
        "group_columns": group_columns,
        "replicate_column": replicate_column,
        "replicate_kind": replicate_kind,
        "units": units,
    }
    report["limitations"] = [
        "The operation summarizes observation rows; it does not infer experimental independence.",
        "No hypothesis tests, significance claims, smoothing, interpolation or outlier exclusion are performed.",
        "Source sample/condition labels remain the grouping keys; no Sample or Condition entity IDs are created.",
    ]
    _atomic_json(Path(output_dir).expanduser().resolve() / "statistics_summary.json", report)
    report["stage_status"] = "COMPLETED"
    return report


def run_scientific_workflow(
    project_root: str | Path,
    artifact_id: str,
    mapping_config: str | Path,
    output_dir: str | Path,
) -> dict[str, Any]:
    """Run confirmed mapping through Dataset/Observation, QC, statistics and Evidence."""
    target = Path(output_dir)
    with _staging_directory(target) as staging:
        parse_dir = staging / "parse"
        parse_manifest = parse_registered_workbook(
            project_root, artifact_id, mapping_config, parse_dir,
            _record_registry_state=False,
        )
        # The parse directory is still staged here; rewrite the recorded path
        # to the final published location before hashing and persisting its manifest.
        parse_manifest["output_dir"] = str((target.expanduser().resolve() / "parse"))
        parse_manifest.pop("parse_manifest_sha256", None)
        parse_manifest["parse_manifest_sha256"] = hashlib.sha256(
            json.dumps(
                parse_manifest, sort_keys=True, ensure_ascii=False, separators=(",", ":")
            ).encode("utf-8")
        ).hexdigest()
        _atomic_json(parse_dir / "dataset_manifest.json", parse_manifest)
        dataset_paths: list[Path] = []
        statistics_paths: list[Path] = []
        analyzed_region_ids: list[str] = []
        for region in parse_manifest["regions"]:
            rid = region["region_id"]
            dataset_path = parse_dir / region["dataset_json"]
            analysis_dir = staging / "analysis" / rid
            analyze_parsed_region(parse_dir, analysis_dir, region_id=rid)
            dataset_paths.append(dataset_path)
            statistics_paths.append(analysis_dir / "statistics_summary.json")
            analyzed_region_ids.append(rid)
        from .evidence import build_evidence_package

        evidence = build_evidence_package(
            dataset_paths,
            statistics_reports=statistics_paths,
        )
        _atomic_json(staging / "evidence_package.json", evidence)

        # Workflow status must inherit real parse/QC state. A partial region or
        # a missing formula cache must never be reported as a clean COMPLETED.
        region_states: list[dict[str, Any]] = []
        for region in parse_manifest["regions"]:
            rid = region["region_id"]
            qc_path = parse_dir / "regions" / rid / "qc_report.json"
            parse_report_path = parse_dir / "regions" / rid / "parse_report.json"
            qc = json.loads(qc_path.read_text(encoding="utf-8")) if qc_path.is_file() else {}
            parse_report = (
                json.loads(parse_report_path.read_text(encoding="utf-8"))
                if parse_report_path.is_file() else {}
            )
            region_states.append({
                "region_id": rid,
                "parse_status": qc.get("parse_status", parse_report.get("parse_status", "unknown")),
                "parsed_record_count": qc.get("parsed_row_count", region.get("row_count", 0)),
                "skipped_record_count": qc.get("skipped_row_count", 0),
                "unparsed_record_count": sum(
                    int(value) for value in qc.get("invalid_counts_by_column", {}).values()
                ) + int(qc.get("skipped_row_count", 0)),
                "missing_value_count": sum(
                    int(value) for value in qc.get("missing_counts_by_column", {}).values()
                ),
                "formula_cell_count": qc.get("formula_cell_count_in_selected_columns", 0),
                "formula_missing_cached_value_count": qc.get("formula_missing_cached_value_count", 0),
                "qc_warning_count": len(qc.get("warnings", [])),
                "qc_error_count": len(qc.get("errors", [])),
                "warnings": list(qc.get("warnings", [])),
            })
        any_partial = any(item["parse_status"] == "partial" for item in region_states)
        any_failed = any(item["parse_status"] in {"failed", "error"} for item in region_states)
        workflow_status = "FAILED" if any_failed else ("PARTIAL" if any_partial else "COMPLETED")
        analysis_status = "COMPLETED" if workflow_status == "COMPLETED" else "PARTIAL"

        report = {
            "schema_version": SCHEMA_VERSION,
            "status": workflow_status,
            "output_dir": str(target.expanduser().resolve()),
            "source_artifact_id": artifact_id,
            "source_sha256": parse_manifest["source_sha256"],
            "mapping_config_sha256": parse_manifest["mapping_config_sha256"],
            "mapping_confirmation": parse_manifest["mapping_confirmation"],
            "parse_status": parse_manifest.get("status", "PARSED"),
            "region_statuses": region_states,
            "totals": {
                "parsed_record_count": sum(item["parsed_record_count"] for item in region_states),
                "unparsed_record_count": sum(item["unparsed_record_count"] for item in region_states),
                "qc_warning_count": sum(item["qc_warning_count"] for item in region_states),
                "qc_error_count": sum(item["qc_error_count"] for item in region_states),
                "formula_missing_cached_value_count": sum(
                    item["formula_missing_cached_value_count"] for item in region_states
                ),
            },
            "stages": {
                "workbook_reading": {
                    "status": "COMPLETED",
                    "sheets_read": parse_manifest["stages"]["workbook_reading"]["sheets_read"],
                    "sheets_expected": parse_manifest["stages"]["workbook_reading"]["sheets_expected"],
                },
                "table_region_detection": {
                    "status": "RESEARCHER_CONFIRMED_REGION_SET",
                    "candidate_detection_recall": "NOT_MEASURABLE_WITHOUT_ANNOTATED_REFERENCE_REGIONS",
                },
                "scientific_semantic_mapping": {
                    "status": "CONFIRMED",
                    "confirmed_region_count": len(parse_manifest["regions"]),
                },
                "scientific_analysis": {
                    "status": analysis_status,
                    "analyzed_region_count": len(analyzed_region_ids),
                    "region_ids": analyzed_region_ids,
                },
                "quality_control": {
                    "status": "COMPLETED_WITH_WARNINGS" if any(
                        item["qc_warning_count"] for item in region_states
                    ) else "COMPLETED",
                    "report_paths": [
                        f"parse/regions/{item['region_id']}/qc_report.json"
                        for item in parse_manifest["regions"]
                    ],
                },
                "evidence_package": {
                    "status": "COMPLETED",
                    "path": "evidence_package.json",
                    "evidence_package_id": evidence["evidence_package_id"],
                },
            },
            "coverage": {
                "workbook_structure_read_coverage": parse_manifest["coverage"]["workbook_structure_read_coverage"],
                "data_region_identification_coverage": {
                    "ratio": None,
                    "status": "NOT_MEASURABLE_WITHOUT_ANNOTATED_REFERENCE_REGIONS",
                },
                "semantic_mapping_completion_rate": {
                    "numerator": len(parse_manifest["regions"]),
                    "denominator": len(parse_manifest["regions"]),
                    "ratio": 1.0,
                    "status": "COMPLETED",
                },
                "scientific_analysis_completion_rate": {
                    "numerator": len(analyzed_region_ids),
                    "denominator": len(parse_manifest["regions"]),
                    "ratio": (
                        len(analyzed_region_ids) / len(parse_manifest["regions"])
                        if parse_manifest["regions"] else None
                    ),
                    "status": "COMPLETED",
                },
            },
            "artifacts": {
                "parse_manifest": "parse/dataset_manifest.json",
                "mapping_config": "parse/mapping_config.json",
                "dataset_ids": [item["dataset_id"] for item in parse_manifest["regions"]],
                "statistics_reports": [
                    f"analysis/{rid}/statistics_summary.json" for rid in analyzed_region_ids
                ],
                "evidence_package": "evidence_package.json",
            },
            "limitations": [
                "Region-detection recall is not quantified without annotated workbook ground truth.",
                "Unsupported structures are not downgraded to plain-text summaries.",
                "AI suggestions, if present in the mapping file, remain unconfirmed and are never read as operational mappings.",
                "Formula expressions are never executed; cached formula values remain explicitly unverified.",
            ],
        }
        _atomic_json(staging / "workflow_report.json", report)
    _, source_record = _resolve_source(project_root, artifact_id)
    _record_parse_completion(
        project_root, artifact_id, source_record,
        parse_manifest["source_sha256"], parse_manifest["reader_version"],
        parse_manifest["regions"], parse_manifest["warnings"],
    )
    report["output_dir"] = str(target.expanduser().resolve())
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    inspect = sub.add_parser("inspect", help="inspect workbook structure and emit an unconfirmed mapping template")
    inspect.add_argument("--input", required=True, type=Path)
    inspect.add_argument("--output-dir", required=True, type=Path)

    parse = sub.add_parser("parse", help="parse a registered workbook using an explicitly confirmed mapping")
    parse.add_argument("--project-root", required=True, type=Path)
    parse.add_argument("--artifact-id", required=True)
    parse.add_argument("--mapping", required=True, type=Path)
    parse.add_argument("--output-dir", required=True, type=Path)

    analyze = sub.add_parser("analyze", help="run existing replicate-aware descriptive statistics on a parsed region")
    analyze.add_argument("--parse-dir", required=True, type=Path)
    analyze.add_argument("--output-dir", required=True, type=Path)
    analyze.add_argument("--region-id")

    workflow = sub.add_parser(
        "workflow",
        help="run user-confirmed mapping through Dataset, Observation, QC, statistics and Evidence Package",
    )
    workflow.add_argument("--project-root", required=True, type=Path)
    workflow.add_argument("--artifact-id", required=True)
    workflow.add_argument("--mapping", required=True, type=Path)
    workflow.add_argument("--output-dir", required=True, type=Path)

    args = parser.parse_args()
    try:
        if args.command == "inspect":
            result = inspect_to_directory(args.input, args.output_dir)
        elif args.command == "parse":
            result = parse_registered_workbook(
                args.project_root, args.artifact_id, args.mapping, args.output_dir
            )
        elif args.command == "analyze":
            result = analyze_parsed_region(
                args.parse_dir, args.output_dir, region_id=args.region_id
            )
        else:
            result = run_scientific_workflow(
                args.project_root, args.artifact_id, args.mapping, args.output_dir
            )
        if args.command == "analyze":
            display = {
                "analysis_run_id": result["analysis_run_id"],
                "operation_id": result["operation_id"],
                "dataset_id": result["dataset_id"],
                "input_row_count": result["input_row_count"],
                "group_count": result["group_count"],
                "status": result["status"],
                "output_dir": str(args.output_dir.expanduser().resolve()),
            }
        else:
            display = result
        print(json.dumps(display, ensure_ascii=False, indent=2))
        return 0
    except ExcelStageStatusError as exc:
        print(json.dumps(exc.as_dict(), ensure_ascii=False, indent=2))
        return 2
    except Exception as exc:
        parser.error(str(exc))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
