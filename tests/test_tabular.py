from __future__ import annotations

import csv
import json
from pathlib import Path

from data_analysis.tabular import parse_delimited_table

def test_parse_csv_with_header_and_numeric_summary(tmp_path: Path):
    source = tmp_path / "data.csv"
    source.write_text("potential_V,current_mA\n1.0,0.2\n2.0,0.4\n", encoding="utf-8")
    result = parse_delimited_table(source, tmp_path / "derived", source_artifact_id="ART-ABC")
    assert result["row_count"] == 2
    assert result["source_artifact_ids"] == ["ART-ABC"]
    assert result["has_header"] is True
    assert result["columns"][0]["numeric_candidate"] is True
    assert result["columns"][1]["maximum"] == 0.4
    assert source.read_text(encoding="utf-8").startswith("potential_V")

def test_parse_semicolon_decimal_comma_and_preamble(tmp_path: Path):
    source = tmp_path / "table.txt"
    source.write_text("# instrument note\nVoltage;Current\n1,2;0,5\n2,4;0,8\n", encoding="utf-8")
    result = parse_delimited_table(source, tmp_path / "out", decimal_comma=True)
    assert result["delimiter"] == ";"
    assert result["decimal_comma_candidate"] is True
    assert result["decimal_comma_applied"] is True
    assert result["columns"][0]["maximum"] == 2.4
    assert (tmp_path / "out" / "preamble.txt").exists()

def test_parse_without_header_generates_column_names(tmp_path: Path):
    source = tmp_path / "matrix.tsv"
    source.write_text("1\t2\n3\t4\n", encoding="utf-8")
    result = parse_delimited_table(source, tmp_path / "out")
    assert result["has_header"] is False
    with (tmp_path / "out" / "table.csv").open(encoding="utf-8", newline="") as stream:
        rows = list(csv.reader(stream))
    assert rows[0] == ["column_1", "column_2"]
    assert result["row_count"] == 2

def test_refuse_nonempty_output_directory(tmp_path: Path):
    source = tmp_path / "data.csv"
    source.write_text("x,y\n1,2\n", encoding="utf-8")
    output = tmp_path / "out"
    output.mkdir()
    (output / "keep.txt").write_text("keep", encoding="utf-8")
    try:
        parse_delimited_table(source, output)
    except FileExistsError:
        pass
    else:
        raise AssertionError("expected FileExistsError")

def test_decimal_comma_is_not_silently_applied(tmp_path: Path):
    source = tmp_path / "table.txt"
    source.write_text("Voltage;Current\\n1,2;0,5\\n2,4;0,8\\n", encoding="utf-8")
    result = parse_delimited_table(source, tmp_path / "out")
    assert result["decimal_comma_candidate"] is True
    assert result["decimal_comma_applied"] is False
    assert result["columns"][0]["maximum"] is None

def test_irregular_rows_keep_one_header_and_preserve_overflow(tmp_path: Path):
    source = tmp_path / "irregular.csv"
    source.write_text("x,y\n1,2\n3,4,5\n6\n", encoding="utf-8")
    result = parse_delimited_table(source, tmp_path / "out")
    assert result["row_count"] == 3
    assert result["irregular_row_count"] == 2
    with (tmp_path / "out" / "table.csv").open(encoding="utf-8", newline="") as stream:
        rows = list(csv.reader(stream))
    assert rows[0] == ["x", "y", "extra_column_1"]
    assert len(rows) == 4
    assert rows[2] == ["3", "4", "5"]
    assert rows[3] == ["6", "", ""]

def test_parser_refuses_output_inside_original_received(tmp_path: Path):
    source = tmp_path / "source.csv"
    source.write_text("x,y\\n1,2\\n", encoding="utf-8")
    output = tmp_path / "original_received" / "derived"
    try:
        parse_delimited_table(source, output)
    except ValueError:
        pass
    else:
        raise AssertionError("expected refusal to write derived data under original_received")
