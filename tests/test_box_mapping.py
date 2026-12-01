"""Box mapping (WP5): UV / Box / World Box on a texture material, sized in metres, with a bump instead of the normal map.

The render tests put a cube (rotated, scaled 2 x 1 x 1) in front of an orthographic camera that looks straight at one
face at a time. A generated image holds a ramp (red along U, green along V) that wraps, so the slope of each channel
across the face is the texture's real size on screen: it must match the asset's real-world size within 1%, and a
streak (a channel that does not vary where it should) cannot go unnoticed. Cycles and EEVEE, Object and World box.
"""

import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bpy  # noqa: E402
import fixtures  # noqa: E402
import numpy as np  # noqa: E402
import tex_helpers as helpers  # noqa: E402
from fixtures import check  # noqa: E402
from mathutils import Euler, Matrix, Vector  # noqa: E402
from tex_helpers import add_textured, new_tree  # noqa: E402

RES = 192  # render size of the geometry tests
ORTHO = 3.0  # metres across the frame: 64 px per metre
PPM = RES / ORTHO
REAL_MM = 800.0  # the real size given to the test material
TOLERANCE = 0.01
INTERP = "Closest"  # EEVEE 5.x mip-filters a linear ramp by up to 1.2%; the measurement must not depend on that


def setup(*slugs):
    fixtures.setup_library(*slugs)
    fixtures.load_addon()
    fixtures.new_scene()
    return fixtures.addon_module("utils.tex_tree"), fixtures.addon_module("utils.tex_controls")


def close(a, b, eps=1e-5):
    return all(abs(x - y) <= eps for x, y in zip(a, b)) if hasattr(a, "__len__") else abs(a - b) <= eps


def blends(material):
    return sorted((n.name, n.projection, round(n.projection_blend, 6)) for n in material.node_tree.nodes if n.type == "TEX_IMAGE")


def mapping_values(material):
    return [(n.name, tuple(n.inputs["Scale"].default_value), tuple(n.inputs["Rotation"].default_value)) for n in material.node_tree.nodes if n.type == "MAPPING"]


def full_state(material):
    return helpers.snapshot(material), blends(material), mapping_values(material)


def bump_of(material):
    return next((n for n in material.node_tree.nodes if n.type == "BUMP"), None)


def normal_source(material):
    bsdf = next(n for n in material.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    links = bsdf.inputs["Normal"].links
    return links[0].from_node.type if links else None


# --- Structure ------------------------------------------------------------------------------------------------


def test_chain_and_images():
    t, c = setup()
    material, _ = fixtures.append_texture()
    nodes = material.node_tree.nodes
    info = t.analyse(material)
    check(info.projection == t.UV and not info.reasons, "texture: projection UV, every control available", str(info.reasons))
    check(c.get_value(material, t.PROJECTION) == t.UV, "get projection: UV")
    check(close(c.get_value(material, t.SIZE), 90.0) and close(c.get_value(material, t.BOX_BLEND), 0.2), "size and blend readable in UV (real width, default blend)")
    before = full_state(material)
    check(not c.set_value(material, t.SIZE, 2.0) and not c.set_value(material, t.BOX_BLEND, 0.5), "size and blend are refused in UV mode")
    check(not c.set_value(material, t.PROJECTION, t.UV) and not c.set_value(material, t.PROJECTION, "NOPE"), "UV to UV and an unknown value are no-ops")
    check(full_state(material) == before, "nothing changed yet")

    material["Real Scale (mm)"] = [800.0, 400.0]  # a 0.8 x 0.4 m asset
    check(c.set_value(material, t.PROJECTION, t.BOX), "set Box")
    info = t.analyse(material)
    check(info.projection == t.BOX and c.get_value(material, t.PROJECTION) == t.BOX, "analysis reads Box back")
    mapping, bsdf = info.mapping, info.bsdf
    mul = nodes["PH Box Multiply"]
    check(mapping.inputs["Vector"].links[0].from_node == mul and mul.operation == "MULTIPLY", "chain: Multiply -> Mapping.Vector")
    scale_node = nodes["PH Box Scale"]
    check(scale_node.attribute_type == "OBJECT" and scale_node.attribute_name == "scale" and helpers.sock(mul.inputs, "Vector_001").links[0].from_node == scale_node, "chain: Attribute(Object, scale) -> Multiply")
    coords = nodes["PH Box Coords"]
    check(coords.type == "TEX_COORD" and mul.inputs[0].links[0].from_socket.identifier == "Object" and "PH Box Transform" not in nodes, "Box: Texture Coordinate.Object -> Multiply, no transform")
    check(close(tuple(mapping.inputs["Scale"].default_value), (1 / 0.8, 1 / 0.8, 1 / 0.4)), "mapping scale = 1/W, 1/W, 1/H metres", str(tuple(mapping.inputs["Scale"].default_value)))
    check(close(c.get_value(material, t.SIZE), 0.8), "size reads the real width back", str(c.get_value(material, t.SIZE)))
    check(all(n.projection == "BOX" and close(n.projection_blend, 0.2) for n in nodes if n.type == "TEX_IMAGE"), "every image is Box with blend 0.2")
    check(all(n.parent is None for n in nodes if n.get(t.TAG) in t.BOX_ROLES), "box nodes are not parented to frames")
    check(all(n.get(t.VERSION_KEY) == 1 and n.label.endswith("(Poly Haven)") for n in nodes if n.get(t.TAG) in t.BOX_ROLES), "box nodes tagged, versioned and labelled")
    bump = bump_of(material)
    check(bump is not None and bump.get(t.TAG) == t.ROLE_BOX_BUMP and normal_source(material) == "BUMP", "BSDF Normal is fed by the bump")
    check(bump.inputs["Height"].links[0].from_node == info.disp_image, "bump height = the displacement image")
    check(not info.normal_maps[0].outputs[0].is_linked and info.normal_maps[0].get(t.KEY_LINK_TO), "normal map unlinked and remembers its socket")
    check(info.surface_mode() == t.BOTH and info.surface_modes() == [t.NORMAL, t.BOTH, t.DISPLACEMENT], "surface modes unchanged by box mode")
    check(info.reason(t.TILING) == t.REASON_BOX and info.reason(t.ROTATION) == t.REASON_BOX, "tiling and rotation unavailable in box mode")
    check(info.available(t.SIZE) and info.available(t.BOX_BLEND) and info.available(t.NORMAL_STRENGTH) and info.available(t.DISPLACEMENT_SCALE), "size, blend, normal strength and displacement available")
    check(c.is_modified(material), "modified")

    check(c.set_value(material, t.SIZE, 0.4), "set size")
    check(close(tuple(mapping.inputs["Scale"].default_value), (2.5, 2.5, 5.0)) and close(c.get_value(material, t.SIZE), 0.4), "size 0.4 m: scale 2.5, 2.5, 5 (aspect kept)")
    check(c.set_value(material, t.BOX_BLEND, 0.7) and all(close(n.projection_blend, 0.7) for n in nodes if n.type == "TEX_IMAGE") and close(c.get_value(material, t.BOX_BLEND), 0.7), "set blend on every image")
    c.set_value(material, t.SIZE, 99999.0)
    c.set_value(material, t.BOX_BLEND, 5.0)
    check(close(c.get_value(material, t.SIZE), 1000.0, 1e-3) and close(c.get_value(material, t.BOX_BLEND), 1.0), "size and blend are clamped")
    check(not c.set_value(material, t.PROJECTION, t.BOX), "Box to Box is a no-op")

    # World: only the coordinate source changes
    size, blend = c.get_value(material, t.SIZE), c.get_value(material, t.BOX_BLEND)
    kept = {n.name for n in nodes if n.name in ("PH Box Multiply", "PH Box Scale", "PH Box Bump")}
    check(c.set_value(material, t.PROJECTION, t.WORLD_BOX), "set World Box")
    info = t.analyse(material)
    check(info.projection == t.WORLD_BOX, "analysis reads World Box back")
    geo, transform, mul = nodes["PH Box Coords"], nodes["PH Box Transform"], nodes["PH Box Multiply"]
    check(geo.type == "NEW_GEOMETRY" and transform.type == "VECT_TRANSFORM" and (transform.vector_type, transform.convert_from, transform.convert_to) == ("VECTOR", "WORLD", "OBJECT"), "World: Geometry -> Vector Transform (vector, world to object)")
    check(transform.inputs["Vector"].links[0].from_socket.identifier == "Position" and mul.inputs[0].links[0].from_node == transform, "World: Position -> transform -> Multiply")
    check(kept <= {n.name for n in nodes} and close(c.get_value(material, t.SIZE), size) and close(c.get_value(material, t.BOX_BLEND), blend), "Object to World keeps the rest, size and blend")
    check(len([n for n in nodes if n.get(t.TAG) == t.ROLE_BOX_COORDS]) == 1 and len([n for n in nodes if n.name.startswith("PH Box Coords")]) == 1, "no duplicate coordinate nodes")
    check(c.set_value(material, t.PROJECTION, t.BOX) and "PH Box Transform" not in nodes and nodes["PH Box Coords"].type == "TEX_COORD", "World back to Box removes the transform")
    check(len(helpers.link_set(material)) == len(set(helpers.link_set(material))), "no duplicate links")


def round_trip(t, c, material, label):
    before = full_state(material)
    original_links = helpers.link_set(material)
    c.set_value(material, t.PROJECTION, t.BOX)
    c.set_value(material, t.PROJECTION, t.WORLD_BOX)
    c.set_value(material, t.PROJECTION, t.BOX)
    check(c.set_value(material, t.PROJECTION, t.UV), f"{label}: back to UV")
    check(helpers.link_set(material) == original_links, f"{label}: UV -> Box -> World Box -> UV restores the link set exactly")
    after = full_state(material)
    check(after == before, f"{label}: nodes, values, custom properties, Mapping and image projections restored exactly", str([a for a, b in zip(after, before) if a != b][:1])[:300])
    return before


def test_round_trip():
    t, c = setup()
    material, _ = fixtures.append_texture()
    round_trip(t, c, material, "as imported")
    # a UV tree the user has already changed keeps those changes
    c.set_value(material, t.TILING, 3.0)
    c.set_value(material, t.ROTATION, 0.5)
    c.set_value(material, t.NORMAL_STRENGTH, 2.0)
    c.set_value(material, t.DISPLACEMENT_SCALE, 0.07)
    round_trip(t, c, material, "tiling 3, rotation 0.5")
    check(close(c.get_value(material, t.TILING), 3.0) and close(c.get_value(material, t.ROTATION), 0.5), "tiling and rotation come back")
    # every starting surface mode comes back as it was
    for mode in (t.NORMAL, t.DISPLACEMENT, t.BOTH):
        c.set_value(material, t.SURFACE_MODE, mode)
        round_trip(t, c, material, f"mode {mode}")
        check(c.get_value(material, t.SURFACE_MODE) == mode, f"mode {mode} reads back after the round trip")
    # colour adjustments are untouched by box mode
    c.set_value(material, t.BRIGHTNESS, 1.5)
    c.set_value(material, t.TINT, (1.0, 0.5, 0.25))
    c.set_value(material, t.ROUGHNESS, 0.5)
    round_trip(t, c, material, "with colour adjustments")
    # a mode chosen in box mode survives the trip back
    c.set_value(material, t.SURFACE_MODE, t.BOTH)
    c.set_value(material, t.PROJECTION, t.BOX)
    check(c.set_value(material, t.SURFACE_MODE, t.DISPLACEMENT) and normal_source(material) is None, "box: displacement only unlinks the bump")
    check(c.set_value(material, t.SURFACE_MODE, t.NORMAL) and normal_source(material) == "BUMP", "box: normal only links the bump")
    check(c.set_value(material, t.SURFACE_MODE, t.DISPLACEMENT), "box: displacement only again")
    c.set_value(material, t.PROJECTION, t.UV)
    check(c.get_value(material, t.SURFACE_MODE) == t.DISPLACEMENT and normal_source(material) is None and bump_of(material) is None, "UV: displacement only, bump gone, normal map still unlinked")
    c.set_value(material, t.SURFACE_MODE, t.NORMAL)
    c.set_value(material, t.PROJECTION, t.WORLD_BOX)
    c.set_value(material, t.SURFACE_MODE, t.BOTH)
    c.set_value(material, t.PROJECTION, t.UV)
    check(c.get_value(material, t.SURFACE_MODE) == t.BOTH and normal_source(material) == "NORMAL_MAP", "UV: both, the normal map is linked again")


def test_reset_from_box():
    t, c = setup()
    material, _ = fixtures.append_texture()
    before = full_state(material)
    c.set_value(material, t.TILING, 3.0)
    c.set_value(material, t.PROJECTION, t.WORLD_BOX)
    c.set_value(material, t.SIZE, 1.5)
    c.set_value(material, t.BOX_BLEND, 0.9)
    c.set_value(material, t.SURFACE_MODE, t.DISPLACEMENT)
    c.set_value(material, t.NORMAL_STRENGTH, 2.0)
    c.set_value(material, t.DISPLACEMENT_SCALE, 0.07)
    c.set_value(material, t.BRIGHTNESS, 1.5)
    check(c.reset(material), "reset reports a change")
    check(full_state(material) == before, "reset from World Box restores the imported tree exactly")
    check(not c.is_modified(material) and not c.reset(material), "second reset is a no-op")
    check(t.analyse(material).projection == t.UV and not t.analyse(material).reasons, "back to UV, everything available")
    c.set_value(material, t.PROJECTION, t.BOX)
    c.reset(material)
    check(full_state(material) == before, "reset from Box restores it too")


def test_normal_strength_and_bump():
    t, c = setup()
    material, _ = fixtures.append_texture()
    c.set_value(material, t.NORMAL_STRENGTH, 0.5)
    c.set_value(material, t.DISPLACEMENT_SCALE, 0.05)
    c.set_value(material, t.PROJECTION, t.BOX)
    bump = bump_of(material)
    check(close(bump.inputs["Strength"].default_value, 0.5) and close(bump.inputs["Distance"].default_value, 0.05), "bump starts from the normal strength and displacement scale")
    check(close(c.get_value(material, t.NORMAL_STRENGTH), 0.5), "normal strength reads the same in box mode")
    check(c.set_value(material, t.NORMAL_STRENGTH, 2.5) and close(bump.inputs["Strength"].default_value, 2.5), "box: normal strength drives the bump strength")
    check(c.set_value(material, t.DISPLACEMENT_SCALE, 0.2) and close(bump.inputs["Distance"].default_value, 0.2), "box: displacement scale drives the bump distance")
    c.set_value(material, t.PROJECTION, t.WORLD_BOX)
    check(close(bump_of(material).inputs["Strength"].default_value, 2.5), "the bump follows into World Box")
    c.set_value(material, t.NORMAL_STRENGTH, 0.0)
    check(close(bump_of(material).inputs["Strength"].default_value, 0.0), "strength 0 is allowed")
    c.set_value(material, t.NORMAL_STRENGTH, 1.75)
    c.set_value(material, t.PROJECTION, t.UV)
    normal = t.analyse(material).normal_map
    check(bump_of(material) is None and normal.type == "NORMAL_MAP" and close(normal.inputs["Strength"].default_value, 1.75), "UV: the normal map has the strength set in box mode")
    check(close(c.get_value(material, t.NORMAL_STRENGTH), 1.75), "normal strength reads 1.75 in UV")


def synthetic_height(slug="h", with_normal=True, with_height=True, real=(800, 800)):
    """UV -> Mapping -> images; optional Normal Map and Displacement from a height image."""
    mat, nodes, links, bsdf = new_tree(slug)
    mapping, image = add_textured(nodes, links, bsdf)
    if real:
        mat["Real Scale (mm)"] = list(real)
    out = next(n for n in nodes if n.type == "OUTPUT_MATERIAL")
    if with_height:
        disp = nodes.new("ShaderNodeDisplacement")
        links.new(image.outputs["Color"], disp.inputs["Height"])
        links.new(disp.outputs["Displacement"], out.inputs["Displacement"])
    if with_normal:
        nm = nodes.new("ShaderNodeNormalMap")
        links.new(image.outputs["Color"], nm.inputs["Color"])
        links.new(nm.outputs["Normal"], bsdf.inputs["Normal"])
    return mat


def test_no_height_map():
    t, c = setup()
    mat = synthetic_height("noheight", with_normal=True, with_height=False)
    check(t.analyse(mat).available(t.PROJECTION), "normal map but no height map: projection available")
    before = full_state(mat)
    check(c.set_value(mat, t.PROJECTION, t.BOX), "switch to Box")
    info = t.analyse(mat)
    check(bump_of(mat) is None and normal_source(mat) is None, "no bump and no normal map: no normal detail")
    check(info.reason(t.NORMAL_STRENGTH) == t.REASON_BOX_NO_HEIGHT, "the note: no height map, box mapping loses normal detail", info.reason(t.NORMAL_STRENGTH))
    check(not c.set_value(mat, t.NORMAL_STRENGTH, 2.0) and info.reason(t.SURFACE_MODE) == t.REASON_NO_DETAIL, "normal strength and surface mode unavailable")
    check(info.projection == t.BOX and info.available(t.SIZE) and info.available(t.BOX_BLEND), "size and blend work")
    check(c.set_value(mat, t.PROJECTION, t.WORLD_BOX) and c.set_value(mat, t.PROJECTION, t.UV), "World Box and back")
    check(full_state(mat) == before and normal_source(mat) == "NORMAL_MAP", "back in UV: the normal map is linked again, tree identical")
    # no normal map at all
    mat = synthetic_height("nonormal", with_normal=False, with_height=True)
    before = full_state(mat)
    c.set_value(mat, t.PROJECTION, t.BOX)
    check(bump_of(mat) is None and t.analyse(mat).reason(t.NORMAL_STRENGTH) == t.REASON_NO_NORMAL, "no normal map: no bump invented")
    c.set_value(mat, t.PROJECTION, t.UV)
    check(full_state(mat) == before, "no normal map: round trip exact")
    # a height map but displacement unlinked from the output (normal only): bump still built
    mat = synthetic_height("normalonly")
    c.set_value(mat, t.SURFACE_MODE, t.NORMAL)
    before = full_state(mat)
    c.set_value(mat, t.PROJECTION, t.BOX)
    check(bump_of(mat) is not None and normal_source(mat) == "BUMP" and c.get_value(mat, t.SURFACE_MODE) == t.NORMAL, "normal-only mode: the bump is linked")
    c.set_value(mat, t.PROJECTION, t.UV)
    check(full_state(mat) == before, "normal-only mode: round trip exact")
    # no real size: box works at 1 m, size is unavailable
    mat = synthetic_height("norealsize", real=None)
    info = t.analyse(mat)
    check(info.reason(t.SIZE) == t.REASON_NO_REAL_SCALE and info.available(t.PROJECTION) and info.available(t.BOX_BLEND), "no Real Scale: only size unavailable")
    before = full_state(mat)
    check(c.set_value(mat, t.PROJECTION, t.BOX) and close(t.analyse(mat).mapping.inputs["Scale"].default_value[0], 1.0), "box at 1 m")
    check(not c.set_value(mat, t.SIZE, 2.0) and c.get_value(mat, t.SIZE) is None, "size refused")
    c.set_value(mat, t.PROJECTION, t.UV)
    check(full_state(mat) == before, "no Real Scale: round trip exact")


def test_not_as_expected():
    t, c = setup()
    controls = (t.PROJECTION, t.SIZE, t.BOX_BLEND)

    def untouched(mat, label, reason):
        info = t.analyse(mat)
        before = full_state(mat)
        got = [info.reason(x) for x in controls]
        check(all(r == reason for r in got) or (reason == t.REASON_HAND_EDITED and got[0] == reason), f"{label}: reported unavailable ({reason})", str(got))
        attempts = [c.set_value(mat, t.PROJECTION, p) for p in (t.BOX, t.WORLD_BOX, t.UV)]
        attempts += [c.set_value(mat, t.SIZE, 2.0), c.set_value(mat, t.BOX_BLEND, 0.5)]
        check(not any(attempts) and c.get_value(mat, t.PROJECTION) is None, f"{label}: every setter refuses and the getter says unavailable", str(attempts))
        check(full_state(mat) == before, f"{label}: the tree is left untouched")

    mat, nodes, links, bsdf = new_tree("nomap")
    untouched(mat, "no Mapping", t.REASON_NO_MAPPING)
    mat, nodes, links, bsdf = new_tree("dup")
    add_textured(nodes, links, bsdf, mappings=2)
    untouched(mat, "two Mappings", t.REASON_NO_MAPPING)
    mat, nodes, links, bsdf = new_tree("gen")
    mapping, image = add_textured(nodes, links, bsdf)
    nodes.remove(next(n for n in nodes if n.type == "TEX_COORD"))
    gen = nodes.new("ShaderNodeTexCoord")
    links.new(gen.outputs["Generated"], mapping.inputs["Vector"])
    untouched(mat, "Mapping fed by Generated", t.REASON_NO_UV)
    mat, nodes, links, bsdf = new_tree("unfed")
    mapping, image = add_textured(nodes, links, bsdf)
    nodes.remove(next(n for n in nodes if n.type == "TEX_COORD"))
    untouched(mat, "Mapping with no input", t.REASON_NO_UV)
    mat, nodes, links, bsdf = new_tree("byhand")
    mapping, image = add_textured(nodes, links, bsdf)
    image.projection = "BOX"
    untouched(mat, "Box projection set by hand", t.REASON_HAND_EDITED)
    check(t.analyse(mat).reason(t.TILING) == t.REASON_BOX, "box by hand: tiling still reports box")
    mat = synthetic_height("muted")
    next(l for l in mat.node_tree.links if l.to_socket.name == "Vector" and l.from_node.type == "TEX_COORD").is_muted = True
    untouched(mat, "muted UV link", t.REASON_NO_UV)

    # A chain this module built and the user then edited
    def boxed(name):
        m = synthetic_height(name)
        c.set_value(m, t.PROJECTION, t.BOX)
        return m

    def edit(label, change, world=False):
        m = boxed(label)
        if world:
            c.set_value(m, t.PROJECTION, t.WORLD_BOX)
        change(m, m.node_tree.nodes, m.node_tree.links)
        untouched(m, f"box edited by hand ({label})", t.REASON_HAND_EDITED)

    edit("uv link restored", lambda m, n, l: l.new(next(x for x in n if x.type == "TEX_COORD" and x.name != "PH Box Coords").outputs["UV"], n["Mapping"].inputs["Vector"]))
    edit("multiply unlinked", lambda m, n, l: l.remove(n["PH Box Multiply"].inputs[0].links[0]))
    edit("scale attribute renamed", lambda m, n, l: setattr(n["PH Box Scale"], "attribute_name", "location"))
    edit("operation changed", lambda m, n, l: setattr(n["PH Box Multiply"], "operation", "ADD"))
    edit("image set back to flat", lambda m, n, l: setattr(next(x for x in n if x.type == "TEX_IMAGE"), "projection", "FLAT"))
    edit("bump height cut", lambda m, n, l: l.remove(n["PH Box Bump"].inputs["Height"].links[0]))
    edit("transform direction changed", lambda m, n, l: setattr(n["PH Box Transform"], "vector_type", "POINT"), world=True)
    edit("transform unlinked", lambda m, n, l: l.remove(n["PH Box Transform"].inputs["Vector"].links[0]), world=True)
    # the user relinks the bump away from the BSDF Normal and puts something else there: surface mode edited by hand
    m = boxed("normaltaken")
    bsdf = next(x for x in m.node_tree.nodes if x.type == "BSDF_PRINCIPLED")
    c.set_value(m, t.SURFACE_MODE, t.DISPLACEMENT)
    m.node_tree.links.new(m.node_tree.nodes.new("ShaderNodeBump").outputs["Normal"], bsdf.inputs["Normal"])
    info = t.analyse(m)
    check(info.reason(t.SURFACE_MODE) == t.REASON_HAND_EDITED and info.projection == t.BOX, "box: normal socket taken by hand disables only the surface mode")

    # linked data: every box control refuses with the reason
    blend = fixtures.asset_dir(fixtures.TEXTURE) / f"{fixtures.TEXTURE}.blend"
    with bpy.data.libraries.load(str(blend), link=True) as (src, dst):
        dst.materials = [fixtures.TEXTURE]
    linked = next(m for m in bpy.data.materials if m.library is not None)
    check(all(t.analyse(linked).reason(x) == t.REASON_LINKED for x in controls), "linked material: box controls report the reason")
    check(not c.set_value(linked, t.PROJECTION, t.BOX), "linked material: refused")


def test_resolution_switch():
    t, c = setup()
    fixtures.add_resolution(fixtures.TEXTURE, "2k")
    material, _ = fixtures.append_texture()
    c.set_value(material, t.PROJECTION, t.WORLD_BOX)
    c.set_value(material, t.SIZE, 60.0)
    c.set_value(material, t.BOX_BLEND, 0.35)
    c.set_value(material, t.NORMAL_STRENGTH, 1.5)
    nodes_before, links_before, blend_before = helpers.node_names(material), helpers.link_set(material), blends(material)
    with bpy.context.temp_override(material=material):
        bpy.ops.pha.resolution_switch(res="2k", asset_id=fixtures.TEXTURE)
    images = {n.image.filepath for n in material.node_tree.nodes if getattr(n, "image", None)}
    check(images and all("_2k." in p for p in images), "resolution switched to 2k", str(images))
    check(helpers.node_names(material) == nodes_before and helpers.link_set(material) == links_before, "nodes and links untouched by the switch")
    check(blends(material) == blend_before and all(b[1] == "BOX" for b in blend_before), "images stay Box with their blend")
    info = t.analyse(material)
    check(info.projection == t.WORLD_BOX and close(c.get_value(material, t.SIZE), 60.0) and close(c.get_value(material, t.BOX_BLEND), 0.35), "projection, size and blend read back")
    check(close(bump_of(material).inputs["Strength"].default_value, 1.5) and normal_source(material) == "BUMP", "the bump survives")
    c.set_value(material, t.PROJECTION, t.UV)
    check(all(n.projection == "FLAT" for n in material.node_tree.nodes if n.type == "TEX_IMAGE"), "and UV can still be restored")


def test_scale_fix_refuses_in_box_mode():
    t, c = setup()
    material, obj = fixtures.append_texture()
    fixtures.select(obj)

    def run():
        with bpy.context.temp_override(material=material, object=obj, active_object=obj):
            return bpy.ops.pha.tex_scale_fix()

    c.set_value(material, t.PROJECTION, t.BOX)
    c.set_value(material, t.SIZE, 12.0)
    before = full_state(material)
    try:
        result = run()
        refused = result == {"CANCELLED"}
    except RuntimeError as exc:  # report({"ERROR"}) raises from bpy.ops when called from a script
        refused = "Box mapping" in str(exc)
    check(refused, "Fix Texture Scale refuses in box mode with a message")
    check(full_state(material) == before, "and changes nothing")
    c.set_value(material, t.PROJECTION, t.UV)
    check(run() == {"FINISHED"}, "in UV mode it still works")


# --- Renders --------------------------------------------------------------------------------------------------


def make_ramp():
    """256 x 256 float image: red = U ramp, green = V ramp (pixel centres), Non-Color, so it renders as is."""
    n = 256
    ramp = bpy.data.images.new("ramp", n, n, float_buffer=True)
    ramp.colorspace_settings.name = "Non-Color"
    u = (np.arange(n) + 0.5) / n
    pixels = np.zeros((n, n, 4), dtype=np.float32)
    pixels[:, :, 0] = u[None, :]
    pixels[:, :, 1] = u[:, None]
    pixels[:, :, 3] = 1.0
    ramp.pixels.foreach_set(pixels.ravel())
    ramp.pack()
    return ramp


def emissive(material, ramp):
    """Show the ramp: every image node uses it, and it also drives the BSDF's emission (the world is black)."""
    bsdf = next(n for n in material.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    images = [n for n in material.node_tree.nodes if n.type == "TEX_IMAGE"]
    for node in images:
        node.image = ramp
        node.interpolation = INTERP
        node.extension = "REPEAT"
    bsdf.inputs["Base Color"].default_value = (0, 0, 0, 1)
    for link in list(bsdf.inputs["Base Color"].links):
        material.node_tree.links.remove(link)
    material.node_tree.links.new(images[0].outputs["Color"], bsdf.inputs["Emission Color"])
    bsdf.inputs["Emission Strength"].default_value = 1.0


def face_scene(material, rotation, scale=(2.0, 1.0, 1.0), location=(0.0, 0.0, 0.0)):
    """A 1 m cube with this material, rotation and scale (a face of it is looked at head-on), a black world, a camera."""
    scene = bpy.context.scene
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj)
    bpy.ops.mesh.primitive_cube_add(size=1.0)
    cube = bpy.context.active_object
    cube.data.materials.append(material)
    cube.rotation_euler = Euler(rotation)
    cube.scale = scale
    cube.location = location
    cam = bpy.data.objects.new("cam", bpy.data.cameras.new("cam"))
    cam.data.type = "ORTHO"
    cam.data.ortho_scale = ORTHO
    cam.data.clip_end = 50
    scene.collection.objects.link(cam)
    scene.camera = cam
    world = bpy.data.worlds.new("black")
    world.color = (0, 0, 0)
    scene.world = world
    scene.render.film_transparent = True
    return cube, cam


def look_at_face(cube, cam, axis, up):
    """Put the camera in front of the cube's face with this local normal, `up` being the local axis that is up on screen."""
    rot = Euler(cube.rotation_euler).to_matrix()
    normal, up_axis = rot @ Vector(axis), rot @ Vector(up)
    right = (-normal).cross(up_axis)
    cam.matrix_world = Matrix(
        [[right.x, up_axis.x, normal.x, cube.location.x + normal.x * 6], [right.y, up_axis.y, normal.y, cube.location.y + normal.y * 6], [right.z, up_axis.z, normal.z, cube.location.z + normal.z * 6], [0, 0, 0, 1]]
    )
    bpy.context.view_layer.update()


def render_exr(engine, name):
    """Render the scene to a float image; returns an (RES, RES, 4) array, row 0 at the bottom."""
    scene = bpy.context.scene
    scene.render.engine = engine
    scene.render.resolution_x = scene.render.resolution_y = RES
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "OPEN_EXR"
    scene.render.image_settings.color_depth = "32"
    scene.render.image_settings.color_mode = "RGBA"
    if engine == "CYCLES":
        scene.cycles.device = "CPU"
        scene.cycles.samples = 16
        scene.cycles.use_denoising = False
        scene.cycles.use_adaptive_sampling = False
        scene.cycles.seed = 1
    else:
        scene.eevee.taa_render_samples = 16
    helpers.RENDERS.mkdir(parents=True, exist_ok=True)
    path = helpers.RENDERS / f"{name}_{engine}.exr"
    scene.render.filepath = str(path)
    if bpy.ops.render.render(write_still=True) != {"FINISHED"}:
        raise RuntimeError(f"render with {engine} did not finish")
    image = bpy.data.images.load(str(path), check_existing=False)
    try:
        pixels = np.array(image.pixels[:], dtype=np.float64).reshape(RES, RES, 4)
    finally:
        bpy.data.images.remove(image)
    return pixels


def line_slope(values, alpha):
    """Absolute slope (value per pixel) of a wrapping ramp along one line of pixels, over the pixels of the face.
    The line is cut at every wrap (and at the antialiased pixel on it) and a line is fitted to each long piece."""
    inside = np.where(alpha > 0.99)[0]
    if len(inside) < 20:
        return None
    v = values[inside[3] : inside[-3] + 1]
    d = np.diff(v)
    cuts = np.where(np.abs(d) > 0.15)[0] + 1
    pieces = np.split(np.arange(len(v)), cuts)
    slopes, weights = [], []
    for piece in pieces:
        piece = piece[3:-3]  # the film filter blurs a few pixels either side of a wrap
        if len(piece) >= 8:
            slopes.append(np.polyfit(piece, v[piece], 1)[0])
            weights.append(len(piece))
    if not slopes:
        return 0.0
    return abs(float(np.average(slopes, weights=weights)))


def face_slopes(pixels, top):
    """(U slope along the screen's horizontal, V slope along the vertical, U along the vertical, V along the
    horizontal), per pixel, across the middle of the face. U is red and V green, except on the top and bottom faces,
    where Blender's box projection uses (y, x): there red runs vertically."""
    mid = RES // 2
    row, col = pixels[mid, :, :], pixels[:, mid, :]
    red_h, green_v = line_slope(row[:, 0], row[:, 3]), line_slope(col[:, 1], col[:, 3])
    red_v, green_h = line_slope(col[:, 0], col[:, 3]), line_slope(row[:, 1], row[:, 3])
    return (green_h, red_v, green_v, red_h) if top else (red_h, green_v, red_v, green_h)


FACES = {  # local normal, local up on screen: U runs along the screen's horizontal, V along its vertical
    "+X": ((1, 0, 0), (0, 0, 1)),
    "-X": ((-1, 0, 0), (0, 0, 1)),
    "+Y": ((0, 1, 0), (0, 0, 1)),
    "-Y": ((0, -1, 0), (0, 0, 1)),
    "+Z": ((0, 0, 1), (0, 1, 0)),
    "-Z": ((0, 0, -1), (0, 1, 0)),
}


def measure(label, engine, material, rotation, faces, width, height, results, scale=(2.0, 1.0, 1.0)):
    """Look at each face head-on. Expected: red slope 1/(width*PPM) per pixel; green 1/(height*PPM) on the four
    walls and 1/(width*PPM) on the top and bottom (the Z scale is 1/H, the Y scale 1/W); the other channel is flat."""
    cube, cam = face_scene(material, rotation, scale)
    worst = 0.0
    for face in faces:
        axis, up = FACES[face]
        look_at_face(cube, cam, axis, up)
        red_h, green_v, red_v, green_h = face_slopes(render_exr(engine, "face"), face[1] == "Z")
        want_u = 1.0 / (width * PPM)
        want_v = 1.0 / ((width if face[1] == "Z" else height) * PPM)
        if None in (red_h, green_v):
            results.append(f"{label} {face}: face not visible")
            continue
        err_u, err_v = abs(red_h / want_u - 1), abs(green_v / want_v - 1)
        flat = max(red_v / want_u, green_h / want_v)
        worst = max(worst, err_u, err_v)
        if err_u > TOLERANCE or err_v > TOLERANCE or flat > 0.1:
            results.append(f"{label} {face}: u {red_h / want_u:.4f} v {green_v / want_v:.4f} of expected, cross {flat:.3f}")
    return worst


def test_render_size_and_streaks():
    t, c = setup()
    worst_all = {}
    problems = []
    cases = (
        ("rot 90", (math.radians(90), 0.0, 0.0), list(FACES)),
        ("rot odd", (math.radians(37), math.radians(-23), math.radians(61)), ["+X", "+Y", "+Z", "-Z"]),
    )
    for label, engine in helpers.engines():
        for projection in (t.BOX, t.WORLD_BOX):
            for case, rotation, faces in cases:
                fixtures.new_scene()
                material, _ = fixtures.append_texture()
                material["Real Scale (mm)"] = [REAL_MM, REAL_MM]
                emissive(material, make_ramp())
                c.set_value(material, t.SURFACE_MODE, t.NORMAL)  # no displacement: the ramp would push the cube's corners around
                c.set_value(material, t.PROJECTION, projection)
                check(c.get_value(material, t.PROJECTION) == projection, f"{label} {projection} {case}: set")
                worst = measure(f"{label} {projection} {case}", engine, material, rotation, faces, REAL_MM / 1000, REAL_MM / 1000, problems)
                worst_all[(label, projection, case)] = worst
    print("MEASURED worst size error per case: " + "; ".join(f"{'/'.join(k)} {v * 100:.3f}%" for k, v in worst_all.items()))
    check(not problems, "rotated, non-uniformly scaled cube: projected size matches the real size within 1% and no streaks, Cycles + EEVEE, Box + World Box", "; ".join(problems[:6]))
    check(max(worst_all.values()) <= TOLERANCE, f"worst size error {max(worst_all.values()) * 100:.3f}% <= 1%")


def test_render_size_control_and_aspect():
    t, c = setup()
    problems = []
    for label, engine in helpers.engines():
        fixtures.new_scene()
        material, _ = fixtures.append_texture()
        material["Real Scale (mm)"] = [1000.0, 500.0]  # not square: the walls show 1 m x 0.5 m
        emissive(material, make_ramp())
        c.set_value(material, t.SURFACE_MODE, t.NORMAL)  # no displacement: the ramp would push the cube's corners around
        c.set_value(material, t.PROJECTION, t.BOX)
        measure(f"{label} 1 x 0.5 m", engine, material, (math.radians(90), 0, math.radians(30)), ["+X", "+Y", "-X", "+Z"], 1.0, 0.5, problems)
        c.set_value(material, t.SIZE, 0.5)  # the Size control: now 0.5 x 0.25 m
        measure(f"{label} size 0.5", engine, material, (math.radians(90), 0, math.radians(30)), ["+X", "+Y"], 0.5, 0.25, problems)
        c.set_value(material, t.PROJECTION, t.WORLD_BOX)
        measure(f"{label} world size 0.5", engine, material, (math.radians(90), 0, math.radians(30)), ["+X", "+Y"], 0.5, 0.25, problems)
    check(not problems, "non-square asset and the Size control: 1% on the walls, Cycles + EEVEE", "; ".join(problems[:6]))


def test_render_negative_control():
    """The measurement can fail: world Position straight into the box projection streaks on a rotated cube."""
    t, c = setup()
    material, _ = fixtures.append_texture()
    material["Real Scale (mm)"] = [REAL_MM, REAL_MM]
    emissive(material, make_ramp())
    c.set_value(material, t.SURFACE_MODE, t.NORMAL)  # no displacement: the ramp would push the cube's corners around
    c.set_value(material, t.PROJECTION, t.WORLD_BOX)
    nodes, links = material.node_tree.nodes, material.node_tree.links
    links.new(nodes["PH Box Coords"].outputs["Position"], nodes["PH Box Multiply"].inputs[0])  # skip the transform
    problems = []
    for label, engine in helpers.engines():
        measure(f"naive {label}", engine, material, (math.radians(90), 0.0, 0.0), ["+X", "+Y", "+Z", "-Z"], REAL_MM / 1000, REAL_MM / 1000, problems)
    check(len(problems) >= 2, "negative control: naive world Position is caught by the same measurement", str(problems))


def test_render_anchoring():
    """Box sticks to the object; World Box stays put in the world while the object moves."""
    t, c = setup()
    result = {}
    for projection in (t.BOX, t.WORLD_BOX):
        for label, engine in helpers.engines():
            fixtures.new_scene()
            material, _ = fixtures.append_texture()
            material["Real Scale (mm)"] = [REAL_MM, REAL_MM]
            emissive(material, make_ramp())
            c.set_value(material, t.SURFACE_MODE, t.NORMAL)  # no displacement: the ramp would push the cube's corners around
            c.set_value(material, t.PROJECTION, projection)
            cube, cam = face_scene(material, (0, 0, 0), (2.0, 2.0, 1.0))
            look_at_face(cube, cam, (0, 0, 1), (0, 1, 0))
            first = render_exr(engine, "anchor_a")
            cube.location = (0.3, 0.2, 0.0)
            look_at_face(cube, cam, (0, 0, 1), (0, 1, 0))
            cam.location = (0.0, 0.0, 6.0)  # the camera stays where it was
            cam.rotation_euler = Euler((0, 0, 0))
            bpy.context.view_layer.update()
            second = render_exr(engine, "anchor_b")
            inner = slice(RES // 2 - 25, RES // 2 + 25)
            both = (first[inner, inner, 3] > 0.99) & (second[inner, inner, 3] > 0.99)
            diff = np.abs(first[inner, inner, :2] - second[inner, inner, :2])[both]
            wrap = diff > 0.5  # a texel that wrapped between the two renders is not a difference in phase
            result[(projection, label)] = float(np.median(diff[~wrap])) if (~wrap).any() else 1.0
    print("MEASURED median phase change when the cube moves 0.3 x 0.2 m: " + str({"/".join(k): round(v, 4) for k, v in result.items()}))
    check(all(v < 0.01 for k, v in result.items() if k[0] == t.WORLD_BOX), "World Box: the texture stays put when the object moves", str(result))
    check(all(v > 0.1 for k, v in result.items() if k[0] == t.BOX), "Box: the texture moves with the object", str(result))


def test_render_surface_modes():
    t, c = setup()
    material, _ = fixtures.append_texture()
    helpers.stage([material])
    bpy.context.scene.objects[0].rotation_euler = Euler((math.radians(50), 0, math.radians(20)))
    sun = bpy.data.objects["sun"]
    sun.rotation_euler = Euler((math.radians(55), 0, math.radians(30)))
    c.set_value(material, t.NORMAL_STRENGTH, 10.0)
    c.set_value(material, t.DISPLACEMENT_SCALE, 0.5)
    problems, seen = [], {}
    for projection in (t.BOX, t.WORLD_BOX):
        c.set_value(material, t.PROJECTION, projection)
        for mode in (t.NORMAL, t.BOTH, t.DISPLACEMENT):
            c.set_value(material, t.SURFACE_MODE, mode)
            for label, engine in helpers.engines():
                try:
                    pixels = helpers.render(engine, f"box_{projection}_{mode}")
                except Exception as exc:
                    problems.append(f"{projection} {mode} {label}: {exc}")
                    continue
                if not pixels or any(p != p or p < 0 or p > 1 for p in pixels) or len(set(pixels)) < 8:
                    problems.append(f"{projection} {mode} {label}: bad pixels")
                seen[(projection, mode, label)] = pixels
        c.set_value(material, t.PROJECTION, t.UV)
    check(not problems, "every surface detail mode renders in Box and World Box, Cycles + EEVEE", "; ".join(problems[:4]))
    for projection in (t.BOX, t.WORLD_BOX):
        for _, engine in helpers.engines():
            label = "cycles" if engine == "CYCLES" else "eevee"
            check(seen[(projection, t.NORMAL, label)] != seen[(projection, t.DISPLACEMENT, label)], f"{projection} {label}: the bump changes the render (normal vs displacement only)")
    # Normal Strength changes the render in box mode (the bump strength)
    c.set_value(material, t.PROJECTION, t.BOX)
    c.set_value(material, t.SURFACE_MODE, t.NORMAL)
    for label, engine in helpers.engines():
        c.set_value(material, t.NORMAL_STRENGTH, 0.0)
        flat = helpers.render(engine, f"strength0_{label}")
        c.set_value(material, t.NORMAL_STRENGTH, 3.0)
        strong = helpers.render(engine, f"strength3_{label}")
        check(flat != strong, f"{label}: Normal Strength changes the render in box mode")


def test_render_addon_disabled():
    t, c = setup()
    material, _ = fixtures.append_texture()
    helpers.stage([material])
    bpy.context.scene.objects[0].rotation_euler = Euler((math.radians(30), 0, math.radians(20)))
    c.set_value(material, t.PROJECTION, t.WORLD_BOX)
    c.set_value(material, t.SIZE, 20.0)
    c.set_value(material, t.NORMAL_STRENGTH, 2.0)
    import addon_utils

    with_addon = {label: helpers.render(engine, f"boxaddon_{label}") for label, engine in helpers.engines()}
    for label in with_addon:
        check(len(set(with_addon[label])) > 8, f"{label}: the box render has content")
    addon_utils.disable(fixtures.PACKAGE)
    for label, engine in helpers.engines():
        check(helpers.render(engine, f"boxnoaddon_{label}") == with_addon[label], f"{label}: render identical with the add-on disabled (World Box)")


TESTS = [
    test_chain_and_images,
    test_round_trip,
    test_reset_from_box,
    test_normal_strength_and_bump,
    test_no_height_map,
    test_not_as_expected,
    test_resolution_switch,
    test_scale_fix_refuses_in_box_mode,
    test_render_size_and_streaks,
    test_render_size_control_and_aspect,
    test_render_negative_control,
    test_render_anchoring,
    test_render_surface_modes,
    test_render_addon_disabled,
]

if __name__ == "__main__":
    fixtures.run(*TESTS)
