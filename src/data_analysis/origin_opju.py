"""Pure-Python, fail-closed readers for Origin worksheet projects.

Supports worksheet columns in CPYUA (.opju) and CPYA (.opj): numeric,
fixed-width text and recognized Text & Numeric records. Graphs, matrices,
formulas, complex columns and encrypted projects are outside the scope.

The implementation is independent Python code based on published format
descriptions and clean-room format notes. No Origin, COM, originpro,
liborigin, or runtime third-party Origin parser is used.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import struct
import zipfile
from collections import OrderedDict
from pathlib import Path
from typing import Any

MAX_PROJECT_BYTES = 256 * 1024 * 1024
MAX_ROWS = 50_000_000
MAX_HEADER_SCAN_BYTES = 2 * 1024 * 1024
ORIGIN_MISSING = -1.23456789e-300
_FPC_WIDTHS = (0, 1, 2, 3, 5, 6, 7, 8)
_B18 = b"\x18\x18" + bytes(7)
_NO_LEN = b"\x22" * 8
_NAME_RE = re.compile(rb"[A-Za-z][A-Za-z0-9_.\- ]{0,80}_[A-Za-z0-9_.\-]{1,24}(?:@\d{1,3})?")
_LABEL_MARK = re.compile(rb"\x10(?:\x80\x03|\x01\x00\x00)(.)\x00[\x00-\x0f]", re.S)
_SHEET_MARK = re.compile(rb"([\x20-\x7e]{1,120})\x0a\x00\x10\x01\x09_SEPD")
_WINDOW_MARK = re.compile(rb"\x80[\x00-\xff]{1,4}?\x00\x00", re.S)


class OriginFormatError(ValueError):
    """An Origin project or column record is not valid under a known grammar."""


def _varint(data: bytes, pos: int, max_bytes: int = 10) -> tuple[int, int]:
    value = shift = 0
    start = pos
    while pos < len(data) and pos - start < max_bytes:
        byte = data[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, pos
        shift += 7
    raise OriginFormatError("truncated or overlong LEB128 varint")


def _zigzag(value: int) -> int:
    return (value >> 1) ^ -(value & 1)


def _header_line(data: bytes) -> tuple[str, str]:
    nl = data.find(b"\n")
    if nl < 0:
        raise OriginFormatError("missing Origin project header newline")
    line = data[:nl].rstrip(b"\r").decode("ascii", errors="strict")
    if line.startswith("CPYUA "):
        return "opju", line
    if line.startswith("CPYA "):
        return "opj", line
    raise OriginFormatError("file does not begin with CPYUA or CPYA")


def _zip_project_member(path: Path, *, read_content: bool = True) -> tuple[str, bytes] | None:
    """Find a project member; signature probes read only its first 64 bytes."""
    try:
        if not zipfile.is_zipfile(path):
            return None
        with zipfile.ZipFile(path) as archive:
            for info in sorted(archive.infolist(), key=lambda item: item.filename):
                if info.is_dir() or not 0 < info.file_size <= MAX_PROJECT_BYTES:
                    continue
                leaf = info.filename.rsplit("/", 1)[-1].lower()
                if not info.filename.lower().endswith((".opju", ".opj")) and leaf != "contents":
                    continue
                with archive.open(info) as stream:
                    prefix = stream.read(64)
                    if not prefix.startswith((b"CPYUA ", b"CPYA ")):
                        continue
                    if not read_content:
                        return info.filename, prefix + stream.read(max(0, MAX_HEADER_SCAN_BYTES - len(prefix)))
                with archive.open(info) as stream:
                    return info.filename, stream.read(MAX_PROJECT_BYTES + 1)
    except (OSError, zipfile.BadZipFile, RuntimeError):
        return None
    return None


def _project_bytes(path: str | Path) -> tuple[bytes, str]:
    source = Path(path).expanduser()
    if source.is_symlink():
        raise ValueError("refusing to read a symbolic link as an Origin project")
    if not source.is_file():
        raise FileNotFoundError(source)
    if source.stat().st_size > MAX_PROJECT_BYTES:
        raise ValueError("Origin project exceeds configured size limit")
    with source.open("rb") as stream:
        prefix = stream.read(64)
    if prefix.startswith((b"CPYUA ", b"CPYA ")):
        raw, member = source.read_bytes(), ""
    else:
        wrapped = _zip_project_member(source)
        if wrapped is None:
            raise OriginFormatError("no direct CPYUA/CPYA project stream or ZIP member found")
        member, raw = wrapped
    if len(raw) > MAX_PROJECT_BYTES:
        raise ValueError("Origin project exceeds configured size limit")
    _header_line(raw)
    return raw, member


def probe_opju(path: str | Path) -> dict[str, Any]:
    """Bounded Origin signature probe; no column bodies are decoded."""
    source = Path(path).expanduser()
    result: dict[str, Any] = {
        "valid": False, "format": None, "magic": None, "version": None,
        "source_path": str(source), "dataset_candidates": [],
        "worksheets_estimate": 0, "warnings": [],
    }
    try:
        if source.is_symlink() or not source.is_file():
            raise OriginFormatError("source is missing, not a regular file, or is a symlink")
        if source.stat().st_size > MAX_PROJECT_BYTES:
            raise OriginFormatError("source exceeds configured size limit")
        with source.open("rb") as stream:
            prefix = stream.read(MAX_HEADER_SCAN_BYTES)
        member = None
        if prefix.startswith((b"CPYUA ", b"CPYA ")):
            head = prefix
        elif zipfile.is_zipfile(source):
            wrapped = _zip_project_member(source, read_content=False)
            if wrapped is None:
                raise OriginFormatError("ZIP container has no direct CPYUA/CPYA project member")
            member, head = wrapped
        else:
            raise OriginFormatError("Origin CPYUA/CPYA magic not found")
        fmt, line = _header_line(head)
        result.update(valid=True, format=fmt, magic="CPYUA" if fmt == "opju" else "CPYA", version=line)
        if member:
            result["zip_member"] = member
        if fmt == "opju":
            candidates = [item["name"] for item in _find_opju_headers(head)]
        else:
            candidates = []
            blocks = _cpya_blocks(head)
            for size, payload in blocks:
                if size:
                    parsed = _cpya_header(payload)
                    if parsed is not None:
                        candidates.append(parsed["name"])
        candidates = list(dict.fromkeys(candidates))
        result["dataset_candidates"] = candidates[:200]
        result["worksheets_estimate"] = len({
            (book, sheet_id) for book, _, sheet_id in map(_split_name, candidates)
        })
        if not candidates:
            result["warnings"].append("no dataset-name candidates in bounded prefix")
    except (OSError, UnicodeError, OriginFormatError, ValueError) as exc:
        result["warnings"].append(str(exc))
    return result


def _rle_expand(data: bytes, pos: int, length: int, limit: int = 147) -> bytes | None:
    end = pos + length
    if end > len(data):
        return None
    out = bytearray()
    while pos < end:
        token = data[pos]
        pos += 1
        if token & 0x80:
            count = (token & 0x3F) + 3 if token & 0x40 else (token & 0x7F) + 3
            if token & 0x40:
                if pos >= end:
                    return None
                out.extend(bytes((data[pos],)) * count)
                pos += 1
            else:
                out.extend(bytes(count))
        else:
            if token == 0 or pos + token > end:
                return None
            out.extend(data[pos:pos + token])
            pos += token
        if len(out) > limit:
            return None
    return bytes(out)


def _dataset_name(raw: bytes) -> str | None:
    if not raw or len(raw) > 120 or any(byte < 0x20 for byte in raw):
        return None
    try:
        name = raw.decode("utf-8")
    except UnicodeDecodeError:
        name = raw.decode("latin1")
    base = name.split("@", 1)[0]
    if "_" not in base:
        return None
    book, short = base.rsplit("_", 1)
    return name if book and short and len(short) <= 24 else None


def _find_opju_headers(data: bytes) -> list[dict[str, Any]]:
    headers, cursor = [], 0
    while cursor < len(data):
        start = data.find(b"\x80", cursor)
        if start < 0 or start + 2 >= len(data):
            break
        try:
            clen, token_start = _varint(data, start + 1, 3)
        except OriginFormatError:
            cursor = start + 1
            continue
        if not 16 <= clen <= 160 or token_start + clen > len(data):
            cursor = start + 1
            continue
        raw = _rle_expand(data, token_start, clen)
        if raw is None or len(raw) != 147:
            cursor = start + 1
            continue
        nul = raw.find(b"\x00", 0x58)
        name = _dataset_name(raw[0x58:nul]) if nul >= 0 else None
        if name is None:
            cursor = start + 1
            continue
        total, first, used = struct.unpack_from("<III", raw, 0x19)
        width = raw[0x3D]
        if total > MAX_ROWS or used > MAX_ROWS or not width:
            cursor = start + 1
            continue
        headers.append({
            "name": name, "start": start, "end": token_start + clen,
            "kind_bits": raw[0x17], "total_rows": total,
            "first_row": first, "used_rows": used, "width": width,
            "unsigned": bool(raw[0x3F] & 8),
        })
        cursor = token_start + clen
    return headers


def _decode_fpc(data: bytes, pos: int, count: int) -> tuple[list[float], int]:
    """Burtscher FPC: FCM/DFCM hash predictors with a 4096-entry table each."""
    if count < 0 or count > MAX_ROWS:
        raise OriginFormatError("FPC value count outside configured bounds")
    mask = (1 << 64) - 1
    fcm, dfcm = [0] * 4096, [0] * 4096
    fh = dh = last = 0
    out = []
    for index in range(count):
        if index % 2 == 0:
            if pos >= len(data):
                raise OriginFormatError("FPC control byte is truncated")
            control = data[pos]
            pos += 1
            nibble = control & 15
        else:
            nibble = control >> 4
        width = _FPC_WIDTHS[nibble & 7]
        if pos + width > len(data):
            raise OriginFormatError("FPC residual is truncated")
        residual = int.from_bytes(data[pos:pos + width], "little")
        pos += width
        predicted = ((dfcm[dh] + last) & mask) if nibble & 8 else fcm[fh]
        value = predicted ^ residual
        out.append(struct.unpack("<d", value.to_bytes(8, "little"))[0])
        stride = (value - last) & mask
        fcm[fh], dfcm[dh] = value, stride
        fh = ((fh << 6) ^ (value >> 48)) & 0xFFF
        dh = ((dh << 2) ^ (stride >> 40)) & 0xFFF
        last = value
    return out, pos


def _read_value(data: bytes, pos: int) -> tuple[float, int]:
    if pos >= len(data):
        raise OriginFormatError("truncated Origin value specifier")
    tag = data[pos]
    if tag == 0x64:
        return 0.0, pos + 1
    if tag == 0x65:
        return math.nan, pos + 1
    width, rem = divmod(tag - 8, 9)
    if rem or not 1 <= width <= 8 or pos + width + 1 > len(data):
        raise OriginFormatError(f"unknown Origin value tag 0x{tag:02x}")
    value = struct.unpack("<d", bytes(8 - width) + data[pos + 1:pos + 1 + width])[0]
    return (math.nan if value == ORIGIN_MISSING else value), pos + 1 + width


def _segments(data: bytes, pos: int, rows: int) -> tuple[list[float], int]:
    values = []
    while len(values) < rows:
        encoded, pos = _varint(data, pos)
        count = _zigzag(encoded)
        if count == 0 or len(values) + abs(count) > rows or pos >= len(data):
            raise OriginFormatError("FPC/repeat segment exceeds declared row count")
        if count < -1 and data[pos] != 0x0C:
            raise OriginFormatError("unknown negative segment form")
        if count < 0 and data[pos] == 0x0C:
            decoded, pos = _decode_fpc(data, pos + 1, -count)
            values.extend(decoded)
        else:
            value, pos = _read_value(data, pos)
            values.extend([value] * abs(count))
    return values, pos


def _text_rows(data: bytes, pos: int, rows: int, width: int) -> tuple[list[str], int]:
    out = []
    for _ in range(rows):
        length, pos = _varint(data, pos)
        if length >= width or pos + length > len(data):
            raise OriginFormatError("text cell exceeds column width or input boundary")
        raw = data[pos:pos + length]
        if any(ch < 0x20 and ch not in (9, 10, 13) for ch in raw):
            raise OriginFormatError("control byte in text cell")
        try:
            out.append(raw.decode("utf-8"))
        except UnicodeDecodeError:
            out.append(raw.decode("latin1"))
        pos += length
    return out, pos


def _fixed_rows(data: bytes, pos: int, rows: int, width: int, integer: bool, unsigned: bool) -> tuple[list[float], int]:
    out = []
    if not integer and width != 4:
        raise OriginFormatError("unsupported fixed-width numeric type")
    if integer and width not in (1, 2, 4):
        raise OriginFormatError("unsupported fixed-width integer type")
    dtype = (
        {1: ("B" if unsigned else "b"), 2: ("<H" if unsigned else "<h"), 4: ("<I" if unsigned else "<i")}.get(width)
        if integer else "<f"
    )
    varint_elements = integer and width == 4
    while len(out) < rows:
        encoded, pos = _varint(data, pos)
        count = _zigzag(encoded)
        if count == 0 or len(out) + abs(count) > rows:
            raise OriginFormatError("fixed-width segment exceeds declared row count")
        if count > 0:
            if varint_elements:
                value, pos = _varint(data, pos)
                value = value if unsigned else _zigzag(value)
            else:
                if pos + width > len(data):
                    raise OriginFormatError("repeated element is truncated")
                value = struct.unpack_from(dtype, data, pos)[0]
                pos += width
            out.extend([float(value)] * count)
        elif varint_elements:
            for _ in range(-count):
                value, pos = _varint(data, pos)
                out.append(float(value if unsigned else _zigzag(value)))
        else:
            n = -count
            size = n * width
            if pos + size > len(data):
                raise OriginFormatError("fixed-width element run is truncated")
            if integer:
                fmt = "<" + (("H" if unsigned else "h") if width == 2 else ("B" if unsigned else "b")) * n
                if width == 4:
                    fmt = "<" + ("I" if unsigned else "i") * n
            else:
                fmt = "<" + "f" * n
            out.extend(float(v) for v in struct.unpack_from(fmt, data, pos))
            pos += size
    return out, pos


def _clean(value: Any) -> Any:
    if isinstance(value, float) and (
        not math.isfinite(value) or value == ORIGIN_MISSING
        or value <= -1e300 or abs(value) >= 1e300
    ):
        return math.nan
    return value



def _text_refs(data: bytes, pos: int, rows: int) -> tuple[list[int], int]:
    refs: list[int] = []
    while len(refs) < rows:
        encoded, pos = _varint(data, pos)
        count = _zigzag(encoded)
        if count == 0 or len(refs) + abs(count) > rows:
            raise OriginFormatError("text reference run exceeds declared row count")
        if count > 0:
            ref, pos = _varint(data, pos)
            refs.extend([ref] * count)
        else:
            for _ in range(-count):
                ref, pos = _varint(data, pos)
                refs.append(ref)
    return refs, pos


def _lz4_block(data: bytes, expected: int) -> bytes:
    if expected < 0 or expected > 64 * 1024 * 1024:
        raise OriginFormatError("text heap exceeds configured LZ4 output limit")
    out = bytearray()
    pos = 0
    while pos < len(data):
        token = data[pos]
        pos += 1
        literals = token >> 4
        if literals == 15:
            while True:
                if pos >= len(data):
                    raise OriginFormatError("truncated LZ4 literal length")
                extra = data[pos]
                pos += 1
                literals += extra
                if extra != 255:
                    break
        if pos + literals > len(data):
            raise OriginFormatError("LZ4 literals exceed block")
        out.extend(data[pos:pos + literals])
        pos += literals
        if len(out) > expected:
            raise OriginFormatError("LZ4 expansion exceeds declared output size")
        if pos == len(data):
            break
        if pos + 2 > len(data):
            raise OriginFormatError("truncated LZ4 match offset")
        offset = data[pos] | (data[pos + 1] << 8)
        pos += 2
        if not offset or offset > len(out):
            raise OriginFormatError("invalid LZ4 match offset")
        length = token & 15
        if length == 15:
            while True:
                if pos >= len(data):
                    raise OriginFormatError("truncated LZ4 match length")
                extra = data[pos]
                pos += 1
                length += extra
                if extra != 255:
                    break
        length += 4
        if len(out) + length > expected:
            raise OriginFormatError("LZ4 match exceeds declared output size")
        start = len(out) - offset
        if offset >= length:
            out.extend(out[start:start + length])
        else:
            out.extend((out[start:] * (length // offset + 1))[:length])
    if len(out) != expected:
        raise OriginFormatError("LZ4 block output length mismatch")
    return bytes(out)


def _string_heap(data: bytes, pos: int) -> bytes | None:
    try:
        length, start = _varint(data, pos)
    except OriginFormatError:
        return None
    stop = min(len(data), start + length)
    marker = data.find(b"#_MSER_STRINGS_PSET\x05\x01", start, stop)
    if marker < 0:
        return None
    try:
        packed_len, cursor = _varint(data, marker + len(b"#_MSER_STRINGS_PSET\x05\x01"))
    except OriginFormatError:
        return None
    if packed_len < 5 or cursor + 1 + packed_len > stop or data[cursor] != 0:
        return None
    expected = int.from_bytes(data[cursor + 1:cursor + 5], "little")
    try:
        expanded = _lz4_block(data[cursor + 5:cursor + 1 + packed_len], expected)
    except OriginFormatError:
        return None
    if len(expanded) < 24 or expanded[:4] != b"\x77\x11\x11\x11":
        return None
    heap_len = int.from_bytes(expanded[16:20], "little")
    return expanded[24:24 + heap_len] if 24 + heap_len <= len(expanded) else None


def _resolve_text(heap: bytes | None, ref: int) -> str:
    if ref == 0:
        return ""
    if heap is None or ref > len(heap):
        raise OriginFormatError("text cell references a missing or invalid string heap")
    start = ref - 1
    end = heap.find(b"\x00", start)
    if end < 0:
        raise OriginFormatError("unterminated string heap entry")
    raw = heap[start:end]
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin1")


def _text_numeric_cells(data: bytes, pos: int, rows: int) -> tuple[list[Any], list[int | None], int]:
    values: list[Any] = []
    refs: list[int | None] = []
    while len(values) < rows:
        if pos + 2 > len(data):
            raise OriginFormatError("Text & Numeric cell stream is truncated")
        kind = data[pos] | (data[pos + 1] << 8)
        pos += 2
        if kind == 0:
            value, pos = _read_value(data, pos)
            values.append(value)
            refs.append(None)
        elif kind == 1:
            ref, pos = _varint(data, pos)
            values.append(None)
            refs.append(ref)
        elif kind == 0xFFFF:
            count, pos = _varint(data, pos)
            if count == 0 or len(values) + count > rows or pos >= len(data):
                raise OriginFormatError("Text & Numeric run exceeds declared row count")
            run_kind = data[pos]
            pos += 1
            if run_kind == 0:
                run, pos = _segments(data, pos, count)
                values.extend(run)
                refs.extend([None] * count)
            elif run_kind == 1:
                run_refs, pos = _text_refs(data, pos, count)
                values.extend([None] * count)
                refs.extend(run_refs)
            else:
                raise OriginFormatError(f"unknown Text & Numeric run tag 0x{run_kind:02x}")
        else:
            raise OriginFormatError(f"unknown Text & Numeric cell tag 0x{kind:04x}")
    if data[pos:pos + 2] != b"\xce\xfa":
        raise OriginFormatError("Text & Numeric cell terminator is missing")
    return values, refs, pos + 2


def _decode_opju_record(data: bytes, h: dict[str, Any]) -> tuple[list[Any], str]:
    pos = h["end"]
    declared_end = None
    if data[pos:pos + 9] == _B18:
        length_field = data[pos + 9:pos + 17]
        if length_field != _NO_LEN:
            declared_end = pos + 26 + int.from_bytes(length_field, "little")
            if declared_end > len(data):
                raise OriginFormatError("declared dataset record extends beyond file")
        pos += 25
    if pos + 3 > len(data) or data[pos] not in (0, 0x0A):
        raise OriginFormatError("dataset record lead is missing")
    mode = data[pos + 1]
    if mode not in (4, 5):
        raise OriginFormatError(f"unknown dataset record mode 0x{mode:02x}")
    rows, body = _varint(data, pos + 2)
    if rows > MAX_ROWS or (h["total_rows"] and rows != h["total_rows"]):
        raise OriginFormatError("record row count differs from configured or declared allocation")
    bits, width = h["kind_bits"], h["width"]
    if bits & 0x01 and width == 10:
        cell_values, refs, end = _text_numeric_cells(data, body, rows)
        heap_pos = declared_end if declared_end is not None else end
        heap = _string_heap(data, heap_pos) if any(ref is not None for ref in refs) else None
        values = [
            _resolve_text(heap, ref) if ref is not None else _clean(value)
            for value, ref in zip(cell_values, refs)
        ]
        kind = "text_numeric"
    elif bits & 0x02:
        raise OriginFormatError("complex columns are outside the export scope")
    elif bits & 0x08:
        values, end = _fixed_rows(data, body, rows, width, True, h["unsigned"])
        kind = "integer"
    elif width == 8:
        values, end = _segments(data, body, rows)
        kind = "number"
    elif width == 4:
        values, end = _fixed_rows(data, body, rows, width, False, False)
        kind = "number"
    else:
        values, end = _text_rows(data, body, rows, width)
        kind = "text"
    if declared_end is not None and end != declared_end:
        raise OriginFormatError("decoded body does not end at its declared record boundary")
    values = [_clean(v) for v in values]
    first = h["first_row"]
    used = h["used_rows"] or len(values)
    if first > len(values) or used > len(values) or used < first:
        raise OriginFormatError("declared used-row range is outside decoded column values")
    values = values[first:used]
    return values, kind


def _split_name(name: str) -> tuple[str, str, int]:
    base, marker, suffix = name.partition("@")
    book, sep, short = base.rpartition("_")
    if not sep:
        return base, base, 1
    return book, short, int(suffix) if marker and suffix.isdigit() else 1


def _label_fields(raw: bytes) -> dict[str, str]:
    text = raw.decode("utf-8", errors="replace").replace("\x00", "").strip()
    if "\r\n" not in text:
        return {"long_name": text, "units": "", "comments": ""}
    parts = text.split("\r\n")
    long_name = parts[0].strip() if parts else ""
    units = parts[1].strip() if len(parts) > 1 else ""
    comments = "\n".join(parts[2:]).strip() if len(parts) > 2 else ""
    if len(parts) == 2 and units:
        try:
            float(units.replace(",", "."))
            comments, units = units, ""
        except ValueError:
            pass
    return {"long_name": long_name, "units": units, "comments": comments}


def _opju_label_text(raw: bytes) -> str | None:
    """Return clean printable label text, an empty string for scripts, or None for invalid bytes."""
    if not raw or len(raw) > 1024:
        return None
    try:
        text = raw.decode("utf-8").strip()
    except UnicodeDecodeError:
        return None
    if not text or "\x00" in text:
        return None
    if "\r" in text.replace("\r\n", "") or "\n" in text.replace("\r\n", ""):
        return None
    if any(char not in "\r\n" and not char.isprintable() for char in text):
        return None

    folded = text.casefold()
    script_like = (
        "%a=" in folded
        or "userplot." in folded
        or text.startswith(("$", "\\"))
        or any(line.rstrip().endswith(";") for line in text.split("\r\n"))
    )
    return "" if script_like else text


def _opju_labels(data: bytes, groups: dict[tuple[str, int], list[dict[str, Any]]]) -> tuple[dict[str, dict[str, str]], list[str]]:
    labels, warnings = {}, []
    by_book = {
        book: {
            sheet: entries
            for (name, sheet), entries in groups.items()
            if name == book
        }
        for book in dict.fromkeys(key[0] for key in groups)
    }

    # A window ends at the next anchor from any Book, not merely the next
    # window belonging to the same Book. Otherwise an earlier Book can absorb
    # all of the later Book's label markers.
    anchors = []
    for book in by_book:
        encoded_book = book.encode("utf-8")
        anchors.extend(
            (match.start(), book)
            for match in _WINDOW_MARK.finditer(data)
            if data[match.end():match.end() + len(encoded_book)] == encoded_book
        )
    anchors.sort(key=lambda item: item[0])

    for index, (anchor, book) in enumerate(anchors):
        stop = anchors[index + 1][0] if index + 1 < len(anchors) else len(data)
        span = data[anchor:stop]
        by_sheet = by_book[book]
        markers = list(_LABEL_MARK.finditer(span))
        sheet_markers = list(_SHEET_MARK.finditer(span))
        has_leading_sheet_labels = bool(
            sheet_markers
            and any(marker.start() < sheet_markers[0].start() for marker in markers)
        )
        if sheet_markers and not has_leading_sheet_labels:
            # A leading sheet marker denotes sheet 1; its preamble is not a worksheet.
            bounds = [marker.start() for marker in sheet_markers] + [len(span)]
        else:
            # Preserve legacy projects whose first worksheet labels precede a sheet marker.
            bounds = [0] + [marker.start() for marker in sheet_markers] + [len(span)]
        for sheet_id, (left, right) in enumerate(zip(bounds, bounds[1:]), start=1):
            columns = by_sheet.get(sheet_id, [])
            local = [m for m in markers if left <= m.start() < right]
            if not columns or not local:
                continue
            if len(local) != len(columns):
                warnings.append(f"{book} sheet {sheet_id}: label/data counts differ; labels skipped")
                continue
            for column_index, marker in enumerate(local):
                end = local[column_index + 1].start() if column_index + 1 < len(local) else right
                segment = span[marker.end():end]
                label = None
                for p in range(max(0, len(segment) - 2)):
                    outer, inner = segment[p], segment[p + 1]
                    limit = p + 1 + outer
                    if inner < 1 or outer < inner + 1 or limit > len(segment):
                        continue
                    payload = segment[p + 2:limit]
                    if len(payload) == inner and payload[-1:] == b"\\x00":
                        candidate = payload[:-1]
                    elif len(payload) > inner and payload[inner:] == b"\\xc1 \\x01\\x00":
                        candidate = payload[:inner]
                    else:
                        continue
                    clean_text = _opju_label_text(candidate)
                    if clean_text == "":
                        # A script/control record invalidates this label; do not mine its tail.
                        break
                    if clean_text is not None:
                        label = _label_fields(clean_text.encode("utf-8"))
                        break
                if label and label["long_name"]:
                    labels[columns[column_index]["name"]] = label
    return labels, warnings

def _cpya_blocks(data: bytes) -> list[tuple[int, bytes]]:
    newline = data.find(b"\n")
    if newline < 0:
        raise OriginFormatError("CPYA header line is missing")
    pos, blocks = newline + 1, []
    while pos + 5 <= len(data):
        size = int.from_bytes(data[pos:pos + 4], "little", signed=True)
        if data[pos + 4] != 10 or size < 0 or pos + 5 + size > len(data):
            break
        pos += 5
        payload = data[pos:pos + size]
        blocks.append((size, payload))
        pos += size
        if size:
            if pos >= len(data) or data[pos] != 10:
                break
            pos += 1
    return blocks


def _cpya_header(payload: bytes) -> dict[str, Any] | None:
    if len(payload) >= 147 and payload[0] == payload[1] == 0:
        nul = payload.find(b"\x00", 0x58)
        name = _dataset_name(payload[0x58:nul]) if nul >= 0 else None
        width = payload[0x3D]
        if name and width:
            total, first, used = struct.unpack_from("<III", payload, 0x19)
            if total <= MAX_ROWS:
                return {
                    "name": name, "kind_bits": payload[0x17], "total_rows": total,
                    "first_row": first, "used_rows": used, "width": width,
                    "unsigned": bool(payload[0x3F] & 8), "typed": True,
                }
    if len(payload) in (140, 146):
        nul = payload.find(b"\x00", 88, 128)
        name = _dataset_name(payload[88:nul]) if nul > 88 else None
        if name:
            return {"name": name, "typed": False, "kind_bits": 0, "total_rows": 0,
                    "first_row": 0, "used_rows": 0, "width": 0, "unsigned": False}
    return None


def _decode_cpya_data(header: dict[str, Any], raw: bytes) -> tuple[list[Any], str]:
    if not header["typed"]:
        if len(raw) and len(raw) % 8 == 0:
            vals = struct.unpack("<" + "d" * (len(raw) // 8), raw)
            good = [v for v in vals if math.isfinite(v) and (v == 0 or 1e-290 <= abs(v) < 1e290)]
            if len(good) >= max(1, int(len(vals) * 0.9)):
                return [_clean(v) for v in vals], "number"
        if len(raw) and len(raw) % 10 == 0:
            rows = [raw[i + 2:i + 10] for i in range(0, len(raw), 10)]
            strings = [row.split(b"\x00", 1)[0] for row in rows]
            if all(not value or all(ch >= 0x20 for ch in value) for value in strings):
                return [value.decode("utf-8", errors="replace") for value in strings], "text"
            vals = [struct.unpack("<d", row)[0] for row in rows]
            return [_clean(v) for v in vals], "number"
        raise OriginFormatError("legacy CPYA value block matches no validated layout")
    rows, width, bits = header["total_rows"], header["width"], header["kind_bits"]
    if len(raw) != rows * width:
        raise OriginFormatError("data block size differs from declared rows × element width")
    if bits & 0x01 and width >= 10:
        values = []
        for pos in range(0, len(raw), width):
            tag = int.from_bytes(raw[pos:pos + 2], "little")
            cell = raw[pos + 2:pos + width]
            if tag == 0:
                values.append(_clean(struct.unpack("<d", cell[:8])[0]))
            elif tag == 1:
                values.append(cell.split(b"\x00", 1)[0].decode("utf-8", errors="replace"))
            else:
                raise OriginFormatError(f"unknown Text & Numeric tag {tag}")
        return values, "text_numeric"
    if bits & 0x02:
        raise OriginFormatError("complex columns are outside the export scope")
    if bits & 0x08:
        fmts = {1: "B" if header["unsigned"] else "b", 2: "<H" if header["unsigned"] else "<h", 4: "<I" if header["unsigned"] else "<i"}
        if width not in fmts:
            raise OriginFormatError("unsupported integer width")
        item_fmt = fmts[width]
        fmt = item_fmt * rows if item_fmt.startswith("<") else "<" + item_fmt * rows
        vals = struct.unpack(fmt, raw) if rows else ()
        start = min(header["first_row"], len(vals))
        end = min(header["used_rows"], len(vals)) if header["used_rows"] else len(vals)
        return [_clean(float(v)) for v in vals[start:end]], "integer"
    if width in (4, 8):
        fmt = "f" if width == 4 else "d"
        vals = struct.unpack("<" + fmt * rows, raw) if rows else ()
        start = min(header["first_row"], len(vals))
        end = min(header["used_rows"], len(vals)) if header["used_rows"] else len(vals)
        return [_clean(float(v)) for v in vals[start:end]], "number"
    return [
        raw[pos:pos + width].split(b"\x00", 1)[0].decode("utf-8", errors="replace")
        for pos in range(0, len(raw), width)
    ], "text"


def _opj_labels(blocks: list[tuple[int, bytes]], names: set[str]) -> dict[str, dict[str, str]]:
    labels = {}
    books = {name.rpartition("_")[0] for name in names}
    active, sheet, last = None, 1, -100
    for index, (size, payload) in enumerate(blocks[:-1]):
        if 150 <= size <= 400:
            book = payload[2:].split(b"\x00", 1)[0].decode("latin1", errors="ignore")
            if book in books:
                active, sheet, last = book, 1, -100
        if size not in (503, 493) or active is None:
            continue
        if last >= 0 and index - last > 4:
            sheet += 1
        last = index
        short = payload[18:30].split(b"\x00", 1)[0].decode("latin1", errors="ignore")
        if not short or index + 1 >= len(blocks):
            continue
        token = f"{active}_{short}" + (f"@{sheet}" if sheet > 1 else "")
        if token in names:
            raw = blocks[index + 1][1].split(b"@${", 1)[0].split(b"\x00", 1)[0]
            labels[token] = _label_fields(raw)
    return labels


def _dataframe_sheet(book: str, sheet_id: int, sheet_name: str, records: list[dict[str, Any]], labels: dict[str, dict[str, str]]) -> dict[str, Any]:
    import pandas as pd

    data = OrderedDict()
    columns_meta = []
    row_count = max((len(record["values"]) for record in records), default=0)
    used_names: set[str] = set()
    for record in records:
        item = labels.get(record["name"], {})
        short = record["short_name"]
        if short.casefold() in used_names:
            short = f"{short}_{len(used_names) + 1}"
        used_names.add(short.casefold())
        padded = list(record["values"]) + [math.nan] * (row_count - len(record["values"]))
        data[short] = pd.Series(padded, index=range(row_count))
        columns_meta.append({
            "short_name": short, "long_name": item.get("long_name", ""),
            "units": item.get("units", ""), "comments": item.get("comments", ""),
            "data_type": record["data_type"], "rows": len(record["values"]),
        })
    return {
        "book_name": book, "sheet_name": sheet_name, "sheet_id": sheet_id,
        "dataframe": pd.DataFrame(data), "columns_meta": columns_meta, "warnings": [],
    }


def read_opju(path: str | Path) -> dict[str, Any]:
    """Return one DataFrame and column metadata record per decoded worksheet."""
    raw, zip_member = _project_bytes(path)
    fmt, version = _header_line(raw)
    warnings, skipped, sheets = [], [], []
    if fmt == "opju":
        headers = _find_opju_headers(raw)
        if not headers:
            warnings.append("no validated CPYUA 147-byte worksheet column headers found")
        groups: OrderedDict[tuple[str, int], list[dict[str, Any]]] = OrderedDict()
        seen = set()
        for header in headers:
            book, short, sheet_id = _split_name(header["name"])
            if header["name"] in seen:
                skipped.append({"dataset": header["name"], "reason": "duplicate dataset name"})
                continue
            seen.add(header["name"])
            try:
                values, kind = _decode_opju_record(raw, header)
            except (OriginFormatError, struct.error, IndexError) as exc:
                skipped.append({"dataset": header["name"], "reason": str(exc)})
                continue
            groups.setdefault((book, sheet_id), []).append({
                "name": header["name"], "short_name": short,
                "values": values, "data_type": kind,
            })
        labels, label_warnings = _opju_labels(raw, groups)
        warnings.extend(label_warnings)
        for (book, sheet_id), records in groups.items():
            sheets.append(_dataframe_sheet(
                book, sheet_id, f"Sheet{sheet_id}" if sheet_id > 1 else book, records, labels
            ))
    else:
        blocks = _cpya_blocks(raw)
        records_all = []
        for index, (size, payload) in enumerate(blocks[:-1]):
            header = _cpya_header(payload) if size else None
            if header is None:
                continue
            next_size, next_data = blocks[index + 1]
            if not next_size:
                skipped.append({"dataset": header["name"], "reason": "dataset data block is empty"})
                continue
            try:
                values, kind = _decode_cpya_data(header, next_data)
            except (OriginFormatError, struct.error, ValueError) as exc:
                skipped.append({"dataset": header["name"], "reason": str(exc)})
                continue
            book, short, sheet_id = _split_name(header["name"])
            records_all.append({
                "name": header["name"], "book_name": book, "short_name": short,
                "sheet_id": sheet_id, "values": values, "data_type": kind,
            })
        names = {record["name"] for record in records_all}
        labels = _opj_labels(blocks, names)
        grouped: OrderedDict[tuple[str, int], list[dict[str, Any]]] = OrderedDict()
        for record in records_all:
            grouped.setdefault((record["book_name"], record["sheet_id"]), []).append(record)
        for (book, sheet_id), records in grouped.items():
            sheets.append(_dataframe_sheet(
                book, sheet_id, f"Sheet{sheet_id}" if sheet_id > 1 else book, records, labels
            ))
        if not records_all:
            warnings.append("no validated CPYA worksheet columns were decoded")
    if skipped:
        warnings.append(f"{len(skipped)} dataset(s) skipped; see skipped_datasets for details")
    return {
        "source_path": str(Path(path).expanduser()), "format": fmt, "version": version,
        "zip_member": zip_member or None, "sheets": sheets,
        "warnings": list(dict.fromkeys(warnings)), "skipped_datasets": skipped,
    }


def _safe_sheet_name(value: str, used: set[str]) -> str:
    clean = re.sub(r"[\\/:*?\[\]]", "_", value).strip("'") or "Sheet"
    clean = clean[:31]
    candidate, suffix = clean, 1
    while candidate.casefold() in used:
        tail = f"_{suffix}"
        candidate = clean[:31 - len(tail)] + tail
        suffix += 1
    used.add(candidate.casefold())
    return candidate


def _excel_headers(columns_meta: list[dict[str, Any]]) -> list[str]:
    headers, used = [], set()
    for item in columns_meta:
        short = str(item.get("short_name") or "Column")
        long_name = str(item.get("long_name") or "").strip()
        units = str(item.get("units") or "").strip()
        name = f"{long_name} ({units})" if long_name and units else (long_name or short)
        if name.casefold() in used:
            name = f"{name} ({short})"
        used.add(name.casefold())
        headers.append(name)
    return headers


def opju_to_excel(input_path: str | Path, output_path: str | Path | None = None, *, include_metadata_sheet: bool = True) -> dict[str, Any]:
    """Export decoded Origin worksheets as an XLSX file and return a conversion report."""
    result = read_opju(input_path)
    try:
        import pandas as pd
        import openpyxl  # noqa: F401
    except ImportError as exc:
        raise RuntimeError("XLSX export needs the existing optional tabular extra (pandas and openpyxl)") from exc
    source = Path(input_path).expanduser()
    if not result["sheets"] and not include_metadata_sheet:
        raise OriginFormatError("no worksheet datasets were decoded; XLSX export was not created")
    for sheet in result["sheets"]:
        frame = sheet["dataframe"]
        if len(frame) > 1_048_575 or len(frame.columns) > 16_384:
            raise OriginFormatError(
                f"worksheet {sheet['sheet_name']!r} exceeds Excel's 1,048,576-row or 16,384-column limit"
            )
    target = Path(output_path).expanduser() if output_path is not None else source.with_suffix(".xlsx")
    target.parent.mkdir(parents=True, exist_ok=True)
    used = {"_origin_metadata"} if include_metadata_sheet else set()
    written, metadata_rows = [], []
    with pd.ExcelWriter(target, engine="openpyxl") as writer:
        for sheet in result["sheets"]:
            excel_name = _safe_sheet_name(str(sheet["sheet_name"]), used)
            frame = sheet["dataframe"].copy()
            frame.columns = _excel_headers(sheet["columns_meta"])
            frame.to_excel(writer, sheet_name=excel_name, index=False)
            written.append({
                "book": sheet["book_name"], "sheet": sheet["sheet_name"],
                "excel_sheet": excel_name, "rows": len(frame), "columns": len(frame.columns),
            })
            project_warnings = list(result["warnings"])
            project_warnings.extend(
                f'{item["dataset"]}: {item["reason"]}' for item in result["skipped_datasets"]
            )
            warning_text = "; ".join(project_warnings + list(sheet.get("warnings", [])))
            for column in sheet["columns_meta"]:
                metadata_rows.append({
                    "Book": sheet["book_name"], "Sheet": sheet["sheet_name"],
                    "Short Name": column["short_name"], "Long Name": column["long_name"],
                    "Units": column["units"], "Comments": column["comments"],
                    "Rows": len(frame), "Warnings": warning_text,
                })
        if include_metadata_sheet:
            if not metadata_rows and (result["warnings"] or result["skipped_datasets"]):
                metadata_rows.append({
                    "Book": "", "Sheet": "", "Short Name": "", "Long Name": "",
                    "Units": "", "Comments": "", "Rows": 0,
                    "Warnings": "; ".join(result["warnings"] + [
                        f'{item["dataset"]}: {item["reason"]}' for item in result["skipped_datasets"]
                    ]),
                })
            pd.DataFrame(metadata_rows, columns=[
                "Book", "Sheet", "Short Name", "Long Name", "Units",
                "Comments", "Rows", "Warnings",
            ]).to_excel(writer, sheet_name="_origin_metadata", index=False)
    return {
        "status": "COMPLETED_WITH_WARNINGS" if result["warnings"] or result["skipped_datasets"] else "COMPLETED",
        "source_path": str(source), "output_path": str(target),
        "sheets_written": written, "warnings": result["warnings"],
        "skipped_datasets": result["skipped_datasets"],
        "metadata_sheet": "_origin_metadata" if include_metadata_sheet else None,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    probe = sub.add_parser("probe", help="bounded Origin signature probe")
    probe.add_argument("--input", required=True, type=Path)
    convert = sub.add_parser("to-excel", help="convert worksheet data to XLSX")
    convert.add_argument("--input", required=True, type=Path)
    convert.add_argument("--output", type=Path)
    convert.add_argument("--no-metadata-sheet", action="store_true")
    args = parser.parse_args()
    try:
        result = probe_opju(args.input) if args.command == "probe" else opju_to_excel(
            args.input, args.output, include_metadata_sheet=not args.no_metadata_sheet
        )
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
        return 0 if result.get("valid", True) else 2
    except Exception as exc:
        print(json.dumps({"status": "FAILED", "error": str(exc)}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())