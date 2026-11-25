"""Checks that need a real Blender window. Not run with the headless tests; run it with

    python tests/run.py --gui

It opens a window, drives it with simulated events (the click positions are laid out for a 1500x900 window) and
quits. Results go to the console and to gui_compat.log in the work folder.
Checks:
  1. context.asset is the active asset in the asset browser's left (TOOLS) region.
  2. A property with a get/set that changes the node tree, edited in the UI, pushes an undo step that takes the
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
    class PHATEST_PT_item(bpy.types.Panel):
        bl_label = "PHA undo test"
        bl_space_type = "VIEW_3D"
        bl_region_type = "UI"
        bl_category = "Item"

        def draw(self, context):
            state.setdefault("body_layout", []).append(type(self.layout).__name__)
            self.layout.prop(context.active_object.active_material, "pha_undo_test", text="Undo test")

    bpy.utils.register_class(PHATEST_PT_item)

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
    region = state["region"]
    state["area"].tag_redraw()
    screenshot("tab_before")


def step_panel_check():
    check("UILayout" in state.get("body_layout", []), "a test panel drew with a real UILayout")
    screenshot("panel")


H = 900  # window height; the layout below is for --window-geometry 100 100 1500 900 (screen y is top-down)


def has_undo_node():
    material = bpy.data.materials[fixtures.TEXTURE]  # undo replaces the datablocks, so look it up again
    return any(n.name == "PHA Undo Test" for n in material.node_tree.nodes)


def step_undo_click():
    check(not has_undo_node(), "undo test starts without the injected node")
    click(981, H - 514)


def step_undo_check_set():
    check(has_undo_node(), "ticking the UI checkbox ran the setter and added the node")
    check("pha_undo_test" not in bpy.data.materials[fixtures.TEXTURE].keys(), "the get/set property stores nothing on the material")
    key("Z", ctrl=True, x=600, y=H - 400)  # over the 3D view


def step_undo_check_undone():
    check(not has_undo_node(), "Ctrl+Z took the setter's node change back (the UI edit pushed a memfile step)")
    key("Z", ctrl=True, shift=True, x=600, y=H - 400)


def step_undo_check_redone():
    check(has_undo_node(), "Ctrl+Shift+Z brought it back")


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
        (1.0, step_undo_click),
        (1.0, step_undo_check_set),
        (1.0, step_undo_check_undone),
        (1.0, step_undo_check_redone),
    ]
    bpy.app.timers.register(driver, first_interval=2.0)


start()
