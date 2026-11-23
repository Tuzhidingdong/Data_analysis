"""Condition-aware scientific analysis over normalized tabular datasets.

Roles and study design are explicit researcher-confirmed inputs. Numeric work is
performed by Python/SciPy/NumPy; this module never infers experimental meaning
from names, values, dates, or correlations.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import itertools
import json
import math
import os
import random
import shutil
import shlex
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from datetime import datetime, timezone
from importlib.metadata import PackageNotFoundError, version as package_version
from pathlib import Path
from typing import Any, Iterable, Sequence

VERSION = "0.2.0"
DESIGN_TYPES = {
    "randomized_experiment", "blocked_experiment", "paired_design",
    "repeated_measures", "observational_study", "computational_study", "unknown",
}
ROLES = {
    "outcome", "factor", "exposure", "covariate", "block", "time", "axis",
    "sample_id", "sample_name", "experimental_unit", "assignment_unit", "replicate_id",
    "pairing_id", "cluster_id", "other",
}
DATA_TYPES = {"continuous", "categorical", "datetime", "identifier", "boolean", "unknown"}
STOP_STATES = {
    "INSUFFICIENT_DATA", "NOT_ESTIMABLE", "NOT_IDENTIFIABLE",
    "DESIGN_INFORMATION_MISSING", "MODEL_DIAGNOSTICS_FAILED",
}


def _json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read JSON input {path}: {exc}") from exc


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _canonical_hash(value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _installed_version(distribution: str) -> str | None:
    try:
        return package_version(distribution)
    except PackageNotFoundError:
        return None


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def _read_csv(path: Path, delimiter: str | None = None) -> tuple[list[str], list[dict[str, str]], str]:
    if delimiter is None:
        with path.open("r", encoding="utf-8-sig", newline="") as stream:
            sample = stream.read(8192)
        try:
            delimiter = csv.Sniffer().sniff(sample, delimiters=",;\t").delimiter
        except csv.Error as exc:
            raise ValueError("cannot determine CSV delimiter; specify delimiter in analysis_plan.json") from exc
    if delimiter not in {",", ";", "\t"}:
        raise ValueError("delimiter must be comma, semicolon or tab")
    with path.open("r", encoding="utf-8-sig", errors="strict", newline="") as stream:
        reader = csv.DictReader(stream, delimiter=delimiter)
        if not reader.fieldnames:
            raise ValueError("normalized table has no header")
        if len(reader.fieldnames) != len(set(reader.fieldnames)):
            raise ValueError("duplicate column names are not supported")
        rows: list[dict[str, str]] = []
        for line, row in enumerate(reader, start=2):
            if None in row:
                raise ValueError(f"line {line} contains extra fields")
            rows.append({key: (value or "").strip() for key, value in row.items()})
    if not rows:
        raise ValueError("normalized table contains no observation rows")
    return list(reader.fieldnames), rows, delimiter


def _number(value: Any) -> float | None:
    token = str(value if value is not None else "").strip()
    if not token:
        return None
    try:
        result = float(token)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _confirmed(value: Any, label: str) -> None:
    if not isinstance(value, dict) or value.get("status") != "confirmed":
        raise ValueError(f"{label} must be explicitly confirmed by the researcher")
    if value.get("confirmation_method") != "explicit_user_review":
        raise ValueError(f"{label} confirmation_method must be explicit_user_review")
    if not isinstance(value.get("confirmed_by"), str) or not value["confirmed_by"].strip():
        raise ValueError(f"{label} requires confirmed_by")
    try:
        datetime.fromisoformat(str(value.get("confirmed_at", "")).replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{label} confirmed_at must be an ISO-8601 timestamp") from exc


def _validate_design(design: dict[str, Any]) -> dict[str, dict[str, Any]]:
    if design.get("schema_version") != "1.0.0":
        raise ValueError("study_design schema_version must be 1.0.0")
    if design.get("design_type") not in DESIGN_TYPES:
        raise ValueError(f"unsupported design_type: {design.get('design_type')!r}")
    if not isinstance(design.get("study_id"), str) or not design["study_id"].strip():
        raise ValueError("study_design.study_id is required")
    if not isinstance(design.get("dataset_id"), str) or not design["dataset_id"].strip():
        raise ValueError("study_design.dataset_id is required")
    artifact_ids = design.get("source_artifact_ids")
    if not isinstance(artifact_ids, list) or not artifact_ids or any(not isinstance(x, str) or not x.strip() for x in artifact_ids):
        raise ValueError("study_design.source_artifact_ids must contain at least one registered source Artifact ID")
    _confirmed(design.get("confirmation"), "study_design")
    raw_roles = design.get("variable_roles")
    if not isinstance(raw_roles, list) or not raw_roles:
        raise ValueError("study_design.variable_roles must be a non-empty array")
    roles: dict[str, dict[str, Any]] = {}
    for item in raw_roles:
        if not isinstance(item, dict):
            raise ValueError("each variable_roles entry must be an object")
        name, role, data_type = item.get("name"), item.get("role"), item.get("data_type")
        if not isinstance(name, str) or not name.strip():
            raise ValueError("each variable role needs a non-empty name")
        if name in roles:
            raise ValueError(f"duplicate variable role for {name!r}")
        if role not in ROLES:
            raise ValueError(f"unsupported role {role!r} for variable {name!r}")
        if data_type not in DATA_TYPES:
            raise ValueError(f"unsupported data_type {data_type!r} for variable {name!r}")
        if item.get("status", "proposed") != "confirmed":
            raise ValueError(f"variable role for {name!r} is proposed/unconfirmed")
        roles[name] = item
    for field in ("experimental_unit", "assignment_unit", "replicate_id", "pairing_id", "cluster_id", "time_variable", "sample_id", "sample_name"):
        value = design.get(field)
        if value is not None and (not isinstance(value, str) or value not in roles):
            raise ValueError(f"study_design.{field} must name a declared variable role")
    if design.get("sample_id") is not None and roles[design["sample_id"]]["role"] != "sample_id":
        raise ValueError("study_design.sample_id must reference a variable with role sample_id")
    if design.get("sample_name") is not None and roles[design["sample_name"]]["role"] != "sample_name":
        raise ValueError("study_design.sample_name must reference a variable with role sample_name")
    replicate_kind = design.get("replicate_kind")
    if replicate_kind not in (None, "independent", "technical", "unknown"):
        raise ValueError("study_design.replicate_kind must be independent, technical, unknown or null")
    if design.get("replicate_id") is None and replicate_kind not in (None, "unknown"):
        raise ValueError("replicate_kind cannot be declared without a replicate_id variable")
    for field, expected in (
        ("experimental_unit", "experimental_unit"),
        ("assignment_unit", "assignment_unit"),
        ("replicate_id", "replicate_id"),
        ("pairing_id", "pairing_id"),
        ("cluster_id", "cluster_id"),
        ("time_variable", "time"),
    ):
        value = design.get(field)
        if value is not None:
            if field == "assignment_unit" and value == design.get("experimental_unit"):
                if roles[value]["role"] not in {"experimental_unit", "assignment_unit"}:
                    raise ValueError("assignment_unit equal to experimental_unit must reference that declared unit")
            elif roles[value]["role"] != expected:
                raise ValueError(f"{field}={value!r} must have role {expected!r}")
    return roles


def _validate_plan(plan: dict[str, Any], roles: dict[str, dict[str, Any]], headers: Sequence[str]) -> None:
    if plan.get("schema_version") != "1.0.0":
        raise ValueError("analysis_plan schema_version must be 1.0.0")
    if plan.get("status") != "confirmed":
        raise ValueError("analysis_plan status must be confirmed; AI proposals remain proposed/unconfirmed")
    _confirmed(plan.get("confirmation"), "analysis_plan")
    if not isinstance(plan.get("plan_id"), str) or not plan["plan_id"].strip():
        raise ValueError("analysis_plan.plan_id is required")
    if not isinstance(plan.get("research_question"), str) or not plan["research_question"].strip():
        raise ValueError("analysis_plan.research_question is required")
    response = plan.get("response_variables", [])
    factors = plan.get("factors", [])
    covariates = plan.get("covariates", [])
    blocks = plan.get("block_variables", [])
    times = plan.get("time_variables", [])
    for name in response:
        if name in roles and roles[name]["data_type"] != "continuous":
            raise ValueError(f"response variable {name!r} must be declared continuous for the initial plotting/statistics engine")
    for name in factors:
        if name in roles and roles[name]["data_type"] not in {"continuous", "categorical"}:
            raise ValueError(f"factor {name!r} must be declared continuous or categorical")
    for spec in plan.get("models", []):
        if isinstance(spec, dict):
            predictors = spec.get("predictors", [])
            refs = spec.get("reference_levels", {})
            for name in predictors:
                if name in roles and roles[name]["data_type"] == "categorical" and refs.get(name) in (None, ""):
                    raise ValueError(f"model {spec.get('model_id')!r} must explicitly specify reference_levels for categorical predictor {name!r}")
    for field, values in (("response_variables", response), ("factors", factors),
                          ("covariates", covariates), ("block_variables", blocks), ("time_variables", times)):
        if not isinstance(values, list):
            raise ValueError(f"analysis_plan.{field} must be an array")
        for name in values:
            if name not in headers:
                raise ValueError(f"{field} references missing column {name!r}")
            if name not in roles:
                raise ValueError(f"{field} references variable {name!r} with no confirmed role")
            if field == "response_variables" and roles[name]["role"] != "outcome":
                raise ValueError(f"response variable {name!r} must have confirmed outcome role")
            if field == "factors" and roles[name]["role"] not in {"factor", "exposure"}:
                raise ValueError(f"factor {name!r} must have confirmed factor/exposure role")
            if field == "covariates" and roles[name]["role"] not in {"covariate", "block"}:
                raise ValueError(f"covariate {name!r} must have confirmed covariate/block role")
            if field == "block_variables" and roles[name]["role"] != "block":
                raise ValueError(f"block variable {name!r} must have confirmed block role")
            if field == "time_variables" and roles[name]["role"] not in {"time", "axis"}:
                raise ValueError(f"time variable {name!r} must have confirmed time/axis role")
    if not response:
        raise ValueError("at least one confirmed response variable is required")
    for key in ("comparisons", "models", "group_tests"):
        if not isinstance(plan.get(key, []), list):
            raise ValueError(f"analysis_plan.{key} must be an array")
    for spec in plan.get("group_tests", []):
        if not isinstance(spec, dict):
            raise ValueError("each group_tests entry must be an object")
        factor, outcome = spec.get("factor"), spec.get("outcome")
        if factor not in headers or outcome not in headers:
            raise ValueError("group_tests must reference existing factor and outcome columns")
        if factor not in roles or roles[factor]["role"] not in {"factor", "exposure"}:
            raise ValueError("group_tests factor must have a confirmed factor/exposure role")
        if roles[factor]["data_type"] != "categorical":
            raise ValueError("initial multi-group test requires a categorical factor")
        if outcome not in response:
            raise ValueError("group_tests outcome must be a confirmed response variable")
        if spec.get("correction", "holm") not in {"holm"}:
            raise ValueError("initial group_tests supports Holm correction only")
    preferences = plan.get("response_directions", {})
    if not isinstance(preferences, dict):
        raise ValueError("analysis_plan.response_directions must be an object")
    for outcome, preference in preferences.items():
        if outcome not in response:
            raise ValueError(f"response_directions references undeclared response {outcome!r}")
        if preference not in {"higher_is_better", "lower_is_better", "unknown"}:
            raise ValueError(
                f"response_directions[{outcome!r}] must be higher_is_better, lower_is_better or unknown"
            )
    options = plan.get("hypothesis_options", {})
    if not isinstance(options, dict):
        raise ValueError("analysis_plan.hypothesis_options must be an object")
    maximum = options.get("max_candidates", 500)
    if not isinstance(maximum, int) or isinstance(maximum, bool) or maximum < 1:
        raise ValueError("hypothesis_options.max_candidates must be a positive integer")


def _rows_with_numeric(rows: Sequence[dict[str, str]], variable: str) -> tuple[list[tuple[int, float, dict[str, str]]], int, int]:
    result: list[tuple[int, float, dict[str, str]]] = []
    missing = invalid = 0
    for index, row in enumerate(rows, start=2):
        raw = row.get(variable, "")
        value = _number(raw)
        if not raw:
            missing += 1
        elif value is None:
            invalid += 1
        else:
            result.append((index, value, row))
    return result, missing, invalid


def _profiles(rows: Sequence[dict[str, str]], headers: Sequence[str], roles: dict[str, dict[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for name in headers:
        values = [row.get(name, "") for row in rows]
        nonempty = [value for value in values if value != ""]
        record: dict[str, Any] = {
            "role": roles.get(name, {}).get("role", "undeclared"),
            "data_type": roles.get(name, {}).get("data_type", "unknown"),
            "observation_count": len(rows),
            "non_missing_count": len(nonempty),
            "missing_count": len(rows) - len(nonempty),
            "unique_value_count": len(set(nonempty)),
        }
        if roles.get(name, {}).get("data_type") == "continuous":
            numeric, missing, invalid = _rows_with_numeric(rows, name)
            vals = [item[1] for item in numeric]
            record.update({
                "numeric_count": len(vals), "missing_count": missing, "invalid_count": invalid,
                "minimum": min(vals) if vals else None, "maximum": max(vals) if vals else None,
                "mean": sum(vals) / len(vals) if vals else None,
            })
        result[name] = record
    return result


def _group_summary(rows: Sequence[dict[str, str]], factor: str, outcome: str) -> list[dict[str, Any]]:
    groups: dict[str, list[float]] = defaultdict(list)
    excluded = 0
    for row in rows:
        value = _number(row.get(outcome))
        group = row.get(factor, "")
        if value is None or group == "":
            excluded += 1
            continue
        groups[group].append(value)
    return [
        {
            "factor": factor, "level": level, "n_observations": len(values),
            "mean": sum(values) / len(values),
            "minimum": min(values), "maximum": max(values),
            "sample_std": (math.sqrt(sum((v - sum(values) / len(values)) ** 2 for v in values) / (len(values) - 1))
                           if len(values) > 1 else None),
            "excluded_rows": excluded,
        }
        for level, values in sorted(groups.items())
    ]


def _pearson(rows: Sequence[dict[str, str]], x_name: str, y_name: str) -> dict[str, Any]:
    pairs = [(x, y) for row in rows if (x := _number(row.get(x_name))) is not None
             and (y := _number(row.get(y_name))) is not None]
    if len(pairs) < 3:
        return {"n_observations": len(pairs), "correlation": None, "status": "INSUFFICIENT_DATA"}
    xs, ys = [p[0] for p in pairs], [p[1] for p in pairs]
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    sx = math.sqrt(sum((v - mx) ** 2 for v in xs))
    sy = math.sqrt(sum((v - my) ** 2 for v in ys))
    if sx == 0 or sy == 0:
        return {"n_observations": len(pairs), "correlation": None, "status": "NOT_ESTIMABLE"}
    return {
        "n_observations": len(pairs),
        "correlation": sum((x - mx) * (y - my) for x, y in pairs) / (sx * sy),
        "status": "COMPLETED",
        "interpretation": "exploratory association only; not a causal effect",
    }


def _figure_annotation_state(skill_path: str | None, command: str | None, manifest_path: Path) -> dict[str, Any]:
    """Invoke an explicitly configured wrapper for the existing annotation Skill.

    The wrapper contract is argv: WRAPPER --manifest ABSOLUTE_PATH. The wrapper
    must update the same manifest and set qc_status=PASS for every generated
    figure only after its own checks have succeeded.
    """
    selected = skill_path or os.environ.get("DA_FIGURE_ANNOTATION_SKILL")
    located = False
    resolved = None
    if selected:
        path = Path(selected).expanduser()
        if path.is_dir():
            candidate = path / "SKILL.md"
            if candidate.is_file():
                located, resolved = True, str(candidate.resolve())
        elif path.is_file():
            located, resolved = True, str(path.resolve())
    raw_command = command or os.environ.get("DA_FIGURE_ANNOTATION_COMMAND")
    raw_command_json = os.environ.get("DA_FIGURE_ANNOTATION_COMMAND_JSON")
    state: dict[str, Any] = {
        "skill_path": resolved,
        "skill_located": located,
        "skill_version": os.environ.get("DA_FIGURE_ANNOTATION_VERSION"),
        "invocation_interface": "wrapper_argv_with_--manifest",
        "contract_version": "1.0.0",
        "status": "SKILL_NOT_LOCATED" if not located else "LOCATED_NOT_INVOKED",
        "details": "The wrapper adapts the existing Skill; Data_analysis does not duplicate its styling or QC rules.",
    }
    if (raw_command or raw_command_json) and located:
        try:
            if raw_command_json:
                argv = json.loads(raw_command_json)
                if not isinstance(argv, list) or not argv or not all(isinstance(x, str) and x for x in argv):
                    raise ValueError("DA_FIGURE_ANNOTATION_COMMAND_JSON must be a non-empty JSON string array")
            else:
                argv = shlex.split(raw_command, posix=(os.name != "nt"))
            if not argv:
                raise ValueError("figure annotation wrapper command is empty")
            before = _json(manifest_path)
            expected_ids = {
                item.get("figure_id") for item in before.get("figures", [])
                if item.get("status") == "GENERATED"
            }
            completed = subprocess.run(
                [*argv, "--manifest", str(manifest_path.resolve())],
                text=True, capture_output=True, check=False, timeout=300, shell=False,
            )
            qc_pass = False
            if completed.returncode == 0 and manifest_path.is_file():
                returned_manifest = _json(manifest_path)
                returned_figures = {
                    item.get("figure_id"): item for item in returned_manifest.get("figures", [])
                    if item.get("status") == "GENERATED"
                }
                qc_pass = bool(expected_ids) and expected_ids.issubset(returned_figures) and all(
                    returned_figures[figure_id].get("qc_status") == "PASS"
                    for figure_id in expected_ids
                )
            state.update({
                "status": "QC_PASS" if qc_pass else (
                    "INVOCATION_FAILED" if completed.returncode != 0 else "INVOKED_QC_UNVERIFIED"
                ),
                "return_code": completed.returncode,
                "per_figure_qc_verified": qc_pass,
                "expected_figure_ids": sorted(expected_ids),
                "stdout": completed.stdout[-4000:],
                "stderr": completed.stderr[-4000:],
            })
        except (OSError, subprocess.TimeoutExpired, ValueError, json.JSONDecodeError) as exc:
            state.update({"status": "INVOCATION_FAILED", "error": str(exc)})
    elif (raw_command or raw_command_json) and not located:
        state["status"] = "BLOCKED_SKILL_NOT_LOCATED"
        state["details"] = "Invocation is blocked until the existing Skill file is located."
    return state


def _configure_plot_fonts() -> dict[str, Any]:
    """Prefer installed CJK-capable fonts without changing the annotation Skill's styling."""
    try:
        import matplotlib
        from matplotlib import font_manager
    except ImportError:
        return {"status": "MATPLOTLIB_UNAVAILABLE", "cjk_fonts": []}
    candidates = [
        "Microsoft YaHei", "SimHei", "Noto Sans CJK SC", "Noto Sans SC",
        "WenQuanYi Micro Hei", "Arial Unicode MS",
    ]
    available = []
    for name in candidates:
        try:
            font_manager.findfont(font_manager.FontProperties(family=name), fallback_to_default=False)
            available.append(name)
        except (ValueError, RuntimeError):
            continue
    matplotlib.rcParams["font.family"] = "sans-serif"
    matplotlib.rcParams["font.sans-serif"] = [*available, "DejaVu Sans"]
    return {
        "status": "CJK_FONT_AVAILABLE" if available else "CJK_FONT_NOT_AVAILABLE",
        "cjk_fonts": available,
        "fallback": "DejaVu Sans",
    }


def _plot_one(
    rows: Sequence[dict[str, str]], outcome: str, factor: str, factor_type: str,
    plot_dir: Path, figure_id: str,
) -> tuple[dict[str, Any], str]:
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except ImportError as exc:
        raise RuntimeError("matplotlib is required; install the science-analysis extra") from exc
    font_support = _configure_plot_fonts()
    selected = []
    for source_row, row in enumerate(rows, start=2):
        y = _number(row.get(outcome))
        x = _number(row.get(factor)) if factor_type == "continuous" else row.get(factor)
        if y is None or x is None or x == "":
            continue
        selected.append({"source_row": source_row, "x": x, "y": y})
    if not selected:
        return {"figure_id": figure_id, "status": "INSUFFICIENT_DATA", "outcome": outcome, "factor": factor}, ""
    fig, ax = plt.subplots()
    if factor_type == "continuous":
        xs = [float(item["x"]) for item in selected]
        ys = [float(item["y"]) for item in selected]
        ax.scatter(xs, ys, alpha=0.8)
        ax.set_xlabel(factor)
        ax.set_ylabel(outcome)
        ax.set_title(f"{outcome} vs {factor} (exploratory)")
    else:
        levels = sorted({str(item["x"]) for item in selected})
        values = [[float(item["y"]) for item in selected if str(item["x"]) == level] for level in levels]
        rng = random.Random(0)
        for index, level_values in enumerate(values, start=1):
            jitter = [index + rng.uniform(-0.08, 0.08) for _ in level_values]
            ax.scatter(jitter, level_values, alpha=0.75)
        if len(levels) > 1:
            ax.boxplot(values, positions=list(range(1, len(levels) + 1)), widths=0.45, showfliers=True)
            if all(len(group) >= 5 for group in values):
                ax.violinplot(values, positions=list(range(1, len(levels) + 1)), widths=0.7,
                              showmeans=False, showmedians=False, showextrema=False)
        ax.set_xticks(list(range(1, len(levels) + 1)), levels)
        ax.set_xlabel(factor)
        ax.set_ylabel(outcome)
        ax.set_title(f"{outcome} by {factor} (exploratory)")
    data_path = plot_dir / f"{figure_id.lower()}_plot_data.csv"
    with data_path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=["source_row", "x", "y"])
        writer.writeheader()
        writer.writerows(selected)
    figure_path = plot_dir.parent / f"{figure_id.lower()}.png"
    fig.savefig(figure_path, dpi=150)
    plt.close(fig)
    digest = _sha256(figure_path)
    return ({
        "figure_id": figure_id, "status": "GENERATED", "figure_type": "strip_box" if factor_type == "categorical" else "scatter",
        "outcome": outcome, "factor": factor, "factor_type": factor_type,
        "included_rows": len(selected), "excluded_rows": len(rows) - len(selected),
        "plot_font_support": font_support,
        "plot_data_path": str(data_path.relative_to(plot_dir.parent.parent)), "plot_data_sha256": _sha256(data_path),
        "image_path": str(figure_path.relative_to(plot_dir.parent.parent)), "image_sha256": digest,
        "source_row_locators": [item["source_row"] for item in selected],
    }, str(figure_path))



def _explore(
    rows: list[dict[str, str]], headers: list[str], roles: dict[str, dict[str, Any]],
    design: dict[str, Any], plan: dict[str, Any], output: Path,
    skill_path: str | None, annotation_command: str | None,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    profiles = _profiles(rows, headers, roles)
    correlations = []
    for outcome in plan["response_variables"]:
        for factor in plan.get("factors", []):
            if roles[factor]["data_type"] == "continuous" and roles[outcome]["data_type"] == "continuous":
                correlations.append({"outcome": outcome, "factor": factor, **_pearson(rows, factor, outcome)})
    group_summaries = []
    for outcome in plan["response_variables"]:
        for factor in plan.get("factors", []):
            if roles[factor]["data_type"] == "categorical":
                group_summaries.extend(_group_summary(rows, factor, outcome))
    balance = []
    for factor in plan.get("factors", []):
        if roles[factor]["data_type"] == "categorical":
            counts = Counter(row.get(factor, "") or "__MISSING__" for row in rows)
            balance.append({
                "factor": factor, "level_counts": dict(sorted(counts.items())),
                "minimum_group_n": min(counts.values()) if counts else 0,
                "maximum_group_n": max(counts.values()) if counts else 0,
                "imbalance_ratio": (max(counts.values()) / min(counts.values())) if counts and min(counts.values()) else None,
            })
    figures: list[dict[str, Any]] = []
    image_paths: list[str] = []
    plot_font_support = _configure_plot_fonts()
    plot_root = output / "figures"
    plot_data = plot_root / "plot_data"
    plot_data.mkdir(parents=True, exist_ok=True)
    counter = 1
    for outcome in plan["response_variables"]:
        for factor in plan.get("factors", []):
            if factor == outcome:
                continue
            fig_id = f"FIG-{counter:03d}"
            item, image_path = _plot_one(
                rows, outcome, factor, roles[factor]["data_type"], plot_data, fig_id,
            )
            figures.append(item)
            if image_path:
                image_paths.append(str(Path(image_path).relative_to(plot_root.parent)))
            counter += 1
    # Two-factor interaction exploration is descriptive: no fitted interaction is implied.
    factors = plan.get("factors", [])
    if len(factors) >= 2:
        try:
            import matplotlib
            matplotlib.use("Agg")
            import matplotlib.pyplot as plt
            first, second = factors[0], factors[1]
            if roles[first]["data_type"] == "categorical" and roles[second]["data_type"] == "categorical":
                for outcome in plan["response_variables"]:
                    levels_a = sorted({row.get(first, "") for row in rows if row.get(first, "")})
                    levels_b = sorted({row.get(second, "") for row in rows if row.get(second, "")})
                    if levels_a and levels_b:
                        fig, ax = plt.subplots()
                        for level_b in levels_b:
                            means = []
                            for level_a in levels_a:
                                vals = [_number(row.get(outcome)) for row in rows
                                        if row.get(first) == level_a and row.get(second) == level_b]
                                usable = [value for value in vals if value is not None]
                                means.append(sum(usable) / len(usable) if usable else float("nan"))
                            ax.plot(levels_a, means, marker="o", label=level_b)
                        ax.set_xlabel(first); ax.set_ylabel(outcome)
                        ax.set_title(f"Exploratory condition interaction: {first} × {second}")
                        ax.legend(title=second)
                        fig_id = f"FIG-{counter:03d}"
                        path = plot_root / f"{fig_id.lower()}.png"
                        fig.savefig(path, dpi=150); plt.close(fig)
                        data_path = plot_data / f"{fig_id.lower()}_plot_data.csv"
                        with data_path.open("w", encoding="utf-8", newline="") as stream:
                            writer = csv.DictWriter(stream, fieldnames=[first, second, outcome, "n"])
                            writer.writeheader()
                            for a in levels_a:
                                for b in levels_b:
                                    vals = [_number(row.get(outcome)) for row in rows if row.get(first) == a and row.get(second) == b]
                                    vals = [v for v in vals if v is not None]
                                    writer.writerow({first: a, second: b, outcome: sum(vals) / len(vals) if vals else "", "n": len(vals)})
                        figures.append({
                            "figure_id": fig_id, "status": "GENERATED", "figure_type": "interaction_means",
                            "outcome": outcome, "factors": [first, second],
                            "included_rows": sum(1 for row in rows if _number(row.get(outcome)) is not None),
                            "plot_font_support": plot_font_support,
                            "source_row_locators": [
                                index for index, row in enumerate(rows, start=2)
                                if _number(row.get(outcome)) is not None
                                and row.get(first, "") and row.get(second, "")
                            ],
                            "image_path": str(path.relative_to(plot_root.parent)), "image_sha256": _sha256(path),
                            "plot_data_path": str(data_path.relative_to(plot_root.parent)), "plot_data_sha256": _sha256(data_path),
                        })
                        image_paths.append(str(path.relative_to(plot_root.parent))); counter += 1
        except ImportError:
            pass
    from .sample_time_series import build_sample_time_series
    sample_time_series = build_sample_time_series(
        rows, roles, design, plan, output, plot_root, counter,
        plot_font_support=plot_font_support,
    )
    figures.extend(sample_time_series.get("figures", []))
    image_paths.extend(sample_time_series.get("image_paths", []))
    from .hypothesis_discovery import discover_hypotheses, write_hypothesis_outputs
    hypothesis_discovery = discover_hypotheses(rows, roles, design, plan)
    hypothesis_output_paths = write_hypothesis_outputs(hypothesis_discovery, output)
    annotation_manifest_path = output / "figures" / "plot_manifest.json"
    manifest = {
        "schema_version": "1.0.0", "annotation_contract_version": "1.0.0",
        "dataset_id": design["dataset_id"],
        "source_sha256": design.get("source_sha256"), "figures": figures,
        "plot_font_support": plot_font_support,
        "figure_annotation": {"adapter": "external_existing_skill", "status": "PENDING"},
        "image_files": image_paths,
    }
    _write_json(annotation_manifest_path, manifest)
    annotation = _figure_annotation_state(skill_path, annotation_command, annotation_manifest_path)
    # Preserve per-figure QC attestations written by the external Skill.
    if annotation.get("status") == "QC_PASS" and annotation_manifest_path.is_file():
        returned_manifest = _json(annotation_manifest_path)
        if isinstance(returned_manifest.get("figures"), list):
            manifest["figures"] = returned_manifest["figures"]
    manifest["figure_annotation"] = annotation
    _write_json(annotation_manifest_path, manifest)
    summary = {
        "schema_version": "1.0.0", "dataset_id": design["dataset_id"],
        "input_row_count": len(rows), "observation_count": len(rows),
        "independent_experimental_n": None,
        "profiles": profiles, "group_summaries": group_summaries,
        "continuous_associations": correlations, "group_balance": balance,
        "sample_time_series": sample_time_series, "figures": figures,
        "hypothesis_discovery": hypothesis_discovery,
        "hypothesis_output_paths": hypothesis_output_paths,
        "figure_annotation": annotation,
        "interpretation_boundary": "Exploratory observations/associations only; no causal interpretation.",
    }
    unit_name = design.get("experimental_unit")
    if unit_name and all(row.get(unit_name, "") for row in rows):
        unique = len({row[unit_name] for row in rows})
        summary["experimental_unit_count"] = unique
        if unique == len(rows) and isinstance(design.get("independence"), dict) and design["independence"].get("status") == "confirmed":
            summary["independent_experimental_n"] = unique
    return summary, manifest, annotation


def _independent_rows(
    rows: Sequence[dict[str, str]], design: dict[str, Any], roles: dict[str, dict[str, Any]],
) -> tuple[list[dict[str, str]] | None, str | None]:
    unit = design.get("experimental_unit")
    if not unit or unit not in roles:
        return None, "DESIGN_INFORMATION_MISSING: an explicitly confirmed experimental_unit is required"
    identifiers = [row.get(unit, "") for row in rows]
    if not all(identifiers):
        return None, "NOT_ESTIMABLE: experimental_unit identifiers are missing"
    if len(set(identifiers)) != len(identifiers):
        return None, "NOT_ESTIMABLE: repeated observations per experimental unit require a repeated/cluster-aware model"
    assignment_unit = design.get("assignment_unit")
    if assignment_unit:
        assignment_values = [row.get(assignment_unit, "") for row in rows]
        if not all(assignment_values):
            return None, "NOT_ESTIMABLE: assignment-unit identifiers are missing"
        assignment_to_units: dict[str, set[str]] = defaultdict(set)
        unit_to_assignments: dict[str, set[str]] = defaultdict(set)
        for assignment_id, unit_id in zip(assignment_values, identifiers):
            assignment_to_units[assignment_id].add(unit_id)
            unit_to_assignments[unit_id].add(assignment_id)
        if any(len(values) > 1 for values in assignment_to_units.values()):
            return None, "NOT_ESTIMABLE: treatment is assigned to clusters containing multiple experimental units; cluster-aware inference is required"
        if any(len(values) > 1 for values in unit_to_assignments.values()):
            return None, "NOT_ESTIMABLE: an experimental unit maps to multiple assignment units"

    cluster = design.get("cluster_id")
    if cluster:
        clusters = [row.get(cluster, "") for row in rows]
        if not all(clusters) or len(set(clusters)) != len(clusters):
            return None, "NOT_ESTIMABLE: clustered observations require a cluster-aware inference method"
    return list(rows), None


def _welch(values_a: Sequence[float], values_b: Sequence[float], label_a: str, label_b: str) -> dict[str, Any]:
    if len(values_a) < 2 or len(values_b) < 2:
        return {"status": "INSUFFICIENT_DATA", "n_control": len(values_a), "n_treatment": len(values_b)}
    try:
        import numpy as np
        from scipy import stats
    except ImportError:
        return {"status": "DEPENDENCY_MISSING", "required": "numpy and scipy"}
    a, b = np.asarray(values_a, dtype=float), np.asarray(values_b, dtype=float)
    ma, mb = float(np.mean(a)), float(np.mean(b))
    va, vb = float(np.var(a, ddof=1)), float(np.var(b, ddof=1))
    se2 = va / len(a) + vb / len(b)
    if se2 <= 0:
        return {"status": "NOT_ESTIMABLE", "reason": "zero estimated sampling variance"}
    df = se2 ** 2 / ((va / len(a)) ** 2 / (len(a) - 1) + (vb / len(b)) ** 2 / (len(b) - 1))
    statistic = (mb - ma) / math.sqrt(se2)
    p_value = float(2 * stats.t.sf(abs(statistic), df))
    critical = float(stats.t.ppf(0.975, df))
    difference = mb - ma
    return {
        "status": "COMPLETED", "method": "Welch_two_sample_t_test",
        "control_label": label_a, "treatment_label": label_b,
        "n_control_independent_units": len(a), "n_treatment_independent_units": len(b),
        "control_mean": ma, "treatment_mean": mb, "mean_difference_treatment_minus_control": difference,
        "standard_error": math.sqrt(se2), "degrees_of_freedom": df, "t_statistic": statistic,
        "p_value": p_value, "confidence_level": 0.95,
        "confidence_interval_95": [difference - critical * math.sqrt(se2), difference + critical * math.sqrt(se2)],
        "variance_assumption": "unequal variances allowed",
        "standardized_mean_difference_hedges_g": (
            (difference / math.sqrt(((len(a) - 1) * va + (len(b) - 1) * vb) / (len(a) + len(b) - 2)))
            * (1 - 3 / (4 * (len(a) + len(b) - 2) - 1))
            if len(a) + len(b) > 3 and ((len(a) - 1) * va + (len(b) - 1) * vb) > 0
            else None
        ),
        "standardized_effect_name": "Hedges_g_pooled_within_group_SD",
    }


def _welch_anova(groups: dict[str, list[float]]) -> dict[str, Any]:
    """Welch one-way ANOVA; requires at least three groups with non-zero within-group variance."""
    usable = {name: values for name, values in groups.items() if values}
    k = len(usable)
    if k < 3 or any(len(values) < 2 for values in usable.values()):
        return {"status": "INSUFFICIENT_DATA", "group_count": k,
                "group_sizes": {name: len(values) for name, values in usable.items()}}
    try:
        import numpy as np
        from scipy import stats
    except ImportError:
        return {"status": "DEPENDENCY_MISSING", "required": "numpy and scipy"}
    details = {}
    weights = {}
    for name, values in usable.items():
        arr = np.asarray(values, dtype=float)
        variance = float(np.var(arr, ddof=1))
        if not math.isfinite(variance) or variance <= 0:
            return {"status": "NOT_ESTIMABLE", "reason": f"zero or invalid within-group variance for level {name!r}"}
        n = len(arr)
        mean = float(np.mean(arr))
        weight = n / variance
        details[name] = {"n": n, "mean": mean, "sample_variance": variance, "weight": weight}
        weights[name] = weight
    total_weight = sum(weights.values())
    weighted_mean = sum(weights[name] * details[name]["mean"] for name in usable) / total_weight
    correction = sum(
        (1 - weights[name] / total_weight) ** 2 / (details[name]["n"] - 1)
        for name in usable
    )
    if correction <= 0:
        return {"status": "NOT_ESTIMABLE", "reason": "Welch ANOVA denominator correction is zero"}
    numerator = sum(
        weights[name] * (details[name]["mean"] - weighted_mean) ** 2
        for name in usable
    ) / (k - 1)
    denominator = 1 + (2 * (k - 2) / (k * k - 1)) * correction
    statistic = numerator / denominator
    df1 = k - 1
    df2 = (k * k - 1) / (3 * correction)
    p_value = float(stats.f.sf(statistic, df1, df2))
    return {
        "status": "COMPLETED", "method": "Welch_one_way_ANOVA",
        "group_count": k, "groups": details,
        "f_statistic": statistic, "df_between": df1, "df_within_approx": df2,
        "p_value": p_value,
        "variance_assumption": "unequal variances allowed",
    }


def _paired_ttest(
    rows: Sequence[dict[str, str]], pairing_id: str, factor: str, outcome: str,
    control: str, treatment: str,
) -> dict[str, Any]:
    pairs: dict[str, dict[str, float]] = defaultdict(dict)
    incomplete_rows = 0
    for row in rows:
        pair = row.get(pairing_id, "")
        value = _number(row.get(outcome))
        level = row.get(factor, "")
        if not pair or value is None or level not in {control, treatment}:
            incomplete_rows += 1
            continue
        if level in pairs[pair]:
            return {"status": "NOT_ESTIMABLE", "reason": f"duplicate {level!r} observation within pair {pair!r}"}
        pairs[pair][level] = value
    differences = [
        values[treatment] - values[control]
        for values in pairs.values()
        if set(values) == {control, treatment}
    ]
    incomplete_pairs = len(pairs) - len(differences)
    if len(differences) < 2:
        return {"status": "INSUFFICIENT_DATA", "n_complete_pairs": len(differences),
                "n_incomplete_pairs": incomplete_pairs}
    try:
        import numpy as np
        from scipy import stats
    except ImportError:
        return {"status": "DEPENDENCY_MISSING", "required": "numpy and scipy"}
    array = np.asarray(differences, dtype=float)
    mean_diff = float(np.mean(array))
    sd = float(np.std(array, ddof=1))
    se = sd / math.sqrt(len(array))
    if se <= 0:
        return {"status": "NOT_ESTIMABLE", "reason": "paired differences have zero estimated variance"}
    df = len(array) - 1
    t_value = mean_diff / se
    critical = float(stats.t.ppf(0.975, df))
    return {
        "status": "COMPLETED", "method": "paired_t_test",
        "control_label": control, "treatment_label": treatment,
        "n_complete_pairs": len(differences), "n_incomplete_pairs": incomplete_pairs,
        "mean_difference_treatment_minus_control": mean_diff,
        "standard_deviation_of_paired_differences": sd, "standard_error": se,
        "degrees_of_freedom": df, "t_statistic": t_value,
        "p_value": float(2 * stats.t.sf(abs(t_value), df)),
        "confidence_level": 0.95,
        "confidence_interval_95": [mean_diff - critical * se, mean_diff + critical * se],
        "pairing_variable": pairing_id,
    }


def _holm_adjust(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Attach Holm step-down adjusted p-values without changing raw p-values."""
    valid = [(index, item.get("p_value")) for index, item in enumerate(results)
             if isinstance(item.get("p_value"), (int, float))]
    ordered = sorted(valid, key=lambda pair: pair[1])
    m = len(ordered)
    previous = 0.0
    adjusted: dict[int, float] = {}
    for rank, (index, p_value) in enumerate(ordered):
        current = min(1.0, (m - rank) * float(p_value))
        previous = max(previous, current)
        adjusted[index] = previous
    for index, item in enumerate(results):
        item["p_value_holm_adjusted"] = adjusted.get(index)
    return results


def _design_matrix(
    rows: Sequence[dict[str, str]], roles: dict[str, dict[str, Any]],
    predictors: Sequence[str], interactions: Sequence[Sequence[str]] = (),
    reference_levels: dict[str, str] | None = None,
) -> tuple[Any, list[str], list[dict[str, Any]], list[int]]:
    import numpy as np
    reference_levels = reference_levels or {}
    kept: list[dict[str, str]] = []
    source_indices: list[int] = []
    for index, row in enumerate(rows):
        if all((row.get(name, "") != "" and
                (roles[name]["data_type"] != "continuous" or _number(row.get(name)) is not None))
               for name in predictors):
            kept.append(row); source_indices.append(index)
    if not kept:
        return np.empty((0, 0)), [], [], []
    columns: list[Any] = [np.ones(len(kept))]
    names = ["Intercept"]
    encoders: list[dict[str, Any]] = []
    encoded_by_name: dict[str, list[tuple[str, Any]]] = {}
    for name in predictors:
        dtype = roles[name]["data_type"]
        if dtype == "continuous":
            values = np.asarray([float(row[name]) for row in kept], dtype=float)
            columns.append(values); names.append(name)
            encoded_by_name[name] = [(name, values)]
            encoders.append({"variable": name, "type": "continuous"})
        elif dtype == "categorical":
            levels = sorted({row[name] for row in kept})
            reference = reference_levels.get(name, levels[0])
            if reference not in levels:
                return np.empty((0, 0)), [], [], []
            encoded = []
            for level in levels:
                if level == reference:
                    continue
                values = np.asarray([1.0 if row[name] == level else 0.0 for row in kept])
                label = f"{name}[{level}]"
                columns.append(values); names.append(label); encoded.append((label, values))
            encoded_by_name[name] = encoded
            encoders.append({"variable": name, "type": "categorical", "levels": levels, "reference": reference})
        else:
            raise ValueError(f"model predictor {name!r} needs continuous or categorical data_type")
    for pair in interactions:
        if len(pair) != 2 or pair[0] not in predictors or pair[1] not in predictors or pair[0] == pair[1]:
            raise ValueError(f"invalid pre-specified interaction term: {pair!r}")
        left, right = pair
        if not encoded_by_name[left] or not encoded_by_name[right]:
            continue
        for (left_name, left_values), (right_name, right_values) in itertools.product(encoded_by_name[left], encoded_by_name[right]):
            name = f"{left_name}:{right_name}"
            values = left_values * right_values
            columns.append(values); names.append(name)
    return np.column_stack(columns), names, encoders, source_indices


def _fit_ols(
    rows: Sequence[dict[str, str]], roles: dict[str, dict[str, Any]], outcome: str,
    predictors: Sequence[str], interactions: Sequence[Sequence[str]] = (),
    reference_levels: dict[str, str] | None = None,
) -> dict[str, Any]:
    try:
        import numpy as np
        from scipy import stats
    except ImportError:
        return {"status": "DEPENDENCY_MISSING", "required": "numpy and scipy"}
    valid_y_rows = [row for row in rows if _number(row.get(outcome)) is not None]
    matrix, names, encoders, source_indices = _design_matrix(
        valid_y_rows, roles, predictors, interactions, reference_levels,
    )
    selected_rows = [valid_y_rows[index] for index in source_indices]
    y = np.asarray([float(row[outcome]) for row in selected_rows], dtype=float)
    if matrix.size == 0 or len(y) <= matrix.shape[1]:
        return {"status": "INSUFFICIENT_DATA", "n_observations": len(y), "parameter_count": matrix.shape[1] if matrix.ndim == 2 else 0}
    rank = int(np.linalg.matrix_rank(matrix))
    if rank != matrix.shape[1]:
        return {"status": "NOT_ESTIMABLE", "reason": "model matrix is rank deficient; no predictor was silently removed",
                "matrix_rank": rank, "parameter_count": int(matrix.shape[1])}
    df_resid = len(y) - matrix.shape[1]
    if df_resid <= 0:
        return {"status": "INSUFFICIENT_DATA", "reason": "no residual degrees of freedom"}
    beta, _, _, _ = np.linalg.lstsq(matrix, y, rcond=None)
    residuals = y - matrix @ beta
    sse = float(residuals @ residuals)
    sst = float(((y - y.mean()) ** 2).sum())
    if sst <= 0:
        return {"status": "NOT_ESTIMABLE", "reason": "outcome has zero total variance"}
    sigma2 = sse / df_resid
    covariance = sigma2 * np.linalg.inv(matrix.T @ matrix)
    se = np.sqrt(np.diag(covariance))
    coefficients = []
    for name, estimate, standard_error in zip(names, beta, se):
        t_value = float(estimate / standard_error) if standard_error > 0 else None
        p_value = float(2 * stats.t.sf(abs(t_value), df_resid)) if t_value is not None else None
        critical = float(stats.t.ppf(0.975, df_resid))
        coefficients.append({
            "term": name, "estimate": float(estimate), "standard_error": float(standard_error),
            "t_statistic": t_value, "p_value": p_value,
            "confidence_interval_95": [float(estimate - critical * standard_error), float(estimate + critical * standard_error)],
        })
    return {
        "status": "COMPLETED", "method": "ordinary_least_squares",
        "outcome": outcome, "predictors": list(predictors), "interactions": [list(x) for x in interactions],
        "n_observations": len(y), "parameter_count": int(matrix.shape[1]), "residual_df": df_resid,
        "r_squared": 1 - sse / sst, "adjusted_r_squared": 1 - (sse / sst) * (len(y) - 1) / df_resid,
        "residual_rmse": math.sqrt(sse / df_resid),
        "condition_number": float(np.linalg.cond(matrix)),
        "coefficients": coefficients, "encoders": encoders,
        "diagnostics": {
            "matrix_rank": rank, "matrix_columns": names,
            "high_condition_number_warning": bool(np.linalg.cond(matrix) > 1e8),
            "residual_mean": float(np.mean(residuals)),
            "residual_sd": float(np.std(residuals, ddof=1)) if len(residuals) > 1 else None,
            "assumption_note": "Classical OLS standard errors assume independent errors and a correctly specified linear model; inspect residuals and study design.",
        },
    }


def _inference(
    rows: list[dict[str, str]], roles: dict[str, dict[str, Any]],
    design: dict[str, Any], plan: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    comparisons: list[dict[str, Any]] = []
    group_tests: list[dict[str, Any]] = []
    models: list[dict[str, Any]] = []
    diagnostics: list[dict[str, Any]] = []
    paired_design = design.get("design_type") == "paired_design"
    if paired_design:
        pairing = design.get("pairing_id")
        if not pairing or roles.get(pairing, {}).get("role") != "pairing_id":
            stop_reason = "DESIGN_INFORMATION_MISSING: paired comparisons require a confirmed pairing_id"
            eligible_rows = None
        else:
            stop_reason, eligible_rows = None, rows
    else:
        eligible_rows, stop_reason = _independent_rows(rows, design, roles)
    if stop_reason:
        status = "DESIGN_INFORMATION_MISSING" if stop_reason.startswith("DESIGN_INFORMATION_MISSING") else "NOT_ESTIMABLE"
        return (
            {"schema_version": "1.0.0", "status": status, "comparisons": [], "group_tests": [], "warnings": [stop_reason]},
            {"schema_version": "1.0.0", "status": status, "models": []},
            {"schema_version": "1.0.0", "status": status, "diagnostics": []},
        )
    for spec in plan.get("comparisons", []):
        factor, outcome = spec.get("factor"), spec.get("outcome")
        control, treatment = str(spec.get("control")), str(spec.get("treatment"))
        if factor not in roles or outcome not in roles or factor not in plan.get("factors", []) or outcome not in plan.get("response_variables", []):
            comparisons.append({"status": "NOT_ESTIMABLE", "reason": "comparison variables must be confirmed in the plan"})
            continue
        if roles[factor]["data_type"] != "categorical":
            comparisons.append({"status": "NOT_ESTIMABLE", "reason": "initial group comparison requires a categorical factor"})
            continue
        if paired_design:
            result = _paired_ttest(rows, design["pairing_id"], factor, outcome, control, treatment)
            result.update({"factor": factor, "outcome": outcome, "independent_unit": design.get("experimental_unit")})
        else:
            groups: dict[str, list[float]] = defaultdict(list)
            for row in eligible_rows or []:
                value = _number(row.get(outcome))
                if value is not None and row.get(factor) in {control, treatment}:
                    groups[row[factor]].append(value)
            result = _welch(groups.get(control, []), groups.get(treatment, []), control, treatment)
            result.update({"factor": factor, "outcome": outcome, "independent_unit": design.get("experimental_unit")})
        comparisons.append(result)
    for spec in plan.get("group_tests", []):
        factor, outcome = spec["factor"], spec["outcome"]
        if paired_design:
            group_tests.append({"status": "NOT_ESTIMABLE", "factor": factor, "outcome": outcome,
                                "reason": "multi-group Welch ANOVA does not support paired observations"})
            continue
        groups: dict[str, list[float]] = defaultdict(list)
        for row in eligible_rows or []:
            value = _number(row.get(outcome))
            level = row.get(factor, "")
            if value is not None and level:
                groups[level].append(value)
        result = _welch_anova(groups)
        pairwise: list[dict[str, Any]] = []
        if result.get("status") == "COMPLETED" and spec.get("pairwise", False):
            levels = sorted(groups)
            for left_index in range(len(levels)):
                for right_index in range(left_index + 1, len(levels)):
                    left, right = levels[left_index], levels[right_index]
                    contrast = _welch(groups[left], groups[right], left, right)
                    contrast.update({"control_label": left, "treatment_label": right})
                    pairwise.append(contrast)
            _holm_adjust(pairwise)
        result.update({
            "factor": factor, "outcome": outcome,
            "pairwise_method": "pairwise_Welch_with_Holm" if spec.get("pairwise", False) else None,
            "pairwise_comparisons": pairwise,
            "correction": "holm" if spec.get("pairwise", False) else None,
        })
        group_tests.append(result)
    for spec in plan.get("models", []):
        outcome = spec.get("outcome")
        predictors = spec.get("predictors", [])
        interactions = spec.get("interactions", [])
        if paired_design:
            models.append({"status": "NOT_ESTIMABLE", "reason": "ordinary OLS is not used for paired/repeated observations"})
            continue
        if outcome not in plan.get("response_variables", []) or not isinstance(predictors, list) or not predictors:
            models.append({"status": "NOT_ESTIMABLE", "reason": "model outcome/predictors must be explicitly listed in the confirmed plan"})
            continue
        if any(name not in roles or name not in plan.get("factors", []) + plan.get("covariates", []) + plan.get("block_variables", []) for name in predictors):
            models.append({"status": "NOT_ESTIMABLE", "reason": "model predictor has no confirmed factor/covariate/block role"})
            continue
        result = _fit_ols(
            eligible_rows or [], roles, outcome, predictors, interactions,
            reference_levels=spec.get("reference_levels", {}),
        )
        result.update({"model_id": spec.get("model_id"), "independent_unit": design.get("experimental_unit")})
        models.append(result)
        if "diagnostics" in result:
            diagnostics.append({"model_id": spec.get("model_id"), **result["diagnostics"]})
    all_results = comparisons + group_tests + models
    overall = "COMPLETED" if any(item.get("status") == "COMPLETED" for item in all_results) else (
        "NOT_ESTIMABLE" if any(item.get("status") == "NOT_ESTIMABLE" for item in all_results) else
        "DEPENDENCY_MISSING" if any(item.get("status") == "DEPENDENCY_MISSING" for item in all_results) else
        "INSUFFICIENT_DATA" if all_results else "NOT_REQUESTED"
    )
    return (
        {"schema_version": "1.0.0", "status": overall, "comparisons": comparisons,
         "group_tests": group_tests, "independent_unit": design.get("experimental_unit"),
         "warnings": [
             "Inference requires the confirmed experimental unit; independent n is not inferred from observation rows.",
             "Repeated/clustered observations are rejected unless an explicit paired design and pairing_id support the requested paired test.",
             "Holm correction is applied to pairwise comparisons within each requested multi-group test only.",
             "P-values do not by themselves establish scientific importance.",
         ]},
        {"schema_version": "1.0.0", "status": overall, "models": models},
        {"schema_version": "1.0.0", "status": overall, "diagnostics": diagnostics},
    )



def _causal(
    rows: list[dict[str, str]], roles: dict[str, dict[str, Any]],
    design: dict[str, Any], plan: dict[str, Any],
) -> dict[str, Any]:
    question = plan.get("causal_question")
    if not question:
        return {"schema_version": "1.0.0", "status": "NOT_REQUESTED", "effects": [], "warnings": []}
    required = ("treatment_variable", "outcome_variable", "control_value", "treated_value", "estimand", "target_population")
    missing = [field for field in required if question.get(field) in (None, "")]
    if missing:
        return {"schema_version": "1.0.0", "status": "DESIGN_INFORMATION_MISSING", "effects": [], "warnings": [f"causal question missing: {missing}"]}
    treatment = question["treatment_variable"]
    outcome = question["outcome_variable"]
    if treatment not in roles or outcome not in roles or roles[treatment]["role"] not in {"factor", "exposure"} or roles[outcome]["role"] != "outcome":
        return {"schema_version": "1.0.0", "status": "DESIGN_INFORMATION_MISSING", "effects": [], "warnings": ["treatment/outcome roles are not researcher-confirmed"]}
    if roles[treatment]["data_type"] != "categorical":
        return {"schema_version": "1.0.0", "status": "NOT_IDENTIFIABLE", "effects": [],
                "warnings": ["initial causal estimators require an explicit categorical two-level treatment contrast"]}
    assumptions = question.get("assumptions", {})
    required_assumptions = {"consistency", "no_interference", "temporal_order"}
    if design.get("design_type") == "observational_study":
        required_assumptions |= {"no_unmeasured_confounding", "positivity"}
    missing_assumptions = [
        key for key in sorted(required_assumptions)
        if not isinstance(assumptions.get(key), dict)
        or assumptions[key].get("confirmed") is not True
        or not isinstance(assumptions[key].get("evidence"), str)
        or not assumptions[key]["evidence"].strip()
    ]
    if missing_assumptions:
        return {
            "schema_version": "1.0.0", "status": "ASSOCIATION_ONLY", "effects": [],
            "warnings": [f"causal assumptions are not researcher-confirmed with evidence: {missing_assumptions}"],
        }
    # Repeated subject identifiers are expected for paired measurements; pairing_id
    # defines the analysis unit in the paired branch below.
    if design.get("design_type") == "paired_design":
        independent_rows, reason = rows, None
    else:
        independent_rows, reason = _independent_rows(rows, design, roles)
    if reason:
        return {"schema_version": "1.0.0", "status": "NOT_IDENTIFIABLE", "effects": [], "warnings": [reason]}
    control, treated = str(question["control_value"]), str(question["treated_value"])
    usable = [row for row in independent_rows or [] if row.get(treatment) in {control, treated} and _number(row.get(outcome)) is not None]
    groups = {
        control: [_number(row[outcome]) for row in usable if row[treatment] == control],
        treated: [_number(row[outcome]) for row in usable if row[treatment] == treated],
    }
    if design.get("design_type") in {"randomized_experiment", "blocked_experiment"}:
        design_type = design.get("design_type")
        randomization = design.get("randomization", {})
        assignment = design.get("assignment_unit")
        assignment_role_ok = bool(assignment) and (
            roles.get(assignment, {}).get("role") in (
                {"experimental_unit", "assignment_unit"}
                if assignment == design.get("experimental_unit")
                else {"assignment_unit"}
            )
        )
        if (not assignment_role_ok
                or randomization.get("status") != "confirmed"
                or randomization.get("assignment_unit") != assignment
                or not randomization.get("method")):
            return {"schema_version": "1.0.0", "status": "DESIGN_INFORMATION_MISSING", "effects": [],
                    "warnings": ["randomization method and assignment unit must be explicitly confirmed"]}
        block_variables = plan.get("block_variables", [])
        if design_type == "blocked_experiment" and not block_variables:
            return {"schema_version": "1.0.0", "status": "DESIGN_INFORMATION_MISSING", "effects": [],
                    "warnings": ["blocked_experiment requires confirmed block_variables in the Analysis Plan"]}
        adjustment_covariates = question.get("adjustment_covariates", [])
        if not isinstance(adjustment_covariates, list):
            return {"schema_version": "1.0.0", "status": "DESIGN_INFORMATION_MISSING", "effects": [],
                    "warnings": ["adjustment_covariates must be an explicit array"]}
        if design_type == "blocked_experiment":
            adjustment_covariates = list(dict.fromkeys([*block_variables, *adjustment_covariates]))
        planned_covariates = set(plan.get("covariates", []) + plan.get("block_variables", []))
        if any(name not in roles or roles[name]["role"] not in {"covariate", "block"}
               or name not in planned_covariates for name in adjustment_covariates):
            return {"schema_version": "1.0.0", "status": "DESIGN_INFORMATION_MISSING", "effects": [],
                    "warnings": ["causal adjustment covariates must have confirmed roles and appear in the Analysis Plan"]}
        references = dict(question.get("reference_levels", {}))
        references[treatment] = control
        for name in adjustment_covariates:
            if roles[name]["data_type"] not in {"continuous", "categorical"}:
                return {"schema_version": "1.0.0", "status": "NOT_IDENTIFIABLE", "effects": [],
                        "warnings": [f"unsupported adjustment variable type for {name}"]}
            if roles[name]["data_type"] == "categorical" and references.get(name) in (None, ""):
                return {"schema_version": "1.0.0", "status": "DESIGN_INFORMATION_MISSING", "effects": [],
                        "warnings": [f"categorical adjustment variable {name!r} requires an explicit reference_levels entry"]}
        if adjustment_covariates:
            model = _fit_ols(
                usable, roles, outcome, [treatment, *adjustment_covariates], (),
                reference_levels=references,
            )
            term = f"{treatment}[{treated}]"
            coefficient = next((item for item in model.get("coefficients", []) if item["term"] == term), None)
            if model.get("status") != "COMPLETED" or coefficient is None:
                return {"schema_version": "1.0.0", "status": "NOT_IDENTIFIABLE", "effects": [],
                        "warnings": ["pre-specified ANCOVA/block-adjusted model failed or treatment contrast is not estimable",
                                     str(model)]}
            method = "blocked_ANCOVA" if design_type == "blocked_experiment" else "ANCOVA"
            effect = {
                "method": method, **coefficient,
                "n_independent_units": model["n_observations"],
                "adjustment_covariates": adjustment_covariates,
                "model_diagnostics": model.get("diagnostics"),
                "model_r_squared": model.get("r_squared"),
            }
            identification = "researcher-confirmed randomized assignment with pre-specified covariate/block adjustment"
        else:
            result = _welch(groups[control], groups[treated], control, treated)
            if result.get("status") != "COMPLETED":
                return {"schema_version": "1.0.0", "status": "INSUFFICIENT_DATA", "effects": [], "warnings": [str(result)]}
            effect = result
            identification = "researcher-confirmed randomized assignment"
        return {
            "schema_version": "1.0.0", "status": "CAUSAL_EFFECT_ESTIMATED",
            "estimand": question["estimand"], "treatment_variable": treatment, "outcome_variable": outcome,
            "target_population": question["target_population"], "design_type": design_type,
            "effect": effect, "identification_basis": identification,
            "assumptions": assumptions,
            "warnings": ["Estimate is conditional on the recorded randomization, consistency and no-interference assumptions.",
                         "ANCOVA additionally depends on the specified functional form and covariate/reference-level configuration."],
        }
    if design.get("design_type") == "paired_design":
        pair = design.get("pairing_id")
        if not pair or roles.get(pair, {}).get("role") != "pairing_id":
            return {"schema_version": "1.0.0", "status": "DESIGN_INFORMATION_MISSING", "effects": [], "warnings": ["paired design requires a confirmed pairing_id"]}
        pairs: dict[str, dict[str, float]] = defaultdict(dict)
        for row in rows:
            pair_id = row.get(pair, "")
            if pair_id and row.get(treatment) in {control, treated} and _number(row.get(outcome)) is not None:
                if row[treatment] in pairs[pair_id]:
                    return {"schema_version": "1.0.0", "status": "NOT_IDENTIFIABLE", "effects": [], "warnings": [f"duplicate treatment record within pair {pair_id}"]}
                pairs[pair_id][row[treatment]] = float(row[outcome])
        differences = [value[treated] - value[control] for value in pairs.values() if set(value) == {control, treated}]
        try:
            import numpy as np
            from scipy import stats
        except ImportError:
            return {"schema_version": "1.0.0", "status": "DEPENDENCY_MISSING", "effects": [], "warnings": ["numpy and scipy are required"]}
        if len(differences) < 2:
            return {"schema_version": "1.0.0", "status": "INSUFFICIENT_DATA", "effects": [], "warnings": ["fewer than two complete pairs"]}
        mean_diff = float(np.mean(differences))
        sd = float(np.std(differences, ddof=1))
        se = sd / math.sqrt(len(differences))
        df = len(differences) - 1
        t_value = mean_diff / se if se > 0 else 0.0
        critical = float(stats.t.ppf(0.975, df))
        p_value = float(2 * stats.t.sf(abs(t_value), df)) if se > 0 else 1.0
        return {
            "schema_version": "1.0.0", "status": "CAUSAL_EFFECT_ESTIMATED",
            "estimand": question["estimand"], "treatment_variable": treatment, "outcome_variable": outcome,
            "target_population": question["target_population"], "design_type": design["design_type"],
            "effect": {"method": "paired_mean_difference", "n_complete_pairs": len(differences),
                       "mean_difference_treated_minus_control": mean_diff, "standard_error": se,
                       "t_statistic": t_value, "degrees_of_freedom": df, "p_value": p_value,
                       "confidence_interval_95": [mean_diff - critical * se, mean_diff + critical * se]},
            "identification_basis": "researcher-confirmed pairing",
            "assumptions": assumptions,
        }
    if design.get("design_type") == "observational_study":
        if roles[treatment]["data_type"] != "categorical":
            return {"schema_version": "1.0.0", "status": "NOT_IDENTIFIABLE", "effects": [],
                    "warnings": ["initial observational estimator supports a categorical treatment contrast only"]}
        covariates = question.get("adjustment_covariates", [])
        if not covariates or any(name not in roles or roles[name]["role"] not in {"covariate", "block"} for name in covariates):
            return {"schema_version": "1.0.0", "status": "NOT_IDENTIFIABLE", "effects": [],
                    "warnings": ["observational causal estimation requires confirmed adjustment covariates"]}
        # Conservative empirical positivity check: each observed categorical level and numeric range
        # must overlap between treatment arms. This is a screening check, not proof of positivity.
        arm_rows = {level: [row for row in usable if row.get(treatment) == level] for level in (control, treated)}
        if not all(arm_rows.values()):
            return {"schema_version": "1.0.0", "status": "NOT_IDENTIFIABLE", "effects": [], "warnings": ["one treatment arm has no usable observations"]}
        for covariate in covariates:
            if roles[covariate]["data_type"] == "continuous":
                ranges = []
                for level in (control, treated):
                    values = [float(row[covariate]) for row in arm_rows[level] if _number(row.get(covariate)) is not None]
                    if not values:
                        ranges = []; break
                    ranges.append((min(values), max(values)))
                if not ranges or max(ranges[0][0], ranges[1][0]) >= min(ranges[0][1], ranges[1][1]):
                    return {"schema_version": "1.0.0", "status": "NOT_IDENTIFIABLE", "effects": [], "warnings": [f"no empirical overlap for {covariate}"]}
            elif roles[covariate]["data_type"] == "categorical":
                common = set(row[covariate] for row in arm_rows[control]) & set(row[covariate] for row in arm_rows[treated])
                if not common:
                    return {"schema_version": "1.0.0", "status": "NOT_IDENTIFIABLE", "effects": [], "warnings": [f"no common categorical support for {covariate}"]}
        model_rows = [row for row in usable if all(row.get(name, "") for name in covariates)]
        model = _fit_ols(
            model_rows, roles, outcome, [treatment, *covariates], (),
            reference_levels={treatment: control},
        )
        term = f"{treatment}[{treated}]"
        coefficient = next((item for item in model.get("coefficients", []) if item["term"] == term), None)
        if model.get("status") != "COMPLETED" or coefficient is None:
            return {"schema_version": "1.0.0", "status": "NOT_IDENTIFIABLE", "effects": [],
                    "warnings": ["adjusted model failed or treatment contrast is not estimable", model]}
        return {
            "schema_version": "1.0.0", "status": "CAUSAL_EFFECT_ESTIMATED",
            "estimand": question["estimand"], "treatment_variable": treatment, "outcome_variable": outcome,
            "target_population": question["target_population"], "design_type": design["design_type"],
            "effect": {"method": "covariate_adjusted_linear_standardization", **coefficient,
                       "n_independent_units": model["n_observations"], "adjustment_covariates": covariates},
            "identification_basis": "researcher-confirmed assumptions and covariate adjustment",
            "assumptions": assumptions,
            "warnings": ["This observational estimate depends on the untestable no-unmeasured-confounding assumption.",
                         "Overlap screening is empirical and cannot prove positivity.",
                         "Linearity/additivity are modelling assumptions; inspect diagnostics."],
        }
    return {
        "schema_version": "1.0.0", "status": "NOT_IDENTIFIABLE", "effects": [],
        "warnings": [f"initial causal estimator does not support design_type={design.get('design_type')!r}"],
    }


def _report_markdown(summary: dict[str, Any], inference: dict[str, Any], models: dict[str, Any], causal: dict[str, Any], annotation: dict[str, Any]) -> str:
    lines = [
        "# Scientific analysis report", "",
        f"- Dataset: {summary.get('dataset_id')}",
        f"- Observation rows: {summary.get('observation_count')}",
        f"- Independent experimental n: {summary.get('independent_experimental_n')}",
        f"- Figure Annotation Skill: {annotation.get('status')}",
        "", "## Exploratory analysis", "",
        "The following results are observations and exploratory associations, not causal effects.", "",
    ]
    for item in summary.get("continuous_associations", []):
        lines.append(f"- {item['factor']} vs {item['outcome']}: r={item.get('correlation')} (n={item['n_observations']}; {item['status']}).")
    for item in summary.get("group_summaries", []):
        lines.append(f"- {item['factor']}={item['level']}: n={item['n_observations']}; mean={item['mean']}; SD={item['sample_std']}.")
    for item in summary.get("group_balance", []):
        lines.append(f"- {item['factor']} group counts: {item['level_counts']}.")
    sample_time_series = summary.get("sample_time_series", {})
    if not sample_time_series.get("analyses"):
        lines.append(
            f"- Sample/time-series stage: {sample_time_series.get('status')}; "
            f"{sample_time_series.get('note', 'No sample-linked time analysis was generated.')}"
        )
    for analysis in sample_time_series.get("analyses", []):
        lines.extend([
            "", f"### Sample trajectories: {analysis.get('outcome')} over {analysis.get('time_variable')}", "",
            f"- Sample identity: {analysis.get('sample_identity_variable')}; display name: {analysis.get('sample_name_variable')}.",
            f"- Time normalization: {analysis.get('time_normalization', {}).get('status')}; canonical unit: {analysis.get('time_normalization', {}).get('canonical_unit')}.",
            f"- Samples analysed: {analysis.get('sample_count')}; samples with multiple time points: {analysis.get('samples_with_multiple_timepoints')}.",
            f"- Rows missing sample IDs: {analysis.get('rows_missing_sample_id')}; rows missing sample names: {analysis.get('rows_missing_sample_name')}.",
            "- The sample table reports no endpoint change or rate for samples with only one time point.",
            "- See the sample observations, sample summary, adjacent-interval and condition-level summary CSV files listed in sample_time_series_summary.json.",
            "- Endpoint changes and fitted linear slopes describe the measured outcome over the observed time window; they are not chemical reaction rates or kinetic constants.",
            "",
            "| Sample ID | Sample name | n observations | Time points | Elapsed time | First | Last | Change | Avg. change/min | Trend slope/min | R² |",
            "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
        ])
        sample_rows = analysis.get("sample_summaries", [])
        for sample in sample_rows[:100]:
            elapsed_value = sample.get("elapsed_time_minutes")
            elapsed_label = f"{elapsed_value} min" if elapsed_value is not None else (
                "not estimable (one time point)"
                if sample.get("n_distinct_timepoints", 0) < 2 else
                f"{sample.get('elapsed_time_in_time_order_scale')} {sample.get('time_order_unit') or 'unscaled'}"
            )
            fields = [
                sample.get("sample_id"), sample.get("sample_name") or sample.get("sample_name_values") or "—",
                sample.get("n_observations"), sample.get("n_distinct_timepoints"),
                elapsed_label, sample.get("first_outcome_mean"), sample.get("last_outcome_mean"),
                sample.get("endpoint_change"), sample.get("average_change_per_minute"),
                sample.get("linear_trend_slope_per_minute"), sample.get("linear_trend_r_squared"),
            ]
            lines.append("| " + " | ".join("—" if value is None else str(value).replace("|", "\\|") for value in fields) + " |")
        if len(sample_rows) > 100:
            lines.append(f"- The table is limited to the first 100 of {len(sample_rows)} samples; the complete sample table is in the linked CSV output.")
        condition_rows = analysis.get("condition_summaries", [])
        if condition_rows:
            lines.extend([
                "", "#### Condition-level sample summaries", "",
                "| Grouping factor | Condition | n samples | Mean sample change | Mean trend slope |",
                "|---|---|---:|---:|---:|",
            ])
            for item in condition_rows[:100]:
                fields = [
                    item.get("grouping_factor"), item.get("condition"), item.get("n_samples"),
                    item.get("mean_sample_endpoint_change"), item.get("mean_sample_linear_trend_slope"),
                ]
                lines.append("| " + " | ".join("—" if value is None else str(value).replace("|", "\\|") for value in fields) + " |")

    hypothesis_discovery = summary.get("hypothesis_discovery", {})
    lines.extend([
        "", "## Machine-generated hypothesis signals (scientific synthesis still required)", "",
        f"Directional signal count: {hypothesis_discovery.get('candidate_count', 0)}; "
        f"observed condition profiles: {hypothesis_discovery.get('condition_profile_count', 0)}.",
        "This is a deterministic evidence index, not a completed scientific hypothesis synthesis. "
        "The Skill/LLM must group related signals, develop competing explanations, inspect counterevidence "
        "and write SCIENTIFIC_HYPOTHESES_REPORT.md before discovery is considered complete.",
        "",
        "| Signal ID | Type | Pattern | Evidence grade | n | Direction | Triage priority |",
        "|---|---|---|---|---:|---|---:|",
    ])
    for candidate in hypothesis_discovery.get("candidates", [])[:20]:
        n_label = (
            f"{candidate.get('n_a_observations')} vs {candidate.get('n_b_observations')}"
            if "n_a_observations" in candidate else str(candidate.get("n_observations"))
        )
        values = [
            candidate.get("hypothesis_id"), candidate.get("candidate_type"),
            candidate.get("hypothesis"), candidate.get("evidence_grade"),
            n_label, candidate.get("observed_direction"),
            candidate.get("triage_priority_score"),
        ]
        lines.append("| " + " | ".join(
            "—" if value is None else str(value).replace("|", "\\|").replace("\n", " ")
            for value in values
        ) + " |")
    lines.extend([
        "",
        "Only the 20 highest-priority signals are shown above. The full candidate list and exact "
        "source-row/sample references are in hypothesis_candidates.csv and hypothesis_discovery.json; "
        "condition profiles are in condition_profiles.csv. These files are evidence inputs for the "
        "required LLM synthesis, not a substitute for its scientific report.",
        "A response is called potentially favorable only when its preference is explicitly declared "
        "in the Analysis Plan. Otherwise higher/lower means are descriptive only.",
        "",
        "## Generated figures", ""
    ])
    for figure in summary.get("figures", []):
        lines.append(f"- {figure.get('figure_id')}: {figure.get('figure_type')} ({figure.get('status')}); {figure.get('image_path', 'no image')}.")
    lines.extend(["", "## Statistical inference", "", f"Status: {inference.get('status')}."])
    for item in inference.get("comparisons", []):
        lines.append(f"- {item.get('outcome')} by {item.get('factor')}: {item.get('status')}; mean difference={item.get('mean_difference_treatment_minus_control')}; 95% CI={item.get('confidence_interval_95')}; p={item.get('p_value')}.")
    for item in inference.get("group_tests", []):
        lines.append(f"- Welch ANOVA {item.get('outcome')} by {item.get('factor')}: {item.get('status')}; F={item.get('f_statistic')}; p={item.get('p_value')}.")
        for contrast in item.get("pairwise_comparisons", []):
            lines.append(f"  - {contrast.get('control_label')} vs {contrast.get('treatment_label')}: raw p={contrast.get('p_value')}; Holm-adjusted p={contrast.get('p_value_holm_adjusted')}.")
    for model in models.get("models", []):
        lines.append(f"- Model {model.get('model_id')}: {model.get('status')}; R²={model.get('r_squared')}; coefficients={model.get('coefficients')}.")
    lines.extend(["", "## Causal identification", "", f"Status: {causal.get('status')}."])
    if causal.get("effect"):
        lines.append(f"- Estimand: {causal.get('estimand')}; effect: {causal['effect']}.")
    for warning in causal.get("warnings", []):
        lines.append(f"- Limitation: {warning}")
    lines.extend([
        "", "## Interpretation boundary", "",
        "Do not convert descriptive differences or correlations into causal claims. "
        "A causal estimate is reported only when the recorded design and researcher-confirmed assumptions pass the implemented checks.",
        "The Figure Annotation Skill must complete its own quality checks before any plot is treated as a publication-ready figure.",
        "",
    ])
    return "\n".join(lines)


def run_scientific_analysis(
    input_table: str | Path, study_design_path: str | Path, analysis_plan_path: str | Path,
    output_dir: str | Path, *, figure_annotation_skill: str | None = None,
    figure_annotation_command: str | None = None, delimiter: str | None = None,
) -> dict[str, Any]:
    source = Path(input_table).expanduser().resolve()
    design_path = Path(study_design_path).expanduser().resolve()
    plan_path = Path(analysis_plan_path).expanduser().resolve()
    target = Path(output_dir).expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(source)
    if target in {source, source.parent} or source in target.parents:
        raise ValueError("output directory must not contain or overwrite the input table")
    if any(part.casefold() in {"raw", "original_received"} for part in target.parts):
        raise ValueError("derived outputs must not be written inside raw/original_received")
    if target.exists():
        raise FileExistsError(f"output directory already exists: {target}")
    source_hash_before = _sha256(source)
    headers, rows, used_delimiter = _read_csv(source, delimiter)
    if _sha256(source) != source_hash_before:
        raise RuntimeError("input table changed while it was being read")
    design = _json(design_path)
    plan = _json(plan_path)
    roles = _validate_design(design)
    _validate_plan(plan, roles, headers)
    missing_roles = sorted(name for name in plan["response_variables"] + plan.get("factors", []) +
                           plan.get("covariates", []) + plan.get("block_variables", []) +
                           plan.get("time_variables", []) if name not in headers)
    if missing_roles:
        raise ValueError(f"analysis plan references missing columns: {missing_roles}")
    if design.get("source_sha256") and design["source_sha256"] != source_hash_before:
        raise ValueError("study_design.source_sha256 does not match the normalized input table")
    if _sha256(source) != source_hash_before:
        raise RuntimeError("input table changed while analysis inputs were being validated")
    target.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{target.name}.staging-", dir=target.parent))
    try:
        source_hash = source_hash_before
        design_hash = _sha256(design_path)
        plan_hash = _sha256(plan_path)
        exploratory, plot_manifest, annotation = _explore(
            rows, headers, roles, design, plan, staging,
            figure_annotation_skill, figure_annotation_command,
        )
        inference, models, diagnostics = _inference(rows, roles, design, plan)
        causal = _causal(rows, roles, design, plan)
        effects = {
            "schema_version": "1.0.0",
            "status": "COMPLETED" if inference.get("status") == "COMPLETED" else inference.get("status"),
            "comparisons": inference.get("comparisons", []),
            "group_tests": inference.get("group_tests", []),
            "model_coefficients": [
                {"model_id": item.get("model_id"), "outcome": item.get("outcome"),
                 "coefficients": item.get("coefficients", []), "status": item.get("status")}
                for item in models.get("models", [])
            ],
            "causal_effect": causal.get("effect"),
            "causal_status": causal.get("status"),
        }
        exploratory_path = staging / "exploratory_summary.json"
        inference_path = staging / "statistics_inference.json"
        effects_path = staging / "effect_estimates.json"
        diagnostics_path = staging / "model_diagnostics.json"
        causal_path = staging / "causal_report.json"
        _write_json(exploratory_path, exploratory)
        _write_json(inference_path, {
            **inference, "analysis_run_id": "PENDING", "operation_id": "statistics.inference",
            "dataset_id": design["dataset_id"], "source_artifact_ids": design["source_artifact_ids"],
            "source_sha256": source_hash, "source_hashes": [source_hash],
            "input_row_count": len(rows), "group_count": 0, "groups": [],
            "models": models.get("models", []),
            "effect_estimates": effects,
            "causal_report": causal,
            "model_diagnostics": diagnostics,
            "independent_unit": design.get("experimental_unit"),
            "analysis_parameters": {"response_variables": plan["response_variables"],
                                    "factors": plan.get("factors", []),
                                    "covariates": plan.get("covariates", []),
                                    "block_variables": plan.get("block_variables", []),
                                    "time_variables": plan.get("time_variables", []),
                                    "models": plan.get("models", []),
                                    "comparisons": plan.get("comparisons", []),
                                    "group_tests": plan.get("group_tests", [])},
            "warnings": inference.get("warnings", []),
            "limitations": ["No raw observation rows are included in the Evidence Package."],
        })
        _write_json(effects_path, effects)
        _write_json(diagnostics_path, diagnostics)
        _write_json(causal_path, causal)
        _write_json(staging / "study_design.json", design)
        _write_json(staging / "analysis_plan.json", plan)
        annotation["qc_status"] = "PASS" if annotation.get("status") == "QC_PASS" else "BLOCKED"
        plot_manifest["figure_annotation"] = annotation
        _write_json(staging / "figures" / "plot_manifest.json", plot_manifest)
        _write_json(staging / "analysis_result.json", {
            "schema_version": "1.0.0", "analysis_run_id": "PENDING",
            "operation_id": "scientific_analysis.condition_response",
            "status": exploratory.get("figures") and "COMPLETED" or "PARTIAL",
            "hypothesis_discovery_status": exploratory.get("hypothesis_discovery", {}).get("status"),
            "hypothesis_candidate_count": exploratory.get("hypothesis_discovery", {}).get("candidate_count", 0),
            "hypothesis_synthesis_status": "REQUIRES_SCIENTIFIC_REASONING",
            "input_sha256": source_hash, "study_design_sha256": design_hash,
            "analysis_plan_sha256": plan_hash,
            "exploratory_status": "COMPLETED" if exploratory.get("figures") else "DEPENDENCY_MISSING",
            "inference_status": inference.get("status"), "causal_status": causal.get("status"),
            "figure_annotation_status": annotation.get("status"),
            "figure_qc_status": annotation["qc_status"],
            "warnings": ["Exploratory associations are not causal effects.",
                         "P2/P3 output states are governed by design checks; see their reports.",
                         "Publication figure status is blocked until the existing annotation Skill is successfully invoked."],
        })
        inference = _json(inference_path)
        run_id = "AR-" + _canonical_hash({
            "input_sha256": source_hash, "study_design_sha256": design_hash,
            "analysis_plan_sha256": plan_hash, "operation": "scientific_analysis.condition_response",
            "version": VERSION,
        })[:20]
        inference["analysis_run_id"] = run_id
        _write_json(inference_path, inference)
        hypothesis_path = staging / "hypothesis_discovery.json"
        if hypothesis_path.is_file():
            hypothesis_payload = _json(hypothesis_path)
            hypothesis_payload["analysis_run_id"] = run_id
            _write_json(hypothesis_path, hypothesis_payload)
        # Persist the complete figure lineage after the deterministic run ID is known.
        manifest_path = staging / "figures" / "plot_manifest.json"
        plot_manifest["analysis_run_id"] = run_id
        plot_manifest["source_artifact_ids"] = list(design["source_artifact_ids"])
        plot_manifest["source_sha256"] = source_hash
        plot_manifest["dataset_id"] = design["dataset_id"]
        for figure in plot_manifest.get("figures", []):
            figure["analysis_run_id"] = run_id
            figure["dataset_id"] = design["dataset_id"]
            figure["source_artifact_ids"] = list(design["source_artifact_ids"])
            figure["source_sha256"] = source_hash
            for hash_key, path_key in (("image_sha256", "image_path"), ("plot_data_sha256", "plot_data_path")):
                rel = figure.get(path_key)
                if rel:
                    candidate = staging / rel
                    if candidate.is_file():
                        figure[hash_key] = _sha256(candidate)
        _write_json(manifest_path, plot_manifest)
        summary = _json(exploratory_path)
        summary["analysis_run_id"] = run_id
        _write_json(exploratory_path, summary)
        for path in (effects_path, diagnostics_path, causal_path, staging / "analysis_result.json"):
            payload = _json(path)
            payload["analysis_run_id"] = run_id
            _write_json(path, payload)
        report_text = _report_markdown(summary, inference, models, causal, annotation)
        (staging / "EXPLORATORY_ANALYSIS_REPORT.md").write_text(report_text, encoding="utf-8")
        (staging / "ANALYSIS_REPORT.md").write_text(report_text, encoding="utf-8")
        # Extend the existing 1.0.0 Evidence Package inside its existing statistics_reports
        # category. The package schema allows additional fields; no consumer contract bump.
        from .evidence import build_evidence_package
        package = build_evidence_package(
            statistics_reports=[inference_path],
            question=plan["research_question"],
        )
        package["hypothesis_discovery"] = {
            "status": summary.get("hypothesis_discovery", {}).get("status"),
            "candidate_count": summary.get("hypothesis_discovery", {}).get("candidate_count", 0),
            "json_path": "hypothesis_discovery.json",
            "csv_path": "hypothesis_candidates.csv",
            "report_path": "HYPOTHESIS_DISCOVERY_REPORT.md",
        }
        evidence_path = staging / "evidence_package.json"
        _write_json(evidence_path, package)
        output_hashes = {}
        for path in sorted(p for p in staging.rglob("*") if p.is_file()):
            output_hashes[path.relative_to(staging).as_posix()] = _sha256(path)
        run_record = {
            "schema_version": "1.0.0", "analysis_run_id": run_id,
            "operation_id": "scientific_analysis.condition_response", "operation_version": VERSION,
            "input_artifact_ids": list(design["source_artifact_ids"]),
            "input_dataset_ids": [design["dataset_id"]],
            "parameters": {"study_design_sha256": design_hash, "analysis_plan_sha256": plan_hash,
                           "input_table_sha256": source_hash, "delimiter": used_delimiter,
                           "hypothesis_discovery_version": "1.0.0",
                           "hypothesis_max_candidates": plan.get("hypothesis_options", {}).get("max_candidates", 500),
                           "figure_annotation_status": annotation.get("status"),
                           "figure_annotation_skill_version": annotation.get("skill_version")},
            "software": {
                "python": sys.version.split()[0], "data_analysis": VERSION,
                "numpy": _installed_version("numpy"), "scipy": _installed_version("scipy"),
                "matplotlib": _installed_version("matplotlib"),
            },
            "environment": {"platform": sys.platform},
            "started_at": datetime.now(timezone.utc).isoformat(),
            "completed_at": datetime.now(timezone.utc).isoformat(),
            "deterministic": True, "status": "completed",
            "warnings": ["Figure annotation/QC is not PASS unless the configured existing Skill invocation succeeds."],
            "assumptions": ["Study design and variable roles are researcher-confirmed inputs."],
            "output_artifact_ids": [], "output_hashes": output_hashes,
            "source_locators": [{"path": str(source), "sha256": source_hash, "row_count": len(rows)}],
        }
        _write_json(staging / "analysis_run.json", run_record)
        if _sha256(source) != source_hash:
            raise RuntimeError("source file changed during analysis")
        staging.replace(target)
        return {
            "status": "COMPLETED" if annotation["qc_status"] == "PASS" else "COMPLETED_WITH_FIGURE_QC_BLOCK",
            "analysis_run_id": run_id, "output_dir": str(target),
            "input_rows": len(rows), "figure_count": len(plot_manifest["figures"]),
            "hypothesis_candidate_count": summary.get("hypothesis_discovery", {}).get("candidate_count", 0),
            "hypothesis_synthesis_status": "REQUIRES_SCIENTIFIC_REASONING",
            "hypothesis_signal_index": str(target / "HYPOTHESIS_DISCOVERY_REPORT.md"),
            "figure_annotation_status": annotation.get("status"),
            "figure_qc_status": annotation.get("qc_status", "BLOCKED"),
            "inference_status": inference.get("status"), "causal_status": causal.get("status"),
            "evidence_package": str(target / "evidence_package.json"),
        }
    except Exception:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("analyze", nargs="?", choices=["analyze"], default="analyze")
    parser.add_argument("--input", required=True, type=Path, help="normalized CSV/table")
    parser.add_argument("--study-design", required=True, type=Path)
    parser.add_argument("--analysis-plan", required=True, type=Path)
    parser.add_argument("--output-dir", required=True, type=Path)
    parser.add_argument("--delimiter", choices=[",", ";", "\t"])
    parser.add_argument("--figure-annotation-skill")
    parser.add_argument("--figure-annotation-command",
                        help="explicit wrapper command; invoked as WRAPPER --manifest ABSOLUTE_PATH")
    args = parser.parse_args()
    try:
        result = run_scientific_analysis(
            args.input, args.study_design, args.analysis_plan, args.output_dir,
            figure_annotation_skill=args.figure_annotation_skill,
            figure_annotation_command=args.figure_annotation_command,
            delimiter=args.delimiter,
        )
    except Exception as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
