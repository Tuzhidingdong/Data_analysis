"""Headless Blender renderer for domain-neutral atomic structures.

This script intentionally depends only on Blender's bundled bpy and Python modules.
"""
from __future__ import annotations

import json
import sys

import bpy
from mathutils import Matrix, Vector


def _material(name, color, transparency=0.0, roughness=0.35):
    material = bpy.data.materials.new(name=name)
    material.diffuse_color = (*color, 1.0 - transparency)
    material.use_nodes = True
    shader = material.node_tree.nodes.get("Principled BSDF")
    shader.inputs["Base Color"].default_value = (*color, 1.0)
    shader.inputs["Roughness"].default_value = roughness
    shader.inputs["Alpha"].default_value = 1.0 - transparency
    if hasattr(material, "surface_render_method"):
        try:
            material.surface_render_method = "DITHERED" if transparency > 0 else "OPAQUE"
        except TypeError:
            # Blender 5.x removed the OPAQUE enum; DITHERED renders opaque when Alpha = 1.
            material.surface_render_method = "DITHERED"
    elif hasattr(material, "blend_method"):
        material.blend_method = "BLEND" if transparency > 0 else "OPAQUE"
    return material


def _add_sphere(atom, index):
    bpy.ops.mesh.primitive_uv_sphere_add(
        segments=32, ring_count=20, radius=float(atom["radius"]),
        location=atom["position"],
    )
    obj = bpy.context.object
    obj.name = f"Atom_{index}_{atom['element']}"
    obj.data.materials.append(_material(
        f"AtomMaterial_{index}", atom["color"], atom.get("transparency", 0.0), 0.35,
    ))
    for polygon in obj.data.polygons:
        polygon.use_smooth = True


def _add_cylinder(start, end, radius, material, name):
    start_v, end_v = Vector(start), Vector(end)
    delta = end_v - start_v
    length = delta.length
    if length <= 1e-10:
        return
    bpy.ops.mesh.primitive_cylinder_add(
        vertices=20, radius=float(radius), depth=length,
        location=(start_v + end_v) * 0.5,
    )
    obj = bpy.context.object
    obj.name = name
    obj.rotation_euler = delta.to_track_quat("Z", "Y").to_euler()
    obj.data.materials.append(material)
    for polygon in obj.data.polygons:
        polygon.use_smooth = True


def _add_polyhedron(mesh, index):
    data = bpy.data.meshes.new(f"CoordinationMesh_{index}")
    data.from_pydata(mesh["vertices"], [], mesh["faces"])
    data.materials.append(_material(
        f"CoordinationMaterial_{index}", mesh["color"],
        mesh.get("transparency", 0.45), 0.48,
    ))
    data.materials.append(_material(
        f"CoordinationEdgeMaterial_{index}",
        mesh.get("edge_color", [0.16, 0.18, 0.20]), 0.05, 0.42,
    ))
    data.update()
    obj = bpy.data.objects.new(f"CoordinationPolyhedron_{index}", data)
    bpy.context.collection.objects.link(obj)
    wire = obj.modifiers.new("Fine coordination edges", "WIREFRAME")
    wire.thickness = 0.006
    wire.use_replace = False
    wire.material_offset = 1


def _add_area_light(name, location, target, energy, size):
    light_data = bpy.data.lights.new(name=name, type="AREA")
    light_data.energy = energy
    light_data.shape = "DISK"
    light_data.size = size
    light = bpy.data.objects.new(name, light_data)
    bpy.context.collection.objects.link(light)
    light.location = location
    light.rotation_euler = (Vector(target) - light.location).to_track_quat("-Z", "Y").to_euler()


def render(payload_path, output_path):
    with open(payload_path, "r", encoding="utf-8") as stream:
        payload = json.load(stream)
    scene = bpy.context.scene
    if payload["engine"] == "cycles":
        scene.render.engine = "CYCLES"
        scene.cycles.device = "CPU"
        scene.cycles.samples = int(payload["samples"])
        scene.cycles.use_denoising = True
    else:
        scene.render.engine = (
            "BLENDER_EEVEE_NEXT"
            if "BLENDER_EEVEE_NEXT" in bpy.app.render_engines
            else "BLENDER_EEVEE"
        )
    scene.render.resolution_x = int(payload["resolution"][0])
    scene.render.resolution_y = int(payload["resolution"][1])
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.render.image_settings.color_depth = "8"
    scene.render.film_transparent = bool(payload["transparent_bg"])
    scene.render.filepath = output_path
    scene.render.use_file_extension = False
    try:
        scene.view_settings.view_transform = "AgX"
    except Exception:
        pass

    atoms = payload["atoms"]
    for atom_index, atom in enumerate(atoms):
        _add_sphere(atom, atom_index)
    for bond_index, bond in enumerate(payload["bonds"]):
        first, second = bond["atoms"]
        material = _material(
            f"BondMaterial_{bond_index}", [0.34, 0.36, 0.39],
            bond.get("transparency", 0.0), 0.32,
        )
        _add_cylinder(
            atoms[first]["position"], atoms[second]["position"],
            bond["radius"], material, f"Bond_{bond_index}",
        )
    for mesh_index, mesh in enumerate(payload.get("polyhedra", [])):
        _add_polyhedron(mesh, mesh_index)
    if payload.get("show_cell") and payload.get("cell") is not None:
        from itertools import product
        cell = [Vector(row) for row in payload["cell"]]
        origin = Vector(payload.get("origin", [0.0, 0.0, 0.0]))
        corners = {
            bits: origin + sum((cell[axis] * bits[axis] for axis in range(3)), Vector((0, 0, 0)))
            for bits in product((0, 1), repeat=3)
        }
        cell_material = _material("SimulationCellMaterial", [0.24, 0.27, 0.30], 0.05, 0.5)
        edge_index = 0
        for bits, start in corners.items():
            for axis in range(3):
                if bits[axis] == 0:
                    other = list(bits)
                    other[axis] = 1
                    _add_cylinder(start, corners[tuple(other)], 0.025, cell_material, f"CellEdge_{edge_index}")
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
        # OVITO's ortho_fov is a vertical half-height; force Blender's
        # orthographic frame to use the vertical dimension as its scale axis.
        camera_data.sensor_fit = "VERTICAL"
        camera_data.ortho_scale = float(payload["camera"]["ortho_scale"])
        distance = max(20.0, camera_data.ortho_scale * 2.5)
    else:
        camera_data.type = "PERSP"
        camera_data.lens = 55.0
        distance = max(20.0, max((Vector(a["position"]) - target).length for a in atoms) * 3.0)
    camera.location = target + camera_dir * distance
    camera.rotation_euler = rotation_matrix.to_euler()

    span = max(1.0, max((Vector(a["position"]) - target).length for a in atoms))
    area_size = max(4.0, span * 2.0)
    _add_area_light("Key softbox", target + Vector((span * 1.8, -span * 2.4, span * 2.8)), target, 1500.0, area_size)
    _add_area_light("Fill softbox", target + Vector((-span * 2.2, -span * 0.8, span * 0.5)), target, 650.0, area_size * 1.25)
    _add_area_light("Rim softbox", target + Vector((span * 0.4, span * 2.2, span * 1.8)), target, 1100.0, area_size)
    if scene.world is not None:
        scene.world.use_nodes = True
        background = scene.world.node_tree.nodes.get("Background")
        if background is not None:
            background.inputs["Color"].default_value = (0.78, 0.82, 0.88, 1.0)
            background.inputs["Strength"].default_value = 0.16
    bpy.ops.render.render(write_still=True)


if __name__ == "__main__":
    separator = sys.argv.index("--") if "--" in sys.argv else len(sys.argv)
    args = sys.argv[separator + 1:]
    if len(args) != 2:
        raise SystemExit("expected payload JSON path and output PNG path after --")
    render(args[0], args[1])
