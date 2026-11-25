r"""Bulk Delete and Bulk Download jobs when the add-on or the file goes away mid-job, in a real Blender window.
Not part of the headless run (tests/run.py globs test_*.py); run it with

    python tests/run.py --gui gui_bulk_lifecycle

(do not touch the mouse meanwhile; it quits by itself). Each round starts a real delete job (slowed down, 50 ms a file)
and then:

    disable      addon_utils.disable(): Blender frees the running modal without calling cancel(), so the add-on must stop the
                 worker and remove the window timer itself, and clear the progress state before pha_props goes
    reload       Reload Scripts mid-job (Blender refuses while a modal runs; then the status bar's X)
    newfile      File > New mid-job: Blender does call cancel() on the modal

and after each: the deleting stopped, no thread or window timer is left, progress_total is back to 0, and Fetch, Bulk Download
and Scan are usable (all three polls true). Also: the library preference changed after a scan (Delete is refused and nothing
is touched in either library) and nothing starts while an earlier job's thread is still alive.

Libraries are throwaways under E:\pha_tests\wp7\ (tests/bulk_delete_lib.py). Env: PHA_GUI_TAG (default the Blender version).
"""

import logging
import os
import sys
import threading
import time
import traceback
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import addon_utils  # noqa: E402
import bpy  # noqa: E402
import bulk_delete_lib as lib  # noqa: E402
import fixtures  # noqa: E402

TAG = os.environ.get("PHA_GUI_TAG", "{}.{}".format(*bpy.app.version[:2]))
LIB = lib.WORK / "gui_lifecycle_lib"
LIB_B = lib.WORK / "gui_lifecycle_lib_b"
LOG = lib.WORK / f"gui_bulk_lifecycle_{TAG}.log"
SLOW = 0.05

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


def override():
    win = window()
    area = max(win.screen.areas, key=lambda a: a.width * a.height)
    region = next(r for r in area.regions if r.type == "WINDOW")
    return bpy.context.temp_override(window=win, screen=win.screen, area=area, region=region)


def props():
    return bpy.context.window_manager.pha_props


def mods():
    """The add-on's modules as they are now (a re-enabled add-on imports them again, so every round asks afresh)."""
    try:
        lj = fixtures.addon_module("utils.live_jobs")
    except ImportError:  # (the code before the fixes has none: the checks that read it then fail instead of the script)
        lj = types.SimpleNamespace(busy=lambda: False, _timers=[1], spawn=lambda *a: None)
    M.update(
        ops=fixtures.addon_module("operators.bulk_delete"),
        eng=fixtures.addon_module("utils.bulk_delete"),
        bs=fixtures.addon_module("utils.bulk_state"),
        bp=fixtures.addon_module("utils.bulk_plan"),
        lj=lj,
    )
    return M


def slow_delete():
    """Every removal takes SLOW seconds, so the job runs for a while."""

    def slow_remove(path):
        time.sleep(SLOW)
        os.remove(path)

    mods()["eng"].run_delete.__defaults__ = (None, slow_remove)


def set_library(path):
    prefs = bpy.context.preferences
    prefs.use_preferences_save = False
    libs = prefs.filepaths.asset_libraries
    entry = next((x for x in libs if x.name.lower() == "poly haven"), None) or libs.new(name="Poly Haven", directory=str(path))
    entry.path = str(path)


def build():
    bp = mods()["bp"]
    lib.build(LIB, lib.pick(10), bp, "typed")
    set_library(LIB)


def count_4k(root=LIB):
    return sum(1 for _ in Path(root).rglob("*_4k.*"))


def wait_idle(what, timeout=60.0):
    t = time.time()
    while time.time() - t < timeout:
        yield 0.2
        if props().progress_total == 0 and not mods()["lj"].busy():
            return
    check(False, f"{what} finished in time")


def start_scan():
    with override():
        return bpy.ops.pha.bulk_delete_scan("INVOKE_DEFAULT")


def start_slow_delete():
    """Scan, choose 4K, plan, and start the delete run job. Returns the state."""
    m = mods()
    ops, eng, bs = m["ops"], m["eng"], m["bs"]
    st = props().bulk_delete
    start_scan()
    yield from wait_idle("scan")
    choose_4k(st)
    bs.set_selected(st, [it.slug for it in st.items])
    entries = bs.selected_entries(st)
    plan = eng.make_plan(entries, ("4K",), LIB)
    check(plan.file_count > 20, "there are enough files to delete for a job that lasts a while", plan.file_count)
    ops.pending = {"plan": plan, "entries": [e for e in entries if e.slug in plan.files], "chosen": ("4K",), "lib_dir": LIB, "open_users": 0}
    with override():
        result = bpy.ops.pha.bulk_delete_run("INVOKE_DEFAULT")
    check(result == {"RUNNING_MODAL"}, "the delete job runs as a modal operator", str(result))
    return st


def choose_4k(st):
    if hasattr(st, "delete_resolutions"):
        st.delete_resolutions = {"4K"}
    else:  # (before the fixes the delete list shared the download dialog's toggles)
        st.resolutions = {"4K"}


def delete_threads():
    return [t.name for t in threading.enumerate() if t.name.startswith("pha_") and t.is_alive()]


def polls():
    with override():
        return (
            bpy.ops.pha.pull_from_polyhaven.poll(),
            bpy.ops.pha.bulk_download_prepare.poll(),
            bpy.ops.pha.bulk_delete_scan.poll(),
            bpy.ops.pha.bulk_download.poll(),
        )


def round_(name):
    build()
    slow_delete()
    yield from start_slow_delete()
    yield 1.0
    before = count_4k()
    at_action = before
    live = mods()["lj"]
    check(props().progress_total > 0 and live.busy() and live._timers, f"{name}: the job is running, registered, with its window timer")
    t0 = time.monotonic()
    if name == "disable":
        addon_utils.disable(fixtures.PACKAGE, default_set=True)
    elif name == "reload":
        try:
            bpy.ops.script.reload()
        except RuntimeError as e:  # Blender itself refuses while a modal operator runs: the status bar's X is what is left
            log(f"INFO reload: Blender refused ({e}); cancelling from the status bar instead")
            bpy.ops.pha.cancel_download()
            yield from wait_idle("cancelled delete")
    else:
        bpy.ops.wm.read_homefile(app_template="")
    took = time.monotonic() - t0
    log(f"INFO {name} took {took:.2f}s")
    yield 0.3
    stopped = count_4k()
    yield 2.5
    later = count_4k()
    check(later == stopped, f"{name}: the deleting stopped (nothing deleted in the 2.5 s after it)", f"{stopped - later} more files went")
    check(stopped - at_action <= 25 and took < 2.5, f"{name}: within about a second", f"{at_action - stopped} files in {took:.2f}s")
    check(not delete_threads(), f"{name}: no worker thread is left", str(delete_threads()))
    check(not live._timers, f"{name}: no window timer is left", str(live._timers))
    if name == "disable":
        check(not hasattr(bpy.types.WindowManager, "pha_props"), "disable: the add-on is really gone")
        addon_utils.enable(fixtures.PACKAGE, default_set=True)
        yield 0.5
    yield 0.5
    mods()
    check(props().progress_total == 0 and props().progress_percent == 0, f"{name}: progress_total is back to 0", props().progress_total)
    result = polls()
    check(all(result), f"{name}: Fetch, Bulk Download, Scan and the Bulk Download dialog are usable afterwards", str(result))
    slow_delete()
    yield 0.5


def round_library_changed():
    build()
    lib.build(LIB_B, lib.pick(10), mods()["bp"], "typed")
    set_library(LIB)
    m = mods()
    ops, bs = m["ops"], m["bs"]
    st = props().bulk_delete
    start_scan()
    yield from wait_idle("scan")
    choose_4k(st)
    bs.set_selected(st, [it.slug for it in st.items])
    before_a, before_b = lib.listing(LIB), lib.listing(LIB_B)
    set_library(LIB_B)
    yield 0.2
    refused = None
    try:
        with override():
            bpy.ops.pha.bulk_delete("INVOKE_DEFAULT")
    except RuntimeError as e:
        refused = str(e)
    check(refused and "Scan again" in refused, "library changed: Delete Selected is refused with a clear message", str(refused))
    yield 0.5
    check(ops.pending is None and not props().progress_total, "and nothing was planned or started")
    check(lib.listing(LIB) == before_a and lib.listing(LIB_B) == before_b, "and no file in either library changed")
    set_library(LIB)
    yield 0.2


def round_busy():
    """Nothing starts while an earlier job's thread is still alive, in the real UI."""
    m = mods()
    release = threading.Event()
    m["lj"].spawn("pha_test_busy", threading.Event(), release.wait, 30)
    yield 0.2
    result = polls()
    check(not any(result[1:]), "busy: Bulk Download, Scan and the dialog are greyed out while a job's thread is alive", str(result))
    release.set()
    yield 0.5
    check(all(polls()), "busy: and available again once it has ended", str(polls()))


def scenario():
    fixtures.load_addon()
    mods()
    for name in ("disable", "reload", "newfile"):
        yield from round_(name)
    yield from round_library_changed()
    yield from round_busy()


def finish():
    LOG.parent.mkdir(parents=True, exist_ok=True)
    LOG.write_text("\n".join(lines))
    print(f"SUMMARY {counts['passed']} passed, {counts['failed']} failed")
    sys.stdout.flush()
    os._exit(1 if counts["failed"] else 0)


def run():
    gen = scenario()
    logging.basicConfig(level=logging.WARNING)

    def tick():
        try:
            return next(gen)
        except StopIteration:
            finish()
        except Exception:
            check(False, "scenario raised", traceback.format_exc())
            finish()

    bpy.app.timers.register(tick, first_interval=2.0, persistent=True)


run()
