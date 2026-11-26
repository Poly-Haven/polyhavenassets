r"""The Bulk Download job and dialog logic (WP6), headless, against the local stand-in for the API and file hosts
(tests/bulk_remote.py, built from real assets of the read-only source library). Libraries live under E:\pha_tests\wp6\.

The operators' modal wrappers need a window; they are exercised by tests/gui_bulk_download.py. Here: prepare -> dialog state
-> confirm (execute) -> the job on its worker thread -> files on disk and the job file, in both library layouts.
"""

import errno
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bpy  # noqa: E402
import bulk_remote as br  # noqa: E402
import fixtures  # noqa: E402
import requests  # noqa: E402
from fixtures import check  # noqa: E402

WORK = fixtures.WORK / "wp6"
M = {}
REMOTE = []
TYPE_DIR = br.TYPE_DIR


def setup():
    fixtures.setup_library(fixtures.HDRI)
    fixtures.load_addon()
    for name in ("bulk_job", "bulk_remember", "bulk_state", "bulk_plan", "bulk_prepare", "bulk_download_job",
                 "download_stream", "http_pool", "asset_paths"):
        M[name] = fixtures.addon_module(f"utils.{name}")
    M["op"] = fixtures.addon_module("operators.bulk_download")
    M["eph"] = fixtures.addon_module("ephemeral")
    M["pull"] = fixtures.addon_module("operators.pull_from_polyhaven")
    M["op"].register()
    WORK.mkdir(parents=True, exist_ok=True)
    REMOTE.append(br.Remote())
    M["bulk_prepare"].API_BASE = REMOTE[0].url


def remote():
    return REMOTE[0]


def state():
    return bpy.context.window_manager.pha_props.bulk_download


def asset_folder(lib, slug, layout):
    t = remote().assets[slug]["type"]
    return lib / slug if layout == "flat" else lib / TYPE_DIR[t] / slug


def make_lib(name, layout, built=()):
    """A throwaway library with these assets fetched (copies of the real ones); the Poly Haven library points at it."""
    lib = WORK / name
    if lib.exists():
        shutil.rmtree(lib, ignore_errors=True)
    lib.mkdir(parents=True)
    for slug in built:
        folder = asset_folder(lib, slug, layout)
        shutil.copytree(remote().source_dir(slug), folder)
        # As Fetch would have left it against this server: the stand-in's file list, not the real service's urls
        info = json.loads((folder / "info.json").read_text())
        info.update(remote().assets[slug])
        info["files"] = remote().files[slug]
        (folder / "info.json").write_text(json.dumps(info, indent=4))
    pref = next(l for l in bpy.context.preferences.filepaths.asset_libraries if l.name.lower() == "poly haven")
    pref.path = str(lib)
    return lib


def prepare(lib, slugs=None):
    """What the prepare operator does, minus the modal: the list, then the sizes and the disk check."""
    assets = {s: dict(a) for s, a in remote().assets.items() if slugs is None or s in slugs}
    result = M["bulk_prepare"].run_prepare(lib, assets, session=M["http_pool"].get_session(), api_base=remote().url)
    result.assets = assets
    return assets, result


def open_state(lib, slugs=None, job=None):
    assets, result = prepare(lib, slugs)
    M["bulk_remember"].begin(state(), assets, result, job)
    return assets, result


def run_job(lib, selected, resolutions, **settings):
    """Select, confirm and run the job to the end, as the dialog and the job operator do. Returns the job."""
    st = state()
    M["bulk_state"].apply_settings(st, resolutions=resolutions, **settings)
    M["bulk_state"].set_selected(st, selected)
    job, record = M["op"].new_job(st, lib)
    job.record = record
    job.start()
    check(job.finished.wait(120), "the job finishes", job.progress())
    M["bulk_job"].save(lib, M["op"].final_record(record, job.result))
    return job


def expected(slug, res):
    """[(rel, size, md5)] the files of one resolution should have, from the stand-in's file list."""
    files = remote().files[slug]
    if "hdri" in files:
        h = files["hdri"][res]["hdr"]
        return [(Path(h["url"]).name, h["size"], h["md5"])]
    return [(rel, f["size"], f["md5"]) for rel, f in files["blend"][res]["blend"]["include"].items()]


def md5_of(path):
    import hashlib

    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def has_res(lib, slug, res, layout):
    folder = asset_folder(lib, slug, layout)
    for rel, size, md5 in expected(slug, res):
        p = folder / rel
        if not p.exists() or p.stat().st_size != size or md5_of(p) != md5:
            return False
        if Path(str(p) + ".part").exists():
            return False
    return True


def disk_files(lib):
    return {str(p.relative_to(lib)): p.stat().st_size for p in lib.rglob("*") if p.is_file() and not p.name.startswith(".pha_")}


def marked_assets(blend, kind):
    with bpy.data.libraries.load(str(blend), assets_only=True) as (data_from, _):
        return list(getattr(data_from, kind))


# --- Tests ----------------------------------------------------------------------------------------------------

BUILT = ["white_marble", "fine_grained_wood", "beige_wall_002", "kloofendal_misty_morning_puresky",
         "kloppenheim_01_puresky", "ceramic_vase_01", "WetFloorSign_01"]
UNFETCHED = ["blue_metal_plate", "snow_field_2_puresky"]


def end_to_end(layout):
    lib = make_lib(f"e2e_{layout}", layout, BUILT)
    assets, result = open_state(lib)
    st = state()
    check(len(st.items) == len(br.ALL), "dialog state holds every asset", len(st.items))
    check(not result.unknown, "no unknown sizes", result.unknown)
    selected = BUILT + UNFETCHED
    M["bulk_state"].apply_settings(st, resolutions={"2K"})
    M["bulk_state"].set_selected(st, selected)
    s = M["bulk_state"].summary(st)
    check(s.selected == len(selected) and s.bytes > 0, "summary counts the selection", (s.selected, s.bytes))
    job = run_job(lib, selected, {"2K"})
    r = job.result
    check(r.ok, f"{layout}: no failures", (r.failed, r.error, r.disk_full))
    check(r.assets_done == len(selected), f"{layout}: every asset counted", r.assets_done)
    for slug in selected:
        check(has_res(lib, slug, "2k", layout), f"{layout}: {slug} has its 2K files with the right md5")
    # Unfetched assets were built where this layout puts them
    for slug in UNFETCHED:
        folder = asset_folder(lib, slug, layout)
        check((folder / "info.json").exists() and (folder / "thumbnail.webp").exists(), f"{layout}: {slug} built where the layout says")
        info = json.loads((folder / "info.json").read_text())
        check(info["files_hash"] == assets[slug]["files_hash"] and "files" in info and info["name"] == assets[slug]["name"], f"{layout}: {slug} info.json")
        check(has_res(lib, slug, "1k", layout) or (folder / f"{slug}.blend").exists(), f"{layout}: {slug} has its 1K files")
    kind = "worlds"
    check("snow_field_2_puresky" in marked_assets(asset_folder(lib, "snow_field_2_puresky", layout) / "snow_field_2_puresky.blend", kind), f"{layout}: HDRI blend built and marked as an asset")
    check("blue_metal_plate" in marked_assets(asset_folder(lib, "blue_metal_plate", layout) / "blue_metal_plate.blend", "materials"), f"{layout}: texture blend marked as an asset")
    # The job file
    jf = M["bulk_job"].load(lib)
    check(jf is not None and jf["state"] == "completed" and sorted(jf["selected"]) == sorted(selected), f"{layout}: job file completed", jf and jf["state"])
    check(jf["resolutions"] == ["2K"] and jf["known"] == list(br.ALL), f"{layout}: job file settings")
    check(not list(lib.rglob("*.part")) and not list(lib.rglob("*.tmp")), f"{layout}: no part or tmp files left")
    # A second run downloads nothing
    before = remote().count("/dl/")
    files_before = disk_files(lib)
    assets, result = open_state(lib)
    M["bulk_state"].apply_settings(state(), resolutions={"2K"})
    M["bulk_state"].set_selected(state(), selected)
    s = M["bulk_state"].summary(state())
    d = M["bulk_state"].get_data(state())
    check(s.bytes == 0, f"{layout}: nothing left to download", [(d.slugs[i], d.bytes[i]) for i in range(d.n) if d.bytes[i] and d.slugs[i] in selected])
    job = run_job(lib, selected, {"2K"})
    check(remote().count("/dl/") == before and job.result.bytes == 0 and job.result.ok, f"{layout}: a second run fetches nothing", (remote().count("/dl/") - before, job.result.bytes))
    check(disk_files(lib) == files_before, f"{layout}: and changes no file")
    return lib


def test_end_to_end_flat():
    lib = end_to_end("flat")
    switch_offline(lib, "flat")


def test_end_to_end_typed():
    lib = end_to_end("typed")
    switch_offline(lib, "typed")


def switch_offline(lib, layout, slug="white_marble"):
    """The resolution switch finds the downloaded files with no network: requests.get is made to raise."""
    folder = asset_folder(lib, slug, layout)
    fixtures.new_scene()
    blend = folder / f"{slug}.blend"
    bpy.ops.wm.append(filepath=str(blend / "Material" / slug), directory=str(blend / "Material") + os.sep, filename=slug, link=False)
    material = bpy.data.materials[slug]
    bpy.ops.mesh.primitive_plane_add()
    bpy.context.active_object.data.materials.append(material)

    def images():
        return [n.image.filepath for n in material.node_tree.nodes if getattr(n, "image", None)]

    check(images() and all("_1k." in p for p in images()), f"{layout}: texture appended at 1K", images())
    real_get = requests.get

    def no_network(*a, **k):
        raise RuntimeError("network used")

    requests.get = no_network
    try:
        with bpy.context.temp_override(pha_target_id=material, material=None):
            bpy.ops.pha.resolution_switch(res="2k", asset_id=slug)
    finally:
        requests.get = real_get
    now = images()
    check(now and all("_2k." in p for p in now), f"{layout}: switch to 2K works offline", now)
    check(all(Path(bpy.path.abspath(p)).exists() for p in now), f"{layout}: and points at files the bulk download wrote")


def test_highest_and_capped():
    lib = make_lib("highest", "typed", BUILT)
    open_state(lib)
    # WetFloorSign_01 stops at 4k, beige_wall_002 goes to 32k: Highest is each one's own maximum
    job = run_job(lib, ["WetFloorSign_01", "beige_wall_002"], {"HIGHEST"})
    keys = {s: M["bulk_plan"].res_keys(remote().files[s], remote().assets[s]["type"]) for s in ("WetFloorSign_01", "beige_wall_002")}
    check(job.result.ok, "highest: ok", job.result.failed)
    check(has_res(lib, "WetFloorSign_01", keys["WetFloorSign_01"][-1], "typed"), "highest: the small model got its own maximum")
    check(has_res(lib, "beige_wall_002", keys["beige_wall_002"][-1], "typed") and keys["beige_wall_002"][-1] == "32k", "highest: the 32k texture got 32k", keys["beige_wall_002"][-1])
    check(not has_res(lib, "beige_wall_002", "4k", "typed"), "highest: and nothing else")
    # 8K on the 4k model takes its highest below: 4k
    job = run_job(lib, ["WetFloorSign_01", "fine_grained_wood"], {"8K"})
    check(has_res(lib, "fine_grained_wood", "8k", "typed") and job.result.ok, "8K: the 8k texture got 8k", job.result.failed)


def test_one_failure_does_not_stop_the_rest():
    lib = make_lib("failing", "typed", BUILT)
    open_state(lib)
    bad = next(iter(expected("fine_grained_wood", "2k")))[0]
    remote().gone.add(remote().path_of("fine_grained_wood", bad))
    try:
        selected = ["white_marble", "fine_grained_wood", "kloofendal_misty_morning_puresky", "ceramic_vase_01"]
        job = run_job(lib, selected, {"2K"})
    finally:
        remote().gone.clear()
    r = job.result
    check(list(r.failed) == ["fine_grained_wood"], "the failing asset is reported", r.failed)
    check(all(has_res(lib, s, "2k", "typed") for s in ("white_marble", "kloofendal_misty_morning_puresky", "ceramic_vase_01")), "the others are complete")
    folder = asset_folder(lib, "fine_grained_wood", "typed")
    good = [rel for rel, _s, _m in expected("fine_grained_wood", "2k") if rel != bad]
    check(good and all((folder / rel).exists() for rel in good) and not (folder / bad).exists(), "the failing asset's other files still arrived")
    check(r.assets_done == 3, "three assets done", r.assets_done)
    level, text = M["op"].final_report(r, r.bytes)
    check(level == "WARNING" and "1 asset failed" in text and "See the system console" in text and "Bulk download finished" in text, "final report names the failure", text)
    jf = M["bulk_job"].load(lib)
    check(jf["state"] == "completed" and jf["failed"] == ["fine_grained_wood"], "job file records the failed slug", jf)
    # The next prepare sees the failed asset as still missing, so the run is a retry
    assets, result = open_state(lib, job=jf)
    check(M["bulk_state"].summary(state()).bytes > 0, "the failed asset still has bytes to download")


def test_cancel_and_resume():
    slug, name = "kloofendal_misty_morning_puresky", "kloofendal_misty_morning_puresky_2k.hdr"
    remote().make_big(slug, name, "2k", 8 * 1024 * 1024)
    path = remote().path_of(slug, name)
    remote().slow[path] = 0.05  # ~8 s for the file
    lib = make_lib("cancel", "typed", BUILT)
    assets, result = open_state(lib)
    selected = ["white_marble", slug]
    st = state()
    M["bulk_state"].apply_settings(st, resolutions={"2K"})
    M["bulk_state"].set_selected(st, selected)
    job, record = M["op"].new_job(st, lib)
    job.start()
    t0 = time.time()
    while time.time() - t0 < 30:
        part = Path(str(asset_folder(lib, slug, "typed") / name) + ".part")
        if part.exists() and part.stat().st_size > 1024 * 1024 and has_res(lib, "white_marble", "2k", "typed"):
            break
        time.sleep(0.05)
    t1 = time.time()
    M["download_stream"].cancel_all()  # what the status bar's X does
    check(job.finished.wait(5), "the job ends after cancel")
    check(time.time() - t1 < 1.0, "within a second", time.time() - t1)
    r = job.result
    check(r.cancelled and not r.disk_full, "result says cancelled")
    part = Path(str(asset_folder(lib, slug, "typed") / name) + ".part")
    check(part.exists() and 0 < part.stat().st_size < 8 * 1024 * 1024, ".part kept", part.exists() and part.stat().st_size)
    check(not (asset_folder(lib, slug, "typed") / name).exists(), "no final file from the cut-off download")
    level, text = M["op"].final_report(r, job.progress()[0])
    check(level == "INFO" and text.startswith("Cancelled after") and "Open Bulk Download again to resume." in text, "cancel report", text)
    M["bulk_job"].save(lib, M["op"].final_record(record, r))
    jf = M["bulk_job"].load(lib)
    check(jf["state"] == "interrupted" and jf["remaining_bytes"] > 0, "job file says interrupted", jf["state"])
    # Resume: the banner says so, the rerun sends Range and nothing finished is fetched again
    remote().slow.clear()
    hits_before = dict(remote().hits)
    assets, result = open_state(lib, job=jf)
    check(ephemeral_banner()["kind"] == "interrupted", "banner: interrupted", M["eph"].bulk_banner)
    check(set(M["bulk_state"].selected_slugs(state())) == set(selected), "the old selection came back")
    job = run_job(lib, selected, {"2K"})
    check(job.result.ok, "resume ok", (job.result.failed, job.result.error))
    check(has_res(lib, slug, "2k", "typed") and has_res(lib, "white_marble", "2k", "typed"), "everything complete after the resume")
    ranges = remote().ranges[path]
    check(ranges[-1] and ranges[-1].startswith("bytes="), "the rerun resumed with a Range request", ranges)
    wm = remote().path_of("white_marble", expected("white_marble", "2k")[0][0])
    check(remote().hits[wm] == hits_before[wm], "a file that finished before the cancel was not fetched again")
    check(M["bulk_job"].load(lib)["state"] == "completed", "job file went interrupted -> completed")


def ephemeral_banner():
    return M["eph"].bulk_banner or {}


def test_disk_full_stops_the_batch():
    lib = make_lib("diskfull", "typed", BUILT)
    open_state(lib)
    real_open = M["download_stream"]._open
    state_ = {"n": 0}

    def full(path, mode="r", *a, **k):
        if str(path).endswith(".part") and "w" in mode:
            state_["n"] += 1
            if state_["n"] > 3:
                raise OSError(errno.ENOSPC, "No space left on device")
        return real_open(path, mode, *a, **k)

    M["download_stream"]._open = full
    try:
        selected = BUILT
        job = run_job(lib, selected, {"2K"})
    finally:
        M["download_stream"]._open = real_open
    r = job.result
    check(bool(r.disk_full) and not r.cancelled, "disk full is reported", (r.disk_full, r.cancelled))
    level, text = M["op"].final_report(r, job.progress()[0])
    check(level == "ERROR" and text.startswith("Out of disk space") and "open Bulk Download again" in text, "one clear message", text)
    check(not r.failed, "disk full is not counted as a failing asset", r.failed)
    total_files = sum(len(expected(s, "2k")) for s in BUILT)
    got = sum(1 for s in BUILT for rel, size, _m in expected(s, "2k") if (asset_folder(lib, s, "typed") / rel).exists())
    check(got < total_files, "the batch stopped early", (got, total_files))
    check(M["bulk_job"].load(lib)["state"] == "interrupted", "job file: interrupted")
    # Free the disk: the rerun completes it
    assets, result = open_state(lib, job=M["bulk_job"].load(lib))
    job = run_job(lib, BUILT, {"2K"})
    check(job.result.ok and all(has_res(lib, s, "2k", "typed") for s in BUILT), "after freeing space the run completes")


def test_unknown_sizes_are_skipped():
    lib = make_lib("unknown", "typed", ["white_marble", "ceramic_vase_01"])
    remote().gone.add("/files/blue_metal_plate")
    try:
        assets, result = open_state(lib)
    finally:
        remote().gone.clear()
    check(result.unknown == ["blue_metal_plate"], "prepare marks it unknown", result.unknown)
    job = run_job(lib, ["white_marble", "blue_metal_plate"], {"2K"})
    r = job.result
    check(r.skipped_unknown == 1 and r.ok and has_res(lib, "white_marble", "2k", "typed"), "unknown asset skipped, the rest done", (r.skipped_unknown, r.failed))
    check(not asset_folder(lib, "blue_metal_plate", "typed").exists(), "and nothing created for it")
    level, text = M["op"].final_report(r, 1)
    check(level == "WARNING" and "1 skipped because their sizes are unknown" in text, "report mentions it", text)


def test_changed_asset_is_rebuilt():
    lib = make_lib("changed", "typed", ["white_marble", "ceramic_vase_01"])
    remote().bump("white_marble")
    try:
        assets, result = open_state(lib)
        job = run_job(lib, ["white_marble"], {"2K"})
        folder = asset_folder(lib, "white_marble", "typed")
        info = json.loads((folder / "info.json").read_text())
        check(job.result.ok and info["files_hash"] == remote().assets["white_marble"]["files_hash"], "info.json carries the new hash", job.result.failed)
        check("white_marble" in marked_assets(folder / "white_marble.blend", "materials"), "the .blend was replaced and marked again")
        check(has_res(lib, "white_marble", "2k", "typed"), "2K files complete")
    finally:
        remote().assets["white_marble"]["files_hash"] = remote().assets["white_marble"]["files_hash"].replace("changed_", "")


def test_refusals_reopen_without_prepare():
    lib = make_lib("refuse", "typed", BUILT)
    calls = []
    real_prepare, real_later = M["bulk_prepare"].run_prepare, M["op"]._later
    M["bulk_prepare"].run_prepare = lambda *a, **k: calls.append(1) or real_prepare(*a, **k)
    open_state(lib)
    check(len(calls) == 1, "one prepare to open")
    laters = []
    M["op"]._later = lambda window, area, region, op, *a: laters.append(op)
    st = state()
    try:
        # Nothing selected
        M["bulk_state"].apply_settings(st, resolutions={"4K"})
        M["bulk_state"].set_selected(st, [])
        res = bpy.ops.pha.bulk_download("EXEC_DEFAULT")
        check(res == {"CANCELLED"} and laters == ["bulk_download"], "nothing selected: refused and reopened", (res, laters))
        # Not enough space, with the figure the summary shows
        M["bulk_state"].set_selected(st, ["white_marble", "ceramic_vase_01"])
        s = M["bulk_state"].summary(st)
        free = M["bulk_plan"].SPARE_BYTES + s.bytes - 1  # one byte short
        real_usage = shutil_usage()
        import shutil

        shutil.disk_usage = lambda p: type("U", (), {"total": 1, "used": 1, "free": free})()
        laters.clear()
        try:
            try:
                res = bpy.ops.pha.bulk_download("EXEC_DEFAULT")
            except RuntimeError as e:  # an ERROR report makes a scripted call raise: that is the user-visible message
                res = {"CANCELLED"}
                check(str(e).startswith("Error: Not enough free space on"), "the ERROR report is the space message", str(e))
        finally:
            shutil.disk_usage = real_usage
        check(res == {"CANCELLED"} and laters == ["bulk_download"], "not enough space: refused and reopened", (res, laters))
        why = M["op"].refusal(st, s, lib)
        want = M["op"].space_message(free, s.bytes, M["op"].drive_name(lib))
        check(True, "refusal computed")
        shutil.disk_usage = lambda p: type("U", (), {"total": 1, "used": 1, "free": free})()
        try:
            why = M["op"].refusal(st, s, lib)
        finally:
            shutil.disk_usage = real_usage
        check(why == ("ERROR", want), "the refusal is the warning sentence", why)
        check(M["bulk_plan"].format_bytes(s.bytes) in want and "1 GB spare" in want and M["bulk_plan"].format_bytes(free) in want, "it uses the summary's total plus the 1 GB spare", want)
        check(s.size_text().startswith(M["bulk_plan"].format_bytes(s.bytes)), "the summary line shows that same total", s.size_text())
        # One byte more is enough
        shutil.disk_usage = lambda p: type("U", (), {"total": 1, "used": 1, "free": free + 1})()
        try:
            check(M["op"].refusal(st, s, lib) is None, "exactly enough space is accepted")
            laters.clear()
            res = bpy.ops.pha.bulk_download("EXEC_DEFAULT")
        finally:
            shutil.disk_usage = real_usage
        check(res == {"FINISHED"} and laters == ["bulk_download_job"], "a valid choice starts the job", (res, laters))
        # Everything already downloaded
        job = run_job(lib, ["white_marble"], {"4K"})
        open_state(lib)
        calls.clear()
        M["bulk_state"].set_selected(st, ["white_marble"])
        M["bulk_state"].apply_settings(st, resolutions={"4K"})
        laters.clear()
        res = bpy.ops.pha.bulk_download("EXEC_DEFAULT")
        check(res == {"CANCELLED"} and laters == ["bulk_download"], "nothing to do: refused and reopened", (res, laters))
        check(M["op"].refusal(st, M["bulk_state"].summary(st), lib) == ("INFO", "Everything selected is already downloaded"), "nothing to do: message")
    finally:
        M["bulk_prepare"].run_prepare = real_prepare
        M["op"]._later = real_later
    check(calls == [], "no refusal ran prepare again", calls)
    check(len(st.items) == len(br.ALL), "the state is intact after the refusals")


def shutil_usage():
    import shutil

    return shutil.disk_usage


def test_make_blend_args_match_fetch():
    """Our command line for the build equals the one Fetch's mark_asset / make_hdr_blend would run."""
    seen = []
    real = subprocess.call
    M["pull"].subprocess.call = lambda args, *a, **k: seen.append([str(x) for x in args])
    try:
        for slug in ("white_marble", "kloofendal_misty_morning_puresky", "ceramic_vase_01"):
            info = dict(remote().assets[slug])
            info["files"] = remote().files[slug]
            folder = WORK / "args" / slug
            thumb = folder / "thumbnail.webp"
            if info["type"] == 0:
                hdr = folder / Path(info["files"]["hdri"]["1k"]["hdr"]["url"]).name
                M["pull"].make_hdr_blend(hdr, slug, info, thumb)
            else:
                M["pull"].mark_asset(folder / f"{slug}.blend", slug, info, thumb)
            ours = [str(x) for x in M["bulk_download_job"].make_blend_args(bpy.app.binary_path, slug, info, folder, thumb, info["files"], info["type"])]
            check(ours == seen[-1], f"build command line matches Fetch's for {slug}", (ours, seen[-1]))
    finally:
        M["pull"].subprocess.call = real


def test_background_blender_is_bounded():
    """A build can never hang the job or Blender: it has a timeout, dies on cancel and on terminate_children (the add-on's
    unregister and the exit hook), and its output never goes to a pipe nobody reads."""
    bdj = M["bulk_download_job"]
    py = shutil.which("python")
    sleeper = [py, "-c", "import time; time.sleep(120)"]
    t = time.time()
    try:
        bdj.run_blender(sleeper, lambda: False, timeout=1)
        check(False, "a hung build times out")
    except TimeoutError as e:
        check("did not finish within 1 s" in str(e) and time.time() - t < 5, "a hung build times out and is killed", (str(e), time.time() - t))
    check(not bdj._children, "no child left after the timeout")
    flag = threading.Event()
    threading.Timer(0.5, flag.set).start()
    t = time.time()
    check(bdj.run_blender(sleeper, flag.is_set) is None and time.time() - t < 3 and not bdj._children, "cancel kills the build within a second", time.time() - t)
    t = time.time()
    code = bdj.run_blender([py, "-c", "import sys; sys.stdout.write('x' * 3000000); sys.exit(0)"], lambda: False, timeout=20)
    check(code == 0 and time.time() - t < 10, "3 MB of output does not block the child (no pipe)", (code, time.time() - t))
    check(bdj.run_blender([py, "-c", "raise SystemExit(3)"], lambda: False) == 3, "exit code is returned")
    out = []
    th = threading.Thread(target=lambda: out.append(bdj.run_blender(sleeper, lambda: False, timeout=60)))
    th.start()
    for _ in range(100):
        if bdj._children:
            break
        time.sleep(0.05)
    check(bool(bdj._children), "the child is registered while it runs")
    t = time.time()
    bdj.terminate_children()
    th.join(5)
    check(not th.is_alive() and out and out[0] != 0 and not bdj._children and time.time() - t < 3, "terminate_children (unregister / exit) kills it", out)
    # Through the job: a hanging build fails that asset, quickly, and leaves it unbuilt
    lib = make_lib("hungbuild", "typed", ["white_marble"])
    open_state(lib)
    real_args, real_timeout = bdj.make_blend_args, bdj.BUILD_TIMEOUT
    bdj.make_blend_args = lambda *a, **k: sleeper
    bdj.BUILD_TIMEOUT = 1
    try:
        t = time.time()
        job = run_job(lib, ["blue_metal_plate", "white_marble"], {"2K"})
    finally:
        bdj.make_blend_args, bdj.BUILD_TIMEOUT = real_args, real_timeout
    r = job.result
    check("blue_metal_plate" in r.failed and "did not finish" in r.failed["blue_metal_plate"], "the hung build is reported for its asset", r.failed)
    check(not (asset_folder(lib, "blue_metal_plate", "typed") / "info.json").exists(), "and the asset is not marked built")
    check(has_res(lib, "white_marble", "2k", "typed") and time.time() - t < 20 and not bdj._children, "the rest of the job is unaffected", time.time() - t)


def test_job_does_not_touch_bpy_off_the_main_thread():
    """The engine module never imports bpy, so its threads cannot reach it."""
    src = Path(M["bulk_download_job"].__file__).read_text()
    import ast

    names = {a.name for n in ast.walk(ast.parse(src)) if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
    mods = {n.module for n in ast.walk(ast.parse(src)) if isinstance(n, ast.ImportFrom)}
    check("bpy" not in names and "bpy" not in mods, "bulk_download_job.py does not import bpy")


def test_register_twice():
    op = M["op"]
    for _ in range(2):
        op.unregister()
        for name in ("PHA_OT_bulk_download", "PHA_OT_bulk_download_job", "PHA_OT_bulk_download_prepare", "PHA_OT_bulk_download_reset"):
            check(not hasattr(bpy.types, name), f"{name} unregistered")
        op.register()
        op.register()
        check(hasattr(bpy.types, "PHA_OT_bulk_download") and hasattr(bpy.types, "PHA_UL_bulk_assets"), "registered")


def test_menu_row():
    from fixtures import FakeLayout

    bm = fixtures.addon_module("ui.bulk_menu")
    layout = FakeLayout()
    bm.draw_row(layout)
    check([(n, a, k.get("icon")) for n, a, k in layout.log] == [("operator", ("pha.bulk_download_prepare",), None)], "menu row", layout.log)


LIVE = ["kloofendal_misty_morning_puresky", "fine_grained_wood", "ceramic_vase_01"]  # about 10 MB at 2K with their 1K base


def test_dialog_has_select_all_button():
    """The dialog draws the Select all button under the list; its draw is the shared list block with the button on."""
    from types import SimpleNamespace

    from fixtures import FakeLayout

    layout = FakeLayout()
    M["op"].PHA_OT_bulk_download.draw(SimpleNamespace(layout=layout), bpy.context)
    buttons = [k for n, a, k in layout.log if n == "prop" and a[1] == "select_all" and k.get("text")]
    check(buttons == [{"text": "Select all", "toggle": True}], "the dialog draws a Select all button", str(buttons))
    check(sum(1 for n, a, k in layout.log if n == "prop" and a[1] == "select_all") == 2, "next to the header checkbox")


def test_live():
    """Opt-in (env PHA_TEST_LIVE=1): a real bulk download of three small assets at 2K from the live service into an empty
    library, built by a real background Blender, then a resolution switch on one of them with the network cut."""
    if not os.environ.get("PHA_TEST_LIVE"):
        print("SKIP test_live: set PHA_TEST_LIVE=1 to download about 10 MB from the live service")
        return
    prepare_base = M["bulk_prepare"].API_BASE
    M["bulk_prepare"].API_BASE = "https://api.polyhaven.com"
    try:
        lib = make_lib("live", "typed", [])
        session = M["http_pool"].get_session()
        error, listing = M["bulk_prepare"].fetch_asset_list(session, lib)
        check(error is None and len(listing) > 2000, "the live asset list", error)
        assets = {s: listing[s] for s in LIVE}
        t0 = time.time()
        result = M["bulk_prepare"].run_prepare(lib, assets, session=session)
        result.assets = assets
        check(result is not None and not result.unknown, "live sizes for the three assets", result and result.unknown)
        M["bulk_remember"].begin(state(), assets, result, None)
        job = run_job(lib, LIVE, {"2K"})
        r = job.result
        print(f"INFO live: {M['bulk_plan'].format_bytes(r.bytes)} in {time.time() - t0:.1f}s, {r.assets_done} assets, failed {r.failed}")
        check(r.ok and r.assets_done == 3, "live download finished without failures", (r.failed, r.error, r.assets_done))
        for slug in LIVE:
            folder = asset_folder(lib, slug, "typed")
            check((folder / "info.json").exists() and (folder / "thumbnail.webp").exists(), f"live: {slug} built")
        check("fine_grained_wood" in marked_assets(asset_folder(lib, "fine_grained_wood", "typed") / "fine_grained_wood.blend", "materials"), "live: texture blend is a marked asset")
        # Every 2K file of fine_grained_wood is there with the live service's md5
        info = json.loads((asset_folder(lib, "fine_grained_wood", "typed") / "info.json").read_text())
        folder = asset_folder(lib, "fine_grained_wood", "typed")
        files = info["files"]["blend"]["2k"]["blend"]["include"]
        check(all((folder / rel).exists() and md5_of(folder / rel) == f["md5"] for rel, f in files.items()), "live: fine_grained_wood's 2K files match their md5")
        switch_offline(lib, "typed", "fine_grained_wood")
        again = run_job(lib, LIVE, {"2K"})
        check(again.result.bytes == 0 and again.result.ok, "live: a second run downloads nothing")
    finally:
        M["bulk_prepare"].API_BASE = prepare_base


def finish_up():
    remote().close()
    shutil.rmtree(WORK, ignore_errors=True)


setup()
fixtures.run(test_register_twice, test_menu_row, test_dialog_has_select_all_button, test_make_blend_args_match_fetch, test_background_blender_is_bounded, test_job_does_not_touch_bpy_off_the_main_thread,
             test_end_to_end_flat, test_end_to_end_typed, test_highest_and_capped, test_one_failure_does_not_stop_the_rest,
             test_cancel_and_resume, test_disk_full_stops_the_batch, test_unknown_sizes_are_skipped,
             test_changed_asset_is_rebuilt, test_refusals_reopen_without_prepare, test_live)
