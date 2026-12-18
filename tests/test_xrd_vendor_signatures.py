from __future__ import annotations

import pytest

from data_analysis.xrd import classify_vendor_xrd_signature, parse_xrd_file


def test_bruker_raw_signature_is_supported(tmp_path):
    path = tmp_path / "sample.raw"
    path.write_bytes(b"RAW1.01" + b"\x00" * 64)
    result = classify_vendor_xrd_signature(path)
    assert result["format_id"] == "bruker_xrd_raw"
    assert result["supported"] is True


def test_rigaku_raw_signature_is_identified_but_unsupported(tmp_path):
    path = tmp_path / "sample.raw"
    path.write_bytes(b"FI\x00\x00" + b"\x00" * 64)
    result = classify_vendor_xrd_signature(path)
    assert result["format_id"] == "rigaku_xrd_raw"
    assert result["vendor"] == "Rigaku"
    assert result["supported"] is False


def test_unknown_raw_header_is_not_guessed(tmp_path):
    path = tmp_path / "sample.raw"
    path.write_bytes(b"not a known vendor signature")
    assert classify_vendor_xrd_signature(path) is None


def test_parse_refuses_unsupported_vendor_binary(tmp_path):
    path = tmp_path / "sample.raw"
    path.write_bytes(b"FI\x00\x00" + b"\x00" * 64)
    with pytest.raises(ValueError, match="UNSUPPORTED_FORMAT"):
        parse_xrd_file(path, tmp_path / "derived")
