"""Conservative native readers for CP2K state-resolved and broadened PDOS files.

The parser supports the two documented CP2K .pdos layouts:
- traditional MO-resolved weights ("MO Energy[a.u.] Occupation Total ...");
- CP2K 2026.2+ broadened curves ("Energy[eV] total s p d").

No scientific quantities, atom identities, units, or energy zeros are inferred from filenames.
"""
from __future__ import annotations

import hashlib
import math
import re
from pathlib import Path
from typing import Any

PARSER_ID = "cp2k-pdos-native"
PARSER_VERSION = "1.0.0"
HARTREE_TO_EV = 27.211386245988
_FLOAT = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[EeDd][-+]?\d+)?"
_SPIN_TOKEN = re.compile(r"(?:^|[-_])(ALPHA|BETA)(?=$|[-_])", re.IGNORECASE)
_KIND_TOKEN = re.compile(r"(?:^|[-_])k(\d+)(?=$|[-_])", re.IGNORECASE)
_LIST_TOKEN = re.compile(r"(?:^|[-_])list(\d+)(?=$|[-_])", re.IGNORECASE)


class Cp2kPdosParseError(ValueError):
    """The source does not match a complete, internally consistent CP2K PDOS layout."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _energy_unit(token: str | None) -> str:
    value = (token or "").strip().casefold().replace(" ", "")
    if value in {"ev", "electronvolt", "electronvolts"}:
        return "eV"
    if value in {"a.u.", "au", "hartree", "ha", "atomicunit", "atomicunits"}:
        return "Hartree"
    return "unknown"


def _to_ev(value: float, unit: str) -> float:
    if unit == "eV":
        return value
    if unit == "Hartree":
        return value * HARTREE_TO_EV
    raise Cp2kPdosParseError("energy unit is unknown; values cannot be normalized to eV")


def _metadata_energy(lines: list[str], label: str) -> dict[str, Any] | None:
    pattern = re.compile(
        rf"\b{re.escape(label)}\s*=\s*({_FLOAT})\s*([A-Za-z.]+)"
        rf"(?:\s*=\s*({_FLOAT})\s*([A-Za-z.]+))?",
        re.IGNORECASE,
    )
    for line_index, line in enumerate(lines):
        match = pattern.search(line)
        if not match:
            continue
        first_value = float(match.group(1).replace("D", "E").replace("d", "e"))
        first_unit = _energy_unit(match.group(2))
        second_value = match.group(3)
        second_unit = _energy_unit(match.group(4)) if match.group(4) else "unknown"
        if first_unit != "unknown":
            return {
                "raw_value": first_value,
                "raw_unit": first_unit,
                "value_ev": _to_ev(first_value, first_unit),
                "source_line": line_index + 1,
            }
        if second_value is not None and second_unit != "unknown":
            parsed = float(second_value.replace("D", "E").replace("d", "e"))
            return {
                "raw_value": parsed,
                "raw_unit": second_unit,
                "value_ev": _to_ev(parsed, second_unit),
                "source_line": line_index + 1,
            }
    return None


def _filename_scope(path: Path) -> dict[str, Any]:
    stem = path.stem
    spin_matches = _SPIN_TOKEN.findall(stem)
    kind_matches = _KIND_TOKEN.findall(stem)
    list_matches = _LIST_TOKEN.findall(stem)
    if len(spin_matches) > 1 or len(kind_matches) > 1 or len(list_matches) > 1:
        raise Cp2kPdosParseError("filename contains multiple spin or scope tokens")
    if kind_matches and list_matches:
        raise Cp2kPdosParseError("filename contains both kN and listN scope tokens")
    kind_index = int(kind_matches[0]) if kind_matches else None
    list_index = int(list_matches[0]) if list_matches else None
    if kind_index == 0 or list_index == 0:
        raise Cp2kPdosParseError("CP2K k-point and atom-list scope indices must be positive")
    return {
        "spin_channel": spin_matches[0].upper() if spin_matches else "unknown",
        "kind_index": kind_index,
        "list_index": list_index,
        "filename_scope_token": (
            f"k{kind_index}" if kind_index is not None
            else f"list{list_index}" if list_index is not None
            else None
        ),
    }


def _header(lines: list[str]) -> dict[str, Any]:
    for index, raw_line in enumerate(lines):
        if not raw_line.lstrip().startswith("#"):
            continue
        line = raw_line.lstrip()[1:].strip()

        mo = re.search(
            r"\bMO\s+Energy(?:\s*\[([^\]]+)\])?\s+Occupation\b",
            line,
            re.IGNORECASE,
        )
        if mo:
            labels = line[mo.end():].split()
            if not labels or labels[0].casefold() != "total":
                raise Cp2kPdosParseError("state-resolved PDOS header must begin projection columns with Total")
            if len(labels) != len(set(label.casefold() for label in labels)):
                raise Cp2kPdosParseError("state-resolved PDOS header contains duplicate projection labels")
            return {
                "variant": "state_resolved",
                "header_line": index + 1,
                "energy_unit_source": _energy_unit(mo.group(1)),
                "projection_labels": labels,
                "fixed_numeric_columns": 3,
                "header_text": raw_line.rstrip("\r\n"),
            }

        energy = re.search(r"\bEnergy\s*\[([^\]]+)\]", line, re.IGNORECASE)
        if energy:
            labels = line[energy.end():].split()
            if not labels or labels[0].casefold() != "total":
                raise Cp2kPdosParseError("broadened curve header must begin projection columns with total")
            if len(labels) != len(set(label.casefold() for label in labels)):
                raise Cp2kPdosParseError("broadened curve header contains duplicate projection labels")
            return {
                "variant": "broadened_curve",
                "header_line": index + 1,
                "energy_unit_source": _energy_unit(energy.group(1)),
                "projection_labels": labels,
                "fixed_numeric_columns": 1,
                "header_text": raw_line.rstrip("\r\n"),
            }
    raise Cp2kPdosParseError("no recognized CP2K MO-energy or Energy[unit] PDOS column header was found")


def _projected_scope(lines: list[str]) -> dict[str, Any]:
    kind = None
    list_index = None
    list_atom_count = None
    kind_pattern = re.compile(
        r"Projected\s+DOS\s+for\s+atomic\s+kind\s+(.+?)\s+at\s+iteration\s+step",
        re.IGNORECASE,
    )
    list_pattern = re.compile(
        r"Projected\s+DOS\s+for\s+(?:atom\s+)?list\s+(\d+)"
        r"(?:\s+of\s+(\d+)\s+atoms)?",
        re.IGNORECASE,
    )
    for line in lines:
        match = kind_pattern.search(line)
        if match:
            kind = match.group(1).strip()
            break
        match = list_pattern.search(line)
        if match:
            list_index = int(match.group(1))
            list_atom_count = int(match.group(2)) if match.group(2) else None
            break
    return {
        "kind_name": kind,
        "list_index_from_header": list_index,
        "list_atom_count": list_atom_count,
    }


def _energy_zero(lines: list[str], variant: str) -> tuple[str | None, str, str]:
    for line in lines:
        match = re.search(r"Energy\s+zero\s*:\s*(.*?)\s*$", line, re.IGNORECASE)
        if not match:
            continue
        raw = match.group(1).strip()
        token = raw.upper().replace(" ", "")
        if token == "ABSOLUTE" or token.endswith("->ABSOLUTE"):
            return raw, "absolute", "explicit_absolute"
        if token == "FERMI" or token.endswith("->FERMI"):
            return raw, "E_minus_Efermi", "explicit_fermi_zero"
        return raw, "unknown", "explicit_non_fermi_zero"
    if variant == "state_resolved":
        return None, "absolute", "traditional_mo_eigenvalues"
    return None, "unknown", "not_declared"


def _parse_rows(
    lines: list[str],
    header: dict[str, Any],
    *,
    max_rows: int,
) -> tuple[list[dict[str, Any]], list[int]]:
    rows: list[dict[str, Any]] = []
    source_lines: list[int] = []
    expected = header["fixed_numeric_columns"] + len(header["projection_labels"])
    previous_energy = -math.inf
    curve = header["variant"] == "broadened_curve"
    for line_number, raw_line in enumerate(lines, start=1):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        fields = stripped.split()
        try:
            values = [float(item.replace("D", "E").replace("d", "e")) for item in fields]
        except ValueError as exc:
            raise Cp2kPdosParseError(
                f"non-numeric content at line {line_number} after the PDOS header"
            ) from exc
        if len(values) != expected:
            raise Cp2kPdosParseError(
                f"row {line_number} has {len(values)} numeric columns; expected exactly {expected}"
            )
        if not all(math.isfinite(value) for value in values):
            raise Cp2kPdosParseError(f"non-finite numeric value at line {line_number}")
        energy_index = 0 if curve else 1
        energy = values[energy_index]
        if energy < previous_energy or (curve and energy <= previous_energy):
            condition = "strictly increasing" if curve else "non-decreasing"
            raise Cp2kPdosParseError(
                f"energy values must be {condition}; violation at line {line_number}"
            )
        previous_energy = energy
        if not curve:
            mo_index = values[0]
            if not math.isclose(mo_index, round(mo_index), abs_tol=1e-9) or mo_index < 1:
                raise Cp2kPdosParseError(f"invalid molecular-orbital index at line {line_number}")
        if len(rows) >= max_rows:
            raise Cp2kPdosParseError(
                f"PDOS exceeds the configured {max_rows}-row safety limit; no partial dataset was emitted"
            )
        rows.append({
            "energy_raw": energy,
            "occupation": values[2] if not curve else None,
            "mo_index": int(round(values[0])) if not curve else None,
            "projection_raw": values[3:] if not curve else values[1:],
        })
        source_lines.append(line_number)
    if len(rows) < 2:
        raise Cp2kPdosParseError("PDOS contains fewer than two complete numeric data rows")
    return rows, source_lines


def parse_cp2k_pdos(path: str | Path, *, max_rows: int = 250_000) -> dict[str, Any]:
    """Parse one CP2K .pdos file, preserving explicit layout and source provenance.

    State-resolved weights are dimensionless and remain discrete. Broadened curve
    values are normalized to states/eV using CP2K's reciprocal-energy density
    scaling when the source energy unit is known.
    """
    source = Path(path).expanduser().resolve()
    if max_rows < 2:
        raise ValueError("max_rows must be at least two")
    if not source.is_file():
        raise FileNotFoundError(source)
    digest_before = _sha256(source)
    content = source.read_text(encoding="utf-8-sig")
    lines = content.splitlines()
    digest_after = _sha256(source)
    if digest_before != digest_after:
        raise Cp2kPdosParseError("source file changed while the PDOS content was being read")
    digest = digest_after
    header = _header(lines)
    variant = header["variant"]
    filename = _filename_scope(source)
    scope = _projected_scope(lines)
    if filename["kind_index"] is not None and scope["list_index_from_header"] is not None:
        raise Cp2kPdosParseError("filename kind scope conflicts with the PDOS list header")
    if (
        filename["list_index"] is not None
        and scope["list_index_from_header"] is not None
        and filename["list_index"] != scope["list_index_from_header"]
    ):
        raise Cp2kPdosParseError("filename list index does not match the PDOS list header")
    list_index = scope["list_index_from_header"] or filename["list_index"]
    if scope["kind_name"] is not None and list_index is not None:
        raise Cp2kPdosParseError("PDOS file declares both an atomic-kind and atom-list scope")

    unit_source = header["energy_unit_source"]
    rows, source_lines = _parse_rows(lines, header, max_rows=max_rows)
    header_count = sum(("mo energy" in line.casefold() and "occupation" in line.casefold()) or "energy[" in line.casefold() for line in lines)
    if header_count > 1:
        raise Cp2kPdosParseError("multiple PDOS data blocks were found; select one CP2K iteration/file before parsing")
    energy_zero_raw, energy_reference, reference_assurance = _energy_zero(lines, variant)
    fermi = _metadata_energy(lines, "E(Fermi)")
    hoco = _metadata_energy(lines, "E(HOCO)")

    energy_scale = HARTREE_TO_EV if unit_source == "Hartree" else (1.0 if unit_source == "eV" else None)
    energy_raw = [row["energy_raw"] for row in rows]
    energy_ev = [value * energy_scale for value in energy_raw] if energy_scale is not None else None
    curve_scale = (
        1.0 / HARTREE_TO_EV if variant == "broadened_curve" and unit_source == "Hartree"
        else 1.0 if unit_source == "eV"
        else None
    )
    normalized_projection_unit = (
        "dimensionless" if variant == "state_resolved"
        else "states/eV" if curve_scale is not None
        else "unknown"
    )
    raw_projection_unit = (
        f"states/{unit_source}" if variant == "broadened_curve" and unit_source != "unknown"
        else "unknown" if variant == "broadened_curve"
        else "dimensionless"
    )
    projection_labels = header["projection_labels"]
    projections: list[dict[str, Any]] = []
    for column_offset, label in enumerate(projection_labels):
        raw_values = [row["projection_raw"][column_offset] for row in rows]
        values = [value * curve_scale for value in raw_values] if curve_scale is not None else raw_values
        column_index = header["fixed_numeric_columns"] + column_offset + 1
        projections.append({
            "series_id": f"column_{column_index}",
            "column_index": column_index,
            "column_label": label,
            "orbital": label.casefold(),
            "is_kind_total": label.casefold() == "total",
            "values": values,
            "source_projection_unit": raw_projection_unit,
            "projection_unit": normalized_projection_unit,
            "normalization_scale": curve_scale,
            "source_locator": {
                "header_line": header["header_line"],
                "first_data_line": source_lines[0],
                "last_data_line": source_lines[-1],
                "column_index_1based": column_index,
            },
        })

    if variant == "state_resolved":
        energy_reference = "absolute"
    warnings: list[str] = []
    if filename["spin_channel"] == "unknown":
        warnings.append("Spin channel is not declared in the filename or PDOS header.")
    if scope["kind_name"] is None and list_index is None:
        warnings.append("Atomic-kind or atom-list scope is not identified by the source header/filename.")
    if fermi is None:
        warnings.append("Fermi energy is not present in the source header.")
    if unit_source == "unknown":
        warnings.append("Energy-column unit is missing or unsupported; raw values are preserved without conversion.")
    if variant == "broadened_curve" and energy_reference == "unknown":
        warnings.append("Curve energy zero is not a recognized ABSOLUTE or FERMI reference; values remain unshifted.")
    if variant == "state_resolved":
        warnings.append(
            "State-resolved PDOS values are discrete Löwdin projection weights, not a broadened continuous DOS curve."
        )
    if variant == "broadened_curve":
        warnings.append(
            "The CP2K total column is the total projection for this kind/list, not the total DOS of the full system."
        )

    return {
        "schema_version": "1.0.0",
        "parser_id": PARSER_ID,
        "parser_version": PARSER_VERSION,
        "status": "parsed",
        "format_id": "cp2k_pdos",
        "format_variant": variant,
        "source_path": str(source),
        "source_file_name": source.name,
        "source_sha256": digest,
        "source_size_bytes": source.stat().st_size,
        "source_header": header["header_text"],
        "header_line": header["header_line"],
        "row_count": len(rows),
        "energy_values_ev": energy_ev,
        "energy_values_source": energy_raw,
        "energy_unit": "eV" if unit_source != "unknown" else "unknown",
        "energy_unit_source": unit_source,
        "energy_normalization_scale_to_ev": energy_scale,
        "energy_reference": energy_reference,
        "energy_reference_assurance": reference_assurance,
        "energy_zero_label": energy_zero_raw,
        "fermi_energy": fermi,
        "hoco_energy": hoco,
        "spin_channel": filename["spin_channel"],
        "scope": {
            "type": "atomic_kind" if scope["kind_name"] is not None else (
                "atom_list" if list_index is not None else "unknown"
            ),
            "kind_name": scope["kind_name"],
            "kind_index": filename["kind_index"],
            "list_index": list_index,
            "list_atom_count": scope["list_atom_count"],
            "filename_scope_token": filename["filename_scope_token"],
        },
        "state_records": (
            [
                {
                    "mo_index": row["mo_index"],
                    "occupation": row["occupation"],
                    "energy_ev": energy_ev[index] if energy_ev is not None else None,
                    "energy_source_value": energy_raw[index],
                    "energy_source_unit": unit_source,
                    "source_line": source_lines[index],
                }
                for index, row in enumerate(rows)
            ]
            if variant == "state_resolved" else []
        ),
        "projections": projections,
        "source_rows": {
            "first_line": source_lines[0],
            "last_line": source_lines[-1],
            "count": len(source_lines),
        },
        "warnings": warnings,
        "limitations": [
            "Atomic-kind labels are preserved as CP2K labels; they are not interpreted as element or atom identities.",
            "Cross-structure absolute energies are not vacuum/electrostatic-potential aligned.",
            "Parse success does not assess electronic-structure convergence, projection adequacy, or scientific quality.",
        ],
    }
