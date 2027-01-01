"""Optional OVITO/Tachyon rendering for domain-neutral atomic structures."""
from __future__ import annotations

import importlib
import math
import os
import re
from pathlib import Path
from typing import Any, Mapping, Sequence


_METALS = frozenset(
    "Li Be Na Mg Al K Ca Sc Ti V Cr Mn Fe Co Ni Cu Zn Ga Rb Sr Y Zr Nb Mo "
    "Tc Ru Rh Pd Ag Cd In Sn Cs Ba La Ce Pr Nd Pm Sm Eu Gd Tb Dy Ho Er Tm "
    "Yb Lu Hf Ta W Re Os Ir Pt Au Hg Tl Pb Bi".split()
)
_SUFFIXES = {".cif", ".vasp", ".xyz", ".pdb", ".lmp", ".dump"}


def is_ovito_available() -> bool:
    """Return whether OVITO can be imported without making it a package dependency."""
    try:
        importlib.import_module("ovito")
    except Exception:
        return False
    return True


def _load_ovito_modules() -> dict[str, Any]:
    try:
        return {
            "io": importlib.import_module("ovito.io"),
            "data": importlib.import_module("ovito.data"),
            "pipeline": importlib.import_module("ovito.pipeline"),
            "modifiers": importlib.import_module("ovito.modifiers"),
            "vis": importlib.import_module("ovito.vis"),
        }
    except Exception as exc:
        raise ImportError(
            "3D atomic rendering requires the optional OVITO Python package. "
            "Install it with pip install ovito and retry render_atomic_structure_3d()."
        ) from exc


def _element(value: Any) -> str:
    match = re.match(r"^\s*([A-Z][a-z]?)", str(value))
    return match.group(1) if match else str(value).strip()


def _symbols_from_data(data: Any) -> list[str]:
    particles = data.particles
    try:
        type_ids = particles["Particle Type"]
        type_collection = particles.particle_types
        type_names = {
            int(type_id): _element(type_collection.type_by_id(int(type_id)).name)
            for type_id in set(int(value) for value in type_ids)
        }
        return [type_names[int(value)] for value in type_ids]
    except Exception as exc:
        raise ValueError(
            "The input has no resolvable element names. Use a CIF/POSCAR/XYZ/PDB "
            "with element symbols or pass (symbols, positions, cell)."
        ) from exc


def _extract_source(source: Any, ovito: Mapping[str, Any]) -> dict[str, Any]:
    import numpy as np

    cell = None
    origin = np.zeros(3, dtype=float)
    pbc = (False, False, False)
    if isinstance(source, (str, os.PathLike)):
        path = Path(source).expanduser()
        if not path.is_file():
            raise FileNotFoundError(f"Atomic structure file does not exist: {path}")
        if path.suffix.lower() not in _SUFFIXES and path.name.lower() not in {"poscar", "contcar"}:
            raise ValueError(f"Unsupported structure format: {path.suffix or path.name}")
        data = ovito["io"].import_file(str(path)).compute(0)
        symbols = _symbols_from_data(data)
        positions = np.asarray(data.particles.positions, dtype=float)
        if data.cell is not None:
            matrix = np.asarray(data.cell[...], dtype=float)
            if matrix.shape != (3, 4):
                raise ValueError(f"Unexpected OVITO cell matrix shape: {matrix.shape}")
            cell = matrix[:, :3].T.copy()
            origin = matrix[:, 3].copy()
            pbc = tuple(bool(item) for item in data.cell.pbc)
    elif isinstance(source, tuple) and len(source) == 3:
        symbols, positions, cell_value = source
        symbols = [_element(item) for item in symbols]
        positions = np.asarray(positions, dtype=float)
        if cell_value is not None:
            cell = np.asarray(cell_value, dtype=float)
            pbc = (True, True, True)
    elif all(hasattr(source, name) for name in ("get_chemical_symbols", "get_positions", "get_cell")):
        symbols = [_element(item) for item in source.get_chemical_symbols()]
        positions = np.asarray(source.get_positions(), dtype=float)
        raw_cell = source.get_cell()
        candidate_cell = np.asarray(getattr(raw_cell, "array", raw_cell), dtype=float)
        pbc = tuple(bool(item) for item in np.asarray(getattr(source, "pbc", True)).reshape(-1))
        # ASE uses a zero-sized default cell for isolated molecules. Treat that
        # as a non-periodic cluster rather than rejecting an otherwise valid Atoms.
        if candidate_cell.shape == (3, 3) and abs(float(np.linalg.det(candidate_cell))) < 1e-12:
            if any(pbc):
                raise ValueError("periodic ASE Atoms require a non-singular cell")
            cell = None
        else:
            cell = candidate_cell
    else:
        raise TypeError(
            "source must be a structure path, ASE Atoms, or a (symbols, positions, cell) tuple"
        )
    positions = np.asarray(positions, dtype=float)
    if positions.ndim != 2 or positions.shape[1] != 3 or len(symbols) != len(positions):
        raise ValueError("symbols and positions must have matching shape (n_atoms, 3)")
    if len(symbols) == 0 or not np.all(np.isfinite(positions)):
        raise ValueError("the structure must contain atoms with finite coordinates")
    if cell is not None:
        if cell.shape != (3, 3) or not np.all(np.isfinite(cell)):
            raise ValueError("cell must be a finite 3x3 matrix")
        if abs(float(np.linalg.det(cell))) < 1e-12:
            raise ValueError("cell must be non-singular")
    return {"symbols": list(symbols), "positions": positions, "cell": cell,
            "origin": origin, "pbc": pbc}


def _normalize_supercell(value: Sequence[int]) -> tuple[int, int, int]:
    if isinstance(value, (str, bytes)):
        raise ValueError("supercell must contain three positive integers")
    try:
        values = tuple(value)
    except TypeError as exc:
        raise ValueError("supercell must contain three positive integers") from exc
    if len(values) != 3:
        raise ValueError("supercell must contain three positive integers")
    output = []
    for item in values:
        if isinstance(item, bool) or int(item) != item or int(item) < 1:
            raise ValueError("supercell must contain three positive integers")
        output.append(int(item))
    return tuple(output)


def _pairwise_cutoffs(elements: Sequence[str], *, bond_scale: float,
                      bond_cutoffs: Mapping[tuple[str, str], float] | None) -> dict[tuple[str, str], float]:
    from .molecular_render import COVALENT_RADII

    if not math.isfinite(float(bond_scale)) or float(bond_scale) <= 0:
        raise ValueError("bond_scale must be finite and positive")
    present = sorted(set(elements))
    unknown = sorted(set(present) - set(COVALENT_RADII))
    if unknown:
        raise ValueError(f"no covalent radius is defined for: {', '.join(unknown)}")
    explicit: dict[frozenset[str], float] = {}
    for pair, raw_cutoff in (bond_cutoffs or {}).items():
        if not isinstance(pair, tuple) or len(pair) != 2:
            raise ValueError("bond_cutoffs keys must be (element_a, element_b) tuples")
        first, second = (_element(item) for item in pair)
        unknown = [
            element for element in (first, second)
            if element != "M" and element not in COVALENT_RADII
        ]
        if unknown:
            raise ValueError(f"unknown element pair in bond_cutoffs: {pair!r}")
        cutoff = float(raw_cutoff)
        if not math.isfinite(cutoff) or cutoff <= 0:
            raise ValueError(f"bond cutoff for {pair!r} must be finite and positive")
        if first == "M" and second == "M":
            metals = [element for element in present if element in _METALS]
            targets = [
                (metal_a, metal_b)
                for index, metal_a in enumerate(metals)
                for metal_b in metals[index:]
            ]
        elif first == "M":
            targets = [(metal, second) for metal in present if metal in _METALS]
        elif second == "M":
            targets = [(first, metal) for metal in present if metal in _METALS]
        else:
            targets = [(first, second)]
        for target in targets:
            explicit[frozenset(target)] = cutoff
    result = {}
    for index, first in enumerate(present):
        for second in present[index:]:
            key = frozenset((first, second))
            if key in explicit:
                result[(first, second)] = explicit[key]
            elif not (first in _METALS and second in _METALS):
                result[(first, second)] = float(bond_scale) * (
                    COVALENT_RADII[first] + COVALENT_RADII[second]
                )
    return result


def _expand_periodic_payload(payload: Mapping[str, Any], supercell: Sequence[int], *,
                             pad_pbc_bonds: bool, max_cutoff: float) -> dict[str, Any]:
    import itertools
    import numpy as np

    factors = _normalize_supercell(supercell)
    symbols = list(payload["symbols"])
    positions = np.asarray(payload["positions"], dtype=float)
    cell = payload["cell"]
    origin = np.asarray(payload["origin"], dtype=float)
    pbc = tuple(payload["pbc"])
    n_atoms = len(symbols)
    if factors != (1, 1, 1) and cell is None:
        raise ValueError("supercell replication requires a simulation cell")
    if cell is not None:
        cell = np.asarray(cell, dtype=float)
        replicas = [
            (i, j, k) for i in range(factors[0]) for j in range(factors[1])
            for k in range(factors[2])
        ]
        offsets = [np.asarray(item, dtype=float) @ cell for item in replicas]
        positions = np.concatenate([positions + offset for offset in offsets], axis=0)
        symbols = symbols * len(replicas)
        source_indices = np.tile(np.arange(n_atoms, dtype=int), len(replicas))
        cell = np.diag(factors) @ cell
    else:
        source_indices = np.arange(n_atoms, dtype=int)
    original_mask = np.ones(len(symbols), dtype=bool)

    if pad_pbc_bonds and cell is not None and any(pbc):
        inverse = np.linalg.inv(cell)
        fractional = (positions - origin) @ inverse
        bounds = float(max_cutoff) * np.linalg.norm(inverse, axis=0)
        ranges = [
            range(-max(1, int(math.ceil(bounds[i]))), max(1, int(math.ceil(bounds[i]))) + 1)
            if pbc[i] else range(0, 1)
            for i in range(3)
        ]
        pos_groups, symbol_groups, index_groups, mask_groups = (
            [positions], [symbols], [source_indices], [original_mask]
        )
        for shift_tuple in itertools.product(*ranges):
            if shift_tuple == (0, 0, 0):
                continue
            shift = np.asarray(shift_tuple, dtype=float)
            shifted_fractional = fractional + shift
            keep = np.all(
                (shifted_fractional >= -bounds - 1e-12)
                & (shifted_fractional <= 1.0 + bounds + 1e-12), axis=1
            )
            if np.any(keep):
                pos_groups.append(positions[keep] + shift @ cell)
                symbol_groups.append([symbols[i] for i in np.flatnonzero(keep)])
                index_groups.append(source_indices[keep])
                mask_groups.append(np.zeros(int(np.count_nonzero(keep)), dtype=bool))
        positions = np.concatenate(pos_groups, axis=0)
        symbols = [item for group in symbol_groups for item in group]
        source_indices = np.concatenate(index_groups)
        original_mask = np.concatenate(mask_groups)
        pbc = (False, False, False)

    return {"symbols": symbols, "positions": positions, "cell": cell, "origin": origin,
            "pbc": pbc, "source_indices": source_indices, "original_mask": original_mask,
            "atom_count": n_atoms}


def _camera_direction(view: str | Sequence[float], tilt_deg: Sequence[float],
                      cell: Any = None) -> tuple[float, float, float]:
    import numpy as np

    named = {
        "xy": np.asarray((0.0, 0.0, 1.0)),
        "xz": np.asarray((0.0, 1.0, 0.0)),
        "yz": np.asarray((1.0, 0.0, 0.0)),
    }
    if isinstance(view, str):
        key = view.lower()
        if key in named:
            direction = named[key]
        elif key in {"a", "b", "c"}:
            if cell is None:
                raise ValueError(f"view={key!r} requires a simulation cell")
            direction = np.asarray(cell, dtype=float)[{"a": 0, "b": 1, "c": 2}[key]]
        else:
            raise ValueError("view must be xy, xz, yz, a, b, c, or a 3-vector")
    else:
        direction = np.asarray(view, dtype=float)
        if direction.shape != (3,):
            raise ValueError("custom camera direction must contain three numbers")
    if not np.all(np.isfinite(direction)) or np.linalg.norm(direction) < 1e-12:
        raise ValueError("camera direction must be finite and non-zero")
    angles = tuple(tilt_deg)
    if len(angles) != 2 or not all(math.isfinite(float(item)) for item in angles):
        raise ValueError("tilt_deg must contain two finite angles")
    yaw, pitch = (math.radians(float(item)) for item in angles)
    cz, sz, cx, sx = math.cos(yaw), math.sin(yaw), math.cos(pitch), math.sin(pitch)
    rz = np.asarray(((cz, -sz, 0.0), (sz, cz, 0.0), (0.0, 0.0, 1.0)))
    rx = np.asarray(((1.0, 0.0, 0.0), (0.0, cx, -sx), (0.0, sx, cx)))
    direction = rx @ rz @ direction
    direction /= np.linalg.norm(direction)
    return tuple(float(item) for item in direction)


def _rgb(hex_color: str) -> tuple[float, float, float]:
    return tuple(int(hex_color[i:i + 2], 16) / 255.0 for i in (1, 3, 5))


def _muted(hex_color: str) -> str:
    rgb = _rgb(hex_color)
    luminance = 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]
    neutral = 0.65 * luminance + 0.35 * 0.78
    values = [(0.48 * value + 0.52 * neutral) for value in rgb]
    return "#" + "".join(f"{round(max(0.0, min(1.0, v)) * 255):02X}" for v in values)


def _make_data_collection(
    ovito: Mapping[str, Any],
    expanded: Mapping[str, Any],
    palette_colors: Mapping[str, str],
    focus: set[int],
    *,
    atom_radius_scale: float = 0.48,
    context_indices: set[int] | None = None,
    context_transparency: float = 0.55,
    context_radius_scale: float = 0.65,
) -> Any:
    import numpy as np
    from .molecular_render import COVALENT_RADII

    data = ovito["data"].DataCollection()
    cell = expanded["cell"]
    if cell is not None:
        matrix = np.empty((3, 4), dtype=float)
        matrix[:, :3] = np.asarray(cell, dtype=float).T
        matrix[:, 3] = np.asarray(expanded["origin"], dtype=float)
        data.create_cell(matrix, pbc=expanded["pbc"])
    symbols = list(expanded["symbols"])
    positions = np.asarray(expanded["positions"], dtype=float)
    particles = data.create_particles(count=len(symbols))
    particles.create_property("Position", data=positions)
    type_property = particles.create_property("Particle Type")
    type_ids = {
        symbol: int(type_property.add_type_name(symbol, particles).id)
        for symbol in sorted(set(symbols))
    }
    type_property[:] = np.asarray([type_ids[symbol] for symbol in symbols], dtype=int)
    source_indices = np.asarray(expanded["source_indices"], dtype=int)
    context = set(context_indices or ())
    colors, radii, transparencies = [], [], []
    for index, symbol in enumerate(symbols):
        source_index = int(source_indices[index])
        is_context = source_index in context
        color = palette_colors[symbol]
        if is_context or (focus and source_index not in focus):
            color = _muted(color)
        colors.append(_rgb(color))
        # Periodic image atoms retain visible radii so cross-boundary bonds
        # never terminate at invisible endpoints.
        radius_scale = atom_radius_scale * (
            context_radius_scale if is_context else 1.0
        )
        radii.append(max(0.12, radius_scale * COVALENT_RADII[symbol]))
        transparencies.append(context_transparency if is_context else 0.0)
    particles.create_property("Color", data=np.asarray(colors, dtype=float))
    particles.create_property("Radius", data=np.asarray(radii, dtype=float))
    if context_indices is not None:
        particles.create_property(
            "Transparency", data=np.asarray(transparencies, dtype=float)
        )
    return data

def _append_polyhedra(pipeline: Any, ovito: Mapping[str, Any], expanded: Mapping[str, Any],
                      centres: Sequence[Any], palette_colors: Mapping[str, str],
                      transparency: float) -> None:
    """Select requested center atoms and color each mesh region by its center atom."""
    import numpy as np

    requested = [centres] if isinstance(centres, (str, bytes, int)) else list(centres)
    symbols = list(expanded["symbols"])
    source_indices = np.asarray(expanded["source_indices"], dtype=int)
    original = np.asarray(expanded["original_mask"], dtype=bool)
    selected_indices: set[int] = set()
    for value in requested:
        if isinstance(value, str):
            element = _element(value)
            if element not in palette_colors:
                raise ValueError(f"unknown polyhedra center element: {value!r}")
            selected_indices.update(
                index for index, (symbol, keep) in enumerate(zip(symbols, original))
                if symbol == element and keep
            )
        else:
            if isinstance(value, bool) or int(value) != value:
                raise ValueError(
                    "polyhedra_centers must contain element symbols or integer indices"
                )
            atom_index = int(value)
            if atom_index < 0 or atom_index >= int(expanded["atom_count"]):
                raise ValueError(f"polyhedra center index {atom_index} is out of range")
            selected_indices.update(
                index for index, (source_index, keep) in enumerate(zip(source_indices, original))
                if int(source_index) == atom_index and keep
            )
    if requested and not selected_indices:
        raise ValueError("polyhedra_centers did not match any source atoms")

    def set_selection(frame: int, data: Any) -> None:
        selection = np.zeros(data.particles.count, dtype=np.int32)
        selection[list(selected_indices)] = 1
        data.particles_.create_property("Selection", data=selection)

    pipeline.modifiers.append(
        ovito["modifiers"].PythonScriptModifier(function=set_selection)
    )
    modifier = ovito["modifiers"].CoordinationPolyhedraModifier()
    modifier.vis.surface_transparency = float(transparency)
    modifier.vis.highlight_edges = True
    modifier.vis.color_mapping_mode = modifier.vis.ColorMappingMode.Region
    modifier.vis.color_mapping_property = "Color"
    pipeline.modifiers.append(modifier)


def _camera_frame(camera_dir: Sequence[float]) -> tuple[Any, Any]:
    """Return orthonormal screen-right and screen-up vectors."""
    import numpy as np

    direction = np.asarray(camera_dir, dtype=float)
    direction /= np.linalg.norm(direction)
    up = np.asarray((0.0, 0.0, 1.0))
    if abs(float(np.dot(direction, up))) > 0.92:
        up = np.asarray((0.0, 1.0, 0.0))
    up -= np.dot(up, direction) * direction
    up /= np.linalg.norm(up)
    right = np.cross(direction, up)
    right /= np.linalg.norm(right)
    screen_up = np.cross(right, direction)
    screen_up /= np.linalg.norm(screen_up)
    return right, screen_up


def _auto_crop_png(image_path: Path, pad_px: int) -> tuple[int, int]:
    """Crop transparent PNG margins without importing Pillow directly."""
    # This function is called only after OVITO has been imported and rendered.
    # matplotlib.image may use Pillow internally, so keep this import lazy.
    import matplotlib.image as mpimg
    import numpy as np

    image = mpimg.imread(str(image_path))
    if image.ndim != 3 or image.shape[2] < 4:
        return int(image.shape[1]), int(image.shape[0])
    visible = np.asarray(image[:, :, 3]) > 0.0
    rows, columns = np.nonzero(visible)
    if len(rows) == 0:
        return int(image.shape[1]), int(image.shape[0])
    height, width = image.shape[:2]
    left = max(0, int(columns.min()) - pad_px)
    right = min(width, int(columns.max()) + 1 + pad_px)
    top = max(0, int(rows.min()) - pad_px)
    bottom = min(height, int(rows.max()) + 1 + pad_px)
    cropped = image[top:bottom, left:right]
    if cropped.shape[:2] != image.shape[:2]:
        mpimg.imsave(str(image_path), cropped)
    return int(cropped.shape[1]), int(cropped.shape[0])


def _make_tachyon_renderer(
    ovito: Mapping[str, Any],
    *,
    ambient_occlusion: bool,
    ambient_occlusion_brightness: float,
    ambient_occlusion_samples: int,
    direct_light_intensity: float,
    shadows: bool,
    antialiasing_samples: int,
) -> Any:
    """Create a Tachyon renderer while tolerating version-specific properties."""
    values = {
        "ambient_occlusion": bool(ambient_occlusion),
        "ambient_occlusion_brightness": float(ambient_occlusion_brightness),
        "ambient_occlusion_samples": int(ambient_occlusion_samples),
        "direct_light_intensity": float(direct_light_intensity),
        "shadows": bool(shadows),
        "antialiasing": True,
        "antialiasing_samples": int(antialiasing_samples),
    }
    renderer_type = ovito["vis"].TachyonRenderer
    try:
        renderer = renderer_type(**values)
    except TypeError:
        renderer = renderer_type()
    for name, value in values.items():
        try:
            setattr(renderer, name, value)
        except Exception:
            # OVITO versions may not expose every renderer option.
            pass
    return renderer


def _append_context_bond_properties(
    pipeline: Any,
    ovito: Mapping[str, Any],
    source_indices: Any,
    context_indices: set[int],
    *,
    context_transparency: float,
    bond_width: float,
    context_bond_width: float | None,
) -> None:
    """Assign per-bond transparency and optional width to solvent/context bonds."""
    if not context_indices:
        return
    import numpy as np

    expanded_source_indices = np.asarray(source_indices, dtype=int)

    def set_context_bond_properties(frame: int, data: Any) -> None:
        bonds = getattr(data.particles, "bonds", None)
        if bonds is None:
            return
        topology = np.asarray(bonds.topology, dtype=int)
        if topology.size == 0:
            return
        is_context = np.isin(
            expanded_source_indices[topology], list(context_indices)
        ).any(axis=1)
        transparency = np.where(is_context, context_transparency, 0.0)
        mutable_bonds = data.particles_.bonds_
        mutable_bonds.create_property("Transparency", data=transparency)
        if context_bond_width is not None:
            widths = np.full(len(topology), bond_width, dtype=float)
            widths[is_context] = context_bond_width
            mutable_bonds.create_property("Width", data=widths)

    pipeline.modifiers.append(
        ovito["modifiers"].PythonScriptModifier(
            function=set_context_bond_properties
        )
    )


def _estimate_series_ortho_fov(
    sources: Sequence[Any],
    ovito: Mapping[str, Any],
    *,
    view: str | Sequence[float],
    tilt_deg: Sequence[float],
    supercell: Sequence[int],
    pad_pbc_bonds: bool,
    bond_cutoffs: Mapping[tuple[str, str], float] | None,
    bond_scale: float,
    resolution: Sequence[int],
    camera_padding: float,
    atom_radius_scale: float,
    show_cell: bool,
) -> float:
    """Conservatively estimate one vertical orthographic half-height for a series."""
    import itertools
    import numpy as np
    from .molecular_render import COVALENT_RADII

    width, height = (int(item) for item in resolution)
    if width <= 0 or height <= 0:
        raise ValueError("resolution dimensions must be positive")
    aspect = float(width) / float(height)
    required = 0.0
    for source in sources:
        payload = _extract_source(source, ovito)
        cutoffs = _pairwise_cutoffs(
            payload["symbols"], bond_scale=bond_scale,
            bond_cutoffs=bond_cutoffs,
        )
        expanded = _expand_periodic_payload(
            payload, supercell, pad_pbc_bonds=pad_pbc_bonds,
            max_cutoff=max(cutoffs.values(), default=0.0),
        )
        direction = _camera_direction(view, tilt_deg, expanded["cell"])
        right, screen_up = _camera_frame(direction)
        points = np.asarray(expanded["positions"], dtype=float)
        if show_cell and expanded["cell"] is not None:
            cell = np.asarray(expanded["cell"], dtype=float)
            origin = np.asarray(expanded["origin"], dtype=float)
            corners = np.asarray([
                origin + np.asarray(bits, dtype=float) @ cell
                for bits in itertools.product((0, 1), repeat=3)
            ])
            points = np.concatenate((points, corners), axis=0)
        x = points @ right
        y = points @ screen_up
        max_radius = max(
            COVALENT_RADII[symbol] * float(atom_radius_scale)
            for symbol in expanded["symbols"]
        )
        half_width = float(np.ptp(x)) / 2.0 + max_radius
        half_height = float(np.ptp(y)) / 2.0 + max_radius
        required = max(required, half_height, half_width / aspect)
    return max(required, 1e-6) * float(camera_padding)


def render_atomic_structure_3d(
    source: Any,
    output_png: str | os.PathLike[str],
    *,
    view: str | Sequence[float] = "xz",
    projection: str = "ortho",
    tilt_deg: Sequence[float] = (3.0, 4.0),
    ortho_fov: float | None = None,
    palette: str = "academic",
    supercell: Sequence[int] = (1, 1, 1),
    pad_pbc_bonds: bool = True,
    bond_cutoffs: Mapping[tuple[str, str], float] | None = None,
    bond_scale: float = 1.18,
    polyhedra_centers: Sequence[Any] | None = None,
    polyhedra_transparency: float = 0.45,
    focus_indices: Sequence[int] | None = None,
    atom_radius_scale: float = 0.48,
    bond_width: float = 0.14,
    context_indices: Sequence[int] | None = None,
    context_transparency: float = 0.55,
    context_radius_scale: float = 0.65,
    context_bond_width: float | None = None,
    resolution: Sequence[int] = (1800, 1400),
    transparent_bg: bool = True,
    auto_crop: bool = True,
    crop_pad_px: int = 16,
    ambient_occlusion: bool = True,
    ambient_occlusion_brightness: float = 0.88,
    ambient_occlusion_samples: int = 16,
    direct_light_intensity: float = 0.95,
    shadows: bool = True,
    antialiasing_samples: int = 6,
    show_cell: bool = False,
    camera_padding: float = 1.08,
) -> dict[str, Any]:
    """Render a high-resolution atomic structure as a transparent Tachyon PNG."""
    import numpy as np
    from .molecular_render import ACADEMIC_CPK_COLORS, CPK_COLORS, _COLOR_NAMES

    if palette not in {"academic", "cpk"}:
        raise ValueError("palette must be either academic or cpk")
    if projection not in {"ortho", "perspective"}:
        raise ValueError("projection must be either 'ortho' or 'perspective'")
    if ortho_fov is not None:
        if projection != "ortho":
            raise ValueError("ortho_fov can only be used with orthographic projection")
        if not math.isfinite(float(ortho_fov)) or float(ortho_fov) <= 0:
            raise ValueError("ortho_fov must be finite and positive")
    if not math.isfinite(float(polyhedra_transparency)) or not 0 <= float(polyhedra_transparency) <= 1:
        raise ValueError("polyhedra_transparency must be between 0 and 1")
    if not math.isfinite(float(context_transparency)) or not 0 <= float(context_transparency) <= 1:
        raise ValueError("context_transparency must be between 0 and 1")
    for name, value in (
        ("camera_padding", camera_padding),
        ("atom_radius_scale", atom_radius_scale),
        ("context_radius_scale", context_radius_scale),
        ("bond_width", bond_width),
    ):
        if not math.isfinite(float(value)) or float(value) <= 0:
            raise ValueError(f"{name} must be finite and positive")
    if context_bond_width is not None and (
        not math.isfinite(float(context_bond_width)) or float(context_bond_width) <= 0
    ):
        raise ValueError("context_bond_width must be finite and positive")
    if isinstance(crop_pad_px, bool) or int(crop_pad_px) != crop_pad_px or int(crop_pad_px) < 0:
        raise ValueError("crop_pad_px must be a non-negative integer")
    if isinstance(ambient_occlusion_samples, bool) or int(ambient_occlusion_samples) < 1:
        raise ValueError("ambient_occlusion_samples must be a positive integer")
    if isinstance(antialiasing_samples, bool) or int(antialiasing_samples) < 1:
        raise ValueError("antialiasing_samples must be a positive integer")
    for name, value in (
        ("ambient_occlusion_brightness", ambient_occlusion_brightness),
        ("direct_light_intensity", direct_light_intensity),
    ):
        if not math.isfinite(float(value)) or float(value) < 0:
            raise ValueError(f"{name} must be finite and non-negative")
    if isinstance(resolution, (str, bytes)) or len(resolution) != 2:
        raise ValueError("resolution must be a (width, height) pair")
    size = tuple(int(value) for value in resolution)
    if any(value <= 0 for value in size):
        raise ValueError("resolution dimensions must be positive")

    ovito = _load_ovito_modules()
    payload = _extract_source(source, ovito)
    palette_colors = CPK_COLORS if palette == "cpk" else ACADEMIC_CPK_COLORS
    unknown = sorted(set(payload["symbols"]) - set(palette_colors))
    if unknown:
        raise ValueError(f"no {palette} color is defined for: {', '.join(unknown)}")
    cutoffs = _pairwise_cutoffs(
        payload["symbols"], bond_scale=bond_scale, bond_cutoffs=bond_cutoffs
    )
    expanded = _expand_periodic_payload(
        payload, supercell, pad_pbc_bonds=bool(pad_pbc_bonds),
        max_cutoff=max(cutoffs.values(), default=0.0),
    )
    focus: set[int] = set()
    if focus_indices is not None:
        if isinstance(focus_indices, (str, bytes)):
            raise ValueError("focus_indices must be a sequence of integer indices")
        for raw_index in focus_indices:
            if isinstance(raw_index, bool) or int(raw_index) != raw_index:
                raise ValueError("focus_indices must contain integer indices")
            index = int(raw_index)
            if index < 0 or index >= len(payload["symbols"]):
                raise ValueError(f"focus atom index {index} is out of range")
            focus.add(index)
    context: set[int] = set()
    if context_indices is not None:
        if isinstance(context_indices, (str, bytes)):
            raise ValueError("context_indices must be a sequence of integer indices")
        for raw_index in context_indices:
            if isinstance(raw_index, bool) or int(raw_index) != raw_index:
                raise ValueError("context_indices must contain integer indices")
            index = int(raw_index)
            if index < 0 or index >= len(payload["symbols"]):
                raise ValueError(f"context atom index {index} is out of range")
            context.add(index)

    data = _make_data_collection(
        ovito, expanded, palette_colors, focus,
        atom_radius_scale=float(atom_radius_scale),
        context_indices=context if context_indices is not None else None,
        context_transparency=float(context_transparency),
        context_radius_scale=float(context_radius_scale),
    )
    if data.cell is not None:
        try:
            data.cell_.vis.enabled = bool(show_cell)
        except Exception:
            if show_cell:
                raise
    pipeline = ovito["pipeline"].Pipeline(
        source=ovito["pipeline"].StaticSource(data=data)
    )
    bonds = ovito["modifiers"].CreateBondsModifier()
    bonds.mode = bonds.Mode.Pairwise
    for (first, second), cutoff in cutoffs.items():
        bonds.set_pairwise_cutoff(first, second, float(cutoff))
    try:
        bonds.discard_existing_bonds = True
        bonds.vis.width = float(bond_width)
    except Exception:
        pass
    pipeline.modifiers.append(bonds)
    _append_context_bond_properties(
        pipeline, ovito, expanded["source_indices"], context,
        context_transparency=float(context_transparency),
        bond_width=float(bond_width),
        context_bond_width=(
            None if context_bond_width is None else float(context_bond_width)
        ),
    )
    if polyhedra_centers is not None:
        _append_polyhedra(
            pipeline, ovito, expanded, polyhedra_centers, palette_colors,
            float(polyhedra_transparency),
        )

    pipeline.add_to_scene()
    camera_dir = _camera_direction(view, tilt_deg, expanded["cell"])
    viewport_type = (
        ovito["vis"].Viewport.Type.Ortho
        if projection == "ortho"
        else ovito["vis"].Viewport.Type.Perspective
    )
    viewport = ovito["vis"].Viewport(
        type=viewport_type, camera_dir=camera_dir
    )
    try:
        _, camera_up = _camera_frame(camera_dir)
        viewport.camera_up = tuple(float(value) for value in camera_up)
    except Exception:
        pass
    viewport.zoom_all(size=size)
    if projection == "ortho":
        if ortho_fov is None:
            viewport.fov = float(viewport.fov) * float(camera_padding)
        else:
            viewport.fov = float(ortho_fov)
        actual_ortho_fov: float | None = float(viewport.fov)
        angstrom_per_pixel: float | None = (
            2.0 * float(viewport.fov) / float(size[1])
        )
    else:
        viewport.fov = float(viewport.fov) * float(camera_padding)
        actual_ortho_fov = None
        angstrom_per_pixel = None

    renderer = _make_tachyon_renderer(
        ovito,
        ambient_occlusion=bool(ambient_occlusion),
        ambient_occlusion_brightness=float(ambient_occlusion_brightness),
        ambient_occlusion_samples=int(ambient_occlusion_samples),
        direct_light_intensity=float(direct_light_intensity),
        shadows=bool(shadows),
        antialiasing_samples=int(antialiasing_samples),
    )
    image_path = Path(output_png).expanduser()
    image_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        viewport.render_image(
            filename=str(image_path), size=size, renderer=renderer,
            alpha=bool(transparent_bg),
        )
    finally:
        try:
            pipeline.remove_from_scene()
        except Exception:
            pass

    cropped_size = size
    if transparent_bg and auto_crop:
        cropped_size = _auto_crop_png(image_path, int(crop_pad_px))

    elements = sorted(set(payload["symbols"]))
    entity_colors = {element: palette_colors[element] for element in elements}
    label_palette = " (academic)" if palette == "academic" else ""
    atom_color_key = "Atom colors" + label_palette + ": " + ", ".join(
        f"{element} ({_COLOR_NAMES[element]})" for element in elements
    )
    return {
        "image_path": str(image_path),
        "elements": elements,
        "entity_colors": entity_colors,
        "atom_color_key": atom_color_key,
        "camera_dir": camera_dir,
        "backend": "ovito_tachyon",
        "resolution": size,
        "cropped_size": cropped_size,
        "projection": projection,
        "ortho_fov": actual_ortho_fov,
        "angstrom_per_pixel": angstrom_per_pixel,
        "palette": palette,
        "bond_pair_cutoffs": cutoffs,
        "supercell": _normalize_supercell(supercell),
        "pbc_padding": bool(pad_pbc_bonds),
        "pbc_mirror_atom_count": int(len(expanded["symbols"]) - np.count_nonzero(expanded["original_mask"])),
        "polyhedra": bool(polyhedra_centers),
    }


def render_atomic_series_3d(
    sources: Sequence[Any],
    output_pngs: Sequence[str | os.PathLike[str]],
    *,
    shared_scale: bool = True,
    **kwargs: Any,
) -> list[dict[str, Any]]:
    """Render multiple structures with an optional common physical orthographic scale."""
    if isinstance(sources, (str, bytes)) or isinstance(output_pngs, (str, bytes)):
        raise ValueError("sources and output_pngs must be sequences")
    source_items = list(sources)
    output_items = list(output_pngs)
    if len(source_items) != len(output_items):
        raise ValueError("sources and output_pngs must have the same length")
    if not source_items:
        return []
    render_kwargs = dict(kwargs)
    if shared_scale and render_kwargs.get("projection", "ortho") == "ortho":
        explicit_fov = render_kwargs.get("ortho_fov")
        if explicit_fov is None:
            ovito = _load_ovito_modules()
            render_kwargs["ortho_fov"] = _estimate_series_ortho_fov(
                source_items,
                ovito,
                view=render_kwargs.get("view", "xz"),
                tilt_deg=render_kwargs.get("tilt_deg", (3.0, 4.0)),
                supercell=render_kwargs.get("supercell", (1, 1, 1)),
                pad_pbc_bonds=bool(render_kwargs.get("pad_pbc_bonds", True)),
                bond_cutoffs=render_kwargs.get("bond_cutoffs"),
                bond_scale=float(render_kwargs.get("bond_scale", 1.18)),
                resolution=render_kwargs.get("resolution", (1800, 1400)),
                camera_padding=float(render_kwargs.get("camera_padding", 1.08)),
                atom_radius_scale=float(render_kwargs.get("atom_radius_scale", 0.48)),
                show_cell=bool(render_kwargs.get("show_cell", False)),
            )
        else:
            if not math.isfinite(float(explicit_fov)) or float(explicit_fov) <= 0:
                raise ValueError("ortho_fov must be finite and positive")
    return [
        render_atomic_structure_3d(source, output, **render_kwargs)
        for source, output in zip(source_items, output_items)
    ]
