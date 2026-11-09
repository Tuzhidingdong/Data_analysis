"""Conservative delimited-table parser with streaming numeric summaries."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import re
from contextlib import contextmanager
from itertools import chain, islice
from pathlib import Path
from typing import Iterator

NUMBER = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")

def _detect_encoding(path: Path, encoding: str | None = None) -> str:
    if encoding:
        return encoding
    with path.open("rb") as stream:
        prefix = stream.read(4)
    if prefix.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig"
    if prefix.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "utf-16"
    return "utf-8"

def _open_text(path: Path, encoding: str | None = None):
    return path.open("r", encoding=_detect_encoding(path, encoding), errors="strict", newline="")

def _sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(chunk_size), b""):
            digest.update(block)
    return digest.hexdigest()

def _decimal_value(value: str, decimal_comma: bool = False) -> float | None:
    token = value.strip()
    if not token:
        return None
    if decimal_comma and "," in token and "." not in token:
        token = token.replace(",", ".")
    if not NUMBER.match(token):
        return None
    result = float(token)
    return result if math.isfinite(result) else None

def _choose_delimiter(sample: str, suffix: str) -> str:
    if suffix.lower() == ".tsv":
        return "\t"
    try:
        return csv.Sniffer().sniff(sample, delimiters=",;\t").delimiter
    except csv.Error:
        counts = {candidate: sample.count(candidate) for candidate in [",", ";", "\t"]}
        delimiter, count = max(counts.items(), key=lambda item: item[1])
        if count:
            return delimiter
        raise ValueError("could not determine a safe delimiter; supply a delimited export")

def _split_preamble(lines: Iterator[str]):
    """Return leading comments/blanks and a lazy iterator over remaining lines."""
    iterator = iter(lines)
    preamble: list[str] = []
    for line in iterator:
        if not line.strip() or line.lstrip().startswith(("#", ";")):
            preamble.append(line.rstrip("\r\n"))
        else:
            return preamble, chain((line,), iterator)
    return preamble, iter(())

@contextmanager
def _table_view(path: Path, encoding: str | None, delimiter: str, decimal_comma: bool):
    """Open a table and expose a lazy data-row iterator while the stream stays open."""
    stream = _open_text(path, encoding)
    try:
        preamble, data_lines = _split_preamble(iter(stream))
        reader = csv.reader(data_lines, delimiter=delimiter)
        first = next(reader, None)
        second = next(reader, None)
        if first is None:
            raise ValueError("no tabular data rows found after preamble")
        candidate_row = second if second is not None else first
        decimal_comma_candidate = delimiter in {";", "\t"} and any("," in str(x) for x in candidate_row)
        first_numeric = sum(_decimal_value(x, decimal_comma_candidate) is not None for x in first)
        second_numeric = sum(_decimal_value(x, decimal_comma_candidate) is not None for x in second) if second is not None else 0
        has_header = bool(second) and first_numeric < max(1, len(first) // 2) and second_numeric >= max(1, len(second) // 2)
        if has_header:
            headers = [str(x).strip() or f"column_{i+1}" for i, x in enumerate(first)]
            initial_rows = (second,) if second is not None else ()
        else:
            headers = [f"column_{i+1}" for i in range(len(first))]
            initial_rows = (first, second) if second is not None else (first,)
        decimal_comma_used = decimal_comma and decimal_comma_candidate
        yield preamble, headers, has_header, decimal_comma_used, decimal_comma_candidate, chain(initial_rows, reader)
    finally:
        stream.close()

def parse_delimited_table(source: str | Path, output_dir: str | Path, *, encoding: str | None = None, decimal_comma: bool = False, source_artifact_id: str | None = None) -> dict:
    source_path = Path(source).expanduser().resolve()
    output_path = Path(output_dir).expanduser().resolve()
    if not source_path.is_file():
        raise FileNotFoundError(source_path)
    if output_path == source_path or output_path == source_path.parent:
        raise ValueError("output directory must be separate from the source file and its immediate parent")
    if any(part.lower() in {"raw", "original_received"} for part in output_path.parts):
        raise ValueError("derived output must not be written inside a raw/original_received directory")
    if output_path.exists() and any(output_path.iterdir()):
        raise FileExistsError(f"output directory is not empty: {output_path}")
    output_path.mkdir(parents=True, exist_ok=True)

    source_hash_before = _sha256_file(source_path)
    with _open_text(source_path, encoding) as stream:
        preamble, data_lines = _split_preamble(iter(stream))
        sample = "".join(islice(data_lines, 30))
    if not sample.strip():
        raise ValueError("no tabular data rows found after preamble")
    delimiter = _choose_delimiter(sample, source_path.suffix)

    # First streaming pass determines maximum row width; it does not retain table rows.
    row_count = 0
    max_width = 0
    irregular_row_count = 0
    irregular_rows = []
    with _table_view(source_path, encoding, delimiter, decimal_comma) as view:
        preamble, headers, has_header, decimal_comma_used, decimal_comma_candidate, rows = view
        max_width = len(headers)
        for row in rows:
            row_count += 1
            max_width = max(max_width, len(row))
            if len(row) != len(headers):
                irregular_row_count += 1
                if len(irregular_rows) < 50:
                    irregular_rows.append({"row_number": row_count, "expected_columns": len(headers), "actual_columns": len(row)})
    if row_count == 0:
        raise ValueError("table contains a header but no data rows")

    output_headers = headers + [f"extra_column_{i+1}" for i in range(max_width - len(headers))]
    stats = [{"name": name, "source_label": name if has_header and index < len(headers) else None,
              "non_empty": 0, "numeric_count": 0, "missing_count": 0,
              "minimum": None, "maximum": None, "mean": 0.0, "m2": 0.0}
             for index, name in enumerate(output_headers)]
    normalized_file = output_path / "table.csv"

    # Second streaming pass writes the canonical CSV and calculates bounded-memory summaries.
    written_rows = 0
    with _table_view(source_path, encoding, delimiter, decimal_comma) as view:
        preamble2, headers2, has_header2, decimal_comma_used2, decimal_comma_candidate2, rows = view
        if headers2 != headers or has_header2 != has_header:
            raise RuntimeError("source structure changed between parsing passes")
        with normalized_file.open("w", encoding="utf-8", newline="") as target:
            writer = csv.writer(target)
            writer.writerow(output_headers)
            for row in rows:
                written_rows += 1
                if len(row) > max_width:
                    raise RuntimeError("source structure changed between parsing passes")
                row = list(row) + [""] * (max_width - len(row))
                writer.writerow(row)
                for index, value in enumerate(row):
                    item = stats[index]
                    if value.strip():
                        item["non_empty"] += 1
                        number = _decimal_value(value, decimal_comma_used)
                        if number is not None:
                            item["numeric_count"] += 1
                            if item["minimum"] is None or number < item["minimum"]:
                                item["minimum"] = number
                            if item["maximum"] is None or number > item["maximum"]:
                                item["maximum"] = number
                            count = item["numeric_count"]
                            delta = number - item["mean"]
                            item["mean"] += delta / count
                            item["m2"] += delta * (number - item["mean"])
    if written_rows != row_count:
        raise RuntimeError("source row count changed between parsing passes")
    source_hash_after = _sha256_file(source_path)
    if source_hash_before != source_hash_after:
        raise RuntimeError("source file changed while it was being parsed")

    for item in stats:
        numeric_count = item.pop("numeric_count")
        m2 = item.pop("m2")
        item["numeric_fraction"] = numeric_count / item["non_empty"] if item["non_empty"] else 0.0
        item["numeric_candidate"] = item["non_empty"] > 0 and item["numeric_fraction"] >= 0.95
        item["mean"] = item["mean"] if numeric_count else None
        item["sample_std"] = math.sqrt(m2 / (numeric_count - 1)) if numeric_count > 1 else None

    if preamble:
        (output_path / "preamble.txt").write_text("\n".join(preamble) + "\n", encoding="utf-8")
    summary = {
        "schema_version": "1.0.0",
        "dataset_id": "DS-" + source_hash_before[:16],
        "source_artifact_ids": [source_artifact_id] if source_artifact_id else [],
        "source_path": str(source_path),
        "source_sha256": source_hash_before,
        "delimiter": delimiter,
        "encoding": _detect_encoding(source_path, encoding),
        "decimal_comma_candidate": decimal_comma_candidate,
        "decimal_comma_applied": decimal_comma_used,
        "has_header": has_header,
        "columns": stats,
        "row_count": row_count,
        "irregular_row_count": irregular_row_count,
        "irregular_rows_sample": irregular_rows,
        "preamble_path": "preamble.txt" if preamble else None,
        "normalized_table_path": "table.csv",
        "warnings": ["Irregular row widths were padded or expanded; inspect irregular_rows_sample"] if irregular_rows else [],
        "note": "Original cell strings are preserved in the normalized table; numeric summaries are screening statistics, not scientific validation."
    }
    (output_path / "dataset.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return summary

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--encoding")
    parser.add_argument("--decimal-comma", action="store_true", help="explicitly interpret comma decimals in semicolon/tab-delimited data")
    parser.add_argument("--source-artifact-id", help="registered source artifact ID for provenance")
    args = parser.parse_args()
    result = parse_delimited_table(args.input, args.output_dir, encoding=args.encoding,
                                   decimal_comma=args.decimal_comma,
                                   source_artifact_id=args.source_artifact_id)
    print(json.dumps({k: result[k] for k in ["dataset_id", "row_count", "delimiter", "has_header", "irregular_row_count", "warnings"]}, ensure_ascii=False, indent=2))
    return 1 if result["irregular_row_count"] else 0

if __name__ == "__main__":
    raise SystemExit(main())
