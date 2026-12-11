"""Publication-grade plotting operators for DFT catalyst/electronic-structure comparisons.

The module deliberately accepts explicit, already-normalized scientific data. It does
not infer systems, descriptor identities, energy references, axis units, or DAG edges.
"""
from __future__ import annotations

import csv
import importlib
import inspect
import json
import math
import textwrap
import uuid
from collections import defaultdict, deque
from pathlib import Path
from typing import Any, Mapping, Sequence

OPERATION_VERSION = "1.0.0"
VISUAL_QA_SCHEMA = "visual_qa_report.v1.0.0"
BOHR_TO_ANGSTROM = 0.529177210903
_REQUIRED_DPI = 300
_SEMANTIC_LABEL_KEYS = (
    "bond_label", "metric_label", "descriptor_label", "observable_label",
    "property_label", "semantic_label",
)


def _finite_float(value: Any, name: str) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{name} must be a finite number") from exc
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite; None/NaN/Inf are rejected")
    return result


def _nonempty_text(value: Any, name: str) -> str:
    if value is None or not str(value).strip():
        raise ValueError(f"{name} must be an explicit non-empty label")
    return str(value).strip()


def _unique_labels(values: Sequence[Any], name: str) -> list[str]:
    if isinstance(values, (str, bytes)) or not values:
        raise ValueError(f"{name} must be a non-empty sequence of labels")
    labels = [_nonempty_text(item, f"{name}[{index}]") for index, item in enumerate(values)]
    if len(set(labels)) != len(labels):
        raise ValueError(f"{name} must not contain duplicate labels")
    return labels


def _requires_semantic_label(record: Mapping[str, Any]) -> bool:
    category = str(record.get("category", "")).strip().lower().replace("-", "_").replace(" ", "_")
    kind = str(record.get("data_kind", record.get("descriptor_type", ""))).strip().lower()
    tokens = ("bond", "mayer", "fuzzy", "cohp", "descriptor", "charge_transfer", "bond_order")
    return any(token in category or token in kind for token in tokens)


def _semantic_label(record: Mapping[str, Any], index: int) -> str | None:
    present = [
        _nonempty_text(record[key], f"records[{index}].{key}")
        for key in _SEMANTIC_LABEL_KEYS
        if key in record
    ]
    if _requires_semantic_label(record) and not present:
        raise ValueError(
            f"records[{index}] is bond/descriptor data and requires an explicit semantic label "
            f"({', '.join(_SEMANTIC_LABEL_KEYS)})"
        )
    if present and len(set(present)) > 1:
        raise ValueError(f"records[{index}] contains conflicting semantic labels: {present}")
    return present[0] if present else None


def assert_comparison_completeness(
    records: Sequence[Mapping[str, Any]],
    *,
    expected_systems: Sequence[str],
    expected_categories: Sequence[str],
    system_key: str = "system",
    category_key: str = "category",
    value_key: str = "value",
) -> dict[str, Any]:
    """Fail closed unless every expected system/category pair occurs exactly once."""
    systems = _unique_labels(expected_systems, "expected_systems")
    categories = _unique_labels(expected_categories, "expected_categories")
    if not isinstance(records, Sequence) or isinstance(records, (str, bytes)) or not records:
        raise ValueError("records must be a non-empty sequence of mapping records")

    expected_pairs = {(system, category) for system in systems for category in categories}
    observed: dict[tuple[str, str], int] = defaultdict(int)
    normalized: list[dict[str, Any]] = []
    for index, record in enumerate(records):
        if not isinstance(record, Mapping):
            raise ValueError(f"records[{index}] must be a mapping")
        if system_key not in record or category_key not in record or value_key not in record:
            raise ValueError(
                f"records[{index}] must contain {system_key!r}, {category_key!r}, and {value_key!r}"
            )
        system = _nonempty_text(record[system_key], f"records[{index}].{system_key}")
        category = _nonempty_text(record[category_key], f"records[{index}].{category_key}")
        value = _finite_float(record[value_key], f"records[{index}].{value_key}")
        pair = (system, category)
        if pair not in expected_pairs:
            raise ValueError(f"unexpected comparison pair {pair!r}; expected only the declared Cartesian set")
        observed[pair] += 1
        if observed[pair] > 1:
            raise ValueError(f"duplicate comparison pair {pair!r}; exactly one record is required")
        semantic_label = _semantic_label(record, index)
        normalized.append({
            **dict(record),
            system_key: system,
            category_key: category,
            value_key: value,
            "_semantic_label": semantic_label,
        })

    missing = sorted(expected_pairs.difference(observed))
    if missing:
        raise ValueError(f"comparison data is incomplete; missing system/category pairs: {missing}")
    return {
        "passed": True,
        "expected_systems": systems,
        "expected_categories": categories,
        "record_count": len(normalized),
        "records": normalized,
    }


def _matplotlib():
    try:
        import matplotlib
        matplotlib.use("Agg", force=True)
        import matplotlib.pyplot as plt
        from matplotlib.lines import Line2D
    except ImportError as exc:
        raise RuntimeError(
            "DFT publication plotting requires the plotting extra (matplotlib and numpy)"
        ) from exc
    return plt, Line2D


def _output_directory(
    *, output_dir: str | Path | None, project_root: str | Path | None, operation: str
) -> Path:
    if output_dir is not None:
        target = Path(output_dir).expanduser()
    elif project_root is not None:
        target = (
            Path(project_root).expanduser()
            / "data" / "derived" / "dft_publication_plots" / operation
            / uuid.uuid4().hex[:12]
        )
    else:
        raise ValueError("supply output_dir or project_root for publication-plot outputs")
    target.mkdir(parents=True, exist_ok=True)
    return target.resolve()


def _write_csv(path: Path, rows: Sequence[Mapping[str, Any]], fieldnames: Sequence[str]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(fieldnames), extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def _annotation_collision_count(fig: Any) -> int:
    """Count overlapping explicitly placed Axes.text/annotation labels, not tick labels."""
    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    collisions = 0
    for ax in fig.axes:
        boxes = []
        for artist in ax.texts:
            if not artist.get_visible() or not artist.get_text().strip():
                continue
            try:
                box = artist.get_window_extent(renderer=renderer).expanded(0.98, 0.92)
            except Exception:
                continue
            if box.width > 0 and box.height > 0:
                boxes.append(box)
        for index, first in enumerate(boxes):
            for second in boxes[index + 1:]:
                overlap_width = min(first.x1, second.x1) - max(first.x0, second.x0)
                overlap_height = min(first.y1, second.y1) - max(first.y0, second.y0)
                if overlap_width > 2.0 and overlap_height > 2.0:
                    collisions += 1
    return collisions


def _compat_visual_qa(
    fig: Any, *, png_path: Path, pdf_path: Path, csv_path: Path, dpi: int
) -> dict[str, Any]:
    """Compatibility implementation of the PR-D1 visual_qa_report.v1.0.0 contract."""
    from matplotlib.text import Text

    fig.canvas.draw()
    renderer = fig.canvas.get_renderer()
    canvas = fig.bbox
    texts: list[dict[str, Any]] = []
    seen: set[int] = set()
    try:
        artists = fig.findobj(match=lambda artist: isinstance(artist, Text))
    except Exception:
        artists = []
    for artist in artists:
        if id(artist) in seen:
            continue
        seen.add(id(artist))
        try:
            if not artist.get_visible() or not str(artist.get_text()).strip():
                continue
            alpha = artist.get_alpha()
            if alpha is not None and float(alpha) <= 0:
                continue
            bbox = artist.get_window_extent(renderer=renderer)
            if bbox is None or bbox.width <= 0 or bbox.height <= 0:
                continue
            texts.append({
                "artist": artist,
                "element_id": f"text_{len(texts) + 1:04d}",
                "text": str(artist.get_text()),
                "font_size_pt": float(artist.get_fontsize()),
                "bbox": bbox,
            })
        except (AttributeError, TypeError, ValueError):
            continue

    legends = []
    for legend in list(getattr(fig, "legends", [])) + [
        ax.get_legend() for ax in fig.axes if ax.get_legend() is not None
    ]:
        if legend is not None and all(id(legend) != id(item) for item in legends):
            legends.append(legend)
    legend_records = []
    for index, legend in enumerate(legends, start=1):
        if not legend.get_visible():
            continue
        bbox = legend.get_window_extent(renderer=renderer)
        owned = {id(item) for item in legend.get_texts()}
        title_artist = legend.get_title()
        if title_artist is not None:
            owned.add(id(title_artist))
        legend_records.append({
            "element_id": f"legend_{index:04d}",
            "bbox": bbox,
            "owned_text_ids": owned,
        })

    def overlap(first: Any, second: Any) -> tuple[float, float]:
        width = max(0.0, min(float(first.x1), float(second.x1)) -
                    max(float(first.x0), float(second.x0)))
        height = max(0.0, min(float(first.y1), float(second.y1)) -
                     max(float(first.y0), float(second.y0)))
        area = width * height
        union = max(0.0, first.width * first.height) + max(
            0.0, second.width * second.height
        ) - area
        return area, area / union if union > 0 else 0.0

    def collision(first: Mapping[str, Any], second: Mapping[str, Any],
                  area: float, iou: float) -> dict[str, Any]:
        return {
            "elements": [
                {"element_id": first["element_id"], "text": first.get("text")},
                {"element_id": second["element_id"], "text": second.get("text")},
            ],
            "intersection_area_px2": round(area, 3),
            "iou": round(iou, 6),
        }

    legend_collisions = []
    for legend in legend_records:
        for record in texts:
            if id(record["artist"]) in legend["owned_text_ids"]:
                continue
            area, iou = overlap(legend["bbox"], record["bbox"])
            if iou > 0 or area > 2.0:
                legend_collisions.append(collision(legend, record, area, iou))

    text_collisions = []
    for index, first in enumerate(texts):
        for second in texts[index + 1:]:
            area, iou = overlap(first["bbox"], second["bbox"])
            if iou > 0 or area > 2.0:
                text_collisions.append(collision(first, second, area, iou))

    decorated_ids: set[int] = set()
    geometry_records: list[dict[str, Any]] = []
    for axis_index, ax in enumerate(fig.axes):
        for axis in (ax.xaxis, ax.yaxis):
            decorated_ids.add(id(axis.label))
            try:
                decorated_ids.update(id(item) for item in axis.get_ticklabels(which="both"))
            except (AttributeError, TypeError, ValueError):
                pass
        for spine_name, spine in ax.spines.items():
            if spine.get_visible():
                try:
                    geometry_records.append({
                        "element_id": f"axis_{axis_index}_spine_{spine_name}",
                        "bbox": spine.get_window_extent(renderer=renderer),
                    })
                except Exception:
                    pass
        for dimension, axis in (("x", ax.xaxis), ("y", ax.yaxis)):
            try:
                ticks = [*axis.get_major_ticks(), *axis.get_minor_ticks()]
            except Exception:
                ticks = []
            for tick_index, tick in enumerate(ticks):
                for line_name in ("tick1line", "tick2line"):
                    line = getattr(tick, line_name, None)
                    if line is None or not line.get_visible():
                        continue
                    try:
                        geometry_records.append({
                            "element_id": (
                                f"axis_{axis_index}_{dimension}_tick_{tick_index}_{line_name}"
                            ),
                            "bbox": line.get_window_extent(renderer=renderer),
                        })
                    except Exception:
                        pass

    axis_collisions = []
    for record in texts:
        if id(record["artist"]) in decorated_ids:
            continue
        for decoration in texts:
            if id(decoration["artist"]) not in decorated_ids:
                continue
            area, iou = overlap(record["bbox"], decoration["bbox"])
            if iou > 0 or area > 2.0:
                axis_collisions.append(collision(record, decoration, area, iou))
        for geometry in geometry_records:
            area, iou = overlap(record["bbox"], geometry["bbox"])
            if iou > 0 or area > 2.0:
                axis_collisions.append(collision(record, geometry, area, iou))

    clipping_items = []
    def collect_clipping(element_id: str, bbox: Any, kind: str, text: str | None = None) -> None:
        overflow = {
            "left": max(0.0, float(canvas.x0 - bbox.x0)),
            "bottom": max(0.0, float(canvas.y0 - bbox.y0)),
            "right": max(0.0, float(bbox.x1 - canvas.x1)),
            "top": max(0.0, float(bbox.y1 - canvas.y1)),
        }
        exceeded = {key: round(value, 3) for key, value in overflow.items() if value > 1.0}
        if exceeded:
            clipping_items.append({
                "element_id": element_id, "kind": kind, "text": text,
                "overflow_px": exceeded, "tolerance_px": 1.0,
            })

    for record in texts:
        collect_clipping(record["element_id"], record["bbox"], "text", record["text"])
    for record in legend_records:
        collect_clipping(record["element_id"], record["bbox"], "legend")
    for index, colorbar in enumerate(getattr(fig, "colorbars", []), start=1):
        colorbar_ax = getattr(colorbar, "ax", None)
        if colorbar_ax is not None and colorbar_ax.get_visible():
            collect_clipping(
                f"colorbar_{index:04d}",
                colorbar_ax.get_window_extent(renderer=renderer),
                "colorbar",
            )

    min_font_size = 7.0
    font_failures = [
        {
            "element_id": item["element_id"], "text": item["text"],
            "font_size_pt": item["font_size_pt"],
            "minimum_font_size_pt": min_font_size,
        }
        for item in texts if item["font_size_pt"] + 1e-9 < min_font_size
    ]

    dpi_details: dict[str, Any] = {
        "path": str(png_path), "minimum_dpi": float(dpi),
        "pixel_width": None, "pixel_height": None, "embedded_dpi": None,
        "effective_ppi": None, "expected_minimum_pixel_width": None,
        "expected_minimum_pixel_height": None,
    }
    dpi_failure = None
    try:
        from PIL import Image
        with Image.open(png_path) as image:
            pixel_width, pixel_height = image.size
            embedded_dpi = image.info.get("dpi")
        width_in, height_in = (float(value) for value in fig.get_size_inches())
        expected_width = int(math.floor(width_in * float(dpi) + 1e-9))
        expected_height = int(math.floor(height_in * float(dpi) + 1e-9))
        effective_ppi = min(pixel_width / width_in, pixel_height / height_in)
        dpi_details.update({
            "pixel_width": pixel_width, "pixel_height": pixel_height,
            "embedded_dpi": list(embedded_dpi) if embedded_dpi else None,
            "effective_ppi": round(effective_ppi, 4),
            "expected_minimum_pixel_width": expected_width,
            "expected_minimum_pixel_height": expected_height,
            "figure_width_in": width_in, "figure_height_in": height_in,
            "file_size_bytes": png_path.stat().st_size,
        })
        dpi_ok = (
            embedded_dpi is not None and len(embedded_dpi) >= 2
            and min(float(item) for item in embedded_dpi[:2]) >= float(dpi) - 0.1
            and pixel_width >= expected_width and pixel_height >= expected_height
        )
        if not dpi_ok:
            dpi_failure = (
                f"PNG does not meet {dpi:g} DPI: embedded DPI={embedded_dpi}, "
                f"pixels={pixel_width}x{pixel_height}, required at least "
                f"{expected_width}x{expected_height}."
            )
    except (ImportError, OSError, ValueError, TypeError) as exc:
        dpi_failure = f"Could not validate PNG resolution: {exc}"

    vector_ok = pdf_path.suffix.lower() == ".pdf" and pdf_path.is_file() and pdf_path.stat().st_size > 0
    checks = [
        {
            "id": "legend_text_overlap",
            "status": "FAIL" if legend_collisions else "PASS",
            "message": "Legend bounding boxes overlap unrelated visible text or annotations."
            if legend_collisions else "No legend text overlap detected.",
            "count": len(legend_collisions), "items": legend_collisions,
        },
        {
            "id": "text_text_overlap",
            "status": "FAIL" if text_collisions else "PASS",
            "message": "Visible text, labels, and annotation bounding boxes overlap."
            if text_collisions else "No text text overlap detected.",
            "count": len(text_collisions), "items": text_collisions,
        },
        {
            "id": "text_axis_overlap",
            "status": "FAIL" if axis_collisions else "PASS",
            "message": "Interior text overlaps axis decorations."
            if axis_collisions else "No text axis overlap detected.",
            "count": len(axis_collisions), "items": axis_collisions,
        },
        {
            "id": "canvas_clipping",
            "status": "FAIL" if clipping_items else "PASS",
            "message": "Visible text or legends exceed the canvas."
            if clipping_items else "No canvas clipping detected.",
            "count": len(clipping_items), "items": clipping_items,
        },
        {
            "id": "min_font_size",
            "status": "FAIL" if font_failures else "PASS",
            "message": f"{len(font_failures)} visible text element(s) are below {min_font_size:g} pt."
            if font_failures else f"All {len(texts)} visible text elements meet {min_font_size:g} pt.",
            "minimum_font_size_pt": min_font_size,
            "checked_text_count": len(texts), "count": len(font_failures),
            "items": font_failures,
        },
        {
            "id": "min_dpi",
            "status": "FAIL" if dpi_failure else "PASS",
            "message": dpi_failure or f"PNG meets the minimum {dpi:g} DPI and pixel dimensions.",
            **dpi_details,
        },
        {
            "id": "vector_companion",
            "status": "PASS" if vector_ok else "FAIL",
            "message": "A non-empty PDF/SVG vector companion exists."
            if vector_ok else "Vector companion must be an existing, non-empty .pdf or .svg file.",
            "path": str(pdf_path), "extension_valid": pdf_path.suffix.lower() == ".pdf",
            "exists": pdf_path.is_file(), "non_empty": pdf_path.is_file() and pdf_path.stat().st_size > 0,
            "size_bytes": pdf_path.stat().st_size if pdf_path.is_file() else 0,
        },
    ]
    collision_count = len(legend_collisions) + len(text_collisions) + len(axis_collisions)
    clipping_count = len(clipping_items)
    failure_ids = [item["id"] for item in checks if item["status"] == "FAIL"]
    passed = not failure_ids
    return {
        "schema": VISUAL_QA_SCHEMA,
        "schema_version": "1.0.0",
        "passed": passed,
        "status": "PASS" if passed else "FAIL",
        "strict": True,
        "thresholds": {
            "minimum_dpi": float(dpi),
            "minimum_font_size_pt": min_font_size,
            "canvas_tolerance_px": 1.0,
            "text_overlap_iou": 0.0,
            "text_overlap_area_px2": 2.0,
        },
        "summary": {
            "check_count": len(checks),
            "pass_count": sum(item["status"] == "PASS" for item in checks),
            "warning_count": 0,
            "failure_count": sum(item["status"] == "FAIL" for item in checks),
            "collision_count": collision_count,
            "clipping_count": clipping_count,
            "failure_ids": failure_ids,
        },
        "checks": checks,
    }

def _run_visual_qa_gate(
    fig: Any, *, png_path: Path, pdf_path: Path, csv_path: Path,
    qa_path: Path, dpi: int,
) -> dict[str, Any]:
    """Use PR-D1's exact v1.0.0 gate/report contract when it is installed."""
    try:
        preflight = importlib.import_module(".figure_preflight", package=__package__)
        gate = getattr(preflight, "run_visual_qa_gate", None)
    except (ImportError, AttributeError):
        gate = None
    if not callable(gate):
        return _compat_visual_qa(
            fig, png_path=png_path, pdf_path=pdf_path, csv_path=csv_path, dpi=dpi
        )

    context = {
        "fig": fig,
        "png_path": png_path,
        "vector_path": pdf_path,
        "min_dpi": dpi,
        "strict": True,
        "report_path": qa_path,
    }
    try:
        signature = inspect.signature(gate)
        accepts_kwargs = any(
            parameter.kind == inspect.Parameter.VAR_KEYWORD
            for parameter in signature.parameters.values()
        )
        kwargs = context if accepts_kwargs else {
            name: context[name] for name in signature.parameters if name in context
        }
        missing = [
            name for name, parameter in signature.parameters.items()
            if parameter.default is inspect.Parameter.empty
            and parameter.kind in (
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
                inspect.Parameter.KEYWORD_ONLY,
            )
            and name not in kwargs
        ]
        if missing:
            raise TypeError(f"unsupported required PR-D1 gate parameters: {missing}")
        raw = gate(**kwargs)
        if not isinstance(raw, Mapping):
            raise TypeError("run_visual_qa_gate must return a mapping report")
        report = dict(raw)
        if report.get("schema") != VISUAL_QA_SCHEMA or report.get("schema_version") != "1.0.0":
            raise ValueError("PR-D1 run_visual_qa_gate returned an incompatible report schema")
        return report
    except Exception as exc:
        exception_report = getattr(exc, "report", None)
        if isinstance(exception_report, Mapping):
            return dict(exception_report)
        failure = {
            "id": "visual_qa_gate_execution",
            "status": "FAIL",
            "message": f"PR-D1 visual QA gate could not be executed: {type(exc).__name__}: {exc}",
        }
        return {
            "schema": VISUAL_QA_SCHEMA,
            "schema_version": "1.0.0",
            "passed": False,
            "status": "FAIL",
            "strict": True,
            "thresholds": {
                "minimum_dpi": float(dpi),
                "minimum_font_size_pt": 7.0,
                "canvas_tolerance_px": 1.0,
                "text_overlap_iou": 0.0,
                "text_overlap_area_px2": 2.0,
            },
            "summary": {
                "check_count": 1, "pass_count": 0, "warning_count": 0,
                "failure_count": 1, "collision_count": 0, "clipping_count": 0,
                "failure_ids": ["visual_qa_gate_execution"],
            },
            "checks": [failure],
        }

def _export_figure(
    fig: Any, *, output_dir: Path, basename: str, rows: Sequence[Mapping[str, Any]],
    fieldnames: Sequence[str], diagnostics: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    png_path = output_dir / f"{basename}.png"
    pdf_path = output_dir / f"{basename}.pdf"
    csv_path = output_dir / f"{basename}_source_data.csv"
    qa_path = output_dir / "visual_qa_report.json"
    _write_csv(csv_path, rows, fieldnames)
    fig.savefig(png_path, dpi=_REQUIRED_DPI, format="png")
    fig.savefig(pdf_path, format="pdf")
    qa = _run_visual_qa_gate(
        fig, png_path=png_path, pdf_path=pdf_path, csv_path=csv_path,
        qa_path=qa_path, dpi=_REQUIRED_DPI,
    )
    qa_path.write_text(
        json.dumps(qa, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    return {
        "status": "completed" if qa["passed"] else "visual_qa_failed",
        "operation_version": OPERATION_VERSION,
        "outputs": {
            "png": str(png_path), "pdf": str(pdf_path),
            "source_data_csv": str(csv_path), "visual_qa_report": str(qa_path),
        },
        "visual_qa_report": qa,
        "plot_diagnostics": dict(diagnostics or {}),
    }


def _validate_dag(nodes: Sequence[Mapping[str, Any]], edges: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    if not isinstance(nodes, Sequence) or not nodes:
        raise ValueError("each reaction-pathway series requires a non-empty nodes list")
    by_id: dict[str, dict[str, Any]] = {}
    for index, node in enumerate(nodes):
        if not isinstance(node, Mapping):
            raise ValueError(f"nodes[{index}] must be a mapping")
        node_id = _nonempty_text(node.get("id"), f"nodes[{index}].id")
        if node_id in by_id:
            raise ValueError(f"duplicate reaction node id {node_id!r}")
        by_id[node_id] = {
            **dict(node),
            "id": node_id,
            "label": _nonempty_text(node.get("label"), f"nodes[{index}].label"),
            "step_x": _finite_float(node.get("step_x"), f"nodes[{index}].step_x"),
            "energy_ev": _finite_float(node.get("energy_ev"), f"nodes[{index}].energy_ev"),
        }
    adjacency: dict[str, list[str]] = {node_id: [] for node_id in by_id}
    indegree = {node_id: 0 for node_id in by_id}
    for index, edge in enumerate(edges):
        if not isinstance(edge, Mapping):
            raise ValueError(f"edges[{index}] must be a mapping")
        source = _nonempty_text(edge.get("source"), f"edges[{index}].source")
        target = _nonempty_text(edge.get("target"), f"edges[{index}].target")
        if source not in by_id or target not in by_id:
            raise ValueError(f"edges[{index}] references an unknown node: {source!r} -> {target!r}")
        if by_id[target]["step_x"] <= by_id[source]["step_x"]:
            raise ValueError(f"reaction edge {source!r}->{target!r} must advance to a larger step_x")
        style = edge.get("branch_style")
        if style not in {"solid", "dashed"}:
            raise ValueError(f"edges[{index}].branch_style must be 'solid' or 'dashed'")
        adjacency[source].append(target)
        indegree[target] += 1
    queue = deque(node_id for node_id, degree in indegree.items() if degree == 0)
    visited = 0
    while queue:
        node_id = queue.popleft()
        visited += 1
        for target in adjacency[node_id]:
            indegree[target] -= 1
            if indegree[target] == 0:
                queue.append(target)
    if visited != len(by_id):
        raise ValueError("reaction-pathway topology must be a directed acyclic graph (DAG)")

    # Competitive products from one intermediate must occupy the same reaction
    # stage. Requiring this explicitly prevents misleading diagonal fan-outs.
    outgoing: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
    for edge in edges:
        outgoing[str(edge["source"])].append(edge)
    for source, branches in outgoing.items():
        if len(branches) < 2:
            continue
        branch_targets = [by_id[str(edge["target"])] for edge in branches]
        target_steps = {round(float(node["step_x"]), 10) for node in branch_targets}
        if len(target_steps) != 1:
            raise ValueError(
                f"competing branches from {source!r} must be aligned at the same step_x; "
                f"received {sorted(target_steps)}"
            )
        for edge in branches:
            if not str(edge.get("branch_label") or "").strip():
                raise ValueError(
                    f"branch edge {source!r}->{edge['target']!r} requires an explicit branch_label"
                )
    return by_id


def _assert_no_edge_crosses_unrelated_plateaus(
    series: Sequence[Mapping[str, Any]], plateau_width: float
) -> int:
    """Reject straight DAG edges that geometrically cross any unrelated state plateau."""
    checked_edges = 0
    all_nodes = [
        (item["system"], node["id"], node)
        for item in series
        for node in item["nodes"].values()
    ]
    for item in series:
        nodes = item["nodes"]
        for edge in item["edges"]:
            source = nodes[str(edge["source"])]
            target = nodes[str(edge["target"])]
            x0 = source["step_x"] + plateau_width / 2.0
            x1 = target["step_x"] - plateau_width / 2.0
            if x1 <= x0:
                raise ValueError(
                    f"reaction edge {item['system']}:{source['id']}->{target['id']} "
                    "has no horizontal routing space between endpoint plateaus"
                )
            y0, y1 = source["energy_ev"], target["energy_ev"]
            slope = (y1 - y0) / (x1 - x0)
            for other_system, other_id, other in all_nodes:
                if other_system == item["system"] and other_id in {source["id"], target["id"]}:
                    continue
                plateau_left = other["step_x"] - plateau_width / 2.0
                plateau_right = other["step_x"] + plateau_width / 2.0
                overlap_left = max(x0, plateau_left)
                overlap_right = min(x1, plateau_right)
                if overlap_right - overlap_left <= 1e-9:
                    continue
                edge_y_left = y0 + slope * (overlap_left - x0)
                edge_y_right = y0 + slope * (overlap_right - x0)
                edge_y_min = min(edge_y_left, edge_y_right)
                edge_y_max = max(edge_y_left, edge_y_right)
                other_energy = float(other["energy_ev"])
                if edge_y_min - 1e-9 <= other_energy <= edge_y_max + 1e-9:
                    raise ValueError(
                        f"reaction edge {item['system']}:{source['id']}->{target['id']} "
                        f"crosses unrelated energy plateau {other_system}:{other_id} "
                        f"(step_x={other['step_x']:g}, energy_ev={other_energy:g}); "
                        "adjust the explicit step_x/branch layout to route around this plateau"
                    )
            checked_edges += 1
    return checked_edges



def _display_line_segments(
    ax: Any, renderer: Any
) -> list[tuple[tuple[float, float], tuple[float, float], float]]:
    """Return rendered Line2D segments and half-stroke tolerances in pixels."""
    segments = []
    for line in ax.lines:
        if not line.get_visible() or float(line.get_linewidth() or 0.0) <= 0.0:
            continue
        if str(line.get_linestyle()).strip().casefold() in {"", "none"}:
            continue
        try:
            path = line.get_path()
            vertices = line.get_transform().transform(path.vertices)
            codes = path.codes
            tolerance = max(
                1.0, float(line.get_linewidth()) * float(renderer.dpi) / 144.0 + 0.5
            )
        except (AttributeError, TypeError, ValueError, OverflowError):
            continue
        previous = None
        for index, point in enumerate(vertices):
            code = codes[index] if codes is not None else None
            if code in {1, 79}:
                previous = None
                continue
            x, y = float(point[0]), float(point[1])
            if not (math.isfinite(x) and math.isfinite(y)):
                previous = None
                continue
            current = (x, y)
            if previous is not None and current != previous:
                segments.append((previous, current, tolerance))
            previous = current
    return segments


def _display_segment_intersects_bbox(
    start: Sequence[float], end: Sequence[float], bbox: Any, tolerance_px: float
) -> bool:
    xmin, xmax = float(bbox.x0)-tolerance_px, float(bbox.x1)+tolerance_px
    ymin, ymax = float(bbox.y0)-tolerance_px, float(bbox.y1)+tolerance_px
    x0, y0 = float(start[0]), float(start[1])
    dx, dy = float(end[0])-x0, float(end[1])-y0
    lower, upper = 0.0, 1.0
    for p, q in ((-dx, x0-xmin), (dx, xmax-x0), (-dy, y0-ymin), (dy, ymax-y0)):
        if abs(p) <= 1.0e-12:
            if q < 0.0:
                return False
            continue
        ratio = q/p
        if p < 0.0:
            lower = max(lower, ratio)
        else:
            upper = min(upper, ratio)
        if lower > upper:
            return False
    return True


def _place_reaction_node_annotations(
    fig: Any, ax: Any, annotations: Sequence[tuple[Any, int]]
) -> None:
    """Place node labels without crossing lines or exchanging vertical ownership."""
    indexed = [
        (index, annotation, 1 if preferred >= 0 else -1, float(annotation.xy[0]), float(annotation.xy[1]))
        for index, (annotation, preferred) in enumerate(annotations)
    ]
    by_step: dict[float, list[tuple[int, Any, int, float, float]]] = {}
    for item in indexed:
        by_step.setdefault(item[3], []).append(item)

    forced_directions: dict[int, int] = {}
    for same_step in by_step.values():
        if len(same_step) < 2:
            continue
        ordered = sorted(same_step, key=lambda item: (item[4], item[0]))
        lowest, highest = ordered[0], ordered[-1]
        # The lower plateau owns the below-side label; the upper plateau owns
        # the above-side label. Never try the opposite side for either extreme.
        if lowest[0] == highest[0]:
            continue
        forced_directions[lowest[0]] = -1
        forced_directions[highest[0]] = 1

    placed_bboxes = []
    for index, annotation, preferred_direction, _step_x, _energy in indexed:
        accepted = False
        allowed_directions = (
            (forced_directions[index],)
            if index in forced_directions
            else (preferred_direction, -preferred_direction)
        )
        horizontal_offsets = [0]
        for offset in (10, 20, 30, 40, 50, 60, 72):
            horizontal_offsets.extend((offset, -offset))
        for direction in allowed_directions:
            for distance in range(18, 103, 6):
                for horizontal_offset in horizontal_offsets:
                    annotation.set_position((horizontal_offset, direction * distance))
                    annotation.set_horizontalalignment("center")
                    annotation.set_verticalalignment("bottom" if direction > 0 else "top")
                    fig.canvas.draw()
                    renderer = fig.canvas.get_renderer()
                    bbox = annotation.get_window_extent(renderer=renderer)
                    if any(
                        _display_segment_intersects_bbox(start, end, bbox, tolerance)
                        for start, end, tolerance in _display_line_segments(ax, renderer)
                    ):
                        continue
                    if any(
                        min(float(bbox.x1), float(other.x1))
                        - max(float(bbox.x0), float(other.x0)) > 2.0
                        and min(float(bbox.y1), float(other.y1))
                        - max(float(bbox.y0), float(other.y0)) > 2.0
                        for other in placed_bboxes
                    ):
                        continue
                    placed_bboxes.append(bbox)
                    accepted = True
                    break
                if accepted:
                    break
            if accepted:
                break
        if not accepted:
            raise ValueError(
                "reaction-pathway node labels cannot be placed without crossing "
                "their same-step vertical ordering or intersecting a visible line/label"
            )

def plot_reaction_pathway(
    *, series: Sequence[Mapping[str, Any]], output_dir: str | Path | None = None,
    project_root: str | Path | None = None, title: str = "Reaction pathway",
) -> dict[str, Any]:
    """Plot horizontal state plateaus and only the explicitly declared DAG edges."""
    if not isinstance(series, Sequence) or not series:
        raise ValueError("series must be a non-empty list of reaction-pathway systems")
    plt, Line2D = _matplotlib()
    normalized = []
    seen_systems = set()
    for index, item in enumerate(series):
        system = _nonempty_text(item.get("system"), f"series[{index}].system")
        if system in seen_systems:
            raise ValueError(f"duplicate reaction-pathway system {system!r}")
        seen_systems.add(system)
        nodes = _validate_dag(item.get("nodes", []), item.get("edges", []))
        edges = list(item.get("edges", []))
        if not edges:
            raise ValueError(f"series[{index}] requires explicit edges")
        normalized.append({"system": system, "nodes": nodes, "edges": edges})

    output = _output_directory(output_dir=output_dir, project_root=project_root, operation="reaction_pathway")
    fig, ax = plt.subplots(figsize=(8.4, 5.2), constrained_layout=False)
    rows: list[dict[str, Any]] = []
    node_annotations: list[tuple[Any, int]] = []
    all_x = [node["step_x"] for item in normalized for node in item["nodes"].values()]
    all_energy = [node["energy_ev"] for item in normalized for node in item["nodes"].values()]
    unique_x = sorted(set(all_x))
    gaps = [right - left for left, right in zip(unique_x, unique_x[1:]) if right > left]
    plateau_width = min(gaps) * 0.28 if gaps else 0.35
    checked_edge_count = _assert_no_edge_crosses_unrelated_plateaus(normalized, plateau_width)
    branch_step_alignment = {
        f"{item['system']}:{edge['source']}": sorted({
            float(item["nodes"][str(candidate["target"])]["step_x"])
            for candidate in item["edges"] if candidate["source"] == edge["source"]
        })
        for item in normalized
        for edge in item["edges"]
        if sum(candidate["source"] == edge["source"] for candidate in item["edges"]) > 1
    }

    # Assign branch-label lanes across systems for edges that span the
    # same reaction-coordinate interval.
    edge_label_groups: dict[tuple[float, float], list[tuple[int, int]]] = defaultdict(list)
    for series_index, item in enumerate(normalized):
        for edge_index, edge in enumerate(item["edges"]):
            if not str(edge.get("branch_label") or "").strip():
                continue
            source = item["nodes"][str(edge["source"])]
            target = item["nodes"][str(edge["target"])]
            interval = (float(source["step_x"]), float(target["step_x"]))
            edge_label_groups[interval].append((series_index, edge_index))
    edge_label_lanes: dict[tuple[int, int], tuple[int, int]] = {}
    for placements in edge_label_groups.values():
        for lane_index, key in enumerate(placements):
            edge_label_lanes[key] = (lane_index, len(placements))

    for series_index, item in enumerate(normalized):
        color = f"C{series_index % 10}"
        nodes = item["nodes"]
        for node_index, node in enumerate(nodes.values()):
            x = node["step_x"]
            energy = node["energy_ev"]
            left, right = x - plateau_width / 2, x + plateau_width / 2
            ax.plot([left, right], [energy, energy], color=color, linewidth=4.0,
                    solid_capstyle="butt", zorder=3)
            ax.scatter([x], [energy], color=color, s=22, zorder=4)
            # Center the two-line label above/below its plateau, then route it
            # against the actual rendered line segments after all edges are drawn.
            direction = 1 if (node_index + series_index) % 2 == 0 else -1
            annotation = ax.annotate(
                f"{node['label']}\n{energy:.2f} eV", (x, energy),
                xytext=(0, direction * 18), textcoords="offset points",
                ha="center", va="bottom" if direction > 0 else "top",
                fontsize=8, color=color,
            )
            node_annotations.append((annotation, direction))
            rows.append({
                "record_type": "node", "system": item["system"], "node_id": node["id"],
                "node_label": node["label"], "step_x": x, "energy_ev": energy,
                "edge_source": "", "edge_target": "", "branch_style": "", "branch_label": "",
            })
        for edge_index, edge in enumerate(item["edges"]):
            source = nodes[str(edge["source"])]
            target = nodes[str(edge["target"])]
            x0 = source["step_x"] + plateau_width / 2
            x1 = target["step_x"] - plateau_width / 2
            y0, y1 = source["energy_ev"], target["energy_ev"]
            linestyle = "--" if edge.get("branch_style", "solid") == "dashed" else "-"
            ax.plot([x0, x1], [y0, y1], color=color, linewidth=1.5,
                    linestyle=linestyle, zorder=2)
            branch_label = str(edge.get("branch_label") or "").strip()
            # Branch labels are shown in the dedicated figure legend below;
            # placing them directly on short DAG edges can obscure sibling
            # nodes when multiple systems share the same reaction coordinate.
            rows.append({
                "record_type": "edge", "system": item["system"], "node_id": "",
                "node_label": "", "step_x": "", "energy_ev": "",
                "edge_source": source["id"], "edge_target": target["id"],
                "branch_style": edge.get("branch_style", "solid"),
                "branch_label": branch_label,
            })
    ax.set_title(title)
    ax.set_xlabel("Reaction coordinate / elementary step")
    ax.set_ylabel("Relative free energy (eV)")
    ax.set_xticks(unique_x)
    ax.set_xticklabels([f"{value:g}" for value in unique_x])
    x_padding = min(gaps) * 0.75 if gaps else 0.5
    ax.set_xlim(min(unique_x) - x_padding, max(unique_x) + x_padding)
    ax.grid(axis="y", alpha=0.22)
    handles = [Line2D([0], [0], color=f"C{i % 10}", linewidth=2, label=item["system"])
               for i, item in enumerate(normalized)]
    branch_handles: dict[tuple[str, str], Any] = {}
    for item in normalized:
        for edge in item["edges"]:
            branch_label = str(edge.get("branch_label") or "").strip()
            if not branch_label:
                continue
            branch_style = "--" if edge.get("branch_style", "solid") == "dashed" else "-"
            branch_handles.setdefault(
                (branch_label, branch_style),
                Line2D(
                    [0], [0], color="0.25", linewidth=1.5,
                    linestyle=branch_style, label=branch_label,
                ),
            )
    legend_handles = handles + list(branch_handles.values())
    legend_rows = math.ceil(len(legend_handles) / 3) if legend_handles else 1
    fig.set_size_inches(8.4, max(5.2, 4.25 + 0.34 * legend_rows), forward=True)
    fig.subplots_adjust(left=0.13, right=0.97, top=0.88, bottom=0.18)
    fig.legend(
        legend_handles, [handle.get_label() for handle in legend_handles],
        frameon=False, loc="lower center", bbox_to_anchor=(0.5, 0.0),
        ncol=min(3, max(1, len(legend_handles))), fontsize=7,
    )
    low, high = min(all_energy), max(all_energy)
    span = max(high - low, 0.5)
    ax.set_ylim(low - span * 0.24, high + span * 0.30)
    _place_reaction_node_annotations(fig, ax, node_annotations)
    result = _export_figure(
        fig, output_dir=output, basename="reaction_pathway", rows=rows,
        fieldnames=("record_type", "system", "node_id", "node_label", "step_x",
                    "energy_ev", "edge_source", "edge_target", "branch_style", "branch_label"),
        diagnostics={
            "system_count": len(normalized),
            "node_count": sum(len(item["nodes"]) for item in normalized),
            "edge_count": sum(len(item["edges"]) for item in normalized),
            "edge_rendering": "explicit_DAG_edges_only",
            "edge_route_validation": "no_unrelated_plateau_intersections",
            "checked_edge_count": checked_edge_count,
            "branch_step_alignment": branch_step_alignment,
        },
    )
    plt.close(fig)
    return {"operation_id": "dft.plot.reaction_pathway", **result}


def plot_group_comparison(
    *, records: Sequence[Mapping[str, Any]], expected_systems: Sequence[str],
    expected_categories: Sequence[str], output_dir: str | Path | None = None,
    project_root: str | Path | None = None, chart_type: str = "grouped_bar",
    system_key: str = "system", category_key: str = "category",
    value_key: str = "value", title: str = "DFT comparison",
) -> dict[str, Any]:
    """Render complete system/category comparisons with wrapped, collision-safe labels."""
    completeness = assert_comparison_completeness(
        records, expected_systems=expected_systems, expected_categories=expected_categories,
        system_key=system_key, category_key=category_key, value_key=value_key,
    )
    systems, categories = completeness["expected_systems"], completeness["expected_categories"]
    normalized = completeness["records"]
    if chart_type not in {"grouped_bar", "grouped", "symmetric_bar", "symmetric"}:
        raise ValueError("chart_type must be grouped_bar or symmetric_bar")
    label_by_category: dict[str, str] = {}
    for record in normalized:
        label = record.get("_semantic_label") or record[category_key]
        current = label_by_category.setdefault(record[category_key], str(label))
        if current != str(label):
            raise ValueError(
                f"category {record[category_key]!r} has inconsistent semantic labels across systems"
            )
    # Keep the visible label width proportional to the number of categories:
    # more categories receive shorter lines, while a sparse comparison can use
    # more horizontal room. Hard line breaks make the rendered geometry stable.
    wrap_width = max(12, min(24, 72 // max(1, len(categories))))
    wrapped_labels = {
        category: textwrap.fill(
            str(label_by_category[category]),
            width=wrap_width,
            break_long_words=True,
            break_on_hyphens=False,
        )
        for category in categories
    }
    max_label_lines = max(
        (label.count("\n") + 1 for label in wrapped_labels.values()),
        default=1,
    )
    output = _output_directory(output_dir=output_dir, project_root=project_root, operation="group_comparison")
    plt, _ = _matplotlib()
    figure_width = max(8.2, 4.8 + 1.55 * len(categories))
    figure_height = max(5.4, 4.8 + 0.22 * math.ceil(len(systems) / 3))
    fig, ax = plt.subplots(
        figsize=(figure_width, figure_height), constrained_layout=False
    )
    lookup = {(row[system_key], row[category_key]): row for row in normalized}
    values = [row[value_key] for row in normalized]
    max_abs = max(max(abs(value) for value in values), 0.5)
    rows = [{
        **{key: value for key, value in record.items() if key != "_semantic_label"},
        "plot_label": label_by_category[record[category_key]],
    } for record in normalized]

    if chart_type in {"grouped_bar", "grouped"}:
        width = 0.82 / len(systems)
        positions = list(range(len(categories)))
        for system_index, system in enumerate(systems):
            offsets = [position - 0.41 + width * (system_index + 0.5) for position in positions]
            heights = [lookup[(system, category)][value_key] for category in categories]
            bars = ax.bar(offsets, heights, width=width * 0.92, label=system, zorder=3)
            for bar, value in zip(bars, heights):
                x = bar.get_x() + bar.get_width() / 2
                y = value
                direction = 1 if value >= 0 else -1
                ax.annotate(
                    f"{value:.3g}", (x, y), xytext=(0, 4 * direction),
                    textcoords="offset points", ha="center",
                    va="bottom" if direction > 0 else "top", fontsize=8,
                )
        ax.set_xticks(positions)
        ax.set_xticklabels([wrapped_labels[item] for item in categories], ha="center")
        ax.tick_params(axis="x", labelsize=8, pad=4)
        low, high = min(0.0, min(values)), max(0.0, max(values))
        span = max(high - low, max_abs)
        ax.set_ylim(low - span * 0.14, high + span * 0.26)
        ax.set_ylabel("Value")
        ax.set_xlabel("Metric")
        ax.axhline(0.0, color="0.25", linewidth=0.8, zorder=1)
    else:
        group_height = 0.82 / len(systems)
        positions = list(range(len(categories)))
        for system_index, system in enumerate(systems):
            offsets = [position - 0.41 + group_height * (system_index + 0.5)
                       for position in positions]
            widths = [lookup[(system, category)][value_key] for category in categories]
            bars = ax.barh(offsets, widths, height=group_height * 0.92, label=system, zorder=3)
            for bar, value in zip(bars, widths):
                direction = 1 if value >= 0 else -1
                ax.annotate(
                    f"{value:.3g}", (value, bar.get_y() + bar.get_height() / 2),
                    xytext=(4 * direction, 0), textcoords="offset points",
                    ha="left" if direction > 0 else "right", va="center", fontsize=8,
                )
        ax.set_yticks(positions)
        ax.set_yticklabels([wrapped_labels[item] for item in categories])
        ax.tick_params(axis="y", labelsize=8, pad=4)
        ax.set_xlim(-max_abs * 1.34, max_abs * 1.34)
        ax.set_xlabel("Value")
        ax.set_ylabel("Metric")
        ax.axvline(0.0, color="0.25", linewidth=0.8, zorder=1)
    ax.set_title(title)
    ax.grid(axis="y" if chart_type in {"grouped_bar", "grouped"} else "x", alpha=0.2)
    legend_handles, legend_labels = ax.get_legend_handles_labels()
    legend_columns = min(3, max(1, len(legend_handles)))
    legend_rows = math.ceil(len(legend_handles) / legend_columns) if legend_handles else 1
    bottom_margin = 0.18 + 0.045 * max(0, legend_rows - 1)
    left_margin = 0.20
    if chart_type in {"grouped_bar", "grouped"}:
        bottom_margin += 0.055 * max(0, max_label_lines - 1)
    else:
        left_margin += 0.035 * max(0, max_label_lines - 1)
    fig.subplots_adjust(
        left=min(left_margin, 0.42), right=0.97, top=0.88,
        bottom=min(bottom_margin, 0.48),
    )
    if legend_handles:
        fig.legend(
            legend_handles, legend_labels,
            frameon=False, loc="lower center", bbox_to_anchor=(0.5, 0.015),
            ncol=legend_columns, fontsize=8, columnspacing=1.4,
        )
    result = _export_figure(
        fig, output_dir=output, basename="group_comparison", rows=rows,
        fieldnames=tuple(dict.fromkeys(
            [*records[0].keys(), "plot_label"]
        )),
        diagnostics={
            "expected_pair_count": len(systems) * len(categories),
            "observed_pair_count": len(normalized),
            "headroom_fraction": 0.22,
            "chart_type": chart_type,
            "semantic_labels_bound_to_source_records": True,
            "tick_label_wrap_width": wrap_width,
            "maximum_tick_label_lines": max_label_lines,
        },
    )
    plt.close(fig)
    return {"operation_id": "dft.plot.group_comparison", **result}

def plot_pdos_dband(
    *, series: Sequence[Mapping[str, Any]], output_dir: str | Path | None = None,
    project_root: str | Path | None = None, layout: str | None = None,
    title: str = "Spin-resolved PDOS and d-band centers",
) -> dict[str, Any]:
    """Plot aligned alpha/beta PDOS panels with explicit total and spin d-band centers."""
    if not isinstance(series, Sequence) or not series:
        raise ValueError("series must be a non-empty list of PDOS systems")
    # Multiple systems default to independent vertically stacked panels.
    # Horizontal small multiples remain an explicit caller opt-in; no system is
    # ever overlaid by applying an artificial energy or x-coordinate offset.
    if layout is None:
        layout = "vertical"
    if layout not in {"vertical", "horizontal"}:
        raise ValueError("layout must be vertical or horizontal")
    plt, _ = _matplotlib()
    normalized = []
    seen = set()
    rows: list[dict[str, Any]] = []
    for index, item in enumerate(series):
        system = _nonempty_text(item.get("system"), f"series[{index}].system")
        if system in seen:
            raise ValueError(f"duplicate PDOS system {system!r}")
        seen.add(system)
        fermi_energy = _finite_float(
            item.get("fermi_energy_ev"), f"series[{index}].fermi_energy_ev"
        )
        energy = [
            _finite_float(value, f"series[{index}].energy_ev") - fermi_energy
            for value in item.get("energy_ev", [])
        ]
        alpha = [_finite_float(value, f"series[{index}].alpha")
                 for value in item.get("alpha", [])]
        beta = [_finite_float(value, f"series[{index}].beta")
                for value in item.get("beta", [])]
        if not energy or len(energy) != len(alpha) or len(energy) != len(beta):
            raise ValueError(f"series[{index}] energy_ev, alpha and beta must have equal non-zero lengths")
        if len(set(energy)) != len(energy):
            raise ValueError(f"series[{index}].energy_ev must not contain duplicate points")
        order = sorted(range(len(energy)), key=energy.__getitem__)
        energy = [energy[position] for position in order]
        alpha = [alpha[position] for position in order]
        beta = [beta[position] for position in order]
        centers = dict(item.get("d_band_centers") or {})
        if "total" not in centers and "d_band_center_ev" in item:
            centers["total"] = item["d_band_center_ev"]
        missing_centers = {"total", "alpha", "beta"}.difference(centers)
        if missing_centers:
            raise ValueError(
                f"series[{index}] requires explicit total/alpha/beta d-band centers; missing {sorted(missing_centers)}"
            )
        centers = {
            str(key).lower(): (
                _finite_float(value, f"series[{index}].d_band_centers.{key}")
                - fermi_energy
            )
            for key, value in centers.items()
        }
        if set(centers).difference({"total", "alpha", "beta"}):
            raise ValueError(f"series[{index}] d_band_centers keys may only be total, alpha, beta")
        normalized.append({
            "system": system, "energy_ev": energy, "fermi_energy_ev": fermi_energy,
            "alpha": alpha, "beta": beta, "d_band_centers": centers,
        })
        for point, (energy_value, alpha_value, beta_value) in enumerate(zip(energy, alpha, beta)):
            rows.append({
                "system": system, "energy_minus_fermi_ev": energy_value,
                "pdos_alpha_states_per_ev": alpha_value,
                "pdos_beta_states_per_ev": beta_value,
                "d_band_center_total_ev": centers.get("total", ""),
                "d_band_center_alpha_ev": centers.get("alpha", ""),
                "d_band_center_beta_ev": centers.get("beta", ""),
                "point_index": point,
            })

    output = _output_directory(output_dir=output_dir, project_root=project_root, operation="pdos_dband")
    count = len(normalized)
    if layout == "vertical":
        fig, axes = plt.subplots(count, 1, figsize=(7.4, max(3.0, 2.9 * count)),
                                 sharex=True, sharey=True, squeeze=False, constrained_layout=False)
        axes_list = [axes[index][0] for index in range(count)]
        fig.subplots_adjust(left=0.13, right=0.87, top=0.88, bottom=0.20, hspace=0.48)
    else:
        fig, axes = plt.subplots(1, count, figsize=(max(6.0, 5.2 * count), 4.3),
                                 sharex=True, sharey=True, squeeze=False, constrained_layout=False)
        axes_list = [axes[0][index] for index in range(count)]
        fig.subplots_adjust(left=0.10, right=0.90, top=0.86, bottom=0.22, wspace=0.34)
    max_pdos = max(
        max(abs(value) for value in item["alpha"] + item["beta"])
        for item in normalized
    )
    max_pdos = max(max_pdos, 0.5)
    fermi_reference_line_x_by_system: dict[str, float] = {}
    for ax, item in zip(axes_list, normalized):
        energy, alpha, beta = item["energy_ev"], item["alpha"], item["beta"]
        ax.plot(energy, alpha, linewidth=1.5, label="Spin α")
        ax.plot(energy, [-abs(value) for value in beta], linewidth=1.5, label="Spin β")
        fermi_line = ax.axvline(
            0.0, color="0.25", linestyle="--", linewidth=1.15,
            label=r"$E-E_F=0$ eV",
        )
        fermi_reference_line_x_by_system[item["system"]] = float(fermi_line.get_xdata()[0])
        ax.axhline(0.0, color="0.35", linewidth=0.7)
        center_styles = {"total": "-", "alpha": ":", "beta": "-."}
        center_y = {"total": 0.96, "alpha": 0.87, "beta": 0.78}
        for center_index, center_name in enumerate(("total", "alpha", "beta")):
            if center_name not in item["d_band_centers"]:
                continue
            center = item["d_band_centers"][center_name]
            ax.axvline(center, linestyle=center_styles[center_name], linewidth=1.0,
                       alpha=0.85, label=f"d-band center {center_name}")
            # Use a compact arrow-free text lane; leader arrows expanded
            # annotation geometry across reference lines and spin curves.
            ax.text(
                0.02, center_y[center_name],
                f"εd {center_name}: {center:.2f} eV",
                transform=ax.transAxes, fontsize=7.5, ha="left", va="top",
                bbox={"facecolor": "white", "edgecolor": "none", "alpha": 0.88, "pad": 1.2},
                zorder=8,
            )
        ax.set_title(item["system"], loc="left", fontsize=10)
        ax.set_ylim(-max_pdos * 1.42, max_pdos * 1.42)
        ax.grid(alpha=0.18)
    axes_list[-1].set_xlabel("Energy − EF (eV)")
    for ax in axes_list:
        ax.set_ylabel("PDOS (states/eV)")
    handles, labels = axes_list[0].get_legend_handles_labels()
    fig.legend(
        handles, labels, frameon=False, loc="lower center",
        bbox_to_anchor=(0.5, 0.025), ncol=min(3, max(1, len(handles))),
    )
    fig.suptitle(title, y=0.985)
    result = _export_figure(
        fig, output_dir=output, basename="pdos_dband", rows=rows,
        fieldnames=("system", "energy_minus_fermi_ev", "pdos_alpha_states_per_ev",
                    "pdos_beta_states_per_ev", "d_band_center_total_ev",
                    "d_band_center_alpha_ev", "d_band_center_beta_ev", "point_index"),
        diagnostics={
            "system_count": count, "layout": layout, "fermi_level_ev": 0.0,
            "panel_axes_count": len(axes_list),
            "panels_share_x_axis": (
                len(axes_list) <= 1
                or all(
                    axes_list[0].get_shared_x_axes().joined(axes_list[0], panel)
                    for panel in axes_list[1:]
                )
            ),
            "fermi_reference_line_count": len(fermi_reference_line_x_by_system),
            "fermi_reference_line_x_by_system": fermi_reference_line_x_by_system,
            "fermi_reference_legend_label": r"$E-E_F=0$ eV",
            "spin_convention": {"alpha": "positive", "beta": "negative"},
            "annotation_collision_count": _annotation_collision_count(fig),
            "fermi_energy_ev_by_system": {item["system"]: item["fermi_energy_ev"] for item in normalized},
            "d_band_centers_marked": {
                item["system"]: dict(item["d_band_centers"]) for item in normalized
            },
        },
    )
    plt.close(fig)
    return {"operation_id": "dft.plot.pdos_dband", **result}


def plot_cdd_planar(
    *, series: Sequence[Mapping[str, Any]], output_dir: str | Path | None = None,
    project_root: str | Path | None = None, title: str = "Planar charge-density difference",
    epsilon_tol: float = 1e-8, min_positive_response_fraction: float = 0.0,
) -> dict[str, Any]:
    """Align planar CDD profiles to the interface and enforce adsorption-side response."""
    if not isinstance(series, Sequence) or not series:
        raise ValueError("series must be a non-empty list of CDD profiles")
    epsilon_tol = _finite_float(epsilon_tol, "epsilon_tol")
    min_positive_response_fraction = _finite_float(
        min_positive_response_fraction, "min_positive_response_fraction"
    )
    if epsilon_tol < 0:
        raise ValueError("epsilon_tol must be non-negative")
    if not 0.0 <= min_positive_response_fraction <= 1.0:
        raise ValueError("min_positive_response_fraction must be between 0 and 1")
    plt, _ = _matplotlib()
    normalized = []
    seen = set()
    all_z = []
    rows: list[dict[str, Any]] = []
    positive_side_response: dict[str, dict[str, float]] = {}
    for index, item in enumerate(series):
        system = _nonempty_text(item.get("system"), f"series[{index}].system")
        if system in seen:
            raise ValueError(f"duplicate CDD system {system!r}")
        seen.add(system)
        unit = str(item.get("axis_unit", "")).strip().lower()
        if unit not in {"angstrom", "bohr"}:
            raise ValueError(f"series[{index}].axis_unit must be explicitly 'angstrom' or 'bohr'")
        if "interface_z_ref" not in item:
            raise ValueError(f"series[{index}] requires an explicit interface_z_ref")
        if not isinstance(item.get("flip_axis"), bool):
            raise ValueError(f"series[{index}].flip_axis must be an explicit bool")
        z = [_finite_float(value, f"series[{index}].z") for value in item.get("z", [])]
        rho = [_finite_float(value, f"series[{index}].delta_rho")
               for value in item.get("delta_rho", [])]
        delta_q = [_finite_float(value, f"series[{index}].delta_q")
                   for value in item.get("delta_q", [])]
        if not z or len(z) != len(rho) or len(z) != len(delta_q):
            raise ValueError(f"series[{index}] z, delta_rho and delta_q must have equal non-zero lengths")
        factor = BOHR_TO_ANGSTROM if unit == "bohr" else 1.0
        reference = _finite_float(item["interface_z_ref"], f"series[{index}].interface_z_ref") * factor
        sign = -1.0 if item["flip_axis"] else 1.0
        z_rel = [sign * (value * factor - reference) for value in z]
        ordered = sorted(zip(z_rel, rho, delta_q), key=lambda entry: entry[0])
        z_rel = [entry[0] for entry in ordered]
        rho = [entry[1] for entry in ordered]
        delta_q = [entry[2] for entry in ordered]
        if len(set(z_rel)) != len(z_rel):
            raise ValueError(f"series[{index}] z coordinates must be unique after alignment")

        positive_indices = [point for point, coordinate in enumerate(z_rel) if coordinate > 0.0]
        if not positive_indices:
            raise ValueError(
                f"CDD physical-response check failed for {system!r}: no grid points exist on "
                "+z' (adsorbate/guest) side after interface alignment; check interface_z_ref "
                "and flip_axis"
            )
        positive_abs_rho = [abs(rho[point]) for point in positive_indices]
        positive_max = max(positive_abs_rho, default=0.0)
        positive_fraction = sum(value > epsilon_tol for value in positive_abs_rho) / len(positive_abs_rho)
        if (
            positive_max <= epsilon_tol
            or positive_fraction + 1e-12 < min_positive_response_fraction
        ):
            raise ValueError(
                f"CDD physical-response check failed for {system!r}: +z' side must contain "
                f"significant non-zero Δρ(z) (max_abs={positive_max:.6g}, "
                f"epsilon_tol={epsilon_tol:.6g}, nonzero_fraction={positive_fraction:.3f}, "
                f"required_fraction={min_positive_response_fraction:.3f}); check "
                "interface_z_ref or flip_axis orientation"
            )
        positive_side_response[system] = {
            "max_abs_delta_rho": positive_max,
            "nonzero_fraction": positive_fraction,
            "grid_point_count": float(len(positive_indices)),
        }
        all_z.extend(z_rel)
        normalized.append({
            "system": system, "z_rel_angstrom": z_rel, "delta_rho": rho,
            "delta_q": delta_q, "axis_unit_input": unit, "flip_axis": item["flip_axis"],
        })
        for point, (z_value, rho_value, charge_value) in enumerate(zip(z_rel, rho, delta_q)):
            rows.append({
                "system": system, "point_index": point, "z_rel_angstrom": z_value,
                "delta_rho": rho_value, "cumulative_delta_q_e": charge_value,
                "input_axis_unit": unit, "flip_axis": item["flip_axis"],
            })
    extent = max(max(abs(value) for value in all_z), 0.5)
    all_rho_values = [value for item in normalized for value in item["delta_rho"]]
    all_delta_q_values = [value for item in normalized for value in item["delta_q"]]
    rho_limit = max(max(abs(value) for value in all_rho_values), epsilon_tol, 1e-12) * 1.10
    delta_q_limit = max(max(abs(value) for value in all_delta_q_values), 1e-12) * 1.10
    output = _output_directory(output_dir=output_dir, project_root=project_root, operation="cdd_planar")
    fig, axes = plt.subplots(len(normalized), 1, figsize=(7.4, max(3.0, 2.9 * len(normalized))),
                             sharex=True, squeeze=False, constrained_layout=True)
    panel_y_limits: dict[str, dict[str, list[float]]] = {}
    for row_index, (ax, item) in enumerate(zip([axes[index][0] for index in range(len(normalized))], normalized)):
        z = item["z_rel_angstrom"]
        rho = item["delta_rho"]
        delta_q = item["delta_q"]
        ax.plot(z, rho, linewidth=1.35, label="Δρ(z)")
        ax.fill_between(z, 0.0, rho, where=[value >= 0 for value in rho],
                        interpolate=True, alpha=0.28, label="Charge accumulation")
        ax.fill_between(z, 0.0, rho, where=[value < 0 for value in rho],
                        interpolate=True, alpha=0.22, label="Charge depletion")
        ax.axvline(0.0, color="0.2", linestyle="--", linewidth=1.0)
        ax.set_xlim(-extent, extent)
        ax.set_ylabel("Δρ(z)")
        ax.set_ylim(-rho_limit, rho_limit)
        ax.set_title(item["system"], loc="left", fontsize=10)
        ax.grid(alpha=0.18)
        twin = ax.twinx()
        twin.plot(z, delta_q, linestyle="--", linewidth=1.1, label="ΔQ(z)")
        twin.set_ylabel("Cumulative ΔQ (e)")
        twin.set_ylim(-delta_q_limit, delta_q_limit)
        panel_y_limits[item["system"]] = {
            "delta_rho": list(ax.get_ylim()),
            "cumulative_delta_q": list(twin.get_ylim()),
        }
        if row_index == 0:
            left_handles, left_labels = ax.get_legend_handles_labels()
            right_handles, right_labels = twin.get_legend_handles_labels()
            ax.legend(left_handles + right_handles, left_labels + right_labels,
                      frameon=False, loc="best", fontsize=8)
    axes[-1][0].set_xlabel("z − z(interface) (Å)")
    fig.suptitle(title)
    result = _export_figure(
        fig, output_dir=output, basename="cdd_planar", rows=rows,
        fieldnames=("system", "point_index", "z_rel_angstrom", "delta_rho",
                    "cumulative_delta_q_e", "input_axis_unit", "flip_axis"),
        diagnostics={
            "system_count": len(normalized),
            "axis_unit_output": "angstrom",
            "interface_zero_angstrom": 0.0,
            "shared_symmetric_xlim_angstrom": [-extent, extent],
            "global_symmetric_y_limits": {
                "delta_rho": [-rho_limit, rho_limit],
                "cumulative_delta_q": [-delta_q_limit, delta_q_limit],
            },
            "panel_y_limits": panel_y_limits,
            "positive_side_response": positive_side_response,
            "epsilon_tol": epsilon_tol,
            "min_positive_response_fraction": min_positive_response_fraction,
            "orientation": {
                item["system"]: {
                    "input_axis_unit": item["axis_unit_input"],
                    "flip_axis": item["flip_axis"],
                    "z_rel_min_angstrom": min(item["z_rel_angstrom"]),
                    "z_rel_max_angstrom": max(item["z_rel_angstrom"]),
                } for item in normalized
            },
        },
    )
    plt.close(fig)
    return {"operation_id": "dft.plot.cdd_planar", **result}


def run_publication_plot(operation_id: str, **parameters: Any) -> dict[str, Any]:
    """Dispatch one of the four registered publication plotting operators."""
    dispatch = {
        "dft.plot.reaction_pathway": plot_reaction_pathway,
        "dft.plot.group_comparison": plot_group_comparison,
        "dft.plot.pdos_dband": plot_pdos_dband,
        "dft.plot.cdd_planar": plot_cdd_planar,
    }
    function = dispatch.get(operation_id)
    if function is None:
        return {
            "status": "unsupported_operation", "operation_id": operation_id,
            "error": f"unknown DFT publication plotting operation: {operation_id}",
        }
    return function(**parameters)
