"""Load and apply versioned scientific figure styles without global rcParams leakage."""
from __future__ import annotations

from contextlib import contextmanager
import json
from pathlib import Path
from typing import Any, Iterator
from threading import RLock


_RC_LOCK = RLock()


class FigureStyleError(ValueError):
    """Raised when a figure style profile is invalid or cannot be applied."""


def default_style_path() -> Path:
    return Path(__file__).resolve().parents[2] / "configs" / "figure_styles" / "default_v1.json"


def load_style_profile(path: str | Path | None = None) -> dict[str, Any]:
    profile_path = Path(path).expanduser().resolve() if path else default_style_path()
    if not profile_path.is_file():
        raise FileNotFoundError(f"figure style profile not found: {profile_path}")
    try:
        profile = json.loads(profile_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise FigureStyleError(f"cannot read figure style profile: {profile_path}") from exc

    required = ("schema_version", "profile_id", "profile_version", "canvas", "typography",
                "rendering", "palette", "legend", "preflight", "export")
    missing = [key for key in required if key not in profile]
    if missing:
        raise FigureStyleError(f"style profile is missing required fields: {missing}")
    if profile["rendering"].get("bbox_inches") not in (None, False):
        raise FigureStyleError("standard figure exports must not use bbox_inches='tight'")
    if profile["rendering"].get("layout_engine") != "constrained":
        raise FigureStyleError("v1 requires the constrained layout engine")
    widths = profile["canvas"].get("width_cm", {})
    required_widths = {"one_third", "half", "full"}
    if not required_widths.issubset(widths):
        raise FigureStyleError(
            "figure profile must define one_third, half and full physical widths"
        )
    default_width = profile["canvas"].get("default_width")
    if default_width not in widths:
        raise FigureStyleError("figure profile default_width must name a configured width")
    width_selection = profile["canvas"].get("width_selection", {})
    if width_selection.get("mode") != "content_aware":
        raise FigureStyleError("figure profile must define content-aware width selection")
    required_formats = {"tiff", "svg"}
    for mode in ("draft", "publication"):
        formats = profile["export"].get(mode, {}).get("formats", [])
        if len(formats) != len(required_formats) or set(formats) != required_formats:
            raise FigureStyleError(f"{mode} mode must export TIFF and SVG only")
    standalone_formats = profile["legend"].get("standalone_formats", [])
    if len(standalone_formats) != len(required_formats) or set(standalone_formats) != required_formats:
        raise FigureStyleError("standalone legends must export TIFF and SVG only")
    return profile


def resolve_font_family(profile: dict[str, Any]) -> dict[str, str]:
    """Resolve only an explicitly authorized font; never accept Matplotlib's silent fallback."""
    try:
        from matplotlib import font_manager
    except ImportError as exc:
        raise FigureStyleError("figure rendering requires matplotlib; install .[plotting]") from exc

    typography = profile["typography"]
    preferred = str(typography["font_family"])
    candidates = [preferred, *typography.get("authorized_equivalents", [])]
    seen: set[str] = set()
    for candidate in candidates:
        if candidate.casefold() in seen:
            continue
        seen.add(candidate.casefold())
        try:
            font_path = font_manager.findfont(
                font_manager.FontProperties(family=[candidate]),
                fallback_to_default=False,
            )
            actual_name = font_manager.FontProperties(fname=font_path).get_name()
        except (ValueError, OSError):
            continue
        if actual_name.casefold() not in {item.casefold() for item in candidates}:
            continue
        return {
            "requested_font": preferred,
            "resolved_font": actual_name,
            "font_path": str(font_path),
            "font_status": "PASS" if actual_name.casefold() == preferred.casefold()
                           else "AUTHORIZED_EQUIVALENT",
        }
    raise FigureStyleError(
        "no authorized figure font is installed; install Arial or one of "
        f"{typography.get('authorized_equivalents', [])}. DejaVu Sans fallback is prohibited."
    )


@contextmanager
def publication_style(profile: dict[str, Any]) -> Iterator[dict[str, str]]:
    """Apply local Matplotlib settings and restore the caller's rcParams on exit."""
    try:
        import matplotlib as mpl
    except ImportError as exc:
        raise FigureStyleError("figure rendering requires matplotlib; install .[plotting]") from exc

    font = resolve_font_family(profile)
    family = font["resolved_font"]
    typography = profile["typography"]
    rendering = profile["rendering"]
    rc = {
        "font.family": family,
        "font.sans-serif": [family],
        "font.size": float(typography["body_pt"]),
        "text.color": typography["text_color"],
        "axes.labelcolor": typography["text_color"],
        "xtick.color": typography["text_color"],
        "ytick.color": typography["text_color"],
        "axes.labelsize": float(typography["body_pt"]),
        "xtick.labelsize": float(typography["tick_pt"]),
        "ytick.labelsize": float(typography["tick_pt"]),
        "legend.fontsize": float(typography["legend_pt"]),
        "mathtext.fontset": "custom",
        "mathtext.rm": family,
        "mathtext.it": f"{family}:italic",
        "mathtext.bf": f"{family}:bold",
        "mathtext.sf": family,
        "mathtext.cal": f"{family}:italic",
        "mathtext.default": "it",
        "mathtext.fallback": "stixsans",
        "svg.fonttype": str(rendering["svg_fonttype"]),
        "savefig.bbox": None,
        "figure.autolayout": False,
        "figure.constrained_layout.use": True,
        "text.usetex": False,
    }
    with _RC_LOCK:
        with mpl.rc_context(rc=rc):
            yield font
