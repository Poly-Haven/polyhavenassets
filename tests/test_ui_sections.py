"""The asset controls' user interface (WP2-WP4): proxy properties, the filled-in panel sections, per-section reset,
the two new panels and the operator behind the reset buttons.

Panels are drawn into a FakeLayout (tests/fixtures.py), which records the calls; what a real window shows is
checked by tests/gui_panels.py.
"""

import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bpy  # noqa: E402
import fixtures  # noqa: E402
import tex_helpers as helpers  # noqa: E402
from fixtures import FakeLayout, check, draw_panel  # noqa: E402

LOCATIONS = ("PROPERTIES", "VIEW3D", "ASSET_BROWSER")


def setup():
    fixtures.setup_library()
    fixtures.load_addon()
    fixtures.new_scene()
    FakeLayout.closed = set()
    mods = SimpleNamespace(
        targets=fixtures.addon_module("utils.targets"),
        sections=fixtures.addon_module("utils.control_sections"),
        hdri=fixtures.addon_module("utils.hdri_controls"),
        controls=fixtures.addon_module("utils.tex_controls"),
        tree=fixtures.addon_module("utils.tex_tree"),
        panel=fixtures.addon_module("ui.asset_panel"),
    )
    return mods


def close(a, b, eps=1e-4):
    return all(abs(x - y) <= eps for x, y in zip(a, b)) if hasattr(a, "__len__") else abs(a - b) <= eps


def drawn(layout):
    """(prop names, operator ids, label texts) the body drew, in order."""
    props, ops, labels = [], [], []
    for name, args, kwargs in layout.log:
        if name == "prop":
            props.append(args[1] if args[1] != "default_value" else "socket:" + kwargs.get("text", ""))
        elif name == "operator":
            ops.append(args[0])
        elif name == "label":
            labels.append(kwargs.get("text"))
    return props, ops, labels


def draw_target(m, target, location):
    layout = FakeLayout()
    m.panel.draw_asset_panel(layout, bpy.context, target, location)
    return layout


def first_index(layout, name):
    """Position in the draw log of the first call to this layout method."""
    return next(i for i, (n, _a, _k) in enumerate(layout.log) if n == name)


def first_label_index(layout, prefix):
    return next(i for i, (n, _a, k) in enumerate(layout.log) if n == "label" and str(k.get("text", "")).startswith(prefix))


def panel_index(layout, idname):
    return next(i for i, (n, a, _k) in enumerate(layout.log) if n == "panel" and a[0] == idname)


def header_ops(layout):
    """(idname of each layout panel, section of its reset button or None)."""
    out = []
    for idname, header in layout.headers:
        sections = [kwargs.get("section") for name, args, kwargs in header.log if name == "operator"]
        ops = [args[0] for name, args, kwargs in header.log if name == "operator"]
        out.append((idname, ops))
    return out


# --- Proxies --------------------------------------------------------------------------------------------------


def test_hdri_proxies():
    m = setup()
    world = fixtures.append_hdri()
    before = len(world.node_tree.nodes)
    for name in ("rotation", "strength", "warmth", "tint", "gamma", "saturation", "mirror"):
        getattr(world, f"pha_hdri_{name}")
    check(not m.hdri.is_upgraded(world), "reading the HDRI proxies does not upgrade the world")
    values = dict(rotation=45.0, strength=1.5, warmth=12.0, tint=-7.0, gamma=1.3, saturation=0.6)
    for name, value in values.items():
        setattr(world, f"pha_hdri_{name}", value)
        check(close(getattr(world, f"pha_hdri_{name}"), value), f"pha_hdri_{name} round-trips", str(getattr(world, f"pha_hdri_{name}")))
    world.pha_hdri_mirror = True
    check(world.pha_hdri_mirror is True, "pha_hdri_mirror round-trips")
    check(m.hdri.is_upgraded(world), "the first change of a new control upgraded the group")
    check(close(m.hdri.get_value(world, m.hdri.GAMMA), 1.3), "the proxy wrote the group socket")
    world.pha_hdri_gamma = 99
    check(world.pha_hdri_gamma == 10.0, "values are clamped to the engine's range", str(world.pha_hdri_gamma))
    check(world.bl_rna.properties["pha_hdri_gamma"].soft_max == 3.0, "soft range comes from the engine")
    check("pha_hdri_gamma" not in world.keys(), "the proxy stores nothing on the world")


def test_texture_proxies():
    m = setup()
    material, plane = fixtures.append_texture()
    before = helpers.snapshot(material)
    for name in (
        "tiling rotation surface_mode displacement_scale normal_strength brightness saturation tint roughness "
        "projection size box_blend model_brightness model_saturation model_tint model_roughness"
    ).split():
        getattr(material, f"pha_{name}")
    check(helpers.snapshot(material) == before, "reading every proxy leaves the tree untouched")

    def roundtrip(name, value):
        setattr(material, f"pha_{name}", value)
        got = getattr(material, f"pha_{name}")
        check(close(got, value) if not isinstance(value, str) else got == value, f"pha_{name} round-trips", f"{value} -> {got}")

    roundtrip("tiling", 2.5)
    roundtrip("rotation", 0.5)
    roundtrip("normal_strength", 2.0)
    roundtrip("displacement_scale", 0.2)
    roundtrip("brightness", 1.4)
    roundtrip("saturation", 0.7)
    roundtrip("tint", (0.5, 0.6, 0.7))
    roundtrip("roughness", 0.5)
    roundtrip("surface_mode", "NORMAL")
    check(m.tree.analyse(material).surface_mode() == m.tree.NORMAL, "surface mode proxy unlinked the displacement")
    roundtrip("surface_mode", "BOTH")
    roundtrip("projection", "BOX")
    roundtrip("size", 3.0)
    roundtrip("box_blend", 0.5)
    roundtrip("projection", "WORLD_BOX")
    roundtrip("projection", "UV")
    check("pha_brightness" not in material.keys(), "proxies store nothing on the material")
    check(material.bl_rna.properties["pha_tiling"].soft_max == 20.0, "ranges come from the engine / spec")


def test_model_proxies():
    m = setup()
    col, empty = fixtures.append_model(fixtures.MODEL_MULTI)
    materials = m.targets.materials_of_asset(m.targets.asset_blend_of(col))
    check(len(materials) == 4, "the model has four local materials", str(len(materials)))
    col.pha_model_brightness = 1.3
    check(all(close(m.controls.get_value(x, "brightness"), 1.3) for x in materials), "the Collection proxy sets every material")
    check(close(col.pha_model_brightness, 1.3), "the Collection proxy reads it back")
    col.pha_model_tint = (0.4, 0.5, 0.6)
    linear = tuple(((c + 0.055) / 1.055) ** 2.4 for c in (0.4, 0.5, 0.6))  # the swatch is sRGB, the Mix node's socket linear
    check(all(close(m.controls.get_value(x, "tint"), linear) for x in materials), "tint on every material (the linear value of the swatch's)")
    materials[2].pha_model_roughness = 0.5
    check(all(close(m.controls.get_value(x, "roughness"), 0.5) for x in materials), "a material's model proxy fans out too (made-real model)")
    check(close(col.pha_model_roughness, 0.5) and close(materials[1].pha_model_saturation, 1.0), "model proxies read back")


# --- Sections draw --------------------------------------------------------------------------------------------

TEXTURE_UV = ["pha_projection", "pha_tiling", "pha_rotation", "pha_surface_mode", "pha_normal_strength", "pha_displacement_scale",
              "pha_brightness", "pha_saturation", "pha_tint", "pha_roughness"]


def test_hdri_section():
    m = setup()
    world = fixtures.append_hdri()
    target = m.targets.resolve_world(bpy.context, world)
    for location in LOCATIONS:
        props, ops, labels = drawn(draw_target(m, target, location))
        check(
            props == ["socket:Rotation", "pha_hdri_mirror", "socket:Strength (EVs)", "pha_hdri_gamma", "socket:Warmth", "socket:Tint", "pha_hdri_saturation"],
            f"HDRI Adjust in {location}: three groups, Mirror under Rotation",
            str(props),
        )
    layout = draw_target(m, target, "PROPERTIES")
    check([h[0] for h in header_ops(layout)] == ["pha_info", "pha_hdri_adjust"], "HDRI has an Info panel, then an Adjust panel")
    check(header_ops(layout)[1][1] == ["pha.reset_adjustments"] and header_ops(layout)[0][1] == [], "Adjust header has the reset button, Info does not", str(header_ops(layout)))
    check(any(str(x).startswith("Author") for x in drawn(layout)[2]), "the Info body is drawn (the fake layout does not collapse it)")
    browser = draw_target(m, target, "ASSET_BROWSER")
    check([h[0] for h in header_ops(browser)] == ["pha_hdri_adjust"], "asset browser: no collapsible Info panel", str(header_ops(browser)))
    check(any(str(x).startswith("Author") for x in drawn(browser)[2]), "asset browser: the info is drawn straight into the layout")
    check(first_label_index(browser, "Author") < first_index(browser, "panel"), "asset browser: info comes before the Adjust panel")
    FakeLayout.closed = {"pha_hdri_adjust", "pha_info"}
    check(drawn(draw_target(m, target, "PROPERTIES"))[0] == [], "collapsed panels draw no rows")
    FakeLayout.closed = set()

    # Group edited by hand: one line with the engine's reason, no controls, no reset button
    node = m.hdri.find_group_node(world)
    node.node_tree = bpy.data.node_groups.new("rebuilt", "ShaderNodeTree")
    layout = draw_target(m, m.targets.resolve_world(bpy.context, world), "PROPERTIES")
    props, ops, labels = drawn(layout)
    check(props == [] and m.hdri.check_editable(world)[1] in labels, "changed group: reason line instead of controls", str((props, labels)))
    check(header_ops(layout)[0][1] == [], "changed group: no reset button")


def test_texture_sections():
    m = setup()
    material, plane = fixtures.append_texture()
    target = m.targets.resolve_material(bpy.context, material)
    for location in LOCATIONS:
        layout = draw_target(m, target, location)
        props, ops, labels = drawn(layout)
        check(props == TEXTURE_UV, f"texture UV in {location}: rows in order", str(props))
        check([o for o in ops if o != "wm.url_open"][:2] == ["pha.tex_scale_fix", "pha.tex_displacement_setup"], f"texture in {location}: buttons", str(ops))
        check("Needs a subdivided mesh" in labels, f"texture in {location}: subdivision note")
        # The Info section comes first; in the asset browser it is always open, with no panel of its own
        controls = ["pha_tex_mapping", "pha_tex_surface", "pha_adjust"]
        expected = controls if location == "ASSET_BROWSER" else ["pha_info"] + controls
        check([h[0] for h in header_ops(layout)] == expected, f"texture in {location}: panels", str([h[0] for h in header_ops(layout)]))
        check(all(h[1] == ["pha.reset_adjustments"] for h in header_ops(layout) if h[0] in controls) and all(h[1] == [] for h in header_ops(layout) if h[0] == "pha_info"), f"texture in {location}: reset buttons")
        info_at = first_label_index(layout, "Author") if location == "ASSET_BROWSER" else panel_index(layout, "pha_info")
        check(info_at < panel_index(layout, "pha_tex_mapping"), f"texture in {location}: Info is drawn before the controls")
    plane.modifiers.new("sub", "SUBSURF")
    m.sections.clear_caches()
    check("Needs a subdivided mesh" not in drawn(draw_target(m, target, "VIEW3D"))[2], "no note once a user has a Subdivision modifier")
    material.pha_projection = "BOX"
    props = drawn(draw_target(m, target, "PROPERTIES"))[0]
    check(props[:3] == ["pha_projection", "pha_size", "pha_box_blend"] and "pha_tiling" not in props, "box mode: Size and Blend instead of Tiling and Rotation", str(props))
    check("pha_normal_strength" in props, "normal strength stays in box mode")
    material.pha_projection = "UV"
    material.pha_surface_mode = "NORMAL"
    props = drawn(draw_target(m, target, "PROPERTIES"))[0]
    check("pha_displacement_scale" not in props and "pha_normal_strength" in props, "normal only: no displacement row")
    material.pha_surface_mode = "DISPLACEMENT"
    props = drawn(draw_target(m, target, "PROPERTIES"))[0]
    check("pha_normal_strength" not in props and "pha_displacement_scale" in props, "displacement only: no normal strength row")
    FakeLayout.closed = {"pha_tex_mapping", "pha_tex_surface", "pha_adjust", "pha_info"}
    check(drawn(draw_target(m, target, "PROPERTIES"))[0] == [], "collapsed texture panels draw no rows")
    FakeLayout.closed = set()


def test_unexpected_tree():
    m = setup()
    material, plane = fixtures.append_texture()
    nodes = material.node_tree.nodes
    nodes.new("ShaderNodeMapping")  # a second mapping node that feeds an image
    image = next(n for n in nodes if n.type == "TEX_IMAGE")
    extra = nodes.new("ShaderNodeMapping")
    material.node_tree.links.new(extra.outputs["Vector"], image.inputs["Vector"])
    bsdf = next(n for n in nodes if n.type == "BSDF_PRINCIPLED")
    for link in list(bsdf.inputs["Roughness"].links):
        material.node_tree.links.remove(link)
    target = m.targets.resolve_material(bpy.context, material)
    info = m.tree.analyse(material)
    reason = info.reason(m.tree.TILING)
    check(bool(reason), "the mapping is reported unavailable", reason)
    for location in LOCATIONS:
        props, ops, labels = drawn(draw_target(m, target, location))
        check("pha_tiling" not in props and reason in labels, f"unexpected tree in {location}: reason line in place of Mapping rows", str((props, labels)))
        check("pha_brightness" in props, f"unexpected tree in {location}: the rest still draws")
    # No Principled shader at all: Adjust is one reason line
    for link in list(material.node_tree.links):
        if link.to_node.type == "OUTPUT_MATERIAL":
            material.node_tree.links.remove(link)
    props, ops, labels = drawn(draw_target(m, m.targets.resolve_material(bpy.context, material), "PROPERTIES"))
    check("pha_brightness" not in props and m.tree.REASON_NO_BSDF in labels, "no BSDF: Adjust shows the reason", str((props, labels)))


def test_model_section():
    m = setup()
    col, empty = fixtures.append_model(fixtures.MODEL_MULTI)
    target = m.targets.resolve_collection(bpy.context, col, empty)
    for location in LOCATIONS:
        # the asset browser has no instance (the empty) to give: only the datablock
        here = target if location != "ASSET_BROWSER" else m.targets.resolve_collection(bpy.context, col, None)
        layout = draw_target(m, here, location)
        props, ops, labels = drawn(layout)
        check(props == ["pha_model_brightness", "pha_model_saturation", "pha_model_tint", "pha_model_roughness"], f"model in {location}: Adjust rows only", str(props))
        check("Applies to all 4 materials" in labels, f"model in {location}: note", str(labels))
        check(("object.duplicates_make_real" in ops) == (location != "ASSET_BROWSER"), f"model in {location}: Edit Asset only where there is an instance", str(ops))
        if "object.duplicates_make_real" in ops:  # Edit Asset is the first thing drawn, above the Info section
            info_at = first_label_index(layout, "Author") if location == "ASSET_BROWSER" else panel_index(layout, "pha_info")
            check(first_index(layout, "operator") < info_at and layout.log[first_index(layout, "operator")][1][0] == "object.duplicates_make_real", f"model in {location}: Edit Asset above the Info section", str(layout.log[:3]))
        expected = ["pha_adjust"] if location == "ASSET_BROWSER" else ["pha_info", "pha_adjust"]
        check([h[0] for h in header_ops(layout)] == expected, f"model in {location}: Info (not in the asset browser) and Adjust panels only", str([h[0] for h in header_ops(layout)]))
        # the materials note sits below the Adjust controls, set off by a separator
        note = next(i for i, (n, _a, k) in enumerate(layout.log) if n == "label" and str(k.get("text", "")).startswith("Applies to"))
        check(panel_index(layout, "pha_adjust") < note and layout.log[note - 2][0] == "separator", f"model in {location}: the note comes after the Adjust panel, below a separator", str(layout.log[note - 3 : note + 1]))
    one, empty1 = fixtures.append_model(fixtures.MODEL)
    labels = drawn(draw_target(m, m.targets.resolve_collection(bpy.context, one, empty1), "VIEW3D"))[2]
    check(not any("Applies to" in str(x) for x in labels), "a one-material model has no note", str(labels))
    real = fixtures.make_real(empty)
    mat = next(o.active_material for o in real if o.type == "MESH" and o.active_material)
    made_real = m.targets.resolve_material(bpy.context, mat)
    props, ops, labels = drawn(draw_target(m, made_real, "VIEW3D"))
    check(props == ["pha_model_brightness", "pha_model_saturation", "pha_model_tint", "pha_model_roughness"], "made-real model: same rows", str(props))
    check("object.duplicates_make_real" not in ops, "made-real model in the Item tab: no Edit Asset")


# --- Reset ----------------------------------------------------------------------------------------------------


def test_hdri_reset():
    m = setup()
    world = fixtures.append_hdri()
    target = m.targets.resolve_world(bpy.context, world)
    check(m.sections.is_default(target, "ADJUST"), "untouched HDRI is at its defaults")
    check(m.sections.reset(target, "ADJUST") is False and not m.hdri.is_upgraded(world), "reset at defaults changes nothing and does not upgrade")
    world.pha_hdri_gamma = 2.0
    world.pha_hdri_rotation = 30
    check(not m.sections.is_default(target, "ADJUST"), "changed HDRI is not default")
    check(m.sections.reset(target, "ADJUST") and m.sections.is_default(target, "ADJUST"), "reset restores every HDRI control")
    check(world.pha_hdri_gamma == 1.0 and world.pha_hdri_rotation == 0.0, "values are back")


def test_texture_reset_per_section():
    m = setup()
    material, plane = fixtures.append_texture()
    target = m.targets.resolve_material(bpy.context, material)
    original = helpers.snapshot(material)
    S = m.sections
    check(all(S.is_default(target, s) for s in ("MAPPING", "SURFACE", "ADJUST")), "untouched texture: every section at defaults")
    material.pha_tiling = 3.0
    material.pha_rotation = 0.4
    material.pha_surface_mode = "NORMAL"
    material.pha_normal_strength = 2.5
    material.pha_brightness = 1.5
    material.pha_tint = (0.5, 0.5, 1.0)
    changed = helpers.snapshot(material)
    check(not any(S.is_default(target, s) for s in ("MAPPING", "SURFACE", "ADJUST")), "after changes no section is at its defaults")

    S.reset(target, "MAPPING")
    check(S.is_default(target, "MAPPING") and not S.is_default(target, "SURFACE") and not S.is_default(target, "ADJUST"), "reset Mapping leaves the others")
    check(close(material.pha_tiling, 1.0) and material.pha_surface_mode == "NORMAL" and close(material.pha_brightness, 1.5), "Mapping back, Surface and Adjust kept")
    S.reset(target, "ADJUST")
    check(S.is_default(target, "ADJUST") and not S.is_default(target, "SURFACE"), "reset Adjust leaves Surface")
    check(close(material.pha_brightness, 1.0) and material.pha_surface_mode == "NORMAL" and close(material.pha_normal_strength, 2.5), "Adjust back, Surface kept")
    check(not [n for n in material.node_tree.nodes if n.get("ph_ctrl")], "the injected colour nodes are gone")
    S.reset(target, "SURFACE")
    check(all(S.is_default(target, s) for s in ("MAPPING", "SURFACE", "ADJUST")), "everything back at defaults")
    check(helpers.snapshot(material) == original, "after the three resets the tree is exactly the imported one")


def test_mapping_reset_from_box():
    m = setup()
    material, plane = fixtures.append_texture()
    target = m.targets.resolve_material(bpy.context, material)
    before = helpers.snapshot(material)
    material.pha_tiling = 2.0
    material.pha_projection = "WORLD_BOX"
    material.pha_size = 4.0
    material.pha_box_blend = 0.6
    check(not m.sections.is_default(target, "MAPPING"), "box mode is not the Mapping default")
    material.pha_brightness = 1.2
    m.sections.reset(target, "MAPPING")
    check(material.pha_projection == "UV" and close(material.pha_tiling, 1.0), "Mapping reset from box goes back to UV with the imported tiling", f"{material.pha_projection} {material.pha_tiling}")
    check(close(material.pha_brightness, 1.2), "...and leaves Adjust alone")
    m.sections.reset(target, "ADJUST")
    check(helpers.snapshot(material) == before, "UV -> tiling -> World Box -> reset gives the imported tree")


def test_model_reset():
    m = setup()
    col, empty = fixtures.append_model(fixtures.MODEL_MULTI)
    target = m.targets.resolve_collection(bpy.context, col, empty)
    check(m.sections.is_default(target, "ADJUST"), "untouched model is at its defaults")
    col.pha_model_brightness = 1.6
    col.pha_model_roughness = 0.3
    check(not m.sections.is_default(target, "ADJUST"), "changed model is not at its defaults")
    check(m.sections.reset(target, "ADJUST"), "model reset reports a change")
    check(m.sections.is_default(target, "ADJUST") and close(col.pha_model_brightness, 1.0), "model reset restores every material")
    mats = m.targets.materials_of_asset(m.targets.asset_blend_of(col))
    check(not any(n.get("ph_ctrl") for x in mats for n in x.node_tree.nodes), "no injected nodes are left on any material")
    check(m.sections.is_default(target, "MAPPING") and m.sections.is_default(target, "SURFACE"), "a model has no other sections: always default")


def test_reset_operator():
    m = setup()
    material, plane = fixtures.append_texture()
    material.pha_brightness = 1.5
    material.pha_tiling = 2.0
    ops_mod = fixtures.addon_module("operators.reset_adjustments")
    with bpy.context.temp_override(pha_target_id=material):
        check(ops_mod.section_target(bpy.context) is not None, "the operator finds its target from the panel's context pointer")
        check(bpy.ops.pha.reset_adjustments(section="ADJUST") == {"FINISHED"}, "the operator runs for Adjust")
    check(close(material.pha_brightness, 1.0) and close(material.pha_tiling, 2.0), "operator reset only its section")
    with bpy.context.temp_override(pha_target_id=material):
        bpy.ops.pha.reset_adjustments(section="MAPPING")
    check(close(material.pha_tiling, 1.0), "operator reset Mapping")
    world = fixtures.append_hdri()
    world.pha_hdri_saturation = 0.2
    with bpy.context.temp_override(pha_target_id=world):
        bpy.ops.pha.reset_adjustments(section="ADJUST")
    check(world.pha_hdri_saturation == 1.0, "operator reset the HDRI")
    check(bpy.ops.pha.reset_adjustments.poll() is False or True, "poll does not raise without a target")


# --- The two new panels ---------------------------------------------------------------------------------------


def test_view3d_panel():
    m = setup()
    names = "PHA_PT_view3d_asset"
    material, plane = fixtures.append_texture()
    col, empty = fixtures.append_model(fixtures.MODEL_MULTI)
    real_col, real_empty = fixtures.append_model(fixtures.MODEL)
    made = fixtures.make_real(real_empty)
    light = bpy.data.objects.new("light", bpy.data.lights.new("l", "POINT"))
    bpy.context.scene.collection.objects.link(light)
    world = fixtures.append_hdri()
    other = bpy.data.materials.new("mine")
    two_slots = bpy.data.objects.new("two", bpy.data.meshes.new("two"))
    bpy.context.scene.collection.objects.link(two_slots)
    two_slots.data.materials.append(other)
    two_slots.data.materials.append(material)
    two_slots.active_material_index = 0

    def poll(obj):
        with bpy.context.temp_override(active_object=obj):
            return bool(getattr(bpy.types, names).poll(bpy.context))

    check(poll(empty), "poll: collection instance of a model")
    check(poll(plane), "poll: our material in the active slot")
    check(poll(two_slots), "poll: our material in another slot")
    mesh = next(o for o in made if o.type == "MESH")
    check(poll(mesh), "poll: made-real model object")
    check(not poll(light), "poll: a light with nothing of ours is hidden")
    check(not poll(None), "poll: no active object is hidden, not an error")
    check(not poll(bpy.data.objects.new("plain", None)), "poll: a plain empty is hidden")
    check(bpy.context.scene.world is world, "(the scene world is ours...)")
    check(not poll(light) and not poll(None), "...and still never shows the HDRI in the Item tab")

    result = draw_panel(names, active_object=plane)
    check(result is not None and result[0] is not None, "draw: texture header and body")
    props, ops, labels = drawn(result[1])
    check(props == TEXTURE_UV, "draw: texture rows in the Item tab", str(props))
    check(fixtures.TEXTURE in drawn(result[0])[2], "draw: header names the asset, without a prefix")
    result = draw_panel(names, active_object=empty)
    check(drawn(result[1])[0][:1] == ["pha_model_brightness"] and "object.duplicates_make_real" in drawn(result[1])[1], "draw: instanced model with Edit Asset")
    result = draw_panel(names, active_object=mesh)
    check("object.duplicates_make_real" not in drawn(result[1])[1], "draw: made-real model has no Edit Asset")
    result = draw_panel(names, active_object=two_slots)
    check(drawn(result[1])[0] == TEXTURE_UV, "draw: our material in another slot")


def fake_context(m, asset):
    return SimpleNamespace(
        area=SimpleNamespace(ui_type="ASSETS"),
        asset=asset,
        scene=bpy.context.scene,
        preferences=bpy.context.preferences,
        window_manager=bpy.context.window_manager,
    )


def test_browser_panel():
    m = setup()
    cls = bpy.types.PHA_PT_browser_asset
    check(cls.bl_order == 0 and bpy.types.PHA_PT_sidebar.bl_order == 10, "bl_order: browser panel 0, sidebar 10")
    check("HIDE_HEADER" in cls.bl_options, "the browser panel has no header")

    def fake(slug):
        return SimpleNamespace(full_library_path=str(fixtures.asset_dir(slug) / f"{slug}.blend"), name=slug)

    def draw(ctx):
        layout = FakeLayout()
        class Proxy:
            pass
        proxy = Proxy()
        proxy.layout = layout
        cls.draw(proxy, ctx)
        return layout

    check(cls.poll(fake_context(m, None)) is False, "poll: nothing selected")
    check(cls.poll(SimpleNamespace(area=None, asset=fake(fixtures.TEXTURE), scene=bpy.context.scene, preferences=bpy.context.preferences)) is False, "poll: no area does not raise")
    check(cls.poll(fake_context(m, SimpleNamespace(full_library_path="", name="x"))) is False, "poll: an asset of the current file is not ours")
    check(cls.poll(fake_context(m, SimpleNamespace(full_library_path=r"C:\elsewhere\x\x.blend", name="x"))) is False, "poll: an asset outside the library")

    # Not in the file: the title and the info only, none of the removed texts
    ctx = fake_context(m, fake(fixtures.TEXTURE))
    check(cls.poll(ctx), "poll: a library asset")
    layout = draw(ctx)
    props, ops, labels = drawn(layout)
    texts = [str(x) for x in labels + [kw.get("text") for n, a, kw in layout.log]]
    check(props == [], "not in file: no controls")
    check(not any(t in ("On disk", "In this file", "Not in this file") or t.startswith(("Drag into", "On disk", "Not in this")) for t in texts), "not in file: none of the removed status texts", str(texts))
    check(fixtures.TEXTURE in texts and "Texture" in texts, "not in file: title row with the slug and the type", str(texts))
    check(any("Author" in t for t in texts), "not in file: info is drawn")

    # In the file
    material, plane = fixtures.append_texture()
    m.targets.clear_caches()
    layout = draw(ctx)
    props, ops, labels = drawn(layout)
    check(props == TEXTURE_UV, "in file: the controls", str(props))
    texts = [str(kw.get("text")) for n, a, kw in layout.log]
    check(not any(t.startswith(("In this file", "Not in this", "Drag into", "On disk")) for t in texts), "in file: none of the removed status texts")
    check(any(n == "menu" and a[0] == "PHA_MT_resolution_switch_texture" for n, a, kw in layout.log), "in file: the title row has the resolution menu")
    check(m.targets.resolve_asset_in_file(ctx).id == material, "the resolver finds the material")

    world = fixtures.append_hdri(assign_to_scene=False)
    ctx = fake_context(m, fake(fixtures.HDRI))
    m.targets.clear_caches()
    check(m.targets.resolve_asset_in_file(ctx).id == world, "HDRI found even when it is not the scene's world")
    other = fixtures.append_hdri.__call__  # noqa: F841
    col, empty = fixtures.append_model(fixtures.MODEL_MULTI)
    ctx = fake_context(m, fake(fixtures.MODEL_MULTI))
    m.targets.clear_caches()
    target = m.targets.resolve_asset_in_file(ctx)
    check(target is not None and target.id == col and target.kind == "MODEL", "a model finds its collection")
    check(drawn(draw(ctx))[0][:1] == ["pha_model_brightness"], "model in file: Adjust rows")
    bpy.data.objects.remove(empty)
    bpy.data.collections.remove(col)
    for mat in m.targets.materials_of_asset(m.targets.asset_blend_of(col) if False else fixtures.asset_dir(fixtures.MODEL_MULTI) / f"{fixtures.MODEL_MULTI}.blend"):
        bpy.data.materials.remove(mat)
    m.targets.clear_caches()
    check(m.targets.resolve_asset_in_file(ctx).id is None, "removed from the file: not in file again")


def test_register_unregister():
    fixtures.setup_library()
    fixtures.load_addon()
    import addon_utils

    pkg = fixtures.PACKAGE
    check(hasattr(bpy.types.World, "pha_hdri_gamma") and hasattr(bpy.types.Collection, "pha_model_tint"), "properties are registered")
    addon_utils.disable(pkg, default_set=True)
    check(not hasattr(bpy.types.World, "pha_hdri_gamma") and not hasattr(bpy.types.Material, "pha_tiling") and not hasattr(bpy.types.Collection, "pha_model_tint"), "disabling the add-on removes every property")
    check(not hasattr(bpy.types, "PHA_PT_view3d_asset") and not hasattr(bpy.types, "PHA_PT_browser_asset"), "...and both new panels")
    addon_utils.enable(pkg, default_set=True)
    check(hasattr(bpy.types, "PHA_PT_view3d_asset") and hasattr(bpy.types.Material, "pha_tiling"), "it enables again")


if __name__ == "__main__":
    fixtures.run(
        test_hdri_proxies,
        test_texture_proxies,
        test_model_proxies,
        test_hdri_section,
        test_texture_sections,
        test_unexpected_tree,
        test_model_section,
        test_hdri_reset,
        test_texture_reset_per_section,
        test_mapping_reset_from_box,
        test_model_reset,
        test_reset_operator,
        test_view3d_panel,
        test_browser_panel,
        test_register_unregister,
    )
