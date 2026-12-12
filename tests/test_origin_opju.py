from __future__ import annotations

import json
import math
import struct
from pathlib import Path

import pytest

from data_analysis.origin_opju import _FPC_WIDTHS, _label_fields, _opju_labels, opju_to_excel, probe_opju, read_opju


def _varint(value: int) -> bytes:
    out = bytearray()
    while value >= 128:
        out.append((value & 127) | 128)
        value >>= 7
    out.append(value)
    return bytes(out)


def _zz(value: int) -> int:
    return (value << 1) ^ (value >> 63)


def _fpc_encode(values: list[float]) -> bytes:
    mask = (1 << 64) - 1
    fcm, dfcm = [0] * 4096, [0] * 4096
    fh = dh = last = 0
    codes, payloads = [], []
    for number in values:
        value = struct.unpack("<Q", struct.pack("<d", number))[0]
        predictions = (fcm[fh], (dfcm[dh] + last) & mask)
        choices = []
        for selector, predicted in enumerate(predictions):
            residual = value ^ predicted
            width = next(width for width in _FPC_WIDTHS if width == 8 or residual < (1 << (8 * width)))
            choices.append((width, selector, residual))
        width, selector, residual = min(choices, key=lambda item: item[0])
        codes.append(_FPC_WIDTHS.index(width) | (8 if selector else 0))
        payloads.append(residual.to_bytes(8, "little")[:width])
        stride = (value - last) & mask
        fcm[fh], dfcm[dh] = value, stride
        fh = ((fh << 6) ^ (value >> 48)) & 4095
        dh = ((dh << 2) ^ (stride >> 40)) & 4095
        last = value
    if len(codes) % 2:
        codes.append(0)
        payloads.append(b"")
    out = bytearray()
    for index in range(0, len(codes), 2):
        out.append(codes[index] | (codes[index + 1] << 4))
        out.extend(payloads[index])
        out.extend(payloads[index + 1])
    return bytes(out)


def _rle_encode(raw: bytes) -> bytes:
    out, pos = bytearray(), 0
    while pos < len(raw):
        run = 1
        while pos + run < len(raw) and raw[pos + run] == raw[pos] and run < 66:
            run += 1
        if raw[pos] == 0 and run >= 3:
            out.append(128 | (run - 3))
            pos += run
        elif run >= 3:
            out.extend((192 | (run - 3), raw[pos]))
            pos += run
        else:
            start = pos
            pos += run
            while pos < len(raw) and pos - start < 120:
                count = 1
                while pos + count < len(raw) and raw[pos + count] == raw[pos] and count < 3:
                    count += 1
                if count >= 3:
                    break
                pos += count
            out.append(pos - start)
            out.extend(raw[start:pos])
    return bytes(out)


def _synthetic_opju(values: list[float], name: str = "Book1_A", marker: bytes = b"\x0c", metadata: bool = False, length_block: bool = False) -> bytes:
    header = bytearray(147)
    struct.pack_into("<III", header, 0x19, len(values), 0, len(values))
    header[0x3D] = 8
    encoded = name.encode()
    header[0x58:0x58 + len(encoded)] = encoded
    compressed = _rle_encode(bytes(header))
    lead = b"\x80" + _varint(len(compressed)) + compressed
    body = _varint(_zz(-len(values))) + marker + _fpc_encode(values)
    record = b"\x0a\x05" + _varint(len(values)) + body
    if length_block:
        record = b"\x18\x18" + bytes(7) + (len(record) - 1).to_bytes(8, "little") + bytes(8) + record
    project = b"CPYUA 4.4000 1\n" + lead + record
    if metadata:
        label = "Concentration\r\nmg/L\r\nmeasured column".encode()
        label_record = bytes([len(label) + 2, len(label) + 1]) + label + b"\x00"
        project += b"\x80\x01\x00\x00Book1" + b"\x10\x80\x03\x01\x00\x09" + label_record
    return project





def _opju_label_record(value: str) -> bytes:
    encoded = value.encode("utf-8")
    return bytes((len(encoded) + 2, len(encoded) + 1)) + encoded + b"\x00"


def _opju_label_marker() -> bytes:
    return b"\x10\x80\x03\x01\x00\x09"


def _opju_sheet_marker(name: str) -> bytes:
    return name.encode("ascii") + b"\x0a\x00\x10\x01\x09_SEPD"


def _spec(value: float) -> bytes:
    raw = struct.pack("<d", value)
    width = 8
    while width > 1 and raw[8 - width] == 0:
        width -= 1
    return bytes([8 + 9 * width]) + raw[8 - width:]


def _lz4_literals(raw: bytes) -> bytes:
    length = len(raw)
    if length < 15:
        return bytes([length << 4]) + raw
    out = bytearray([0xF0])
    remaining = length - 15
    while remaining >= 255:
        out.append(255)
        remaining -= 255
    out.append(remaining)
    return bytes(out) + raw


def _string_heap(strings: list[str]) -> tuple[bytes, dict[str, int]]:
    body, refs = bytearray(), {}
    for value in strings:
        refs[value] = len(body) + 1
        body.extend(value.encode("utf-8") + b"\x00")
    raw = (
        b"\x77\x11\x11\x11" + b"\x02\x00\x01\x00"
        + (4).to_bytes(4, "little") + (1).to_bytes(4, "little")
        + len(body).to_bytes(4, "little") + len(strings).to_bytes(4, "little")
        + bytes(body) + bytes(4)
    )
    compressed = _lz4_literals(raw)
    entry = (
        b"\x01#_MSER_STRINGS_PSET\x05\x01" + _varint(4 + len(compressed))
        + b"\x00" + len(raw).to_bytes(4, "little") + compressed + b"\x00"
    )
    return _varint(len(entry)) + entry, refs


def _synthetic_text_numeric_opju() -> bytes:
    header = bytearray(147)
    header[0x17] = 0x01
    struct.pack_into("<III", header, 0x19, 4, 0, 4)
    header[0x3D] = 10
    name = b"Book1_C"
    header[0x58:0x58 + len(name)] = name
    compressed = _rle_encode(bytes(header))
    lead = b"\x80" + _varint(len(compressed)) + compressed
    heap, refs = _string_heap(["alpha", "beta"])
    cells = (
        b"\x00\x00" + _spec(1.5)
        + b"\x01\x00" + _varint(refs["alpha"])
        + b"\x01\x00" + _varint(refs["beta"])
        + b"\x00\x00\x65"
        + b"\xce\xfa"
    )
    record = b"\x00\x04" + _varint(4) + cells + heap
    return b"CPYUA 4.4000 1\n" + lead + record


def test_probe_and_fpc_read_is_bit_exact_with_missing_cleaned(tmp_path: Path) -> None:
    pytest.importorskip("pandas")
    path = tmp_path / "fixture.opju"
    expected = [0.125, 1.25, 2.5, -1.23456789e-300, 10.0]
    path.write_bytes(_synthetic_opju(expected))
    probe = probe_opju(path)
    assert probe["valid"] and probe["format"] == "opju"
    assert probe["magic"] == "CPYUA"
    assert "Book1_A" in probe["dataset_candidates"]
    result = read_opju(path)
    assert len(result["sheets"]) == 1
    actual = result["sheets"][0]["dataframe"]["A"].tolist()
    assert actual[:3] == expected[:3]
    assert math.isnan(actual[3])
    assert actual[4] == expected[4]
    assert result["skipped_datasets"] == []



def test_probe_worksheet_estimate_counts_unique_book_sheet_pairs(tmp_path: Path) -> None:
    path = tmp_path / "worksheet_count.opju"
    columns = [
        _synthetic_opju([1.0], name="Book1_A"),
        _synthetic_opju([2.0], name="Book1_B"),
        _synthetic_opju([3.0], name="Book1_C"),
    ]
    path.write_bytes(columns[0] + b"".join(item.split(b"\n", 1)[1] for item in columns[1:]))
    probe = probe_opju(path)
    assert probe["valid"] is True
    assert probe["worksheets_estimate"] == 1

    second_sheet = _synthetic_opju([4.0], name="Book1_A@2")
    with_second_sheet = path.read_bytes() + second_sheet.split(b"\n", 1)[1]
    path.write_bytes(with_second_sheet)
    assert probe_opju(path)["worksheets_estimate"] == 2


def test_opju_labels_skip_leading_preamble_and_reject_labtalk_records() -> None:
    groups = {
        ("Book1", 1): [
            {"name": "Book1_A"},
            {"name": "Book1_B"},
            {"name": "Book1_C"},
            {"name": "Book1_D"},
            {"name": "Book1_E"},
        ],
    }
    script_after_header = "%A=userplot.text$; plot -x\r\nLabTalk command;"
    script_only_percent = "%A=userplot.text$; control statement\r\nLabTalk command;"
    script_only_dollar = "$internal escape directive\r\nnot a column label"
    script_only_backslash = r"\internal escape directive\r\nnot a column label"
    data = (
        b"\x80\x01\x00\x00"
        + _opju_sheet_marker("Book1")
        + _opju_label_marker() + _opju_label_record("Binding Energy(eV)")
        + _opju_label_record(script_after_header)
        + _opju_label_marker() + _opju_label_record("电压(V)")
        + _opju_label_marker() + _opju_label_record(script_only_percent)
        + _opju_label_marker() + _opju_label_record(script_only_dollar)
        + _opju_label_marker() + _opju_label_record(script_only_backslash)
    )
    labels, warnings = _opju_labels(data, groups)

    assert warnings == []
    assert labels["Book1_A"] == {
        "long_name": "Binding Energy(eV)", "units": "", "comments": "",
    }
    assert labels["Book1_B"] == {
        "long_name": "电压(V)", "units": "", "comments": "",
    }
    assert "Book1_C" not in labels
    assert "Book1_D" not in labels
    assert "Book1_E" not in labels
    assert _label_fields("电压(V)".encode("utf-8")) == {
        "long_name": "电压(V)", "units": "", "comments": "",
    }


def test_opju_labels_are_bounded_by_the_next_book_window(tmp_path: Path) -> None:
    pytest.importorskip("pandas")
    columns = [
        _synthetic_opju([1.0, 2.0], name="BookA_A"),
        _synthetic_opju([10.0, 20.0], name="BookA_B"),
        _synthetic_opju([3.0, 4.0], name="BookB_A"),
        _synthetic_opju([30.0, 40.0], name="BookB_B"),
        _synthetic_opju([300.0, 400.0], name="BookB_C"),
    ]
    project = columns[0] + b"".join(item.split(b"\\n", 1)[1] for item in columns[1:])

    # Metadata windows are deliberately ordered BookA then BookB. Under the
    # old per-Book bound, BookA also sees BookB's three label markers (2 + 3).
    metadata = bytearray()
    for book, names in (
        ("BookA", ("Elapsed time (s)", "BookA current (mA)")),
        ("BookB", ("Potential (V)", "BookB current (mA)", "Temperature (C)")),
    ):
        metadata.extend(b"\\x80\\x01\\x00\\x00" + book.encode("ascii"))
        metadata.extend(_opju_sheet_marker(book))
        for name in names:
            metadata.extend(_opju_label_marker())
            metadata.extend(_opju_label_record(name))

    path = tmp_path / "multi_book.opju"
    path.write_bytes(project + bytes(metadata))
    result = read_opju(path)

    sheets = {sheet["book_name"]: sheet for sheet in result["sheets"]}
    assert set(sheets) == {"BookA", "BookB"}
    assert [item["long_name"] for item in sheets["BookA"]["columns_meta"]] == [
        "Elapsed time (s)", "BookA current (mA)",
    ]
    assert [item["long_name"] for item in sheets["BookB"]["columns_meta"]] == [
        "Potential (V)", "BookB current (mA)", "Temperature (C)",
    ]
    assert not any("label/data counts differ" in warning for warning in result["warnings"])

def test_xlsx_export_round_trips_and_reserves_metadata_sheet(tmp_path: Path) -> None:
    pytest.importorskip("pandas")
    openpyxl = pytest.importorskip("openpyxl")
    path = tmp_path / "measurements.opju"
    path.write_bytes(_synthetic_opju([1.0, 2.0]))
    output = tmp_path / "converted.xlsx"
    report = opju_to_excel(path, output)
    workbook = openpyxl.load_workbook(output, read_only=True, data_only=True)
    assert "_origin_metadata" in workbook.sheetnames
    data_sheet = workbook[report["sheets_written"][0]["excel_sheet"]]
    assert data_sheet.cell(1, 1).value == "A"
    assert data_sheet.cell(2, 1).value == 1.0
    assert report["output_path"] == str(output)
    workbook.close()


def test_fail_closed_on_unknown_or_truncated_segment(tmp_path: Path) -> None:
    pytest.importorskip("pandas")
    damaged = _synthetic_opju([1.0, 2.0], marker=b"\x7f")
    path = tmp_path / "damaged.opju"
    path.write_bytes(damaged)
    result = read_opju(path)
    assert result["sheets"] == []
    assert result["skipped_datasets"]
    assert "unknown" in result["skipped_datasets"][0]["reason"].lower() or "negative" in result["skipped_datasets"][0]["reason"].lower()




def _synthetic_text_opju(values: list[str], name: str = "Book1_B") -> bytes:
    header = bytearray(147)
    struct.pack_into("<III", header, 0x19, len(values), 0, len(values))
    header[0x3D] = 32
    encoded = name.encode()
    header[0x58:0x58 + len(encoded)] = encoded
    compressed = _rle_encode(bytes(header))
    lead = b"\x80" + _varint(len(compressed)) + compressed
    body = b"".join(_varint(len(value.encode())) + value.encode() for value in values)
    return b"CPYUA 4.4000 1\n" + lead + b"\x0a\x05" + _varint(len(values)) + body


def _cpya_block(payload: bytes) -> bytes:
    return len(payload).to_bytes(4, "little") + b"\x0a" + payload + b"\x0a"


def _synthetic_cpya_text(values: list[str]) -> bytes:
    header = bytearray(147)
    header[0x16] = 0x20
    struct.pack_into("<III", header, 0x19, len(values), 0, len(values))
    header[0x3D] = 16
    name = b"Book1_B"
    header[0x58:0x58 + len(name)] = name
    data = b"".join(value.encode()[:15] + b"\x00" * (16 - len(value.encode()[:15])) for value in values)
    return b"CPYA 4.4000 1\n" + _cpya_block(bytes(header)) + _cpya_block(data)


def test_opju_fixed_width_text_column_and_column_labels(tmp_path: Path) -> None:
    pytest.importorskip("pandas")
    path = tmp_path / "text.opju"
    path.write_bytes(_synthetic_text_opju(["alpha", "βeta"]))
    result = read_opju(path)
    frame = result["sheets"][0]["dataframe"]
    assert frame["B"].tolist() == ["alpha", "βeta"]

    labelled = tmp_path / "labelled.opju"
    labelled.write_bytes(_synthetic_opju([1.0, 2.0], metadata=True))
    meta = read_opju(labelled)["sheets"][0]["columns_meta"][0]
    assert meta["long_name"] == "Concentration"
    assert meta["units"] == "mg/L"
    assert meta["comments"] == "measured column"


def test_opj_typed_text_columns_are_read(tmp_path: Path) -> None:
    pytest.importorskip("pandas")
    path = tmp_path / "legacy_text.opj"
    path.write_bytes(_synthetic_cpya_text(["first", "second"]))
    result = read_opju(path)
    assert result["format"] == "opj"
    assert result["sheets"][0]["dataframe"]["B"].tolist() == ["first", "second"]


def test_zip_wrapped_opju_is_probed_and_read(tmp_path: Path) -> None:
    import zipfile

    pytest.importorskip("pandas")
    member = _synthetic_opju([3.0, 6.0])
    path = tmp_path / "wrapped.opju"
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("Contents.opju", member)
    assert probe_opju(path)["valid"]
    result = read_opju(path)
    assert result["zip_member"] == "Contents.opju"
    assert result["sheets"][0]["dataframe"]["A"].tolist() == [3.0, 6.0]


def test_sheet_names_are_sanitized_and_deduplicated(tmp_path: Path) -> None:
    pytest.importorskip("pandas")
    openpyxl = pytest.importorskip("openpyxl")
    first = _synthetic_opju([1.0], name="a/b_A")
    second = _synthetic_opju([2.0], name="a:b_A")
    path = tmp_path / "duplicate_sheets.opju"
    path.write_bytes(first + second.split(b"\n", 1)[1])
    output = tmp_path / "dedup.xlsx"
    report = opju_to_excel(path, output)
    names = [item["excel_sheet"] for item in report["sheets_written"]]
    assert names == ["a_b", "a_b_1"]
    workbook = openpyxl.load_workbook(output, read_only=True)
    assert "a_b" in workbook.sheetnames and "a_b_1" in workbook.sheetnames
    workbook.close()


def test_probe_rejects_truncated_or_non_origin_file(tmp_path: Path) -> None:
    path = tmp_path / "not_origin.opju"
    path.write_bytes(b"CPYUA no newline")
    result = probe_opju(path)
    assert result["valid"] is False
    assert result["warnings"]




def test_text_numeric_mixed_cells_resolve_lz4_string_heap(tmp_path: Path) -> None:
    pytest.importorskip("pandas")
    path = tmp_path / "mixed.opju"
    path.write_bytes(_synthetic_text_numeric_opju())
    result = read_opju(path)
    values = result["sheets"][0]["dataframe"]["C"].tolist()
    assert values[:3] == [1.5, "alpha", "beta"]
    assert math.isnan(values[3])


def test_worksheet_columns_with_unequal_lengths_are_padded(tmp_path: Path) -> None:
    pytest.importorskip("pandas")
    first = _synthetic_opju([1.0, 2.0, 3.0], name="Book1_A")
    second = _synthetic_opju([10.0], name="Book1_B")
    # Dataset records are concatenated after the shared CPYUA header line.
    path = tmp_path / "ragged.opju"
    path.write_bytes(first + second.split(b"\n", 1)[1])
    frame = read_opju(path)["sheets"][0]["dataframe"]
    assert frame["A"].tolist() == [1.0, 2.0, 3.0]
    assert frame["B"].iloc[0] == 10.0
    assert math.isnan(frame["B"].iloc[1])




def test_nonzero_ignored_header_fields_and_repeated_float32(tmp_path: Path) -> None:
    pytest.importorskip("pandas")
    path = tmp_path / "float32.opju"
    header = bytearray(((index * 37 + 11) % 251 + 1) for index in range(147))
    header[0x17] = 0
    struct.pack_into("<III", header, 0x19, 2, 0, 2)
    header[0x3D] = 4
    name = b"Book1_F"
    header[0x58:0x58 + len(name)] = name
    header[0x58 + len(name)] = 0
    compressed = _rle_encode(bytes(header))
    lead = b"\x80" + _varint(len(compressed)) + compressed
    body = _varint(_zz(2)) + struct.pack("<f", 2.5)
    path.write_bytes(b"CPYUA 4.4000 1\n" + lead + b"\x0a\x05" + _varint(2) + body)
    result = read_opju(path)
    assert result["sheets"][0]["dataframe"]["F"].tolist() == [2.5, 2.5]




def test_length_framed_opju_record_decodes_without_partial_fills(tmp_path: Path) -> None:
    pytest.importorskip("pandas")
    path = tmp_path / "length_framed.opju"
    path.write_bytes(_synthetic_opju([0.25, 0.5, 1.0], length_block=True))
    result = read_opju(path)
    assert result["sheets"][0]["dataframe"]["A"].tolist() == [0.25, 0.5, 1.0]
    assert result["skipped_datasets"] == []


def test_registry_inventory_and_pipeline_registration(tmp_path: Path) -> None:
    from data_analysis.inventory import detect_format
    from data_analysis import pipeline_api

    root = Path(__file__).resolve().parents[1]
    formats = json.loads((root / "registries" / "formats.json").read_text(encoding="utf-8"))
    readers = json.loads((root / "registries" / "readers.json").read_text(encoding="utf-8"))
    operations = json.loads((root / "registries" / "operations.json").read_text(encoding="utf-8"))
    assert any(item["format_id"] == "origin_opju" for item in formats["formats"])
    origin_formats = {item["format_id"]: item for item in formats["formats"] if item["format_id"] in {"origin_opju", "origin_opj"}}
    assert set(origin_formats) == {"origin_opju", "origin_opj"}
    assert origin_formats["origin_opju"]["validation"] == (
        "synthetic-fixtures-executed; real-CPYUA-engineering-sample-validated"
    )
    assert origin_formats["origin_opj"]["validation"] == (
        "synthetic-fixtures-executed; real-vendor-sample-validation-pending"
    )
    origin_reader = next(item for item in readers["readers"] if item["reader_id"] == "origin_opju")
    assert "real-CPYUA-engineering-sample-validated" in origin_reader["validation"]
    assert "real-CPYA-vendor-sample-validation-pending" in origin_reader["validation"]
    assert all(item["reader_candidates"] == ["origin_opju"] for item in origin_formats.values())
    assert all(item["family"] == "origin_project" for item in origin_formats.values())
    assert all(item["adapter_status"] == "implemented_bounded_worksheet_reading" for item in origin_formats.values())
    assert any(item["reader_id"] == "origin_opju" for item in readers["readers"])
    assert any(item["operation_id"] == "origin.opju_to_excel" for item in operations["operations"])
    assert callable(pipeline_api.opju_to_excel)
    source = tmp_path / "inventory.opju"
    source.write_bytes(_synthetic_opju([1.0]))
    detected = detect_format(source, registry=formats)
    assert detected["format_id"] == "origin_opju"
    assert detected["method"] == "origin_project_probe"

    legacy_source = tmp_path / "inventory.opj"
    legacy_source.write_bytes(_synthetic_cpya_text(["a"]))
    legacy_detected = detect_format(legacy_source, registry=formats)
    assert legacy_detected["format_id"] == "origin_opj"
    assert legacy_detected["method"] == "origin_project_probe"