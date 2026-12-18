"""Narrow, read-only metadata reader for Thermo VG ``.VGD`` XPS files.

A ``.VGD`` file is an OLE2 compound document. Its ``AuditTrail`` streams can
contain a "Manual Charge Shift" entry with the ``CChargeShiftAuditProps`` and
``CAuditDataAxes`` property blocks. This module extracts only that metadata; it
does not decode the ``VGData`` spectral stream.

The property layout below is inferred from reference files. It is deliberately
conservative: a value is reported only when the bytes after the property name
decode to a finite double in a plausible charge-shift range. Callers must keep
the raw bytes and treat the result as metadata, not as a validated calibration.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import struct
from pathlib import Path
from typing import Any

OLE2_MAGIC = bytes.fromhex("d0cf11e0a1b11ae1")
CHARGE_SHIFT_PROPERTY = b"CChargeShiftAuditProps"
AXES_PROPERTY = b"CAuditDataAxes"
MAX_PLAUSIBLE_SHIFT_EV = 10.0


class VGDAuditError(RuntimeError):
    """Raised when a .VGD audit entry cannot be read safely."""


def _require_olefile():
    try:
        import olefile
    except ImportError as exc:  # pragma: no cover - depends on optional install
        raise VGDAuditError(
            "olefile is required to read .VGD metadata; install the optional 'xps-vgd' extra"
        ) from exc
    return olefile


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_audit_entry(data: bytes) -> dict[str, Any]:
    """Parse one ``AuditTrail/*`` stream payload without guessing unknown fields."""
    if len(data) < 20:
        raise VGDAuditError("audit entry is shorter than its header")
    guid = data[:16].hex()
    name_length = struct.unpack_from("<I", data, 16)[0]
    if name_length % 2 or name_length > len(data) - 20:
        raise VGDAuditError("audit entry name length is invalid")
    entry_name = data[20:20 + name_length].decode("utf-16-le", errors="replace").rstrip("\x00")

    result: dict[str, Any] = {
        "guid": guid,
        "entry_name": entry_name,
        "charge_shift_property_present": False,
        "axes_property_present": AXES_PROPERTY in data,
        "charge_shift_eV": None,
        "charge_shift_raw_hex": None,
        "parse_status": "no_charge_shift_property",
    }
    position = data.find(CHARGE_SHIFT_PROPERTY, 20 + name_length)
    if position >= 0:
        result["charge_shift_property_present"] = True
        start = position + len(CHARGE_SHIFT_PROPERTY)
        raw = data[start:start + 8]
        result["charge_shift_raw_hex"] = raw.hex()
        if len(raw) == 8:
            value = struct.unpack("<d", raw)[0]
            if math.isfinite(value) and abs(value) <= MAX_PLAUSIBLE_SHIFT_EV:
                result["charge_shift_eV"] = value
                result["parse_status"] = "parsed"
            else:
                result["parse_status"] = "implausible_value"
        else:
            result["parse_status"] = "truncated_value"
    return result


def read_vgd_audit(path: str | Path) -> dict[str, Any]:
    """Read charge-shift audit metadata from one .VGD file.

    The source is never modified. ``status`` is one of ``parsed``,
    ``parsed_multiple_shifts``, ``no_charge_shift`` or ``no_audit_entries``.
    """
    source = Path(path).expanduser()
    if not source.is_file():
        raise FileNotFoundError(source)
    with open(source, "rb") as handle:
        if handle.read(8) != OLE2_MAGIC:
            raise VGDAuditError("not an OLE2 compound document (unexpected header)")
    olefile = _require_olefile()
    sha_before = _sha256(source)

    entries: list[dict[str, Any]] = []
    ole = olefile.OleFileIO(str(source))
    try:
        for stream in ole.listdir():
            name = "/".join(stream)
            if not name.startswith("AuditTrail/") or name.endswith("NumberOfEntries"):
                continue
            payload = ole.openstream(stream).read()
            try:
                entry = parse_audit_entry(payload)
            except VGDAuditError as exc:
                entry = {"parse_status": "failed", "error": str(exc)}
            entry["stream"] = name
            entry["stream_size_bytes"] = len(payload)
            entries.append(entry)
    finally:
        ole.close()

    shifts = sorted({
        round(entry["charge_shift_eV"], 6)
        for entry in entries if entry.get("charge_shift_eV") is not None
    })
    if not entries:
        status = "no_audit_entries"
    elif not shifts:
        status = "no_charge_shift"
    elif len(shifts) == 1:
        status = "parsed"
    else:
        status = "parsed_multiple_shifts"

    return {
        "path": str(source),
        "sha256_before": sha_before,
        "sha256_after": _sha256(source),
        "read_only": sha_before == _sha256(source),
        "audit_entry_count": len(entries),
        "charge_shifts_eV": shifts,
        "charge_shift_eV": shifts[0] if len(shifts) == 1 else None,
        "status": status,
        "entries": entries,
        "note": "Metadata only; the VGData spectral stream is not decoded.",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="da-vgd-audit",
        description="Extract AuditTrail charge-shift metadata from Thermo .VGD files (read-only).",
    )
    parser.add_argument("path", nargs="+", help="one or more .VGD files")
    args = parser.parse_args(argv)
    results = []
    failed = False
    for item in args.path:
        try:
            results.append(read_vgd_audit(item))
        except (OSError, VGDAuditError) as exc:
            failed = True
            results.append({"path": item, "status": "failed", "error": str(exc)})
    print(json.dumps(results if len(results) > 1 else results[0], ensure_ascii=False, indent=2))
    return 1 if failed else 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
