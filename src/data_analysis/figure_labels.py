"""Figure axis label formatting and semantic unit helpers."""
from __future__ import annotations

import re
from typing import Any, Sequence

_DIMENSIONLESS_UNITS = {
    "", "-", "−", "—", "1", "dimensionless", "unitless", "none", "n/a", "na"
}
_DIMENSIONLESS_SUFFIX = re.compile(
    r"\s*\((?:-|−|—|1|dimensionless|unitless)\)\s*$",
    flags=re.IGNORECASE,
)
_SCIENTIFIC_PREFIXES = (
    "pH", "pKa", "pKb", "pI", "mRNA", "d-spacing", "k-space",
    "i-V", "m/z", "eV", "g(r)", "c/c_0",
)
_GREEK_LETTERS = set(
    "αβγδεζηθικλμνξοπρστυφχψω"
    "ΑΒΓΔΕΖΗΘΙΚΛΜΝΞΟΠΡΣΤΥΦΧΨΩ"
)


def is_dimensionless_unit(unit: str | None) -> bool:
    """Return whether a unit token denotes a dimensionless quantity."""
    return (unit or "").strip().casefold() in _DIMENSIONLESS_UNITS


def _is_scientific_leading_token(text: str, preserve_tokens: Sequence[str] = ()) -> bool:
    """Return whether the first token is a conventional case-sensitive symbol."""
    opening = re.match(r"""^[\s"'“‘([{]*""", text)
    candidate = text[opening.end():] if opening else text.lstrip()
    if not candidate or candidate.startswith("$") or candidate[0].isdigit():
        return True
    if candidate[0] in _GREEK_LETTERS:
        return True
    for token in (*_SCIENTIFIC_PREFIXES, *preserve_tokens):
        boundary = r"(?=$|[\s(\[{_\^+\-*/=<>])"
        if re.match(re.escape(str(token)) + boundary, candidate, flags=re.IGNORECASE):
            return True
    if re.match(r"^(?:ln|log|exp)\s*\(", candidate, flags=re.IGNORECASE):
        return True
    if re.match(r"^[xyztrqkpn](?=$|[\s()₍_\^+\-*/=<>\u2080-\u209f\u00b2\u00b3\u00b9])", candidate):
        return True
    return False


def normalize_sentence_case(text: str, *, preserve_tokens: Sequence[str] = ()) -> str:
    """Capitalize only the first ordinary English word on the first line."""
    value = str(text)
    first_line = value.split("\n", 1)[0]
    if not first_line or _is_scientific_leading_token(first_line, preserve_tokens):
        return value
    opening = re.match(r"""^([\s"'“‘([{]*)""", first_line)
    start = opening.end() if opening else 0
    match = re.match(r"[A-Za-z]{2,}", first_line[start:])
    if not match:
        return value
    word = match.group(0)
    if not word[0].islower():
        return value
    # Keep every continuation line byte-for-byte unchanged.
    return value[:start] + word[0].upper() + value[start + 1:]


def format_unit_mathtext(unit: str) -> str:
    """Convert common ASCII unit exponents to Matplotlib-safe upright mathtext."""
    value = re.sub(r"\s+", " ", str(unit).strip())
    if not value:
        return value
    if value.casefold() == "ev/a":
        # Keep Angstrom as ordinary Unicode text; Matplotlib mathtext does not
        # support the legacy \AA macro.
        return r"eV Å$^{-1}$"
    reciprocal = re.fullmatch(r"([A-Za-zµμÅ]+)(\d+)/([A-Za-zµμÅ]+)", value)
    if reciprocal:
        numerator, power, denominator = reciprocal.groups()
        return (r"$\mathrm{" + numerator + "^{" + power + r"}\ "
                + denominator + r"^{-1}}$")
    compound = re.fullmatch(r"([A-Za-zµμÅ]+)\s+([A-Za-zµμÅ]+)([-+]?\d+)", value)
    if compound:
        first, second, exponent = compound.groups()
        return (r"$\mathrm{" + first + r"\ " + second + "^{" + exponent + r"}}$")
    single = re.fullmatch(r"([A-Za-zµμÅ]+)([-+]\d+)", value)
    if single:
        base, exponent = single.groups()
        return r"$\mathrm{" + base + "^{" + exponent + r"}}$"
    return value


def format_axis_label(
    label: str,
    unit: str | None = None,
    *,
    capitalize_first: bool = True,
    format_unit: bool = False,
) -> str:
    """Format a quantity plus unit, omitting dimensionless placeholders."""
    base = (label or "").strip()
    unit_text = (unit or "").strip()
    if not base:
        raise ValueError("axis quantity label must not be empty")
    two_theta = re.fullmatch(
        r"2\\s*theta\\s*(?:\\(\\s*(?:degrees?|deg|°)\\s*\\))?",
        base, flags=re.IGNORECASE,
    )
    explicit_two_theta_unit = unit_text.casefold() in {"degree", "degrees", "deg", "°"}
    has_two_theta_suffix = bool(two_theta and re.search(r"\\(", base))
    if two_theta and (explicit_two_theta_unit or has_two_theta_suffix):
        return r"$2\\theta$ (°)"
    if capitalize_first:
        base = normalize_sentence_case(base)
    if is_dimensionless_unit(unit_text):
        return _DIMENSIONLESS_SUFFIX.sub("", base).strip()
    if not unit_text:
        return base
    if re.search(rf"\(\s*{re.escape(unit_text)}\s*\)\s*$", base):
        return base
    display_unit = format_unit_mathtext(unit_text) if format_unit else unit_text
    if format_unit and display_unit and display_unit in base:
        return base
    return f"{base} ({display_unit})"


def apply_axis_labels(axis: Any, metadata: dict[str, Any]) -> None:
    """Set visible x/y labels from axis metadata with dimensionless-unit cleanup."""
    x_axis = metadata.get("x", {})
    y_axis = metadata.get("y", {})
    x_label = x_axis.get("label") or x_axis.get("quantity")
    y_label = y_axis.get("label") or y_axis.get("quantity")
    axis.set_xlabel(
        format_axis_label(x_label, x_axis.get("unit"))
        if x_axis.get("display_label", True) else ""
    )
    axis.set_ylabel(
        format_axis_label(y_label, y_axis.get("unit"))
        if y_axis.get("display_label", True) else ""
    )


def normalize_axis_metadata(axis_metadata: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return a copy with display labels normalized but unit provenance preserved."""
    normalized: list[dict[str, Any]] = []
    for item in axis_metadata:
        clean_item: dict[str, Any] = {}
        for dimension in ("x", "y"):
            axis = dict(item.get(dimension, {}))
            label = axis.get("label") or axis.get("quantity")
            unit = axis.get("unit")
            if label:
                axis["label"] = format_axis_label(label, unit)
            clean_item[dimension] = axis
        normalized.append(clean_item)
    return normalized
