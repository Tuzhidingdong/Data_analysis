"""Headless Blender renderer for domain-neutral atomic structures.

The worker only imports Blender's bundled bpy/mathutils modules. It deliberately
keeps object creation data-oriented: primitive meshes and quantized materials
are shared across every atom, bond and simulation-cell edge.
"""
from __future__ import annotations

import json
import sys

import bpy
from mathutils import Matrix, Vector


_MATERIAL_CACHE = {}


def _srgb_to_linear(value):
    """Convert one normalized sRGB channel to linear-light RGB."""
    channel = float(value)
    if channel <= 0.04045:
        return channel / 12.92
    return ((channel + 0.055) / 1.055) ** 2.4


def _linear_rgb(color):
    return tuple(_srgb_to_linear(channel) for channel in color[:3])


def _material(name, color, transparency=0.0, roughness=0.35, coat_weight=0.0):
    """Return a cached Principled material keyed by quantized appearance."""
    rgb = tuple(max(0.0, min(1.0, float(value))) for value in color[:3])
    alpha = max(0.0, min(1.0, 1.0 - float(transparency)))
    roughness = max(0.0, min(1.0, float(roughness)))
    coat_weight = max(0.0, min(1.0, float(coat_weight)))
    key = tuple(round(value * 4095) for value in rgb) + (
        round((1.0 - alpha) * 4095),
        round(roughness * 4095),
        round(coat_weight * 4095),
    )
    cached = _MATERIAL_CACHE.get(key)
    if cached is not None:
        return cached

    linear = _linear_rgb(rgb)
    material = bpy.data.materials.new(name=name)
    material.diffuse_color = (*linear, alpha)
    material.use_nodes = True
    shader = material.node_tree.nodes.get("Principled BSDF")
    if shader is not None:
        inputs = shader.inputs
        if "Base Color" in inputs:
            inputs["Base Color"].default_value = (*linear, 1.0)
        if "Roughness" in inputs:
            inputs["Roughness"].default_value = roughness
        if "Alpha" in inputs:
            inputs["Alpha"].default_value = alpha
        coat_slot = inputs.get("Coat Weight")
        if coat_slot is None:
            coat_slot = inputs.get("Clearcoat")
        if coat_slot is not None:
            coat_slot.default_value = coat_weight
        specular_slot = inputs.get("Specular IOR Level")
        if specular_slot is None:
            specular_slot = inputs.get("Specular")
        if specular_slot is not None:
            specular_slot.default_value = 0.5
    if hasattr(material, "surface_render_method"):
        try:
            enum_items = material.bl_rna.properties["surface_render_method"].enum_items
            available = {item.identifier for item in enum_items}
            if alpha < 1.0:
                selected = "BLENDED" if "BLENDED" in available else "DITHERED"
            else:
                selected = "DITHERED" if "DITHERED" in available else "BLENDED"
            if selected in available:
                material.surface_render_method = selected
        except Exception:
            try:
                material.surface_render_method = "DITHERED"
            except Exception:
                pass
    elif hasattr(material, "blend_method"):
        try:
            material.blend_method = "BLEND" if alpha < 1.0 else "OPAQUE"
        except Exception:
            pass
    _MATERIAL_CACHE[key] = material
    return material


def _clear_default_scene():
    """Remove factory-startup objects before computing any camera bounds."""
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    _MATERIAL_CACHE.clear()


def _create_template_meshes(sphere_segments=(32, 20), cylinder_vertices=12):
    """Build one unit sphere and one unit-height-2 cylinder mesh, not scene objects."""
    segments, rings = (int(value) for value in sphere_segments)
    bpy.ops.mesh.primitive_uv_sphere_add(segments=segments, ring_count=rings, radius=1.0)
    sphere_object = bpy.context.object
    sphere_mesh = sphere_object.data
    for polygon in sphere_mesh.polygons:
        polygon.use_smooth = True
    bpy.data.objects.remove(sphere_object, do_unlink=True)

    bpy.ops.mesh.primitive_cylinder_add(
        vertices=int(cylinder_vertices), radius=1.0, depth=2.0
    )
    cylinder_object = bpy.context.object
    cylinder_mesh = cylinder_object.data
    for polygon in cylinder_mesh.polygons:
        polygon.use_smooth = True
    bpy.data.objects.remove(cylinder_object, do_unlink=True)

    slot_material = bpy.data.materials.new(name="AtomicInstanceMaterialSlot")
    sphere_mesh.materials.append(slot_material)
    cylinder_mesh.materials.append(slot_material)
    return sphere_mesh, cylinder_mesh


def _assign_instance_material(obj, material):
    if not obj.material_slots:
        obj.data.materials.append(material)
        return
    slot = obj.material_slots[0]
    try:
        slot.link = "OBJECT"
        slot.material = material
    except Exception:
        obj.data.materials[0] = material


def _add_sphere(atom, index, sphere_mesh):
    obj = bpy.data.objects.new(f"Atom_{index}_{atom['element']}", sphere_mesh)
    bpy.context.collection.objects.link(obj)
    radius = float(atom["radius"])
    obj.matrix_world = Matrix.Translation(Vector(atom["position"])) @ Matrix.Diagonal(
        (radius, radius, radius, 1.0)
    )
    _assign_instance_material(
        obj,
        _material(
            f"AtomMaterial_{atom['element']}", atom["color"],
            atom.get("transparency", 0.0), 0.35, 0.12,
        ),
    )


def _add_cylinder(start, end, radius, material, name, cylinder_mesh):
    start_v, end_v = Vector(start), Vector(end)
    delta = end_v - start_v
    length = delta.length
    if length <= 1e-10:
        return
    obj = bpy.data.objects.new(name, cylinder_mesh)
    bpy.context.collection.objects.link(obj)
    rotation = delta.to_track_quat("Z", "Y").to_matrix().to_4x4()
    transform = Matrix.Translation((start_v + end_v) * 0.5) @ rotation
    transform @= Matrix.Diagonal((float(radius), float(radius), length * 0.5, 1.0))
    obj.matrix_world = transform
    _assign_instance_material(obj, material)


def _add_polyhedron(mesh, index):
    data = bpy.data.meshes.new(f"CoordinationMesh_{index}")
    data.from_pydata(mesh["vertices"], [], mesh["faces"])
    data.materials.append(
        _material(
            f"CoordinationMaterial_{index}", mesh["color"],
            mesh.get("transparency", 0.45), 0.48, 0.08,
        )
    )
    data.materials.append(
        _material(
            f"CoordinationEdgeMaterial_{index}",
            mesh.get("edge_color", [0.16, 0.18, 0.20]), 0.05, 0.42, 0.0,
        )
    )
    data.update()
    obj = bpy.data.objects.new(f"CoordinationPolyhedron_{index}", data)
    bpy.context.collection.objects.link(obj)
    wire = obj.modifiers.new("Fine coordination edges", "WIREFRAME")
    wire.thickness = 0.006
    wire.use_replace = False
    wire.material_offset = 1


def _add_sun_light(name, target, direction, energy):
    light_data = bpy.data.lights.new(name=name, type="SUN")
    light_data.energy = max(0.0, float(energy))
    light_data.angle = 0.12
    light = bpy.data.objects.new(name, light_data)
    bpy.context.collection.objects.link(light)
    light.location = Vector(target) + Vector(direction)
    light.rotation_euler = (Vector(target) - light.location).to_track_quat("-Z", "Y").to_euler()


def _enable_cycles_gpu(scene):
    """Select the first available GPU backend, otherwise retain CPU rendering."""
    scene.cycles.device = "CPU"
    try:
        addon = bpy.context.preferences.addons.get("cycles")
        if addon is None:
            try:
                bpy.ops.preferences.addon_enable(module="cycles")
            except Exception:
                return "CPU"
            addon = bpy.context.preferences.addons.get("cycles")
        if addon is None:
            return "CPU"
        preferences = addon.preferences
        for backend in ("OPTIX", "CUDA", "HIP", "ONEAPI", "METAL"):
            try:
                preferences.compute_device_type = backend
                preferences.get_devices()
                devices = list(getattr(preferences, "devices", ()))
                usable = [
                    device for device in devices
                    if str(getattr(device, "type", "")).upper() in {backend, "GPU"}
                ]
                if not usable:
                    continue
                for device in devices:
                    device.use = device in usable
                scene.cycles.device = "GPU"
                return backend
            except Exception:
                continue
    except Exception:
        pass
    scene.cycles.device = "CPU"
    return "CPU"


def _set_color_management(scene, payload):
    view_settings = scene.view_settings
    requested = str(payload.get("view_transform", "AgX"))
    try:
        view_settings.view_transform = requested
    except Exception:
        if requested != "AgX":
            raise
    look = payload.get("look")
    if look is not None:
        try:
            view_settings.look = str(look)
        except Exception:
            pass
    try:
        view_settings.exposure = float(payload.get("exposure", 0.0))
    except Exception:
        pass


def _configure_renderer(scene, payload):
    if payload["engine"] == "cycles":
        scene.render.engine = "CYCLES"
        scene.cycles.samples = int(payload["samples"])
        scene.cycles.use_denoising = bool(payload.get("denoising", True))
        for setting, default in (
            ("max_bounces", 6),
            ("transparent_max_bounces", 16),
        ):
            if hasattr(scene.cycles, setting):
                try:
                    setattr(scene.cycles, setting, int(payload.get(setting, default)))
                except Exception:
                    pass
        gpu_backend = _enable_cycles_gpu(scene)
    else:
        available = set(getattr(bpy.app, "render_engines", ()))
        candidates = [
            engine for engine in ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE")
            if engine in available
        ]
        if not candidates:
            candidates = ["BLENDER_EEVEE", "BLENDER_EEVEE_NEXT"]
        selected = False
        for engine in candidates:
            try:
                scene.render.engine = engine
                selected = True
                break
            except Exception:
                continue
        if not selected:
            raise RuntimeError("No compatible EEVEE render engine is available")
        eevee = getattr(scene, "eevee", None)
        if eevee is not None and hasattr(eevee, "taa_render_samples"):
            eevee.taa_render_samples = int(payload["samples"])
        gpu_backend = "N/A"
    _set_color_management(scene, payload)
    return gpu_backend


def render(payload_path, output_path):
    with open(payload_path, "r", encoding="utf-8") as stream:
        payload = json.load(stream)

    _clear_default_scene()
    scene = bpy.context.scene
    _configure_renderer(scene, payload)
    scene.render.resolution_x = int(payload["resolution"][0])
    scene.render.resolution_y = int(payload["resolution"][1])
    scene.render.resolution_percentage = 100
    image_settings = scene.render.image_settings
    if hasattr(image_settings, "media_type"):
        image_settings.media_type = "IMAGE"
    image_settings.file_format = "PNG"
    image_settings.color_mode = "RGBA"
    image_settings.color_depth = "8"
    scene.render.film_transparent = bool(payload["transparent_bg"])
    scene.render.filepath = output_path
    scene.render.use_file_extension = False

    sphere_mesh, cylinder_mesh = _create_template_meshes(
        payload.get("sphere_segments", (32, 20)),
        payload.get("cylinder_vertices", 12),
    )
    representation = payload.get("representation", "ball_and_stick")
    for atom_index, atom in enumerate(payload["atoms"]):
        if representation != "polyhedra":
            _add_sphere(atom, atom_index, sphere_mesh)

    for bond_index, bond in enumerate(payload["bonds"]):
        if representation in {"space_filling", "polyhedra"}:
            continue
        first, second = bond["atoms"]
        start, end = payload["atoms"][first]["position"], payload["atoms"][second]["position"]
        transparency = bond.get("transparency", 0.0)
        endpoint_colors = bond.get("colors") if payload.get("bicolor_bonds", True) else None
        if endpoint_colors:
            start_v, end_v = Vector(start), Vector(end)
            midpoint = (start_v + end_v) * 0.5
            for part, (a, b, color) in enumerate((
                (start_v, midpoint, endpoint_colors[0]),
                (midpoint, end_v, endpoint_colors[1]),
            )):
                material = _material(
                    f"BondMaterial_{bond_index}_{part}", color,
                    transparency, 0.32, 0.04,
                )
                _add_cylinder(
                    a, b, bond["radius"], material,
                    f"Bond_{bond_index}_{part}", cylinder_mesh,
                )
        else:
            material = _material(
                "BondMaterial", bond.get("color", [0.34, 0.36, 0.39]),
                transparency, 0.32, 0.04,
            )
            _add_cylinder(
                start, end, bond["radius"], material,
                f"Bond_{bond_index}", cylinder_mesh,
            )

    for mesh_index, mesh in enumerate(payload.get("polyhedra", [])):
        _add_polyhedron(mesh, mesh_index)

    if payload.get("show_cell") and payload.get("cell") is not None:
        from itertools import product
        cell = [Vector(row) for row in payload["cell"]]
        origin = Vector(payload.get("origin", [0.0, 0.0, 0.0]))
        corners = {
            bits: origin + sum(
                (cell[axis] * bits[axis] for axis in range(3)),
                Vector((0, 0, 0)),
            )
            for bits in product((0, 1), repeat=3)
        }
        cell_material = _material(
            "SimulationCellMaterial", [0.24, 0.27, 0.30], 0.05, 0.5, 0.0
        )
        edge_index = 0
        for bits, start in corners.items():
            for axis in range(3):
                if bits[axis] == 0:
                    other = list(bits)
                    other[axis] = 1
                    _add_cylinder(
                        start, corners[tuple(other)], 0.025, cell_material,
                        f"CellEdge_{edge_index}", cylinder_mesh,
                    )
                    edge_index += 1

    target = Vector(payload["camera"]["target"])
    camera_dir = Vector(payload["camera"]["camera_dir"]).normalized()
    camera_up = Vector(payload["camera"]["camera_up"]).normalized()
    right = camera_dir.cross(camera_up).normalized()
    corrected_up = right.cross(camera_dir).normalized()
    rotation_matrix = Matrix((
        (right.x, corrected_up.x, camera_dir.x),
        (right.y, corrected_up.y, camera_dir.y),
        (right.z, corrected_up.z, camera_dir.z),
    ))
    camera_data = bpy.data.cameras.new("AtomicCamera")
    camera = bpy.data.objects.new("AtomicCamera", camera_data)
    bpy.context.collection.objects.link(camera)
    scene.camera = camera
    if payload["camera"]["projection"] == "ortho":
        camera_data.type = "ORTHO"
        camera_data.sensor_fit = "VERTICAL"
        camera_data.ortho_scale = float(payload["camera"]["ortho_scale"])
        distance = max(20.0, camera_data.ortho_scale * 2.5)
    else:
        camera_data.type = "PERSP"
        camera_data.lens = 55.0
        distance = max(
            20.0,
            max((Vector(atom["position"]) - target).length for atom in payload["atoms"]) * 3.0,
        )
    camera.location = target + camera_dir * distance
    camera.rotation_euler = rotation_matrix.to_euler()

    light_strengths = payload.get("sun_light_strengths", (2.0, 0.7, 1.1))
    for name, direction, energy in (
        ("Key sunlight", (1.8, -2.4, 2.8), light_strengths[0]),
        ("Fill sunlight", (-2.2, -0.8, 0.5), light_strengths[1]),
        ("Rim sunlight", (0.4, 2.2, 1.8), light_strengths[2]),
    ):
        _add_sun_light(name, target, direction, energy)

    world = scene.world
    if world is None:
        world = bpy.data.worlds.new("AtomicWorld")
        scene.world = world
    world.use_nodes = True
    background = world.node_tree.nodes.get("Background")
    if background is not None:
        background.inputs["Color"].default_value = (0.78, 0.82, 0.88, 1.0)
        background.inputs["Strength"].default_value = float(payload.get("world_strength", 0.5))

    bpy.ops.render.render(write_still=True)


if __name__ == "__main__":
    separator = sys.argv.index("--") if "--" in sys.argv else len(sys.argv)
    args = sys.argv[separator + 1:]
    if len(args) != 2:
        raise SystemExit("expected payload JSON path and output PNG path after --")
    render(args[0], args[1])
