"""Quitting Blender while the Bulk Download prepare step is running must exit promptly and without a crash.

Run with plain Python (it starts a real, non-background Blender per build and per round):

    python tests/gui_bulk_prepare_quit.py

Inside Blender (started by the above) it runs prepare against a very slow local server (every /files takes 5 s), waits
until workers are mid-request with work still queued, then calls wm.quit_blender(). The parent checks the process
exits within 8 s of the quit with exit code 0 (a crash while a thread touches bpy is an access violation). Window
positions are fixed; do not touch the mouse meanwhile.
"""

import os
import sys
import time
from pathlib import Path

try:
    import bpy

    IN_BLENDER = hasattr(bpy, "app")  # a stub bpy may be importable from plain Python
except ImportError:
    IN_BLENDER = False

HERE = Path(__file__).resolve()
BENCH = Path(os.environ.get("PHA_TEST_SIZES", r"E:\pha_tests\sizes_bench\lib"))
WORK = Path(os.environ.get("PHA_TEST_WORK", r"E:\pha_tests")) / "wp4"
MARKER = WORK / "quit_marker.txt"
ROUNDS = 3


def parent():
    import subprocess

    sys.path.insert(0, str(HERE.parent))
    import run  # tests/run.py: the build list

    WORK.mkdir(parents=True, exist_ok=True)
    failed = 0
    for exe in run.builds():
        for n in range(ROUNDS):
            MARKER.unlink(missing_ok=True)
            # Blender's output goes to a file (a pipe nobody reads fills up and freezes Blender) and a hard limit kills the whole tree
            logfile = WORK / f"quit_{exe.parent.name}_{n + 1}.out.txt"
            with open(logfile, "w", encoding="utf-8", errors="replace") as log:
                proc = subprocess.Popen(
                    run.gui_args(exe) + ["--python", str(HERE)],
                    stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                )
                t_quit = None
                deadline = time.monotonic() + 120
                while proc.poll() is None and time.monotonic() < deadline:
                    if t_quit is None and MARKER.exists():
                        t_quit = time.monotonic()
                    if t_quit is not None and time.monotonic() - t_quit > 30:
                        break
                    time.sleep(0.05)
                alive = proc.poll() is None
                if alive:
                    subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
                proc.wait()
            out = logfile.read_text(encoding="utf-8", errors="replace")
            dt = None if t_quit is None else time.monotonic() - t_quit
            running = MARKER.exists() and MARKER.read_text().split()[-1] not in ("0", "0.0", "exception")  # prepare was live
            ok = running and t_quit is not None and not alive and proc.returncode == 0 and dt < 8
            failed += 0 if ok else 1
            print(f"{'PASS' if ok else 'FAIL'} {exe.parent.name} round {n + 1}: quit mid-prepare, exit code {proc.returncode}, "
                  + (f"exited {dt:.1f}s after quit" if dt is not None else "never reached the quit"))
            if not ok:
                print("\n".join(out.splitlines()[-15:]))
    print(f"SUMMARY {ROUNDS * len(run.builds()) - failed} passed, {failed} failed")
    sys.exit(1 if failed else 0)


def child():
    import json
    import threading
    import traceback
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    import bpy

    sys.path.insert(0, str(HERE.parent))
    import fixtures

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def do_GET(self):
            if self.path.startswith("/assets"):
                body = (BENCH / "asset_list_cache.json").read_bytes()
            else:
                time.sleep(5)
                body = b"{}"
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    class Quiet(ThreadingHTTPServer):
        daemon_threads = True

        def handle_error(self, *a):
            pass

    def scenario():
        fixtures.setup_library()
        fixtures.load_addon()
        op_mod = fixtures.addon_module("operators.bulk_download_prepare")
        bp = fixtures.addon_module("utils.bulk_prepare")
        lib_dir = WORK / "quit_lib"
        lib_dir.mkdir(parents=True, exist_ok=True)
        next(l for l in bpy.context.preferences.filepaths.asset_libraries if l.name.lower() == "poly haven").path = str(lib_dir)
        httpd = Quiet(("127.0.0.1", 0), Handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        bp.API_BASE = f"http://127.0.0.1:{httpd.server_address[1]}"
        yield 1.0
        win = bpy.context.window_manager.windows[0]
        area = next(a for a in win.screen.areas if a.type == "VIEW_3D")
        region = next(r for r in area.regions if r.type == "WINDOW")
        with bpy.context.temp_override(window=win, screen=win.screen, area=area, region=region):
            print("START", bpy.ops.pha.bulk_download_prepare("EXEC_DEFAULT"), flush=True)
        yield 3.0  # asset list done, 16 workers inside their 5 s sleeps, ~2,380 items still queued
        print("QUITTING", bpy.context.window_manager.pha_props.progress_total, flush=True)
        MARKER.write_text(f"quit {bpy.context.window_manager.pha_props.progress_total}")
        bpy.ops.wm.quit_blender()

    gen = scenario()

    def driver():
        try:
            return next(gen)
        except StopIteration:
            return None
        except Exception:
            print("EXCEPTION " + traceback.format_exc(), flush=True)
            MARKER.write_text("exception")
            bpy.ops.wm.quit_blender()
            return None

    bpy.app.timers.register(driver, first_interval=2.0)


if IN_BLENDER:
    child()
elif __name__ == "__main__":
    parent()
