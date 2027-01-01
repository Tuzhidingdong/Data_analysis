"""Optional OVITO/Tachyon rendering for domain-neutral atomic structures."""
from __future__ import annotations

import importlib
import math
import os
import re
import glob
import json
import shutil
import subprocess
import tempfile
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
    """Crop transparent PNG margins without a top-level Pillow dependency."""
    # Keep image decoding lazy so importing this module never imports Pillow before
    # an optional OVITO runtime has been probed.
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
    ovito: Mapping[str, Any] | None,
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
        payload = _extract_source(source, ovito) if ovito is not None else _extract_source_blender(source, None)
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
    backend: str = "ovito",
    blender_executable: str | None = None,
    blender_engine: str = "cycles",
    blender_samples: int = 32,
    representation: str = "ball_and_stick",
    bicolor_bonds: bool = True,
    depth_slice_fraction: float | None = None,
    depth_slice_preserve_components: bool = False,
    element_radius_scales: Mapping[str, float] | None = None,
    species_transparency: Mapping[int, float] | None = None,
    color_management: str = "AgX",
    look: str | None = None,
    exposure: float = 0.0,
    world_strength: float = 0.5,
    max_bounces: int = 6,
    transparent_max_bounces: int = 16,
    sphere_segments: Sequence[int] = (32, 20),
    cylinder_vertices: int = 12,
    sun_light_strengths: Sequence[float] = (2.0, 0.7, 1.1),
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
    """Render a high-resolution transparent atomic PNG with OVITO or Blender."""
    import numpy as np
    from .molecular_render import ACADEMIC_CPK_COLORS, CPK_COLORS, _COLOR_NAMES

    if palette not in {"academic", "cpk"}:
        raise ValueError("palette must be either academic or cpk")
    if representation not in {"ball_and_stick", "space_filling", "polyhedra"}:
        raise ValueError("representation must be 'ball_and_stick', 'space_filling', or 'polyhedra'")
    if not isinstance(bicolor_bonds, bool):
        raise ValueError("bicolor_bonds must be a boolean")
    if depth_slice_fraction is not None and (
        not math.isfinite(float(depth_slice_fraction))
        or not 0.0 < float(depth_slice_fraction) <= 1.0
    ):
        raise ValueError("depth_slice_fraction must be in (0, 1]")
    if not isinstance(depth_slice_preserve_components, bool):
        raise ValueError("depth_slice_preserve_components must be a boolean")
    if element_radius_scales is not None:
        if not isinstance(element_radius_scales, Mapping):
            raise ValueError("element_radius_scales must be a mapping")
        for element, factor in element_radius_scales.items():
            if not isinstance(element, str) or not element.strip():
                raise ValueError("element_radius_scales keys must be non-empty element names")
            if not math.isfinite(float(factor)) or float(factor) <= 0:
                raise ValueError("element radius scales must be finite and positive")
    if species_transparency is not None:
        if not isinstance(species_transparency, Mapping):
            raise ValueError("species_transparency must be a mapping")
        for index, transparency in species_transparency.items():
            if isinstance(index, bool) or int(index) != index or int(index) < 0:
                raise ValueError("species_transparency keys must be non-negative integer indices")
            if not math.isfinite(float(transparency)) or not 0.0 <= float(transparency) <= 1.0:
                raise ValueError("species transparency values must be between 0 and 1")
    if not isinstance(color_management, str) or not color_management.strip():
        raise ValueError("color_management must be a non-empty view-transform name")
    if look is not None and (not isinstance(look, str) or not look.strip()):
        raise ValueError("look must be a non-empty string or None")
    if not math.isfinite(float(exposure)):
        raise ValueError("exposure must be finite")
    if not math.isfinite(float(world_strength)) or float(world_strength) < 0:
        raise ValueError("world_strength must be finite and non-negative")
    if isinstance(max_bounces, bool) or int(max_bounces) != max_bounces or int(max_bounces) < 0:
        raise ValueError("max_bounces must be a non-negative integer")
    if isinstance(transparent_max_bounces, bool) or int(transparent_max_bounces) != transparent_max_bounces or int(transparent_max_bounces) < 1:
        raise ValueError("transparent_max_bounces must be a positive integer")
    if isinstance(blender_samples, bool) or int(blender_samples) != blender_samples or int(blender_samples) < 1:
        raise ValueError("blender_samples must be a positive integer")
    if isinstance(sphere_segments, (str, bytes)) or len(sphere_segments) != 2:
        raise ValueError("sphere_segments must be a (segments, rings) pair")
    if any(isinstance(value, bool) or int(value) != value for value in sphere_segments):
        raise ValueError("sphere_segments values must be integers")
    if int(sphere_segments[0]) < 3 or int(sphere_segments[1]) < 2:
        raise ValueError("sphere_segments must be at least (3, 2)")
    if isinstance(cylinder_vertices, bool) or int(cylinder_vertices) != cylinder_vertices or int(cylinder_vertices) < 3:
        raise ValueError("cylinder_vertices must be an integer of at least 3")
    if isinstance(sun_light_strengths, (str, bytes)) or len(sun_light_strengths) != 3:
        raise ValueError("sun_light_strengths must contain three non-negative values")
    if any(not math.isfinite(float(value)) or float(value) < 0 for value in sun_light_strengths):
        raise ValueError("sun_light_strengths must contain three non-negative values")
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
    if backend not in {"ovito", "blender", "auto"}:
        raise ValueError("backend must be 'ovito', 'blender', or 'auto'")
    selected_backend = backend
    if selected_backend == "auto":
        selected_backend = "blender" if is_blender_available(blender_executable) else "ovito"
    if selected_backend == "blender":
        executable = find_blender_executable(blender_executable)
        if executable is None:
            raise FileNotFoundError(
                "Blender backend requested but no Blender executable was found. "
                "Install Blender or set BLENDER_EXECUTABLE / blender_executable."
            )
        if blender_engine not in {"cycles", "eevee"}:
            raise ValueError("blender_engine must be either 'cycles' or 'eevee'")
        if isinstance(blender_samples, bool) or int(blender_samples) != blender_samples or int(blender_samples) < 1:
            raise ValueError("blender_samples must be a positive integer")
        ovito_for_blender = _load_ovito_modules() if is_ovito_available() else None
        return _render_atomic_structure_blender(
            source, output_png, ovito=ovito_for_blender,
            blender_executable=executable, blender_engine=blender_engine,
            blender_samples=int(blender_samples),
            options={
                "view": view, "projection": projection, "tilt_deg": tilt_deg,
                "ortho_fov": ortho_fov, "palette": palette, "supercell": supercell,
                "pad_pbc_bonds": pad_pbc_bonds, "bond_cutoffs": bond_cutoffs,
                "bond_scale": bond_scale, "polyhedra_centers": polyhedra_centers,
                "polyhedra_transparency": polyhedra_transparency,
                "focus_indices": focus_indices, "atom_radius_scale": atom_radius_scale,
                "bond_width": bond_width, "context_indices": context_indices,
                "context_transparency": context_transparency,
                "context_radius_scale": context_radius_scale,
                "context_bond_width": context_bond_width, "resolution": size,
                "transparent_bg": transparent_bg, "auto_crop": auto_crop,
                "crop_pad_px": crop_pad_px, "show_cell": show_cell,
                "camera_padding": camera_padding,
                "representation": representation, "bicolor_bonds": bicolor_bonds,
                "depth_slice_fraction": depth_slice_fraction,
                "depth_slice_preserve_components": depth_slice_preserve_components,
                "element_radius_scales": dict(element_radius_scales or {}),
                "species_transparency": dict(species_transparency or {}),
                "color_management": color_management, "look": look,
                "exposure": float(exposure), "world_strength": float(world_strength),
                "max_bounces": int(max_bounces),
                "transparent_max_bounces": int(transparent_max_bounces),
                "sphere_segments": tuple(int(value) for value in sphere_segments),
                "cylinder_vertices": int(cylinder_vertices),
                "sun_light_strengths": tuple(float(value) for value in sun_light_strengths),
            },
        )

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
    backend: str = "ovito",
    blender_executable: str | None = None,
    blender_engine: str = "cycles",
    blender_samples: int = 32,
    representation: str = "ball_and_stick",
    bicolor_bonds: bool = True,
    depth_slice_fraction: float | None = None,
    depth_slice_preserve_components: bool = False,
    element_radius_scales: Mapping[str, float] | None = None,
    species_transparency: Mapping[int, float] | None = None,
    color_management: str = "AgX",
    look: str | None = None,
    exposure: float = 0.0,
    world_strength: float = 0.5,
    max_bounces: int = 6,
    transparent_max_bounces: int = 16,
    sphere_segments: Sequence[int] = (32, 20),
    cylinder_vertices: int = 12,
    sun_light_strengths: Sequence[float] = (2.0, 0.7, 1.1),
    **kwargs: Any,
) -> list[dict[str, Any]]:
    """Render structures with an optional common physical orthographic scale."""
    if isinstance(sources, (str, bytes)) or isinstance(output_pngs, (str, bytes)):
        raise ValueError("sources and output_pngs must be sequences")
    if backend not in {"ovito", "blender", "auto"}:
        raise ValueError("backend must be 'ovito', 'blender', or 'auto'")
    source_items, output_items = list(sources), list(output_pngs)
    if len(source_items) != len(output_items):
        raise ValueError("sources and output_pngs must have the same length")
    if not source_items:
        return []
    selected = backend
    if selected == "auto":
        selected = "blender" if is_blender_available(blender_executable) else "ovito"
    if selected == "blender" and not is_blender_available(blender_executable):
        raise FileNotFoundError("Blender backend requested but no Blender executable was found")
    render_kwargs = dict(kwargs)
    render_kwargs.update({
        "backend": backend, "blender_executable": blender_executable,
        "blender_engine": blender_engine, "blender_samples": blender_samples,
        "representation": representation, "bicolor_bonds": bicolor_bonds,
        "depth_slice_fraction": depth_slice_fraction,
        "depth_slice_preserve_components": depth_slice_preserve_components,
        "element_radius_scales": element_radius_scales,
        "species_transparency": species_transparency,
        "color_management": color_management, "look": look,
        "exposure": exposure, "world_strength": world_strength,
        "max_bounces": max_bounces,
        "transparent_max_bounces": transparent_max_bounces,
        "sphere_segments": sphere_segments, "cylinder_vertices": cylinder_vertices,
        "sun_light_strengths": sun_light_strengths,
    })
    if shared_scale and render_kwargs.get("projection", "ortho") == "ortho":
        explicit_fov = render_kwargs.get("ortho_fov")
        if explicit_fov is None:
            ovito = (
                _load_ovito_modules() if selected == "ovito"
                else (_load_ovito_modules() if is_ovito_available() else None)
            )
            render_kwargs["ortho_fov"] = _estimate_series_ortho_fov(
                source_items, ovito,
                view=render_kwargs.get("view", "xz"),
                tilt_deg=render_kwargs.get("tilt_deg", (3.0, 4.0)),
                supercell=render_kwargs.get("supercell", (1, 1, 1)),
                pad_pbc_bonds=bool(render_kwargs.get("pad_pbc_bonds", True)),
                bond_cutoffs=render_kwargs.get("bond_cutoffs"),
                bond_scale=float(render_kwargs.get("bond_scale", 1.18)),
                resolution=render_kwargs.get("resolution", (1800, 1400)),
                camera_padding=float(render_kwargs.get("camera_padding", 1.08)),
                atom_radius_scale=(
                    (1.0 if representation == "space_filling"
                     else float(render_kwargs.get("atom_radius_scale", 0.48)))
                    * max(
                        [1.0] + [
                            float(value)
                            for value in (element_radius_scales or {}).values()
                        ]
                    )
                ),
                show_cell=bool(render_kwargs.get("show_cell", False)),
            )
        elif not math.isfinite(float(explicit_fov)) or float(explicit_fov) <= 0:
            raise ValueError("ortho_fov must be finite and positive")
    return [
        render_atomic_structure_3d(source, output, **render_kwargs)
        for source, output in zip(source_items, output_items)
    ]


def find_blender_executable(executable: str | None = None) -> str | None:
    """Resolve Blender from an explicit value, environment, PATH, or common Windows paths."""
    candidates = [executable] if executable else []
    candidates.extend([os.environ.get("BLENDER_EXECUTABLE"), "blender"])
    for candidate in candidates:
        if not candidate:
            continue
        candidate = os.path.expandvars(os.path.expanduser(str(candidate).strip().strip('"')))
        if os.path.isfile(candidate):
            return str(Path(candidate).resolve())
        resolved = shutil.which(candidate)
        if resolved:
            return str(Path(resolved).resolve())
    for pattern in (
        r"C:\Program Files\Blender Foundation\Blender*\blender.exe",
        r"D:\Blender*\blender.exe",
    ):
        for match in sorted(glob.glob(pattern), reverse=True):
            if os.path.isfile(match):
                return str(Path(match).resolve())
    return None


def is_blender_available(executable: str | None = None) -> bool:
    """Return whether a Blender executable can be resolved."""
    return find_blender_executable(executable) is not None


def _read_simple_xyz(path: Path) -> dict[str, Any]:
    import numpy as np
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    try:
        count = int(lines[0].strip())
    except (ValueError, IndexError) as exc:
        raise ValueError(f"invalid XYZ atom count in {path}") from exc
    if count < 1 or len(lines) < count + 2:
        raise ValueError(f"XYZ atom count does not match file contents: {path}")
    symbols, positions = [], []
    for line in lines[2:2 + count]:
        fields = line.split()
        if len(fields) < 4:
            raise ValueError(f"invalid XYZ coordinate row in {path}: {line!r}")
        symbols.append(_element(fields[0]))
        positions.append([float(value) for value in fields[1:4]])
    coordinates = np.asarray(positions, dtype=float)
    if not np.all(np.isfinite(coordinates)):
        raise ValueError("XYZ coordinates must be finite")
    return {
        "symbols": symbols, "positions": coordinates, "cell": None,
        "origin": np.zeros(3), "pbc": (False, False, False),
    }


def _read_simple_poscar(path: Path) -> dict[str, Any]:
    import numpy as np
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    if len(lines) < 8:
        raise ValueError(f"invalid POSCAR/CONTCAR structure: {path}")
    try:
        scale = float(lines[1].split()[0])
        cell = np.asarray([
            [float(value) for value in lines[index].split()[:3]]
            for index in (2, 3, 4)
        ], dtype=float)
    except (ValueError, IndexError) as exc:
        raise ValueError(f"invalid POSCAR lattice in {path}") from exc
    determinant = abs(float(np.linalg.det(cell)))
    if determinant < 1e-12 or scale == 0:
        raise ValueError(f"POSCAR cell and scale must be non-singular: {path}")
    factor = (abs(scale) / determinant) ** (1 / 3) if scale < 0 else scale
    cell *= factor
    elements = lines[5].split()
    if not elements or all(item.lstrip("+-").isdigit() for item in elements):
        raise ValueError("VASP4 POSCAR needs ASE or OVITO to resolve element names")
    try:
        counts = [int(value) for value in lines[6].split()]
    except ValueError as exc:
        raise ValueError(f"invalid POSCAR element counts in {path}") from exc
    if len(elements) != len(counts) or any(value < 0 for value in counts):
        raise ValueError(f"POSCAR element names/counts do not match in {path}")
    symbols = [_element(el) for el, number in zip(elements, counts) for _ in range(number)]
    cursor = 7
    if lines[cursor].strip().lower().startswith("s"):
        cursor += 1
    mode = lines[cursor].strip().lower()
    cursor += 1
    rows = []
    for line in lines[cursor:cursor + len(symbols)]:
        fields = line.split()
        if len(fields) < 3:
            raise ValueError(f"invalid POSCAR coordinate row in {path}")
        rows.append([float(value) for value in fields[:3]])
    if len(rows) != len(symbols):
        raise ValueError(f"POSCAR coordinate count does not match in {path}")
    coordinates = np.asarray(rows, dtype=float)
    positions = coordinates @ cell if mode.startswith("d") else coordinates * factor
    if not mode.startswith(("d", "c", "k")):
        raise ValueError(f"unsupported POSCAR coordinate mode {mode!r}")
    return {
        "symbols": symbols, "positions": positions, "cell": cell,
        "origin": np.zeros(3), "pbc": (True, True, True),
    }


def _extract_source_blender(source: Any, ovito: Mapping[str, Any] | None) -> dict[str, Any]:
    """Read path inputs without requiring OVITO; ASE and XYZ/POSCAR fallbacks are optional."""
    if isinstance(source, (str, os.PathLike)):
        path = Path(source).expanduser()
        if not path.is_file():
            raise FileNotFoundError(f"Atomic structure file does not exist: {path}")
        if ovito is not None:
            return _extract_source(path, ovito)
        try:
            ase_io = importlib.import_module("ase.io")
        except Exception:
            ase_io = None
        if ase_io is not None:
            try:
                return _extract_source(ase_io.read(str(path)), {})
            except Exception:
                pass
        if path.suffix.lower() == ".xyz":
            return _read_simple_xyz(path)
        if path.suffix.lower() in {".vasp", ".poscar", ".contcar"} or path.name.lower() in {"poscar", "contcar"}:
            return _read_simple_poscar(path)
        raise ImportError(
            f"Reading {path.suffix or path.name} without OVITO requires ASE; "
            "the built-in fallback supports XYZ and POSCAR."
        )
    return _extract_source(source, {})


def _validate_source_indices(values: Sequence[int] | None, atom_count: int, name: str) -> set[int]:
    if values is None:
        return set()
    if isinstance(values, (str, bytes)):
        raise ValueError(f"{name} must be a sequence of integer indices")
    result: set[int] = set()
    for raw in values:
        if isinstance(raw, bool) or int(raw) != raw:
            raise ValueError(f"{name} must contain integer indices")
        index = int(raw)
        if index < 0 or index >= atom_count:
            raise ValueError(f"{name} atom index {index} is out of range")
        result.add(index)
    return result


def _blender_polyhedra(expanded, bonds, centers, palette_colors, transparency):
    import numpy as np
    if centers is None:
        return [], []
    requested = [centers] if isinstance(centers, (str, bytes, int)) else list(centers)
    symbols = list(expanded["symbols"])
    source_indices = np.asarray(expanded["source_indices"], dtype=int)
    original = np.asarray(expanded["original_mask"], dtype=bool)
    chosen: set[int] = set()
    for value in requested:
        if isinstance(value, str):
            element = _element(value)
            if element not in palette_colors:
                raise ValueError(f"unknown polyhedra center element: {value!r}")
            chosen.update(i for i, (symbol, keep) in enumerate(zip(symbols, original)) if symbol == element and keep)
        else:
            if isinstance(value, bool) or int(value) != value:
                raise ValueError("polyhedra_centers must contain symbols or integer indices")
            source_index = int(value)
            if source_index < 0 or source_index >= int(expanded["atom_count"]):
                raise ValueError(f"polyhedra center index {source_index} is out of range")
            chosen.update(i for i, (idx, keep) in enumerate(zip(source_indices, original)) if int(idx) == source_index and keep)
    if requested and not chosen:
        raise ValueError("polyhedra_centers did not match any source atoms")
    positions = np.asarray(expanded["positions"], dtype=float)
    adjacency = {i: set() for i in range(len(symbols))}
    for bond in bonds:
        i, j = bond["atoms"]
        adjacency[i].add(j)
        adjacency[j].add(i)
    meshes, warnings = [], []
    for center in sorted(chosen):
        neighbours = sorted(adjacency[center])
        if len(neighbours) < 4:
            warnings.append(f"polyhedra center {center} has fewer than four bonded neighbours")
            continue
        vertices = positions[neighbours]
        if len(neighbours) == 4:
            if np.linalg.matrix_rank(vertices[1:] - vertices[0]) < 3:
                warnings.append(f"polyhedra center {center} is coplanar")
                continue
            faces = [[0, 2, 1], [0, 1, 3], [1, 2, 3], [2, 0, 3]]
        else:
            try:
                from scipy.spatial import ConvexHull
                faces = [[int(v) for v in face] for face in ConvexHull(vertices).simplices]
            except Exception as exc:
                warnings.append(f"scipy ConvexHull unavailable for center {center}: {type(exc).__name__}")
                continue
        meshes.append({
            "vertices": vertices.tolist(), "faces": faces,
            "color": list(_rgb(palette_colors[symbols[center]])),
            "transparency": float(transparency), "edge_color": [0.16, 0.18, 0.20],
        })
    return meshes, warnings


def _render_atomic_structure_blender(
    source, output_png, *, ovito, blender_executable, blender_engine,
    blender_samples, options,
):
    import numpy as np
    from .molecular_render import ACADEMIC_CPK_COLORS, CPK_COLORS, _COLOR_NAMES, COVALENT_RADII
    palette = options["palette"]
    colors = CPK_COLORS if palette == "cpk" else ACADEMIC_CPK_COLORS
    payload = _extract_source_blender(source, ovito)
    unknown = sorted(set(payload["symbols"]) - set(colors))
    if unknown:
        raise ValueError(f"no {palette} color is defined for: {', '.join(unknown)}")
    cutoffs = _pairwise_cutoffs(payload["symbols"], bond_scale=options["bond_scale"], bond_cutoffs=options.get("bond_cutoffs"))
    expanded = _expand_periodic_payload(payload, options["supercell"], pad_pbc_bonds=bool(options["pad_pbc_bonds"]), max_cutoff=max(cutoffs.values(), default=0.0))
    invalid_species = sorted(
        int(index) for index in options.get("species_transparency", {})
        if int(index) >= len(payload["symbols"])
    )
    if invalid_species:
        raise ValueError(f"species_transparency index is out of range: {invalid_species[0]}")
    unknown_radius_keys = sorted(set(options.get("element_radius_scales", {})) - set(payload["symbols"]))
    if unknown_radius_keys:
        raise ValueError(f"element_radius_scales contains absent elements: {', '.join(unknown_radius_keys)}")
    focus = _validate_source_indices(options.get("focus_indices"), len(payload["symbols"]), "focus_indices")
    context = _validate_source_indices(options.get("context_indices"), len(payload["symbols"]), "context_indices")
    positions = np.asarray(expanded["positions"], dtype=float)
    symbols = list(expanded["symbols"])
    source_indices = np.asarray(expanded["source_indices"], dtype=int)
    atoms, is_context = [], []
    for i, symbol in enumerate(symbols):
        source_index = int(source_indices[i])
        ctx = source_index in context
        is_context.append(ctx)
        color = colors[symbol]
        if ctx or (focus and source_index not in focus):
            color = _muted(color)
        base_radius_scale = (
            1.0 if options["representation"] == "space_filling"
            else float(options["atom_radius_scale"])
        )
        radius_scale = (
            base_radius_scale
            * float(options.get("element_radius_scales", {}).get(symbol, 1.0))
            * (float(options["context_radius_scale"]) if ctx else 1.0)
        )
        transparency = options.get("species_transparency", {}).get(
            source_index, float(options["context_transparency"]) if ctx else 0.0
        )
        atoms.append({
            "position": positions[i].tolist(),
            "radius": max(0.12, radius_scale * float(COVALENT_RADII[symbol])),
            "color": list(_rgb(color)),
            "transparency": float(transparency),
            "element": symbol, "source_index": source_index, "is_context": ctx,
        })
    bonds = []
    for i in (range(len(symbols) - 1) if options["representation"] != "space_filling" else ()):
        distances = np.linalg.norm(positions[i + 1:] - positions[i], axis=1)
        for offset in np.flatnonzero((distances > 1e-10)):
            j = i + 1 + int(offset)
            pair = tuple(sorted((symbols[i], symbols[j])))
            cutoff = cutoffs.get(pair)
            if cutoff is None or float(distances[offset]) > float(cutoff):
                continue
            ctx = is_context[i] or is_context[j]
            width = options.get("context_bond_width") if ctx and options.get("context_bond_width") is not None else options["bond_width"]
            bonds.append({
                "atoms": [i, j], "radius": float(width) * 0.5,
                "transparency": float(options["context_transparency"]) if ctx else 0.0,
                "colors": [list(atoms[i]["color"]), list(atoms[j]["color"])]
                if options.get("bicolor_bonds", True) else None,
            })
    camera_dir = _camera_direction(options["view"], options["tilt_deg"], expanded["cell"])
    if options.get("depth_slice_fraction") is not None:
        depth = positions @ np.asarray(camera_dir, dtype=float)
        cutoff_depth = float(np.quantile(depth, 1.0 - float(options["depth_slice_fraction"])))
        keep_mask = depth >= cutoff_depth - 1e-12
        if options.get("depth_slice_preserve_components"):
            adjacency = {index: set() for index in range(len(atoms))}
            for bond in bonds:
                first, second = bond["atoms"]
                adjacency[first].add(second)
                adjacency[second].add(first)
            visited = set()
            for start in range(len(atoms)):
                if start in visited:
                    continue
                component, pending = [], [start]
                visited.add(start)
                while pending:
                    current = pending.pop()
                    component.append(current)
                    for neighbour in adjacency[current] - visited:
                        visited.add(neighbour)
                        pending.append(neighbour)
                if any(keep_mask[index] for index in component):
                    keep_mask[component] = True
        kept = [int(index) for index in np.flatnonzero(keep_mask)]
        remap = {old: new for new, old in enumerate(kept)}
        atoms = [atoms[index] for index in kept]
        positions = positions[kept]
        symbols = [symbols[index] for index in kept]
        source_indices = source_indices[kept]
        is_context = [is_context[index] for index in kept]
        bonds = [
            {**bond, "atoms": [remap[bond["atoms"][0]], remap[bond["atoms"][1]]]}
            for bond in bonds
            if bond["atoms"][0] in remap and bond["atoms"][1] in remap
        ]
        expanded["symbols"] = symbols
        expanded["positions"] = positions
        expanded["source_indices"] = source_indices
        expanded["original_mask"] = np.asarray(expanded["original_mask"], dtype=bool)[kept]
    right, camera_up = _camera_frame(camera_dir)
    centers = options.get("polyhedra_centers")
    if options["representation"] == "polyhedra" and centers is None:
        centers = list(range(len(payload["symbols"])))
    if options["representation"] != "space_filling":
        polyhedra, poly_warnings = _blender_polyhedra(
            expanded, bonds, centers, colors,
            float(options["polyhedra_transparency"]),
        )
    else:
        polyhedra, poly_warnings = [], []
    points = positions
    if options.get("show_cell") and expanded["cell"] is not None:
        import itertools
        cell, origin = np.asarray(expanded["cell"]), np.asarray(expanded["origin"])
        corners = np.asarray([origin + np.asarray(bits, dtype=float) @ cell for bits in itertools.product((0, 1), repeat=3)])
        points = np.concatenate((points, corners), axis=0)
    horizontal, vertical, depth = points @ right, points @ camera_up, points @ np.asarray(camera_dir)
    center = right * ((horizontal.min() + horizontal.max()) / 2.0) + camera_up * ((vertical.min() + vertical.max()) / 2.0) + np.asarray(camera_dir) * ((depth.min() + depth.max()) / 2.0)
    width_px, height_px = (int(v) for v in options["resolution"])
    if width_px <= 0 or height_px <= 0:
        raise ValueError("resolution dimensions must be positive")
    ortho_fov = options.get("ortho_fov")
    if options["projection"] == "ortho":
        if ortho_fov is None:
            aspect = width_px / height_px
            max_radius = max((float(atom["radius"]) for atom in atoms), default=0.12)
            ortho_fov = max(float(np.ptp(vertical)) / 2 + max_radius, (float(np.ptp(horizontal)) / 2 + max_radius) / aspect) * float(options["camera_padding"])
        if not math.isfinite(float(ortho_fov)) or float(ortho_fov) <= 0:
            raise ValueError("ortho_fov must be finite and positive")
        angstrom_per_pixel = 2 * float(ortho_fov) / height_px
    else:
        ortho_fov, angstrom_per_pixel = None, None
    image_path = Path(output_png).expanduser()
    image_path.parent.mkdir(parents=True, exist_ok=True)
    worker = Path(__file__).with_name("_blender_atomic_worker.py")
    if not worker.is_file():
        raise FileNotFoundError(f"Blender worker script is missing: {worker}")
    scene = {
        "atoms": atoms, "bonds": bonds, "polyhedra": polyhedra,
        "camera": {
            "target": np.asarray(center).tolist(), "camera_dir": list(camera_dir),
            "camera_up": list(camera_up), "projection": options["projection"],
            "ortho_scale": 2 * float(ortho_fov) if ortho_fov is not None else None,
        },
        "resolution": [width_px, height_px],
        "transparent_bg": bool(options["transparent_bg"]),
        "engine": blender_engine, "samples": int(blender_samples),
        "representation": options["representation"],
        "bicolor_bonds": bool(options["bicolor_bonds"]),
        "sphere_segments": list(options["sphere_segments"]),
        "cylinder_vertices": int(options["cylinder_vertices"]),
        "view_transform": options["color_management"],
        "look": options.get("look"), "exposure": float(options["exposure"]),
        "world_strength": float(options["world_strength"]),
        "sun_light_strengths": list(options["sun_light_strengths"]),
        "max_bounces": int(options["max_bounces"]),
        "transparent_max_bounces": int(options["transparent_max_bounces"]),
        "denoising": True,
        "show_cell": bool(options.get("show_cell")),
        "cell": None if expanded["cell"] is None else np.asarray(expanded["cell"]).tolist(),
        "origin": np.asarray(expanded["origin"]).tolist(),
    }
    with tempfile.TemporaryDirectory(prefix="data-analysis-blender-") as temp_dir:
        payload_path = Path(temp_dir) / "atomic_scene.json"
        payload_path.write_text(json.dumps(scene, separators=(",", ":")), encoding="utf-8")
        subprocess.run(
            [blender_executable, "--background", "--factory-startup", "--python", str(worker), "--", str(payload_path), str(image_path)],
            check=True,
        )
    if not image_path.is_file():
        raise FileNotFoundError(f"Blender completed without producing PNG: {image_path}")
    cropped = (width_px, height_px)
    if options["transparent_bg"] and options["auto_crop"]:
        cropped = _auto_crop_png(image_path, int(options["crop_pad_px"]))
    elements = sorted(set(payload["symbols"]))
    entity_colors = {element: colors[element] for element in elements}
    palette_tag = " (academic)" if palette == "academic" else ""
    atom_color_key = "Atom colors" + palette_tag + ": " + ", ".join(f"{el} ({_COLOR_NAMES[el]})" for el in elements)
    return {
        "image_path": str(image_path), "elements": elements, "entity_colors": entity_colors,
        "atom_color_key": atom_color_key, "camera_dir": camera_dir,
        "backend": f"blender_{blender_engine}", "resolution": (width_px, height_px),
        "cropped_size": cropped, "projection": options["projection"],
        "ortho_fov": float(ortho_fov) if ortho_fov is not None else None,
        "angstrom_per_pixel": angstrom_per_pixel, "palette": palette,
        "bond_pair_cutoffs": cutoffs, "supercell": _normalize_supercell(options["supercell"]),
        "pbc_padding": bool(options["pad_pbc_bonds"]),
        "pbc_mirror_atom_count": int(len(expanded["symbols"]) - np.count_nonzero(expanded["original_mask"])),
        "polyhedra": options["representation"] == "polyhedra" or bool(options.get("polyhedra_centers")), "polyhedra_warning": poly_warnings,
        "atom_count": len(atoms), "bond_count": len(bonds),
        "representation": options["representation"],
        "depth_slice_fraction": options.get("depth_slice_fraction"),
        "color_management": options["color_management"],
    }


def _auto_scale_bar_length(physical_width: float) -> float:
    candidates = (1.0, 2.0, 5.0, 10.0, 20.0, 50.0, 100.0)
    ratios = [(value / physical_width, value) for value in candidates]
    acceptable = [item for item in ratios if 0.15 <= item[0] <= 0.28]
    return min(acceptable or ratios, key=lambda item: abs(item[0] - 0.215))[1]


def compose_atomic_series_figure(
    render_results: Sequence[Mapping[str, Any]],
    *,
    titles: Sequence[str] | None = None,
    width_cm: float | None = None,
    max_width_cm: float = 17.6,
    gap_mm: float = 4.0,
    align: str = "bottom",
    scale_bar_angstrom: str | float = "auto",
    show_legend: bool = True,
    legend_location: str = "bottom",
    panel_labels: Sequence[str] | None = None,
    profile: Mapping[str, Any] | None = None,
    transparent_background: bool = False,
) -> tuple[Any, list[Any], dict[str, Any]]:
    """Compose cropped atomic images with a shared exact mm-per-angstrom scale."""
    if not render_results:
        raise ValueError("render_results must contain at least one image")
    if align not in {"bottom", "center"}:
        raise ValueError("align must be 'bottom' or 'center'")
    if legend_location not in {"bottom", "top"}:
        raise ValueError("legend_location must be 'bottom' or 'top'")
    if gap_mm < 0 or not math.isfinite(float(gap_mm)):
        raise ValueError("gap_mm must be finite and non-negative")
    if max_width_cm <= 0 or not math.isfinite(float(max_width_cm)):
        raise ValueError("max_width_cm must be finite and positive")
    if width_cm is not None and (width_cm <= 0 or not math.isfinite(float(width_cm))):
        raise ValueError("width_cm must be finite and positive")
    if isinstance(scale_bar_angstrom, str) and scale_bar_angstrom != "auto":
        raise ValueError("scale_bar_angstrom must be 'auto' or a positive number")
    if not isinstance(scale_bar_angstrom, str) and (scale_bar_angstrom <= 0 or not math.isfinite(float(scale_bar_angstrom))):
        raise ValueError("scale_bar_angstrom must be 'auto' or a positive number")
    n = len(render_results)
    if titles is not None and len(titles) != n:
        raise ValueError("titles must match the number of render_results")
    if panel_labels is not None and len(panel_labels) != n:
        raise ValueError("panel_labels must match the number of render_results")
    import matplotlib.pyplot as plt
    import matplotlib.image as mpimg
    from matplotlib.lines import Line2D
    panels, all_elements, entity_colors = [], set(), {}
    for result in render_results:
        image_path = Path(str(result.get("image_path", ""))).expanduser()
        if not image_path.is_file():
            raise FileNotFoundError(f"rendered PNG does not exist: {image_path}")
        image = mpimg.imread(str(image_path))
        height_px, width_px = image.shape[:2]
        scale = float(result.get("angstrom_per_pixel"))
        if width_px < 1 or height_px < 1 or not math.isfinite(scale) or scale <= 0:
            raise ValueError("each render_result requires a non-empty PNG and positive angstrom_per_pixel")
        panels.append({
            "image": image, "width_px": width_px, "height_px": height_px,
            "physical_width_angstrom": width_px * scale,
            "physical_height_angstrom": height_px * scale,
        })
        all_elements.update(str(el) for el in result.get("elements", ()))
        entity_colors.update({str(k): str(v) for k, v in dict(result.get("entity_colors", {})).items()})
    margin = 4.0
    physical_total = sum(panel["physical_width_angstrom"] for panel in panels)
    available = (float(width_cm) if width_cm is not None else float(max_width_cm)) * 10 - 2 * margin - gap_mm * (n - 1)
    if available <= 0:
        raise ValueError("canvas width is too small for requested margins and gaps")
    mm_per_angstrom = min(2.8, available / physical_total)
    widths = [panel["physical_width_angstrom"] * mm_per_angstrom for panel in panels]
    heights = [panel["physical_height_angstrom"] * mm_per_angstrom for panel in panels]
    content_width = sum(widths) + gap_mm * (n - 1)
    canvas_width = float(width_cm) * 10 if width_cm is not None else content_width + 2 * margin
    max_height = max(heights)
    bottom_band, title_band = 12.0, (5.5 if titles is not None else 1.5)
    top_legend_band = 6.0 if show_legend and legend_location == "top" else 0.0
    canvas_height = bottom_band + max_height + title_band + top_legend_band + 1.5
    fig = plt.figure(figsize=(canvas_width / 25.4, canvas_height / 25.4), dpi=180, layout="constrained")
    fig.patch.set_facecolor("white")
    fig.patch.set_alpha(0.0 if transparent_background else 1.0)
    axes, positions = [], []
    x = margin
    for i, panel in enumerate(panels):
        y = bottom_band if align == "bottom" else bottom_band + (max_height - heights[i]) / 2
        ax = fig.add_axes([x / canvas_width, y / canvas_height, widths[i] / canvas_width, heights[i] / canvas_height])
        ax.imshow(panel["image"], origin="upper", extent=(0, widths[i], 0, heights[i]))
        ax.set_xlim(0, widths[i])
        ax.set_ylim(0, heights[i])
        ax.set_axis_off()
        ax.patch.set_alpha(0)
        axes.append(ax)
        positions.append({
            "x_mm": x, "y_mm": y, "width_mm": widths[i], "height_mm": heights[i],
            "physical_width_angstrom": panel["physical_width_angstrom"],
            "physical_height_angstrom": panel["physical_height_angstrom"],
            "image_top_mm": y + heights[i],
        })
        x += widths[i] + gap_mm
    image_top = bottom_band + max_height
    title_y = image_top + top_legend_band + title_band / 2
    if titles is not None:
        for i, title in enumerate(titles):
            p = positions[i]
            fig.text((p["x_mm"] + p["width_mm"] / 2) / canvas_width, title_y / canvas_height,
                     str(title), ha="center", va="center", fontsize=8.7, fontweight="normal")
    if panel_labels is not None:
        for i, label in enumerate(panel_labels):
            p = positions[i]
            fig.text(
                p["x_mm"] / canvas_width,
                (p["image_top_mm"] + 1.2) / canvas_height,
                str(label), ha="right", va="bottom",
                fontsize=8.5, fontweight="bold",
            )
    scale_lengths, scale_labels = [], []
    for p in positions:
        width = p["physical_width_angstrom"]
        length = _auto_scale_bar_length(width) if scale_bar_angstrom == "auto" else float(scale_bar_angstrom)
        if length > width:
            raise ValueError("scale bar length exceeds a panel's physical width")
        x0, x1, y0 = p["x_mm"] + 1.2, p["x_mm"] + 1.2 + length * mm_per_angstrom, 1.6
        fig.lines.append(Line2D([x0 / canvas_width, x1 / canvas_width],
                                [y0 / canvas_height, y0 / canvas_height],
                                transform=fig.transFigure, color="black", linewidth=1.25,
                                solid_capstyle="butt"))
        label = f"{length / 10:g} nm" if length >= 10 and abs(length % 10) < 1e-9 else f"{length:g} Å"
        fig.text(((x0 + x1) / 2) / canvas_width, (y0 + 1.2) / canvas_height,
                 label, ha="center", va="bottom", fontsize=8.0)
        scale_lengths.append(length)
        scale_labels.append(label)
    elements = sorted(all_elements)
    legend_y = None
    if show_legend and elements:
        handles = []
        for element in elements:
            if element == "H":
                handles.append(Line2D([], [], marker="o", linestyle="None", markersize=5.2,
                                      markerfacecolor="white", markeredgecolor="#3b3b3b",
                                      markeredgewidth=0.8, label=element))
            else:
                handles.append(Line2D([], [], marker="o", linestyle="None", markersize=5.2,
                                      markerfacecolor=entity_colors.get(element, "#777777"),
                                      markeredgecolor="none", label=element))
        # Attach empty proxy artists to an Axes so publication preflight can
        # trace every figure-level legend item back to a visible data label.
        # Their empty coordinate arrays draw no points and add no data geometry.
        for handle in handles:
            axes[0].add_line(handle)
        legend_y = 9.5 if legend_location == "bottom" else image_top + top_legend_band / 2.0
        fig.legend(handles=handles, labels=elements, loc="center",
                   bbox_to_anchor=(0.5, legend_y / canvas_height),
                   bbox_transform=fig.transFigure, ncol=max(1, len(elements)),
                   frameon=False, fontsize=8.0, handletextpad=0.35, columnspacing=1.1)
    defaults = {
        "canvas": {"physical_size_tolerance_cm": 0.05, "minimum_axes_width_fraction": 0.05, "minimum_axes_height_fraction": 0.05},
        "legend": {"overlap_warn_fraction": 0.05},
        "preflight": {"minimum_effective_ppi": 300, "publication_effective_ppi": 600, "warn_on_authorized_font_equivalent": False},
    }
    selected_profile = dict(profile) if profile is not None else defaults
    axis_metadata = [{"x": {"label": "Projected image width", "unit": "mm"},
                      "y": {"label": "Projected image height", "unit": "mm"}} for _ in axes]
    meta = {
        "panel_positions_mm": positions, "mm_per_angstrom": mm_per_angstrom,
        "gap_mm": float(gap_mm), "canvas_size_mm": (canvas_width, canvas_height),
        "highest_image_top_mm": image_top, "title_y_mm": title_y if titles is not None else None,
        "title_band_mm": title_band if titles is not None else 0.0,
        "scale_bar_angstrom": scale_lengths, "scale_bar_labels": scale_labels,
        "legend_elements": elements, "legend_location": legend_location,
        "legend_y_mm": legend_y, "entity_colors": entity_colors,
        "axis_metadata": axis_metadata, "profile": selected_profile,
        "font_info": {"font_status": "NOT_CHECKED", "resolved_font": "Matplotlib default"},
        "transparent_background": bool(transparent_background),
        "facecolor": "white",
        "savefig_kwargs": {
            "facecolor": "white",
            "transparent": bool(transparent_background),
        },
    }
    return fig, axes, meta
