"""Repeat Last (Shift+R) after Fetch and after resolution switches (one that downloads, one that does not), and Ctrl+Z
after those switches, in a real Blender window.

Not part of the headless run. Run it with tests/run.py --gui gui_repeat_last, or inside Blender (do not touch the mouse
meanwhile; it quits by itself):

    blender --factory-startup --enable-event-simulate --window-geometry 100 100 1500 900 \
        --python tests/gui_repeat_last.py

Both operators go modal (a thread and a timer) from their execute, and a modal operator that is registered for Repeat
Last used to crash Blender when Repeat Last ran its execute again on the stored operator. Same local stand-in server and
library as gui_fetch.py. Each step presses Shift+R over the asset browser, then the script has to stay alive: a later
timer step runs, the status bar is idle again and the test ends normally (a crash leaves no SUMMARY line).
"""

import os
import shutil
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bpy  # noqa: E402
import bulk_remote as br  # noqa: E402
import fixtures  # noqa: E402

WORK = fixtures.WORK / "repeat_last"
LIB = WORK / "fetch_lib"
RESULT = {"passed": 0, "failed": 0}
state = {}


def log(text):
    print(text)
    sys.stdout.flush()


def check(condition, name, detail=""):
    RESULT["passed" if condition else "failed"] += 1
    log(f"{'PASS' if condition else 'FAIL'} {name}" + (f": {detail}" if detail and not condition else ""))
    return bool(condition)


def window():
    return bpy.context.window_manager.windows[0]


def props():
    return bpy.context.window_manager.pha_props


def browser():
    return max(window().screen.areas, key=lambda a: a.width * a.height)


def fetch(**kwargs):
    area = browser()
    region = next(r for r in area.regions if r.type == "WINDOW")
    with bpy.context.temp_override(window=window(), screen=window().screen, area=area, region=region):
        return bpy.ops.pha.pull_from_polyhaven("EXEC_DEFAULT", **kwargs)


def built(slug):
    paths = fixtures.addon_module("utils.asset_paths")
    info = state["remote"].assets[slug]
    d = paths.asset_dir(LIB, slug, info["type"])
    return d, (d / "info.json").exists() and (d / f"{slug}.blend").exists() and (d / "thumbnail.webp").exists()


def listing():
    return sorted(str(p.relative_to(LIB)) for p in LIB.rglob("*") if p.is_file())


def step_setup():
    import requests

    fixtures.setup_library(fixtures.HDRI)
    fixtures.load_addon()
    shutil.rmtree(LIB, ignore_errors=True)
    LIB.mkdir(parents=True)
    next(l for l in bpy.context.preferences.filepaths.asset_libraries if l.name.lower() == "poly haven").path = str(LIB)
    state["remote"] = br.Remote()
    real_get = requests.get
    base = state["remote"].url

    def get(url, *a, **k):
        if url.startswith("https://api.polyhaven.com"):
            url = base + url[len("https://api.polyhaven.com"):]
        return real_get(url, *a, **k)

    requests.get = get
    state["real_get"] = real_get
    area = browser()
    area.ui_type = "ASSETS"


def step_library():
    browser().spaces.active.params.asset_library_reference = "Poly Haven"


def step_fetch():
    state["ret"] = fetch(asset_type="all")
    check(state["ret"] == {"RUNNING_MODAL"}, "Fetch starts as a modal job", str(state["ret"]))
    state["t0"] = __import__("time").monotonic()
    state["saw_progress"] = False


def step_check_built():
    for slug in br.ALL:
        d, ok = built(slug)
        found = sorted(p.name for p in d.glob("*")) if d.exists() else "missing"
        check(ok, f"{slug} is built (info.json, blend, thumbnail)", str(found))
    # The built blend really is a Poly Haven asset
    slug = "white_marble"
    d, _ = built(slug)
    with bpy.data.libraries.load(str(d / f"{slug}.blend"), assets_only=True) as (data_from, _):
        names = list(data_from.materials)
    check(slug in names, "the built blend holds the marked material asset", str(names))

def last_operator():
    ops = bpy.context.window_manager.operators
    return ops[-1].bl_idname if len(ops) else None


def shift_r(area=None):
    """Repeat Last the way a user does it: Shift+R with the mouse over the asset browser (or the given area)."""
    area = area or browser()
    x, y = area.x + area.width // 2, area.y + area.height // 2
    window().event_simulate(type="MOUSEMOVE", value="NOTHING", x=x, y=y)
    window().event_simulate(type="R", value="PRESS", shift=True, x=x, y=y)
    window().event_simulate(type="R", value="RELEASE", shift=True, x=x, y=y)


def step_wait_idle():
    """Called every 1 s until the status bar progress is over (it re-queues itself through the returned delay)."""
    import time

    if props().progress_total > 0 and time.monotonic() - state["t0"] < 120:
        state["steps"].insert(0, (1.0, step_wait_idle))


def step_fetch_wait():
    step_wait_idle()


def step_fetch_repeat():
    state["last"] = last_operator()
    log(f"INFO last operator before Shift+R: {state['last']}")
    check(not (state["last"] or "").startswith("PHA_OT_"), "Fetch is not left as the operator Repeat Last runs",
          str(state["last"]))
    state["t0"] = __import__("time").monotonic()
    shift_r()


def step_alive(label, listed=False):
    def run():
        state["alive"] = state.get("alive", 0) + 1
        check(True, f"Blender is still responsive after Shift+R ({label})")
        check(props().progress_total == 0, f"{label}: the status bar is idle again", str(props().progress_total))
        if not listed:  # an UNDO-only operator is listed as the last one, but Repeat Last only replays REGISTER ones
            left = last_operator() or ""
            check(not left.startswith("PHA_OT_"), f"{label}: no Poly Haven operator is left to repeat", left)

    return run


def step_switch():
    import requests  # noqa: F401

    slug = "white_marble"
    d, ok = built(slug)
    check(ok, "white_marble is built for the switch test")
    fixtures.new_scene()
    blend = d / f"{slug}.blend"
    bpy.ops.wm.append(filepath=str(blend / "Material" / slug), directory=str(blend / "Material") + os.sep,
                      filename=slug, link=False)
    material = bpy.data.materials[slug]
    bpy.ops.mesh.primitive_plane_add()
    bpy.context.active_object.data.materials.append(material)
    # Repeat Last cannot pass the panel's target on, so the repeated switch finds its material the way the Properties
    # editor gives it (the active object's material), which is where it can really go modal again
    other = min((a for a in window().screen.areas if a != browser()), key=lambda a: a.width * a.height)
    other.ui_type = "PROPERTIES"
    state["props_area"] = other
    state["material"] = material
    bpy.ops.ed.undo_push(message="before the switches")


def step_props_tab():
    state["props_area"].spaces.active.context = "MATERIAL"


def images():
    material = bpy.data.materials["white_marble"]
    return [n.image.filepath for n in material.node_tree.nodes if getattr(n, "image", None)]


def at_res(res):
    now = images()
    return bool(now) and all(f"_{res}." in p for p in now)


def switch(res):
    area = browser()
    region = next(r for r in area.regions if r.type == "WINDOW")
    with bpy.context.temp_override(window=window(), screen=window().screen, area=area, region=region,
                                   pha_target_id=bpy.data.materials["white_marble"], material=None):
        state["ret"] = bpy.ops.pha.resolution_switch("EXEC_DEFAULT", True, res=res, asset_id="white_marble")
    log(f"INFO resolution_switch {res} returned {state['ret']}, last operator {last_operator()}")
    state["t0"] = __import__("time").monotonic()


def step_switch_download():
    switch("2k")
    check(state["ret"] == {"RUNNING_MODAL"}, "the switch goes modal (it needs a download)", str(state["ret"]))


def step_repeat_after_switch():
    check(at_res("2k"), "the downloading switch put the 2K files on the material", str(images()))
    # The 2K files are removed first (and put back afterwards), so a repeated switch would have to download again
    state["saved"] = {path: path.read_bytes() for path in LIB.rglob("*_2k.*")}
    for path in state["saved"]:
        path.unlink()
    state["hits"] = state["remote"].count("/dl/")
    state["files"] = listing()
    state["t0"] = __import__("time").monotonic()
    shift_r(state["props_area"])


def step_not_rerun(label):
    def run():
        check(state["remote"].count("/dl/") == state["hits"], f"{label}: Shift+R did not run the switch again")
        check(listing() == state["files"], f"{label}: and changed no files")
        check(at_res("2k"), f"{label}: the material is still at 2K", str(images()))
        for path, data in state.pop("saved", {}).items():
            path.write_bytes(data)

    return run


def step_undo(label, was):
    def run():
        area = browser()
        region = next(r for r in area.regions if r.type == "WINDOW")
        with bpy.context.temp_override(window=window(), screen=window().screen, area=area, region=region):
            bpy.ops.ed.undo()
        check(at_res(was), f"{label}: Ctrl+Z put the previous resolution ({was}) back", str(images()))

    return run


def step_switch_local():
    switch("2k")
    check(state["ret"] == {"FINISHED"}, "a switch to files that are already local finishes at once", str(state["ret"]))
    check(at_res("2k"), "the local switch put the 2K files on the material", str(images()))
    state["hits"] = state["remote"].count("/dl/")
    state["files"] = listing()
    shift_r(state["props_area"])


def finish():
    if state.get("real_get"):
        import requests

        requests.get = state["real_get"]
    if state.get("remote"):
        state["remote"].close()
    log(f"SUMMARY {RESULT['passed']} passed, {RESULT['failed']} failed")
    bpy.ops.wm.quit_blender()


def driver():
    try:
        if not state["steps"]:
            finish()
            return None
        delay, fn = state["steps"].pop(0)
        fn()
        return delay
    except Exception:
        log("EXCEPTION " + traceback.format_exc())
        RESULT["failed"] += 1
        finish()
        return None


state["steps"] = [
    (1.0, step_setup),
    (1.5, step_library),
    (1.0, lambda: window().event_simulate(type="ESC", value="PRESS", x=700, y=400)),  # the splash screen
    (1.0, step_fetch),
    (1.0, step_fetch_wait),
    (1.0, step_check_built),
    (1.0, step_fetch_repeat),
    (2.0, step_fetch_wait),
    (2.0, step_alive("after Fetch")),
    (1.0, step_switch),
    (1.0, step_props_tab),
    (1.0, step_switch_download),
    (1.0, step_fetch_wait),
    (1.0, step_repeat_after_switch),
    (2.0, step_fetch_wait),
    (2.0, step_alive("after a downloading switch", listed=True)),
    (1.0, step_not_rerun("downloading switch")),
    (1.0, step_undo("downloading switch", "1k")),
    (1.0, step_switch_local),
    (2.0, step_alive("after a local switch", listed=True)),
    (1.0, step_not_rerun("local switch")),
    (1.0, step_undo("local switch", "1k")),
]
bpy.app.timers.register(driver, first_interval=2.0)
