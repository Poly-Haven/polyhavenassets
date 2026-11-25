"""Texture and model controls (WP4): getters and setters on the node tree, injection, hand edits, reset, renders.

PHA_TEST_SAMPLE sets how many textures and models of the source library (read-only) get every control set and a
tiny Cycles and EEVEE frame rendered (default 20 of each).
"""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bpy  # noqa: E402
import fixtures  # noqa: E402
import tex_helpers as helpers  # noqa: E402
from fixtures import check  # noqa: E402
from tex_helpers import add_textured, new_tree  # noqa: E402

SAMPLE = int(os.environ.get("PHA_TEST_SAMPLE", "20"))


def setup(*slugs):
    fixtures.setup_library(*slugs)
    fixtures.load_addon()
    fixtures.new_scene()
    return fixtures.addon_module("utils.tex_tree"), fixtures.addon_module("utils.tex_controls")


def close(a, b, eps=1e-5):
    return all(abs(x - y) <= eps for x, y in zip(a, b)) if hasattr(a, "__len__") else abs(a - b) <= eps


def set_everything(c, t, material):
    """Every control that has a value to set, to something other than its default."""
    c.set_value(material, t.TILING, 3.0)
    c.set_value(material, t.ROTATION, 0.5)
    c.set_value(material, t.SURFACE_MODE, t.NORMAL)
    c.set_value(material, t.DISPLACEMENT_SCALE, 0.07)
    c.set_value(material, t.NORMAL_STRENGTH, 2.0)
    c.set_value(material, t.BRIGHTNESS, 1.5)
    c.set_value(material, t.SATURATION, 0.5)
    c.set_value(material, t.TINT, (1.0, 0.5, 0.25))
    c.set_value(material, t.ROUGHNESS, 0.5)


def test_getters_do_not_write():
    t, c = setup()
    material, _ = fixtures.append_texture()
    before = helpers.snapshot(material)
    values = c.get_all(material)
    check(helpers.snapshot(material) == before, "getters change nothing")
    check(close(values[t.TILING], 1.0) and close(values[t.ROTATION], 0.0), "tiling 1, rotation 0", str(values))
    check(values[t.SURFACE_MODE] == t.BOTH, "surface mode BOTH from the links", str(values[t.SURFACE_MODE]))
    check(close(values[t.BRIGHTNESS], 1.0) and close(values[t.SATURATION], 1.0) and close(values[t.ROUGHNESS], 1.0), "colour defaults")
    check(values[t.TINT] == (1.0, 1.0, 1.0) and close(values[t.NORMAL_STRENGTH], 1.0), "tint white, normal strength 1")
    check(values[t.DISPLACEMENT_SCALE] == c.get_value(material, t.DISPLACEMENT_SCALE) > 0, "displacement scale read from the node")
    # setting a control to its default injects nothing
    for control, value in ((t.BRIGHTNESS, 1.0), (t.SATURATION, 1.0), (t.TINT, (1, 1, 1)), (t.ROUGHNESS, 1.0), (t.TILING, 1.0)):
        check(not c.set_value(material, control, value), f"{control} at its default is a no-op")
    check(helpers.snapshot(material) == before and not c.is_modified(material), "defaults leave the tree untouched")


def test_set_and_read_back():
    t, c = setup()
    material, _ = fixtures.append_texture()
    info = t.analyse(material)
    base_image, rough_image = info.base_src.node, info.rough_src.node
    bsdf, mapping = info.bsdf, info.mapping
    nodes = material.node_tree.nodes

    check(c.set_value(material, t.TILING, 3.0), "set tiling")
    check(tuple(mapping.inputs["Scale"].default_value) == (3.0, 3.0, 3.0) and close(c.get_value(material, t.TILING), 3.0), "tiling applied to all three axes")
    check(close(mapping[t.KEY_UV_SCALE], (1.0, 1.0, 1.0)), "imported scale remembered on the mapping")
    c.set_value(material, t.ROTATION, 0.5)
    check(close(c.get_value(material, t.ROTATION), 0.5) and close(mapping.inputs["Rotation"].default_value[2], 0.5), "rotation Z")
    c.set_value(material, t.NORMAL_STRENGTH, 2.0)
    check(close(c.get_value(material, t.NORMAL_STRENGTH), 2.0), "normal strength")
    c.set_value(material, t.DISPLACEMENT_SCALE, 0.07)
    check(close(c.get_value(material, t.DISPLACEMENT_SCALE), 0.07), "displacement scale")
    check(not any(n.get(t.TAG) for n in nodes), "no node injected by the controls that use existing nodes")

    check(c.set_value(material, t.BRIGHTNESS, 1.5), "set brightness")
    color = nodes["PH Color Adjust"]
    base_link = bsdf.inputs["Base Color"].links[0]
    check(base_link.from_node == color and color.inputs["Color"].links[0].from_node == base_image, "image -> colour node -> BSDF Base Color")
    check(close(color.inputs["Hue"].default_value, 0.5) and close(color.inputs["Fac"].default_value, 1.0), "hue 0.5, fac 1")
    check(close(c.get_value(material, t.BRIGHTNESS), 1.5) and close(c.get_value(material, t.SATURATION), 1.0), "brightness read back, saturation still 1")
    c.set_value(material, t.SATURATION, 0.5)
    check(close(c.get_value(material, t.SATURATION), 0.5) and len([n for n in nodes if n.get(t.TAG) == t.ROLE_COLOR]) == 1, "saturation shares the colour node")
    check(c.set_value(material, t.TINT, (1.0, 0.5, 0.25)), "set tint")
    tint = nodes["PH Tint"]
    check(bsdf.inputs["Base Color"].links[0].from_node == tint and helpers.sock(tint.inputs, "A_Color").links[0].from_node == color, "image -> colour -> tint -> BSDF")
    check(tint.blend_type == "MULTIPLY" and close(helpers.sock(tint.inputs, "Factor_Float").default_value, 1.0), "tint multiplies at factor 1")
    check(close(c.get_value(material, t.TINT), (1.0, 0.5, 0.25)), "tint read back")
    check(c.set_value(material, t.ROUGHNESS, 0.5), "set roughness")
    rough = nodes["PH Roughness"]
    check(bsdf.inputs["Roughness"].links[0].from_node == rough and rough.inputs[0].links[0].from_node == rough_image, "image -> math -> BSDF Roughness")
    check(rough.operation == "MULTIPLY" and rough.use_clamp and close(c.get_value(material, t.ROUGHNESS), 0.5), "roughness multiplier, clamped")
    check(not c.set_value(material, t.ROUGHNESS, 0.5), "same value again is a no-op")
    check(len(helpers.link_set(material)) == len(set(helpers.link_set(material))), "no duplicate links")
    check(all(n.parent is None for n in nodes if n.get(t.TAG)), "injected nodes are not in frames")
    # clamping
    c.set_value(material, t.SATURATION, 9.0)
    c.set_value(material, t.TILING, -1.0)
    check(close(c.get_value(material, t.SATURATION), 2.0) and close(c.get_value(material, t.TILING), 0.001), "values are clamped to their limits")
    check(c.is_modified(material), "modified")


def test_injection_order():
    """Whichever of colour and tint is added first, the chain ends up source -> colour -> tint -> BSDF."""
    t, c = setup()
    mat, nodes, links, bsdf = new_tree("order")
    mapping, image = add_textured(nodes, links, bsdf)
    c.set_value(mat, t.TINT, (0.5, 1, 1))
    c.set_value(mat, t.BRIGHTNESS, 2.0)
    color, tint = nodes["PH Color Adjust"], nodes["PH Tint"]
    check(
        bsdf.inputs["Base Color"].links[0].from_node == tint
        and helpers.sock(tint.inputs, "A_Color").links[0].from_node == color
        and color.inputs["Color"].links[0].from_node == image,
        "tint first, then brightness: image -> colour -> tint -> BSDF",
    )
    check(t.analyse(mat).base_src.node == image, "analysis sees through our nodes to the image")
    c.reset(mat)
    check(bsdf.inputs["Base Color"].links[0].from_node == image and not any(n.get(t.TAG) for n in nodes), "reset: image -> BSDF again")


def test_constants_and_reroutes():
    t, c = setup()
    mat, nodes, links, bsdf = new_tree("const")
    bsdf.inputs["Base Color"].default_value = (0.2, 0.4, 0.6, 1.0)
    bsdf.inputs["Roughness"].default_value = 0.3
    before = helpers.snapshot(mat)
    check(c.set_value(mat, t.BRIGHTNESS, 2.0) and c.set_value(mat, t.ROUGHNESS, 2.0) and c.set_value(mat, t.TINT, (0.5, 0.5, 0.5)), "set on constants")
    color, tint, rough = nodes["PH Color Adjust"], nodes["PH Tint"], nodes["PH Roughness"]
    check(close(color.inputs["Color"].default_value, (0.2, 0.4, 0.6, 1.0)), "the constant colour moved onto the colour node")
    check(close(rough.inputs[0].default_value, 0.3), "the constant roughness moved onto the math node")
    check(close(c.get_value(mat, t.BRIGHTNESS), 2.0) and close(c.get_value(mat, t.ROUGHNESS), 2.0), "values read back")
    c.reset(mat)
    check(helpers.snapshot(mat) == before, "reset restores the constants tree exactly")
    # a reroute between the source and the BSDF is preserved and restored
    mat, nodes, links, bsdf = new_tree("reroute")
    mapping, image = add_textured(nodes, links, bsdf)
    reroute = nodes.new("NodeReroute")
    links.new(image.outputs["Color"], reroute.inputs[0])
    links.new(reroute.outputs[0], bsdf.inputs["Base Color"])
    before = helpers.snapshot(mat)
    c.set_value(mat, t.BRIGHTNESS, 0.5)
    check(nodes["PH Color Adjust"].inputs["Color"].links[0].from_node == reroute, "colour node is fed from the reroute")
    c.reset(mat)
    check(helpers.snapshot(mat) == before, "reset restores the reroute wiring exactly")


def test_surface_modes():
    t, c = setup()
    material, _ = fixtures.append_texture()
    info = t.analyse(material)
    normal, disp, bsdf, out = info.normal_map, info.displacement, info.bsdf, info.output
    before = helpers.snapshot(material)

    check(c.set_value(material, t.SURFACE_MODE, t.NORMAL), "mode NORMAL")
    check(c.get_value(material, t.SURFACE_MODE) == t.NORMAL and bsdf.inputs["Normal"].is_linked and not out.inputs["Displacement"].is_linked, "normal linked, displacement unlinked")
    check(disp.inputs["Scale"].default_value > 0 and c.get_value(material, t.DISPLACEMENT_SCALE) is not None, "displacement scale still readable when unlinked")
    check(c.set_value(material, t.DISPLACEMENT_SCALE, 0.1) and close(c.get_value(material, t.DISPLACEMENT_SCALE), 0.1), "displacement scale settable when unlinked")
    check(c.set_value(material, t.SURFACE_MODE, t.DISPLACEMENT), "mode DISPLACEMENT")
    check(c.get_value(material, t.SURFACE_MODE) == t.DISPLACEMENT and not bsdf.inputs["Normal"].is_linked and out.inputs["Displacement"].is_linked, "displacement linked, normal unlinked")
    check(material.displacement_method == "DISPLACEMENT", "displacement method DISPLACEMENT")
    check(c.set_value(material, t.NORMAL_STRENGTH, 1.5) and close(c.get_value(material, t.NORMAL_STRENGTH), 1.5), "normal strength settable when unlinked")
    check(not c.set_value(material, t.SURFACE_MODE, t.DISPLACEMENT), "same mode again is a no-op")
    check(c.set_value(material, t.SURFACE_MODE, t.BOTH) and c.get_value(material, t.SURFACE_MODE) == t.BOTH, "mode BOTH")
    check(bsdf.inputs["Normal"].links[0].from_node == normal and out.inputs["Displacement"].links[0].from_node == disp, "both relinked to the same nodes")
    check(not c.set_value(material, t.SURFACE_MODE, "NOPE"), "unknown mode refused")
    c.reset(material)
    check(helpers.snapshot(material) == before, "reset after mode changes restores the tree exactly")

    # BUMP materials are normalised to DISPLACEMENT when a displacement mode is chosen (a change of mode, not a click on the
    # mode the material is in already), and reset restores BUMP
    material.displacement_method = "BUMP"
    before = helpers.snapshot(material)
    check(not c.set_value(material, t.SURFACE_MODE, t.BOTH) and material.displacement_method == "BUMP", "BOTH again on a BOTH material does nothing")
    c.set_value(material, t.SURFACE_MODE, t.NORMAL)
    check(c.set_value(material, t.SURFACE_MODE, t.BOTH) and material.displacement_method == "DISPLACEMENT", "BOTH from NORMAL on a BUMP material sets DISPLACEMENT")
    c.reset(material)
    check(material.displacement_method == "BUMP" and helpers.snapshot(material) == before, "reset restores the displacement method")
    material.displacement_method = "BOTH"
    c.set_value(material, t.SURFACE_MODE, t.NORMAL)
    check(material.displacement_method == "BOTH", "NORMAL leaves the displacement method alone")
    c.reset(material)

    # materials with only one of the maps
    mat, nodes, links, bsdf = new_tree("onlynormal")
    nm = nodes.new("ShaderNodeNormalMap")
    links.new(nm.outputs["Normal"], bsdf.inputs["Normal"])
    info = t.analyse(mat)
    check(info.surface_modes() == [t.NORMAL] and c.get_value(mat, t.SURFACE_MODE) == t.NORMAL, "normal map only: just NORMAL")
    check(not c.set_value(mat, t.SURFACE_MODE, t.DISPLACEMENT) and not c.set_value(mat, t.SURFACE_MODE, t.BOTH), "other modes refused")
    check(info.reason(t.DISPLACEMENT_SCALE) == t.REASON_NO_DISPLACEMENT, "no displacement scale")


def test_tiling_ratio_and_rotation_axes():
    t, c = setup()
    mat, nodes, links, bsdf = new_tree("ratio")
    mapping, image = add_textured(nodes, links, bsdf)
    mapping.inputs["Scale"].default_value = (2.0, 1.0, 1.0)
    c.set_value(mat, t.TILING, 4.0)
    check(close(tuple(mapping.inputs["Scale"].default_value), (8.0, 4.0, 4.0)), "tiling keeps the X:Y ratio, Z = Y", str(tuple(mapping.inputs["Scale"].default_value)))
    c.set_value(mat, t.ROTATION, 1.0)
    check(close(tuple(mapping.inputs["Rotation"].default_value), (0.0, 0.0, 1.0)), "rotation changes Z only")
    c.reset(mat)
    check(close(tuple(mapping.inputs["Scale"].default_value), (2.0, 1.0, 1.0)) and close(tuple(mapping.inputs["Rotation"].default_value), (0, 0, 0)), "reset restores scale and rotation")


def test_model_controls():
    t, c = setup(fixtures.MODEL_MULTI)
    fixtures.append_model(fixtures.MODEL_MULTI, instance=False)
    mats = sorted((m for m in bpy.data.materials if m.node_tree), key=lambda m: m.name)
    before = [helpers.snapshot(m) for m in mats]
    check(c.get_model(mats, t.BRIGHTNESS) == 1.0, "model: brightness default")
    check(c.model_support(mats, t.BRIGHTNESS) == (4, 4), "model: colour supported by all 4 materials", str(c.model_support(mats, t.BRIGHTNESS)))
    check(c.model_support(mats, t.NORMAL_STRENGTH) == (3, 4), "model: normal strength on 3 of 4", str(c.model_support(mats, t.NORMAL_STRENGTH)))
    check(c.reason_model(mats, t.NORMAL_STRENGTH) == "" and c.reason_model(mats, t.DISPLACEMENT_SCALE) == t.REASON_NO_DISPLACEMENT, "model: reasons")
    check(c.set_model(mats, t.BRIGHTNESS, 1.5), "model: set brightness")
    check(all(close(c.get_value(m, t.BRIGHTNESS), 1.5) for m in mats), "model: every material got the value")
    c.set_model(mats, t.TINT, (0.5, 0.5, 1.0))
    c.set_model(mats, t.ROUGHNESS, 0.5)
    c.set_model(mats, t.NORMAL_STRENGTH, 2.0)
    c.set_model(mats, t.SATURATION, 0.2)
    check(close(c.get_model(mats, t.TINT), (0.5, 0.5, 1.0)) and close(c.get_model(mats, t.NORMAL_STRENGTH), 2.0), "model: read back")
    lens = next(m for m in mats if m.name == "Camera_01_lens")
    check(close(c.get_value(lens, t.ROUGHNESS), 0.5) and c.get_value(lens, t.NORMAL_STRENGTH) is None, "model: material without a normal map skipped for it")
    check(c.is_modified_model(mats), "model: modified")
    # the target from utils/targets.py can be passed as is
    targets = fixtures.addon_module("utils.targets")
    target = targets.resolve_material(bpy.context, mats[0], allow_linked=True)
    check(target is None or c.get_model(target, t.BRIGHTNESS) == 1.5, "model: accepts a Target")
    c.reset_model(mats)
    check([helpers.snapshot(m) for m in mats] == before, "model: reset restores every material exactly")
    # empty model
    check(c.get_model([], t.BRIGHTNESS) is None and not c.set_model([], t.BRIGHTNESS, 2.0), "model: no materials is harmless")


def test_hand_edits():
    t, c = setup()
    material, _ = fixtures.append_texture()
    set_everything(c, t, material)
    nodes, links = material.node_tree.nodes, material.node_tree.links
    c.set_value(material, t.SURFACE_MODE, t.BOTH)

    def drop(from_name, to_name):
        links.remove(next(l for l in links if l.from_node.name == from_name and l.to_node.name == to_name))

    drop("PH Roughness", "Principled BSDF")
    info = t.analyse(material)
    check(info.reason(t.ROUGHNESS) == t.REASON_HAND_EDITED, "roughness link deleted: roughness unavailable")
    check(all(info.available(x) for x in t.CONTROLS if x != t.ROUGHNESS), "every other control still available", str(info.reasons))
    before = helpers.snapshot(material)
    check(not c.set_value(material, t.ROUGHNESS, 1.7) and helpers.snapshot(material) == before, "setter does nothing for it and does not rewire")
    check(c.get_value(material, t.ROUGHNESS) is None, "getter reports unavailable")
    check(c.set_value(material, t.BRIGHTNESS, 1.2), "other controls still work")
    # tint -> BSDF deleted: tint unavailable; the colour node still feeds the tint node, so brightness works
    drop("PH Tint", "Principled BSDF")
    info = t.analyse(material)
    check(info.reason(t.TINT) == t.REASON_HAND_EDITED and info.available(t.BRIGHTNESS) and info.available(t.SATURATION), "tint link deleted: only tint unavailable")
    # colour node unwired from the tint node
    drop("PH Color Adjust", "PH Tint")
    info = t.analyse(material)
    check(info.reason(t.BRIGHTNESS) == t.REASON_HAND_EDITED and info.reason(t.SATURATION) == t.REASON_HAND_EDITED, "colour link deleted: brightness and saturation unavailable")
    check(info.available(t.TILING) and info.available(t.NORMAL_STRENGTH) and info.available(t.SURFACE_MODE), "tiling, normal strength, surface mode unaffected")
    # the mapping reroute deleted by hand: only tiling and rotation go
    fixtures.new_scene()
    material2, _ = fixtures.append_texture()
    mapping = t.analyse(material2).mapping
    material2.node_tree.links.remove(mapping.outputs["Vector"].links[0])
    info = t.analyse(material2)
    check(info.reason(t.TILING) == t.REASON_NO_MAPPING and info.available(t.BRIGHTNESS) and info.available(t.SURFACE_MODE), "mapping link deleted: only tiling and rotation unavailable")
    # a remembered link target taken by someone else: surface mode edited by hand
    fixtures.new_scene()
    material3, _ = fixtures.append_texture()
    c.set_value(material3, t.SURFACE_MODE, t.NORMAL)
    info = t.analyse(material3)
    emission = material3.node_tree.nodes.new("ShaderNodeValue")
    material3.node_tree.links.new(emission.outputs[0], info.output.inputs["Displacement"])
    check(t.analyse(material3).reason(t.SURFACE_MODE) == t.REASON_HAND_EDITED, "remembered socket taken: surface mode edited by hand")
    check(not c.set_value(material3, t.SURFACE_MODE, t.BOTH), "and it does not relink")


def test_reset_exact():
    t, c = setup()
    material, _ = fixtures.append_texture()
    before = helpers.snapshot(material)
    original_links = helpers.link_set(material)
    set_everything(c, t, material)
    check(helpers.link_set(material) != original_links and c.is_modified(material), "controls changed the tree")
    check(c.reset(material), "reset reports a change")
    check(helpers.link_set(material) == original_links, "reset restores the original link set exactly")
    check(helpers.snapshot(material) == before, "reset restores nodes, values and custom properties exactly")
    check(not c.is_modified(material) and not c.reset(material), "second reset is a no-op")
    # reset then set again
    set_everything(c, t, material)
    check(close(c.get_value(material, t.BRIGHTNESS), 1.5) and c.get_value(material, t.SURFACE_MODE) == t.NORMAL, "controls work again after a reset")


def test_resolution_switch():
    t, c = setup()
    fixtures.add_resolution(fixtures.TEXTURE, "2k")
    material, _ = fixtures.append_texture()
    set_everything(c, t, material)
    want = c.get_all(material)
    nodes_before = helpers.node_names(material)
    links_before = helpers.link_set(material)
    with bpy.context.temp_override(material=material):
        bpy.ops.pha.resolution_switch(res="2k", asset_id=fixtures.TEXTURE)
    images = {n.image.filepath for n in material.node_tree.nodes if getattr(n, "image", None)}
    check(images and all("_2k." in p for p in images), "resolution switched to 2k", str(images))
    got = c.get_all(material)
    check(all(close(got[k], want[k]) if isinstance(want[k], (int, float, tuple)) else got[k] == want[k] for k in want), "every control reads back the same after the switch", f"{want} {got}")
    check(helpers.node_names(material) == nodes_before and helpers.link_set(material) == links_before, "nodes and links untouched by the switch")
    check(c.set_value(material, t.BRIGHTNESS, 1.8) and close(c.get_value(material, t.BRIGHTNESS), 1.8), "controls still settable after the switch")
    c.reset(material)
    check(not c.is_modified(material), "reset still works after the switch")


def pixel_mean(pixels):
    return sum(pixels) / len(pixels)


def test_render_fixtures():
    t, c = setup(fixtures.TEXTURE, fixtures.MODEL_MULTI)
    material, _ = fixtures.append_texture()
    col, _ = fixtures.append_model(fixtures.MODEL_MULTI, instance=False)
    model_mats = sorted((m for m in bpy.data.materials if m.node_tree and m != material), key=lambda m: m.name)
    helpers.stage([material] + model_mats)
    plain = {}
    for label, engine in helpers.engines():
        plain[label] = helpers.render(engine, f"plain_{label}")
        check(len(plain[label]) == helpers.SIZE * helpers.SIZE * 4 and len(set(plain[label])) > 8 and all(0 <= p <= 1 for p in plain[label]) and pixel_mean(plain[label]) > 0.01, f"{label}: baseline render is sane", f"{len(plain[label])} {min(plain[label])} {max(plain[label])} {pixel_mean(plain[label])}")
    set_everything(c, t, material)
    for m in model_mats:
        c.set_value(m, t.BRIGHTNESS, 1.5)
        c.set_value(m, t.TINT, (1.0, 0.5, 0.25))
        c.set_value(m, t.ROUGHNESS, 0.5)
        c.set_value(m, t.NORMAL_STRENGTH, 2.0)
    changed = {}
    for label, engine in helpers.engines():
        changed[label] = helpers.render(engine, f"changed_{label}")
        check(all(0 <= p <= 1 for p in changed[label]) and changed[label] != plain[label], f"{label}: controls change the render without errors")
    # reset puts the render back exactly
    c.reset(material)
    c.reset_model(model_mats)
    for label, engine in helpers.engines():
        again = helpers.render(engine, f"reset_{label}")
        check(again == plain[label], f"{label}: render after reset equals the original")
    # rendering is identical with the add-on disabled (the tree is an ordinary tree)
    set_everything(c, t, material)
    import addon_utils

    with_addon = {label: helpers.render(engine, f"addon_{label}") for label, engine in helpers.engines()}
    addon_utils.disable(fixtures.PACKAGE)
    for label, engine in helpers.engines():
        without = helpers.render(engine, f"noaddon_{label}")
        check(without == with_addon[label], f"{label}: render identical with the add-on disabled")


def exercise(c, t, materials, label, results):
    """Set every control on these materials, render both engines, then reset and compare. Returns problems."""
    problems = []
    before = [helpers.snapshot(m) for m in materials]
    for m in materials:
        set_everything(c, t, m)
    for engine_label, engine in helpers.engines():
        try:
            pixels = helpers.render(engine, "sample")
            if not pixels or any(p != p or p < 0 or p > 1 for p in pixels):
                problems.append(f"{label} {engine_label}: bad pixels")
        except Exception as exc:
            problems.append(f"{label} {engine_label}: {exc}")
    for m in materials:
        c.reset(m)
    if [helpers.snapshot(m) for m in materials] != before:
        problems.append(f"{label}: reset did not restore the tree")
    return problems


def test_library_sample():
    t, c = setup()
    problems, done = [], {"texture": 0, "model": 0}
    for kind, name in ((1, "texture"), (2, "model")):
        slugs = helpers.library_assets(kind)
        if not slugs:
            fixtures.skip("library sample", f"no {name} blends in {fixtures.SOURCE_LIBRARY}")
            continue
        for slug in helpers.sample(slugs, SAMPLE):
            helpers.open_read_only(helpers.library_blend(slug))
            mats = [m for m in bpy.data.materials if m.node_tree]
            helpers.stage(mats)
            problems += exercise(c, t, mats[:8], slug, done)
            done[name] += 1
    check(not problems, f"library sample: {done['texture']} textures and {done['model']} models, every control set, Cycles + EEVEE rendered, reset exact", "; ".join(problems[:5]))


TESTS = [
    test_getters_do_not_write,
    test_set_and_read_back,
    test_injection_order,
    test_constants_and_reroutes,
    test_surface_modes,
    test_tiling_ratio_and_rotation_axes,
    test_model_controls,
    test_hand_edits,
    test_reset_exact,
    test_resolution_switch,
    test_render_fixtures,
    test_library_sample,
]

if __name__ == "__main__":
    fixtures.run(*TESTS)
