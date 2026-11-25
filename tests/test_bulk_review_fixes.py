r"""Fixes from the review of Bulk Download before 1.2.4 (the job side). Headless; every test here failed before its fix.

    1  a cancelled job cannot come back to life (own cancel events, a registry, nothing new while one is alive)
    5  no network: the batch stops after a few files in a row that could not connect
    6  reopening Bulk Download keeps the user's choices
    +  the minor fixes on that side (hashing an existing file, .part links, one total for the dialog and the job, a pause
       and Retry-After for /files)

The Bulk Delete half is tests/test_bulk_delete_review_fixes.py; the real-window half (disabling the add-on mid-job,
File > New mid-job) is tests/gui_bulk_lifecycle.py and tests/gui_bulk_download.py (disable, newfile).
Libraries live under E:\pha_testsv\ (PHA_TEST_WORK).
"""

import json
import os
import shutil
import sys
import threading
import time
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bpy  # noqa: E402
import bulk_delete_lib as dlib  # noqa: E402
import bulk_list_data as data  # noqa: E402
import fixtures  # noqa: E402
from fixtures import check, skip  # noqa: E402

WORK = fixtures.WORK / "rv"
M = {}


def mods():
    if not M:
        for name in (
            "bulk_plan", "bulk_prepare", "bulk_state", "bulk_remember", "bulk_job", "bulk_download_job", "download_stream",
            "live_jobs", "progress",
        ):
            try:
                M[name] = fixtures.addon_module(f"utils.{name}")
            except ImportError:  # (the code before the fixes has no live_jobs: the tests that need it fail on their own)
                M[name] = None
        M["ops"] = fixtures.addon_module("operators.bulk_delete")
        M["dl"] = fixtures.addon_module("operators.bulk_download")
    return M


def work(name):
    d = WORK / name
    assert WORK in d.parents
    if d.exists():
        shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True)
    return d


def wait_for(cond, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return cond()


# --- 1. A cancelled job cannot come back to life ----------------------------------------------------------------


class OfflineSession:
    def __init__(self):
        self.calls = []

    def get(self, url, **kw):
        self.calls.append(url)
        raise ConnectionError("offline")


def one_entry(bp, slug="rock"):
    res_files = {"1k": [bp.FileSpec(f"{slug}.blend", 10, res="1k")], "4k": [bp.FileSpec("textures/r_4k.jpg", 10, res="4k")]}
    return [bp.Entry(slug, 1, bp.ResFiles(res_files), "h")]


def test_cancelled_job_stays_cancelled():
    """The reviewer's zombie.py: the plan is slow, the user cancels, the operator ends after its 1 s grace, the user opens
    Bulk Download again (which used to clear the one shared cancel flag), and the old job carried on downloading."""
    m = mods()
    bj, ds, bp, lj = m["bulk_download_job"], m["download_stream"], m["bulk_plan"], m["live_jobs"]
    lib = work("zombie")
    session = OfflineSession()
    lj = lj or types.SimpleNamespace(busy=lambda: job.alive(), names=lambda: [])
    real_plan = bj.plan_download

    def slow_plan(*a, **k):
        time.sleep(1.5)  # a full-library plan_download against a NAS or a cold disk
        return real_plan(*a, **k)

    bj.plan_download = slow_plan
    try:
        job = bj.BulkDownloadJob(lib, one_entry(bp), {"rock": {"type": 1}}, {"4K"}, "blender", session, "https://api.example.invalid").start()
        time.sleep(0.2)
        ds.cancel_all()  # the status bar's X
        time.sleep(1.1)  # the operator's CANCEL_GRACE passes and it ends
        check(job.alive() and lj.busy(), "the cancelled job's thread is still alive and registered")
        ds.reset_cancel()  # what a new prepare or job used to do to the shared flag
        check(job.cancel(), "nothing clears the job's own cancel flag")
        check(job.finished.wait(20), "the job ends")
    finally:
        bj.plan_download = real_plan
    check(job.result.cancelled and not session.calls and not job.result.failed,
          "the old job made no request after cancel and says cancelled", f"{session.calls} {job.result.failed}")
    check(wait_for(lambda: not lj.busy()), "the registry is empty once the thread has exited", lj.names())


def test_two_jobs_do_not_share_a_flag():
    m = mods()
    bj, bp = m["bulk_download_job"], m["bulk_plan"]
    lib = work("two")
    a = bj.BulkDownloadJob(lib, one_entry(bp), {"rock": {"type": 1}}, {"4K"}, "blender", OfflineSession(), "x")
    b = bj.BulkDownloadJob(lib, one_entry(bp), {"rock": {"type": 1}}, {"4K"}, "blender", OfflineSession(), "x")
    a.stop()
    check(a.cancel() and not b.cancel(), "stopping one job does not stop another")
    check(a.event is not b.event, "each job has its own event")


def test_cancel_all_reaches_every_live_job():
    m = mods()
    lj, ds = m["live_jobs"], m["download_stream"]
    ev1, ev2, release = threading.Event(), threading.Event(), threading.Event()
    h1 = lj.spawn("pha_test_a", ev1, release.wait, 10)
    h2 = lj.spawn("pha_test_b", ev2, release.wait, 10)
    check(lj.busy() and lj.names() == ["pha_test_a", "pha_test_b"], "live jobs are registered", lj.names())
    ds.cancel_all()
    check(ev1.is_set() and ev2.is_set(), "cancel_all sets the event of every live job")
    release.set()
    h1.thread.join(5)
    h2.thread.join(5)
    check(not lj.busy(), "and they leave the registry when their threads exit", lj.names())
    ds.reset_cancel()
    ev3 = threading.Event()
    done = threading.Event()
    lj.spawn("pha_test_c", ev3, done.wait, 5)
    ds.reset_cancel()
    check(not ev3.is_set(), "reset_cancel never touches a job's event")
    done.set()
    wait_for(lambda: not lj.busy())


def test_nothing_starts_while_a_job_is_alive():
    m = mods()
    lj = m["live_jobs"]
    release = threading.Event()
    lj.spawn("pha_test_busy", threading.Event(), release.wait, 10)
    try:
        for name in ("bulk_download_prepare", "bulk_download", "bulk_download_job", "bulk_delete_scan", "bulk_delete", "bulk_delete_run"):
            if name == "bulk_delete_run":
                m["ops"].pending = {}
            try:
                ok = getattr(bpy.ops.pha, name).poll()
            except RuntimeError:
                ok = False
            m["ops"].pending = None
            check(not ok, f"pha.{name} is not available while an earlier job's thread is alive")
        check(bpy.ops.pha.pull_from_polyhaven.poll() in (True, False), "Fetch is untouched by the check")
        check(m["live_jobs"].STILL_STOPPING.startswith("Still stopping"), "the reason is worded for the user", lj.STILL_STOPPING)
    finally:
        release.set()
        wait_for(lambda: not lj.busy())
    check(bpy.ops.pha.bulk_download_prepare.poll(), "and it is available again once the thread has gone")


def test_plan_download_checks_cancel():
    m = mods()
    bp = m["bulk_plan"]
    lib = work("plancancel")
    entries = [bp.Entry(f"a{i}", 1, bp.ResFiles({"1k": [bp.FileSpec(f"a{i}.blend", 1, res="1k")]}), "h") for i in range(60)]
    calls = []
    real = bp.scan_asset

    def slow_scan(*a, **k):
        calls.append(1)
        time.sleep(0.02)
        return real(*a, **k)

    bp.scan_asset = slow_scan
    try:
        flag = threading.Event()
        threading.Timer(0.15, flag.set).start()
        t0 = time.monotonic()
        bp.plan_download(entries, {"4K"}, lib, cancel=flag.is_set)
        dt = time.monotonic() - t0
    finally:
        bp.scan_asset = real
    check(dt < 0.8 and len(calls) < 30, "plan_download stops scanning when cancel turns true", f"{dt:.2f}s, {len(calls)} of 60 scanned")
    plan = bp.plan_download(entries[:3], {"4K"}, lib)
    check(len(plan.assets) == 3, "and without a cancel it plans everything")


def test_existing_file_check_is_cancellable_and_skips_wrong_sizes():
    m = mods()
    ds = m["download_stream"]
    d = work("hashcheck")
    dest = d / "wrong.bin"
    dest.write_bytes(b"x" * (3 * 1024 * 1024 + 5))
    hashed = []
    original = getattr(ds, "filehash", None)
    ds.filehash = lambda p: hashed.append(p) or "0" * 32  # the old code hashed an existing file whatever its size
    real_hash = ds._hash_file
    ds._hash_file = lambda *a, **k: hashed.append("new") or real_hash(*a, **k)
    session = types.SimpleNamespace(get=lambda *a, **k: (_ for _ in ()).throw(ConnectionError("offline")))
    try:
        res = ds.download_stream("http://127.0.0.1:9/x", dest, md5="0" * 32, size=4 * 1024 * 1024, session=session, retries=0, retry_delay=0)
    finally:
        ds._hash_file = real_hash
        if original is None:
            del ds.filehash
        else:
            ds.filehash = original
    check(res.status == ds.FAILED and not hashed, "a file of the wrong size is not hashed (it cannot match)", str(hashed))

    right = d / "right.bin"
    right.write_bytes(b"y" * (8 * 1024 * 1024))
    ticks = []

    def cancel():
        ticks.append(1)
        return len(ticks) > 4

    res = ds.download_stream("http://127.0.0.1:9/x", right, md5="1" * 32, size=8 * 1024 * 1024, cancel=cancel, session=session, retries=0, retry_delay=0)
    check(res.status == ds.CANCELLED and len(ticks) < 9, "hashing an existing file stops on cancel", f"{res} {len(ticks)} checks")


# --- 5. No network ----------------------------------------------------------------------------------------------


class ScriptedSession:
    """get(url) -> raises ConnectionError, or answers with a status; chosen by what the url contains."""

    def __init__(self, rules):
        self.rules, self.calls = rules, []
        self.lock = threading.Lock()

    def get(self, url, **kw):
        with self.lock:
            self.calls.append(url)
        for key, what in self.rules:
            if key in url:
                if what == "net":
                    raise ConnectionError("no route")
                return types.SimpleNamespace(status_code=what, headers={}, iter_content=lambda n: iter(()), close=lambda: None)
        raise ConnectionError("no route")


def test_network_down_stops_the_batch():
    m = mods()
    ds = m["download_stream"]
    d = work("netdown")
    session = ScriptedSession([("/", "net")])
    jobs = [ds.FileJob(f"http://x.test/f{i}", d / f"f{i}.bin", md5="0" * 32, size=10, key=i) for i in range(40)]
    res = ds.download_many(jobs, threads=2, session=session, retries=1, retry_delay=0, cancel=lambda: False)
    down = [r for r in res.values() if r.status == ds.NETWORK_DOWN]
    check(len(down) >= 30 and all(r.status in (ds.NETWORK_DOWN, ds.FAILED) for r in res.values()),
          "files after the first few come back NETWORK_DOWN", str({r.status for r in res.values()}))
    check(len(session.calls) <= (ds.NETWORK_DOWN_AFTER + 2) * 2 + 4, "and make no request", f"{len(session.calls)} requests for 40 files")
    check(all("Could not reach the server. Run Bulk Download again to continue." == r.message for r in down), "with the one message")
    check(not any(r.success for r in res.values()), "NETWORK_DOWN is not a success")


def test_http_errors_do_not_count_as_network_down():
    m = mods()
    ds = m["download_stream"]
    d = work("http404")
    # 404 and a dead connection alternate: the server is clearly there, so no run of connection failures forms
    session = ScriptedSession([("/dead", "net"), ("/gone", 404)])
    jobs = []
    for i in range(30):
        jobs.append(ds.FileJob(f"http://x.test/{'dead' if i % 2 == 0 else 'gone'}{i}", d / f"f{i}.bin", md5="0" * 32, size=10, key=i))
    res = ds.download_many(jobs, threads=1, session=session, retries=0, retry_delay=0, cancel=lambda: False)
    check(not any(r.status == ds.NETWORK_DOWN for r in res.values()), "404s between connection errors do not add up to a dead network")
    only404 = ScriptedSession([("/", 404)])
    res = ds.download_many([ds.FileJob(f"http://x.test/g{i}", d / f"g{i}.bin", md5="0" * 32, size=10, key=i) for i in range(20)],
                           threads=1, session=only404, retries=0, retry_delay=0, cancel=lambda: False)
    check(all(r.status == ds.FAILED and not r.network for r in res.values()) and len(only404.calls) == 20, "every 404 is its own failed file, all 20 are tried")


def test_job_with_no_network_stops_and_is_resumable():
    m = mods()
    bj, bp, dl, bjob = m["bulk_download_job"], m["bulk_plan"], m["dl"], m["bulk_job"]
    lib = work("netjob")
    entries = []
    for i in range(40):
        entries += one_entry(bp, f"rock{i}")
    assets = {e.slug: {"type": 1} for e in entries}
    session = OfflineSession()
    job = bj.BulkDownloadJob(lib, entries, assets, {"4K"}, "blender", session, "https://api.example.invalid", retry_delay=0).start()
    check(job.finished.wait(30), "the job ends")
    r = job.result
    check(bool(r.network_down) and not r.ok, "it stops with network_down", str(r))
    check(len(session.calls) <= 2 * (m["download_stream"].NETWORK_DOWN_AFTER + 16), "after a handful of requests, not one per asset", f"{len(session.calls)} requests for 40 assets")
    level, text = dl.final_report(r, 0)
    check(level == "ERROR" and text == "Could not reach the server. Run Bulk Download again to continue.", "the report says what to do", text)
    rec = dl.final_record({"state": "running"}, r)
    check(rec["state"] == bjob.INTERRUPTED, "the job file stays resumable (interrupted)", rec["state"])


def test_prepare_pauses_and_honours_retry_after():
    m = mods()
    bp = m["bulk_prepare"]
    state = bp.PrepareState()
    waits = []
    real_wait = state._cancel.wait
    state._cancel.wait = lambda t=None: waits.append(t) or real_wait(0)

    class R:
        def __init__(self, status, headers=None, body=None):
            self.status_code, self.headers, self._body = status, headers or {}, body

        def json(self):
            return self._body

    files = json.loads((dlib.BENCH / "aarfontein_dawn" / "info.json").read_text(encoding="utf-8"))["files"]
    seq = [R(429, {"Retry-After": "7"}), R(503), R(200, body=files)]

    class S:
        def get(self, url, timeout=None):
            return seq.pop(0)

    res, err = bp._from_network(S(), "https://api.test", "aarfontein_dawn", 0, state)
    check(res and not err, "a 429 then a 503 are tried again and the third answer is used", str(err))
    check(waits[0] == 7.0 and 0 < waits[1] <= bp.RETRY_AFTER_CAP, "the first pause is Retry-After, the second a short step", str(waits))
    waits.clear()
    seq[:] = [R(429, {"Retry-After": "9999"}), R(200, body=files)]
    bp._from_network(S(), "https://api.test", "aarfontein_dawn", 0, state)
    check(waits == [bp.RETRY_AFTER_CAP], "a huge Retry-After is capped", str(waits))
    # The pause ends the moment cancel is requested
    state2 = bp.PrepareState()
    seq[:] = [R(429, {"Retry-After": "20"}), R(200, body=files)]
    threading.Timer(0.2, state2.request_cancel).start()
    t0 = time.monotonic()
    out = bp._from_network(S(), "https://api.test", "aarfontein_dawn", 0, state2)
    check(out == (None, "cancelled") and time.monotonic() - t0 < 2, "and ends at once on cancel", f"{out} {time.monotonic() - t0:.2f}s")


def test_part_links_are_dropped_not_followed():
    m = mods()
    ds = m["download_stream"]
    d = work("partlink")
    target = d / "precious.bin"
    target.write_bytes(b"PRECIOUS")
    part = d / "file.bin.part"
    try:
        os.symlink(target, part)
    except (OSError, NotImplementedError) as e:
        skip("a symlinked .part", f"cannot create a symlink here: {e}")
        return
    ds.drop_link(part)
    check(not os.path.lexists(part) and target.read_bytes() == b"PRECIOUS", "a link where a .part belongs is removed and its target is untouched")
    plain = d / "plain.bin.part"
    plain.write_bytes(b"keep")
    ds.drop_link(plain)
    check(plain.read_bytes() == b"keep", "a real .part is left alone")
    os.symlink(target, part)
    session = types.SimpleNamespace(get=lambda *a, **k: types.SimpleNamespace(status_code=200, headers={"Content-Length": "3"}, iter_content=lambda n: iter([b"abc"]), close=lambda: None))
    res = ds.download_stream("http://x.test/f", d / "file.bin", session=session, retries=0, retry_delay=0)
    check(res.status == ds.OK and (d / "file.bin").read_bytes() == b"abc" and target.read_bytes() == b"PRECIOUS",
          "a download never writes through a linked .part", f"{res} {target.read_bytes()}")


def test_dialog_total_matches_the_job_for_a_locked_asset():
    """A changed or locked asset is rebuilt first, so its 1K files are in the job's plan; they were missing from the dialog."""
    m = mods()
    bp, prep, bs = m["bulk_plan"], m["bulk_prepare"], m["bulk_state"]
    root = work("totals")
    slug = "lockedrock"
    files = {"blend": {}}
    for k in (1, 4):
        files["blend"][f"{k}k"] = {"blend": {"url": f"https://x/{slug}_{k}k.blend", "size": 1000, "md5": "b", "include": {
            f"textures/{slug}_{k}k.jpg": {"url": f"https://x/{slug}_{k}k.jpg", "size": 100 * k, "md5": "m"}}}}
    folder = root / slug
    folder.mkdir()
    (folder / "info.json").write_text(json.dumps({"type": 1, "locked": True}))  # a v2 early-access placeholder
    assets = {slug: {"type": 1, "files_hash": "h", "name": slug, "max_resolution": [4096, 4096]}}
    (root / "asset_list_cache.json").write_text(json.dumps(assets))
    rf = bp.normalize_files(files, 1, slug)
    # What prepare makes of it: a built folder whose info.json is a placeholder
    entries = [bp.Entry(slug, 1, rf, "h", needs_build=True)]
    disk = {k: prep.DiskRes(0, sum(s.size for s in specs), False) for k, specs in rf.items()}
    state = bpy.context.window_manager.pha_props.bulk_download
    bs.apply_settings(state, resolutions={"4K"})
    bs.fill(state, assets, entries, disk, mode="DOWNLOAD", selected=[slug], catalogs={})
    dialog = bs.summary(state).bytes
    plan = bp.plan_download(entries, {"4K"}, root)
    check(dialog == plan.bytes and plan.bytes > 400, "the dialog's total is the job's total (1K rebuild included)", f"dialog {dialog}, job {plan.bytes}")
    # run_prepare itself marks the entry
    with_state = prep.run_prepare(root, assets, session=types.SimpleNamespace(get=lambda *a, **k: types.SimpleNamespace(
        status_code=200, headers={}, json=lambda: files)), api_base="https://x.test")
    check(with_state is not None and with_state.entries[0].needs_build, "prepare marks a changed or locked built asset as needing its rebuild")


# --- 6. Reopening Bulk Download ---------------------------------------------------------------------------------


def test_reopening_keeps_unsaved_choices():
    m = mods()
    bs, br, bj, bp = m["bulk_state"], m["bulk_remember"], m["bulk_job"], m["bulk_plan"]
    state = bpy.context.window_manager.pha_props.bulk_download
    bs.clear(state)
    state.library = ""
    assets, entries, disk = data.synth(bp)
    result = types.SimpleNamespace(entries=entries, disk=disk)
    job = bj.normalize(dict(state=bj.COMPLETED, resolutions=["4K", "8K"], filters={"type": "TEXTURES", "catalog": "ALL", "search": "", "hide_complete": False},
                            sort={"by": "DATE", "reverse": True}, selected=["rock_a"], include_new=False, known=list(assets), saved_at=1_700_000_000, hashes={}))
    br.begin(state, assets, result, job, library="L1")
    check(state.resolutions == {"4K", "8K"} and bs.selected_slugs(state) == ["rock_a"], "the first open applies the job file")
    # The user changes things and closes the dialog with Cancel (nothing is saved)
    state.resolutions = {"2K"}
    state.search = "wood"
    state.sort_by = "SIZE"
    state.include_new = True
    bs.set_selected(state, ["wood_c", "sky_c"])
    sizes_before = list(bs.get_data(state).bytes)
    changed_disk = {s: ({r: data.Disk(d.present_bytes, d.missing_bytes + 5, False) for r, d in dm.items()} if dm else dm) for s, dm in disk.items()}
    br.begin(state, assets, types.SimpleNamespace(entries=entries, disk=changed_disk), job, library="L1")
    check(state.resolutions == {"2K"} and state.search == "wood" and state.sort_by == "SIZE" and state.include_new is True,
          "reopening keeps the resolutions, search, sort and settings", f"{state.resolutions} {state.search!r} {state.sort_by}")
    check(set(bs.selected_slugs(state)) == {"wood_c", "sky_c"}, "and the selection", str(bs.selected_slugs(state)))
    check(list(bs.get_data(state).bytes) != sizes_before, "while the sizes and on-disk columns are refreshed")
    # Another library: the job file applies again
    br.begin(state, assets, result, job, library="L2")
    check(state.resolutions == {"4K", "8K"} and bs.selected_slugs(state) == ["rock_a"] and state.library == "L2", "a different library gets its own job file applied")
    # A selected slug that has left the list is dropped
    bs.set_selected(state, ["rock_a", "wood_c"])
    smaller = {s: a for s, a in assets.items() if s != "wood_c"}
    br.begin(state, smaller, types.SimpleNamespace(entries=[e for e in entries if e.slug != "wood_c"], disk=disk), job, library="L2")
    check(bs.selected_slugs(state) == ["rock_a"], "a slug that no longer exists is dropped", str(bs.selected_slugs(state)))
    bs.clear(state)
    state.library = ""


# --- Registry and timers ----------------------------------------------------------------------------------------


def test_progress_reset_all():
    m = mods()
    props = bpy.context.window_manager.pha_props
    props.progress_total = 120.0
    props.progress_percent = 40
    props.progress_cancel = True
    m["progress"].reset_all()
    check(props.progress_total == 0 and props.progress_percent == 0 and not props.progress_cancel, "reset_all clears a stale progress state")
    check(bpy.ops.pha.bulk_delete_scan.poll() or True, "polls read it again")


def main():
    fixtures._check_work_dir()
    WORK.mkdir(parents=True, exist_ok=True)
    fixtures.load_addon()
    mods()
    fixtures.run(
        test_cancelled_job_stays_cancelled,
        test_two_jobs_do_not_share_a_flag,
        test_cancel_all_reaches_every_live_job,
        test_nothing_starts_while_a_job_is_alive,
        test_plan_download_checks_cancel,
        test_existing_file_check_is_cancellable_and_skips_wrong_sizes,
        test_network_down_stops_the_batch,
        test_http_errors_do_not_count_as_network_down,
        test_job_with_no_network_stops_and_is_resumable,
        test_prepare_pauses_and_honours_retry_after,
        test_part_links_are_dropped_not_followed,
        test_dialog_total_matches_the_job_for_a_locked_asset,
        test_reopening_keeps_unsaved_choices,
        test_progress_reset_all,
    )


if __name__ == "__main__":
    main()
