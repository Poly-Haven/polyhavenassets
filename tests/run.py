"""Run the add-on's tests in real Blender builds: python tests/run.py [test_name ...]

With --gui it instead runs every tests/gui_*.py in a real window per build (clicks are simulated with
--enable-event-simulate, laid out for a 1500x900 window; do not touch the mouse meanwhile). Everything not on 127.0.0.1 is refused (PHA_TEST_LIVE=1 allows the network). Each Blender logs to a
file under <PHA_TEST_WORK>/run_logs and is killed, with everything it started, after a hard timeout. Screenshots
go to <PHA_TEST_WORK>/shots unless PHA_GUI_SHOTS / PHA_SHOTS_DIR say otherwise.

Each tests/test_*.py runs in its own `blender -b --factory-startup --python <test>` per Blender build.
Builds come from env BLENDER_EXE (paths separated by os.pathsep); by default the oldest build the add-on
supports (bl_info "blender"), 5.2 RC and the newest installed, found under C:\Programs\BlenderVersions.
The headless tests run in parallel, --jobs N of them at once (default: half the logical cores, at most 6; --jobs 1 is
one at a time in PHA_TEST_WORK itself). Each parallel worker has its own PHA_TEST_WORK, <PHA_TEST_WORK>/slots/<n>, and
the local test servers take free ports. The real-window --gui tests always run one at a time.
Fixture assets are copied from PHA_TEST_LIBRARY to PHA_TEST_WORK (see tests/fixtures.py); the real library is
never touched. Exit code is non-zero if any test failed.
"""

import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

TESTS = Path(__file__).resolve().parent
REPO = TESTS.parent
VERSIONS = Path(r"C:\Programs\BlenderVersions")
DEFAULT_BUILDS = [
    VERSIONS / "blender-4.5.8-LTS" / "blender.exe",
    VERSIONS / "blender-5.2.0-RC" / "blender.exe",
    VERSIONS / "blender-5.3.0-alpha" / "blender.exe",
]


def builds():
    env = os.environ.get("BLENDER_EXE")
    return [Path(p) for p in env.split(os.pathsep) if p] if env else DEFAULT_BUILDS


def run_blender(args, timeout, log_path, env=None):
    """Runs one Blender with its output going to a file (a pipe nobody reads fills up and freezes Blender) and a hard
    timeout that kills the whole process tree, including any background Blender it started. Returns (returncode, timed_out,
    text); the return code is None when it was killed."""
    log_path = Path(log_path)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    timed_out = False
    with open(log_path, "w", encoding="utf-8", errors="replace") as out:
        proc = subprocess.Popen(args, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=env)
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
            proc.wait()
    return (None if timed_out else proc.returncode), timed_out, log_path.read_text(encoding="utf-8", errors="replace")


TEST_TIMEOUT = 900  # seconds for one test file in one build
LOGS = Path(os.environ.get("PHA_TEST_WORK", r"E:\pha_tests")) / "run_logs"


def gui_args(exe, geometry=("100", "100", "1500", "900")):
    """The command line of a real-window Blender with the add-on installed the way a user has it: a legacy add-on in the
    user scripts folder (a junction to this repo, so the folder name is the package name). The test scripts enable it with
    addon_utils.enable(default_set=True), which is what the checkbox in Preferences does (the --addons switch does not
    put it in the preferences). Sets BLENDER_USER_SCRIPTS for this process and everything it starts."""
    package = REPO.name
    scripts = LOGS.parent / "installed_scripts"
    link = scripts / "addons" / package
    if not link.exists():
        link.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(REPO)], capture_output=True, check=True)
    os.environ["BLENDER_USER_SCRIPTS"] = str(scripts)
    return [str(exe), "--factory-startup", "--enable-event-simulate", "--window-geometry", *geometry]


GUI_GEOMETRY = {"gui_bulk_delete": ("100", "40", "900", "1100")}  # the others use 100 100 1500 900
GUI_OWN_PARENT = {"gui_bulk_download": ("scenario", "quit", "disable", "newfile"), "gui_bulk_prepare_quit": (None,)}  # start their own Blenders
GUI_TIMEOUT = 1200
SERIAL_TAIL = {"test_perf"}  # asserts timing ratios, so it runs alone after the parallel phase
GUI_MEASUREMENTS = {"gui_bulk_list"}


def run_gui_own_parent(test, mode):
    """Scripts that start and watch their own Blenders run under plain Python, with a hard timeout around the whole thing."""
    out = LOGS / f"{test.stem}_{mode or 'all'}.txt"
    args = [sys.executable, str(test)] + ([mode] if mode else [])
    returncode, timed_out, stdout = run_blender(args, GUI_TIMEOUT * 2, out, env=dict(os.environ))
    if timed_out:  # the script's own Blenders are children of it, so the tree kill took them too
        stdout += "\nFAIL hard timeout, killed"
    lines = stdout.splitlines()
    rows = [l for l in lines if l.startswith(("PASS", "FAIL", "EXCEPTION", "SKIP", "SUMMARY", "RESULT"))]
    ok = returncode == 0 and not timed_out and not any(l.startswith(("FAIL", "EXCEPTION")) for l in rows)
    return ok, rows


def keep_offline():
    """Tests stay offline: anything that is not the local stand-in server (the add-on's update check, news, the API) goes to a
    proxy that refuses at once. PHA_TEST_LIVE=1 (the opt-in live tests) leaves the network alone."""
    if os.environ.get("PHA_TEST_LIVE") not in (None, "", "0"):
        return
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        os.environ[name] = "http://127.0.0.1:9"
    os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1,localhost"


def run_one(exe, test, gui, env=None):
    """One test file in one build: (ok, printed lines, seconds)."""
    started = time.monotonic()
    if gui:
        args = gui_args(exe, GUI_GEOMETRY.get(test.stem, ("100", "100", "1500", "900")))
    else:
        args = [str(exe), "-b", "--factory-startup"]
    limit = GUI_TIMEOUT if gui else TEST_TIMEOUT
    returncode, timed_out, stdout = run_blender(
        args + ["--python", str(test)], limit, LOGS / f"{exe.parent.name}_{test.stem}.txt", env=env
    )
    version = re.search(r"Blender (\d\S*)", stdout)
    lines = stdout.splitlines()
    summary = next((line for line in reversed(lines) if line.startswith("SUMMARY")), "SUMMARY no result")
    problems = [line for line in lines if line.startswith(("FAIL", "EXCEPTION"))]
    skipped = [line for line in lines if line.startswith("SKIP")]
    if gui and test.stem in GUI_MEASUREMENTS:  # a timing and look run with no checks of its own: it has to run to the end
        summary = "SUMMARY measurements only, no checks" if not any(l.startswith("EXCEPTION") for l in lines) else summary
        ok = returncode == 0 and not timed_out and summary.startswith("SUMMARY measurements")
    else:
        ok = returncode == 0 and not timed_out and summary.endswith(" 0 failed")
    seconds = time.monotonic() - started
    out = [f"{'ok  ' if ok else 'FAIL'} {exe.parent.name} {version.group(1) if version else '?'} {test.name}: {summary} ({seconds:.0f} s)"]
    out += ["     " + line for line in problems + skipped]
    if timed_out:
        out.append(f"     hard timeout of {limit} s, Blender killed")
    if not ok and not problems:
        out.append(stdout[-3000:])
    return ok, out, seconds


def default_jobs():
    return max(1, min(6, (os.cpu_count() or 2) // 2))


def run_parallel(tasks, jobs):
    """Runs (exe, test) pairs on `jobs` workers. Each running Blender gets a slot, and each slot its own PHA_TEST_WORK folder
    (library, renders and scratch), so concurrent tests never share files; the local test servers take free ports. Output is
    printed as each file finishes. Returns the number of failures."""
    slots = queue.Queue()
    for n in range(jobs):
        slots.put(n)
    lock = threading.Lock()
    failed = 0

    def work(task):
        nonlocal failed
        exe, test = task
        slot = slots.get()
        try:
            env = dict(os.environ, PHA_TEST_WORK=str(LOGS.parent / "slots" / str(slot)))
            ok, out, seconds = run_one(exe, test, False, env)
        finally:
            slots.put(slot)
        with lock:
            failed += 0 if ok else 1
            print("\n".join(out), flush=True)
            DURATIONS[test.name] = seconds

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        list(pool.map(work, tasks))
    return failed


DURATIONS = {}
DURATIONS_FILE = LOGS.parent / "durations.json"


def load_durations():
    try:
        DURATIONS.update(json.loads(DURATIONS_FILE.read_text()))
    except (OSError, ValueError):
        pass


def main(names):
    keep_offline()
    gui = "--gui" in names
    jobs = default_jobs()
    if "--jobs" in names:  # --jobs N; 1 is the old one-at-a-time run
        at = names.index("--jobs")
        jobs = max(1, int(names[at + 1]))
        names = names[:at] + names[at + 2:]
    names = [n for n in names if n != "--gui"]
    if gui:
        os.environ.setdefault("PHA_GUI_SHOTS", str(LOGS.parent / "shots"))
        os.environ.setdefault("PHA_SHOTS_DIR", str(LOGS.parent / "shots"))
    tests = sorted(TESTS.glob("gui_*.py")) if gui else sorted(TESTS.glob("test_*.py"))
    if names:
        tests = [t for t in tests if t.stem in names or t.name in names]
    started = time.monotonic()
    failed = 0
    for test in [t for t in tests if gui and t.stem in GUI_OWN_PARENT]:  # these loop over the builds themselves
        for mode in GUI_OWN_PARENT[test.stem]:
            t0 = time.monotonic()
            ok, rows = run_gui_own_parent(test, mode)
            failed += 0 if ok else 1
            print(f"{'ok  ' if ok else 'FAIL'} {test.name} {mode or ''} ({time.monotonic() - t0:.0f} s)")
            for line in rows:
                print("     " + line)
    tests = [t for t in tests if not (gui and t.stem in GUI_OWN_PARENT)]
    if gui or jobs == 1:  # real windows take the screen and the mouse: one at a time
        for exe in builds():
            for test in tests:
                ok, out, _ = run_one(exe, test, gui)
                failed += 0 if ok else 1
                print("\n".join(out), flush=True)
    else:
        load_durations()
        tasks = [(exe, t) for exe in builds() for t in tests]
        tasks.sort(key=lambda task: -DURATIONS.get(task[1].name, 1e9))  # the longest first, unknown ones before those
        serial = [t for t in tasks if t[1].stem in SERIAL_TAIL]
        failed += run_parallel([t for t in tasks if t not in serial], jobs)
        for exe, test in serial:  # timing benchmarks run alone, on the machine's own folders
            ok, out, seconds = run_one(exe, test, False)
            failed += 0 if ok else 1
            print("\n".join(out), flush=True)
            DURATIONS[test.name] = seconds
        try:
            DURATIONS_FILE.write_text(json.dumps(DURATIONS))
        except OSError:
            pass
    workers = 1 if gui else jobs
    print(f"{'FAILED' if failed else 'all ok'}: {failed} failed, {time.monotonic() - started:.0f} s wall ({workers} jobs)")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main(sys.argv[1:])
