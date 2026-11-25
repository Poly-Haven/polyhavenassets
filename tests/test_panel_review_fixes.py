"""Fixes from the review of the panels and the texture / HDRI controls, before v1.2.4: one test per finding.

Each test was written to fail on the code it reviewed and pass on the fix (the commit message of each fix says so).
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bpy  # noqa: E402
import fixtures  # noqa: E402
from fixtures import FakeLayout, check  # noqa: E402

state = {}


def setup():
    fixtures.setup_library()
    fixtures.load_addon()
    fixtures.new_scene()
    state["targets"] = fixtures.addon_module("utils.targets")
    state["panel"] = fixtures.addon_module("ui.asset_panel")
    state["browser"] = fixtures.addon_module("ui.PT_browser_asset")
    state["sections"] = fixtures.addon_module("utils.control_sections")
    state["tex"] = fixtures.addon_module("utils.tex_controls")
    state["tree"] = fixtures.addon_module("utils.tex_tree")
    state["hdri"] = fixtures.addon_module("utils.hdri_controls")


# 1. The context pointer must be on a layout before its sub-layouts exist ---------------------------------------

NEEDS_TARGET_MENUS = ("PHA_MT_resolution_switch_hdri", "PHA_MT_resolution_switch_texture", "PHA_MT_resolution_switch_model", "PHA_MT_lod_switch")
NEEDS_TARGET_OPERATORS = ("pha.reset_adjustments", "pha.tex_scale_fix", "pha.tex_displacement_setup", "pha.resolution_switch", "pha.lod_switch")


def targets_to_draw():
    t = state["targets"]
    world = fixtures.append_hdri()
    mat, _plane = fixtures.append_texture()
    col, empty = fixtures.append_model(fixtures.MODEL_MULTI)
    col2, obj2 = fixtures.append_model(fixtures.MODEL_LOD, collection="flower_gazania_LOD0")
    ctx = bpy.context
    return {
        "hdri": t.resolve_world(ctx, world),
        "texture": t.resolve_material(ctx, mat),
        "model": t.resolve_collection(ctx, col, instance=empty),
        "model_lod": t.resolve_collection(ctx, col2, instance=obj2),
    }


def unreached(layout, target):
    """The menus and operators drawn that should reach the panel's target but do not see the pointer."""
    bad = []
    for kind, idname, pointers in layout.uses:
        wants = (kind == "menu" and idname in NEEDS_TARGET_MENUS) or (kind == "operator" and idname in NEEDS_TARGET_OPERATORS)
        if wants and pointers.get("pha_target_id") is not target.id:
            bad.append((kind, idname))
    return bad


def test_fake_layout_inherits_at_creation():
    """The fake layout must model Blender: a pointer set on a layout after a sub-layout exists does not reach it."""
    layout = FakeLayout()
    early = layout.row()
    layout.context_pointer_set("p", 1)
    late = layout.row()
    early.menu("m")
    late.menu("m")
    seen = [p for _k, _i, p in layout.uses]
    check(seen == [{}, {"p": 1}], "FakeLayout: only sub-layouts created after context_pointer_set inherit it", str(seen))


def test_pointer_reaches_menus_in_every_location():
    setup()
    panel, browser = state["panel"], state["browser"]
    for name, target in targets_to_draw().items():
        check(target is not None, f"{name}: target resolved")
        layout = FakeLayout()
        browser.draw_title(layout, bpy.context, target)
        check(any(k == "menu" for k, _i, _p in layout.uses), f"{name}: browser title draws a resolution menu")
        check(not unreached(layout, target), f"{name}: browser title menu gets the target", str(unreached(layout, target)))
        for location in (panel.PROPERTIES, panel.VIEW3D, panel.ASSET_BROWSER):
            layout = FakeLayout()
            panel.draw_asset_header(layout, bpy.context, target)
            panel.draw_asset_panel(layout, bpy.context, target, location)
            check(not unreached(layout, target), f"{name}: header and body in {location} reach the target", str(unreached(layout, target)))
            check(any(k == "operator" and i == "pha.reset_adjustments" for k, i, _p in layout.uses) or name.startswith("model"),
                  f"{name}: {location} draws reset buttons")


# 2. Surface mode: no double displacement -----------------------------------------------------------------------


def textures_with_modifier_setup():
    """A texture in a scene with a plane, set up with Set Up Displacement > Static (material BUMP + a Displace modifier)."""
    fixtures.new_scene()
    mat, plane = fixtures.append_texture()
    fixtures.select(plane)
    bpy.context.scene.render.engine = "CYCLES"
    with bpy.context.temp_override(pha_target_id=mat):
        bpy.ops.pha.tex_displacement_setup("EXEC_DEFAULT", displacement_method="Static", displacement_subdivisions=2)
    return mat, plane


def test_surface_mode_same_mode_and_modifier():
    setup()
    mat, plane = textures_with_modifier_setup()
    check(mat.displacement_method == "BUMP" and "DISPLACE" in [m.type for m in plane.modifiers], "setup left BUMP and a Displace modifier")
    check(mat.pha_surface_mode == "BOTH", "the material is in Both")
    mat.pha_surface_mode = "BOTH"
    check(mat.displacement_method == "BUMP", "clicking the selected Both leaves BUMP", mat.displacement_method)
    for mode in ("NORMAL", "BOTH", "DISPLACEMENT", "BOTH"):
        mat.pha_surface_mode = mode
        check(mat.displacement_method == "BUMP", f"switching to {mode} with a modifier leaves BUMP", mat.displacement_method)
    check(mat.pha_surface_mode == "BOTH", "the mode itself still changes")
    state["sections"].reset(state["targets"].resolve_material(bpy.context, mat), "SURFACE")
    check(mat.displacement_method == "BUMP", "reset keeps the method the setup chose")


def test_surface_reset_with_modifier_leaves_the_method():
    setup()
    sections, targets = state["sections"], state["targets"]
    fixtures.new_scene()
    mat, plane = fixtures.append_texture()
    fixtures.select(plane)
    bpy.context.scene.render.engine = "CYCLES"
    t = targets.resolve_material(bpy.context, mat)
    mat.pha_surface_mode = "NORMAL"  # remembers the imported method (DISPLACEMENT)
    mat.pha_surface_mode = "BOTH"
    check(sections.is_default(t, "SURFACE"), "Detail round trip: Surface is default")
    with bpy.context.temp_override(pha_target_id=mat):
        bpy.ops.pha.tex_displacement_setup("EXEC_DEFAULT", displacement_method="Static", displacement_subdivisions=2)
    check(mat.displacement_method == "BUMP" and "DISPLACE" in [m.type for m in plane.modifiers], "setup left BUMP and a Displace modifier")
    check(sections.is_default(t, "SURFACE"), "the remembered method does not light the Surface reset while a modifier displaces")
    sections.reset(t, "SURFACE")
    check(mat.displacement_method == "BUMP", "reset leaves BUMP, so the surface is not displaced twice", mat.displacement_method)

    # other Surface values changed: they still reset, the method stays BUMP
    fixtures.new_scene()
    mat, plane = fixtures.append_texture()
    fixtures.select(plane)
    t = targets.resolve_material(bpy.context, mat)
    mat.pha_surface_mode = "NORMAL"
    mat.pha_surface_mode = "BOTH"
    with bpy.context.temp_override(pha_target_id=mat):
        bpy.ops.pha.tex_displacement_setup("EXEC_DEFAULT", displacement_method="Static", displacement_subdivisions=2)
    info = state["tree"].analyse(mat)
    scale = info.displacement.inputs["Scale"].default_value
    info.displacement.inputs["Scale"].default_value = scale * 3
    mat.pha_surface_mode = "NORMAL"
    check(not sections.is_default(t, "SURFACE"), "a changed mode and scale light the reset")
    sections.reset(t, "SURFACE")
    info = state["tree"].analyse(mat)
    check(mat.pha_surface_mode == "BOTH" and abs(info.displacement.inputs["Scale"].default_value - scale) < 1e-6, "mode and scale are reset")
    check(mat.displacement_method == "BUMP", "the method stays BUMP", mat.displacement_method)
    check(sections.is_default(t, "SURFACE"), "Surface is default again")

    # no modifier: the method is compared and restored as before
    fixtures.new_scene()
    mat, plane = fixtures.append_texture()
    t = targets.resolve_material(bpy.context, mat)
    imported = mat.displacement_method
    mat.pha_surface_mode = "NORMAL"
    mat.displacement_method = "BUMP" if imported != "BUMP" else "DISPLACEMENT"
    mat.pha_surface_mode = "BOTH"
    mat.displacement_method = "BUMP" if imported != "BUMP" else "DISPLACEMENT"
    check(not sections.is_default(t, "SURFACE"), "without a modifier a changed method lights the reset")
    sections.reset(t, "SURFACE")
    check(mat.displacement_method == imported, "without a modifier reset restores the imported method", mat.displacement_method)


def test_surface_mode_modifier_from_another_texture_does_not_count():
    setup()
    mat, plane = textures_with_modifier_setup()
    mod = next(m for m in plane.modifiers if m.type == "DISPLACE")
    mod.texture = bpy.data.textures.new("other", "IMAGE")  # not driven by this material's height image
    mat.pha_surface_mode = "NORMAL"
    mat.pha_surface_mode = "BOTH"
    check(mat.displacement_method == "DISPLACEMENT", "a Displace modifier on another texture does not hold BUMP", mat.displacement_method)


def test_surface_mode_without_modifier():
    setup()
    fixtures.new_scene()
    mat, plane = fixtures.append_texture()
    mat.displacement_method = "BUMP"
    mat.pha_surface_mode = "BOTH"
    check(mat.displacement_method == "BUMP", "clicking the selected Both on a plain BUMP material does nothing")
    mat.pha_surface_mode = "NORMAL"
    check(mat.displacement_method == "BUMP", "Normal leaves the method")
    mat.pha_surface_mode = "BOTH"
    check(mat.displacement_method == "DISPLACEMENT", "a real change to Both still sets DISPLACEMENT")


def refused(call):
    """What an operator that reports an ERROR and cancels gives to a Python caller: a RuntimeError with its message.
    Returns that message, or None if the operator did not refuse."""
    try:
        call()
    except RuntimeError as error:
        return str(error)
    return None


# 3. Operators reachable from the asset browser panel with nothing active ---------------------------------------


def test_scale_fix_with_no_active_object():
    setup()
    fixtures.new_scene()
    mat, plane = fixtures.append_texture()
    fixtures.select(plane)
    plane.scale = (3, 3, 3)
    bpy.ops.object.transform_apply(scale=True)
    bpy.context.view_layer.objects.active = None
    mapping = next(n for n in mat.node_tree.nodes if n.type == "MAPPING")
    before = tuple(mapping.inputs["Scale"].default_value)
    with bpy.context.temp_override(pha_target_id=mat):
        result = bpy.ops.pha.tex_scale_fix()
    after = tuple(mapping.inputs["Scale"].default_value)
    check(result == {"FINISHED"} and after != before, "Fix Texture Scale works with no active object", f"{result} {before} {after}")


def test_scale_fix_with_no_user_leaves_the_mapping_alone():
    setup()
    fixtures.new_scene()
    mat, plane = fixtures.append_texture()
    bpy.data.objects.remove(plane)
    bpy.context.view_layer.objects.active = None
    mapping = next(n for n in mat.node_tree.nodes if n.type == "MAPPING")
    before = tuple(mapping.inputs["Scale"].default_value)
    with bpy.context.temp_override(pha_target_id=mat):
        message = refused(bpy.ops.pha.tex_scale_fix)
    after = tuple(mapping.inputs["Scale"].default_value)
    check(message is not None and after == before, "Fix Texture Scale with no object using the material refuses and writes nothing", f"{message} {after}")


def test_lod_switch_without_an_instance():
    setup()
    fixtures.new_scene()
    bpy.context.view_layer.objects.active = None
    with bpy.context.temp_override(object=None):
        message = refused(lambda: bpy.ops.pha.lod_switch(lod="LOD1"))
    check(message is not None and "Traceback" not in message, "LOD switch with no instance refuses with a message, not a traceback", str(message))


# 7. Fix Texture Scale remembers the imported scale -------------------------------------------------------------


def test_scale_fix_can_be_reset():
    setup()
    fixtures.new_scene()
    mat, plane = fixtures.append_texture()
    fixtures.select(plane)
    plane.scale = (3, 3, 3)
    bpy.ops.object.transform_apply(scale=True)
    mapping = next(n for n in mat.node_tree.nodes if n.type == "MAPPING")
    imported = tuple(mapping.inputs["Scale"].default_value)
    target = state["targets"].resolve_material(bpy.context, mat)
    check(state["sections"].is_default(target, "MAPPING"), "the Mapping section starts at its defaults")
    with bpy.context.temp_override(pha_target_id=mat):
        bpy.ops.pha.tex_scale_fix()
    fixed = tuple(mapping.inputs["Scale"].default_value)
    check(fixed != imported, "Fix Texture Scale changed the Mapping scale", str(fixed))
    check(not state["sections"].is_default(target, "MAPPING"), "the Mapping reset is available after Fix Texture Scale")
    state["sections"].reset(target, "MAPPING")
    check(tuple(mapping.inputs["Scale"].default_value) == imported, "Mapping reset restores the imported scale", str(tuple(mapping.inputs["Scale"].default_value)))
    check(state["sections"].is_default(target, "MAPPING"), "and the section is at its defaults again")
    with bpy.context.temp_override(pha_target_id=mat):  # fix, tile, fix again: still back to the imported scale
        bpy.ops.pha.tex_scale_fix()
        mat.pha_tiling = 2.0
        bpy.ops.pha.tex_scale_fix()
    state["sections"].reset(target, "MAPPING")
    check(tuple(mapping.inputs["Scale"].default_value) == imported, "after fix, tiling and fix again, reset still restores the imported scale")


# 4. The proxy setters act on Poly Haven assets only ------------------------------------------------------------


def test_setters_ignore_plain_datablocks():
    setup()
    fixtures.new_scene()
    tex_tree = state["tree"]
    # a hand-made material with a Principled BSDF (what a user's own material looks like)
    plain = bpy.data.materials.new("plain")
    plain.use_nodes = True
    names_before = sorted(n.name for n in plain.node_tree.nodes)
    plain.pha_brightness = 1.5
    plain.pha_saturation = 0.5
    plain.pha_tint = (0.5, 0.6, 0.7)
    plain.pha_roughness = 0.5
    plain.pha_tiling = 3.0
    plain.pha_projection = "BOX"
    plain.pha_model_brightness = 1.5
    check(sorted(n.name for n in plain.node_tree.nodes) == names_before and not tex_tree.is_modified(plain.node_tree), "writing pha_* on a plain material adds no nodes", str(sorted(n.name for n in plain.node_tree.nodes)))
    check(plain.pha_brightness == 1.0, "and it still reads its default")
    world = bpy.data.worlds.new("plain world")
    world.pha_hdri_gamma = 2.0
    world.pha_hdri_strength = 1.0
    check(world.pha_hdri_gamma == 1.0 and world.pha_hdri_strength == 0.0, "writing pha_hdri_* on a plain world does nothing")
    collection = bpy.data.collections.new("plain collection")
    collection.pha_model_brightness = 1.5
    check(collection.pha_model_brightness == 1.0, "writing pha_model_* on a plain collection does nothing")
    # a material with the HDRI-like or texture-like structure that is not from the library: an appended asset's copy
    mat, _plane = fixtures.append_texture()
    mat.pha_brightness = 1.5
    check(abs(mat.pha_brightness - 1.5) < 1e-6, "an asset's material still takes a write")
    world = fixtures.append_hdri()
    world.pha_hdri_gamma = 2.0
    check(abs(world.pha_hdri_gamma - 2.0) < 1e-6, "an asset's world still takes a write")
    col, _empty = fixtures.append_model(fixtures.MODEL_MULTI)
    col.pha_model_brightness = 1.5
    check(abs(col.pha_model_brightness - 1.5) < 1e-6, "an asset's model still takes a write")


# 5. Draw code never subscripts a socket by name ----------------------------------------------------------------


def hdri_world_drawn(world):
    layout = FakeLayout()
    state["panel"].draw_hdri_section(layout, bpy.context, state["targets"].resolve_world(bpy.context, world), state["panel"].PROPERTIES)
    return layout


def prop_labels(layout):
    return [kwargs.get("text") for name, _args, kwargs in layout.log if name == "prop"]


def test_hdri_draw_survives_a_missing_input():
    setup()
    fixtures.new_scene()
    world = fixtures.append_hdri()
    group = state["hdri"].find_group(world)
    check({"Warmth", "Tint"} <= set(prop_labels(hdri_world_drawn(world))), "the full group draws Warmth and Tint")
    for name in ("Warmth", "Tint"):
        item = next(i for i in group.interface.items_tree if i.item_type == "SOCKET" and i.in_out == "INPUT" and i.name == name)
        group.interface.remove(item)
    try:
        labels = prop_labels(hdri_world_drawn(world))
        check(not {"Warmth", "Tint"} & set(labels) and {"Rotation", "Strength (EVs)", "Gamma"} <= set(labels), "a group without Warmth and Tint draws the rest", str(labels))
    except KeyError as error:
        check(False, "drawing a group without Warmth and Tint raised KeyError", repr(error))


# 6. Worlds from before Feb 2023 --------------------------------------------------------------------------------


def make_legacy_world():
    """The HDRI world as the 2022 add-on made it: the group has Rotation and Strength (a multiplier), no Warmth or Tint."""
    world = fixtures.append_hdri()
    group = state["hdri"].find_group(world)
    for item in list(group.interface.items_tree):
        if item.item_type == "SOCKET" and item.in_out == "INPUT" and item.name in ("Warmth", "Tint"):
            group.interface.remove(item)
    next(i for i in group.interface.items_tree if i.name == "Strength (EVs)").name = "Strength"
    return world


def test_legacy_world_draws_as_before():
    setup()
    fixtures.new_scene()
    world = make_legacy_world()
    check(state["hdri"].find_group_node(world) is None and state["hdri"].has_legacy_group(world), "a 2022 world is not recognised as current, and is recognised as legacy")
    target = state["targets"].resolve_world(bpy.context, world)
    layout = FakeLayout()
    state["panel"].draw_asset_panel(layout, bpy.context, target, state["panel"].PROPERTIES)
    texts = [kwargs.get("text", "") for name, _args, kwargs in layout.log if name == "label"]
    check(not any("removed or changed" in t for t in texts), "a 2022 world gets no 'removed or changed' message", str(texts))
    idnames = [args[0] for name, args, _kw in layout.log if name == "panel"]
    check(idnames == ["pha_info"], "it draws what v1.2.3 drew: the info, without an Adjust section", str(idnames))
    # a world whose group was really changed still says so
    fixtures.new_scene()
    broken = fixtures.append_hdri()
    node = next(n for n in broken.node_tree.nodes if n.type == "GROUP")
    node.node_tree = bpy.data.node_groups.new("rebuilt", "ShaderNodeTree")
    layout = FakeLayout()
    state["panel"].draw_asset_panel(layout, bpy.context, state["targets"].resolve_world(bpy.context, broken), state["panel"].PROPERTIES)
    texts = [kwargs.get("text", "") for name, _args, kwargs in layout.log if name == "label"]
    check(any("removed or changed" in t for t in texts), "a world with a rebuilt group still gets the message", str(texts))


def test_linked_reason_has_no_trailing_period():
    setup()
    reasons = {state["hdri"].LINKED_REASON, state["targets"].REASON_LINKED, state["tree"].REASON_LINKED}
    check(len(reasons) == 1 and not next(iter(reasons)).endswith("."), "the linked reason reads the same everywhere, without a period", str(reasons))


# 8. Fix Texture Scale stays available when the Mapping is not recognised ---------------------------------------


def mapping_drawn(mat):
    layout = FakeLayout()
    target = state["targets"].resolve_material(bpy.context, mat)
    info = state["tree"].analyse(mat)
    state["panel"].draw_mapping_section(layout, bpy.context, target, info, state["panel"].PROPERTIES)
    return layout, info


def test_scale_fix_offered_without_a_recognised_mapping():
    setup()
    fixtures.new_scene()
    mat, _plane = fixtures.append_texture()
    layout, info = mapping_drawn(mat)
    fix = [kw for n, _a, kw in layout.log if n == "operator" and _a == ("pha.tex_scale_fix",)]
    check(info.available(state["tree"].TILING) and len(fix) == 1 and fix[0].get("text") == "", "a normal texture: Fix Texture Scale is the icon button in the Tiling row")
    nodes = mat.node_tree.nodes  # a second Mapping node in the chain: the tree is no longer recognised
    image = next(n for n in nodes if n.type == "TEX_IMAGE")
    extra = nodes.new("ShaderNodeMapping")
    mat.node_tree.links.new(extra.outputs["Vector"], image.inputs["Vector"])
    layout, info = mapping_drawn(mat)
    fix = [kw for n, _a, kw in layout.log if n == "operator" and _a == ("pha.tex_scale_fix",)]
    check(not info.available(state["tree"].TILING), "with an extra Mapping node Tiling is unavailable")
    check(len(fix) == 1, "Fix Texture Scale is still drawn", str(layout.summary()))
    check(fix and fix[0].get("text") != "", "as a labelled button of its own", str(fix))
    before = tuple(extra.inputs["Scale"].default_value)
    with bpy.context.temp_override(pha_target_id=mat):
        result = bpy.ops.pha.tex_scale_fix()
    check(result == {"FINISHED"} and tuple(extra.inputs["Scale"].default_value) != before, "and the operator still works on that material", str(result))


# 10. Tint in the asset browser is one row like the others ---------------------------------------------------------


def test_tint_row_in_the_browser():
    setup()
    fixtures.new_scene()
    mat, _plane = fixtures.append_texture()
    target = state["targets"].resolve_material(bpy.context, mat)
    info = state["tree"].analyse(mat)
    for location in (state["panel"].ASSET_BROWSER, state["panel"].PROPERTIES):
        layout = FakeLayout()
        state["panel"].draw_adjust_section(layout, target, info, location)
        tint = [(args, kw) for n, args, kw in layout.log if n == "prop" and args[1:] == ("pha_tint",)]
        labels = [kw.get("text") for n, _a, kw in layout.log if n == "label"]
        if location == state["panel"].ASSET_BROWSER:
            check(len(tint) == 1 and tint[0][1].get("text") == "" and "Tint" in labels, "browser: the Tint label shares its row with the swatch", str((tint, labels)))
            check(layout.log.index(next(l for l in layout.log if l[0] == "label" and l[2].get("text") == "Tint")) < layout.log.index(next(l for l in layout.log if l[0] == "prop" and l[1][1:] == ("pha_tint",))), "label first, then the swatch")
        else:
            check(len(tint) == 1 and "text" not in tint[0][1] and "Tint" not in labels, "Properties editor and 3D view: Tint is the plain property in the label column", str((tint, labels)))


# 9. Tint: the swatch and the node's socket show the same colour -------------------------------------------------


def tint_socket(mat):
    info = state["tree"].analyse(mat)
    node = info.injected.get(state["tree"].ROLE_TINT)
    return None if node is None else tuple(state["tree"].socket_by_id(node.inputs, "B_Color").default_value)[:3]


def srgb_to_linear(c):
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def test_tint_converts_between_swatch_and_socket():
    setup()
    fixtures.new_scene()
    mat, _plane = fixtures.append_texture()
    target = state["targets"].resolve_material(bpy.context, mat)
    nodes_before = len(mat.node_tree.nodes)
    check(tuple(mat.pha_tint) == (1.0, 1.0, 1.0), "default tint reads exactly white")
    mat.pha_tint = (1.0, 1.0, 1.0)
    check(len(mat.node_tree.nodes) == nodes_before and state["sections"].is_default(target, "ADJUST"), "writing white adds nothing and leaves the section at its defaults")
    mat.pha_tint = (0.5, 0.6, 0.7)
    socket = tint_socket(mat)
    want = tuple(srgb_to_linear(c) for c in (0.5, 0.6, 0.7))
    check(socket is not None and all(abs(a - b) < 1e-3 for a, b in zip(socket, want)), "the node socket holds the linear value of the swatch's sRGB values", f"{socket} vs {want}")
    check(all(abs(a - b) < 1e-5 for a, b in zip(mat.pha_tint, (0.5, 0.6, 0.7))), "and the swatch reads back what was written", str(tuple(mat.pha_tint)))
    from mathutils import Color

    ocio = tuple(Color((0.5, 0.6, 0.7)).from_srgb_to_scene_linear())
    check(all(abs(a - b) < 1e-3 for a, b in zip(socket, ocio)), "and that is what Blender's own colour management makes of those values", f"{socket} vs {ocio}")
    first = tuple(mat.pha_tint)
    for _ in range(50):
        mat.pha_tint = mat.pha_tint
    check(tuple(mat.pha_tint) == first and tint_socket(mat) == socket, "50 get/set rounds leave swatch and socket unchanged", f"{tuple(mat.pha_tint)} {tint_socket(mat)}")
    worst = 0.0
    steps = (0.0, 0.1, 0.25, 0.5, 0.75, 0.9, 1.0)
    for r in steps:
        for g in steps:
            for b in steps:
                mat.pha_tint = (r, g, b)
                worst = max(worst, max(abs(a - c) for a, c in zip(mat.pha_tint, (r, g, b))))
    check(worst < 2e-5, "swatch values survive the round trip across the cube", f"worst {worst}")
    mat.pha_tint = (1.0, 1.0, 1.0)
    check(tuple(mat.pha_tint) == (1.0, 1.0, 1.0) and tint_socket(mat) == (1.0, 1.0, 1.0), "white written back is exactly white in the socket")
    state["sections"].reset(target, "ADJUST")
    check(state["sections"].is_default(target, "ADJUST") and tuple(mat.pha_tint) == (1.0, 1.0, 1.0), "reset puts the tint back to the defaults")


def test_model_tint_converts_too():
    setup()
    fixtures.new_scene()
    col, _empty = fixtures.append_model(fixtures.MODEL_MULTI)
    col.pha_model_tint = (0.5, 0.6, 0.7)
    check(all(abs(a - b) < 1e-5 for a, b in zip(col.pha_model_tint, (0.5, 0.6, 0.7))), "model tint reads back what was written", str(tuple(col.pha_model_tint)))
    mats = state["targets"].materials_of_asset(state["targets"].asset_blend_of(col))
    sockets = [tint_socket(m) for m in mats if tint_socket(m) is not None]
    want = tuple(srgb_to_linear(c) for c in (0.5, 0.6, 0.7))
    check(sockets and all(all(abs(a - b) < 1e-3 for a, b in zip(sock, want)) for sock in sockets), "every material's socket holds the linear value", str(sockets[:2]))


if __name__ == "__main__":
    fixtures.run(
        test_fake_layout_inherits_at_creation,
        test_pointer_reaches_menus_in_every_location,
        test_surface_mode_same_mode_and_modifier,
        test_surface_mode_modifier_from_another_texture_does_not_count,
        test_surface_mode_without_modifier,
        test_surface_reset_with_modifier_leaves_the_method,
        test_scale_fix_with_no_active_object,
        test_scale_fix_with_no_user_leaves_the_mapping_alone,
        test_lod_switch_without_an_instance,
        test_scale_fix_can_be_reset,
        test_setters_ignore_plain_datablocks,
        test_hdri_draw_survives_a_missing_input,
        test_legacy_world_draws_as_before,
        test_linked_reason_has_no_trailing_period,
        test_scale_fix_offered_without_a_recognised_mapping,
        test_tint_row_in_the_browser,
        test_tint_converts_between_swatch_and_socket,
        test_model_tint_converts_too,
    )
