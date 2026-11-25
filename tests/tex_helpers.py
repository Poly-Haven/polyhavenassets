"""Shared by test_tex_tree.py and test_tex_controls.py (not a test itself): links, renders, library sampling."""

import json
import os
import sys
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fixtures  # noqa: E402

RENDERS = fixtures.WORK / "renders"
SIZE = 16


def sock(sockets, identifier):
    """A socket by identifier (names are ambiguous on the Mix node)."""
    return next(s for s in sockets if s.identifier == identifier)


def link_set(material):
    """Every link as (from node, from socket, to node, to socket): the tree's wiring, comparable exactly."""
    return sorted(
        (l.from_node.name, l.from_socket.identifier, l.to_node.name, l.to_socket.identifier) for l in material.node_tree.links
    )


def node_names(material):
    return sorted(n.name for n in material.node_tree.nodes)


def snapshot(material):
    """Wiring plus every input default and node setting that a control could have changed."""
    values = []
    for node in material.node_tree.nodes:
        for socket in node.inputs:
            value = getattr(socket, "default_value", None)
            if value is not None:
                values.append((node.name, socket.identifier, tuple(value) if hasattr(value, "__len__") else value))
        if node.type == "TEX_IMAGE":
            values.append((node.name, "projection", node.projection))
        values.append((node.name, "custom", tuple(sorted(node.keys()))))
    return link_set(material), node_names(material), values, material.displacement_method


def engines():
    """(label, engine id) for Cycles and the EEVEE this build has."""
    scene = bpy.context.scene
    original = scene.render.engine
    eevee = None
    for candidate in ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE"):  # the id differs between 4.5 and 5.x
        try:
            scene.render.engine = candidate
            eevee = candidate
            break
        except TypeError:
            continue
    scene.render.engine = original
    return [("cycles", "CYCLES"), ("eevee", eevee)]


def stage(materials):
    """Camera, sun and one plane per material (at most 8), framed in one orthographic view. Returns the planes."""
    scene = bpy.context.scene
    for obj in list(bpy.data.objects):
        if obj.type in {"CAMERA", "LIGHT"}:
            bpy.data.objects.remove(obj)
    planes = []
    for i, material in enumerate(materials[:8]):
        bpy.ops.mesh.primitive_plane_add(size=0.9, location=((i % 4) - 1.5, 0.5 - (i // 4), 0))
        plane = bpy.context.active_object
        plane.data.materials.append(material)
        planes.append(plane)
    cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
    cam.data.type = "ORTHO"
    cam.data.ortho_scale = 4.2
    cam.location = (0, 0, 5)
    sun = bpy.data.objects.new("sun", bpy.data.lights.new("sun", "SUN"))
    sun.data.energy = 3
    for obj in (cam, sun):
        scene.collection.objects.link(obj)
    scene.camera = cam
    world = bpy.data.worlds.new("flat")
    world.color = (0.5, 0.5, 0.5)
    scene.world = world
    return planes


def render(engine, name="frame", samples=4):
    """Render a SIZE x SIZE frame with this engine; returns the pixels as a list of floats (0..1)."""
    scene = bpy.context.scene
    scene.render.engine = engine
    scene.render.resolution_x = scene.render.resolution_y = SIZE
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    if engine == "CYCLES":
        scene.cycles.device = "CPU"
        scene.cycles.samples = samples
        scene.cycles.use_denoising = False
        scene.cycles.seed = 1
    else:
        scene.eevee.taa_render_samples = samples
    RENDERS.mkdir(parents=True, exist_ok=True)
    path = RENDERS / f"{name}_{engine}.png"
    scene.render.filepath = str(path)
    if bpy.ops.render.render(write_still=True) != {"FINISHED"}:
        raise RuntimeError(f"render with {engine} did not finish")
    image = bpy.data.images.load(str(path), check_existing=False)
    try:
        pixels = list(image.pixels)
    finally:
        bpy.data.images.remove(image)
    return pixels


def library_assets(kind):
    """Slugs in the source library of this kind (1 texture, 2 model), sorted. [] if there is no library."""
    root = fixtures.SOURCE_LIBRARY
    out = []
    if not root.exists():
        return out
    for folder in sorted(root.iterdir()):
        info = folder / "info.json"
        if info.exists() and (folder / f"{folder.name}.blend").exists():
            try:
                if json.loads(info.read_text(encoding="utf-8")).get("type") == kind:
                    out.append(folder.name)
            except (OSError, ValueError):
                continue
    return out


def library_blend(slug):
    return fixtures.SOURCE_LIBRARY / slug / f"{slug}.blend"


def open_read_only(path):
    """Open a library blend without ever saving it (nothing here calls save)."""
    bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False)


def sample(items, n):
    """n items spread evenly across the sorted list (deterministic)."""
    if len(items) <= n:
        return list(items)
    return [items[int(i * len(items) / n)] for i in range(n)]


def new_tree(name="t"):
    """A bare material: Output <- Principled, nothing else. Returns (material, nodes, links, bsdf)."""
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    nodes.clear()
    out = nodes.new("ShaderNodeOutputMaterial")
    bsdf = nodes.new("ShaderNodeBsdfPrincipled")
    links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat, nodes, links, bsdf


def add_textured(nodes, links, bsdf, mappings=1):
    """UV -> Mapping(s) -> Image -> Base Color (one image per mapping)."""
    uv = nodes.new("ShaderNodeTexCoord")
    for _ in range(mappings):
        mapping = nodes.new("ShaderNodeMapping")
        image = nodes.new("ShaderNodeTexImage")
        links.new(uv.outputs["UV"], mapping.inputs["Vector"])
        links.new(mapping.outputs["Vector"], image.inputs["Vector"])
    links.new(image.outputs["Color"], bsdf.inputs["Base Color"])
    return mapping, image
