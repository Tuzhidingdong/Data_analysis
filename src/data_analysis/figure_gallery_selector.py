"""Headless, deterministic selection of reusable scientific figure references."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
from typing import Any, Sequence


_WONG_PALETTE = [
    "#E69F00", "#56B4E9", "#009E73", "#F0E442",
    "#0072B2", "#D55E00", "#CC79A7", "#000000",
]
_NATURE_SOFT_PALETTE = [
    "#4C78A8", "#F58518", "#54A24B", "#E45756",
    "#72B7B2", "#B279A2", "#FF9DA6", "#9D755D",
]
_GRID_RECIPES: dict[int, dict[str, Any]] = {
    1: {"nrows": 1, "ncols": 1, "spans": [[0, 0, 1]], "aspect_ratio": 1.25},
    2: {"nrows": 1, "ncols": 2, "spans": [[0, 0, 1], [0, 1, 2]], "aspect_ratio": 2.15},
    3: {"nrows": 1, "ncols": 3, "spans": [[0, 0, 1], [0, 1, 2], [0, 2, 3]], "aspect_ratio": 2.7},
    4: {
        "nrows": 2, "ncols": 2,
        "spans": [[0, 0, 1], [0, 1, 2], [1, 0, 1], [1, 1, 2]],
        "aspect_ratio": 1.25,
    },
    5: {
        "nrows": 2, "ncols": 6,
        "spans": [[0, 0, 2], [0, 2, 4], [0, 4, 6], [1, 0, 3], [1, 3, 6]],
        "aspect_ratio": 1.6,
    },
    6: {
        "nrows": 2, "ncols": 3,
        "spans": [[0, 0, 1], [0, 1, 2], [0, 2, 3], [1, 0, 1], [1, 1, 2], [1, 2, 3]],
        "aspect_ratio": 1.6,
    },
}


def _normalise(value: Any) -> str:
    text = str(value or "").strip().casefold()
    text = re.sub(r"[\s\-]+", "_", text)
    text = re.sub(r"_(?:plot|chart|figure)$", "", text)
    return text


def _string_values(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, dict):
        return [str(item) for item in value.values() if isinstance(item, (str, int, float))]
    if isinstance(value, (list, tuple, set)):
        return [str(item) for item in value if isinstance(item, (str, int, float))]
    return []


def _candidate_chart_types(candidate: dict[str, Any]) -> set[str]:
    values: list[str] = []
    for key in ("plot_type", "chart_type", "chart_types", "plot_types", "type_tags"):
        values.extend(_string_values(candidate.get(key)))
    tags = candidate.get("tags")
    if isinstance(tags, dict):
        for key in ("plot_type", "chart_type", "plot_types", "chart_types"):
            values.extend(_string_values(tags.get(key)))
    elif isinstance(tags, (list, tuple)):
        values.extend(_string_values(tags))
    return {_normalise(value) for value in values if _normalise(value)}


def _candidate_panel_count(candidate: dict[str, Any]) -> int | None:
    for key in ("panel_count", "num_panels", "n_panels", "panels"):
        value = candidate.get(key)
        if isinstance(value, bool):
            continue
        if isinstance(value, int) and value > 0:
            return value
    hint = candidate.get("layout_hint")
    if isinstance(hint, dict):
        value = hint.get("panel_count")
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            return value
    return None


def _candidate_style_tags(candidate: dict[str, Any]) -> set[str]:
    values: list[str] = []
    for key in ("journal_style", "style", "journal", "styles", "style_tags"):
        value = candidate.get(key)
        if isinstance(value, dict):
            values.extend(_string_values(value.get("journal_style")))
            values.extend(_string_values(value.get("name")))
        else:
            values.extend(_string_values(value))
    return {_normalise(value) for value in values if _normalise(value)}


def _resolve_code_path(candidate: dict[str, Any], root: Path) -> Path | None:
    raw: Any = None
    for key in ("code_path", "script_path", "source_path", "matplotlib_source", "source_file"):
        if candidate.get(key):
            raw = candidate[key]
            break
    if isinstance(raw, dict):
        raw = raw.get("path") or raw.get("file")
    if not isinstance(raw, str) or not raw.strip():
        return None
    raw_path = Path(raw.replace("\\", "/")).expanduser()
    try:
        resolved_root = root.resolve()
        resolved_path = raw_path.resolve() if raw_path.is_absolute() else (resolved_root / raw_path).resolve()
        resolved_path.relative_to(resolved_root)
    except (OSError, RuntimeError, ValueError):
        return None
    if not resolved_path.is_file() or resolved_path.suffix.casefold() not in {".py", ".ipynb"}:
        return None
    try:
        source = resolved_path.read_text(encoding="utf-8", errors="ignore").casefold()
    except OSError:
        return None
    if not any(token in source for token in ("matplotlib", "pyplot", "plt.")):
        return None
    return resolved_path


def _records_from_index(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if not isinstance(payload, dict):
        return []
    for key in ("results", "candidates", "items", "entries", "references"):
        value = payload.get(key)
        if isinstance(value, list):
            return [item for item in value if isinstance(item, dict)]
    for key in ("data", "index", "candidate_index"):
        value = payload.get(key)
        if isinstance(value, (dict, list)):
            records = _records_from_index(value)
            if records:
                return records
    return []


def _gallery_roots(gallery_root: str | Path | None) -> list[Path]:
    if gallery_root is not None:
        return [Path(gallery_root).expanduser()]
    roots = []
    for key in ("AGENT_FIGURE_GALLERY_ROOT", "DRAWING_KB_ROOT"):
        value = os.environ.get(key)
        if value and value.strip():
            roots.append(Path(value).expanduser())
    return roots


def _builtin_reference(chart_types: Sequence[str], panel_count: int, journal_style: str) -> dict[str, Any]:
    if panel_count in _GRID_RECIPES:
        recipe = _GRID_RECIPES[panel_count]
    else:
        ncols = 3
        nrows = (panel_count + ncols - 1) // ncols
        recipe = {
            "nrows": nrows,
            "ncols": ncols,
            "spans": [
                [row, col, col + 1]
                for row in range(nrows)
                for col in range(min(ncols, panel_count - row * ncols))
            ],
            "aspect_ratio": max(1.0, 1.35 * ncols / nrows),
        }
    normalised_types = sorted({_normalise(item) for item in chart_types if _normalise(item)})
    style = _normalise(journal_style) or "nature"
    palette_family = "nature_soft" if "nature" in style else "wong"
    colours = _NATURE_SOFT_PALETTE if palette_family == "nature_soft" else _WONG_PALETTE
    layout_hint = {
        "mode": "grid_spec",
        "grid_spec": {
            "nrows": recipe["nrows"],
            "ncols": recipe["ncols"],
            "spans": [list(span) for span in recipe["spans"]],
        },
        "aspect_ratio": recipe["aspect_ratio"],
        "legend_strategy": "shared_if_semantically_identical_else_local",
        "chart_types": normalised_types,
    }
    return {
        "source": "builtin_recipe",
        "selected_id": f"builtin:{style}:panels-{panel_count}",
        "layout_hint": layout_hint,
        "palette_hint": {"family": palette_family, "colors": list(colours)},
        "code_path": None,
        "score": 0.0,
    }


def select_gallery_reference(
    *,
    chart_types: Sequence[str],
    panel_count: int = 1,
    journal_style: str = "nature",
    gallery_root: str | Path | None = None,
) -> dict[str, Any]:
    """Select the best local reference without launching a browser or contacting a service.

    Candidate ranking weights chart-type overlap most heavily (0.55), followed
    by panel-count fit (0.20), a usable in-root Matplotlib source (0.15), and
    journal-style fit (0.10). Ties are resolved by stable candidate ID.
    """
    if isinstance(panel_count, bool) or not isinstance(panel_count, int) or panel_count < 1:
        raise ValueError("panel_count must be a positive integer")
    requested = {_normalise(item) for item in chart_types if _normalise(item)}
    requested_style = _normalise(journal_style) or "nature"

    for root in _gallery_roots(gallery_root):
        index_path = root / "data" / "reference_candidate_index.json"
        try:
            payload = json.loads(index_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeError):
            continue
        records = _records_from_index(payload)
        if not records:
            continue

        ranked: list[tuple[float, str, dict[str, Any], Path | None]] = []
        for candidate in records:
            candidate_types = _candidate_chart_types(candidate)
            type_score = (
                len(requested & candidate_types) / len(requested)
                if requested else 0.0
            )
            candidate_panels = _candidate_panel_count(candidate)
            panel_score = (
                1.0 if candidate_panels == panel_count
                else 0.0 if candidate_panels is not None
                else 0.35
            )
            code_path = _resolve_code_path(candidate, root)
            code_score = 1.0 if code_path is not None else 0.0
            styles = _candidate_style_tags(candidate)
            style_score = 1.0 if requested_style in styles else 0.0
            score = (
                0.55 * type_score
                + 0.20 * panel_score
                + 0.15 * code_score
                + 0.10 * style_score
            )
            candidate_id = str(
                candidate.get("candidate_id")
                or candidate.get("selected_id")
                or candidate.get("id")
                or ""
            )
            ranked.append((round(score, 8), candidate_id, candidate, code_path))

        if not ranked:
            continue
        ranked.sort(key=lambda row: (-row[0], row[1]))
        score, candidate_id, candidate, code_path = ranked[0]
        if not candidate_id:
            candidate_id = f"candidate:{score:.8f}"
        layout_hint = candidate.get("layout_hint")
        if not isinstance(layout_hint, (dict, str)):
            layout_hint = candidate.get("layout") or candidate.get("layout_template")
        if layout_hint is None:
            layout_hint = {
                "mode": "grid_spec",
                "panel_count": panel_count,
                "legend_strategy": "shared_if_semantically_identical_else_local",
            }
        elif isinstance(layout_hint, str):
            layout_hint = {"template": layout_hint}
        palette_hint = candidate.get("palette_hint") or candidate.get("palette")
        if palette_hint is None:
            palette_hint = {
                "family": "nature_soft" if "nature" in requested_style else "wong",
                "colors": list(_NATURE_SOFT_PALETTE if "nature" in requested_style else _WONG_PALETTE),
            }
        return {
            "source": "agent_figure_gallery",
            "selected_id": candidate_id,
            "layout_hint": layout_hint,
            "palette_hint": palette_hint,
            "code_path": str(code_path) if code_path is not None else None,
            "score": score,
        }

    return _builtin_reference(chart_types, panel_count, journal_style)
