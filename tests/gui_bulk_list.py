r"""Performance and look of the Bulk Download list in a real Blender window (WP3, Greg's decision 1). Not part of the
headless run (tests/run.py globs test_*.py). Run it with

    blender --factory-startup --enable-event-simulate --window-geometry 100 100 1500 900 --python tests/gui_bulk_list.py

(do not touch the mouse meanwhile; it quits by itself). Env: PHA_GUI_SHOTS (screenshot folder, default
E:\pha_tests\wp3\shots), PHA_GUI_TAG (name part of the screenshots, default the Blender version), PHA_GUI_MODE
("perf" default, "shots" only screenshots, "calib" one screenshot of the dialog).

What it does: fills the list with the full real library (about 2,400 items, all types; asset list and sizes cache from
PHA_TEST_SIZES, disk state synthesized), opens it inside a test operator's invoke_props_dialog (width 900, like the
real one), then drives it with simulated events and times what Python does for each: filter_items, draw_item,
the dialog's draw(), and the wall time from the simulated click to the end of the next draw. Results go to
<shots>/../perf_<tag>.json and the console.
"""

import json
import os
import statistics
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bpy  # noqa: E402
import bulk_list_data as data  # noqa: E402
import fixtures  # noqa: E402

pc = time.perf_counter
WORK = fixtures.WORK / "wp3"
SHOTS = Path(os.environ.get("PHA_GUI_SHOTS", WORK / "shots"))
TAG = os.environ.get("PHA_GUI_TAG", "{}.{}".format(*bpy.app.version[:2]))
MODE = os.environ.get("PHA_GUI_MODE", "perf")
OUT = WORK / f"perf_{TAG}.json"

M = {"events": []}  # timeline: (kind, start, end, extra)
lines = []
passbar_ms = 50.0


def log(text):
    print(text)
    sys.stdout.flush()
    lines.append(text)


def window():
    return bpy.context.window_manager.windows[0]


# --- Instrumentation --------------------------------------------------------------------------------------------


def instrument():
    ul = fixtures.addon_module("ui.UL_bulk_assets")
    cls = ul.PHA_UL_bulk_assets
    orig_filter, orig_item = cls.filter_items, cls.draw_item

    def filter_items(self, context, data_, propname):
        t = pc()
        r = orig_filter(self, context, data_, propname)
        M["events"].append(("filter", t, pc(), None))
        return r

    def draw_item(self, context, layout, data_, item, icon, active_data, active_propname, index, flt_flag):
        t = pc()
        orig_item(self, context, layout, data_, item, icon, active_data, active_propname, index, flt_flag)
        M["events"].append(("item", t, pc(), index))

    cls.filter_items, cls.draw_item = filter_items, draw_item
    return ul


# --- The test dialog --------------------------------------------------------------------------------------------


def make_operator(bc, bs):
    class PHATEST_OT_bulk_list(bpy.types.Operator):
        bl_idname = "phatest.bulk_list"
        bl_label = "Bulk Download"

        def invoke(self, context, event):
            return context.window_manager.invoke_props_dialog(self, width=900, title="Bulk Download", confirm_text="Download")

        def draw(self, context):
            t = pc()
            st = context.window_manager.pha_props.bulk_download
            layout = self.layout
            bc.draw_filters(layout, st)
            layout.separator()
            bc.draw_list_block(layout, context, st, extra_right="1.21 TB free on D:")
            M["events"].append(("draw", t, pc(), None))

        def execute(self, context):
            return {"FINISHED"}

    bpy.utils.register_class(PHATEST_OT_bulk_list)


def open_dialog():
    w = window()
    area = next(a for a in w.screen.areas if a.type == "VIEW_3D")
    region = next(r for r in area.regions if r.type == "WINDOW")
    with bpy.context.temp_override(window=w, screen=w.screen, area=area, region=region):
        bpy.ops.phatest.bulk_list("INVOKE_DEFAULT")


# --- Input ------------------------------------------------------------------------------------------------------


def move(x, y):
    window().event_simulate(type="MOUSEMOVE", value="NOTHING", x=x, y=y)


def press(x, y):
    window().event_simulate(type="LEFTMOUSE", value="PRESS", x=x, y=y)


def release(x, y):
    window().event_simulate(type="LEFTMOUSE", value="RELEASE", x=x, y=y)


def mark():
    M["t_mark"] = pc()


def click(x, y):
    """Generator: move in one tick, press and release in the next (a longer run in one tick registers only the first
    click). The time of the press is the mark the next summary measures from."""
    move(x, y)
    yield 0.15
    mark()
    press(x, y)
    release(x, y)


def type_key(key, char=None):
    """A key press and release in one tick, marked."""
    mark()
    window().event_simulate(type=key, value="PRESS", unicode=char or "")
    window().event_simulate(type=key, value="RELEASE")


def wheel(x, y, up=False, n=1):
    move(x, y)
    for _ in range(n):
        window().event_simulate(type="WHEELUPMOUSE" if up else "WHEELDOWNMOUSE", value="PRESS", x=x, y=y)


def screenshot(name):
    SHOTS.mkdir(parents=True, exist_ok=True)
    path = str(SHOTS / f"{name}.png")
    w = window()
    with bpy.context.temp_override(window=w, screen=w.screen):
        bpy.ops.screen.screenshot(filepath=path)
    log(f"screenshot {path}")


def state():
    return bpy.context.window_manager.pha_props.bulk_download


# --- Measuring --------------------------------------------------------------------------------------------------

RESULTS = {}


def summarize(name, t_click, settle=0.0):
    """What happened since t_click: first draw start / end relative to the click, Python time in filter_items,
    draw_item rows and the dialog's draw()."""
    ev = [e for e in M["events"] if e[1] >= t_click]
    draws = [e for e in ev if e[0] == "draw"]
    filt = [e for e in ev if e[0] == "filter"]
    items = [e for e in ev if e[0] == "item"]
    cb = [e for e in ev if e[0].startswith("_")]
    row = {
        "draws": len(draws),
        "click_to_first_draw_end_ms": round((draws[0][2] - t_click) * 1000, 1) if draws else None,
        "click_to_last_draw_end_ms": round((draws[-1][2] - t_click) * 1000, 1) if draws else None,
        "draw_ms_each": [round((d[2] - d[1]) * 1000, 2) for d in draws][:6],
        "filter_calls": len(filt),
        "filter_ms_each": [round((f[2] - f[1]) * 1000, 3) for f in filt][:6],
        "rows_drawn_per_redraw": round(len(items) / len(draws), 1) if draws else 0,
        "row_ms_total_per_redraw": round(sum(i[2] - i[1] for i in items) * 1000 / max(1, len(draws)), 2),
        "callbacks_ms": {c[0]: round((c[2] - c[1]) * 1000, 2) for c in cb},
    }
    RESULTS[name] = row
    log(f"{name}: {json.dumps(row)}")
    return row


def interaction(name, action, wait=0.5):
    """Generator: run action() (a generator or a plain call; it calls mark() just before the event that matters), wait,
    summarize from that mark."""
    M["t_mark"] = pc()
    r = action()
    if r is not None:
        yield from r
    yield wait
    return summarize(name, M["t_mark"])


# --- Steps ------------------------------------------------------------------------------------------------------

# Window-relative positions for a 1500x900 window, set from the calibration screenshot
POS = {}
OPEN_AT = (480, 560)  # window coordinates (y from the bottom) of the mouse when the dialog opens


def steps():
    fixtures.setup_library(fixtures.HDRI)
    fixtures.load_addon()
    ul = instrument()
    bc = fixtures.addon_module("ui.bulk_common")
    bs = fixtures.addon_module("utils.bulk_state")
    bp = fixtures.addon_module("utils.bulk_plan")
    ul.register()
    make_operator(bc, bs)
    st = state()
    real = data.real(bp)
    assets, entries, disk = real
    t = pc()
    bs.fill(st, assets, entries, disk)
    RESULTS["fill_ms"] = round((pc() - t) * 1000, 1)
    RESULTS["items"] = len(st.items)
    log(f"fill: {RESULTS['fill_ms']} ms for {len(st.items)} items")
    t = pc()
    bs.fill(st, assets, entries, disk)
    RESULTS["fill_again_ms"] = round((pc() - t) * 1000, 1)
    RESULTS["version"] = bpy.app.version_string
    yield 1.0

    move(750, 400)  # the splash screen closes on Escape
    yield 0.3
    window().event_simulate(type="ESC", value="PRESS", x=750, y=400)
    window().event_simulate(type="ESC", value="RELEASE", x=750, y=400)
    yield 0.5
    move(1000, 100)
    yield 0.5
    move(*OPEN_AT)
    yield 0.5
    M["events"].clear()
    t0 = pc()
    open_dialog()
    yield 1.0
    summarize("open", t0)
    yield 0.5
    if MODE == "calib":
        screenshot(f"calib_{TAG}")
        return
    yield from scenario(bs, st)


def E(x, y_img):
    """Window event coordinates from a pixel position in a screenshot (y from the top)."""
    return x, 900 - y_img


# Positions in the 1500x900 screenshot with the dialog opened at OPEN_AT (see calib_*.png)
RES = {"2K": (328, 349), "4K": (481, 349), "8K": (634, 349), "16K": (788, 349), "HIGHEST": (942, 349)}
TYPES = {"ALL": (298, 374), "HDRIS": (390, 374), "TEXTURES": (484, 374), "MODELS": (576, 374)}
SEARCH = (480, 399)
SELECT_ALL = (127, 460)
HEADERS = {"NAME": (283, 460), "TYPE": (450, 460), "MAX": (542, 460), "ON_DISK": (660, 460), "DATE": (788, 460), "SIZE": (917, 460)}
REVERSE = (1010, 460)
LIST_AT = (560, 640)


def pos(xy):
    return E(*xy)


def catalog_id(path):
    cm = fixtures.addon_module("utils.catalog_match")
    return next(u for u, p in cm.load_catalogs() if p == path)


def reset(bs, st):
    bs.apply_settings(st, resolutions={"4K"}, type_filter="ALL", catalog_filter="ALL", search="", hide_complete=False,
                      sort_by="NAME", sort_reverse=False)
    bs.set_selected(st, [])


def mixed_state(bs, st):
    """Like mockup 03: Models/Furniture/Seating, 4K + 8K, some rows selected and a few selected rows hidden by the filters."""
    d = bs.get_data(st)
    bs.apply_settings(st, resolutions={"4K", "8K"}, type_filter="MODELS", catalog_filter=catalog_id("Models/Furniture/Seating"),
                      sort_by="NAME", sort_reverse=False)
    flags, matching = d.filter_result(st)
    chosen = [d.slugs[i] for k, i in enumerate(matching) if k % 3 != 2][:15]
    hidden = [d.slugs[i] for i in range(d.n) if not flags[i]][:2]
    bs.set_selected(st, chosen + hidden)


def scenario(bs, st):
    # Look: default state
    yield from settle()
    screenshot(f"real_bulk_list_default_{TAG}")
    if MODE == "shots":
        reset(bs, st)
    # Hover redraws: the mouse going from button to button, one move per tick, so each is its own redraw
    yield from hover_buttons("hover_buttons")
    if MODE == "shots":
        yield from shots(bs, st)
        return

    yield from interaction("scroll_10_rows", lambda: (mark(), wheel(*pos(LIST_AT), n=10)))
    yield from interaction("scroll_50_rows", lambda: (mark(), wheel(*pos(LIST_AT), n=50)))
    yield from interaction("scroll_back_up", lambda: (mark(), wheel(*pos(LIST_AT), up=True, n=60)))

    yield from interaction("select_all_on", lambda: click(*pos(SELECT_ALL)))
    RESULTS["select_all_on"]["selected_after"] = len(bs.selected_slugs(st))
    log(f"selected after select-all: {len(bs.selected_slugs(st))}")
    yield from interaction("select_all_off", lambda: click(*pos(SELECT_ALL)))
    log(f"selected after select-all again: {len(bs.selected_slugs(st))}")
    # A single row checkbox
    yield from interaction("row_checkbox", lambda: click(137, 900 - 490))
    log(f"selected after one row click: {len(bs.selected_slugs(st))}")
    yield from interaction("row_checkbox_off", lambda: click(137, 900 - 490))

    for by, xy in HEADERS.items():
        yield from interaction(f"sort_{by}", lambda xy=xy: click(*pos(xy)))
        yield from interaction(f"sort_{by}_reverse", lambda: click(*pos(REVERSE)))
        yield from interaction(f"sort_{by}_forward_again", lambda: click(*pos(REVERSE)))
    yield from interaction("sort_back_to_NAME", lambda: click(*pos(HEADERS["NAME"])))

    for t in ("TEXTURES", "ALL", "HDRIS", "MODELS", "ALL"):
        yield from interaction(f"type_{t}", lambda t=t: click(*pos(TYPES[t])))
    log(f"type filter now {st.type_filter}")

    def set_catalog(path):
        def go():
            mark()
            st.catalog_filter = catalog_id(path)
            move(*pos((500, 560)))

        return go

    yield from interaction("catalog_Models_Furniture_Seating", set_catalog("Models/Furniture/Seating"))
    yield from interaction("catalog_back_to_all", lambda: (mark(), setattr(st, "catalog_filter", "ALL"), move(*pos((510, 560)))))

    # Search: click the field, then letter by letter
    yield from interaction("search_click_field", lambda: click(*pos(SEARCH)))
    for ch in "rock":
        yield from interaction(f"search_type_{ch}", lambda ch=ch: type_key(ch.upper(), ch), wait=0.4)
    log(f"search is now {st.search!r}; {bs.summary(st).matching} match")
    for _ in range(4):
        yield from interaction("search_backspace", lambda: type_key("BACK_SPACE"), wait=0.4)
    yield from interaction("search_enter", lambda: type_key("RET"))
    log(f"search after backspaces {st.search!r}")

    for r in ("2K", "8K", "16K", "HIGHEST", "2K", "8K", "16K", "HIGHEST"):
        yield from interaction(f"resolution_{r}", lambda r=r: click(*pos(RES[r])))
        log(f"resolutions {sorted(st.resolutions)}")
    yield from interaction("hide_complete_click", lambda: click(723, 900 - 399))
    yield from interaction("hide_complete_off", lambda: click(723, 900 - 399))

    # Same thing with every row selected: the summary and select-all work over everything
    st.select_all = True
    yield from hover_buttons("hover_buttons_all_selected")
    reset(bs, st)
    yield from shots(bs, st)


def hover_buttons(name, count=30):
    """Redraw cost as the user meets it: the mouse moving between buttons, each move a redraw (Python's draw() plus
    everything Blender does around it up to the end of draw(); the GPU side is not visible from here)."""
    targets = list(RES.values()) + list(TYPES.values()) + list(HEADERS.values())
    walls, drawms, gaps = [], [], []
    last_start = None
    for k in range(count):
        mark()
        t = M["t_mark"]
        move(*pos(targets[k % len(targets)]))
        yield 0.06
        draws = [e for e in M["events"] if e[0] == "draw" and e[1] >= t]
        if draws:
            walls.append((draws[-1][2] - t) * 1000)
            drawms.append((draws[-1][2] - draws[-1][1]) * 1000)
    row = {
        "samples": len(walls),
        "move_to_draw_end_ms_median": round(statistics.median(walls), 2) if walls else None,
        "move_to_draw_end_ms_max": round(max(walls), 2) if walls else None,
        "draw_ms_median": round(statistics.median(drawms), 2) if drawms else None,
        "draw_ms_max": round(max(drawms), 2) if drawms else None,
    }
    RESULTS[name] = row
    log(f"{name}: {json.dumps(row)}")


def settle(x=330, y_img=310):
    """Make the dialog redraw with the current state and leave the mouse on the title bar (no hover highlight, no
    tooltip): a Python change redraws nothing by itself, a mouse move onto a button and off it does."""
    move(*E(298, 374))
    yield 0.25
    move(*E(x, y_img))
    yield 0.35


def shots(bs, st):
    reset(bs, st)
    yield from settle()
    mixed_state(bs, st)
    yield from settle()
    s = bs.summary(st)
    log(f"mixed state: {s.counts_text()} | {s.size_text()}")
    screenshot(f"real_bulk_list_filtered_{TAG}")
    reset(bs, st)


def finish():
    RESULTS["log"] = lines
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(RESULTS, indent=1, default=str))
    sys.stdout.flush()
    bpy.ops.wm.quit_blender()


def runner():
    gen = steps()

    def tick():
        try:
            delay = next(gen)
            return delay if delay else 0.02
        except StopIteration:
            finish()
            return None
        except Exception:
            log("EXCEPTION " + traceback.format_exc())
            finish()
            return None

    return tick


if __name__ == "__main__":
    bpy.app.timers.register(runner(), first_interval=1.5)
