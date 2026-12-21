"""Domain-neutral 2D rendering helpers for atomic and molecular structures.

NumPy and Matplotlib are imported only inside the functions that need them so
the package's numerical helpers remain importable without plotting dependencies.
"""
from __future__ import annotations

from typing import Any, Sequence


# Cordero et al.-style single-bond covalent radii, in angstroms.
COVALENT_RADII: dict[str, float] = {
    "H": 0.31, "B": 0.84, "C": 0.76, "N": 0.71, "O": 0.66, "F": 0.57,
    "Na": 1.66, "Mg": 1.41, "Al": 1.21, "Si": 1.11, "P": 1.07, "S": 1.05,
    "Cl": 1.02, "K": 2.03, "Ca": 1.76, "Ti": 1.60, "V": 1.53, "Cr": 1.39,
    "Mn": 1.39, "Fe": 1.32, "Co": 1.26, "Ni": 1.24, "Cu": 1.32, "Zn": 1.22,
    "Br": 1.20, "Pd": 1.39, "Ag": 1.45, "I": 1.39, "Pt": 1.36, "Au": 1.36,
}

# Conventional CPK hues; colors are intentionally stable across all panels.
CPK_COLORS: dict[str, str] = {
    "H": "#FFFFFF", "B": "#FFB5B5", "C": "#909090", "N": "#3050F8",
    "O": "#FF0D0D", "F": "#90E050", "Na": "#AB5CF2", "Mg": "#8AFF00",
    "Al": "#BFA6A6", "Si": "#F0C8A0", "P": "#FF8000", "S": "#FFFF30",
    "Cl": "#1FF01F", "K": "#8F40D4", "Ca": "#3DFF00", "Ti": "#BFC2C7",
    "V": "#A6A6AB", "Cr": "#8A99C7", "Mn": "#9C7AC7", "Fe": "#E06633",
    "Co": "#F090A0", "Ni": "#50D050", "Cu": "#C88033", "Zn": "#7D80B0",
    "Br": "#A62929", "Pd": "#006985", "Ag": "#C0C0C0", "I": "#940094",
    "Pt": "#D0D0E0", "Au": "#FFD123",
}

_COLOR_NAMES = {
    "H": "white", "B": "salmon", "C": "grey", "N": "blue", "O": "red",
    "F": "green", "Na": "violet", "Mg": "green", "Al": "salmon",
    "Si": "tan", "P": "orange", "S": "yellow", "Cl": "green",
    "K": "violet", "Ca": "green", "Ti": "grey", "V": "grey",
    "Cr": "blue-grey", "Mn": "violet", "Fe": "orange-brown", "Co": "pink",
    "Ni": "green", "Cu": "copper", "Zn": "blue-grey", "Br": "dark red",
    "Pd": "teal", "Ag": "silver", "I": "purple", "Pt": "pale grey",
    "Au": "gold",
}


def _view_indices(view: str) -> tuple[int, int]:
    mapping = {"xy": (0, 1), "xz": (0, 2), "yz": (1, 2)}
    try:
        return mapping[str(view).lower()]
    except KeyError as exc:
        raise ValueError("view must be one of 'xy', 'xz' or 'yz'") from exc


def _as_positions(positions: Any) -> Any:
    import numpy as np

    result = np.asarray(positions, dtype=float)
    if result.ndim != 2 or result.shape[1] != 3:
        raise ValueError("positions must have shape (n_atoms, 3)")
    if not np.all(np.isfinite(result)):
        raise ValueError("positions must contain only finite coordinates")
    return result


def _minimum_image_delta(delta: Any, cell: Any) -> Any:
    """Return the exact nearest periodic image, including for skewed cells."""
    import itertools
    import numpy as np

    matrix = np.asarray(cell, dtype=float)
    if matrix.shape != (3, 3):
        raise ValueError("cell must have shape (3, 3)")
    if abs(float(np.linalg.det(matrix))) < 1e-12:
        raise ValueError("cell must be non-singular")
    inverse = np.linalg.inv(matrix)
    fractional = np.asarray(delta, dtype=float) @ inverse
    centre = np.rint(fractional).astype(int)
    best = (fractional - centre) @ matrix
    best_norm = float(np.linalg.norm(best))

    # Any better image must satisfy |fractional_j - n_j| <=
    # best_norm * ||inverse[:, j]||. Enumerating these bounded integer
    # intervals gives the exact closest lattice image, including skew cells.
    bounds = best_norm * np.linalg.norm(inverse, axis=0)
    integer_ranges = [
        range(
            int(np.ceil(fractional[index] - bounds[index] - 1e-12)),
            int(np.floor(fractional[index] + bounds[index] + 1e-12)) + 1,
        )
        for index in range(3)
    ]
    for shift_tuple in itertools.product(*integer_ranges):
        shift = np.asarray(shift_tuple, dtype=int)
        candidate = (fractional - shift) @ matrix
        norm = float(np.linalg.norm(candidate))
        if norm < best_norm:
            best, best_norm = candidate, norm
    return best


def infer_bonds(
    symbols: Sequence[str],
    positions: Any,
    *,
    cell: Any = None,
    scale: float = 1.2,
    max_bond_length: float = 3.0,
) -> list[tuple[int, int]]:
    """Infer single bonds from covalent radii, with MIC for periodic cells."""
    import numpy as np

    coords = _as_positions(positions)
    elements = [str(symbol) for symbol in symbols]
    if len(elements) != len(coords):
        raise ValueError("symbols and positions must have the same length")
    unknown = sorted(set(elements) - set(COVALENT_RADII))
    if unknown:
        raise ValueError(f"no covalent radius is defined for: {', '.join(unknown)}")
    if scale <= 0 or max_bond_length <= 0:
        raise ValueError("scale and max_bond_length must be positive")

    matrix = None
    if cell is not None:
        matrix = np.asarray(cell, dtype=float)
        if matrix.shape != (3, 3) or abs(float(np.linalg.det(matrix))) < 1e-12:
            raise ValueError("cell must be a non-singular 3x3 matrix")

    bonds: list[tuple[int, int]] = []
    for first in range(len(elements)):
        for second in range(first + 1, len(elements)):
            delta = coords[second] - coords[first]
            if matrix is not None:
                delta = _minimum_image_delta(delta, matrix)
            distance = float(np.linalg.norm(delta))
            cutoff = min(
                float(max_bond_length),
                float(scale) * (
                    COVALENT_RADII[elements[first]] + COVALENT_RADII[elements[second]]
                ),
            )
            if 1e-8 < distance <= cutoff:
                bonds.append((first, second))
    return bonds


def render_atomic_structure(
    ax: Any,
    symbols: Sequence[str],
    positions: Any,
    *,
    cell: Any = None,
    view: str = "xz",
    show_legend: bool = True,
    panel_id: str | None = None,
    label_atoms: bool = False,
    atom_size_scale: float = 220.0,
    bond_color: str = "#555555",
    bond_width: float = 1.2,
    bond_zorder: float = 1.0,
    atom_zorder: float = 2.0,
    label_zorder: float = 3.0,
    scale: float = 1.2,
    max_bond_length: float = 3.0,
) -> dict[str, Any]:
    """Render atoms/bonds with stable CPK colors and return provenance metadata."""
    import numpy as np
    from matplotlib.lines import Line2D

    if not bond_zorder < atom_zorder < label_zorder:
        raise ValueError("zorder must satisfy bond_zorder < atom_zorder < label_zorder")
    if panel_id is not None and (not isinstance(panel_id, str) or not panel_id.strip()):
        raise ValueError("panel_id must be a non-empty string or None")
    coords = _as_positions(positions)
    elements = [str(symbol) for symbol in symbols]
    if len(elements) != len(coords):
        raise ValueError("symbols and positions must have the same length")
    unknown = sorted(set(elements) - set(CPK_COLORS))
    if unknown:
        raise ValueError(f"no CPK color is defined for: {', '.join(unknown)}")
    i, j = _view_indices(view)
    projected = coords[:, (i, j)]
    bonds = infer_bonds(
        elements, coords, cell=cell, scale=scale, max_bond_length=max_bond_length,
    )

    matrix = None if cell is None else np.asarray(cell, dtype=float)
    bond_artists = []
    for first, second in bonds:
        endpoint = coords[second]
        delta = coords[second] - coords[first]
        if matrix is not None:
            delta = _minimum_image_delta(delta, matrix)
            endpoint = coords[first] + delta
        line, = ax.plot(
            [coords[first, i], endpoint[i]], [coords[first, j], endpoint[j]],
            color=bond_color, linewidth=bond_width, zorder=bond_zorder,
            solid_capstyle="round",
        )
        bond_artists.append(line)

    atom_artists = []
    actual_elements = sorted(set(elements))
    for element in actual_elements:
        indices = [index for index, symbol in enumerate(elements) if symbol == element]
        edgecolor = "#333333"
        radii = np.asarray([COVALENT_RADII[element]] * len(indices), dtype=float)
        scatter = ax.scatter(
            projected[indices, 0], projected[indices, 1],
            s=atom_size_scale * radii ** 2,
            c=[CPK_COLORS[element]], edgecolors=edgecolor,
            linewidths=0.8, zorder=atom_zorder, label=element,
        )
        atom_artists.append(scatter)

    label_artists = []
    if label_atoms:
        for index, element in enumerate(elements):
            label_artists.append(ax.text(
                projected[index, 0], projected[index, 1], element,
                ha="center", va="center", color="#222222",
                zorder=label_zorder,
            ))

    legend = None
    if show_legend and actual_elements:
        handles = []
        for element in actual_elements:
            edgecolor = "#333333"
            handles.append(Line2D(
                [], [], marker="o", linestyle="None", markersize=5.5,
                markerfacecolor=CPK_COLORS[element], markeredgecolor=edgecolor,
                label=element,
            ))
        legend = ax.legend(
            handles=handles, loc="best", frameon=True, fontsize="small",
            borderpad=0.35, labelspacing=0.25, handletextpad=0.45,
        )

    axis_names = ("x", "y", "z")
    ax.set_xlabel(axis_names[i])
    ax.set_ylabel(axis_names[j])
    ax.set_aspect("equal", adjustable="datalim")
    color_key = "Atom colors: " + ", ".join(
        f"{element} ({_COLOR_NAMES.get(element, 'standard')})"
        for element in actual_elements
    )
    return {
        "atom_color_key": color_key,
        "entity_colors": {element: CPK_COLORS[element] for element in actual_elements},
        "atom_legend_panel": panel_id if legend is not None else None,
        "elements": actual_elements,
        "bonds": bonds,
        "bond_zorder": bond_zorder,
        "atom_zorder": atom_zorder,
        "label_zorder": label_zorder,
        "bond_artists": bond_artists,
        "atom_artists": atom_artists,
        "label_artists": label_artists,
        "legend": legend,
    }


def _structure_positions(structure: Any) -> Any:
    if hasattr(structure, "get_positions"):
        return structure.get_positions()
    if hasattr(structure, "cart_coords"):
        return structure.cart_coords
    if hasattr(structure, "positions"):
        return structure.positions
    if isinstance(structure, dict):
        return structure.get("positions")
    if isinstance(structure, (tuple, list)) and len(structure) == 2:
        return structure[1]
    return structure


def compute_projection_width_ratios(
    structures: Sequence[Any],
    *,
    view: str = "xz",
    min_ratio: float = 0.35,
) -> list[float]:
    """Return per-structure width ratios from projected geometric aspect ratios."""
    import numpy as np

    if min_ratio <= 0:
        raise ValueError("min_ratio must be positive")
    i, j = _view_indices(view)
    ratios: list[float] = []
    for structure in structures:
        coords = _as_positions(_structure_positions(structure))
        if len(coords) == 0:
            ratios.append(float(min_ratio))
            continue
        projected = coords[:, (i, j)]
        spans = np.ptp(projected, axis=0)
        width, height = float(spans[0]), float(spans[1])
        if width <= 1e-12 and height <= 1e-12:
            ratio = 1.0
        elif height <= 1e-12:
            ratio = max(float(min_ratio), width / max(height, 1e-12))
        else:
            ratio = width / height
        ratios.append(max(float(min_ratio), ratio))
    if not ratios:
        return []
    return ratios


__all__ = [
    "COVALENT_RADII",
    "CPK_COLORS",
    "compute_projection_width_ratios",
    "infer_bonds",
    "render_atomic_structure",
]
