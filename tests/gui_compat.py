"""Checks that need a real Blender window. Not run with the headless tests; run it with

    python tests/run.py --gui

It opens a window, drives it with simulated events (the click positions are laid out for a 1500x900 window) and
quits. Results go to the console and to gui_compat.log in the work folder.
Checks:
  1. context.asset is the active asset in the asset browser's left (TOOLS) region.
  2. The shared draw function runs with a real UILayout in a 3D view Item-tab style panel (header and body).
  3. A menu opened from the panel's header sees the panel's context pointer (pha_target_id), and an operator
     chosen from it acts on that target although the 3D view has no context.material.
  4. A property with a get/set that changes the node tree, edited in the UI, pushes an undo step that takes the
     node change back (Ctrl+Z) and brings it back (Ctrl+Shift+Z).
"""

import os
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bpy  # noqa: E402
import fixtures  # noqa: E402

LOG = Path(os.environ.get("PHA_TEST_WORK", r"E:\pha_tests")) / "gui_compat.log"
SHOTS = Path(os.environ.get("PHA_TEST_WORK", r"E:\pha_tests")) / "shots"

lines = []
state = {}


def log(text):
    print(text)
    sys.stdout.flush()
    lines.append(text)


def check(condition, name, detail=""):
    log(f"{'PASS' if condition else 'FAIL'} {name}" + (f": {detail}" if detail and not condition else ""))
    state["failed" if not condition else "passed"] = state.get("failed" if not condition else "passed", 0) + 1


def window():
    return bpy.context.window_manager.windows[0]


def click(x, y):
    w = window()
    w.event_simulate(type="MOUSEMOVE", value="NOTHING", x=x, y=y)
    w.event_simulate(type="LEFTMOUSE", value="PRESS", x=x, y=y)
    w.event_simulate(type="LEFTMOUSE", value="RELEASE", x=x, y=y)


def key(type, ctrl=False, shift=False, x=None, y=None):
    w = window()
    kw = {} if x is None else {"x": x, "y": y}
    w.event_simulate(type=type, value="PRESS", ctrl=ctrl, shift=shift, **kw)
    w.event_simulate(type=type, value="RELEASE", ctrl=ctrl, shift=shift, **kw)


def screenshot(name):
    SHOTS.mkdir(parents=True, exist_ok=True)
    path = str(SHOTS / f"{name}.png")
    with bpy.context.temp_override(window=window(), screen=window().screen):
        bpy.ops.screen.screenshot(filepath=path)
    log(f"screenshot {path}")


def area_of(type_):
    return next(a for a in window().screen.areas if a.type == type_)


# --- The panel under test --------------------------------------------------------------------------------------


def register_test_panel():
    panel_module = fixtures.addon_module("ui.asset_panel")
    targets = fixtures.addon_module("utils.targets")
    seen = state.setdefault("seen", {"header_layout": [], "body_layout": [], "menu_pointer": [], "menu_target": []})

    class PHATEST_PT_item(bpy.types.Panel):
        bl_label = " "
        bl_space_type = "VIEW_3D"
        bl_region_type = "UI"
        bl_category = "Item"
        bl_options = {"HEADER_LAYOUT_EXPAND"}

        @classmethod
        def poll(cls, context):
            return targets.resolve_item_target(context) is not None

        def draw_header(self, context):
            target = targets.resolve_item_target(context)
            seen["header_layout"].append(type(self.layout).__name__)
            panel_module.draw_asset_header(self.layout, context, target)

        def draw(self, context):
            target = targets.resolve_item_target(context)
            seen["body_layout"].append(type(self.layout).__name__)
            self.layout.prop(target.id, "pha_undo_test", text="Undo test")  # first: the real panel is tall, the rest is below the fold
            panel_module.draw_asset_panel(self.layout, context, target, panel_module.VIEW3D)

    # The add-on's own Item tab panel draws the same thing at the top of the tab; take it out so the test panel is where the
    # click positions below expect it (the real panels are checked by gui_panels.py)
    bpy.utils.unregister_class(bpy.types.PHA_PT_view3d_asset)
    bpy.utils.register_class(PHATEST_PT_item)

    # Spy on what a menu sees when it is drawn
    original = targets.context_target

    def spy(context, kind):
        seen["menu_pointer"].append(getattr(context, "pha_target_id", None))
        target = original(context, kind)
        seen["menu_target"].append(target)
        return target

    targets.context_target = spy
    menus = fixtures.addon_module("ui.MT_resolution_switch")
    menus.targets.context_target = spy

    def get(self):
        return any(n.name == "PHA Undo Test" for n in self.node_tree.nodes)

    def set_(self, value):
        nodes = self.node_tree.nodes
        if value and not get(self):
            nodes.new("ShaderNodeValue").name = "PHA Undo Test"
        elif not value and get(self):
            nodes.remove(nodes["PHA Undo Test"])

    bpy.types.Material.pha_undo_test = bpy.props.BoolProperty(get=get, set=set_)


# --- Steps ----------------------------------------------------------------------------------------------------


def step_setup():
    fixtures.setup_library()
    fixtures.add_resolution(fixtures.TEXTURE, "2k")
    fixtures.load_addon()
    fixtures.new_scene()
    material, plane = fixtures.append_texture()
    fixtures.select(plane)
    state["material"], state["plane"] = material, plane
    register_test_panel()
    area = area_of("VIEW_3D")
    area.spaces.active.show_region_ui = True
    state["area"] = area
    state["region"] = next(r for r in area.regions if r.type == "UI")
    # Scripted changes push no undo step of their own; without this Ctrl+Z would go back past the fixtures
    bpy.ops.ed.undo_push(message="test setup")
    region = state["region"]
    log(f"UI region at {region.x},{region.y} {region.width}x{region.height}; window {window().width}x{window().height}")


def step_asset_browser():
    """Check 1: context.asset in the asset browser."""
    key("ESC", x=400, y=700)  # dismiss the splash screen
    area = area_of("VIEW_3D")  # the biggest area, so the file list has room
    state["old_ui_type"] = (area, area.ui_type)
    seen = state.setdefault("asset_seen", [])
    context_asset = bpy.context

    class PHATEST_PT_asset(bpy.types.Panel):
        bl_label = "PHA test"
        bl_space_type = "FILE_BROWSER"
        bl_region_type = "TOOLS"

        def draw(self, context):
            asset = getattr(context, "asset", None)
            seen.append((asset.name, asset.full_library_path) if asset else None)
            self.layout.label(text="test")

    bpy.utils.register_class(PHATEST_PT_asset)
    state["asset_panel_cls"] = PHATEST_PT_asset
    area.ui_type = "ASSETS"
    state["browser_area"] = area


def step_asset_browser_library():
    area = state["browser_area"]
    space = area.spaces.active
    names = [lib.name for lib in bpy.context.preferences.filepaths.asset_libraries]
    space.params.asset_library_reference = "Poly Haven" if "Poly Haven" in names else "ALL"
    log(f"asset browser open, library {space.params.asset_library_reference}")


def step_asset_browser_activate():
    """Click the asset's tile (found by position, laid out for --window-geometry 100 100 1500 900)."""
    area = state["browser_area"]
    space = area.spaces.active
    # Tiles are laid out in the order the listing gives them; rocky_terrain_02 is the fifth in our fixture library
    x = area.x + 727
    y = window().height - 110
    click(x, y)
    area.tag_redraw()


def step_asset_browser_check():
    screenshot("asset_browser")
    seen = state["asset_seen"]
    got = [s for s in seen if s]
    check(bool(seen), "asset browser TOOLS region drew our test panel")
    check(
        bool(got) and got[-1][0] == fixtures.TEXTURE,
        "context.asset is the active asset in the asset browser's left region",
        str(seen[-3:]),
    )
    if got:
        check(
            str(fixtures.LIBRARY).lower() in got[-1][1].lower(),
            "context.asset.full_library_path is inside the library",
            got[-1][1],
        )
    area, ui_type = state["old_ui_type"]
    area.ui_type = "VIEW_3D"
    bpy.utils.unregister_class(state["asset_panel_cls"])


def step_open_tab():
    """Make the PHATest tab current in the 3D view sidebar."""
    state["area"].tag_redraw()
    screenshot("tab_before")


def step_panel_check():
    seen = state["seen"]
    check("UILayout" in seen["header_layout"], "test Item-tab panel drew its header with a real UILayout", str(seen["header_layout"][:2]))
    check("UILayout" in seen["body_layout"], "test Item-tab panel drew its body with a real UILayout", str(seen["body_layout"][:2]))
    screenshot("panel")


DIALOG_OK = (1095, 873)  # set from the screenshot of the dialog
H = 900  # window height; the layout below is for --window-geometry 100 100 1500 900 (screen y is top-down)


def step_open_menu():
    state["seen"]["menu_pointer"].clear()
    click(1162, H - 484)


def step_menu_check():
    screenshot("menu")
    ptrs = state["seen"]["menu_pointer"]
    check(bool(ptrs), "the resolution menu was opened from the panel header")
    check(
        bool(ptrs) and ptrs[-1] == state["material"],
        "the menu sees the panel's pha_target_id although the 3D view has no context.material",
        str(ptrs[-2:]),
    )


def step_pick_2k():
    click(1194, H - 527)


def step_pick_2k_check():
    material = state["material"]
    check(material.get("res") == "2k", "choosing 2K in the menu switched the material via the pointer", str(material.get("res")))
    paths = [n.image.filepath for n in material.node_tree.nodes if getattr(n, "image", None)]
    check(bool(paths) and all("_2k." in p for p in paths), "the material's images are now 2k", str(paths))


def has_undo_node():
    material = bpy.data.materials[fixtures.TEXTURE]  # undo replaces the datablocks, so look it up again
    return any(n.name == "PHA Undo Test" for n in material.node_tree.nodes)


def step_undo_click():
    check(not has_undo_node(), "undo test starts without the injected node")
    click(981, H - 514)  # the Undo test checkbox, the first row of the panel body


def step_undo_check_set():
    check(has_undo_node(), "ticking the UI checkbox ran the setter and added the node")
    check("pha_undo_test" not in bpy.data.materials[fixtures.TEXTURE].keys(), "the get/set property stores nothing on the material")
    key("Z", ctrl=True, x=600, y=H - 400)  # over the 3D view


def step_undo_check_undone():
    check(not has_undo_node(), "Ctrl+Z took the setter's node change back (the UI edit pushed a memfile step)")
    key("Z", ctrl=True, shift=True, x=600, y=H - 400)


def step_undo_check_redone():
    check(has_undo_node(), "Ctrl+Shift+Z brought it back")


def step_dialog_open():
    """Check 6: does the panel's pointer survive into the displacement dialog's execute (3D view: no context.material)?"""
    mod = fixtures.addon_module("operators.tex_displacement_setup")
    state["dialog_seen"] = seen = []
    original = mod.context_material

    def spy(context):
        seen.append((getattr(context, "pha_target_id", None) is not None, getattr(context, "material", None) is not None))
        return original(context)

    mod.context_material = spy
    click(1150, H - 758)  # Set up displacement...


def step_dialog_shot():
    screenshot("dialog")


def step_dialog_hover():
    window().event_simulate(type="MOUSEMOVE", value="NOTHING", x=DIALOG_OK[0], y=H - DIALOG_OK[1])


def step_dialog_ok():
    click(DIALOG_OK[0], H - DIALOG_OK[1])


def step_dialog_check():
    plane = bpy.data.objects[f"{fixtures.TEXTURE}_plane"]
    types = [m.type for m in plane.modifiers]
    method = plane.active_material.displacement_method if hasattr(plane.active_material, "displacement_method") else None
    # The dialog's default is Material displacement (the render method) in EEVEE, Modifier (Subsurf) is the other choice
    check("SUBSURF" in types or method in ("DISPLACEMENT", "BOTH"), "displacement dialog's execute set up the panel's material from the Item tab", f"{types} {method}")
    seen = state["dialog_seen"]
    log(f"INFO dialog calls (pointer, context.material): {seen}")


def step_properties_setup():
    """Check 5: the three existing Properties panels draw their headers through the shared function.
    (PHA_PT_asset_model says bl_context = "data", but as a child of OBJECT_PT_context_object it is drawn in the
    Object tab, which is where Blender puts it; that is how it has always behaved.)"""
    panel_module = fixtures.addon_module("ui.asset_panel")
    calls = state["props_calls"] = []
    original = panel_module.draw_asset_header

    def spy(layout, context, target):
        calls.append((target.kind, type(layout).__name__, type(context.space_data).__name__))
        return original(layout, context, target)

    panel_module.draw_asset_header = spy
    state["world"] = fixtures.append_hdri()
    state["col"], state["empty"] = fixtures.append_model(fixtures.MODEL_MULTI)
    state["props_area"] = area_of("PROPERTIES")


def step_properties_tab(tab):
    def run():
        state["props_calls"].clear()
        if tab == "OBJECT":
            fixtures.select(state["empty"])
        elif tab == "MATERIAL":
            fixtures.select(bpy.data.objects[f"{fixtures.TEXTURE}_plane"])  # undo replaced the datablocks
        state["props_area"].tag_redraw()
        state["steps"].insert(0, (1.0, set_tab))  # the tab only exists once the selection has redrawn

    def set_tab():
        state["props_calls"].clear()
        state["props_area"].spaces.active.context = tab
        state["props_area"].tag_redraw()

    return run


def step_properties_check(tab, kind):
    def run():
        calls = state["props_calls"]
        check(
            any(c[0] == kind and c[1] == "UILayout" and c[2] == "SpaceProperties" for c in calls),
            f"Properties {tab} tab: the {kind} panel drew its header in a real Properties editor",
            str(calls[:3]),
        )

    return run


def finish():
    check(True, "gui session finished")
    LOG.write_text("\n".join(lines))
    log(f"SUMMARY {state.get('passed', 0)} passed, {state.get('failed', 0)} failed")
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
        state["failed"] = state.get("failed", 0) + 1
        LOG.write_text("\n".join(lines))
        bpy.ops.wm.quit_blender()
        return None


def start():
    state["steps"] = [
        (1.0, step_setup),
        (1.0, step_asset_browser),
        (1.5, step_asset_browser_library),
        (2.0, step_asset_browser_activate),
        (2.0, step_asset_browser_check),
        (1.0, step_open_tab),
        (1.0, step_panel_check),
        (1.0, step_open_menu),
        (1.0, step_menu_check),
        (1.0, step_pick_2k),
        (1.5, step_pick_2k_check),
        (1.0, step_undo_click),
        (1.0, step_undo_check_set),
        (1.0, step_undo_check_undone),
        (1.0, step_undo_check_redone),
        (1.0, step_dialog_open),
        (1.0, step_dialog_shot),
        (0.5, step_dialog_hover),
        (1.0, step_dialog_ok),
        (1.5, step_dialog_check),
        (1.0, step_properties_setup),
        (1.0, step_properties_tab("MATERIAL")),
        (1.0, step_properties_check("MATERIAL", "TEXTURE")),
        (1.0, step_properties_tab("WORLD")),
        (1.0, step_properties_check("WORLD", "HDRI")),
        (1.0, step_properties_tab("OBJECT")),
        (1.0, step_properties_check("OBJECT", "MODEL")),
    ]
    bpy.app.timers.register(driver, first_interval=2.0)


start()
