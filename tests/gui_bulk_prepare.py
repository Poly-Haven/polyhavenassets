"""Acceptance test for the Bulk Download prepare step in a real Blender window (WP4, Greg's requirement).
Not part of the headless run (tests/run.py globs test_*.py). Run it with

    blender --factory-startup --enable-event-simulate --window-geometry 100 100 1500 900 --python tests/gui_bulk_prepare.py

(do not touch the mouse meanwhile; it quits by itself). Needs the synthetic library (env PHA_TEST_SIZES, default
E:\\pha_tests\\sizes_bench\\lib); results also go to E:\\pha_tests\\wp4\\gui_bulk_prepare.log.

The API is a local 127.0.0.1 server answering /files/<slug> after 120 ms (so the full 2,393-asset library takes ~20 s)
and the asset list comes from the saved list; the library is a fresh empty folder. Checks, while prepare runs:
  (a) a 0.1 s bpy.app.timers callback keeps firing, with no gap over 0.25 s
  (b) a simulated click on the cube in the 3D viewport keeps selecting it: the UI takes input.
      Middle-mouse orbit drags and numpad view keys did not move the view under event_simulate even with prepare
      idle, so selection is the input probe; the actual orbit/redraw smoothness is a by-hand check
  (c) the progress percent changes at least every second, and the status text count advances
  (d) the hook that opens the dialog runs once, at the end, with every asset prepared
Then a second run is cancelled with pha.cancel_download after 1.5 s (a call, not a click on the statusbar X):
  (e) the operator is gone (progress_total == 0) within 1 s, the dialog hook never runs
  (f) the sizes cache is byte-identical to before and no .tmp is left
"""

import json
import os
import shutil
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bpy  # noqa: E402
import fixtures  # noqa: E402

BENCH = Path(os.environ.get("PHA_TEST_SIZES", r"E:\pha_tests\sizes_bench\lib"))
WORK = fixtures.WORK / "wp4"
LIB = WORK / "gui_lib"
LOG = WORK / "gui_bulk_prepare.log"
DELAY = 0.12

lines = []
counts = {"passed": 0, "failed": 0}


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


def viewport():
    area = next(a for a in window().screen.areas if a.type == "VIEW_3D")
    region = next(r for r in area.regions if r.type == "WINDOW")
    return area, region


# --- The API stand-in -------------------------------------------------------------------------------------------

files_cache = {}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/assets":
            time.sleep(0.3)  # the real one is a network call
            body = files_cache["__list__"]
        else:
            time.sleep(DELAY)
            body = files_cache.get(path.rsplit("/", 1)[-1]) or b"{}"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)


class QuietServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, *a):
        pass


# --- The test ---------------------------------------------------------------------------------------------------


def click_viewport(fx, fy):
    """A left click at a fraction of the 3D viewport's window region."""
    area, region = viewport()
    x, y = region.x + int(region.width * fx), region.y + int(region.height * fy)
    w = window()
    w.event_simulate(type="MOUSEMOVE", value="NOTHING", x=x, y=y)
    w.event_simulate(type="LEFTMOUSE", value="PRESS", x=x, y=y)
    w.event_simulate(type="LEFTMOUSE", value="RELEASE", x=x, y=y)


def cube_selected():
    return bpy.data.objects["Cube"].select_get()


def start_operator():
    area, region = viewport()
    with bpy.context.temp_override(window=window(), screen=window().screen, area=area, region=region):
        return bpy.ops.pha.bulk_download_prepare("EXEC_DEFAULT")


def scenario():
    fixtures.setup_library()
    fixtures.load_addon()
    props = bpy.context.window_manager.pha_props
    op_mod = fixtures.addon_module("operators.bulk_download_prepare")
    bp = fixtures.addon_module("utils.bulk_prepare")
    sc = fixtures.addon_module("utils.sizes_cache")
    progress = fixtures.addon_module("utils.progress")
    bpy.utils.register_class(op_mod.PHA_OT_bulk_download_prepare)
    cancel_op = fixtures.addon_module("operators.cancel_download")
    if not hasattr(bpy.types, "PHA_OT_cancel_download"):
        bpy.utils.register_class(cancel_op.PHA_OT_cancel_download)

    assets = json.loads((BENCH / "asset_list_cache.json").read_text())
    files_cache["__list__"] = (BENCH / "asset_list_cache.json").read_bytes()
    for slug in assets:
        files_cache[slug] = json.dumps(json.loads((BENCH / slug / "info.json").read_text())["files"]).encode()
    if LIB.exists():
        shutil.rmtree(LIB)
    LIB.mkdir(parents=True)
    lib = next(l for l in bpy.context.preferences.filepaths.asset_libraries if l.name.lower() == "poly haven")
    lib.path = str(LIB)

    httpd = QuietServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    bp.API_BASE = f"http://127.0.0.1:{httpd.server_address[1]}"

    hook_calls = []
    op_mod.on_prepared = lambda context, result: hook_calls.append(result)

    updates = []  # (monotonic, percent, text) exactly as the operator sends them to the statusbar
    real_update = progress.update

    def spy(context, prog, text=None):
        real_update(context, prog, text)
        updates.append((time.monotonic(), context.window_manager.pha_props.progress_percent, text))

    progress.update = spy

    ticks = []

    def tick():
        ticks.append(time.monotonic())
        return 0.1

    bpy.app.timers.register(tick, first_interval=0.1)

    # ---- Run A: the full fresh library, not cancelled
    yield 1.0
    check(props.progress_total == 0, "idle before the run")
    # The input probe: deselect the cube from Python, click on it in the viewport, see it selected. Simulated events
    # are handled late (a click shows its effect a second or more after), hence the waits.
    def probe():
        bpy.data.objects["Cube"].select_set(False)
        click_viewport(0.5, 0.5)

    area, region = viewport()
    window().event_simulate(type="MOUSEMOVE", value="NOTHING", x=region.x + region.width // 2, y=region.y + region.height // 2)
    yield 1.5
    probe()  # the first click after startup is dropped (seen on 4.5.8 and 5.3), so this one is a warm-up
    yield 2.5
    probe()
    yield 2.5
    check(cube_selected(), "(b) control: a simulated click on the cube selects it (idle)", "event simulation is not working here")
    t_start = time.monotonic()
    ret = start_operator()
    check(ret == {"RUNNING_MODAL"}, "operator started modal", str(ret))
    flips = []
    for _ in range(4):
        yield 1.0
        probe()
        yield 2.0
        flips.append(cube_selected())
    deadline = time.monotonic() + 90
    while props.progress_total and time.monotonic() < deadline:
        yield 0.2
    t_end = time.monotonic()
    yield 0.5
    check(props.progress_total == 0, "prepare finished", f"after {t_end - t_start:.1f}s")
    log(f"INFO run A took {t_end - t_start:.1f}s")

    run_ticks = [t for t in ticks if t_start <= t <= t_end]
    gaps = [b - a for a, b in zip(run_ticks, run_ticks[1:])]
    log(f"INFO timer: {len(run_ticks)} ticks, max gap {max(gaps):.3f}s, mean {sum(gaps) / len(gaps):.3f}s")
    check(len(run_ticks) > 100 and max(gaps) <= 0.25, "(a) a 0.1 s timer never gaps over 0.25 s", f"max {max(gaps):.3f}s")
    check(all(flips), "(b) four simulated clicks in the viewport were all handled while prepare ran", str(flips))

    seq = [u for u in updates if t_start <= u[0] <= t_end]
    changes = [seq[0]] + [b for a, b in zip(seq, seq[1:]) if b[1] != a[1]]
    change_gaps = [b[0] - a[0] for a, b in zip(changes, changes[1:])]
    percents = [u[1] for u in seq]
    check(percents == sorted(percents) and percents[-1] >= 90, "(c) percent only rises and reaches the end", f"last {percents[-1]}")
    log(f"INFO progress: {len(seq)} updates, {len(changes)} percent changes, longest wait for a change {max(change_gaps):.2f}s")
    check(max(change_gaps) <= 1.0, "(c) percent changes at least every second", f"{max(change_gaps):.2f}s")
    counted = []
    for _, _, text in seq:
        if text and "/" in text:
            counted.append((text.rsplit(" ", 1)[0], int(text.rsplit(" ", 1)[1].split("/")[0])))
    labels = {c[0] for c in counted}
    check({"Getting file lists", "Checking files on disk"} <= labels, "(c) both phases show a count in the status text", str(labels))
    for label in labels:
        nums = [n for l, n in counted if l == label]
        check(nums == sorted(nums) and nums[-1] > nums[0], f"(c) the '{label}' count advances", f"{nums[:3]}..{nums[-1]}")
    check(len(hook_calls) == 1 and len(hook_calls[0].entries) == len(assets) and not hook_calls[0].unknown, "(d) the dialog hook ran once with every asset prepared", f"{len(hook_calls)} calls")
    check(hook_calls and hook_calls[0].requests == len(assets), "all sizes came over the pooled session", str(hook_calls[0].requests if hook_calls else None))

    # ---- Run B: cancelled
    cache_path = sc.cache_path(LIB)
    full = sc.load(LIB)
    sc.save(LIB, {s: full[s] for s in list(full)[:100]})  # a previous, smaller, complete cache
    before = cache_path.read_bytes()
    hook_calls.clear()
    yield 0.5
    ret = start_operator()
    check(ret == {"RUNNING_MODAL"}, "second run started", str(ret))
    yield 1.5
    check(props.progress_total > 0 and props.progress_percent < 100, "second run is mid-way", f"{props.progress_percent}%")
    t0 = time.monotonic()
    bpy.ops.pha.cancel_download()
    while props.progress_total and time.monotonic() - t0 < 5:
        yield 0.02
    dt = time.monotonic() - t0
    check(props.progress_total == 0 and dt <= 1.0, "(e) cancel ends the operator within 1 s", f"{dt:.2f}s")
    yield 2.0  # a worker that is mid-request may still be running: it must write nothing
    check(not hook_calls, "(e) no dialog hook after cancel")
    check(cache_path.read_bytes() == before, "(f) the previous cache is byte-identical")
    check(not list(LIB.glob("*.tmp")), "(f) no temp file left")
    check(len(sc.load(LIB)) == 100, "(f) and it still parses")
    props.progress_cancel = False
    fixtures.addon_module("utils.download_stream").reset_cancel()

    httpd.shutdown()


def finish():
    LOG.write_text("\n".join(lines))
    log(f"SUMMARY {counts['passed']} passed, {counts['failed']} failed")
    bpy.ops.wm.quit_blender()


gen = None


def driver():
    global gen
    try:
        if gen is None:
            gen = scenario()
        return next(gen)
    except StopIteration:
        finish()
    except Exception:
        log("EXCEPTION " + traceback.format_exc())
        counts["failed"] += 1
        finish()
    return None


bpy.app.timers.register(driver, first_interval=2.0)
