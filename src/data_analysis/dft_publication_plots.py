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
    checks: list[dict[str, Any]] = []

    def add(check_id: str, passed: bool, message: str, **details: Any) -> None:
        checks.append({
            "id": check_id, "status": "PASS" if passed else "FAIL",
            "message": message, **details,
        })

    add("png_exists", png_path.is_file() and png_path.stat().st_size > 8,
        "300-DPI PNG export exists and is non-empty.")
    add("pdf_exists", pdf_path.is_file() and pdf_path.stat().st_size > 8,
        "Vector PDF export exists and is non-empty.")
    add("source_data_exists", csv_path.is_file() and csv_path.stat().st_size > 0,
        "Source Data CSV exists and is non-empty.")
    pdf_valid = False
    if pdf_path.is_file():
        try:
            with pdf_path.open("rb") as stream:
                pdf_valid = stream.read(5) == b"%PDF-"
        except OSError:
            pdf_valid = False
    add("pdf_vector_signature", pdf_valid, "PDF has a valid vector-document signature.")
    dpi_value = None
    png_valid = False
    try:
        from PIL import Image
        with Image.open(png_path) as image:
            png_valid = image.format == "PNG"
            dpi_value = image.info.get("dpi")
    except (ImportError, OSError, ValueError):
        pass
    dpi_ok = bool(dpi_value) and len(dpi_value) >= 2 and all(
        abs(float(value) - dpi) <= 1.0 for value in dpi_value[:2]
    )
    add("png_dpi", png_valid and dpi_ok,
        "PNG is readable and embeds the required 300-DPI metadata.",
        embedded_dpi=dpi_value, expected_dpi=dpi)
    geometry_ok = True
    for ax in fig.axes:
        bounds = ax.get_position().bounds
        geometry_ok = geometry_ok and all(math.isfinite(float(value)) for value in bounds)
        geometry_ok = geometry_ok and bounds[2] > 0 and bounds[3] > 0
    add("axes_geometry", geometry_ok, "All plotting panels have finite, non-zero geometry.")
    collisions = _annotation_collision_count(fig)
    add("annotation_collision", collisions == 0,
        "Explicit plot annotations do not overlap." if collisions == 0
        else f"{collisions} annotation overlap(s) detected.",
        collision_count=collisions)
    passed = all(item["status"] == "PASS" for item in checks)
    return {
        "report_type": VISUAL_QA_SCHEMA,
        "schema_version": "1.0.0",
        "passed": passed,
        "status": "PASS" if passed else "FAIL",
        "gate": "compatibility_adapter",
        "checks": checks,
        "summary": {
            "pass_count": sum(item["status"] == "PASS" for item in checks),
            "failure_count": sum(item["status"] == "FAIL" for item in checks),
        },
    }


def _run_visual_qa_gate(
    fig: Any, *, png_path: Path, pdf_path: Path, csv_path: Path, dpi: int
) -> dict[str, Any]:
    """Use PR-D1's gate when installed; otherwise provide a compatible v1.0.0 adapter."""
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
        "figure": fig, "fig": fig, "axes": list(fig.axes), "figure_path": png_path,
        "png_path": png_path, "pdf_path": pdf_path, "source_data_path": csv_path,
        "csv_path": csv_path, "output_dir": png_path.parent, "output_directory": png_path.parent,
        "output_paths": {"png": png_path, "pdf": pdf_path, "source_data": csv_path},
        "paths": {"png": png_path, "pdf": pdf_path, "source_data": csv_path},
        "dpi": dpi, "strict": True,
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
            and parameter.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
            and name not in kwargs
        ]
        if missing:
            raise TypeError(f"unsupported required PR-D1 gate parameters: {missing}")
        raw = gate(**kwargs)
        if not isinstance(raw, Mapping):
            raise TypeError("run_visual_qa_gate must return a mapping report")
        raw_report = dict(raw)
        raw_pass = raw_report.get("passed")
        if raw_pass is None:
            raw_pass = str(raw_report.get("status", "")).upper() in {"PASS", "PASSED", "COMPLETED"}
        passed = bool(raw_pass)
        return {
            "report_type": VISUAL_QA_SCHEMA,
            "schema_version": "1.0.0",
            "passed": passed,
            "status": "PASS" if passed else "FAIL",
            "gate": "figure_preflight.run_visual_qa_gate",
            "checks": raw_report.get("checks", []),
            "summary": raw_report.get("summary", {}),
            "gate_report": raw_report,
        }
    except Exception as exc:
        return {
            "report_type": VISUAL_QA_SCHEMA,
            "schema_version": "1.0.0",
            "passed": False,
            "status": "FAIL",
            "gate": "figure_preflight.run_visual_qa_gate",
            "checks": [{
                "id": "pr_d1_gate_execution", "status": "FAIL",
                "message": f"PR-D1 visual QA gate could not be executed: {type(exc).__name__}: {exc}",
            }],
            "summary": {"pass_count": 0, "failure_count": 1},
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
    fig.savefig(png_path, dpi=_REQUIRED_DPI, format="png", bbox_inches="tight")
    fig.savefig(pdf_path, format="pdf", bbox_inches="tight")
    qa = _run_visual_qa_gate(
        fig, png_path=png_path, pdf_path=pdf_path, csv_path=csv_path, dpi=_REQUIRED_DPI
    )
    if diagnostics:
        qa["plot_diagnostics"] = dict(diagnostics)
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
    return by_id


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
    fig, ax = plt.subplots(figsize=(8.4, 5.2), constrained_layout=True)
    rows: list[dict[str, Any]] = []
    all_x = [node["step_x"] for item in normalized for node in item["nodes"].values()]
    all_energy = [node["energy_ev"] for item in normalized for node in item["nodes"].values()]
    unique_x = sorted(set(all_x))
    gaps = [right - left for left, right in zip(unique_x, unique_x[1:]) if right > left]
    plateau_width = min(gaps) * 0.28 if gaps else 0.35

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
            direction = 1 if series_index % 2 == 0 else -1
            offset = direction * (28 + (node_index % 4) * 7 + (series_index // 2) * 14)
            ax.annotate(
                f"{node['label']}\n{energy:.2f} eV", (x, energy),
                xytext=(0, offset), textcoords="offset points",
                ha="center", va="bottom" if direction > 0 else "top",
                fontsize=8, color=color,
            )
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
            if branch_label:
                ax.annotate(
                    branch_label, ((x0 + x1) / 2, (y0 + y1) / 2),
                    xytext=(0, 7 + (edge_index % 2) * 5), textcoords="offset points",
                    ha="center", fontsize=7, color=color,
                )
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
    ax.grid(axis="y", alpha=0.22)
    handles = [Line2D([0], [0], color=f"C{i % 10}", linewidth=2, label=item["system"])
               for i, item in enumerate(normalized)]
    ax.legend(handles=handles, frameon=False, loc="best")
    low, high = min(all_energy), max(all_energy)
    span = max(high - low, 0.5)
    ax.set_ylim(low - span * 0.24, high + span * 0.30)
    result = _export_figure(
        fig, output_dir=output, basename="reaction_pathway", rows=rows,
        fieldnames=("record_type", "system", "node_id", "node_label", "step_x",
                    "energy_ev", "edge_source", "edge_target", "branch_style", "branch_label"),
        diagnostics={
            "system_count": len(normalized),
            "node_count": sum(len(item["nodes"]) for item in normalized),
            "edge_count": sum(len(item["edges"]) for item in normalized),
            "edge_rendering": "explicit_DAG_edges_only",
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
    """Render complete system/category comparisons with explicit value-label lineage."""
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
    output = _output_directory(output_dir=output_dir, project_root=project_root, operation="group_comparison")
    plt, _ = _matplotlib()
    fig, ax = plt.subplots(figsize=(8.2, 5.2), constrained_layout=True)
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
        ax.set_xticklabels([label_by_category[item] for item in categories])
        low, high = min(0.0, min(values)), max(0.0, max(values))
        span = max(high - low, max_abs)
        ax.set_ylim(low - span * 0.08, high + span * 0.22)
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
        ax.set_yticklabels([label_by_category[item] for item in categories])
        ax.set_xlim(-max_abs * 1.22, max_abs * 1.22)
        ax.set_xlabel("Value")
        ax.set_ylabel("Metric")
        ax.axvline(0.0, color="0.25", linewidth=0.8, zorder=1)
    ax.set_title(title)
    ax.grid(axis="y" if chart_type in {"grouped_bar", "grouped"} else "x", alpha=0.2)
    ax.legend(frameon=False, loc="best")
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
        },
    )
    plt.close(fig)
    return {"operation_id": "dft.plot.group_comparison", **result}


def plot_pdos_dband(
    *, series: Sequence[Mapping[str, Any]], output_dir: str | Path | None = None,
    project_root: str | Path | None = None, layout: str = "vertical",
    title: str = "Spin-resolved PDOS and d-band centers",
) -> dict[str, Any]:
    """Plot aligned alpha/beta PDOS panels with explicit total and spin d-band centers."""
    if not isinstance(series, Sequence) or not series:
        raise ValueError("series must be a non-empty list of PDOS systems")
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
        energy = [_finite_float(value, f"series[{index}].energy_ev")
                  for value in item.get("energy_ev", [])]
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
            str(key).lower(): _finite_float(value, f"series[{index}].d_band_centers.{key}")
            for key, value in centers.items()
        }
        if set(centers).difference({"total", "alpha", "beta"}):
            raise ValueError(f"series[{index}] d_band_centers keys may only be total, alpha, beta")
        normalized.append({
            "system": system, "energy_ev": energy, "alpha": alpha, "beta": beta,
            "d_band_centers": centers,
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
                                 sharex=True, sharey=True, squeeze=False, constrained_layout=True)
        axes_list = [axes[index][0] for index in range(count)]
    else:
        fig, axes = plt.subplots(1, count, figsize=(max(6.0, 5.2 * count), 4.3),
                                 sharex=True, sharey=True, squeeze=False, constrained_layout=True)
        axes_list = [axes[0][index] for index in range(count)]
    max_pdos = max(
        max(abs(value) for value in item["alpha"] + item["beta"])
        for item in normalized
    )
    max_pdos = max(max_pdos, 0.5)
    for ax, item in zip(axes_list, normalized):
        energy, alpha, beta = item["energy_ev"], item["alpha"], item["beta"]
        ax.plot(energy, alpha, linewidth=1.5, label="Spin α")
        ax.plot(energy, [-abs(value) for value in beta], linewidth=1.5, label="Spin β")
        ax.axvline(0.0, color="0.25", linestyle="--", linewidth=1.0, label="Fermi level")
        ax.axhline(0.0, color="0.35", linewidth=0.7)
        center_styles = {"total": "-", "alpha": ":", "beta": "-."}
        center_y = {"total": 0.96, "alpha": 0.87, "beta": 0.78}
        for center_index, center_name in enumerate(("total", "alpha", "beta")):
            if center_name not in item["d_band_centers"]:
                continue
            center = item["d_band_centers"][center_name]
            ax.axvline(center, linestyle=center_styles[center_name], linewidth=1.0,
                       alpha=0.85, label=f"d-band center {center_name}")
            ax.annotate(
                f"εd {center_name}: {center:.2f} eV",
                xy=(center, 0.55 * max_pdos * (1 if center_index == 0 else -1)),
                xycoords="data", xytext=(0.02, center_y[center_name]),
                textcoords="axes fraction", fontsize=7.5, ha="left", va="top",
                arrowprops={"arrowstyle": "-", "linewidth": 0.55, "alpha": 0.6},
            )
        ax.set_title(item["system"], loc="left", fontsize=10)
        ax.set_ylim(-max_pdos * 1.42, max_pdos * 1.42)
        ax.grid(alpha=0.18)
    axes_list[-1].set_xlabel("Energy − EF (eV)")
    for ax in axes_list:
        ax.set_ylabel("PDOS (states/eV)")
    handles, labels = axes_list[0].get_legend_handles_labels()
    fig.legend(handles, labels, frameon=False, loc="upper right", ncol=2)
    fig.suptitle(title)
    result = _export_figure(
        fig, output_dir=output, basename="pdos_dband", rows=rows,
        fieldnames=("system", "energy_minus_fermi_ev", "pdos_alpha_states_per_ev",
                    "pdos_beta_states_per_ev", "d_band_center_total_ev",
                    "d_band_center_alpha_ev", "d_band_center_beta_ev", "point_index"),
        diagnostics={
            "system_count": count, "layout": layout, "fermi_level_ev": 0.0,
            "spin_convention": {"alpha": "positive", "beta": "negative"},
            "annotation_collision_count": _annotation_collision_count(fig),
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
) -> dict[str, Any]:
    """Align planar CDD profiles to the interface, convert all distances to Å, and plot ΔQ."""
    if not isinstance(series, Sequence) or not series:
        raise ValueError("series must be a non-empty list of CDD profiles")
    plt, _ = _matplotlib()
    normalized = []
    seen = set()
    all_z = []
    rows: list[dict[str, Any]] = []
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
    output = _output_directory(output_dir=output_dir, project_root=project_root, operation="cdd_planar")
    fig, axes = plt.subplots(len(normalized), 1, figsize=(7.4, max(3.0, 2.9 * len(normalized))),
                             sharex=True, squeeze=False, constrained_layout=True)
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
        ax.set_title(item["system"], loc="left", fontsize=10)
        ax.grid(alpha=0.18)
        twin = ax.twinx()
        twin.plot(z, delta_q, linestyle="--", linewidth=1.1, label="ΔQ(z)")
        twin.set_ylabel("Cumulative ΔQ (e)")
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
