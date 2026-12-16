"""Quantitative phase analysis with explicit crystalline/amorphous boundaries."""
from __future__ import annotations

import csv
import hashlib
import json
import math
from pathlib import Path
from typing import Any, Mapping, Sequence


NO_STANDARD_WARNING = "晶相质量分数归一化至 100% 不包含非晶相。"


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _space_group_from_cif(path: Path, supplied: Any = None) -> str | None:
    if supplied:
        return str(supplied)
    try:
        content = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    keys = (
        "_space_group_name_H-M_alt",
        "_symmetry_space_group_name_H-M",
        "_space_group_name_H-M_ref",
    )
    for line in content.splitlines():
        stripped = line.strip()
        for key in keys:
            if stripped.casefold().startswith(key.casefold()):
                value = stripped[len(key):].strip().strip("'\"")
                if value:
                    return value
    return None


def _finite_positive(value: Any, name: str, *, allow_zero: bool = False) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be numeric") from exc
    if not math.isfinite(number) or (number < 0 if allow_zero else number <= 0):
        raise ValueError(f"{name} must be finite and {'non-negative' if allow_zero else 'positive'}")
    return number


def quantitative_phase_analysis(
    phase_results: Sequence[Mapping[str, Any]],
    output_dir: str | Path,
    *,
    internal_standard: Mapping[str, Any] | None = None,
    method: str = "rietveld",
) -> dict[str, Any]:
    """Write normalized phase fractions and a provenance-rich QPA report.

    ``known_weight_fraction`` is the standard's known mass fraction in the final
    spiked specimen (not a ratio relative to the unspiked powder).
    """
    root = Path(output_dir).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    csv_path = root / "phase_fractions.csv"
    json_path = root / "qpa_report.json"
    if csv_path.exists() or json_path.exists():
        raise FileExistsError("refusing to overwrite existing QPA outputs")

    normalized: list[dict[str, Any]] = []
    for phase in phase_results:
        name = str(phase.get("phase_name") or phase.get("name") or "").strip()
        if not name:
            raise ValueError("each phase result must provide phase_name")
        raw = phase.get("weight_fraction")
        esd_raw = phase.get("weight_fraction_esd")
        cif_path_raw = phase.get("cif_path")
        cif_path = Path(str(cif_path_raw)).expanduser().resolve(strict=True) if cif_path_raw else None
        if cif_path is None or not cif_path.is_file():
            raise ValueError(f"phase {name!r} must provide an existing refined CIF for SHA-256")
        if raw is None:
            weight = None
        else:
            weight = _finite_positive(raw, f"{name}.weight_fraction", allow_zero=True)
        esd = None if esd_raw is None else _finite_positive(esd_raw, f"{name}.weight_fraction_esd", allow_zero=True)
        normalized.append({
            "phase_name": name,
            "weight_fraction_raw": weight,
            "weight_fraction_esd_raw": esd,
            "cif_sha256": _sha256(cif_path),
            "space_group": _space_group_from_cif(cif_path, phase.get("space_group")),
            "cif_path": str(cif_path),
        })

    warnings: list[str] = []
    if internal_standard is None:
        warnings.append(NO_STANDARD_WARNING)
    valid_weights = [item for item in normalized if item["weight_fraction_raw"] is not None]
    total = sum(item["weight_fraction_raw"] or 0.0 for item in valid_weights)
    rows: list[dict[str, Any]] = []
    status = "completed"
    normalization_basis = "crystalline_phases_only"
    amorphous_assessed = False
    amorphous_fraction = None
    standard_record = None
    internal_standard_artifact = None
    standard_name = None
    known_standard_fraction = None
    known_standard_esd = None
    if internal_standard is not None:
        standard_name = str(internal_standard.get("phase_name") or "").strip()
        if not standard_name:
            raise ValueError("internal_standard.phase_name is required")
        known_standard_fraction = _finite_positive(
            internal_standard.get("known_weight_fraction"),
            "internal_standard.known_weight_fraction",
        )
        if known_standard_fraction >= 1:
            raise ValueError("internal standard known_weight_fraction must be less than 1")
        standard_esd_value = internal_standard.get("known_weight_fraction_esd")
        known_standard_esd = (
            None if standard_esd_value is None
            else _finite_positive(
                standard_esd_value, "internal_standard.known_weight_fraction_esd", allow_zero=True
            )
        )
        if not any(item["phase_name"] == standard_name for item in normalized):
            raise ValueError("internal standard phase must be present in the refined phase list")
        standard_record = {
            "phase_name": standard_name,
            "theoretical_weight_fraction": known_standard_fraction,
            "theoretical_weight_fraction_percent": known_standard_fraction * 100.0,
            "theoretical_weight_fraction_esd": known_standard_esd,
        }

    if method != "rietveld":
        status = "BLOCKED"
        warnings.append(
            f"{method} intensities are not treated as validated Rietveld phase scale factors; quantitative weight fractions are not reported."
        )
    elif not valid_weights or total <= 0:
        status = "BLOCKED"
        warnings.append("GSAS-II did not return refined phase mass fractions; QPA cannot be calculated.")
    else:
        # GSAS-II mass fractions normally sum to one. Normalize defensively and
        # report percentages consistently to downstream consumers.
        for item in normalized:
            raw = item["weight_fraction_raw"]
            esd_raw = item["weight_fraction_esd_raw"]
            crystal_fraction = None if raw is None else raw / total
            esd_fraction = None if esd_raw is None else esd_raw / total
            rows.append({
                "phase_name": item["phase_name"],
                "weight_fraction": None if crystal_fraction is None else crystal_fraction * 100.0,
                "weight_fraction_esd": None if esd_fraction is None else esd_fraction * 100.0,
                "cif_sha256": item["cif_sha256"],
                "space_group": item["space_group"],
                "normalization_basis": normalization_basis,
                "absolute_weight_fraction": None,
                "absolute_weight_fraction_esd": None,
                "is_internal_standard": False,
            })

        if internal_standard is not None:
            standard_row = next((row for row in rows if row["phase_name"] == standard_name), None)
            if standard_row is None:
                raise ValueError("internal standard did not yield a valid refined crystalline fraction")
            standard_crystal_fraction = standard_row["weight_fraction"] / 100.0
            if standard_crystal_fraction <= 0:
                raise ValueError("refined internal-standard fraction must be positive")
            crystalline_total = known_standard_fraction / standard_crystal_fraction
            if crystalline_total > 1.0 + 1e-9:
                raise ValueError("internal-standard result implies negative amorphous content; check spike amount and refinement")
            crystalline_total = min(crystalline_total, 1.0)
            amorphous_fraction = max(0.0, 1.0 - crystalline_total)
            standard_esd_pct = standard_row.get("weight_fraction_esd")
            sigma_standard = 0.0 if standard_esd_pct is None else standard_esd_pct / 100.0
            sigma_known = 0.0 if known_standard_esd is None else known_standard_esd
            sigma_crystalline_total = math.sqrt(
                (sigma_known / standard_crystal_fraction) ** 2
                + (known_standard_fraction * sigma_standard / (standard_crystal_fraction**2)) ** 2
            )
            for row in rows:
                crystal_fraction = row["weight_fraction"] / 100.0
                row["absolute_weight_fraction"] = crystal_fraction * crystalline_total * 100.0
                if row["phase_name"] == standard_name:
                    # The standard's absolute content is fixed by the weighed spike.
                    row["absolute_weight_fraction"] = known_standard_fraction * 100.0
                    row["absolute_weight_fraction_esd"] = (
                        None if known_standard_esd is None else known_standard_esd * 100.0
                    )
                    row["is_internal_standard"] = True
                    row["normalization_basis"] = "internal_standard_absolute"
                    continue
                row_esd_pct = row.get("weight_fraction_esd")
                sigma_phase = 0.0 if row_esd_pct is None else row_esd_pct / 100.0
                sigma_absolute = math.sqrt(
                    (crystalline_total * sigma_phase) ** 2
                    + (crystal_fraction * sigma_crystalline_total) ** 2
                )
                row["absolute_weight_fraction_esd"] = sigma_absolute * 100.0
                row["normalization_basis"] = "internal_standard_absolute"
                row["is_internal_standard"] = row["phase_name"] == standard_name
            standard_phase = next(item for item in normalized if item["phase_name"] == standard_name)
            internal_standard_artifact = {
                "path": standard_phase["cif_path"],
                "sha256": standard_phase["cif_sha256"],
            }
            normalization_basis = "internal_standard_absolute"
            amorphous_assessed = True
            standard_record.update({
                "refined_crystalline_weight_fraction": standard_crystal_fraction,
                "estimated_crystalline_total_fraction": crystalline_total,
            })
            warnings.append(
                "Absolute crystalline fractions and amorphous content use the known internal-standard mass fraction; propagated ESD assumes unavailable phase-fraction covariances are zero."
            )

    with csv_path.open("x", newline="", encoding="utf-8") as stream:
        fields = [
            "phase_name", "weight_fraction", "weight_fraction_esd", "absolute_weight_fraction",
            "absolute_weight_fraction_esd", "cif_sha256", "space_group", "normalization_basis",
            "is_internal_standard",
        ]
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    report = {
        "schema_version": "1.0.0",
        "operation": "xrd.quantitative_phase_analysis",
        "status": status,
        "method": method,
        "normalization_basis": normalization_basis,
        "amorphous_content_assessed": amorphous_assessed,
        "amorphous_weight_fraction": amorphous_fraction,
        "internal_standard": standard_record,
        "internal_standard_artifact": internal_standard_artifact,
        "phases": rows,
        "phase_fractions_csv": csv_path.name,
        "warnings": warnings,
        "limitations": [
            "Without a known internal standard, phase fractions are normalized within the crystalline phase set only and cannot quantify amorphous content.",
            "Uncertainty propagation for internal-standard absolute fractions assumes zero covariance when the full covariance matrix is unavailable.",
        ],
    }
    with json_path.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")
    return report
