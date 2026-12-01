"""The funding milestone ring in a real Blender window: the whole path from Fetch to the pixels on screen, against the
local stand-in server of tests/bulk_remote.py, with the patron count changed on that server between fetches.

Not part of the headless run. Run it with tests/run.py --gui gui_milestones, or inside Blender (do not touch the mouse
meanwhile; it quits by itself):

    blender --factory-startup --enable-event-simulate --window-geometry 100 100 1500 900 \\
        --python tests/gui_milestones.py

Every check of what is drawn is made on a screenshot: the ring is found by its accent colour in the asset browser's
sidebar, its diameter is measured, and the share of its circle in the accent colour is compared with the patron count.
Covers: nothing before a fetch; four counts in a row (part way, further, reached, the next goal from near zero); a
failed request, a zero count and a request that times out taking the ring away; light theme; UI scale 1, 1.5 and 2;
sidebar 220 and 320 px; File > New, opening another file, disabling and enabling the add-on and Reload Scripts.
Screenshots go to PHA_SHOTS_DIR (default C:\\Poly Haven\\info\\addon_v1.2.4\\screenshots) as
ring_<name>_<version>.png. Where no ring is expected, the square it would fill must also be plain
background, which a dead icon id's red placeholder is not.
"""

import copy
import math
import os
import shutil
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bpy  # noqa: E402
import numpy as np  # noqa: E402
import bulk_remote as br  # noqa: E402
import fixtures  # noqa: E402

SHOTS = Path(os.environ.get("PHA_SHOTS_DIR", r"C:\Poly Haven\info\addon_v1.2.4\screenshots"))
VERSION = f"{bpy.app.version[0]}.{bpy.app.version[1]}" + os.environ.get("PHA_SHOT_SUFFIX", "")
WORK = fixtures.WORK / "milestones"
LIB = WORK / "lib"
SLUG = br.HDRIS[0]
RESULT = {"passed": 0, "failed": 0}
state = {"shows": 0}

MILESTONES = [
    {"key": "ads", "text": "Ads Removed", "target": 1000, "achieved": "2021-03-01", "link": "x"},
    {"key": "wood", "text": "Wood Vault", "target": 3700, "achieved": "2026-08-11", "link": "x"},
    {"key": "beach", "text": "Beach Vault", "target": 4250, "link": "/vaults/beach"},
    {
        "key": "photo",
        "text": "Photogrammetry Course",
        "target": 4800,
        "link": "https://polyhaven.com/courses/photogrammetry",
    },
    {"key": "free", "text": "Free the Add-on", "target": 5000, "link": "x"},
]


def payload(count, beach_done=False):
    ms = copy.deepcopy(MILESTONES)
    if beach_done:
        ms[2]["achieved"] = "2026-12-01"
    return {"numPatrons": count, "numEaAssets": 12, "milestones": ms}


def log(text):
    print(text)
    sys.stdout.flush()


def check(condition, name, detail=""):
    RESULT["passed" if condition else "failed"] += 1
    log(f"{'PASS' if condition else 'FAIL'} {name}" + (f": {detail}" if detail and not condition else ""))
    return bool(condition)


def window():
    return bpy.context.window_manager.windows[0]


def browser():
    return max(window().screen.areas, key=lambda a: a.width * a.height)


def tools():
    return next(r for r in browser().regions if r.type == "TOOLS")


def mod(name):
    return fixtures.addon_module(name)


def ui_scale():
    return bpy.context.preferences.system.ui_scale


def event(type, value, x, y):
    window().event_simulate(type=type, value=value, x=x, y=y)


# --- Setup -----------------------------------------------------------------------------------------------------


def patch():
    """Point the add-on at the stand-in server. Done again after anything that imports the add-on afresh."""
    milestones = mod("utils.milestones")
    milestones.URL = state["remote"].url + "/milestones"
    pull = mod("operators.pull_from_polyhaven")
    if not getattr(pull.show_milestone_ring, "counted", False):
        real = pull.show_milestone_ring

        def counted(ring, ea_assets=None):
            state["shows"] += 1
            return real(ring, ea_assets)

        counted.counted = True
        pull.show_milestone_ring = counted
    mod("ui.PT_sidebar").early_access = state.get("early_access", True)
    mod("utils.support_box")._hidden = False


def open_browser():
    area = browser()
    area.ui_type = "ASSETS"
    area.tag_redraw()
    if area.spaces.active.params is None:  # a file browser that has not been drawn yet has no params: try again shortly
        state["steps"].insert(0, (0.5, open_browser))
        return
    area.spaces.active.params.asset_library_reference = "Poly Haven"


def step_setup():
    import requests

    fixtures.setup_library(fixtures.HDRI)
    fixtures.load_addon()
    shutil.rmtree(WORK, ignore_errors=True)
    LIB.mkdir(parents=True)
    state["lib_path"] = str(LIB)
    next(l for l in bpy.context.preferences.filepaths.asset_libraries if l.name.lower() == "poly haven").path = str(LIB)
    state["remote"] = br.Remote(slugs=[SLUG])
    real_get = requests.get
    base = state["remote"].url

    def get(url, *a, **k):
        if url.startswith("https://api.polyhaven.com"):
            url = base + url[len("https://api.polyhaven.com") :]
        return real_get(url, *a, **k)

    requests.get = get
    state["real_get"] = real_get
    patch()
    browser().ui_type = "ASSETS"


def fetch():
    area = browser()
    region = next(r for r in area.regions if r.type == "WINDOW")
    state["shows_before"] = state["shows"]
    state["t0"] = time.monotonic()
    with bpy.context.temp_override(window=window(), screen=window().screen, area=area, region=region):
        ret = bpy.ops.pha.pull_from_polyhaven("EXEC_DEFAULT", asset_type="all")
    check(ret == {"RUNNING_MODAL"}, "Fetch starts", str(ret))


def wait_fetch():
    """Re-queues itself every 0.5 s until the fetch has handed its ring over (or 180 s pass)."""
    if state["shows"] == state["shows_before"] and time.monotonic() - state["t0"] < 180:
        state["steps"].insert(0, (0.5, wait_fetch))
        return
    check(
        state["shows"] > state["shows_before"],
        "the fetch finished and handed the ring over",
        f"{time.monotonic() - state['t0']:.0f} s",
    )
    log(f"fetch took {time.monotonic() - state['t0']:.1f} s")


def fetch_with(data):
    """Steps: the server answers `data` (None: 404), then Fetch and wait for it."""

    def set_data():
        state["remote"].milestones = data

    return [(0.2, set_data), (0.5, fetch), (1.0, wait_fetch)]


# --- Screenshots and measuring ---------------------------------------------------------------------------------


def shot(name):
    SHOTS.mkdir(parents=True, exist_ok=True)
    path = SHOTS / f"ring_{name}_{VERSION}.png"
    area = browser()
    region = next(r for r in area.regions if r.type == "WINDOW")
    with bpy.context.temp_override(window=window(), screen=window().screen, area=area, region=region):
        bpy.ops.screen.screenshot_area(filepath=str(path))
    log(f"screenshot {path}")
    state["last_shot"] = path
    return path


def read_png(path):
    img = bpy.data.images.load(str(path), check_existing=False)
    w, h = img.size
    px = np.empty(w * h * 4, np.float32)
    img.pixels.foreach_get(px)
    bpy.data.images.remove(img)
    return px.reshape(h, w, 4)[..., :3]  # rows bottom-up, like the window


def write_png(pixels, path):
    h, w = pixels.shape[:2]
    rgba = np.ones((h, w, 4), np.float32)
    rgba[..., :3] = pixels
    img = bpy.data.images.new("ring_out", w, h)
    img.pixels.foreach_set(rgba.ravel())
    img.filepath_raw = str(path)
    img.file_format = "PNG"
    img.save()
    bpy.data.images.remove(img)
    log(f"image {path}")


def find_ring(path):
    """The ring in the sidebar of a screenshot of the asset browser: dict(cx, cy, d, fraction, ...) in image pixels
    (rows bottom-up), or None when no accent-coloured pixel is in the sidebar."""
    px = read_png(path)
    area, reg = browser(), tools()
    x0, y0 = reg.x - area.x, reg.y - area.y
    side = px[y0 : y0 + reg.height, x0 : x0 + reg.width]
    r, g, b = side[..., 0], side[..., 1], side[..., 2]
    accent = (b - g > 0.27) & (r - g > 0.15)
    ys, xs = np.nonzero(accent)
    if len(xs) < 20:
        return None
    expected = 64 * ui_scale()
    top = ys.max()  # the arc always starts at 12 o'clock, at the ring's top
    cx = xs[ys >= top - 1].mean()
    # The whole ring (track and arc) against the panel's background, within a circle a little wider than the ring (the
    # labels beside it stay outside)
    gy, gx = np.mgrid[0 : side.shape[0], 0 : side.shape[1]]
    near = np.hypot(gx + 0.5 - cx, gy + 0.5 - (top - expected / 2)) < 0.57 * expected
    rim = near & (np.hypot(gx + 0.5 - cx, gy + 0.5 - (top - expected / 2)) > 0.53 * expected)
    bg = np.median(side[rim], axis=0)
    differs = near & (np.abs(side - bg).max(axis=2) > 0.03)
    bys, bxs = np.nonzero(differs)
    d = (bys.max() - bys.min() + 1 + bxs.max() - bxs.min() + 1) / 2
    cy = (bys.max() + bys.min() + 1) / 2
    cx_ring = (bxs.max() + bxs.min() + 1) / 2
    # Share of the circle drawn in the accent, sampled on the band's centre line
    band_mid = d / 2 - d * (1 / 192 + 0.0625)
    hits = []
    for i in range(720):
        a = math.radians(i / 2)
        x = int(cx_ring + band_mid * math.sin(a))
        y = int(cy + band_mid * math.cos(a))
        hits.append(bool(accent[y, x]))
    # Something drawn in the middle (the icon), not an empty hole
    core = side[int(cy) - 6 : int(cy) + 6, int(cx_ring) - 6 : int(cx_ring) + 6]
    icon_drawn = np.abs(core - bg).max() > 0.2
    return {
        "cx": cx_ring + x0, "cy": cy + y0, "d": d, "fraction": sum(hits) / len(hits), "icon": icon_drawn,
        "bg": bg, "top": top + y0, "accent_count": int(accent.sum()), "from_top": side.shape[0] - 1 - top,
    }


def expect_ring(name, fraction=None, diameter=64):
    """Check the last screenshot shows the ring at the right size, with `fraction` of it in the accent."""
    found = find_ring(state["last_shot"])
    state.setdefault("found", {})[name] = found
    if not check(found is not None, f"{name}: the ring is on screen"):
        return None
    want = diameter * ui_scale()
    check(abs(found["d"] - want) <= 3 * ui_scale(), f"{name}: {want:.0f} px across", f"{found['d']:.1f} px")
    check(found["icon"], f"{name}: the Poly Haven icon is drawn in the middle")
    # The ring fills its slot at the left of the panel (9 px margin): a slot sized wrongly leaves it adrift
    left = found["cx"] - (tools().x - browser().x)
    check(
        abs(left - (9 + 36) * ui_scale()) <= 3 * ui_scale(),
        f"{name}: the ring sits at the panel's left edge",
        f"centre {left:.0f} px from the sidebar's edge",
    )
    if fraction is not None:
        # The round ends reach half the band's width past each end: about 0.045 of the circle in all at 64 px
        extra = 0.0 if fraction in (0.0, 1.0) else 0.045
        check(
            abs(found["fraction"] - min(1.0, fraction + extra)) < 0.03,
            f"{name}: {fraction:.2f} of the circle in the accent",
            f"measured {found['fraction']:.3f}",
        )
    log(
        f"ring {name}: {found['d']:.1f} px, fraction {found['fraction']:.3f}, "
        f"centre {found['cx']:.0f},{found['cy']:.0f}"
    )
    return found


def expect_no_placeholder(name, path):
    """A ring icon id that is dead draws Blender's red dashed placeholder: no strongly red pixel in the sidebar."""
    px = read_png(path)
    area, reg = browser(), tools()
    side = px[reg.y - area.y : reg.y - area.y + reg.height, reg.x - area.x : reg.x - area.x + reg.width]
    red = (side[..., 0] - side[..., 1] > 0.4) & (side[..., 0] - side[..., 2] > 0.4)
    check(int(red.sum()) < 20, f"{name}: no red placeholder in the sidebar", f"{int(red.sum())} red pixels")


def expect_no_ring(name):
    check(find_ring(state["last_shot"]) is None, f"{name}: no ring on screen")
    expect_no_placeholder(name, state["last_shot"])


def expect_state(link, ea_assets, ring=True):
    """What the last fetch left for the sidebar to draw: the goal's link and the early access count."""
    eph = mod("ephemeral")
    check(
        (eph.milestone_ring is not None) == ring and (not ring or eph.milestone_ring["link"] == link),
        f"the ring's link is {link}",
        str(eph.milestone_ring),
    )
    check(eph.ea_assets == ea_assets, f"the early access count is {ea_assets}", str(eph.ea_assets))


def snap(name, fraction=None, diameter=64):
    return [(0.1, lambda: shot(name)), (0.1, lambda: expect_ring(name, fraction, diameter))]


def snap_none(name):
    return [(0.1, lambda: shot(name)), (0.1, lambda: expect_no_ring(name))]


def crop_sidebar(path, height):
    """The top of the sidebar down to `height` px under the ring's top, as an array (rows top-down for writing)."""
    px = read_png(path)
    area, reg = browser(), tools()
    x0, y0 = reg.x - area.x, reg.y - area.y
    top = y0 + reg.height
    return px[max(0, top - height) : top, x0 : x0 + reg.width]


def contact_sheet(names, out):
    """The sidebars of several screenshots side by side."""
    parts = [crop_sidebar(SHOTS / f"ring_{n}_{VERSION}.png", int(420 * ui_scale())) for n in names]
    h = max(p.shape[0] for p in parts)
    gap = np.full((h, 8, 3), 0.1, np.float32)
    row = []
    for p in parts:
        pad = np.full((h, p.shape[1], 3), 0.1, np.float32)
        pad[h - p.shape[0] :] = p
        row += [pad, gap]
    write_png(np.concatenate(row[:-1], axis=1), out)


def close_up(name, zoom=4):
    """The ring of a screenshot, cropped and enlarged without smoothing, to judge its edges."""
    found = state["found"].get(name)
    if not found:
        return
    px = read_png(SHOTS / f"ring_{name}_{VERSION}.png")
    half = int(found["d"] / 2 + 6)
    cx, cy = int(found["cx"]), int(found["cy"])
    crop = px[cy - half : cy + half, cx - half : cx + half]
    write_png(np.repeat(np.repeat(crop, zoom, axis=0), zoom, axis=1), SHOTS / f"ring_closeup_{name}_{VERSION}.png")


# --- Settings --------------------------------------------------------------------------------------------------


def set_scale(value):
    def run():
        bpy.context.preferences.view.ui_scale = value

    return run


def theme(name):
    def run():
        if name == "default":
            bpy.ops.preferences.reset_default_theme()
            return
        paths = [Path(p) / f"{name}.xml" for p in bpy.utils.preset_paths("interface_theme")]
        path = next(p for p in paths if p.exists())
        bpy.ops.script.execute_preset(filepath=str(path), menu_idname="USERPREF_MT_interface_theme_presets")

    return run


def sidebar_width(target):
    """Steps that drag the sidebar's edge until it is `target` px wide (Blender has no property for it)."""
    st = {}

    def a():
        reg = tools()
        st["x"], st["y"], st["d"] = reg.x + reg.width, reg.y + reg.height // 2, target - reg.width
        event("MOUSEMOVE", "NOTHING", st["x"] - 10, st["y"])
        event("MOUSEMOVE", "NOTHING", st["x"], st["y"])

    def b():
        event("LEFTMOUSE", "PRESS", st["x"], st["y"])

    def c():
        for i in range(1, 11):
            event("MOUSEMOVE", "NOTHING", st["x"] + st["d"] * i // 10, st["y"])

    def d():
        event("LEFTMOUSE", "RELEASE", st["x"] + st["d"], st["y"])
        event("MOUSEMOVE", "NOTHING", st["x"] + st["d"] + 300, st["y"])  # off the edge, so it is not highlighted

    def e():
        check(abs(tools().width - target) <= 2, f"the sidebar is {target} px wide", str(tools().width))

    return [(0.3, a), (0.3, b), (0.3, c), (0.3, d), (0.5, e)]


def early_access(value):
    def run():
        state["early_access"] = value
        mod("ui.PT_sidebar").early_access = value
        browser().tag_redraw()

    return run


# --- Lifecycle -------------------------------------------------------------------------------------------------


def after_reload(what):
    """After something that may have replaced the add-on's modules or the screen: the library and patches again."""

    def run():
        libs = bpy.context.preferences.filepaths.asset_libraries
        lib = next((l for l in libs if l.name.lower() == "poly haven"), None)
        if lib is None or lib.path != state["lib_path"]:
            log(f"{what}: the Poly Haven library was reset, pointing it at the test library again")
            fixtures.setup_library(fixtures.HDRI)
            next(l for l in libs if l.name.lower() == "poly haven").path = state["lib_path"]
        patch()
        open_browser()

    return run


def file_new():
    bpy.ops.wm.read_homefile()


def save_other():
    state["other"] = str(WORK / "other.blend")
    bpy.ops.wm.save_as_mainfile(filepath=state["other"], copy=True)


def open_other():
    bpy.ops.wm.open_mainfile(filepath=state["other"])


def disable_enable():
    import addon_utils

    addon_utils.disable(fixtures.PACKAGE, default_set=True)
    check(not hasattr(bpy.types, "PHA_PT_sidebar"), "disabled")
    addon_utils.enable(fixtures.PACKAGE, default_set=True)
    check(hasattr(bpy.types, "PHA_PT_sidebar"), "enabled again")
    check(mod("ephemeral").milestone_ring is None, "after disable and enable: no ring until the next fetch")


def reload_scripts():
    state["ephemeral_id"] = id(mod("ephemeral"))
    bpy.ops.script.reload()  # Blender runs it from a timer, after this step


def after_reload_scripts():
    check(id(mod("ephemeral")) != state["ephemeral_id"], "Reload Scripts imported the add-on's modules afresh")
    check(
        mod("ephemeral").milestone_ring is None and len(mod("icons").preview_collections["ring"]) == 0,
        "after Reload Scripts: no ring until the next fetch",
    )


def measure_cost():
    """Main-thread cost of putting a ring on screen, and of reading the icon's pixels."""
    pull, icons, ring = mod("operators.pull_from_polyhaven"), mod("icons"), mod("utils.milestone_ring")
    t = time.perf_counter()
    icon = icons.icon_pixels("polyhaven")
    t_icon = (time.perf_counter() - t) * 1000
    t = time.perf_counter()
    pixels = ring.ring_pixels(0.5, icon)
    t_pixels = (time.perf_counter() - t) * 1000
    lines = mod("ephemeral").milestone_ring["lines"]
    t = time.perf_counter()
    pull.show_milestone_ring((lines, pixels, None))
    t_show = (time.perf_counter() - t) * 1000
    log(
        f"MEASURE icon_pixels {t_icon:.2f} ms, ring_pixels {t_pixels:.2f} ms (worker thread in use), "
        f"show_milestone_ring {t_show:.2f} ms (main thread)"
    )
    check(
        icon is not None and icon.shape == (64, 64, 4) and icon[..., 3].max() == 1.0,
        "the bundled icon's pixels are there on first use in a real window",
    )


# --- Run -------------------------------------------------------------------------------------------------------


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


SEQUENCE = ["seq1_4074", "seq2_4180", "seq3_4250_reached", "seq4_next_goal"]

state["steps"] = [
    (1.0, step_setup),
    (1.0, lambda: event("ESC", "PRESS", 700, 400)),  # the splash screen
    (1.0, open_browser),
    *sidebar_width(240),
    *snap_none("00_before_fetch"),
    # The count changing between fetches, in one session
    *fetch_with(payload(4074)),
    (1.0, lambda: None),
    *snap(SEQUENCE[0], (4074 - 3700) / 550),
    (0.1, lambda: expect_state("https://polyhaven.com/vaults/beach", 12)),
    (0.1, measure_cost),
    *fetch_with(payload(4180)),
    *snap(SEQUENCE[1], (4180 - 3700) / 550),
    *fetch_with(payload(4250)),
    *snap(SEQUENCE[2], 1.0),
    *fetch_with(payload(4260, beach_done=True)),
    *snap(SEQUENCE[3], 10 / 550),
    (0.1, lambda: expect_state("https://polyhaven.com/courses/photogrammetry", 12)),
    (0.1, lambda: contact_sheet(SEQUENCE, SHOTS / f"ring_update_sequence_{VERSION}.png")),
    # Taken away again
    *fetch_with(None),
    *snap_none("05_request_failed"),
    (0.1, lambda: expect_state(None, None, ring=False)),
    *fetch_with(payload(4074)),
    *snap("06_back", (4074 - 3700) / 550),
    *fetch_with(payload(0)),
    *snap_none("07_zero_patrons"),
    (0.1, lambda: expect_state(None, 12, ring=False)),
    # A server that does not answer costs the fetch the 5 s timeout and no more
    *fetch_with(payload(4074)),
    (0.2, lambda: setattr(state["remote"], "milestones_delay", 30)),
    (0.5, fetch),
    (1.0, wait_fetch),
    (
        0.1,
        lambda: check(
            time.monotonic() - state["t0"] < 9,
            "a server that does not answer: the fetch ends after the timeout",
            f"{time.monotonic() - state['t0']:.1f} s",
        ),
    ),
    (0.1, lambda: setattr(state["remote"], "milestones_delay", 0)),
    *snap_none("07b_request_timed_out"),
    *fetch_with(payload(4074)),
    # Without early access the support box follows the ring
    (0.5, early_access(False)),
    *snap("08_no_early_access", (4074 - 3700) / 550),
    # Sidebar widths, with the longest goal name
    *fetch_with(payload(4260, beach_done=True)),
    *sidebar_width(220),
    *snap("09_220px_long_name", 10 / 550),
    *sidebar_width(320),
    *snap("10_320px_long_name", 10 / 550),
    (0.5, early_access(True)),
    *fetch_with(payload(4074)),
    *sidebar_width(220),
    *snap("11_220px", (4074 - 3700) / 550),
    *sidebar_width(320),
    *snap("12_320px", (4074 - 3700) / 550),
    *sidebar_width(240),
    # Light theme, then back
    (1.0, theme("Blender_Light")),
    *snap("13_light_theme", (4074 - 3700) / 550),
    (0.5, early_access(False)),
    *snap("14_light_theme_no_early_access", (4074 - 3700) / 550),
    (0.5, early_access(True)),
    (1.0, theme("default")),
    # UI scale
    *snap("15_scale_1.0", (4074 - 3700) / 550),
    (1.5, set_scale(1.5)),
    *snap("16_scale_1.5", (4074 - 3700) / 550),
    (1.5, set_scale(2.0)),
    *snap("17_scale_2.0", (4074 - 3700) / 550),
    (0.1, lambda: close_up("17_scale_2.0", zoom=3)),
    (1.5, set_scale(1.0)),
    *snap("18_scale_back_1.0", (4074 - 3700) / 550),
    (0.1, lambda: close_up("15_scale_1.0", zoom=6)),
    # Lifecycle: the ring outlives File > New and opening a file; disabling or reloading the add-on clears it
    (0.5, save_other),
    (2.0, file_new),
    (1.0, after_reload("File > New")),
    *snap("19_after_file_new", (4074 - 3700) / 550),
    (2.0, open_other),
    (1.0, after_reload("open file")),
    *snap("20_after_open_file", (4074 - 3700) / 550),
    (1.0, disable_enable),
    (1.0, after_reload("disable and enable")),
    *snap_none("21_after_disable_enable"),
    *fetch_with(payload(4180)),
    *snap("22_fetch_after_enable", (4180 - 3700) / 550),
    (2.0, reload_scripts),
    (1.0, after_reload_scripts),
    (1.0, after_reload("Reload Scripts")),
    *snap_none("23_after_reload_scripts"),
    *fetch_with(payload(4250)),
    *snap("24_fetch_after_reload", 1.0),
]
bpy.app.timers.register(driver, first_interval=2.0, persistent=True)
