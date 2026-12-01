r"""Bulk Download in a real Blender window (WP6): the Fetch menu row, the dialog and its refusals, the banners, the status
bar, the background job (responsiveness, progress, cancel, resume), quitting and disabling the add-on mid-job.
Not part of the headless run (tests/run.py globs test_*.py). Run it with plain Python, which starts a real Blender per build:

    python tests/gui_bulk_download.py [scenario|quit|disable|newfile]      # default: scenario

or inside Blender (do not touch the mouse meanwhile; it quits by itself):

    blender --factory-startup --enable-event-simulate --window-geometry 100 100 1500 900 --python tests/gui_bulk_download.py

Env: PHA_GUI_SHOTS (screenshot folder, default C:\Poly Haven\info\addon_v1.2.4\screenshots), PHA_GUI_TAG (default the
Blender version, e.g. 4.5), PHA_GUI_MODE (scenario | quit | disable | newfile; set by the parent).

Phase A uses the full-size synthetic library of tests (real asset list and file lists of all 2,393 assets, served by a local
stand-in; env PHA_TEST_SIZES, default E:\pha_tests\sizes_bench\lib) for the dialog, its refusals and the banners.
Phase B uses the nine real assets of tests/bulk_remote.py behind a slow local server for the job itself.
Buttons are found by colour in a screenshot (the blue Download button), not by position, so the layout can change.
"""

import json
import os
import shutil
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parent))
MODE = os.environ.get("PHA_GUI_MODE", "scenario")
WORK = Path(os.environ.get("PHA_TEST_WORK", r"E:\pha_tests")) / "wp6g"
BENCH = Path(os.environ.get("PHA_TEST_SIZES", r"E:\pha_tests\sizes_bench\lib"))
SHOTS = Path(os.environ.get("PHA_GUI_SHOTS", r"C:\Poly Haven\info\addon_v1.2.4\screenshots"))


# --- The parent: one Blender per build and round ----------------------------------------------------------------


def kill_tree(pid):
    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)


def strays():
    """Pids of Blender processes started by this test that are still around (their command line names the test folder)."""
    out = subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*wp6g*' -and $_.Name -like 'blender*' } | ForEach-Object { $_.ProcessId }"],
        capture_output=True, text=True).stdout
    return [int(x) for x in out.split()]


TIMEOUTS = {"scenario": 600, "quit": 150, "disable": 240, "newfile": 240}  # seconds: the hard limit for one Blender, then it is killed


def parent(mode):
    import run  # tests/run.py: the build list

    WORK.mkdir(parents=True, exist_ok=True)
    failed = 0
    rounds = 2 if mode == "quit" else 1
    for exe in run.builds():
        for n in range(rounds):
            marker = WORK / f"{mode}_marker.txt"
            marker.unlink(missing_ok=True)
            logfile = WORK / f"{mode}_{exe.parent.name}_{n + 1}.out.txt"
            env = dict(os.environ, PHA_GUI_MODE=mode)
            # Blender's output goes to a file: a pipe that nobody reads fills up and freezes Blender
            with open(logfile, "w", encoding="utf-8", errors="replace") as out:
                proc = subprocess.Popen(
                    run.gui_args(exe) + ["--python", str(HERE)],
                    stdout=out, stderr=subprocess.STDOUT, env=env,
                )
                t_quit = None
                started = time.monotonic()
                timed_out = False
                while proc.poll() is None:
                    if mode == "quit" and t_quit is None and marker.exists():
                        t_quit = time.monotonic()
                    if time.monotonic() - started > TIMEOUTS[mode] or (t_quit is not None and time.monotonic() - t_quit > 30):
                        timed_out = True
                        kill_tree(proc.pid)  # the Blender and any background Blender it started
                        break
                    time.sleep(0.05)
                proc.wait()
            text = logfile.read_text(encoding="utf-8", errors="replace")
            left = strays()
            for pid in left:
                kill_tree(pid)
            tag = f"{exe.parent.name} {mode} round {n + 1}"
            if mode == "quit":
                dt = None if t_quit is None else time.monotonic() - t_quit
                ok = t_quit is not None and not timed_out and proc.returncode == 0 and dt < 8 and not left
                print(f"{'PASS' if ok else 'FAIL'} {tag}: quit mid-build, exit code {proc.returncode}, "
                      + (f"ended {dt:.1f}s after the quit" if dt is not None else "never reached the quit")
                      + f", {len(left)} Blender processes left behind")
                failed += 0 if ok else 1
                if not ok:
                    print("\n".join(text.splitlines()[-15:]))
            else:
                rows = [l for l in text.splitlines() if l.startswith(("PASS", "FAIL", "EXCEPTION", "INFO", "SUMMARY"))]
                print(f"{exe.parent.name}:")
                print("\n".join(rows))
                bad = timed_out or proc.returncode != 0 or left or any(l.startswith(("FAIL", "EXCEPTION")) for l in rows)
                if timed_out:
                    print(f"FAIL {tag}: hard timeout of {TIMEOUTS[mode]} s, Blender killed")
                elif proc.returncode != 0:
                    print(f"FAIL {tag}: Blender exited with code {proc.returncode} (hex {proc.returncode & 0xFFFFFFFF:#x}); the end of its output follows")
                    print("\n".join(text.splitlines()[-8:]))
                if left:
                    print(f"FAIL {tag}: {len(left)} Blender processes left behind")
                failed += 1 if bad else 0
    print(f"RESULT {failed} build runs failed")
    sys.exit(1 if failed else 0)


try:
    import bpy

    IN_BLENDER = hasattr(bpy, "app")  # a stub bpy may be importable from plain Python
except ImportError:
    IN_BLENDER = False

if not IN_BLENDER:
    parent(sys.argv[1] if len(sys.argv) > 1 else "scenario")

# --- Inside Blender ---------------------------------------------------------------------------------------------

import bpy  # noqa: E402
import bulk_remote as br  # noqa: E402
import fixtures  # noqa: E402

TAG = os.environ.get("PHA_GUI_TAG", "{}.{}".format(*bpy.app.version[:2]))
LOG = WORK / f"gui_bulk_download_{MODE}_{TAG}.log"
# An access violation (a Blender crash) writes every Python thread's stack here, which says what was running
import faulthandler  # noqa: E402

WORK.mkdir(parents=True, exist_ok=True)
faulthandler.enable(file=open(WORK / f"faulthandler_{MODE}_{TAG}.txt", "w"), all_threads=True)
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


def props():
    return bpy.context.window_manager.pha_props


def state():
    return props().bulk_download


def big_area():
    return max((a for a in window().screen.areas), key=lambda a: a.width * a.height)


def screenshot_to(path):
    with bpy.context.temp_override(window=window(), screen=window().screen):
        bpy.ops.screen.screenshot(filepath=str(path))


def shot(name):
    """A real-window screenshot saved for the owner."""
    SHOTS.mkdir(parents=True, exist_ok=True)
    path = SHOTS / f"{os.environ.get('PHA_SHOT_PREFIX', 'real_')}bulk_{name}_{TAG}.png"
    screenshot_to(path)
    log(f"INFO screenshot {path.name}")


def mouse(x, y):
    window().event_simulate(type="MOUSEMOVE", value="NOTHING", x=int(x), y=int(y))


def key(name):
    w = window()
    w.event_simulate(type=name, value="PRESS", x=w.width // 2, y=w.height // 2)
    w.event_simulate(type=name, value="RELEASE", x=w.width // 2, y=w.height // 2)


def click(x, y):
    """A click needs the move, the press and the release in separate ticks: this is a generator."""
    mouse(x, y)
    yield 0.3
    window().event_simulate(type="LEFTMOUSE", value="PRESS", x=int(x), y=int(y))
    yield 0.2
    window().event_simulate(type="LEFTMOUSE", value="RELEASE", x=int(x), y=int(y))
    yield 0.5


def screen_pixels():
    """The window's pixels from a screenshot, an array (height, width, 3) of 0 to 255 with the origin bottom left."""
    import numpy as np

    path = WORK / "probe.png"
    screenshot_to(path)
    time.sleep(0.3)
    img = bpy.data.images.load(str(path))
    try:
        w, h = img.size
        return np.array(img.pixels[:], dtype=np.float32).reshape(h, w, 4)[:, :, :3] * 255
    finally:
        bpy.data.images.remove(img)


def find_blue_button():
    """(x, y, width) of the dialog's blue confirm button in window pixels (origin bottom left), from a screenshot: the widest
    bar of "selected blue" pixels at least 120 wide (the button, even on a build that draws it narrow). None when there is none."""
    import numpy as np

    px = screen_pixels()
    h = px.shape[0]
    blue = (abs(px[:, :, 0] - 71) < 22) & (abs(px[:, :, 1] - 114) < 22) & (abs(px[:, :, 2] - 179) < 22)
    found = []  # (y, run length, centre x) of every row with a long blue run
    for y in range(h):
        row = blue[y]
        if row.sum() < 120:
            continue
        xs = np.flatnonzero(row)
        run = max(np.split(xs, np.flatnonzero(np.diff(xs) > 1) + 1), key=len)
        if len(run) >= 120:
            found.append((y, len(run), int(run[0] + run[-1]) // 2))
    if not found:
        return None
    # the button is the lowest blue bar: it is half the dialog wide on 4.5 to 5.3 alpha and a fixed narrow one, right
    # aligned, on 5.3 final, where it is not wider than the selected tabs and the header above it
    found = [f for f in found if f[0] <= min(g[0] for g in found) + 30]
    widest = max(f[1] for f in found)
    rows = sorted(f for f in found if f[1] >= widest - 4)
    mid = rows[len(rows) // 2]
    best = (mid[2], mid[0], mid[1])
    return best


def find_select_all():
    """(x, y) of the dialog's Select all button, in window pixels (origin bottom left): the dialog is not where one build
    puts it on another, so it is read off a screenshot. The button is 30 px above the blue confirm button's middle row,
    which is where its grey starts, 80 px wide. None when it is not there."""
    import numpy as np

    spot = find_blue_button()
    if spot is None:
        return None
    px = screen_pixels()
    band = px[spot[1] + 22: spot[1] + 39]  # the button's rows
    grey = (abs(band - 84) < 3).all(axis=2).any(axis=0)  # a pixel of button grey in any of them (the text breaks a row)
    xs = np.flatnonzero(grey)
    runs = [r for r in np.split(xs, np.flatnonzero(np.diff(xs) > 12) + 1) if len(r) and r[-1] - r[0] >= 60]
    return None if not runs else (int(runs[0][0]) + 40, spot[1] + 30)


def click_download(before_click=None):
    """Click the dialog's blue button (a generator); logs where it was found. before_click runs once the button is found, after
    the screenshot and pixel search (which block the main thread for a few hundred ms) and just before the click."""
    spot = find_blue_button()
    log(f"INFO confirm button found at {spot}")
    if spot is None:
        check(False, "the confirm button is visible")
        return
    if before_click:
        before_click()
    yield from click(spot[0], spot[1] + 2)


def area_region(area):
    return next(r for r in area.regions if r.type == "WINDOW")


# --- The stand-in for the API (phase A: the full library) --------------------------------------------------------


class BenchServer:
    def __init__(self, delay):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        self.delay = delay
        self.list_bytes = (BENCH / "asset_list_cache.json").read_bytes()
        self.hits = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def do_GET(self):
                path = self.path.split("?")[0]
                if path == "/assets":
                    body = outer.list_bytes
                else:
                    time.sleep(outer.delay)
                    slug = path.rsplit("/", 1)[-1]
                    outer.hits.append(slug)
                    try:
                        body = json.dumps(json.loads((BENCH / slug / "info.json").read_text())["files"]).encode()
                    except OSError:
                        body = b"{}"
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)

        class Quiet(ThreadingHTTPServer):
            daemon_threads = True

            def handle_error(self, *a):
                pass

        self.httpd = Quiet(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def close(self):
        self.httpd.shutdown()


# --- Setup ------------------------------------------------------------------------------------------------------

opened = []  # when the dialog hook ran
laters = []  # reopen / job launches scheduled from execute()
prepares = []  # run_prepare calls


def setup():
    fixtures.setup_library(fixtures.HDRI)
    fixtures.load_addon()
    for name in ("bulk_job", "bulk_remember", "bulk_state", "bulk_plan", "bulk_prepare", "download_stream", "http_pool", "catalog_match", "progress"):
        M[name] = fixtures.addon_module(f"utils.{name}")
    M["op"] = fixtures.addon_module("operators.bulk_download")
    M["prep"] = fixtures.addon_module("operators.bulk_download_prepare")
    # Count the dialog openings, the reopen/launch timers and the prepare runs
    real_open, real_later, real_run = M["op"].open_dialog, M["op"]._later, M["prep"].run_prepare

    def open_dialog(context, result):
        opened.append(time.monotonic())
        return real_open(context, result)

    def later(window_, area, region, op, *a):
        laters.append(op)
        return real_later(window_, area, region, op, *a)

    def run_prepare(*a, **k):
        prepares.append(1)
        return real_run(*a, **k)

    M["op"].open_dialog = open_dialog
    M["op"]._later = later
    M["prep"].run_prepare = run_prepare


def set_library(path):
    pref = next(l for l in bpy.context.preferences.filepaths.asset_libraries if l.name.lower() == "poly haven")
    pref.path = str(path)


def start_prepare():
    area = big_area()
    with bpy.context.temp_override(window=window(), screen=window().screen, area=area, region=area_region(area)):
        return bpy.ops.pha.bulk_download_prepare("INVOKE_DEFAULT")


def wait_dialog(n_opened, timeout=120):
    """Wait until the dialog hook has run n_opened times and prepare has ended."""
    t = time.monotonic()
    while time.monotonic() - t < timeout:
        yield 0.2
        if len(opened) >= n_opened and props().progress_total == 0:
            yield 1.0
            return
    check(False, "the dialog opened in time", f"{len(opened)} of {n_opened}")


def wait_idle(what, timeout=120):
    t = time.monotonic()
    while time.monotonic() - t < timeout:
        yield 0.2
        if props().progress_total == 0:
            yield 0.4
            if props().progress_total == 0:
                return
    check(False, f"{what} finished in time")


def refresh_dialog():
    """The dialog only redraws on interaction: wiggle the mouse over it."""
    w = window()
    mouse(w.width // 2, w.height // 2)
    yield 0.3
    mouse(w.width // 2 + 3, w.height // 2 + 3)
    yield 0.6


def close_dialog():
    mouse(window().width // 2, window().height // 2)
    key("ESC")


# --- Scenario ---------------------------------------------------------------------------------------------------


def phase_a():
    bs, bj = M["bulk_state"], M["bulk_job"]
    assets = json.loads((BENCH / "asset_list_cache.json").read_text())
    server = BenchServer(0.02)
    M["bulk_prepare"].API_BASE = server.url
    lib = WORK / "big"
    shutil.rmtree(lib, ignore_errors=True)
    lib.mkdir(parents=True)
    set_library(lib)
    area = big_area()
    area.ui_type = "ASSETS"
    yield 1.0
    space = area.spaces.active
    space.params.asset_library_reference = "Poly Haven"
    yield 1.5
    key("ESC")  # the splash screen
    yield 1.0

    # --- The Fetch menu with the new row, opened by clicking the dropdown arrow and hovering the row (its tooltip shows)
    arrow = (int(os.environ.get("PHA_GUI_ARROW_X", "348" if bpy.app.version < (5, 0) else "401")), window().height - int(os.environ.get("PHA_GUI_ARROW_Y", "38")))
    yield from click(*arrow)
    yield 0.8
    row = (int(os.environ.get("PHA_GUI_ROW_X", "400" if bpy.app.version < (5, 0) else "453")), window().height - int(os.environ.get("PHA_GUI_ROW_Y", "160")))
    mouse(*row)
    yield 0.5
    mouse(row[0] + 2, row[1])
    yield 2.5
    shot("fetch_menu")
    if os.environ.get("PHA_GUI_STOP") == "menu":
        return
    # --- Preparing: the row is clicked, which starts prepare; the status bar shows its progress
    n_before = len(opened)
    yield from click(*row)
    yield 3.0
    check(len(prepares) == 1 and props().progress_total > 0, "clicking Bulk Download... in the Fetch menu started prepare")
    check(props().progress_total > 0, "status bar progress is up while preparing")
    # Blender 4.5.8 crashes (access violation inside its own screen.screenshot operator) in about half the runs when a screenshot
    # is taken while prepare runs, so this one is opt-in; 8 of 8 runs without it passed. The checks around it do not need it
    if os.environ.get("PHA_GUI_PREPARING_SHOT"):
        shot("preparing")
    yield from wait_dialog(n_before + 1)
    check(len(prepares) == 1, "one prepare run so far", len(prepares))
    st = state()
    check(len(st.items) == len(assets), "the dialog is filled with every asset", len(st.items))
    check(st.resolutions == {"4K"} and st.type_filter == "ALL" and M["bulk_state"].summary(st).selected == 0, "default state without a job")
    shot("dialog_default")

    # --- Nothing selected: refused, dialog back at once, no second prepare
    n_laters = len(laters)
    yield from click_download()
    yield 1.5
    check(laters[n_laters:] == ["bulk_download"], "nothing selected: the dialog is reopened from a timer", laters[n_laters:])
    check(len(prepares) == 1, "and prepare did not run again", len(prepares))
    check(state().resolutions == {"4K"} and len(state().items) == len(assets), "state intact after the refusal")
    shot("nothing_selected")

    # --- In use: models, a catalog, 4K + 8K, some hidden selections
    cm = M["catalog_match"]
    seating = next((u for u, p in cm.catalogs_for_type(2) if p == "Models/Furniture/Seating"), "ALL")
    bs.apply_settings(st, resolutions={"4K", "8K"}, type_filter="MODELS", catalog_filter=seating)
    match = bs.matching_slugs(st)
    other = [s for s, a in assets.items() if a["type"] == 1][:2]
    bs.set_selected(st, match[: 15] + other)
    yield from refresh_dialog()
    shot("dialog_in_use")

    # --- The Select all button under the list (bottom left, in the counts row; read off the 1500x900 screenshot): the same
    # action as the header checkbox, and it reads Deselect all once every listed row is ticked
    select_all = find_select_all()
    check(select_all is not None, "the Select all button is visible")
    check(not st.select_all, "some listed rows are not ticked yet")
    yield from click(*(select_all or (0, 0)))
    check(st.select_all and bs.summary(st).selected == len(match) + len(other), "clicking Select all ticks every listed row, hidden selections stay", str(bs.summary(st).selected))
    yield from refresh_dialog()
    shot("select_all_on")
    yield from click(*select_all)
    check(not st.select_all and bs.summary(st).selected == len(other), "clicking Deselect all clears the listed rows only", str(bs.summary(st).selected))
    bs.set_selected(st, match[: 15] + other)
    yield from refresh_dialog()

    # --- Not enough space: everything at 8K against a disk with 120 GB free
    import shutil as sh

    real_usage = sh.disk_usage
    sh.disk_usage = lambda p: type("U", (), {"total": 1 << 40, "used": 0, "free": int(120.4 * 1024**3)})()
    try:
        bs.apply_settings(st, resolutions={"8K"}, type_filter="ALL", catalog_filter="ALL")
        bs.set_selected(st, list(assets))
        yield from refresh_dialog()
        n_laters = len(laters)
        yield from click_download()
        yield 1.5
        check(laters[n_laters:] == ["bulk_download"], "not enough space: the dialog is reopened", laters[n_laters:])
        check(len(prepares) == 1, "and prepare still ran once", len(prepares))
        shot("not_enough_space")
    finally:
        sh.disk_usage = real_usage
    close_dialog()
    yield 1.0

    # --- The banners, from job files in the library (prepare is warm now: the sizes cache is full)
    textures = [s for s, a in assets.items() if a["type"] == 1][:30]
    newest = [s for s, a in assets.items() if a["type"] == 1][-2:]  # two textures published after the remembered job
    known = [s for s in assets if s not in newest]
    hashes = {textures[0]: "old_hash"}
    now = time.time()
    for name, job in (
        ("banner_interrupted", bj.make_job(bj.INTERRUPTED, ["4K"], {"type": "TEXTURES", "catalog": "ALL", "search": "", "hide_complete": False},
                                           {"by": "NAME", "reverse": False}, textures, True, list(assets), {}, now=now - 3 * 86400,
                                           remaining_bytes=61 * 1024**3)),
        ("banner_completed", bj.make_job(bj.COMPLETED, ["4K"], {"type": "TEXTURES", "catalog": "ALL", "search": "", "hide_complete": False},
                                         {"by": "NAME", "reverse": False}, textures, True, known, hashes, now=now - 12 * 86400,
                                         finished_at=now - 12 * 86400)),
    ):
        bj.save(lib, job)
        state().library = ""  # a Blender session that has not opened this dialog yet: the job file applies once, then the state is kept
        n_before = len(opened)
        start_prepare()
        yield from wait_dialog(n_before + 1)
        banner = M["op"].ephemeral.bulk_banner if hasattr(M["op"], "ephemeral") else fixtures.addon_module("ephemeral").bulk_banner
        log(f"INFO {name}: {banner}")
        check(banner is not None and banner["kind"] == name.split("_")[1], f"{name}: the banner shows", banner)
        check(state().type_filter == "TEXTURES" and len(bs.selected_slugs(state())) >= 30, f"{name}: the remembered job is applied")
        shot(name)
        if name == "banner_completed":
            check("2 new, 1 updated assets" in banner["text"], "completed banner counts what is new and updated", banner["text"])
            # Start Over from the dialog's own button
            bpy.ops.pha.bulk_download_reset()
            check(state().type_filter == "ALL" and not bs.selected_slugs(state()) and fixtures.addon_module("ephemeral").bulk_banner is None, "Start Over resets the dialog")
            check((lib / bj.JOB_NAME).exists(), "and keeps the job file")
            yield from refresh_dialog()
            shot("banner_start_over")
        close_dialog()
        yield 1.0
    # Reopening keeps what the user chose (spec 5.1: the in-memory state survives until Blender restarts): the job file above is
    # not applied again, a changed resolution and selection stay, and only the sizes and on-disk columns are refreshed
    bs.apply_settings(state(), resolutions={"8K"}, type_filter="MODELS", search="chair")
    bs.set_selected(state(), textures[:3])
    n_before = len(opened)
    start_prepare()
    yield from wait_dialog(n_before + 1)
    check(state().resolutions == {"8K"} and state().type_filter == "MODELS" and state().search == "chair",
          "reopening the dialog keeps the resolutions and filters", f"{state().resolutions} {state().type_filter} {state().search!r}")
    check(bs.selected_slugs(state()) == textures[:3], "and the selection", str(len(bs.selected_slugs(state()))))
    close_dialog()
    yield 1.0
    server.close()
    area.ui_type = "VIEW_3D"
    yield 0.5


def phase_b_setup(slow=0.05, big=12 * 1024 * 1024):
    """Nine real assets behind a slow local server; four fetched, the rest not. Returns (remote, lib)."""
    remote = br.Remote()
    M["bulk_prepare"].API_BASE = remote.url
    lib = WORK / "small"
    shutil.rmtree(lib, ignore_errors=True)
    lib.mkdir(parents=True)
    for slug, name, res in (("white_marble", "textures/white_marble_diff_2k.jpg", "2k"), ("fine_grained_wood", None, "2k"),
                            ("kloofendal_misty_morning_puresky", "kloofendal_misty_morning_puresky_2k.hdr", "2k"),
                            ("ceramic_vase_01", None, "2k"), ("blue_metal_plate", None, "2k")) if big else ():
        if name is None:
            name = next(iter(remote.files[slug]["blend"][res]["blend"]["include"]))
        remote.make_big(slug, name, res, big)
        remote.slow[remote.path_of(slug, name)] = slow
    built = ["white_marble", "fine_grained_wood", "kloofendal_misty_morning_puresky", "ceramic_vase_01"]
    for slug in built:  # as Fetch would have left them against this server (the file lists include the big files)
        folder = lib / slug
        shutil.copytree(remote.source_dir(slug), folder)
        info = json.loads((folder / "info.json").read_text())
        info.update(remote.assets[slug])
        info["files"] = remote.files[slug]
        (folder / "info.json").write_text(json.dumps(info, indent=4))
    set_library(lib)
    return remote, lib


def select_all_small(resolutions={"2K"}):
    bs = M["bulk_state"]
    st = state()
    bs.apply_settings(st, resolutions=resolutions, type_filter="ALL", catalog_filter="ALL", search="")
    bs.set_selected(st, br.ALL)


def phase_b():
    bs, bj, ds = M["bulk_state"], M["bulk_job"], M["download_stream"]
    remote, lib = phase_b_setup()
    # The 3D viewport again, for the input probe
    ticks = []

    def tick():
        ticks.append(time.monotonic())
        return 0.1

    bpy.app.timers.register(tick, first_interval=0.1)

    def probe():
        bpy.data.objects["Cube"].select_set(False)
        area = next(a for a in window().screen.areas if a.type == "VIEW_3D")
        r = area_region(area)
        x, y = r.x + r.width // 2, r.y + r.height // 2
        mouse(x, y)
        window().event_simulate(type="LEFTMOUSE", value="PRESS", x=x, y=y)
        window().event_simulate(type="LEFTMOUSE", value="RELEASE", x=x, y=y)

    yield 0.5
    probe()  # the first click after startup is dropped: a warm-up
    yield 2.0
    probe()
    yield 2.0
    check(bpy.data.objects["Cube"].select_get(), "control: a simulated click selects the cube when idle")

    # --- Run 1: prepare, dialog, click Download, watch, cancel
    n_before, n_prep = len(opened), len(prepares)
    start_prepare()
    yield from wait_dialog(n_before + 1)
    check(len(prepares) == n_prep + 1, "prepare ran for the dialog")
    select_all_small()
    yield from refresh_dialog()
    summ = bs.summary(state())
    log(f"INFO selection: {summ.selected} assets, {summ.bytes} bytes")
    check(summ.bytes > 0, "there is something to download")
    started = []  # the timer is watched from the click on, not from the test's own screenshot and pixel search before it
    yield from click_download(before_click=lambda: started.append(time.monotonic()))
    t_start = started[0]
    yield 2.0
    check(props().progress_total > 0 and "Bulk" in props().progress_word, "status bar shows the bulk job", props().progress_word)
    updates = []
    deadline = time.monotonic() + 8
    flips = []
    while time.monotonic() < deadline and props().progress_total:
        updates.append((time.monotonic(), props().progress_percent))
        yield 1.0
        probe()
        yield 0.5
        flips.append(bpy.data.objects["Cube"].select_get())
        if props().progress_percent >= 15 and "downloading" not in M:
            M["downloading"] = True
            shot("downloading")
        if len(flips) >= 4:
            break
    log(f"INFO percent samples {[p for _, p in updates]}")
    pct = [p for _, p in updates]
    check(props().progress_total > 0, "the job is still running after several seconds")
    check(pct == sorted(pct) and pct[-1] > pct[0], "progress advances", pct)
    check(sum(flips) >= 3, "clicks in the viewport are handled while the job runs", flips)
    run_ticks = [t for t in ticks if t_start <= t]
    gaps = [b - a for a, b in zip(run_ticks, run_ticks[1:])]
    log(f"INFO timer ticks {len(run_ticks)}, largest gaps {[round(g, 3) for g in sorted(gaps)[-3:]]}")
    check(len(run_ticks) > 50 and max(gaps) <= 0.25, "a 0.1 s timer never gaps over 0.25 s while the job runs", f"{len(run_ticks)} ticks, max {max(gaps):.3f}s")
    jf = bj.load(lib)
    check(jf is not None and jf["state"] == "running", "job file says running", jf and jf["state"])
    t0 = time.monotonic()
    bpy.ops.pha.cancel_download()
    while props().progress_total and time.monotonic() - t0 < 5:
        yield 0.02
    dt = time.monotonic() - t0
    check(props().progress_total == 0 and dt <= 1.0, "cancel ends the job within 1 s", f"{dt:.2f}s")
    yield 1.0
    jf = bj.load(lib)
    check(jf and jf["state"] == "interrupted" and jf["remaining_bytes"] > 0, "job file says interrupted", jf and jf["state"])
    check(list(lib.rglob("*.part")), "partial files are kept")
    props().progress_cancel = False
    ds.reset_cancel()

    # --- Run 2: the dialog resumes, the job completes
    remote.slow.clear()
    n_before = len(opened)
    start_prepare()
    yield from wait_dialog(n_before + 1)
    banner = fixtures.addon_module("ephemeral").bulk_banner
    check(banner and banner["kind"] == "interrupted" and "Press Download to resume" in banner["text"], "the interrupted banner is shown", banner)
    check(set(bs.selected_slugs(state())) == set(br.ALL) and state().resolutions == {"2K"}, "the old selection and resolutions are back")
    yield from click_download()
    yield from wait_idle("the resumed job", 120)
    jf = bj.load(lib)
    check(jf and jf["state"] == "completed" and not jf["failed"], "job file says completed", jf and (jf["state"], jf["failed"]))
    check(not list(lib.rglob("*.part")), "no partial files left")
    for slug in br.ALL:
        folder = lib / slug
        check((folder / "info.json").exists(), f"{slug} is built")
    wm = lib / "white_marble"
    ok = all((wm / rel).exists() and (wm / rel).stat().st_size == size for rel, size, _m in
             [(r, f["size"], f["md5"]) for r, f in remote.files["white_marble"]["blend"]["2k"]["blend"]["include"].items()])
    check(ok, "white_marble's 2K files are on disk")
    # --- Run 3: nothing left; the dialog refuses and reopens
    n_before, n_prep = len(opened), len(prepares)
    start_prepare()
    yield from wait_dialog(n_before + 1)
    select_all_small()
    yield from refresh_dialog()
    n_laters = len(laters)
    yield from click_download()
    yield 1.5
    check(laters[n_laters:] == ["bulk_download"] and len(prepares) == n_prep + 1, "everything done: refused and reopened without another prepare", (laters[n_laters:], len(prepares) - n_prep))
    close_dialog()
    yield 1.0
    remote.close()


def slow_build():
    """Builds that hang: make_blend.py is replaced by a script that says it started and then sleeps. Returns the marker."""
    marker = WORK / "build_started.txt"
    marker.unlink(missing_ok=True)
    script = WORK / "slow_make_blend.py"
    script.write_text(f"import time, pathlib\npathlib.Path(r'{marker}').write_text('x')\ntime.sleep(300)\n")
    M["bulk_download_job"] = fixtures.addon_module("utils.bulk_download_job")
    M["bulk_download_job"].MAKE_BLEND = script
    return marker


def job_in_progress(remote, lib, marker):
    """For quit and disable: open the dialog through the real prepare operator, start the real job, wait until bytes flow."""
    start_prepare()
    yield from wait_dialog(len(opened) + 1)
    select_all_small()
    yield from refresh_dialog()
    yield from click_download()
    t = time.monotonic()
    while time.monotonic() - t < 60:
        yield 0.2
        if marker.exists():
            yield 1.0
            return
    check(False, "a build started")


def scenario_quit():
    remote, lib = phase_b_setup(slow=0, big=None)
    marker = slow_build()
    yield from job_in_progress(remote, lib, marker)
    log("INFO quitting mid-build")
    (WORK / "quit_marker.txt").write_text(f"{props().progress_percent}")
    bpy.ops.wm.quit_blender()
    yield 5.0


def scenario_disable():
    import addon_utils

    remote, lib = phase_b_setup(slow=0, big=None)
    marker = slow_build()
    yield from job_in_progress(remote, lib, marker)
    check(props().progress_total > 0 and marker.exists(), "a build is running before the add-on is disabled")
    check(len(slow_children()) > 0, "its background Blender exists", slow_children())
    thread_count = threading_count()
    t0 = time.monotonic()
    addon_utils.disable(fixtures.PACKAGE)
    log(f"INFO disable took {time.monotonic() - t0:.2f}s")
    yield 1.5
    check(not hasattr(bpy.types, "PHA_OT_bulk_download_job"), "the operators are gone")
    alive = [t.name for t in __import__("threading").enumerate() if t.name == "pha_bulk_download" and t.is_alive()]
    check(not alive, "the job thread stopped", alive)
    check(not slow_children(), "no background Blender is left", slow_children())
    ticked = []

    def beat():
        ticked.append(1)
        return 0.1

    bpy.app.timers.register(beat, first_interval=0.1)
    yield 1.0
    log(f"INFO timers after disable: {len(ticked)} beats")  # Blender surviving is proved by this script reaching its end and exiting with code 0
    # Blender freed the running modal without calling its cancel(): the add-on itself has to have cleaned up
    lj = fixtures.addon_module("utils.live_jobs")
    check(not lj._timers and not lj.busy(), "no window timer and no live job is left", f"{lj._timers} {lj.names()}")
    addon_utils.enable(fixtures.PACKAGE, default_set=True)
    yield 0.5
    check(props().progress_total == 0 and props().progress_percent == 0, "after enabling again progress_total is 0", props().progress_total)
    with window_override():
        polls = (
            bpy.ops.pha.pull_from_polyhaven.poll(),
            bpy.ops.pha.bulk_download_prepare.poll(),
            bpy.ops.pha.bulk_download.poll(),
            bpy.ops.pha.bulk_delete_scan.poll(),
        )
    check(all(polls), "Fetch, Bulk Download (prepare and dialog) and Scan are usable again", str(polls))
    remote.close()
    yield 0.5


def window_override():
    win = window()
    area = max(win.screen.areas, key=lambda a: a.width * a.height)
    return bpy.context.temp_override(window=win, screen=win.screen, area=area, region=next(r for r in area.regions if r.type == "WINDOW"))


def scenario_newfile():
    """File > New (or Open) mid-job: Blender calls the modal's cancel(). The job stops, the job file says interrupted with what
    was left, the console says why, and everything is usable again."""
    import logging

    remote, lib = phase_b_setup(slow=0, big=None)
    marker = slow_build()
    caught = []

    class Catch(logging.Handler):
        def emit(self, record):
            caught.append(record.getMessage())

    handler = Catch(level=logging.WARNING)
    logging.getLogger(fixtures.PACKAGE).addHandler(handler)
    yield from job_in_progress(remote, lib, marker)
    check(props().progress_total > 0 and marker.exists(), "a build is running before the file is replaced")
    bj = fixtures.addon_module("utils.bulk_job")
    before = bj.load(lib)
    check(before and before["state"] == bj.RUNNING, "the job file says running", before and before["state"])
    bpy.ops.wm.read_homefile(app_template="")
    yield 1.5
    after = bj.load(lib)
    check(after is not None and after["state"] == bj.INTERRUPTED, "after File > New the job file says interrupted", after and after["state"])
    check(after is not None and after["selected"] == before["selected"] and "remaining_bytes" in after, "with the same selection and what was left (the bytes were all in: only the build was pending)", str(after))
    check(any("bulk download was stopped" in m for m in caught), "the console says the download was stopped", str(caught))
    report_failed = [m for m in caught if "report from cancel() was not possible" in m]
    log(f"INFO self.report() from cancel(): {'NOT usable: ' + report_failed[0] if report_failed else 'did not raise'}")
    check(not slow_children(), "the background Blender was killed", slow_children())
    check(props().progress_total == 0, "progress_total is back to 0", props().progress_total)
    lj = fixtures.addon_module("utils.live_jobs")
    check(not lj._timers and not lj.busy(), "no window timer and no live job is left", f"{lj._timers} {lj.names()}")
    with window_override():
        polls = (bpy.ops.pha.pull_from_polyhaven.poll(), bpy.ops.pha.bulk_download_prepare.poll(), bpy.ops.pha.bulk_delete_scan.poll())
    check(all(polls), "Fetch, Bulk Download and Scan are usable again", str(polls))
    logging.getLogger(fixtures.PACKAGE).removeHandler(handler)
    remote.close()
    yield 0.5


def slow_children():
    out = subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*slow_make_blend*' -and $_.Name -like 'blender*' } | ForEach-Object { $_.ProcessId }"],
        capture_output=True, text=True).stdout
    return [int(x) for x in out.split()]


def threading_count():
    return len(__import__("threading").enumerate())


def scenario():
    if MODE == "quit":
        yield from scenario_quit()
    elif MODE == "disable":
        yield from scenario_disable()
    elif MODE == "newfile":
        yield from scenario_newfile()
    else:
        yield from phase_a()
        if os.environ.get("PHA_GUI_STOP") != "menu":
            yield from phase_b()


def finish():
    LOG.parent.mkdir(parents=True, exist_ok=True)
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


setup()
bpy.app.timers.register(driver, first_interval=2.0, persistent=True)  # persistent: the newfile round loads another file
