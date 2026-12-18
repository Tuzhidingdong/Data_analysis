from __future__ import annotations

import os
from pathlib import Path

import pytest

from data_analysis.legacy_xls import (
    convert_xls_to_xlsx,
    coerce_cell_value,
    read_xls_info,
)

xlrd = pytest.importorskip("xlrd")

OLE2_HEADER = bytes.fromhex("d0cf11e0a1b11ae1")


class FakeCell:
    def __init__(self, ctype, value):
        self.ctype = ctype
        self.value = value


def test_non_ole_file_is_refused(tmp_path):
    source = tmp_path / "plain.xls"
    source.write_bytes(b"not an OLE2 document")
    with pytest.raises(ValueError, match="OLE2"):
        read_xls_info(source)


def test_destination_must_stay_outside_source_directory(tmp_path):
    source = tmp_path / "fake.xls"
    source.write_bytes(OLE2_HEADER + b"junk")
    with pytest.raises(ValueError, match="outside the source directory"):
        convert_xls_to_xlsx(source, tmp_path / "converted.xlsx")


def test_destination_must_be_xlsx(tmp_path):
    source = tmp_path / "fake.xls"
    source.write_bytes(OLE2_HEADER + b"junk")
    with pytest.raises(ValueError, match="xlsx"):
        convert_xls_to_xlsx(source, tmp_path / "sub" / "converted.csv")


def test_coerce_cell_value_types():
    assert coerce_cell_value(xlrd, FakeCell(xlrd.XL_CELL_EMPTY, ""), 0) is None
    assert coerce_cell_value(xlrd, FakeCell(xlrd.XL_CELL_TEXT, "abc"), 0) == "abc"
    assert coerce_cell_value(xlrd, FakeCell(xlrd.XL_CELL_NUMBER, 3.0), 0) == 3
    assert coerce_cell_value(xlrd, FakeCell(xlrd.XL_CELL_NUMBER, 3.5), 0) == 3.5
    assert coerce_cell_value(xlrd, FakeCell(xlrd.XL_CELL_BOOLEAN, 1), 0) is True
    assert coerce_cell_value(xlrd, FakeCell(xlrd.XL_CELL_DATE, 45000.0), 0).year >= 2023


@pytest.mark.skipif(
    not os.environ.get("DATA_ANALYSIS_XLS_FILE"),
    reason="set DATA_ANALYSIS_XLS_FILE to a real .xls file for local integration validation",
)
def test_real_xls_info_and_conversion(tmp_path):
    source = Path(os.environ["DATA_ANALYSIS_XLS_FILE"])
    info = read_xls_info(source)
    assert info["read_only"] is True
    assert info["sheet_count"] >= 1
    destination = tmp_path / "converted.xlsx"
    result = convert_xls_to_xlsx(source, destination)
    assert destination.is_file()
    assert result["source_read_only"] is True
    assert result["lossy_conversion"] is True
