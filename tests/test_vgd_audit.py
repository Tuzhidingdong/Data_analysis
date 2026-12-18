from __future__ import annotations

import os
import struct

import pytest

from data_analysis.vgd_audit import (
    AXES_PROPERTY,
    CHARGE_SHIFT_PROPERTY,
    VGDAuditError,
    parse_audit_entry,
    read_vgd_audit,
)


def _audit_entry(name: str, value_bytes: bytes) -> bytes:
    name_bytes = name.encode("utf-16-le") + b"\x00\x00"
    return (
        bytes.fromhex("705f6496c15ed2118f04006097c8241c")
        + struct.pack("<I", len(name_bytes))
        + name_bytes
        + CHARGE_SHIFT_PROPERTY
        + value_bytes
        + b"\x00" * 4
        + AXES_PROPERTY
        + b"\x00" * 16
    )


def test_parse_manual_charge_shift():
    entry = parse_audit_entry(_audit_entry("Manual Charge Shift", struct.pack("<d", -0.9)))
    assert entry["entry_name"] == "Manual Charge Shift"
    assert entry["charge_shift_property_present"] is True
    assert entry["axes_property_present"] is True
    assert entry["charge_shift_eV"] == pytest.approx(-0.9)
    assert entry["parse_status"] == "parsed"


def test_implausible_value_is_not_accepted_as_a_shift():
    entry = parse_audit_entry(_audit_entry("Manual Charge Shift", struct.pack("<d", 5000.0)))
    assert entry["charge_shift_eV"] is None
    assert entry["parse_status"] == "implausible_value"
    assert entry["charge_shift_raw_hex"]


def test_missing_property_is_reported_not_guessed():
    payload = bytes(16) + struct.pack("<I", 4) + "ab".encode("utf-16-le")
    entry = parse_audit_entry(payload)
    assert entry["charge_shift_property_present"] is False
    assert entry["charge_shift_eV"] is None
    assert entry["parse_status"] == "no_charge_shift_property"


def test_truncated_header_stops_explicitly():
    with pytest.raises(VGDAuditError):
        parse_audit_entry(b"\x00" * 8)


def test_non_ole_file_stops_explicitly(tmp_path):
    source = tmp_path / "not-a-vgd.vgd"
    source.write_bytes(b"plain text, not an OLE2 document")
    with pytest.raises(VGDAuditError, match="OLE2"):
        read_vgd_audit(source)


@pytest.mark.skipif(
    not os.environ.get("DATA_ANALYSIS_VGD_FILE"),
    reason="set DATA_ANALYSIS_VGD_FILE to a real .VGD file for local integration validation",
)
def test_real_vgd_file_is_read_only_and_reports_status():
    result = read_vgd_audit(os.environ["DATA_ANALYSIS_VGD_FILE"])
    assert result["read_only"] is True
    assert result["sha256_before"] == result["sha256_after"]
    assert result["status"] in {
        "parsed", "parsed_multiple_shifts", "no_charge_shift", "no_audit_entries",
    }
