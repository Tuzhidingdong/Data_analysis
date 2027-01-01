"""Domain-neutral 2D rendering helpers for atomic and molecular structures.

NumPy and Matplotlib are imported only inside the functions that need them so
the package's numerical helpers remain importable without plotting dependencies.
"""
from __future__ import annotations

from typing import Any, Sequence


# Cordero et al.-style single-bond covalent radii, in angstroms.
# The table covers every element from hydrogen through bismuth.
COVALENT_RADII: dict[str, float] = {
    "H": 0.31, "He": 0.28, "Li": 1.28, "Be": 0.96, "B": 0.84,
    "C": 0.76, "N": 0.71, "O": 0.66, "F": 0.57, "Ne": 0.58,
    "Na": 1.66, "Mg": 1.41, "Al": 1.21, "Si": 1.11, "P": 1.07,
    "S": 1.05, "Cl": 1.02, "Ar": 1.06, "K": 2.03, "Ca": 1.76,
    "Sc": 1.70, "Ti": 1.60, "V": 1.53, "Cr": 1.39, "Mn": 1.39,
    "Fe": 1.32, "Co": 1.26, "Ni": 1.24, "Cu": 1.32, "Zn": 1.22,
    "Ga": 1.22, "Ge": 1.20, "As": 1.19, "Se": 1.20, "Br": 1.20,
    "Kr": 1.16, "Rb": 2.20, "Sr": 1.95, "Y": 1.90, "Zr": 1.75,
    "Nb": 1.64, "Mo": 1.54, "Tc": 1.47, "Ru": 1.46, "Rh": 1.42,
    "Pd": 1.39, "Ag": 1.45, "Cd": 1.44, "In": 1.42, "Sn": 1.39,
    "Sb": 1.39, "Te": 1.38, "I": 1.39, "Xe": 1.40, "Cs": 2.44,
    "Ba": 2.15, "La": 2.07, "Ce": 2.04, "Pr": 2.03, "Nd": 2.01,
    "Pm": 1.99, "Sm": 1.98, "Eu": 1.98, "Gd": 1.96, "Tb": 1.94,
    "Dy": 1.92, "Ho": 1.92, "Er": 1.89, "Tm": 1.90, "Yb": 1.87,
    "Lu": 1.87, "Hf": 1.75, "Ta": 1.70, "W": 1.62, "Re": 1.51,
    "Os": 1.44, "Ir": 1.41, "Pt": 1.36, "Au": 1.36, "Hg": 1.32,
    "Tl": 1.45, "Pb": 1.46, "Bi": 1.48,
}

# Conventional CPK/Jmol-inspired hues, stable across all output panels.
CPK_COLORS: dict[str, str] = {
    "H": "#FFFFFF", "He": "#D9FFFF", "Li": "#CC80FF", "Be": "#C2FF00",
    "B": "#FFB5B5", "C": "#909090", "N": "#3050F8", "O": "#FF0D0D",
    "F": "#90E050", "Ne": "#B3E3F5", "Na": "#AB5CF2", "Mg": "#8AFF00",
    "Al": "#BFA6A6", "Si": "#F0C8A0", "P": "#FF8000", "S": "#FFFF30",
    "Cl": "#1FF01F", "Ar": "#80D1E3", "K": "#8F40D4", "Ca": "#3DFF00",
    "Sc": "#E6E6E6", "Ti": "#BFC2C7", "V": "#A6A6AB", "Cr": "#8A99C7",
    "Mn": "#9C7AC7", "Fe": "#E06633", "Co": "#F090A0", "Ni": "#50D050",
    "Cu": "#C88033", "Zn": "#7D80B0", "Ga": "#C28F8F", "Ge": "#668F8F",
    "As": "#BD80E3", "Se": "#FFA100", "Br": "#A62929", "Kr": "#5CB8D1",
    "Rb": "#702EB0", "Sr": "#00FF00", "Y": "#94FFFF", "Zr": "#94E0E0",
    "Nb": "#73C2C9", "Mo": "#54B5B5", "Tc": "#3B9E8F", "Ru": "#248F8F",
    "Rh": "#0A7D8C", "Pd": "#006985", "Ag": "#C0C0C0", "Cd": "#FFD98F",
    "In": "#A67573", "Sn": "#668080", "Sb": "#9E63B5", "Te": "#D47A00",
    "I": "#940094", "Xe": "#429EB0", "Cs": "#57178F", "Ba": "#00C900",
    "La": "#70D4FF", "Ce": "#FFFFC7", "Pr": "#D9FFC7", "Nd": "#C7FFC7",
    "Pm": "#A3FFC7", "Sm": "#8FFFC7", "Eu": "#61FFC7", "Gd": "#45FFC7",
    "Tb": "#30FFC7", "Dy": "#1FFFC7", "Ho": "#00FF9C", "Er": "#00E675",
    "Tm": "#00D452", "Yb": "#00BF38", "Lu": "#00AB24", "Hf": "#4DC2FF",
    "Ta": "#4DA6FF", "W": "#2194D6", "Re": "#267DAB", "Os": "#266696",
    "Ir": "#175487", "Pt": "#D0D0E0", "Au": "#FFD123", "Hg": "#B8B8D0",
    "Tl": "#A6544D", "Pb": "#575961", "Bi": "#9E4FB5",
}

def _academic_color(hex_color: str) -> str:
    """Desaturate an element hue toward a soft neutral grey."""
    import colorsys

    rgb = tuple(int(hex_color[index:index + 2], 16) / 255.0 for index in (1, 3, 5))
    hue, lightness, saturation = colorsys.rgb_to_hls(*rgb)
    muted = colorsys.hls_to_rgb(
        hue, min(0.88, max(0.48, lightness * 0.88 + 0.08)), saturation * 0.48
    )
    return "#" + "".join(f"{round(value * 255):02X}" for value in muted)

# Preserve established publication colors and derive stable muted hues for new elements.
_ACADEMIC_OVERRIDES = {
    "H": "#FFFFFF", "B": "#D9A8A3", "C": "#555B61", "N": "#557CA8",
    "O": "#C96F68", "F": "#8FB58A", "Na": "#9D83B8", "Mg": "#9BB77B",
    "Al": "#B9A3A0", "Si": "#C6AE92", "P": "#D58A4B", "S": "#C7B66F",
    "Cl": "#83AA83", "K": "#947EB0", "Ca": "#9DBA85", "Ti": "#9B9DB0",
    "V": "#8A9CAF", "Cr": "#8797B5", "Mn": "#A18DB8", "Fe": "#BE806B",
    "Co": "#B78B9B", "Ni": "#7FA58D", "Cu": "#B58D70", "Zn": "#8292B3",
    "Br": "#A76F70", "Pd": "#63999B", "Ag": "#AEB3B7", "I": "#9479A0",
    "Pt": "#A7A6B8", "Au": "#C6A65F",
}
ACADEMIC_CPK_COLORS: dict[str, str] = {
    element: _ACADEMIC_OVERRIDES.get(element, _academic_color(color))
    for element, color in CPK_COLORS.items()
}

# Human-readable names support deterministic vector atom-legend labels.
_COLOR_NAMES = {
    "H": "white", "He": "pale cyan", "Li": "violet", "Be": "green",
    "B": "salmon", "C": "grey", "N": "blue", "O": "red", "F": "green",
    "Ne": "pale cyan", "Na": "violet", "Mg": "green", "Al": "salmon",
    "Si": "tan", "P": "orange", "S": "yellow", "Cl": "green", "Ar": "cyan",
    "K": "violet", "Ca": "green", "Sc": "silver", "Ti": "grey", "V": "grey",
    "Cr": "blue-grey", "Mn": "violet", "Fe": "orange-brown", "Co": "pink",
    "Ni": "green", "Cu": "copper", "Zn": "blue-grey", "Ga": "salmon",
    "Ge": "blue-grey", "As": "violet", "Se": "orange", "Br": "dark red",
    "Kr": "cyan", "Rb": "violet", "Sr": "green", "Y": "pale cyan",
    "Zr": "pale cyan", "Nb": "teal", "Mo": "teal", "Tc": "teal",
    "Ru": "teal", "Rh": "teal", "Pd": "teal", "Ag": "silver",
    "Cd": "gold", "In": "salmon", "Sn": "blue-grey", "Sb": "violet",
    "Te": "orange", "I": "purple", "Xe": "teal", "Cs": "violet",
    "Ba": "green", "La": "pale cyan", "Ce": "pale yellow", "Pr": "pale green",
    "Nd": "pale green", "Pm": "pale green", "Sm": "pale green",
    "Eu": "pale green", "Gd": "pale green", "Tb": "pale green",
    "Dy": "pale green", "Ho": "green", "Er": "green", "Tm": "green",
    "Yb": "green", "Lu": "green", "Hf": "cyan", "Ta": "blue",
    "W": "blue", "Re": "blue", "Os": "blue", "Ir": "blue", "Pt": "pale grey",
    "Au": "gold", "Hg": "pale grey", "Tl": "red-brown", "Pb": "grey",
    "Bi": "violet",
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


def _context_color(color: str, amount: float) -> Any:
    """Move an RGB color toward a light neutral grey without changing its identity."""
    from matplotlib.colors import to_rgb

    red, green, blue = to_rgb(color)
    grey = 0.2126 * red + 0.7152 * green + 0.0722 * blue
    grey = 0.72 * grey + 0.28
    return tuple((1.0 - amount) * value + amount * grey
                 for value in (red, green, blue))


def _clean_axes(ax: Any) -> None:
    """Remove all axis furniture without suppressing data artists."""
    for spine in ax.spines.values():
        spine.set_visible(False)
    ax.set_xticks([])
    ax.set_yticks([])
    ax.tick_params(
        axis="both", which="both", bottom=False, top=False,
        left=False, right=False, labelbottom=False, labelleft=False,
    )
    ax.set_xlabel("")
    ax.set_ylabel("")


def _draw_scale_bar(ax: Any, length: float, *, zorder: float) -> tuple[Any, Any]:
    """Draw a dimensioned scale bar in data coordinates."""
    import math

    if not math.isfinite(float(length)) or float(length) <= 0:
        raise ValueError("scale_bar_angstrom must be a finite positive number")
    xlim = tuple(map(float, ax.get_xlim()))
    ylim = tuple(map(float, ax.get_ylim()))
    x_span = max(abs(xlim[1] - xlim[0]), 1e-9)
    y_span = max(abs(ylim[1] - ylim[0]), 1e-9)
    required_span = float(length) / 0.72
    if required_span > x_span:
        ax.set_xlim(xlim[0], xlim[0] + required_span)
        xlim = tuple(map(float, ax.get_xlim()))
        x_span = max(abs(xlim[1] - xlim[0]), 1e-9)
    x1 = xlim[1] - 0.06 * x_span
    x0 = x1 - float(length)
    y0 = ylim[0] + 0.08 * y_span
    line, = ax.plot(
        [x0, x1], [y0, y0], color="#222222", linewidth=2.0,
        solid_capstyle="butt", zorder=zorder,
    )
    label = ax.text(
        (x0 + x1) / 2.0, y0 + 0.035 * y_span, f"{float(length):g} Å",
        ha="center", va="bottom", fontsize="small", color="#222222",
        zorder=zorder + 0.1,
        bbox={"boxstyle": "round,pad=0.16", "facecolor": "white",
              "edgecolor": "none", "alpha": 0.88},
    )
    return line, label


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
    palette: str = "cpk",
    depth_sort: bool = True,
    depth_cueing: bool = False,
    focus_indices: Sequence[int] | None = None,
    context_alpha: float = 0.28,
    context_scale: float = 0.72,
    context_desaturate: float = 0.55,
    clean_frame: bool = False,
    scale_bar_angstrom: float | None = None,
) -> dict[str, Any]:
    """Render a domain-neutral atomic diagram with optional visual hierarchy.

    Depth sorting uses the coordinate normal to the selected projection and
    paints increasing normal coordinates last (far-to-near for the standard
    positive-normal viewing convention). NumPy and Matplotlib remain lazy imports.
    """
    import math
    import numpy as np
    from matplotlib.lines import Line2D
    from matplotlib.colors import to_rgba

    if not bond_zorder < atom_zorder < label_zorder:
        raise ValueError("zorder must satisfy bond_zorder < atom_zorder < label_zorder")
    if panel_id is not None and (not isinstance(panel_id, str) or not panel_id.strip()):
        raise ValueError("panel_id must be a non-empty string or None")
    if palette not in {"cpk", "academic"}:
        raise ValueError("palette must be either 'cpk' or 'academic'")
    if not math.isfinite(float(context_alpha)) or not 0.0 <= float(context_alpha) <= 1.0:
        raise ValueError("context_alpha must be between 0 and 1")
    if not math.isfinite(float(context_scale)) or not 0.0 < float(context_scale) <= 1.0:
        raise ValueError("context_scale must be greater than 0 and at most 1")
    if (not math.isfinite(float(context_desaturate))
            or not 0.0 <= float(context_desaturate) <= 1.0):
        raise ValueError("context_desaturate must be between 0 and 1")
    if scale_bar_angstrom is not None and (
        not math.isfinite(float(scale_bar_angstrom)) or float(scale_bar_angstrom) <= 0
    ):
        raise ValueError("scale_bar_angstrom must be a finite positive number")

    coords = _as_positions(positions)
    elements = [str(symbol) for symbol in symbols]
    if len(elements) != len(coords):
        raise ValueError("symbols and positions must have the same length")
    palette_colors = CPK_COLORS if palette == "cpk" else ACADEMIC_CPK_COLORS
    unknown = sorted(set(elements) - set(palette_colors))
    if unknown:
        raise ValueError(f"no {palette} color is defined for: {', '.join(unknown)}")

    i, j = _view_indices(view)
    depth_axis = next(axis for axis in range(3) if axis not in (i, j))
    projected = coords[:, (i, j)]
    depth_values = coords[:, depth_axis] if len(coords) else np.asarray([], dtype=float)

    if focus_indices is None:
        focus_set: set[int] = set()
        hierarchy_enabled = False
    else:
        if isinstance(focus_indices, (str, bytes)):
            raise ValueError("focus_indices must be a sequence of integer atom indices")
        focus_set = set()
        for index in focus_indices:
            if isinstance(index, bool) or not isinstance(index, (int, np.integer)):
                raise ValueError("focus_indices must contain integer atom indices")
            if index < 0 or index >= len(elements):
                raise ValueError(f"focus atom index {index} is out of range")
            focus_set.add(int(index))
        hierarchy_enabled = True

    context_set = set(range(len(elements))) - focus_set if hierarchy_enabled else set()
    focus_count = len(focus_set)
    context_count = len(context_set)

    if len(depth_values):
        minimum_depth = float(np.min(depth_values))
        maximum_depth = float(np.max(depth_values))
        depth_span = maximum_depth - minimum_depth
        depth_strength = (
            (depth_values - minimum_depth) / depth_span
            if depth_span > 1e-12 else np.ones(len(depth_values), dtype=float)
        )
    else:
        depth_strength = np.asarray([], dtype=float)

    def depth_factor(atom_index: int) -> float:
        if not depth_cueing or (hierarchy_enabled and atom_index in focus_set):
            return 1.0
        return 0.65 + 0.35 * float(depth_strength[atom_index])

    atom_order = list(range(len(elements)))
    if depth_sort:
        atom_order.sort(key=lambda index: (
            index in focus_set if hierarchy_enabled else False,
            float(depth_values[index]), index,
        ))
    elif hierarchy_enabled:
        # Focus remains a true foreground layer even when geometric depth
        # sorting is explicitly disabled.
        atom_order.sort(key=lambda index: (index in focus_set, index))

    bonds = infer_bonds(
        elements, coords, cell=cell, scale=scale, max_bond_length=max_bond_length,
    )
    matrix = None if cell is None else np.asarray(cell, dtype=float)
    bond_order = list(range(len(bonds)))
    if depth_sort:
        bond_order.sort(key=lambda bond_index: (
            float((depth_values[bonds[bond_index][0]] +
                   depth_values[bonds[bond_index][1]]) / 2.0),
            bond_index,
        ))

    bond_artists_by_index: dict[int, Any] = {}
    for bond_index in bond_order:
        first, second = bonds[bond_index]
        endpoint = coords[second]
        delta = coords[second] - coords[first]
        if matrix is not None:
            delta = _minimum_image_delta(delta, matrix)
            endpoint = coords[first] + delta
        both_context = hierarchy_enabled and first in context_set and second in context_set
        factor = 0.5 * (depth_factor(first) + depth_factor(second))
        alpha = (float(context_alpha) if both_context else 1.0) * factor
        line, = ax.plot(
            [coords[first, i], endpoint[i]], [coords[first, j], endpoint[j]],
            color=to_rgba(bond_color, alpha), linewidth=bond_width,
            zorder=bond_zorder, solid_capstyle="round",
        )
        bond_artists_by_index[bond_index] = line

    # Preserve the original bond_artists-to-bonds positional contract; the
    # independent bond_draw_order field records the actual Painter draw order.
    bond_artists = [bond_artists_by_index[index] for index in range(len(bonds))]

    atom_artist_by_index: dict[int, Any] = {}
    for atom_index in atom_order:
        element = elements[atom_index]
        is_context = atom_index in context_set
        radius = float(COVALENT_RADII[element])
        cue_factor = depth_factor(atom_index)
        size_factor = float(context_scale) if is_context else 1.0
        size_factor *= (0.88 + 0.12 * cue_factor) if depth_cueing else 1.0
        color = palette_colors[element]
        if is_context:
            color = _context_color(color, float(context_desaturate))
        alpha = (float(context_alpha) if is_context else 1.0) * cue_factor
        edgecolor = "#333333" if element == "H" or not is_context else "#777777"
        collection = ax.scatter(
            [projected[atom_index, 0]], [projected[atom_index, 1]],
            s=[float(atom_size_scale) * radius ** 2 * size_factor ** 2],
            c=[color], edgecolors=edgecolor, alpha=alpha,
            linewidths=0.65 if is_context else 0.9,
            zorder=atom_zorder, label=element,
        )
        atom_artist_by_index[atom_index] = collection

    # Preserve the historical element/index ordering of atom_artists while
    # creating the collections in painter order.
    atom_artists = [
        atom_artist_by_index[index]
        for index in sorted(range(len(elements)), key=lambda value: (elements[value], value))
    ]

    label_artists_by_index: dict[int, Any] = {}
    if label_atoms:
        for atom_index in atom_order:
            is_context = atom_index in context_set
            label_artists_by_index[atom_index] = ax.text(
                projected[atom_index, 0], projected[atom_index, 1], elements[atom_index],
                ha="center", va="center",
                color="#777777" if is_context else "#222222",
                alpha=float(context_alpha) if is_context else 1.0,
                zorder=label_zorder,
                bbox=({"boxstyle": "round,pad=0.08", "facecolor": "white",
                       "edgecolor": "none", "alpha": 0.72} if is_context else None),
            )
    label_artists = [
        label_artists_by_index[index]
        for index in range(len(elements)) if index in label_artists_by_index
    ]

    legend = None
    actual_elements = sorted(set(elements))
    if show_legend and actual_elements:
        handles = [
            Line2D(
                [], [], marker="o", linestyle="None", markersize=5.5,
                markerfacecolor=palette_colors[element], markeredgecolor="#333333",
                label=element,
            )
            for element in actual_elements
        ]
        legend = ax.legend(
            handles=handles, loc="best", frameon=True, fontsize="small",
            borderpad=0.35, labelspacing=0.25, handletextpad=0.45,
        )

    axis_names = ("x", "y", "z")
    if not clean_frame:
        ax.set_xlabel(axis_names[i])
        ax.set_ylabel(axis_names[j])
    ax.set_aspect("equal", adjustable="datalim")
    if clean_frame:
        _clean_axes(ax)

    scale_bar_artist = None
    scale_bar_text = None
    if scale_bar_angstrom is not None:
        scale_bar_artist, scale_bar_text = _draw_scale_bar(
            ax, float(scale_bar_angstrom), zorder=label_zorder + 1.0,
        )
        if clean_frame:
            _clean_axes(ax)

    color_label = "Atom colors" if palette == "cpk" else "Atom colors (academic)"
    color_key = color_label + ": " + ", ".join(
        f"{element} ({_COLOR_NAMES.get(element, 'standard')})"
        for element in actual_elements
    )
    return {
        "atom_color_key": color_key,
        "entity_colors": {element: palette_colors[element] for element in actual_elements},
        "atom_legend_panel": panel_id if legend is not None else None,
        "elements": actual_elements,
        "bonds": bonds,
        "bond_zorder": bond_zorder,
        "atom_zorder": atom_zorder,
        "label_zorder": label_zorder,
        "bond_artists": bond_artists,
        "atom_artists": atom_artists,
        "atom_artist_by_index": atom_artist_by_index,
        "atom_draw_order": atom_order,
        "bond_draw_order": [bonds[index] for index in bond_order],
        "label_artists": label_artists,
        "legend": legend,
        "palette": palette,
        "depth_axis": depth_axis,
        "depth_cueing": bool(depth_cueing),
        "focus_count": focus_count,
        "context_count": context_count,
        "has_visual_hierarchy": hierarchy_enabled,
        "focus_indices": sorted(focus_set),
        "context_indices": sorted(context_set),
        "clean_frame": bool(clean_frame),
        "scale_bar_angstrom": scale_bar_angstrom,
        "scale_bar_artist": scale_bar_artist,
        "scale_bar_text": scale_bar_text,
    }


def _xy_point(point: Sequence[float], name: str) -> tuple[float, float]:
    if isinstance(point, (str, bytes)) or len(point) < 2:
        raise ValueError(f"{name} must contain at least two coordinates")
    x, y = float(point[0]), float(point[1])
    if not (float("-inf") < x < float("inf") and float("-inf") < y < float("inf")):
        raise ValueError(f"{name} coordinates must be finite")
    return x, y

def _normal_offset_label_position(
    ax: Any,
    start: tuple[float, float],
    end: tuple[float, float],
    offset_pt: float,
    *,
    curvature: float = 0.0,
) -> tuple[tuple[float, float], tuple[float, float]]:
    """Return a data-space anchor and a display-space normal offset in points."""
    import math

    distance = float(offset_pt)
    bend = float(curvature)
    if not math.isfinite(distance) or distance < 0.0:
        raise ValueError("label_offset_pt must be a finite non-negative number")
    if not math.isfinite(bend):
        raise ValueError("curvature must be finite")

    display_start, display_end = ax.transData.transform((start, end))
    dx = float(display_end[0] - display_start[0])
    dy = float(display_end[1] - display_start[1])
    length = math.hypot(dx, dy)
    midpoint = (
        (float(display_start[0]) + float(display_end[0])) / 2.0,
        (float(display_start[1]) + float(display_end[1])) / 2.0,
    )
    if length <= 1e-12:
        normal = (0.0, 1.0)
        curve_midpoint = midpoint
    else:
        normal = (-dy / length, dx / length)
        # Matplotlib arc3 uses a quadratic Bezier control point displaced
        # by curvature times the perpendicular chord in display space.
        curve_midpoint = (
            midpoint[0] + 0.5 * bend * dy,
            midpoint[1] - 0.5 * bend * dx,
        )
        side = (
            (curve_midpoint[0] - midpoint[0]) * normal[0]
            + (curve_midpoint[1] - midpoint[1]) * normal[1]
        )
        if side < 0.0:
            normal = (-normal[0], -normal[1])

    anchor = ax.transData.inverted().transform(curve_midpoint)
    return (
        (float(anchor[0]), float(anchor[1])),
        (normal[0] * distance, normal[1] * distance),
    )


def draw_interaction_bond(
    ax: Any,
    p1: Sequence[float],
    p2: Sequence[float],
    *,
    label: str | None = None,
    kind: str = "forming",
    color: str = "#D55E00",
    linewidth: float = 1.4,
    label_offset_pt: float = 6.0,
    zorder: float = 2.6,
) -> dict[str, Any]:
    """Draw a labelled forming/breaking/hydrogen-bond interaction."""
    styles = {
        "forming": "--", "breaking": "-.", "hydrogen": ":",
        "hydrogen_bond": ":", "hydrogen-bond": ":",
    }
    if kind not in styles:
        raise ValueError("kind must be 'forming', 'breaking' or 'hydrogen'")
    start = _xy_point(p1, "p1")
    end = _xy_point(p2, "p2")
    line, = ax.plot(
        [start[0], end[0]], [start[1], end[1]],
        linestyle=styles[kind], color=color, linewidth=linewidth, zorder=zorder,
    )
    text = None
    if label is not None:
        label_anchor, label_offset = _normal_offset_label_position(
            ax, start, end, label_offset_pt,
        )
        text = ax.annotate(
            str(label), xy=label_anchor, xycoords="data",
            xytext=label_offset, textcoords="offset points",
            ha="center", va="center", color="#222222", fontsize="small",
            zorder=zorder + 0.1,
            bbox={"boxstyle": "round,pad=0.18", "facecolor": "white",
                  "edgecolor": "#DDDDDD", "linewidth": 0.4, "alpha": 0.92},
        )
    return {"line": line, "label": text}


def draw_focus_halo(
    ax: Any,
    center: Sequence[float],
    radius: float,
    *,
    color: str = "#0072B2",
    linestyle: str = "--",
    fill_alpha: float = 0.08,
    zorder: float = 1.5,
) -> Any:
    """Draw a subtle, high-contrast halo around an active centre."""
    import math
    from matplotlib.colors import to_rgba
    from matplotlib.patches import Circle

    x, y = _xy_point(center, "center")
    if not math.isfinite(float(radius)) or float(radius) <= 0:
        raise ValueError("radius must be a finite positive number")
    if not 0.0 <= float(fill_alpha) <= 1.0:
        raise ValueError("fill_alpha must be between 0 and 1")
    patch = Circle(
        (x, y), float(radius), facecolor=to_rgba(color, float(fill_alpha)),
        edgecolor=color, linewidth=1.5, linestyle=linestyle, zorder=zorder,
    )
    ax.add_patch(patch)
    return patch


def draw_curved_transfer_arrow(
    ax: Any,
    start: Sequence[float],
    end: Sequence[float],
    *,
    label: str | None = None,
    rad: float = 0.25,
    label_offset_pt: float = 6.0,
    color: str = "#0072B2",
    linewidth: float = 1.6,
    zorder: float = 2.8,
) -> dict[str, Any]:
    """Draw a curved transfer arrow and an optional backed annotation."""
    import math

    p_start = _xy_point(start, "start")
    p_end = _xy_point(end, "end")
    if not math.isfinite(float(rad)):
        raise ValueError("rad must be finite")
    arrow = ax.annotate(
        "", xy=p_end, xytext=p_start,
        arrowprops={
            "arrowstyle": "-|>", "connectionstyle": f"arc3,rad={float(rad):g}",
            "color": color, "linewidth": linewidth, "shrinkA": 1.0, "shrinkB": 1.0,
        },
        zorder=zorder,
    )
    text = None
    if label is not None:
        label_anchor, label_offset = _normal_offset_label_position(
            ax, p_start, p_end, label_offset_pt, curvature=float(rad),
        )
        text = ax.annotate(
            str(label), xy=label_anchor, xycoords="data",
            xytext=label_offset, textcoords="offset points",
            ha="center", va="center", color="#222222",
            fontsize="small", zorder=zorder + 0.1,
            bbox={"boxstyle": "round,pad=0.18", "facecolor": "white",
                  "edgecolor": "#DDDDDD", "linewidth": 0.4, "alpha": 0.92},
        )
    return {"arrow": arrow, "label": text}


def compose_structure_with_backdrop(
    ax: Any,
    image_path: str,
    *,
    elements: Sequence[str],
    extent: Sequence[float] | None = None,
    palette: str = "academic",
    show_legend: bool = True,
    panel_id: str | None = None,
    scale_bar_label: str | None = None,
) -> dict[str, Any]:
    """Place an external 3D render under vector legend and scale annotations."""
    from matplotlib.image import imread

    if palette not in {"cpk", "academic"}:
        raise ValueError("palette must be either 'cpk' or 'academic'")
    if panel_id is not None and (not isinstance(panel_id, str) or not panel_id.strip()):
        raise ValueError("panel_id must be a non-empty string or None")
    palette_colors = CPK_COLORS if palette == "cpk" else ACADEMIC_CPK_COLORS
    actual_elements = sorted({str(element) for element in elements})
    unknown = sorted(set(actual_elements) - set(palette_colors))
    if unknown:
        raise ValueError(f"no {palette} color is defined for: {', '.join(unknown)}")

    image = imread(str(image_path))
    image_kwargs: dict[str, Any] = {"aspect": "auto", "zorder": 0}
    if extent is not None:
        image_kwargs["extent"] = extent
    backdrop = ax.imshow(image, **image_kwargs)

    legend = None
    if show_legend and actual_elements:
        handles = []
        for element in actual_elements:
            # Register each legend proxy with the Axes for text-integrity checks.
            handle, = ax.plot(
                [], [], marker="o", linestyle="None", markersize=5.5,
                markerfacecolor=palette_colors[element], markeredgecolor="#333333",
                label=element,
            )
            handles.append(handle)
        legend = ax.legend(
            handles=handles, loc="upper right", frameon=True, fontsize="small",
            borderpad=0.35, labelspacing=0.25, handletextpad=0.45, framealpha=0.94,
        )
        legend.set_zorder(4.0)

    scale_bar_artist = None
    scale_bar_text = None
    if scale_bar_label is not None:
        if not isinstance(scale_bar_label, str) or not scale_bar_label.strip():
            raise ValueError("scale_bar_label must be a non-empty string or None")
        x0, x1, y = 0.78, 0.94, 0.085
        scale_bar_artist, = ax.plot(
            [x0, x1], [y, y], transform=ax.transAxes,
            color="#222222", linewidth=2.0, solid_capstyle="butt", zorder=4.2,
        )
        scale_bar_text = ax.text(
            (x0 + x1) / 2.0, y + 0.025, scale_bar_label,
            transform=ax.transAxes, ha="center", va="bottom",
            color="#222222", fontsize="small", zorder=4.3,
            bbox={"boxstyle": "round,pad=0.16", "facecolor": "white",
                  "edgecolor": "none", "alpha": 0.90},
        )

    _clean_axes(ax)
    ax.set_aspect("auto")
    color_label = "Atom colors" if palette == "cpk" else "Atom colors (academic)"
    color_key = color_label + ": " + ", ".join(
        f"{element} ({_COLOR_NAMES.get(element, 'standard')})"
        for element in actual_elements
    )
    return {
        "atom_color_key": color_key,
        "entity_colors": {element: palette_colors[element] for element in actual_elements},
        "atom_legend_panel": panel_id if legend is not None else None,
        "elements": actual_elements,
        "legend": legend,
        "backdrop_path": str(image_path),
        "backdrop_artist": backdrop,
        "scale_bar_label": scale_bar_label,
        "scale_bar_artist": scale_bar_artist,
        "scale_bar_text": scale_bar_text,
        "palette": palette,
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
    "ACADEMIC_CPK_COLORS",
    "draw_interaction_bond",
    "draw_focus_halo",
    "draw_curved_transfer_arrow",
    "compose_structure_with_backdrop",
    "compute_projection_width_ratios",
    "infer_bonds",
    "render_atomic_structure",
]
