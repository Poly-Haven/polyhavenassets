"""Real-window check that the resolution menu in the asset browser panel's title row opens populated and works.

Not part of the headless run (python tests/run.py --gui gui_browser_menu). It selects a texture that is in the file in the
asset browser, clicks the resolution menu in the panel's title row, checks that the menu drew its items (one per resolution,
for the panel's own asset), takes a screenshot of the screen with the menu open (PHA_SHOTS_DIR, fixed_browser_resolution_menu_
<4.5|5.3>.png), picks 2K with the keyboard and checks that the real pha.resolution_switch changed the material.

The headless FakeLayout cannot see this bug class by itself: Blender gives a sub-layout the context pointers its parent has when
the sub-layout is created, and the title row used to set the pointer after creating the sub-row holding the menu, so the menu
opened empty (the asset browser has no context.material to fall back on).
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
RESULT = {"passed": 0, "failed": 0}
state = {"menu_draws": [], "items": 0}


def log(text):
    print(text)
    sys.stdout.flush()


def check(condition, name, detail=""):
    RESULT["passed" if condition else "failed"] += 1
    log(f"{'PASS' if condition else 'FAIL'} {name}" + (f": {detail}" if detail and not condition else ""))


def window():
    return bpy.context.window_manager.windows[0]


def event(type, value="PRESS", x=0, y=0, **mods):
    window().event_simulate(type=type, value=value, x=x, y=y, **mods)


def hover(x, y):
    event("MOUSEMOVE", "NOTHING", x, y)


def click(x, y):
    hover(x, y)
    event("LEFTMOUSE", "PRESS", x, y)
    event("LEFTMOUSE", "RELEASE", x, y)


def key(type, x, y):
    event(type, "PRESS", x, y)
    event(type, "RELEASE", x, y)


def region(kind):
    return next(r for r in state["area"].regions if r.type == kind)


def step_setup():
    fixtures.setup_library()
    # A catalog file in the library (test_milestones' Fetch copies one in) puts the catalog tree in the sidebar's place,
    # and the title row this test clicks is then not there
    (fixtures.LIBRARY / "blender_assets.cats.txt").unlink(missing_ok=True)
    for slug in fixtures.ALL_FIXTURES:
        fixtures.add_resolution(slug, "2k")
    fixtures.load_addon()
    fixtures.new_scene()
    state["material"], _plane = fixtures.append_texture()
    state["name"] = state["material"].name
    state["area"] = max(window().screen.areas, key=lambda a: a.width * a.height)
    menus = fixtures.addon_module("ui.MT_resolution_switch")
    original, original_size = menus._draw, menus.filesize

    def counting_draw(self, context, target):  # observes only: the menu and the operator are the add-on's own
        state["menu_draws"].append(None if target is None else (target.kind, target.asset_id))
        return original(self, context, target)

    def counting_size(*args):
        state["items"] += 1
        return original_size(*args)

    menus._draw, menus.filesize = counting_draw, counting_size
    bpy.ops.ed.undo_push(message="gui setup")


def step_browser_open():
    state["area"].ui_type = "ASSETS"


def step_browser():
    params = state["area"].spaces.active.params
    names = [lib.name for lib in bpy.context.preferences.filepaths.asset_libraries]
    params.asset_library_reference = "Poly Haven" if "Poly Haven" in names else "ALL"
    params.filter_search = "rocky"


def step_select_asset():
    reg = region("WINDOW")
    click(reg.x + 70, reg.y + reg.height - 70)


def step_find_menu():
    reg = region("TOOLS")
    top = reg.y + reg.height
    state["candidates"] = [(reg.x + reg.width - 33, y) for y in range(top - 100, top - 180, -4)]


def step_open_menu():
    """Click down the title row until the resolution menu draws; True when it has."""
    if state["menu_draws"]:
        return True
    if "clicked" in state:
        key("ESC", *state["clicked"])
    if not state["candidates"]:
        return True
    state["clicked"] = state["candidates"].pop(0)
    click(*state["clicked"])
    return False


def step_menu_open_checks():
    check(bool(state["menu_draws"]), "the resolution menu opened from the asset browser title row")
    if state["menu_draws"]:
        check(state["menu_draws"][-1] == ("TEXTURE", fixtures.TEXTURE), "the menu drew for the panel's own asset", str(state["menu_draws"][-1]))
    check(state["items"] >= 2, "the menu drew one item per resolution (1K and 2K)", f"{state['items']} items")
    screenshot_with_popup()


def screenshot_with_popup():
    """A popup menu is not part of the window screenshot Blender can take itself (bpy.ops.screen.screenshot leaves it out),
    so the picture is taken from the screen: the window sits at 100,100 (see run.py), 1500 x 900 inside the title bar."""
    import subprocess

    SHOTS.mkdir(parents=True, exist_ok=True)
    path = SHOTS / f"fixed_browser_resolution_menu_{VERSION}.png"
    window_ = window()
    script = (
        "Add-Type -AssemblyName System.Drawing, System.Windows.Forms;"
        "$p = Get-Process -Id %d;"
        "Add-Type -TypeDefinition 'using System;using System.Runtime.InteropServices;public struct R{public int L,T,Rt,B;}"
        "public class W{[DllImport(\"user32.dll\")]public static extern bool GetClientRect(IntPtr h,out R r);"
        "[DllImport(\"user32.dll\")]public static extern bool ClientToScreen(IntPtr h,ref System.Drawing.Point p);}' -ReferencedAssemblies System.Drawing;"
        "$h = $p.MainWindowHandle; $r = New-Object R; [W]::GetClientRect($h,[ref]$r) | Out-Null;"
        "$pt = New-Object System.Drawing.Point(0,0); [W]::ClientToScreen($h,[ref]$pt) | Out-Null;"
        "$bmp = New-Object System.Drawing.Bitmap($r.Rt,$r.B);"
        "$g = [System.Drawing.Graphics]::FromImage($bmp); $g.CopyFromScreen($pt.X,$pt.Y,0,0,$bmp.Size);"
        "$bmp.Save('%s'); $g.Dispose(); $bmp.Dispose()"
    ) % (os.getpid(), str(path))
    done = subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, text=True, timeout=60)
    log(f"screenshot {path} {done.stderr.strip()[:300]}")


def step_pick_2k():
    x, y = state["clicked"]
    key("DOWN_ARROW", x, y)
    key("DOWN_ARROW", x, y)
    key("RET", x, y)


def step_check_switched():
    material = bpy.data.materials[state["name"]]
    check(material.get("res") == "2k", "picking 2K in the menu switched the material's resolution", str(material.get("res")))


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
        result = fn()
        if result is False:  # a polling step: run it again
            steps.insert(0, (delay, fn))
        return delay
    except Exception:
        log("EXCEPTION " + traceback.format_exc())
        RESULT["failed"] += 1
        bpy.ops.wm.quit_blender()
        return None


state["steps"] = [
    (1.0, step_setup),
    (1.0, lambda: key("ESC", 400, 700)),  # dismiss the splash screen
    (1.5, step_browser_open),
    (1.0, step_browser),
    (1.5, step_select_asset),
    (1.0, step_find_menu),
    (0.5, step_open_menu),
    (1.0, step_menu_open_checks),
    (0.5, step_pick_2k),
    (4.0, step_check_switched),
]
bpy.app.timers.register(driver, first_interval=2.0)
