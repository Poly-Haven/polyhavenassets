r"""Bulk Delete in a real Blender window (WP7): the preferences panel, the scan, the confirmation, the delete job, cancel.
Not part of the headless run (tests/run.py globs test_*.py). Run it with

    blender --factory-startup --enable-event-simulate --window-geometry 100 40 900 1100 --python tests/gui_bulk_delete.py

(do not touch the mouse meanwhile; it quits by itself). Env: PHA_GUI_SHOTS (screenshot folder, default
C:\Poly Haven\info\addon_v1.2.4\screenshots), PHA_GUI_TAG (default the Blender version, e.g. 4.5).

The library is a throwaway under E:\pha_tests\wp7\gui_lib (tests/bulk_delete_lib.py). The add-on's own preferences draw the panel. Everything the add-on
does goes through its real operators: scan (modal, thread), Delete Selected Files (plan, then the dialog), OK (delete
job, then the rescan), and the statusbar cancel.
"""

import json
import os
import sys
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bpy  # noqa: E402
import bulk_delete_lib as lib  # noqa: E402
import fixtures  # noqa: E402

TAG = os.environ.get("PHA_GUI_TAG", "{}.{}".format(*bpy.app.version[:2]))
SHOTS = Path(os.environ.get("PHA_GUI_SHOTS", r"C:\Poly Haven\info\addon_v1.2.4\screenshots"))
LIB = lib.WORK / "gui_lib"
LOG = lib.WORK / f"gui_bulk_delete_{TAG}.log"
# PHA_GUI_OK: the Delete button's place, screenshot px at 900x1100 (default: found in a screenshot); 0,0: stop before OK
OK_AT = tuple(int(v) for v in os.environ.get("PHA_GUI_OK", "-1,-1").split(","))
HEADER_AT = tuple(int(v) for v in os.environ.get("PHA_GUI_HEADER", "242,388").split(","))  # the panel header, screenshot px at 900x1100

lines = []
counts = {"passed": 0, "failed": 0}
M = {}


def log(text):
    print(text)
    sys.stdout.flush()
    lines.append(text)


def check(cond, name, detail=""):
    counts["passed" if cond else "failed"] += 1
    log(f"{'PASS' if cond else 'FAIL'} {name}" + (f": {detail}" if detail and not cond else ""))
    return cond


def window():
    return bpy.context.window_manager.windows[0]


def area_region():
    area = next(a for a in window().screen.areas if a.type == "PREFERENCES")
    return area, next(r for r in area.regions if r.type == "WINDOW")


def override():
    area, region = area_region()
    return bpy.context.temp_override(window=window(), screen=window().screen, area=area, region=region)


def screenshot(name):
    name = os.environ.get("PHA_SHOT_PREFIX", "real_") + name[len("real_"):]  # "integrated_" for a run with the add-on installed
    SHOTS.mkdir(parents=True, exist_ok=True)
    path = str(SHOTS / f"{name}_{TAG}.png")
    with bpy.context.temp_override(window=window(), screen=window().screen):
        bpy.ops.screen.screenshot(filepath=path)
    log(f"screenshot {path}")


def click(x, y_from_top):
    w = window()
    y = w.height - y_from_top
    w.event_simulate(type="MOUSEMOVE", value="NOTHING", x=x, y=y)


def press(x, y_from_top):
    w = window()
    y = w.height - y_from_top
    w.event_simulate(type="LEFTMOUSE", value="PRESS", x=x, y=y)


def release(x, y_from_top):
    w = window()
    y = w.height - y_from_top
    w.event_simulate(type="LEFTMOUSE", value="RELEASE", x=x, y=y)


def find_ok():
    """(x, y from the top) of the dialog's blue Delete button, found in a screenshot: the dialog sits at the mouse on
    4.5 to 5.3 alpha and has the button under the mouse (drawn lighter) on 5.3 final. The button is 170 to 205 px wide,
    so it is the widest blue bar wider than the panel's selected tabs and column header (up to 145 px). PHA_GUI_OK
    fixes it instead."""
    if OK_AT != (-1, -1):
        return OK_AT
    import numpy as np

    path = lib.WORK / "probe.png"
    with bpy.context.temp_override(window=window(), screen=window().screen):
        bpy.ops.screen.screenshot(filepath=str(path))
    time.sleep(0.3)
    img = bpy.data.images.load(str(path))
    try:
        w, h = img.size
        px = np.array(img.pixels[:], dtype=np.float32).reshape(h, w, 4)[:, :, :3] * 255
    finally:
        bpy.data.images.remove(img)
    blue = np.zeros(px.shape[:2], dtype=bool)
    for r, g, b in ((71, 114, 179), (98, 139, 202)):  # selected, and under the mouse as it is on 5.3 final
        blue |= (abs(px[:, :, 0] - r) < 12) & (abs(px[:, :, 1] - g) < 12) & (abs(px[:, :, 2] - b) < 12)
    found = []  # (run length, y, centre x) of every row with a blue run of button width
    for y in range(h):
        xs = np.flatnonzero(blue[y])
        if len(xs) < 160:
            continue
        run = max(np.split(xs, np.flatnonzero(np.diff(xs) > 1) + 1), key=len)
        if len(run) >= 160:
            found.append((len(run), y, int(run[0] + run[-1]) // 2))
    check(bool(found), "the Delete button is visible")
    if not found:
        return (0, 0)
    widest = max(f[0] for f in found)
    rows = sorted(f for f in found if f[0] >= widest - 4)
    mid = rows[len(rows) // 2]
    log(f"INFO Delete button found at x {mid[2]}, y {h - mid[1]} from the top")
    return (mid[2], h - mid[1])


def do_click(x, y):
    click(x, y)
    yield 0.3
    press(x, y)
    yield 0.2
    release(x, y)
    yield 0.4


def wait_idle(what, timeout=60.0):
    props = bpy.context.window_manager.pha_props
    t = time.time()
    while time.time() - t < timeout:
        yield 0.2
        if props.progress_total == 0:
            yield 0.3
            if props.progress_total == 0:
                return
    check(False, f"{what} finished in time")


# --- Setup ----------------------------------------------------------------------------------------------------


def setup():
    fixtures.load_addon()
    ops_mod = fixtures.addon_module("operators.bulk_delete")
    ui = fixtures.addon_module("ui.prefs_bulk_delete")
    bp = fixtures.addon_module("utils.bulk_plan")
    M.update(ops=ops_mod, ui=ui, bp=bp, eng=fixtures.addon_module("utils.bulk_delete"))
    M["folders"] = lib.build(LIB, lib.pick(14), bp, "typed")
    prefs = bpy.context.preferences
    prefs.use_preferences_save = False
    libs = prefs.filepaths.asset_libraries
    entry = next((x for x in libs if x.name.lower() == "poly haven"), None) or libs.new(name="Poly Haven", directory=str(LIB))
    entry.path = str(LIB)
    area = next(a for a in window().screen.areas if a.type == "VIEW_3D")
    area.type = "PREFERENCES"
    prefs.active_section = "ADDONS"
    bpy.context.window_manager.addon_search = "Poly Haven"
    with override():
        bpy.ops.preferences.addon_expand(module=fixtures.PACKAGE)
        bpy.ops.screen.screen_full_area()
    for a in window().screen.areas:
        a.tag_redraw()


def snapshot():
    return lib.listing(LIB)


def start_scan():
    with override():
        return bpy.ops.pha.bulk_delete_scan("EXEC_DEFAULT")


def state():
    return bpy.context.window_manager.pha_props.bulk_delete


def scenario():
    setup()
    ops, ui = M["ops"], M["ui"]
    st = state()
    yield 1.0
    screenshot("real_bulk_delete_collapsed")
    if HEADER_AT == (0, 0):
        log("no PHA_GUI_HEADER: panel left collapsed, calibration run")
        return
    yield from do_click(*HEADER_AT)
    click(40, 800)  # off the header, so its tooltip is not in the screenshots
    yield 0.8
    screenshot("real_bulk_delete_before_scan")

    # --- scan
    check(start_scan() == {"RUNNING_MODAL"}, "scan starts as a modal job")
    yield from wait_idle("scan")
    bs = fixtures.addon_module("utils.bulk_state")
    check(len(st.items) == len(M["folders"]), "scan filled every asset", f"{len(st.items)} {len(M['folders'])}")
    check(st.mode == "DELETE" and st.hide_complete and st.sort_by == "SIZE", "first scan sets the panel defaults")
    # Show 8K and 16K, select the rows that have something to free
    bs.apply_settings(st, resolutions={"8K", "16K"})
    d = bs.get_data(st)
    pick = [d.slugs[i] for i in range(d.n) if d.bytes[i] > 0][: int(d.n * 0.7)]
    bs.set_selected(st, pick)
    for a in window().screen.areas:
        a.tag_redraw()
    yield 0.6
    screenshot("real_bulk_delete_expanded")

    # --- the confirmation: with the open file using a file that will go
    before = snapshot()
    plan_slug = pick[0]
    entries = {e.slug: e for e in bs.selected_entries(st)}
    probe = M["eng"].make_plan([entries[plan_slug]], ("8K", "16K"), LIB)
    rel = sorted(probe.files[plan_slug])[0]
    for n in range(3):
        img = bpy.data.images.new(f"open_{n}", 4, 4)
        img.source = "FILE"
        img.filepath = str(Path(M["folders"][plan_slug]) / rel)
    log(f"open-file images point at {rel}")
    click(*HEADER_AT)  # the dialog opens where the mouse is: park it at the same place every time
    yield 0.3
    with override():
        r = bpy.ops.pha.bulk_delete("EXEC_DEFAULT")
    check(r == {"RUNNING_MODAL"}, "Delete Selected Files starts the planning job")
    yield from wait_idle("planning")
    yield 0.8
    check(ops.pending is not None, "the planning job opened the confirmation with a pending plan")
    plan = ops.pending["plan"] if ops.pending else None
    check(plan and ops.pending["open_users"] == 3, "the dialog counts the 3 open images", str(ops.pending and ops.pending["open_users"]))
    screenshot("real_bulk_delete_confirm")
    # Dismiss with Escape: nothing deleted, nothing pending
    window().event_simulate(type="ESC", value="PRESS")
    window().event_simulate(type="ESC", value="RELEASE")
    yield 0.8
    check(ops.pending is None, "Escape clears the pending delete")
    check(snapshot() == before, "Escape deletes nothing")

    # --- again, and OK
    click(*HEADER_AT)
    yield 0.3
    with override():
        bpy.ops.pha.bulk_delete("EXEC_DEFAULT")
    yield from wait_idle("planning")
    yield 0.8
    check(ops.pending is not None, "the dialog opens again")
    plan = ops.pending["plan"]
    if OK_AT == (0, 0):
        log("no PHA_GUI_OK: stopping before OK")
        return
    yield from do_click(*find_ok())
    yield from wait_idle("delete")
    yield 0.8
    yield from wait_idle("rescan")
    after = snapshot()
    removed = set(before) - set(after)
    freed = sum(before[p] for p in removed)
    check(len(removed) == plan.file_count and freed == plan.bytes, "OK deleted exactly the confirmed files", f"{len(removed)}/{plan.file_count} {freed}/{plan.bytes}")
    check(set(after) <= set(before), "nothing new appeared")
    check(all(p in after for p in before if "_1k." in p or p.endswith((".blend", "info.json", "thumbnail.webp"))), "1K, .blend, info.json, thumbnail all survive")
    bp = M["bp"]
    check(ops.last_report.startswith(f"Deleted {len(removed):,} files, freed {bp.format_bytes(freed)}"), "the report shows the freed total", ops.last_report)
    check(len(st.items) == len(M["folders"]), "the list was rescanned")
    check(not [i for i in range(len(st.items)) if bs.get_data(st).bytes[i] > 0 and bs.get_data(st).slugs[i] in pick], "rescanned rows have nothing left at 8K and 16K")
    for a in window().screen.areas:
        a.tag_redraw()
    yield 0.6
    screenshot("real_bulk_delete_after")

    # --- cancel mid-delete, with the removal made slow so there is something to cancel
    eng = M["eng"]
    ops_eng = ops.engine
    orig = ops_eng.run_delete
    ops_eng.run_delete = lambda *a, **k: orig(*a, remove=lambda p: (time.sleep(0.05), os.remove(p))[1], **k)
    try:
        bs.apply_settings(st, resolutions={"4K"})
        d = bs.get_data(st)
        bs.set_selected(st, [d.slugs[i] for i in range(d.n) if d.bytes[i] > 0])
        before = snapshot()
        slug4 = bs.selected_slugs(st)[0]  # an open image on one of the files, so the dialog has the same shape as before
        rel4 = sorted(eng.make_plan([e for e in bs.selected_entries(st) if e.slug == slug4], ("4K",), LIB).files[slug4])[0]
        img = bpy.data.images.new("open_4k", 4, 4)
        img.source = "FILE"
        img.filepath = str(Path(M["folders"][slug4]) / rel4)
        click(*HEADER_AT)
        yield 0.3
        with override():
            bpy.ops.pha.bulk_delete("EXEC_DEFAULT")
        yield from wait_idle("planning")
        yield 0.8
        plan = ops.pending["plan"]
        total = plan.file_count
        yield from do_click(*find_ok())
        yield 0.7
        props = bpy.context.window_manager.pha_props
        check(props.progress_total > 0, "the delete job is running with progress")
        t0 = time.time()
        bpy.ops.pha.cancel_download()
        t = time.time()
        while props.progress_total != 0 and time.time() - t < 5:
            yield 0.05
        check(props.progress_total == 0 and time.time() - t0 < 1.5, "cancel ends the job promptly", f"{time.time() - t0:.2f}s")
        yield from wait_idle("rescan")
        after = snapshot()
        gone = len(set(before) - set(after))
        check(0 < gone < total, "cancel left the rest of the files", f"{gone} of {total}")
        check("(cancelled)" in ops.last_report, "report says cancelled", ops.last_report)
    finally:
        ops_eng.run_delete = orig


def finish():
    check(True, "done")
    LOG.parent.mkdir(parents=True, exist_ok=True)
    LOG.write_text("\n".join(lines))
    print(f"SUMMARY {counts['passed']} passed, {counts['failed']} failed")
    sys.stdout.flush()
    os._exit(1 if counts["failed"] else 0)


def run():
    gen = scenario()

    def tick():
        try:
            return next(gen)
        except StopIteration:
            finish()
        except Exception:
            check(False, "scenario raised", traceback.format_exc())
            finish()

    bpy.app.timers.register(tick, first_interval=1.5)


run()
