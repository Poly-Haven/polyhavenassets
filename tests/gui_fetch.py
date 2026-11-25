"""Fetch (pha.pull_from_polyhaven) in a real Blender window, against the local stand-in server of tests/bulk_remote.py.

Not part of the headless run. Run it with tests/run.py --gui gui_fetch, or inside Blender (do not touch the mouse meanwhile;
it quits by itself):

    blender --factory-startup --enable-event-simulate --window-geometry 100 100 1500 900 --python tests/gui_fetch.py

The add-on talks to api.polyhaven.com directly, so requests.get is wrapped here, test-only, to send those URLs to the local
server (the file and thumbnail URLs in its answers already point there). The library is a fresh folder under
<PHA_TEST_WORK>/fetch_lib. Checks: Fetch from the asset browser downloads and builds every asset (a background Blender
runs make_blend.py for each), the progress shows in the status bar meanwhile, a second Fetch finds nothing to do, and
Revalidate Files leaves the library as it was.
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

WORK = fixtures.WORK / "fetch"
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


def step_wait():
    """Called every 1 s until the job is over (it re-queues itself through the returned delay)."""
    import time

    if props().progress_total > 0:
        state["saw_progress"] = True
    if props().progress_total > 0 and time.monotonic() - state["t0"] < 240:
        state["steps"].insert(0, (1.0, step_wait))
        return
    check(state["saw_progress"], "the status bar showed Fetch's progress")
    check(time.monotonic() - state["t0"] < 240, "Fetch finished in time")


def step_check_built():
    for slug in br.ALL:
        d, ok = built(slug)
        check(ok, f"{slug} is built (info.json, blend, thumbnail)", str(sorted(p.name for p in d.glob("*")) if d.exists() else "missing"))
    state["after_fetch"] = listing()
    # The built blend really is a Poly Haven asset
    slug = "white_marble"
    d, _ = built(slug)
    with bpy.data.libraries.load(str(d / f"{slug}.blend"), assets_only=True) as (data_from, _):
        names = list(data_from.materials)
    check(slug in names, "the built blend holds the marked material asset", str(names))
    state["hits_before"] = state["remote"].count("/dl/")


def step_second_fetch():
    state["ret"] = fetch(asset_type="all")
    state["t0"] = __import__("time").monotonic()


def step_second_check():
    check(listing() == state["after_fetch"], "a second Fetch changes nothing in the library")
    check(state["remote"].count("/dl/") == state["hits_before"], "and downloads nothing")


def step_revalidate():
    state["ret"] = fetch(asset_type="all", revalidate=True)
    state["t0"] = __import__("time").monotonic()


def step_revalidate_check():
    check(listing() == state["after_fetch"], "Revalidate Files leaves the built library as it was")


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
    (1.0, step_wait),
    (1.0, step_check_built),
    (1.0, step_second_fetch),
    (2.0, step_wait),
    (1.0, step_second_check),
    (1.0, step_revalidate),
    (2.0, step_wait),
    (1.0, step_revalidate_check),
]
bpy.app.timers.register(driver, first_interval=2.0)
