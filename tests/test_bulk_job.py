"""The remembered Bulk Download job (WP5): utils/bulk_job.py (the file), utils/bulk_remember.py (the dialog's state),
the banner texts and Start Over. Headless, with the small synthetic library of tests/bulk_list_data.py. Job files
are written under E:\\pha_tests\\wp5\\ (PHA_TEST_WORK).
"""

import json
import os
import shutil
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bpy  # noqa: E402
import bulk_list_data as data  # noqa: E402
import fixtures  # noqa: E402
from fixtures import FakeLayout, check  # noqa: E402

WORK = fixtures.WORK / "wp5"
M = {}
NOW = 1_800_000_000


def setup():
    fixtures.setup_library(fixtures.HDRI)
    fixtures.load_addon()
    for name in ("bulk_job", "bulk_remember", "bulk_state", "bulk_plan", "catalog_match"):
        M[name] = fixtures.addon_module(f"utils.{name}")
    M["ul"] = fixtures.addon_module("ui.UL_bulk_assets")
    M["banner"] = fixtures.addon_module("ui.bulk_banner")
    M["reset_op"] = fixtures.addon_module("operators.bulk_download_reset")
    M["eph"] = fixtures.addon_module("ephemeral")
    M["ul"].register()
    bpy.utils.register_class(M["reset_op"].PHA_OT_bulk_download_reset)
    WORK.mkdir(parents=True, exist_ok=True)


def lib(name):
    d = WORK / name
    if d.exists():
        shutil.rmtree(d, ignore_errors=True)
    d.mkdir(parents=True)
    return d


def state():
    return bpy.context.window_manager.pha_props.bulk_download


def prepared():
    """(assets, PrepareResult-like) of the synthetic library."""
    assets, entries, disk = data.synth(M["bulk_plan"])
    return assets, types.SimpleNamespace(entries=entries, disk=disk)


def job_for(selected, known=None, **kw):
    bj = M["bulk_job"]
    base = dict(
        state=bj.COMPLETED,
        resolutions=["4K", "8K"],
        filters={"type": "TEXTURES", "catalog": "ALL", "search": "", "hide_complete": False},
        sort={"by": "DATE", "reverse": True},
        selected=selected,
        include_new=True,
        known=list(data.SYNTH) if known is None else known,
        hashes={},
        now=NOW - 12 * 86400,
        finished_at=NOW - 12 * 86400,
    )
    base.update(kw)
    return bj.normalize(bj.make_job(**base))


def selected_of(st):
    return sorted(M["bulk_state"].selected_slugs(st))


# --- The file -------------------------------------------------------------------------------------------------


def test_round_trip():
    bj = M["bulk_job"]
    d = lib("round")
    check(bj.load(d) is None, "no file: no job")
    job = job_for(["rock_a", "sky_a"], hashes={"rock_a": "h1"}, remaining_bytes=1234, failed=["sky_a"])
    bj.save(d, job)
    back = bj.load(d)
    check(back == job, "round trip", (back, job))
    check(back["resolutions"] == ["4K", "8K"] and back["sort"] == {"by": "DATE", "reverse": True}, "settings survive")
    check(not list(d.glob("*.tmp")), "no temp file left")
    check((d / ".pha_bulk_job.json").exists(), "file name")
    # A save that fails half way leaves the old file whole and no temp behind
    before = (d / ".pha_bulk_job.json").read_bytes()
    real = os.replace

    def boom(*a, **k):
        raise OSError("disk says no")

    os.replace = boom
    try:
        try:
            bj.save(d, job_for(["wood_c"]))
            check(False, "a failing save raises")
        except OSError:
            check(True, "a failing save raises")
    finally:
        os.replace = real
    check((d / ".pha_bulk_job.json").read_bytes() == before and not list(d.glob("*.tmp")), "old file intact after a failed save")
    bj.save(d, job_for(["wood_c"], state=bj.RUNNING))
    check(bj.load(d)["state"] == "running" and bj.load(d)["selected"] == ["wood_c"], "save replaces")


def test_bad_files():
    bj = M["bulk_job"]
    d = lib("bad")
    path = d / ".pha_bulk_job.json"
    good = json.dumps(job_for(["rock_a"]))
    cases = {
        "empty": b"",
        "garbage": b"\x00\xff\xfe not json",
        "truncated": good.encode()[: len(good) // 2],
        "a list": b"[1, 2, 3]",
        "a string": b'"hello"',
        "null": b"null",
        "newer version": json.dumps({"version": 99, "selected": ["rock_a"]}).encode(),
        "version zero": json.dumps({"version": 0}).encode(),
        "version text": json.dumps({"version": "one"}).encode(),
    }
    for name, raw in cases.items():
        path.write_bytes(raw)
        check(bj.load(d) is None, f"unusable file ignored: {name}")
    # An older, thinner file (no version, no known, no hashes, odd types) still reads, with defaults
    path.write_text(json.dumps({"state": "completed", "resolutions": ["4K", "32K", 7], "selected": ["a", 3, "a", None],
                                "filters": {"type": "PLANTS", "search": 5}, "sort": "no", "include_new": "yes"}))
    job = bj.load(d)
    check(job is not None and job["resolutions"] == ["4K"], "old file reads", job)
    check(job["selected"] == ["a"] and job["filters"]["type"] == "ALL" and job["filters"]["search"] == "", "bad values fall back", job)
    check(job["known"] is None and job["hashes"] == {} and job["include_new"] is True and job["sort"]["by"] == "NAME", "missing fields default", job)
    path.write_text(json.dumps({"resolutions": [], "state": "banana"}))
    job = bj.load(d)
    check(job["resolutions"] == ["4K"] and job["state"] == "interrupted", "no resolutions: 4K; unknown state: interrupted", job)


# --- Applying it ----------------------------------------------------------------------------------------------


def test_no_job_is_defaults():
    st = state()
    assets, result = prepared()
    M["bulk_state"].apply_settings(st, resolutions={"16K"}, type_filter="MODELS", search="leftover", sort_by="SIZE", sort_reverse=True, include_new=False)
    banner = M["bulk_remember"].begin(st, assets, result, None, now=NOW)
    check(banner is None and M["eph"].bulk_banner is None, "no job: no banner")
    check(st.resolutions == {"4K"} and st.type_filter == "ALL" and st.search == "" and st.sort_by == "NAME" and not st.sort_reverse, "defaults applied")
    check(st.include_new is True, "include new is on by default")
    check(selected_of(st) == [], "nothing selected")


def test_job_applied():
    st = state()
    assets, result = prepared()
    cm = M["catalog_match"]
    cat = next(u for u, p in cm.catalogs_for_type(1))  # any catalog of the textures
    job = job_for(["rock_a", "wood_c", "ghost"], filters={"type": "TEXTURES", "catalog": cat, "search": "", "hide_complete": True},
                  include_new=False)
    M["bulk_remember"].begin(st, assets, result, job, now=NOW)
    check(st.resolutions == {"4K", "8K"}, "resolutions", st.resolutions)
    check(st.type_filter == "TEXTURES" and st.hide_complete is True, "type and hide complete")
    check(st.catalog_filter == cat, "catalog", st.catalog_filter)
    check(st.sort_by == "DATE" and st.sort_reverse is True, "sort")
    check(st.include_new is False, "include new restored")
    check(selected_of(st) == ["rock_a", "wood_c"], "selection restored, the vanished slug dropped silently", selected_of(st))
    # A catalog id that no longer exists falls back to All catalogs
    job = job_for(["rock_a"], filters={"type": "TEXTURES", "catalog": "no-such-uuid", "search": "", "hide_complete": False})
    M["bulk_remember"].begin(st, assets, result, job, now=NOW)
    check(st.catalog_filter == "ALL", "unknown catalog falls back", st.catalog_filter)


def test_include_new():
    st = state()
    assets, result = prepared()
    # wood_c (texture) and chair_b (model) were published after the job; the job's filter is textures
    known = [s for s in data.SYNTH if s not in ("wood_c", "chair_b")]
    job = job_for(["rock_a", "rock_b"], known=known, include_new=True)
    check(M["bulk_job"].new_since(job, assets) == ["wood_c"], "new_since: only the one matching the filters", M["bulk_job"].new_since(job, assets))
    M["bulk_remember"].begin(st, assets, result, job, now=NOW)
    check(selected_of(st) == ["rock_a", "rock_b", "wood_c"], "include_new picks up the matching new asset", selected_of(st))
    job = job_for(["rock_a", "rock_b"], known=known, include_new=False)
    M["bulk_remember"].begin(st, assets, result, job, now=NOW)
    check(selected_of(st) == ["rock_a", "rock_b"], "an explicit selection does not grow with the switch off", selected_of(st))
    # Search and type filters apply to what is new
    job = job_for(["rock_a"], known=known, filters={"type": "ALL", "catalog": "ALL", "search": "chair", "hide_complete": False})
    check(M["bulk_job"].new_since(job, assets) == ["chair_b"], "new_since honours the search", M["bulk_job"].new_since(job, assets))
    # No "known" (an older file): nothing is new, so the whole library is never selected by mistake
    job = job_for(["rock_a"], include_new=True)
    job["known"] = None
    check(M["bulk_job"].new_since(job, assets) == [], "no known list: nothing is new")
    M["bulk_remember"].begin(st, assets, result, job, now=NOW)
    check(selected_of(st) == ["rock_a"], "and the selection stays as it was", selected_of(st))


def test_updated_since():
    bj = M["bulk_job"]
    assets, result = prepared()
    job = job_for(["rock_a", "rock_b", "sky_a"], hashes={"rock_a": "old", "rock_b": "h_rock_b", "sky_a": ""})
    check(bj.updated_since(job, assets) == ["rock_a"], "updated: a recorded hash that differs", bj.updated_since(job, assets))
    job["hashes"] = {}
    check(bj.updated_since(job, assets) == [], "no recorded hashes: cannot tell")


def test_capture_round_trip():
    st = state()
    assets, result = prepared()
    bs, br = M["bulk_state"], M["bulk_remember"]
    br.begin(st, assets, result, None, now=NOW)
    bs.apply_settings(st, resolutions={"2K", "HIGHEST"}, type_filter="HDRIS", search="a", sort_by="MAX", sort_reverse=True, include_new=False)
    bs.set_selected(st, ["sky_a", "chair_a", "rock_b"])  # chair_a and rock_b are hidden by the HDRI filter
    job = br.capture(st, "running", now=NOW)
    check(sorted(job["selected"]) == ["chair_a", "rock_b", "sky_a"], "hidden rows are saved too", job["selected"])
    check(job["resolutions"] == ["2K", "HIGHEST"] and job["filters"]["type"] == "HDRIS" and job["filters"]["search"] == "a", "settings captured")
    check(job["known"] == list(data.SYNTH) and job["hashes"]["sky_a"] == "h_sky_a" and set(job["hashes"]) == set(job["selected"]), "known and hashes")
    d = lib("capture")
    M["bulk_job"].save(d, job)
    br.begin(st, assets, result, M["bulk_job"].load(d), now=NOW)
    check(st.resolutions == {"2K", "HIGHEST"} and st.type_filter == "HDRIS" and st.sort_by == "MAX" and st.sort_reverse, "restored settings")
    check(selected_of(st) == ["chair_a", "rock_b", "sky_a"] and st.include_new is False, "restored selection")


# --- The banner -----------------------------------------------------------------------------------------------


def banner_for(selected, now=NOW, **kw):
    st = state()
    assets, result = prepared()
    job = job_for(selected, **kw)
    return M["bulk_remember"].begin(st, assets, result, job, now=now), st


def test_banner_texts():
    bj = M["bulk_job"]
    fb = M["bulk_plan"].format_bytes
    check(bj.ago(5) == "just now" and bj.ago(61) == "1 minute ago" and bj.ago(3 * 3600) == "3 hours ago", "ago: small units")
    check(bj.ago(86400) == "1 day ago" and bj.ago(12 * 86400) == "12 days ago" and bj.ago(65 * 86400) == "2 months ago", "ago: days and months")
    b, st = banner_for(["rock_a"], state=bj.INTERRUPTED)
    left = M["bulk_state"].summary(st).bytes
    check(b[0] == "interrupted", "interrupted kind", b)
    check(b[1] == f"Your last bulk download stopped with {fb(left)} left. Press Download to resume.", "interrupted text", b[1])
    check(left > 0, "something is left", left)
    b, st = banner_for(["rock_a"], state=bj.RUNNING)
    check(b[0] == "interrupted", "a job still marked running with nothing running is read as interrupted")
    # Completed: wood_c is new, rock_a changed
    known = [s for s in data.SYNTH if s != "wood_c"]
    b, st = banner_for(["rock_a", "rock_b"], known=known, hashes={"rock_a": "old"})
    left = M["bulk_state"].summary(st).bytes
    check(b[0] == "completed", "completed kind")
    want = f"Last bulk download finished 12 days ago. Since then: 1 new, 1 updated assets, {fb(left)}."
    check(b[1] == want, "completed text", b[1])
    check(M["eph"].bulk_banner == {"kind": b[0], "text": b[1]}, "banner stored for drawing", M["eph"].bulk_banner)
    # Up to date: nothing new, nothing updated, nothing missing (sky_c has 1K and 4K, built: complete at 4K)
    b, st = banner_for(["sky_c"], resolutions=["4K"])
    check(b == ("completed", "Everything from your last bulk download is up to date."), "up to date text", b)
    b, st = banner_for(["sky_c"], resolutions=["4K"], failed=["sky_c", "x"])
    check("failed last time" in b[1] or b[1].startswith("Everything"), "failures: see text", b)


def test_banner_drawing():
    M["eph"].bulk_banner = None
    layout = FakeLayout()
    M["banner"].draw_banner(layout)
    check(layout.log == [], "no banner, no rows")
    for kind, icon in (("interrupted", "ERROR"), ("completed", "RECOVER_LAST")):
        M["eph"].bulk_banner = {"kind": kind, "text": "Some text."}
        layout = FakeLayout()
        M["banner"].draw_banner(layout)
        labels = [k for n, a, k in layout.log if n == "label"]
        ops = [(a, k) for n, a, k in layout.log if n == "operator"]
        check(labels and labels[0].get("text") == "Some text." and labels[0].get("icon") == icon, f"{kind}: label and icon", labels)
        check(ops and ops[0][0] == ("pha.bulk_download_reset",) and ops[0][1].get("icon") == "LOOP_BACK" and ops[0][1].get("text") == "Start Over", f"{kind}: Start Over button", ops)
    M["eph"].bulk_banner = None


def test_start_over():
    st = state()
    assets, result = prepared()
    d = lib("startover")
    job = job_for(["rock_a", "wood_c"], state=M["bulk_job"].INTERRUPTED)
    M["bulk_job"].save(d, job)
    before = (d / ".pha_bulk_job.json").read_bytes()
    marker = d / "asset_file.bin"
    marker.write_bytes(b"data")
    M["bulk_remember"].begin(st, assets, result, M["bulk_job"].load(d), now=NOW)
    check(M["eph"].bulk_banner is not None and selected_of(st) == ["rock_a", "wood_c"], "job applied")
    bpy.ops.pha.bulk_download_reset()
    check(st.resolutions == {"4K"} and st.type_filter == "ALL" and st.sort_by == "NAME" and not st.sort_reverse and st.include_new, "reset: defaults")
    check(selected_of(st) == [] and st.search == "" and not st.hide_complete, "reset: nothing selected")
    check(M["eph"].bulk_banner is None, "reset: banner gone")
    check((d / ".pha_bulk_job.json").read_bytes() == before and marker.read_bytes() == b"data", "reset deletes no files")
    check(len(st.items) == len(data.SYNTH), "the list itself stays loaded")


setup()
fixtures.run(test_round_trip, test_bad_files, test_no_job_is_defaults, test_job_applied, test_include_new, test_updated_since,
             test_capture_round_trip, test_banner_texts, test_banner_drawing, test_start_over)
