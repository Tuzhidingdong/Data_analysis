"""Offline and mock-based tests for optional OVITO Tachyon rendering."""
from __future__ import annotations

import math
import types

import numpy as np
import pytest


def test_periodic_element_tables_cover_all_elements_through_bismuth():
    from data_analysis.molecular_render import (
        ACADEMIC_CPK_COLORS, COVALENT_RADII, CPK_COLORS, _COLOR_NAMES,
    )

    elements = (
        "H He Li Be B C N O F Ne Na Mg Al Si P S Cl Ar K Ca Sc Ti V Cr Mn Fe "
        "Co Ni Cu Zn Ga Ge As Se Br Kr Rb Sr Y Zr Nb Mo Tc Ru Rh Pd Ag Cd In "
        "Sn Sb Te I Xe Cs Ba La Ce Pr Nd Pm Sm Eu Gd Tb Dy Ho Er Tm Yb Lu Hf "
        "Ta W Re Os Ir Pt Au Hg Tl Pb Bi"
    ).split()
    for table in (COVALENT_RADII, CPK_COLORS, ACADEMIC_CPK_COLORS, _COLOR_NAMES):
        assert set(elements).issubset(table)
    assert all(math.isfinite(COVALENT_RADII[element]) and COVALENT_RADII[element] > 0
               for element in elements)


def test_camera_direction_supports_named_custom_views_and_tilt():
    from data_analysis.atomic_render_3d import _camera_direction

    assert _camera_direction("xy", (0.0, 0.0)) == pytest.approx((0.0, 0.0, 1.0))
    tilted = _camera_direction("xz", (8.0, 10.0))
    assert np.linalg.norm(tilted) == pytest.approx(1.0)
    assert tilted != pytest.approx(_camera_direction("xz", (0.0, 0.0)))
    custom = _camera_direction((1.0, 2.0, 3.0), (0.0, 0.0))
    assert custom == pytest.approx(np.asarray((1.0, 2.0, 3.0)) / math.sqrt(14.0))
    assert _camera_direction("b", (0.0, 0.0), np.diag((2.0, 3.0, 4.0))) == pytest.approx(
        (0.0, 1.0, 0.0)
    )


def test_pairwise_cutoffs_skip_implicit_metal_metal_and_allow_explicit_override():
    from data_analysis.atomic_render_3d import _pairwise_cutoffs

    default = _pairwise_cutoffs(["Li", "O", "Fe"], bond_scale=1.18, bond_cutoffs=None)
    assert ("Li", "O") in default
    assert ("Fe", "O") in default
    assert ("Fe", "Li") not in default
    assert ("Fe", "Fe") not in default
    explicit = _pairwise_cutoffs(
        ["Li", "Fe"], bond_scale=1.18, bond_cutoffs={("Li", "Fe"): 2.7},
    )
    assert explicit == {("Fe", "Li"): 2.7}
    wildcard = _pairwise_cutoffs(
        ["Li", "O", "Fe"], bond_scale=1.18, bond_cutoffs={("M", "O"): 2.3},
    )
    assert wildcard[("Fe", "O")] == pytest.approx(2.3)
    assert wildcard[("Li", "O")] == pytest.approx(2.3)


def test_periodic_padding_adds_boundary_mirror_atoms_without_marking_them_original():
    from data_analysis.atomic_render_3d import _expand_periodic_payload

    payload = {
        "symbols": ["Li", "O"],
        "positions": np.asarray([[0.1, 1.0, 1.0], [4.9, 1.0, 1.0]]),
        "cell": np.diag((5.0, 5.0, 5.0)),
        "origin": np.zeros(3),
        "pbc": (True, False, False),
    }
    expanded = _expand_periodic_payload(
        payload, (1, 1, 1), pad_pbc_bonds=True, max_cutoff=0.5,
    )
    assert len(expanded["symbols"]) > 2
    assert np.count_nonzero(~expanded["original_mask"]) > 0
    assert expanded["pbc"] == (False, False, False)
    assert len(expanded["source_indices"]) == len(expanded["symbols"])


def test_periodic_image_atoms_keep_visible_radii_and_element_colors():
    from data_analysis.atomic_render_3d import _make_data_collection, _rgb
    from data_analysis.molecular_render import ACADEMIC_CPK_COLORS

    class FakeProperty:
        def __init__(self, name, container):
            self.name = name
            self.container = container
            self.values = None
            self.types = []
        def add_type_name(self, name, container):
            item = types.SimpleNamespace(id=len(self.types) + 1)
            self.types.append((name, item.id))
            return item
        def __setitem__(self, key, values):
            self.values = np.asarray(values)

    class FakeParticles:
        def __init__(self, count):
            self.count = count
            self.properties = {}
        def create_property(self, name, data=None):
            item = FakeProperty(name, self)
            item.values = None if data is None else np.asarray(data)
            self.properties[name] = item
            return item

    class FakeCollection:
        def create_cell(self, matrix, pbc):
            self.cell = types.SimpleNamespace(vis=types.SimpleNamespace(enabled=False))
        def create_particles(self, count):
            self.particles = FakeParticles(count)
            return self.particles

    ovito = {"data": types.SimpleNamespace(DataCollection=FakeCollection)}
    expanded = {
        "symbols": ["Li", "O"],
        "positions": np.asarray([[0.1, 1.0, 1.0], [-0.1, 1.0, 1.0]]),
        "cell": np.diag([5.0, 5.0, 5.0]),
        "origin": np.zeros(3),
        "pbc": (False, False, False),
        "source_indices": np.asarray([0, 1]),
        "original_mask": np.asarray([True, False]),
    }
    data = _make_data_collection(ovito, expanded, ACADEMIC_CPK_COLORS, set())
    radii = data.particles.properties["Radius"].values
    colors = data.particles.properties["Color"].values
    assert np.all(radii > 0)
    assert colors[1] == pytest.approx(_rgb(ACADEMIC_CPK_COLORS["O"]))


def test_missing_ovito_has_actionable_install_message(monkeypatch):
    import data_analysis.atomic_render_3d as renderer

    def unavailable():
        raise ImportError(
            "3D atomic rendering requires the optional OVITO Python package. "
            "Install it with pip install ovito."
        )

    monkeypatch.setattr(renderer, "_load_ovito_modules", unavailable)
    with pytest.raises(ImportError, match="pip install ovito"):
        renderer.render_atomic_structure_3d(
            (["Li"], [[0.0, 0.0, 0.0]], np.eye(3)), "unused.png",
        )


def test_is_ovito_available_is_safe_when_package_is_absent(monkeypatch):
    import data_analysis.atomic_render_3d as renderer

    original = renderer.importlib.import_module

    def fake_import(name, *args, **kwargs):
        if name == "ovito":
            raise ModuleNotFoundError("not installed")
        return original(name, *args, **kwargs)

    monkeypatch.setattr(renderer.importlib, "import_module", fake_import)
    assert renderer.is_ovito_available() is False


def test_render_pipeline_uses_tachyon_pairwise_bonds_polyhedra_and_metadata(
    monkeypatch, tmp_path,
):
    import data_analysis.atomic_render_3d as renderer
    from data_analysis.molecular_render import ACADEMIC_CPK_COLORS

    events = []

    class FakeData:
        def __init__(self):
            self.cell = types.SimpleNamespace(vis=types.SimpleNamespace(enabled=False))
            self.cell_ = self.cell
            self.particles = types.SimpleNamespace(count=2)
            self.particles_ = types.SimpleNamespace(create_property=lambda *a, **k: None)

    pipelines = []
    class FakePipeline:
        def __init__(self, source):
            self.source = source
            self.modifiers = []
            pipelines.append(self)
        def add_to_scene(self):
            events.append("add_scene")
        def remove_from_scene(self):
            events.append("remove_scene")

    class FakeBonds:
        class Mode:
            Pairwise = "pairwise"
        def __init__(self):
            self.Mode = FakeBonds.Mode
            self.vis = types.SimpleNamespace(width=None)
            self.cutoffs = []
        def set_pairwise_cutoff(self, first, second, cutoff):
            self.cutoffs.append((first, second, cutoff))

    class FakePolyhedra:
        class ColorMappingMode:
            Region = "region"
        instances = []
        def __init__(self):
            self.vis = types.SimpleNamespace(
                ColorMappingMode=FakePolyhedra.ColorMappingMode,
                surface_transparency=None, highlight_edges=None, color_mapping_mode=None,
                color_mapping_property=None,
            )
            self.__class__.instances.append(self)

    class FakeViewport:
        class Type:
            Perspective = "perspective"
        def __init__(self, **kwargs):
            self.camera_dir = kwargs["camera_dir"]
            self.fov = 0.5
        def zoom_all(self, size):
            events.append(("zoom", size))
        def render_image(self, **kwargs):
            events.append(("render", kwargs))
            from pathlib import Path
            Path(kwargs["filename"]).write_bytes(b"fake-png")

    class FakeTachyon:
        def __init__(self, **kwargs):
            events.append(("tachyon", kwargs))

    class FakeScriptModifier:
        def __init__(self, function):
            self.function = function

    class FakeStaticSource:
        def __init__(self, data):
            self.data = data

    fake_ovito = {
        "io": types.SimpleNamespace(),
        "data": types.SimpleNamespace(),
        "pipeline": types.SimpleNamespace(Pipeline=FakePipeline, StaticSource=FakeStaticSource),
        "modifiers": types.SimpleNamespace(
            CreateBondsModifier=FakeBonds,
            CoordinationPolyhedraModifier=FakePolyhedra,
            PythonScriptModifier=FakeScriptModifier,
        ),
        "vis": types.SimpleNamespace(Viewport=FakeViewport, TachyonRenderer=FakeTachyon),
    }
    payload = {
        "symbols": ["Li", "O"],
        "positions": np.asarray([[0.0, 0.0, 0.0], [1.9, 0.0, 0.0]]),
        "cell": np.eye(3) * 8.0,
        "origin": np.zeros(3),
        "pbc": (True, True, True),
    }
    monkeypatch.setattr(renderer, "_load_ovito_modules", lambda: fake_ovito)
    monkeypatch.setattr(renderer, "_extract_source", lambda source, ovito: payload)
    monkeypatch.setattr(
        renderer, "_expand_periodic_payload",
        lambda *args, **kwargs: {
            "symbols": ["Li", "O"], "positions": payload["positions"],
            "cell": payload["cell"], "origin": payload["origin"],
            "pbc": (True, True, True), "source_indices": np.array([0, 1]),
            "original_mask": np.array([True, True]), "atom_count": 2,
        },
    )
    monkeypatch.setattr(renderer, "_make_data_collection", lambda *args, **kwargs: FakeData())

    target = tmp_path / "atomic.png"
    metadata = renderer.render_atomic_structure_3d(
        (["Li", "O"], payload["positions"], payload["cell"]), target,
        view="xz", tilt_deg=(8.0, 10.0), palette="academic",
        bond_cutoffs={("Li", "O"): 2.3}, polyhedra_centers=["O"],
        polyhedra_transparency=0.35, resolution=(640, 480), ambient_occlusion=True,
    )
    assert metadata["backend"] == "ovito_tachyon"
    assert metadata["elements"] == ["Li", "O"]
    assert metadata["entity_colors"] == {
        "Li": ACADEMIC_CPK_COLORS["Li"], "O": ACADEMIC_CPK_COLORS["O"],
    }
    assert metadata["atom_color_key"].startswith("Atom colors (academic)")
    assert metadata["camera_dir"] == pytest.approx(
        renderer._camera_direction("xz", (8.0, 10.0), payload["cell"])
    )
    assert target.exists()
    assert any(isinstance(item, tuple) and item[0] == "tachyon"
               and item[1]["direct_light_intensity"] == 0.85
               and item[1]["shadows"] is True for item in events)
    assert any(isinstance(item, tuple) and item[0] == "zoom"
               and item[1] == (640, 480) for item in events)
    assert any(isinstance(item, tuple) and item[0] == "render"
               and item[1]["alpha"] is True for item in events)
    assert "remove_scene" in events
    pipeline = pipelines[-1]
    assert len(pipeline.modifiers) == 3
    bond_modifier = pipeline.modifiers[0]
    assert bond_modifier.mode == "pairwise"
    assert ("Li", "O", 2.3) in bond_modifier.cutoffs
    assert ("O", "O", pytest.approx(1.5576)) in [
        (first, second, pytest.approx(cutoff))
        for first, second, cutoff in bond_modifier.cutoffs
    ]
    polyhedra = FakePolyhedra.instances[-1]
    assert polyhedra.vis.surface_transparency == pytest.approx(0.35)
    assert polyhedra.vis.highlight_edges is True
    assert polyhedra.vis.color_mapping_mode == "region"
    assert polyhedra.vis.color_mapping_property == "Color"


def test_tachyon_real_render_when_ovito_is_installed(tmp_path):
    from data_analysis.atomic_render_3d import (
        is_ovito_available, render_atomic_structure_3d,
    )

    if not is_ovito_available():
        pytest.skip("OVITO is an optional dependency and is not installed")
    output = tmp_path / "tachyon-smoke.png"
    metadata = render_atomic_structure_3d(
        (["Li", "O"], [[0.0, 0.0, 0.0], [1.9, 0.0, 0.0]], np.diag([6.0, 6.0, 6.0])),
        output, view="xz", resolution=(320, 240), pad_pbc_bonds=False,
        transparent_bg=True, ambient_occlusion=True,
    )
    assert output.is_file()
    assert output.read_bytes().startswith(bytes.fromhex("89504e470d0a1a0a"))
    assert metadata["backend"] == "ovito_tachyon"


def test_package_exports_renderer_without_top_level_ovito_import():
    import data_analysis

    assert callable(data_analysis.render_atomic_structure_3d)
    assert callable(data_analysis.is_ovito_available)
