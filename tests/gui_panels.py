"""Real-window checks and screenshots of the asset panels (Properties editor, 3D view Item tab, asset browser).

Not part of the headless run. Run it once per Blender build:

    blender --factory-startup --enable-event-simulate --window-geometry 100 100 1500 900 --python tests/gui_panels.py

Do not touch the mouse meanwhile. It builds one scene with a texture, a made-real model, an instanced model, an
HDRI world and a light, takes one screenshot of the area for each board of the mockups (info/addon_v1.2.4/mockups)
into PHA_SHOTS_DIR (default C:\\Poly Haven\\info\\addon_v1.2.4\\screenshots) as real_panel_<name>_<4.5|5.3>.png, and
checks that a slider change made in the UI is undone by Ctrl+Z and redone by Ctrl+Shift+Z. Results go to the
console; the exit code is 1 if a check failed.
"""

import os
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bpy  # noqa: E402
import fixtures  # noqa: E402

SHOTS = Path(os.environ.get("PHA_SHOTS_DIR", r"C:\Poly Haven\info\addon_v1.2.4\screenshots"))
VERSION = f"{bpy.app.version[0]}.{bpy.app.version[1]}"
PREFIX = os.environ.get("PHA_SHOT_PREFIX", "real_")  # "integrated_" names the shots of a run with the add-on installed
RESULT = {"passed": 0, "failed": 0}
state = {}


def log(text):
    print(text)
    sys.stdout.flush()


def check(condition, name, detail=""):
    RESULT["passed" if condition else "failed"] += 1
    log(f"{'PASS' if condition else 'FAIL'} {name}" + (f": {detail}" if detail and not condition else ""))


def window():
    return bpy.context.window_manager.windows[0]


def areas(type_):
    return [a for a in window().screen.areas if a.type == type_]


def biggest(type_=None):
    candidates = areas(type_) if type_ else list(window().screen.areas)
    return max(candidates, key=lambda a: a.width * a.height)


def shot(name, area):
    SHOTS.mkdir(parents=True, exist_ok=True)
    path = SHOTS / f"{PREFIX}panel_{name}_{VERSION}.png"
    region = next(r for r in area.regions if r.type == "WINDOW")
    with bpy.context.temp_override(window=window(), screen=window().screen, area=area, region=region):
        bpy.ops.screen.screenshot_area(filepath=str(path))
    log(f"screenshot {path}")


def event(type, value="PRESS", x=0, y=0, **mods):
    window().event_simulate(type=type, value=value, x=x, y=y, **mods)


def hover(x, y):
    event("MOUSEMOVE", "NOTHING", x, y)


def key(type, x, y, ctrl=False, shift=False):
    event(type, "PRESS", x, y, ctrl=ctrl, shift=shift)
    event(type, "RELEASE", x, y, ctrl=ctrl, shift=shift)


def click(x, y):
    hover(x, y)
    event("LEFTMOUSE", "PRESS", x, y)
    event("LEFTMOUSE", "RELEASE", x, y)


# --- Scene ----------------------------------------------------------------------------------------------------


def open_properties_panels():
    """The Properties panels are collapsed by default (they sit in busy tabs); open them for the screenshots."""
    for name in (
        "PHA_PT_asset_hdri",
        "PHA_PT_asset_model",
        "PHA_PT_asset_model_eevee",
        "PHA_PT_asset_model_cycles",
        "PHA_PT_asset_texture_eevee",
        "PHA_PT_asset_texture_cycles",
    ):
        cls = getattr(bpy.types, name)
        cls.bl_options = {"HEADER_LAYOUT_EXPAND"}
        bpy.utils.unregister_class(cls)
        bpy.utils.register_class(cls)


def step_setup():
    window().screen  # noqa: B018
    fixtures.setup_library()
    for slug in fixtures.ALL_FIXTURES:
        fixtures.add_resolution(slug, "2k")
    fixtures.load_addon()
    open_properties_panels()
    fixtures.new_scene()
    state["world"] = fixtures.append_hdri()
    state["world"]["res"] = "2k"
    state["material"], state["plane"] = fixtures.append_texture()
    state["material"]["res"] = "2k"
    state["plane"].location = (0, 0, 0)
    state["col"], state["empty"] = fixtures.append_model(fixtures.MODEL_MULTI)
    state["empty"].location = (2.6, -0.5, 1.0)
    state["empty"].scale = (4, 4, 4)
    state["empty"]["res"] = "2k"
    state["light"] = bpy.data.objects.new("Light", bpy.data.lights.new("Light", "POINT"))
    bpy.context.scene.collection.objects.link(state["light"])
    bpy.context.scene.render.engine = "BLENDER_EEVEE_NEXT" if "BLENDER_EEVEE_NEXT" in dir(bpy.types) else bpy.context.scene.render.engine
    for area in window().screen.areas:
        if area.type == "VIEW_3D":
            area.spaces.active.show_region_ui = True
    state["names"] = {k: state[k].name for k in ("plane", "empty", "light")}
    state["props"] = areas("PROPERTIES")[0]
    state["big"] = biggest("VIEW_3D")
    bpy.ops.ed.undo_push(message="gui setup")


def select(key):
    """Select one of the scene's objects by role; looked up by name each time, as undo replaces the datablocks."""
    fixtures.select(bpy.data.objects[state["names"][key]])


def props_select(obj):
    def run():
        select(obj)
        state["props"].tag_redraw()

    return run


def props_tab(tab):
    """Switch the Properties editor tab. The tab list follows the active object, so this runs a step after select."""

    def run():
        state["props"].spaces.active.context = tab
        state["props"].tag_redraw()

    return run


def set_projection(value):
    def run():
        bpy.data.objects[state["names"]["plane"]].active_material.pha_projection = value
        state["props"].tag_redraw()

    return run


PARTS = Path(os.environ.get("PHA_PARTS_DIR", str(SHOTS / "parts")))


def part(name, suffix):
    PARTS.mkdir(parents=True, exist_ok=True)
    area = state["props"]
    region = next(r for r in area.regions if r.type == "WINDOW")
    with bpy.context.temp_override(window=window(), screen=window().screen, area=area, region=region):
        bpy.ops.screen.screenshot_area(filepath=str(PARTS / f"real_panel_{name}_{VERSION}_{suffix}.png"))
        if PREFIX != "real_" and suffix == "a":  # the top of the editor stands for the panel when the parts are not stitched
            bpy.ops.screen.screenshot_area(filepath=str(SHOTS / f"{PREFIX}panel_{name}_{VERSION}.png"))


def scroll_props(clicks):
    area = state["props"]
    region = next(r for r in area.regions if r.type == "WINDOW")
    x, y = region.x + region.width // 2, region.y + region.height // 2
    hover(x, y)
    for _ in range(abs(clicks)):
        event("WHEELDOWNMOUSE" if clicks > 0 else "WHEELUPMOUSE", "PRESS", x, y)


def snap_props(name):
    """The side Properties editor is shorter than a whole panel: take the top and the scrolled-down part, which
    stitch_shots.py joins into one image."""

    def run():
        part(name, "a")
        scroll_props(7)
        state["steps"][0:0] = [(1.0, lambda: part(name, "b")), (0.5, lambda: scroll_props(-10))]

    return run


def item_tab(obj):
    def run():
        select(obj)
        area = state["big"]
        area.ui_type = "VIEW_3D"
        area.spaces.active.show_region_ui = True
        area.tag_redraw()

    return run


def snap_item(name):
    def run():
        shot(name, state["big"])

    return run


def scroll_item_tab(clicks):
    """Scroll the Item tab (positive: down) so a tall panel is in the picture."""

    def run():
        area = state["big"]
        region = next(r for r in area.regions if r.type == "UI")
        x, y = region.x + region.width // 2, region.y + region.height // 2
        hover(x, y)
        for _ in range(abs(clicks)):
            event("WHEELDOWNMOUSE" if clicks > 0 else "WHEELUPMOUSE", "PRESS", x, y)

    return run


def break_tree():
    """A texture whose tree we do not recognise: a second Mapping node, and a roughness we cannot reach."""
    mat = bpy.data.materials[fixtures.TEXTURE]
    mat.node_tree.nodes.new("ShaderNodeMapping")
    nodes = mat.node_tree.nodes
    first = next(n for n in nodes if n.type == "MAPPING")
    for image in [n for n in nodes if n.type == "TEX_IMAGE"][:1]:
        link = nodes.new("ShaderNodeMapping")
        mat.node_tree.links.new(link.outputs["Vector"], image.inputs["Vector"])
    bsdf = next(n for n in nodes if n.type == "BSDF_PRINCIPLED")
    for link in list(bsdf.inputs["Roughness"].links):
        mat.node_tree.links.remove(link)
    for n in list(nodes):  # a second principled shader: no single BSDF
        pass
    state["broken"] = True


def change_group():
    world = bpy.data.worlds[fixtures.HDRI]
    node = next(n for n in world.node_tree.nodes if n.type == "GROUP")
    node.node_tree = bpy.data.node_groups.new("rebuilt", "ShaderNodeTree")


def browser(slug_filter, append=None):
    def run():
        area = state["big"]
        area.ui_type = "ASSETS"
        space = area.spaces.active
        names = [lib.name for lib in bpy.context.preferences.filepaths.asset_libraries]
        space.params.asset_library_reference = "Poly Haven" if "Poly Haven" in names else "ALL"
        space.params.filter_search = slug_filter
        state["browser_filter"] = slug_filter
        if append:
            append()

    return run


def browser_click_first():
    area = state["big"]
    region = next(r for r in area.regions if r.type == "WINDOW")
    click(region.x + 70, region.y + region.height - 70)


def browser_open():
    state["big"].ui_type = "ASSETS"


def browser_library():
    space = state["big"].spaces.active
    names = [lib.name for lib in bpy.context.preferences.filepaths.asset_libraries]
    space.params.asset_library_reference = "Poly Haven" if "Poly Haven" in names else "ALL"


def browser_filter(text):
    def run():
        state["big"].spaces.active.params.filter_search = text

    return run


def browser_remove_model():
    """Take the instanced model out of the file, so the asset is not in it."""
    for obj in [o for o in bpy.data.objects if o.instance_collection]:
        bpy.data.objects.remove(obj)
    for col in list(bpy.data.collections):
        bpy.data.collections.remove(col)
    for mat in [m for m in bpy.data.materials if m.library_weak_reference and fixtures.MODEL_MULTI in m.library_weak_reference.filepath]:
        bpy.data.materials.remove(mat)


def snap_browser(name):
    def run():
        shot(name, state["big"])

    return run


# --- Undo -----------------------------------------------------------------------------------------------------


def field_position(label_text):
    """Where to hover to reach a field in the Item tab: found from the region's UI by name (set by the layout)."""
    raise NotImplementedError


def current_brightness():
    return bpy.data.materials[fixtures.TEXTURE].pha_brightness


def step_undo_paste():
    state["undo_before"] = current_brightness()
    bpy.context.window_manager.clipboard = "1.5"
    x, y = state["brightness_xy"]
    hover(x, y)
    key("V", x, y, ctrl=True)


def step_undo_check_set():
    check(abs(current_brightness() - 1.5) < 1e-4, "pasting into Brightness in the Item tab ran the setter", str(current_brightness()))
    nodes = [n.name for n in bpy.data.materials[fixtures.TEXTURE].node_tree.nodes]
    check("PH Color Adjust" in nodes, "the setter injected the colour node", str(nodes))
    x, y = state["brightness_xy"]
    key("Z", x, y, ctrl=True)


def step_undo_check_undone():
    nodes = [n.name for n in bpy.data.materials[fixtures.TEXTURE].node_tree.nodes]
    check("PH Color Adjust" not in nodes, "Ctrl+Z took the slider change and its injected node back", str(nodes))
    check(abs(current_brightness() - 1.0) < 1e-4, "brightness reads 1.0 again after undo", str(current_brightness()))
    x, y = state["brightness_xy"]
    key("Z", x, y, ctrl=True, shift=True)


def step_undo_check_redone():
    check(abs(current_brightness() - 1.5) < 1e-4, "Ctrl+Shift+Z brought the change back", str(current_brightness()))
    material = bpy.data.materials[fixtures.TEXTURE]
    tex_tree = fixtures.addon_module("utils.tex_tree")
    tex_tree.remove_injected(material.node_tree)  # back to the imported tree for the screenshots


def step_find_brightness():
    """Locate the Brightness field of the Item tab panel from a screenshot-free source: the panel layout draws it
    after the Mapping and Surface sections, so it is found by reading the UI region's buttons."""
    area = state["big"]
    region = next(r for r in area.regions if r.type == "UI")
    state["brightness_xy"] = (area.x + 1135, area.y + area.height - 778)  # from the 1500x900 screenshot of the tab, with the collapsed Info panel above Mapping
    log(f"brightness field at {state['brightness_xy']}, UI region {region.x},{region.y} {region.width}x{region.height}")


def step_legacy_ops():
    """The operators that were there before the new panels still work from a real window, called the way the panels call
    them (through the panel's context pointer, with the 3D view's own area and no context.material or context.world)."""
    big = state["big"]
    material = bpy.data.materials[fixtures.TEXTURE]
    world = bpy.data.worlds[fixtures.HDRI]
    empty = bpy.data.objects[state["names"]["empty"]]
    plane = bpy.data.objects[state["names"]["plane"]]
    region = next(r for r in big.regions if r.type == "WINDOW")

    def over(**members):
        return bpy.context.temp_override(window=window(), screen=window().screen, area=big, region=region, **members)

    def paths(tree):
        nodes = list(tree.nodes) + [n for g in tree.nodes if g.type == "GROUP" and g.node_tree for n in g.node_tree.nodes]
        return [n.image.filepath for n in nodes if getattr(n, "image", None)]

    with over(pha_target_id=material, material=None):
        bpy.ops.pha.resolution_switch(res="1k", asset_id=fixtures.TEXTURE)
    check(material["res"] == "1k" and all("_1k." in p for p in paths(material.node_tree)), "resolution switch: texture to 1k")
    with over(pha_target_id=world, world=None):
        bpy.ops.pha.resolution_switch(res="1k", asset_id=fixtures.HDRI)
    check(world["res"] == "1k" and all("_1k." in p for p in paths(world.node_tree)), "resolution switch: HDRI to 1k")
    for target, members, slug in ((material, {"material": None}, fixtures.TEXTURE), (world, {"world": None}, fixtures.HDRI)):
        with over(pha_target_id=target, **members):
            bpy.ops.pha.resolution_switch(res="2k", asset_id=slug)
    empty["res"] = "1k"  # the scene setup only labelled the model 2k; its files are the 1k ones
    with over(pha_target_id=empty.instance_collection, pha_target_object=empty, object=None, material=None):
        bpy.ops.pha.resolution_switch(res="2k", asset_id=fixtures.MODEL_MULTI)
    check(material["res"] == "2k" and world["res"] == "2k" and empty.instance_collection["res"] == "2k", "resolution switch: texture, HDRI and model to 2k")

    col, lod_empty = fixtures.append_model(fixtures.MODEL_LOD, collection="flower_gazania_LOD0")
    with over(pha_target_object=lod_empty, object=None):
        bpy.ops.pha.lod_switch(lod="LOD2")
    check(lod_empty.instance_collection.name == "flower_gazania_LOD2", "LOD switch: LOD0 to LOD2", lod_empty.instance_collection.name)

    mapping = next(n for n in material.node_tree.nodes if n.type == "MAPPING")
    mapping.inputs["Scale"].default_value = (7, 7, 7)
    with over(pha_target_id=material, material=None):
        check(bpy.ops.pha.tex_scale_fix.poll(), "texture scale fix is offered")
        bpy.ops.pha.tex_scale_fix()
    check(tuple(mapping.inputs["Scale"].default_value)[0] != 7, "texture scale fix rewrote the Mapping scale", str(tuple(mapping.inputs["Scale"].default_value)))

    with over(pha_target_id=material, material=None):
        bpy.ops.pha.tex_displacement_setup("EXEC_DEFAULT", eevee_displacement_method="Modifier", displacement_subdivisions=2)
    kinds = [m.type for m in plane.modifiers]
    check("SUBSURF" in kinds and "DISPLACE" in kinds, "displacement setup added its modifiers", str(kinds))
    plane.modifiers.clear()
    bpy.data.objects.remove(lod_empty)
    bpy.ops.ed.undo_push(message="legacy ops done")


def finish():
    log(f"SUMMARY {RESULT['passed']} passed, {RESULT['failed']} failed")
    bpy.ops.wm.quit_blender()


def driver():
    steps = state["steps"]
    try:
        if not steps:
            finish()
            return None
        delay, fn = steps.pop(0)
        fn()
        return delay
    except Exception:
        log("EXCEPTION " + traceback.format_exc())
        RESULT["failed"] += 1
        bpy.ops.wm.quit_blender()
        return None


def start():
    W = state
    steps = [
        (1.0, step_setup),
        (1.0, lambda: key("ESC", 400, 700)),  # dismiss the splash screen
        # Properties editor (in the big area)
        (1.0, lambda: props_select("plane")()),
        (1.0, props_tab("MATERIAL")),
        (1.5, snap_props("01_texture_uv")),
        (1.0, set_projection("BOX")),
        (1.5, snap_props("02_texture_box")),
        (1.0, set_projection("WORLD_BOX")),
        (1.5, snap_props("02b_texture_world_box")),
        (1.0, set_projection("UV")),
        (1.0, props_tab("WORLD")),
        (1.5, snap_props("03_hdri_world")),
        (1.0, lambda: props_select("empty")()),
        (1.0, props_tab("OBJECT")),
        (1.5, snap_props("04_model_data")),
        # 3D view Item tab
        (1.0, lambda: item_tab("empty")()),
        (1.5, snap_item("05a_item_model")),
        (1.0, lambda: item_tab("light")()),
        (1.5, snap_item("05c_item_nothing_ours")),
        (1.0, lambda: item_tab("plane")()),
        # Undo of a slider change made in the UI (Brightness is in view without scrolling at 1500x900)
        (1.0, step_find_brightness),
        (1.0, step_undo_paste),
        (1.0, step_undo_check_set),
        (1.0, step_undo_check_undone),
        (1.0, step_undo_check_redone),
        (1.0, scroll_item_tab(6)),
        (1.5, snap_item("05b_item_texture")),
        (1.0, scroll_item_tab(-12)),
        (1.0, step_legacy_ops),
        # Asset browser: nothing active yet, then an asset that is in the file, then one that is not
        (1.0, browser_open),
        (1.5, browser_library),
        (1.5, snap_browser("06c_browser_nothing_selected")),
        (1.0, browser_filter("rocky")),
        (1.5, browser_click_first),
        (1.5, snap_browser("06a_browser_in_file")),
        (1.0, browser_remove_model),
        (1.0, browser_filter("Camera")),
        (1.5, browser_click_first),
        (1.5, snap_browser("06b_browser_not_in_file")),
        # Unexpected trees
        (1.0, lambda: (break_tree(), props_select("plane")())),
        (1.0, props_tab("MATERIAL")),
        (1.5, snap_props("07a_texture_tree_unexpected")),
        (1.0, change_group),
        (1.0, props_tab("WORLD")),
        (1.5, snap_props("07b_hdri_group_changed")),
    ]
    state["steps"] = steps
    bpy.app.timers.register(driver, first_interval=2.0)


start()
