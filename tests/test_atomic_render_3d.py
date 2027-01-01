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
    from data_analysis.atomic_render_3d import _make_data_collection, _muted, _rgb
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
    viewports = []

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
            Ortho = "ortho"
        def __init__(self, **kwargs):
            self.camera_dir = kwargs["camera_dir"]
            self.type = kwargs["type"]
            self.fov = 0.5
            viewports.append(self)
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
        projection="ortho", ortho_fov=2.0, auto_crop=False,
        direct_light_intensity=0.85,
        bond_cutoffs={("Li", "O"): 2.3}, polyhedra_centers=["O"],
        polyhedra_transparency=0.35, resolution=(640, 480), ambient_occlusion=True,
    )
    assert metadata["backend"] == "ovito_tachyon"
    assert metadata["projection"] == "ortho"
    assert metadata["ortho_fov"] == pytest.approx(2.0)
    assert metadata["angstrom_per_pixel"] == pytest.approx(4.0 / 480.0)
    assert metadata["cropped_size"] == (640, 480)
    assert viewports[-1].type == "ortho"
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
    assert any(
        first == "O" and second == "O" and cutoff == pytest.approx(1.5576)
        for first, second, cutoff in bond_modifier.cutoffs
    )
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



def test_render_defaults_to_orthographic_micro_tilt():
    import inspect
    from data_analysis.atomic_render_3d import render_atomic_structure_3d

    parameters = inspect.signature(render_atomic_structure_3d).parameters
    assert parameters["projection"].default == "ortho"
    assert parameters["tilt_deg"].default == (3.0, 4.0)
    assert parameters["atom_radius_scale"].default == pytest.approx(0.48)
    assert parameters["bond_width"].default == pytest.approx(0.14)


def test_make_data_collection_applies_context_transparency_and_radius():
    import types
    from data_analysis.atomic_render_3d import _make_data_collection, _muted, _rgb
    from data_analysis.molecular_render import ACADEMIC_CPK_COLORS, COVALENT_RADII

    class FakeProperty:
        def __init__(self):
            self.values = None
            self.types = []
        def add_type_name(self, name, container):
            item = types.SimpleNamespace(id=len(self.types) + 1)
            self.types.append(item)
            return item
        def __setitem__(self, key, values):
            self.values = np.asarray(values)

    class FakeParticles:
        def __init__(self, count):
            self.count = count
            self.properties = {}
        def create_property(self, name, data=None):
            prop = FakeProperty()
            prop.values = None if data is None else np.asarray(data)
            self.properties[name] = prop
            return prop

    class FakeCollection:
        def create_cell(self, matrix, pbc):
            self.cell = types.SimpleNamespace(vis=types.SimpleNamespace(enabled=False))
        def create_particles(self, count):
            self.particles = FakeParticles(count)
            return self.particles

    expanded = {
        "symbols": ["Li", "O"],
        "positions": np.asarray([[0.0, 0.0, 0.0], [1.9, 0.0, 0.0]]),
        "cell": None,
        "origin": np.zeros(3),
        "pbc": (False, False, False),
        "source_indices": np.asarray([0, 1]),
    }
    data = _make_data_collection(
        {"data": types.SimpleNamespace(DataCollection=FakeCollection)},
        expanded, ACADEMIC_CPK_COLORS, set(),
        atom_radius_scale=0.48, context_indices={1},
        context_transparency=0.55, context_radius_scale=0.65,
    )
    radii = data.particles.properties["Radius"].values
    transparencies = data.particles.properties["Transparency"].values
    colors = data.particles.properties["Color"].values
    assert radii[0] == pytest.approx(0.48 * COVALENT_RADII["Li"])
    assert radii[1] == pytest.approx(0.48 * 0.65 * COVALENT_RADII["O"])
    assert radii[1] < radii[0]
    assert transparencies == pytest.approx([0.0, 0.55])
    assert colors[1] == pytest.approx(
        _rgb(_muted(ACADEMIC_CPK_COLORS["O"]))
    )


def test_auto_crop_png_removes_transparent_margins(tmp_path):
    import struct
    import zlib
    from data_analysis.atomic_render_3d import _auto_crop_png

    path = tmp_path / "transparent.png"
    width, height = 40, 30
    rows = []
    for y in range(height):
        row = bytearray()
        for x in range(width):
            alpha = 255 if 10 <= x <= 19 and 8 <= y <= 17 else 0
            row.extend((180, 90, 40, alpha))
        rows.append(b"\x00" + bytes(row))

    def chunk(kind, payload):
        return (
            struct.pack(">I", len(payload)) + kind + payload
            + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF)
        )

    raw = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(b"".join(rows)))
        + chunk(b"IEND", b"")
    )
    path.write_bytes(raw)
    cropped = _auto_crop_png(path, pad_px=3)
    assert cropped == (16, 16)
    from matplotlib.image import imread
    image = imread(path)
    assert image.shape[:2] == (16, 16)


def test_render_atomic_series_uses_one_computed_orthographic_scale(monkeypatch):
    import data_analysis.atomic_render_3d as renderer

    calls = []
    monkeypatch.setattr(renderer, "_load_ovito_modules", lambda: {"fake": True})
    monkeypatch.setattr(
        renderer, "_estimate_series_ortho_fov",
        lambda sources, ovito, **kwargs: 4.25,
    )
    monkeypatch.setattr(
        renderer, "render_atomic_structure_3d",
        lambda source, output, **kwargs: (
            calls.append((source, output, kwargs["ortho_fov"])) or
            {"source": source, "ortho_fov": kwargs["ortho_fov"]}
        ),
    )
    result = renderer.render_atomic_series_3d(
        ["state-a", "state-b", "state-c"],
        ["a.png", "b.png", "c.png"],
        shared_scale=True, projection="ortho",
    )
    assert [item[2] for item in calls] == [4.25, 4.25, 4.25]
    assert [item["ortho_fov"] for item in result] == [4.25, 4.25, 4.25]


def test_tachyon_renderer_uses_soft_raytracing_defaults():
    import data_analysis.atomic_render_3d as renderer

    captured = {}
    class FakeTachyon:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    obj = renderer._make_tachyon_renderer(
        {"vis": types.SimpleNamespace(TachyonRenderer=FakeTachyon)},
        ambient_occlusion=True,
        ambient_occlusion_brightness=0.88,
        ambient_occlusion_samples=16,
        direct_light_intensity=0.95,
        shadows=True,
        antialiasing_samples=6,
    )
    assert obj.ambient_occlusion is True
    assert captured["ambient_occlusion_brightness"] == pytest.approx(0.88)
    assert captured["ambient_occlusion_samples"] == 16
    assert captured["direct_light_intensity"] == pytest.approx(0.95)
    assert captured["shadows"] is True
    assert captured["antialiasing_samples"] == 6


def test_package_exports_shared_scale_atomic_renderer():
    import data_analysis

    assert callable(data_analysis.render_atomic_series_3d)


def test_blender_backend_serializes_scene_and_invokes_headless_worker(monkeypatch, tmp_path):
    import json
    import data_analysis.atomic_render_3d as renderer

    monkeypatch.setattr(renderer, "find_blender_executable", lambda executable=None: "/fake/blender")
    monkeypatch.setattr(renderer, "is_ovito_available", lambda: False)
    crop_calls = []
    monkeypatch.setattr(
        renderer, "_auto_crop_png",
        lambda path, pad: (crop_calls.append((str(path), pad)) or (350, 250)),
    )
    captured = {}

    def fake_run(command, check):
        captured["command"] = list(command)
        captured["check"] = check
        captured["payload"] = json.loads(open(command[6], encoding="utf-8").read())
        captured["output"] = command[7]
        Path(command[7]).write_bytes(b"mock-render")
        return types.SimpleNamespace(returncode=0)

    from pathlib import Path
    monkeypatch.setattr(renderer.subprocess, "run", fake_run)
    symbols = ["Zn", "O", "O", "O", "O"]
    positions = [
        [0.0, 0.0, 0.0],
        [1.2, 1.2, 1.2],
        [1.2, -1.2, -1.2],
        [-1.2, 1.2, -1.2],
        [-1.2, -1.2, 1.2],
    ]
    output = tmp_path / "blender.png"
    result = renderer.render_atomic_structure_3d(
        (symbols, positions, None),
        output,
        backend="blender",
        blender_engine="cycles",
        blender_samples=12,
        context_indices=[1],
        polyhedra_centers=[0],
        ortho_fov=4.0,
        resolution=(400, 300),
        crop_pad_px=9,
        representation="ball_and_stick",
        bicolor_bonds=False,
        depth_slice_fraction=1.0,
        depth_slice_preserve_components=True,
        element_radius_scales={"O": 1.1},
        species_transparency={2: 0.25},
        color_management="Standard",
        look="Medium High Contrast",
        exposure=0.35,
        world_strength=0.65,
        max_bounces=8,
        transparent_max_bounces=20,
        sphere_segments=(24, 16),
        cylinder_vertices=10,
    )

    from data_analysis.molecular_render import COVALENT_RADII

    payload = captured["payload"]
    assert captured["check"] is True
    assert captured["command"][:4] == [
        "/fake/blender", "--background", "--factory-startup", "--python",
    ]
    assert captured["command"][5] == "--"
    assert payload["camera"]["ortho_scale"] == pytest.approx(8.0)
    assert payload["resolution"] == [400, 300]
    assert payload["engine"] == "cycles"
    assert payload["samples"] == 12
    assert payload["representation"] == "ball_and_stick"
    assert payload["bicolor_bonds"] is False
    assert payload["sphere_segments"] == [24, 16]
    assert payload["cylinder_vertices"] == 10
    assert payload["view_transform"] == "Standard"
    assert payload["look"] == "Medium High Contrast"
    assert payload["exposure"] == pytest.approx(0.35)
    assert payload["world_strength"] == pytest.approx(0.65)
    assert payload["max_bounces"] == 8
    assert payload["transparent_max_bounces"] == 20
    assert payload["denoising"] is True
    assert len(payload["atoms"]) == 5
    assert payload["atoms"][2]["transparency"] == pytest.approx(0.25)
    assert payload["atoms"][2]["radius"] == pytest.approx(
        0.48 * 1.1 * COVALENT_RADII["O"]
    )
    assert any(atom["transparency"] == pytest.approx(0.55) for atom in payload["atoms"])
    assert payload["bonds"]
    assert payload["bonds"][0]["colors"] is None
    assert any(bond["transparency"] == pytest.approx(0.55) for bond in payload["bonds"])
    assert len(payload["polyhedra"]) == 1
    assert len(payload["polyhedra"][0]["faces"]) == 4
    assert crop_calls == [(str(output), 9)]
    assert result["backend"] == "blender_cycles"
    assert result["representation"] == "ball_and_stick"
    assert result["depth_slice_fraction"] == pytest.approx(1.0)
    assert result["color_management"] == "Standard"
    assert result["polyhedra"] is True
    assert result["cropped_size"] == (350, 250)
    assert result["angstrom_per_pixel"] == pytest.approx(8.0 / 300)
    assert result["elements"] == ["O", "Zn"]
    assert result["bond_count"] == len(payload["bonds"])


def test_blender_source_reader_works_without_ovito_or_ase(monkeypatch, tmp_path):
    import data_analysis.atomic_render_3d as renderer

    original_import = renderer.importlib.import_module

    def without_optional_readers(name, *args, **kwargs):
        if name == "ase.io":
            raise ModuleNotFoundError("ASE not installed")
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(renderer.importlib, "import_module", without_optional_readers)
    xyz = tmp_path / "minimal.xyz"
    xyz.write_text("2\nminimal cluster\nLi 0 0 0\nO 1.8 0 0\n", encoding="utf-8")
    payload = renderer._extract_source_blender(xyz, None)
    assert payload["symbols"] == ["Li", "O"]
    assert payload["positions"].shape == (2, 3)
    assert payload["cell"] is None
    assert payload["pbc"] == (False, False, False)


def test_compose_atomic_series_uses_exact_physical_scale_and_preflights(
    tmp_path,
):
    import matplotlib as mpl
    import matplotlib.pyplot as plt
    from PIL import ImageCms

    from data_analysis.atomic_render_3d import compose_atomic_series_figure
    from data_analysis.figure_preflight import preflight_figure

    definitions = [
        ("tall.png", 220, 660, 100.0 / 220.0, ["Zn", "O"]),
        ("wide.png", 600, 240, 0.0666666667, ["H", "O"]),
        ("middle.png", 500, 300, 0.12, ["C", "O"]),
    ]
    renders = []
    for name, width, height, angstrom_per_pixel, elements in definitions:
        image = np.zeros((height, width, 4), dtype=np.uint8)
        image[:, :, :3] = (125, 155, 190)
        image[:, :, 3] = 255
        path = tmp_path / name
        plt.imsave(path, image)
        renders.append({
            "image_path": str(path),
            "cropped_size": (width, height),
            "angstrom_per_pixel": angstrom_per_pixel,
            "elements": elements,
            "entity_colors": {
                "Zn": "#8C6BB1", "O": "#D55E00", "H": "#FFFFFF", "C": "#555555",
            },
        })

    fig, axes, meta = compose_atomic_series_figure(
        renders,
        titles=("Tall state", "Wide state", "Middle state"),
        panel_labels=("a", "b", "c"),
        gap_mm=4.0,
        show_legend=True,
        scale_bar_angstrom="auto",
        transparent_background=True,
    )
    ratios = [
        panel["width_mm"] / panel["physical_width_angstrom"]
        for panel in meta["panel_positions_mm"]
    ]
    assert ratios == pytest.approx([meta["mm_per_angstrom"]] * 3)
    assert meta["gap_mm"] == pytest.approx(4.0)
    assert meta["panel_positions_mm"][1]["x_mm"] - (
        meta["panel_positions_mm"][0]["x_mm"]
        + meta["panel_positions_mm"][0]["width_mm"]
    ) == pytest.approx(4.0)
    assert meta["highest_image_top_mm"] < meta["title_y_mm"]
    assert meta["scale_bar_labels"] == ["2 nm", "1 nm", "1 nm"]
    for index, panel in enumerate(meta["panel_positions_mm"]):
        assert meta["scale_bar_angstrom"][index] * meta["mm_per_angstrom"] == pytest.approx(
            meta["scale_bar_angstrom"][index] * ratios[index]
        )
        assert meta["scale_bar_angstrom"][index] <= panel["physical_width_angstrom"]
    assert meta["legend_elements"] == ["C", "H", "O", "Zn"]
    assert len(axes) == 3
    width_mm, height_mm = meta["canvas_size_mm"]
    assert width_mm <= 176.0
    occupied = sum(
        panel["width_mm"] * panel["height_mm"]
        for panel in meta["panel_positions_mm"]
    )
    assert occupied / (width_mm * height_mm) > 0.30
    assert meta["transparent_background"] is True
    assert meta["savefig_kwargs"] == {"facecolor": "white", "transparent": True}

    png_path = tmp_path / "series.png"
    svg_path = tmp_path / "series.svg"
    icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    with mpl.rc_context({"svg.fonttype": "none"}):
        fig.savefig(
            png_path, dpi=300, transparent=True,
            pil_kwargs={"icc_profile": icc},
        )
        fig.savefig(svg_path, format="svg")
    report = preflight_figure(
        fig,
        axes,
        {
            "png": {"path": str(png_path), "dpi": 300},
            "svg": {"path": str(svg_path)},
        },
        meta["profile"],
        axis_metadata=meta["axis_metadata"],
        font_info=meta["font_info"],
        required_formats=("png", "svg"),
    )
    assert report["status"] == "PASS", report["issues"]
    plt.close(fig)


def test_blender_real_headless_smoke_when_installed(tmp_path):
    from data_analysis.atomic_render_3d import (
        is_blender_available, render_atomic_structure_3d,
    )

    if not is_blender_available():
        pytest.skip("Blender executable is not installed")
    output = tmp_path / "blender-smoke.png"
    result = render_atomic_structure_3d(
        (["Li"], [[0.0, 0.0, 0.0]], None),
        output,
        backend="blender",
        blender_samples=2,
        resolution=(240, 180),
        ortho_fov=3.0,
    )
    assert output.is_file()
    assert result["backend"] in {"blender_cycles", "blender_eevee"}
    assert result["cropped_size"][0] > 0


def test_package_exports_blender_and_atomic_series_composer():
    import data_analysis

    assert callable(data_analysis.find_blender_executable)
    assert callable(data_analysis.is_blender_available)
    assert callable(data_analysis.compose_atomic_series_figure)


def _load_blender_worker_with_stubs(monkeypatch):
    import importlib.util
    import sys
    from pathlib import Path

    class Socket:
        default_value = None

    class Shader:
        def __init__(self):
            self.inputs = {
                "Base Color": Socket(),
                "Roughness": Socket(),
                "Alpha": Socket(),
            }

    class Nodes:
        def __init__(self):
            self.shader = Shader()

        def get(self, name):
            return self.shader if name == "Principled BSDF" else None

    class Material:
        def __init__(self, name):
            self.name = name
            self.diffuse_color = None
            self.use_nodes = False
            self.node_tree = types.SimpleNamespace(nodes=Nodes())

    class Materials(list):
        def new(self, name):
            material = Material(name)
            self.append(material)
            return material

    class Objects(list):
        def remove(self, obj, do_unlink=True):
            super().remove(obj)

    materials = Materials()
    objects = Objects([object(), object(), object()])
    fake_bpy = types.SimpleNamespace(
        data=types.SimpleNamespace(materials=materials, objects=objects),
    )
    monkeypatch.setitem(sys.modules, "bpy", fake_bpy)
    monkeypatch.setitem(
        sys.modules, "mathutils",
        types.SimpleNamespace(Matrix=object, Vector=object),
    )
    path = Path(__file__).parents[1] / "src" / "data_analysis" / "_blender_atomic_worker.py"
    spec = importlib.util.spec_from_file_location("_test_blender_atomic_worker", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, materials, objects


def test_blender_worker_srgb_conversion_and_material_cache(monkeypatch):
    worker, materials, _ = _load_blender_worker_with_stubs(monkeypatch)

    assert worker._srgb_to_linear(0.0) == pytest.approx(0.0)
    assert worker._srgb_to_linear(0.04045) == pytest.approx(0.04045 / 12.92)
    assert worker._srgb_to_linear(1.0) == pytest.approx(1.0)

    first = worker._material("first", (0.5, 0.25, 1.0), 0.2, 0.35, 0.1)
    second = worker._material("second", (0.5, 0.25, 1.0), 0.2, 0.35, 0.1)
    assert first is second
    assert len(materials) == 1
    assert first.diffuse_color[:3] == pytest.approx((
        worker._srgb_to_linear(0.5),
        worker._srgb_to_linear(0.25),
        1.0,
    ))
    shader = first.node_tree.nodes.shader
    assert shader.inputs["Base Color"].default_value[:3] == pytest.approx(
        first.diffuse_color[:3]
    )


def test_blender_worker_clears_default_scene_objects(monkeypatch):
    worker, _, objects = _load_blender_worker_with_stubs(monkeypatch)

    assert len(objects) == 3
    worker._clear_default_scene()
    assert objects == []
    assert worker._MATERIAL_CACHE == {}


def test_atomic_render_rejects_invalid_visualization_options():
    from data_analysis.atomic_render_3d import render_atomic_structure_3d

    source = (["Li"], [[0.0, 0.0, 0.0]], None)
    with pytest.raises(ValueError, match="representation"):
        render_atomic_structure_3d(source, "unused.png", representation="unknown")
    with pytest.raises(ValueError, match="depth_slice_fraction"):
        render_atomic_structure_3d(source, "unused.png", depth_slice_fraction=0.0)
    with pytest.raises(ValueError, match="color_management"):
        render_atomic_structure_3d(source, "unused.png", color_management="")
    with pytest.raises(ValueError, match="exposure"):
        render_atomic_structure_3d(source, "unused.png", exposure=float("nan"))


def test_render_atomic_series_forwards_blender_style_options(monkeypatch):
    import data_analysis.atomic_render_3d as renderer

    captured = []
    monkeypatch.setattr(renderer, "_load_ovito_modules", lambda: {"fake": True})
    monkeypatch.setattr(renderer, "_estimate_series_ortho_fov", lambda *args, **kwargs: 3.0)
    monkeypatch.setattr(
        renderer, "render_atomic_structure_3d",
        lambda source, output, **kwargs: (
            captured.append(kwargs) or {"source": source}
        ),
    )
    renderer.render_atomic_series_3d(
        ["state"], ["state.png"],
        representation="space_filling",
        bicolor_bonds=False,
        depth_slice_fraction=0.6,
        color_management="Standard",
        look="Medium High Contrast",
        exposure=0.2,
        transparent_max_bounces=24,
        sphere_segments=(20, 12),
    )
    assert captured[0]["representation"] == "space_filling"
    assert captured[0]["bicolor_bonds"] is False
    assert captured[0]["depth_slice_fraction"] == pytest.approx(0.6)
    assert captured[0]["color_management"] == "Standard"
    assert captured[0]["look"] == "Medium High Contrast"
    assert captured[0]["exposure"] == pytest.approx(0.2)
    assert captured[0]["transparent_max_bounces"] == 24
    assert captured[0]["sphere_segments"] == (20, 12)


def test_compose_atomic_series_defaults_to_white_opaque_background(tmp_path):
    import matplotlib.pyplot as plt
    from data_analysis.atomic_render_3d import compose_atomic_series_figure

    image_path = tmp_path / "single.png"
    plt.imsave(image_path, np.ones((20, 30, 4), dtype=np.uint8) * 255)
    render = {
        "image_path": str(image_path),
        "angstrom_per_pixel": 0.1,
        "elements": [],
        "entity_colors": {},
    }

    figure, axes, meta = compose_atomic_series_figure(
        [render], show_legend=False, scale_bar_angstrom=1.0
    )
    assert meta["transparent_background"] is False
    assert meta["facecolor"] == "white"
    assert meta["savefig_kwargs"] == {"facecolor": "white", "transparent": False}
    assert figure.get_facecolor() == pytest.approx((1.0, 1.0, 1.0, 1.0))
    plt.close(figure)

    figure, axes, meta = compose_atomic_series_figure(
        [render], show_legend=False, scale_bar_angstrom=1.0,
        transparent_background=True,
    )
    assert meta["transparent_background"] is True
    assert figure.get_facecolor() == pytest.approx((1.0, 1.0, 1.0, 0.0))
    plt.close(figure)
