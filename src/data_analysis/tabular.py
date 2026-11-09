"""Conservative delimited-table parser with streaming numeric summaries."""
from __future__ import annotations

import argparse
import csv
import json
import math
import re
from pathlib import Path
from typing import Iterator

NUMBER = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$")

def _open_text(path: Path, encoding: str | None = None):
    if encoding:
        return path.open("r", encoding=encoding, newline="")
    with path.open("rb") as stream:
        prefix = stream.read(4)
    if prefix.startswith(b"\xef\xbb\xbf"):
        chosen = "utf-8-sig"
    elif prefix.startswith((b"\xff\xfe", b"\xfe\xff")):
        chosen = "utf-16"
    else:
        chosen = "utf-8"
    return path.open("r", encoding=chosen, errors="strict", newline="")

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
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
        return dialect.delimiter
    except csv.Error:
        counts = {candidate: sample.count(candidate) for candidate in [",", ";", "\t"]}
        delimiter, count = max(counts.items(), key=lambda item: item[1])
        if count:
            return delimiter
        raise ValueError("could not determine a safe delimiter; specify an explicit export")

def _split_preamble(lines: Iterator[str]) -> tuple[list[str], Iterator[str]]:
    preamble: list[str] = []
    data: list[str] = []
    started = False
    for line in lines:
        if not started and (not line.strip() or line.lstrip().startswith(("#", ";"))):
            preamble.append(line.rstrip("\r\n"))
        else:
            started = True
            data.append(line)
    return preamble, iter(data)

def parse_delimited_table(source: str | Path, output_dir: str | Path, *, encoding: str | None = None) -> dict:
    source_path = Path(source).expanduser().resolve()
    output_path = Path(output_dir).expanduser().resolve()
    if not source_path.is_file():
        raise FileNotFoundError(source_path)
    if output_path == source_path or output_path == source_path.parent:
        raise ValueError("output directory must be separate from the source file and its immediate parent")
    if output_path.exists() and any(output_path.iterdir()):
        raise FileExistsError(f"output directory is not empty: {output_path}")
    output_path.mkdir(parents=True, exist_ok=True)

    with _open_text(source_path, encoding) as stream:
        preamble, data_lines = _split_preamble(iter(stream))
    if not data_lines:
        raise ValueError("no tabular data rows found after preamble")
    sample = "".join(list(data_lines)[:30])
    delimiter = _choose_delimiter(sample, source_path.suffix)
    # Reopen to keep memory bounded; only the small prefix used for detection is sampled.
    with _open_text(source_path, encoding) as stream:
        preamble2, all_data = _split_preamble(iter(stream))
        reader = csv.reader(all_data, delimiter=delimiter)
        first = next(reader, None)
        second = next(reader, None)
        if first is None:
            raise ValueError("no tabular data rows found")
        decimal_comma = delimiter in {";", "\t"} and any("," in str(x) for x in first)
        first_numeric = sum(_decimal_value(x, decimal_comma) is not None for x in first)
        second_numeric = sum(_decimal_value(x, decimal_comma) is not None for x in second) if second else 0
        has_header = bool(second) and first_numeric < max(1, len(first) // 2) and second_numeric >= max(1, len(second) // 2)
        if has_header:
            headers = [str(x).strip() or f"column_{i+1}" for i, x in enumerate(first)]
            pending = second
        else:
            headers = [f"column_{i+1}" for i in range(len(first))]
            pending = first

        stats = [{"name": name, "source_label": name if has_header else None, "non_empty": 0,
                  "numeric_count": 0, "missing_count": 0, "minimum": None, "maximum": None,
                  "mean": None, "m2": 0.0} for name in headers]
        row_count = 0
        irregular_rows = []
        normalized_file = output_path / "table.csv"
        with normalized_file.open("w", encoding="utf-8", newline="") as target:
            writer = csv.writer(target)
            writer.writerow(headers)
            for row in [pending, *reader]:
                row_count += 1
                if len(row) != len(headers):
                    irregular_rows.append({"row_number": row_count, "expected_columns": len(headers), "actual_columns": len(row)})
                    if len(irregular_rows) <= 50:
                        pass
                    if len(row) < len(headers):
                        row = row + [""] * (len(headers) - len(row))
                    else:
                        extra = len(row) - len(headers)
                        for j in range(extra):
                            name = f"extra_column_{j+1}"
                            headers.append(name)
                            stats.append({"name": name, "source_label": None, "non_empty": 0, "numeric_count": 0,
                                          "missing_count": 0, "minimum": None, "maximum": None, "mean": None, "m2": 0.0})
                        writer.writerow(headers[:len(row)])
                row = row[:len(headers)]
                writer.writerow(row)
                for index, value in enumerate(row):
                    item = stats[index]
                    if value.strip():
                        item["non_empty"] += 1
                        number = _decimal_value(value, decimal_comma)
                        if number is not None:
                            item["numeric_count"] += 1
                            if item["minimum"] is None or number < item["minimum"]:
                                item["minimum"] = number
                            if item["maximum"] is None or number > item["maximum"]:
                                item["maximum"] = number
                            count = item["numeric_count"]
                            delta = number - (item["mean"] or 0.0)
                            item["mean"] = (item["mean"] or 0.0) + delta / count
                            item["m2"] += delta * (number - item["mean"])
                    else:
                        item["missing_count"] += 1

    for item in stats:
        n = item.pop("numeric_count")
        m2 = item.pop("m2")
        item["numeric_fraction"] = n / item["non_empty"] if item["non_empty"] else 0.0
        item["numeric_candidate"] = item["non_empty"] > 0 and item["numeric_fraction"] >= 0.95
        item["sample_std"] = math.sqrt(m2 / (n - 1)) if n > 1 else None

    if preamble:
        (output_path / "preamble.txt").write_text("\n".join(preamble) + "\n", encoding="utf-8")
    source_hash = __import__("hashlib").sha256(source_path.read_bytes()).hexdigest()
    summary = {
        "schema_version": "1.0.0",
        "dataset_id": "DS-" + source_hash[:16],
        "source_path": str(source_path),
        "source_sha256": source_hash,
        "delimiter": delimiter,
        "encoding": encoding or "detected_utf8_or_utf16",
        "decimal_comma_candidate": decimal_comma,
        "has_header": has_header,
        "columns": stats,
        "row_count": row_count,
        "irregular_row_count": len(irregular_rows),
        "irregular_rows_sample": irregular_rows[:50],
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
    args = parser.parse_args()
    result = parse_delimited_table(args.input, args.output_dir, encoding=args.encoding)
    print(json.dumps({k: result[k] for k in ["dataset_id","row_count","delimiter","has_header","irregular_row_count","warnings"]}, ensure_ascii=False, indent=2))
    return 1 if result["irregular_row_count"] else 0

if __name__ == "__main__":
    raise SystemExit(main())
