r"""Fixes from the review of Bulk Delete before 1.2.4. Headless; every test here failed before its fix.

    2  Bulk Delete acts on the folder it was scanned in, never on the preference as it is now
    4  Bulk Delete's own resolution toggles: 2K 4K 8K 16K Above 16K, none chosen, none allowed
    7  the scan lists what is in the library's folders, not the cached asset list
    +  the minor fixes on that side (a file listed under two resolutions, the delete summary's file count, the confirmation
       dialog's result and its library line)

Libraries live under E:\pha_tests
v\ (PHA_TEST_WORK). The job side is tests/test_bulk_review_fixes.py.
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

WORK = fixtures.WORK / "rvd"
M = {}


def mods():
    if not M:
        for name in ("bulk_plan", "bulk_delete", "bulk_prepare", "bulk_state", "live_jobs"):
            M[name] = fixtures.addon_module(f"utils.{name}")
        M["ops"] = fixtures.addon_module("operators.bulk_delete")
        M["ui"] = fixtures.addon_module("ui.prefs_bulk_delete")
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


# --- 2. Bulk Delete and the library folder ----------------------------------------------------------------------


def lib_with_pref(name, slugs, layout="flat"):
    path = work(name)
    folders = dlib.build(path, slugs, mods()["bulk_plan"], layout)
    return path, folders


def set_pref(path):
    prefs = bpy.context.preferences.filepaths.asset_libraries
    entry = next((x for x in prefs if x.name.lower() == "poly haven"), None) or prefs.new(name="Poly Haven", directory=str(path))
    entry.name = "Poly Haven"
    entry.path = str(path)
    return entry


class Rec:
    """A UILayout stand-in that records calls and the enabled state of the layout each call was made on."""

    def __init__(self, log=None, enabled=True):
        object.__setattr__(self, "log", [] if log is None else log)
        object.__setattr__(self, "enabled", enabled)

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)

        def call(*args, **kwargs):
            self.log.append((name, args, kwargs, self.enabled))
            if name == "panel":
                return Rec(self.log, self.enabled), Rec(self.log, self.enabled)
            return Rec(self.log, self.enabled)

        return call

    def texts(self):
        return [k.get("text") for n, a, k, e in self.log if n == "label"]


def scanned_state(path, delete=()):
    m = mods()
    state = bpy.context.window_manager.pha_props.bulk_delete
    m["bulk_state"].clear(state)
    state.scanned_at = 0
    state.delete_resolutions = set(delete)
    result = m["bulk_delete"].run_scan(path, None)
    m["ops"].fill_state(state, result)
    state.library = str(path)
    return state, result


def test_delete_refuses_when_the_library_changed():
    """The reviewer's stale_lib.py, at the operator: scan library A, point the preference at B, press Delete."""
    m = mods()
    ops = m["ops"]
    slugs = dlib.pick(1)
    a, fa = lib_with_pref("libA", slugs)
    b, fb = lib_with_pref("libB", slugs)
    set_pref(a)
    state, result = scanned_state(a, {"4K", "8K"})
    m["bulk_state"].set_selected(state, [e.slug for e in result.entries])
    check(state.library == str(a) and not ops.library_changed(state, a), "the scan stores the library it scanned")
    before_a, before_b = dlib.listing(a), dlib.listing(b)
    set_pref(b)
    check(ops.library_changed(state, b), "the library preference now differs from the scan's")
    try:
        bpy.ops.pha.bulk_delete("EXEC_DEFAULT")
        refused = None
    except RuntimeError as e:
        refused = str(e)
    check(refused and "library folder changed" in refused and "Scan again" in refused, "Delete Selected refuses with a clear message", str(refused))
    check(ops.pending is None, "and plans nothing")
    # The confirmation dialog refuses too, if it was planned before the change
    ops.pending = {"plan": types.SimpleNamespace(bytes=1, file_count=1, asset_count=1, files={}, paths=set()), "entries": [], "chosen": ("4K",), "lib_dir": a, "open_users": 0}
    try:
        bpy.ops.pha.bulk_delete_confirm("INVOKE_DEFAULT")
        refused = None
    except RuntimeError as e:
        refused = str(e)
    check(refused and "Scan again" in refused and ops.pending is None, "the confirmation dialog refuses and clears the plan", str(refused))
    check(dlib.listing(a) == before_a and dlib.listing(b) == before_b, "no file in either library was touched")
    # The panel: list disabled with the message, only Scan active
    layout = Rec()
    m["ui"].draw_bulk_delete(layout, bpy.context)
    check(m["ops"].LIBRARY_CHANGED in layout.texts(), "the panel says: The library folder changed. Scan again.", str(layout.texts()))
    lists = [e for n, a_, k, e in layout.log if n == "template_list"]
    scan_btn = [e for n, a_, k, e in layout.log if n == "operator" and a_[0] == "pha.bulk_delete_scan"]
    del_btn = [e for n, a_, k, e in layout.log if n == "operator" and a_[0] == "pha.bulk_delete"]
    check(lists == [False] and del_btn == [False] and scan_btn == [True], "the list and Delete are disabled, Scan is active", f"{lists} {del_btn} {scan_btn}")
    # Back to the scanned folder: everything is usable again
    set_pref(a)
    layout = Rec()
    m["ui"].draw_bulk_delete(layout, bpy.context)
    lists = [e for n, a_, k, e in layout.log if n == "template_list"]
    check(lists == [True] and m["ops"].LIBRARY_CHANGED not in layout.texts(), "pointing the preference back re-enables the list")


def test_confirm_dialog_shows_the_library_and_clears_pending_on_failure():
    m = mods()
    ops = m["ops"]
    path, _ = lib_with_pref("libC", dlib.pick(1))
    set_pref(path)
    labels = []
    fake = types.SimpleNamespace(layout=types.SimpleNamespace(column=lambda align=True: types.SimpleNamespace(label=lambda text="", icon="": labels.append(text)),
                                                                row=lambda: types.SimpleNamespace(label=lambda **k: None)))
    ops.pending = {"plan": types.SimpleNamespace(bytes=1024, file_count=2, asset_count=1), "chosen": ("4K",), "open_users": 0, "lib_dir": path}
    ops.PHA_OT_bulk_delete_confirm.draw(fake, bpy.context)
    check(any(str(path) in t for t in labels), "the confirmation shows the library path", str(labels))
    # execute(): when the run's poll fails (a job is still stopping) pending is cleared and the result is FINISHED
    lj = m["live_jobs"]
    release = threading.Event()
    lj.spawn("pha_test_busy2", threading.Event(), release.wait, 10)
    reports = []
    fake_self = types.SimpleNamespace(report=lambda kind, text: reports.append((kind, text)))
    try:
        ops.pending = {"plan": types.SimpleNamespace(), "chosen": ("4K",), "open_users": 0, "lib_dir": path}
        out = ops.PHA_OT_bulk_delete_confirm.execute(fake_self, bpy.context)
    finally:
        release.set()
        wait_for(lambda: not lj.busy())
    check(out == {"FINISHED"} and ops.pending is None, "a failed run poll clears pending and returns FINISHED (Delete is not stuck greyed)", f"{out} {ops.pending}")
    check(reports and reports[0][0] == {"ERROR"}, "and says so", str(reports))


# --- 4. Bulk Delete's toggles -----------------------------------------------------------------------------------


def test_delete_toggles_match_the_design():
    m = mods()
    bs, bp, ops = m["bulk_state"], m["bulk_plan"], m["ops"]
    state = bpy.context.window_manager.pha_props.bulk_delete
    props = type(state).bl_rna.properties
    bs.clear(state)
    fresh = [props[n].default for n in ("del_2k", "del_4k", "del_8k", "del_16k", "del_above_16k")]
    check(fresh == [False] * 5, "nothing is chosen by default", str(fresh))
    state.delete_resolutions = set()
    check(not state.delete_resolutions, "and none is allowed")
    check([n for n, _ in m["ui"].RES_TOGGLES] == ["del_2k", "del_4k", "del_8k", "del_16k", "del_above_16k"]
          and [l for _, l in m["ui"].RES_TOGGLES] == ["2K", "4K", "8K", "16K", "Above 16K"], "the panel draws 2K, 4K, 8K, 16K, Above 16K")
    check(all("highest below" not in props[n].description for n in ("del_2k", "del_4k", "del_8k", "del_16k", "del_above_16k")),
          "the delete tooltips do not carry the download wording")
    check("highest below" in props["res_4k"].description and props["res_4k"].default is True, "the download dialog keeps its tooltip and its 4K default")
    check(props["res_highest"].name == "Highest", "and its Highest toggle")
    state.del_4k = True
    state.del_4k = False
    check(not state.delete_resolutions, "clearing the last toggle leaves none (the old code ticked 4K again)", str(state.delete_resolutions))
    # A library with a 20K asset
    files = {"hdri": {f"{k}k": {"hdr": {"size": 100 * k, "md5": "h", "url": f"https://x.test/s_{k}k.hdr"}} for k in (1, 2, 4, 8, 16, 20, 24)}}
    rf = bp.normalize_files(files, 0, "sky")
    entry = bp.Entry("sky", 0, rf, "h")
    disk = {k: data.Disk(present_bytes=s[0].size, missing_bytes=0, complete=True) for k, s in rf.items()}
    for d_ in disk.values():
        d_.files = 1
    bs.fill(state, {"sky": {"type": 0, "name": "Sky"}}, [entry], {"sky": disk}, mode="DELETE", selected=["sky"], catalogs={})
    check(bs.summary(state).bytes == 0 and bs.summary(state).files == 0, "nothing chosen: nothing to free")
    check(len(bs.matching_slugs(state)) == 1, "and the row is still listed (it is not 'complete')")
    state.del_above_16k = True
    s = bs.summary(state)
    check(s.bytes == 2000 + 2400 and s.files == 2, "Above 16K frees every resolution above 16K", f"{s.bytes} {s.files}")
    state.del_16k = True
    s = bs.summary(state)
    check(s.bytes == 2000 + 2400 + 1600, "and 16K adds the 16K file", str(s.bytes))
    plan = m["bulk_delete"].make_plan([entry], ops.chosen_resolutions(state), work("above16"))
    check(plan is not None, "and the plan accepts the choice")
    bs.clear(state)
    state.delete_resolutions = set()


def test_delete_panel_summary_has_a_file_count_and_delete_needs_a_choice():
    m = mods()
    slugs = dlib.pick(2)
    path, folders = lib_with_pref("libD", slugs)
    set_pref(path)
    state, result = scanned_state(path, ())
    m["bulk_state"].set_selected(state, [e.slug for e in result.entries])
    layout = Rec()
    m["ui"].draw_bulk_delete(layout, bpy.context)
    del_btn = [e for n, a, k, e in layout.log if n == "operator" and a[0] == "pha.bulk_delete"]
    check(del_btn == [False], "Delete Selected is disabled while no resolution is chosen")
    check("Choose the resolutions to delete" in layout.texts(), "and the panel says why")
    state.del_4k = True
    layout = Rec()
    m["ui"].draw_bulk_delete(layout, bpy.context)
    s = m["bulk_state"].summary(state)
    n_files = sum(1 for slug, f in folders.items() for rel in dlib.listing(f) if "_4k." in rel)
    want = f"{n_files:,} files · frees {m['bulk_plan'].format_bytes(s.bytes)}"
    check(s.files == n_files and want in layout.texts(), "the summary reads '213 files · frees X'", f"{want!r} in {layout.texts()[-6:]}")
    del_btn = [e for n, a, k, e in layout.log if n == "operator" and a[0] == "pha.bulk_delete"]
    check(del_btn == [True], "and Delete Selected is enabled once a resolution is chosen")
    state.delete_resolutions = set()


# --- 7. The scan lists the library, not the cached list ---------------------------------------------------------


def test_scan_lists_every_type_whatever_the_cache_holds():
    m = mods()
    slugs = dlib.pick(2)
    for layout in ("flat", "typed"):
        path, folders = lib_with_pref(f"scan_{layout}", slugs, layout)
        full = json.loads((path / "asset_list_cache.json").read_text())
        textures_only = {s: a for s, a in full.items() if a["type"] == 1}
        (path / "asset_list_cache.json").write_text(json.dumps(textures_only))  # what "Fetch Textures" leaves behind
        legacy = m["bulk_delete"].run_scan(path, textures_only)
        check({a["type"] for a in legacy.assets.values()} == {1}, f"(the old scan, from the cache, saw one type: {layout})")
        result = m["bulk_delete"].run_scan(path, None)
        types_seen = {a["type"] for a in result.assets.values()}
        check(types_seen == {0, 1, 2} and [e.slug for e in result.entries] and set(result.assets) == set(slugs),
              f"the scan lists every built asset of every type ({layout})", f"{types_seen} {sorted(result.assets)}")
        check(not result.unknown and all(result.disk[s].get("4k") for s in result.assets if "4k" in result.disk[s]),
              f"with sizes and disk figures ({layout})")
    # No cache file at all: the scan does not need one
    path, folders = lib_with_pref("scan_nocache", slugs)
    (path / "asset_list_cache.json").unlink()
    (path / ".pha_sizes_cache.json.gz").unlink(missing_ok=True)
    result = m["bulk_delete"].run_scan(path, None)
    check(len(result.entries) == len(slugs), "no asset_list_cache.json is needed")
    # Unreadable and locked info.json files are skipped, not fatal
    slug = slugs[0]
    (folders[slug] / "info.json").write_text("{ not json")
    other = slugs[1]
    info = json.loads((folders[other] / "info.json").read_text())
    info["locked"] = True
    (folders[other] / "info.json").write_text(json.dumps(info))
    result = m["bulk_delete"].run_scan(path, None)
    check(slug not in result.assets and other not in result.assets and result.skipped == 2, "an unreadable and a locked info.json are skipped", f"{result.skipped}")
    # Cancel
    state = m["bulk_prepare"].PrepareState()
    state.request_cancel()
    check(m["bulk_delete"].run_scan(path, None, state) is None, "and cancel still returns None")


# --- Minor: shared files, links, one total ----------------------------------------------------------------------


def texture_lib(root, slug, by_res):
    folder = Path(root) / slug
    folder.mkdir(parents=True, exist_ok=True)
    blend = {}
    for res, rels in by_res.items():
        blend[res] = {"blend": {"url": f"https://x/{slug}_{res}.blend", "size": 10, "md5": "", "include": {r: {"url": f"https://x/{r}", "size": 10, "md5": ""} for r in rels}}}
    info = {"type": 1, "name": slug, "files_hash": "h1", "files": {"blend": blend}}
    (folder / "info.json").write_text(json.dumps(info))
    (folder / f"{slug}.blend").write_bytes(b"x" * 10)
    for rels in by_res.values():
        for r in rels:
            (folder / r).parent.mkdir(parents=True, exist_ok=True)
            (folder / r).write_bytes(b"x" * 10)
    return folder


def test_file_listed_under_two_resolutions_is_kept_unless_both_go():
    """The reviewer's delete_attack.py case 9."""
    m = mods()
    eng = m["bulk_delete"]
    root = work("shared")
    f = texture_lib(root, "k", {"1k": ["textures/k_1k.jpg"], "4k": ["textures/k_4k.jpg", "textures/k_shared.exr"], "8k": ["textures/k_8k.jpg", "textures/k_shared.exr"]})
    assets = {"k": {"type": 1, "files_hash": "h1", "name": "k"}}

    def run(chosen):
        scan = eng.run_scan(root, assets)
        plan = eng.make_plan(scan.entries, chosen, root)
        return plan, eng.run_delete(scan.entries, chosen, root, plan.files)

    plan, res = run(("8K",))
    check((f / "textures/k_shared.exr").exists(), "a file shared with 4K survives when only 8K is deleted", str(plan.files))
    check(not (f / "textures/k_8k.jpg").exists() and (f / "textures/k_4k.jpg").exists(), "the 8K-only file went, the 4K ones stayed")
    plan, res = run(("4K", "8K"))
    check(not (f / "textures/k_shared.exr").exists() and not (f / "textures/k_4k.jpg").exists(), "with both resolutions chosen the shared file goes, once")
    check((f / "textures/k_1k.jpg").exists() and (f / "k.blend").exists(), "1K and the blend stay")


def test_slug_in_both_layouts_is_scanned_in_the_folder_the_plan_acts_on():
    m = mods()
    eng = m["bulk_delete"]
    root = work("both_layouts")
    by_res = {"1k": ["textures/k_1k.jpg"], "4k": ["textures/k_4k.jpg"]}
    flat = texture_lib(root, "k", by_res)
    typed = texture_lib(root / "Textures", "k", by_res)
    (typed / "textures/k_4k.jpg").write_bytes(b"x" * 70)  # the typed copy's 4K file is bigger than the root copy's 10 bytes
    check(eng.list_built(root)["k"][0] == typed, "list_built resolves the slug to the typed folder, as find_asset_dir does", str(eng.list_built(root)["k"]))
    scan = eng.run_scan(root, None)
    check([e.slug for e in scan.entries] == ["k"], "the slug is scanned once", str([e.slug for e in scan.entries]))
    check(scan.disk["k"]["4k"].present_bytes == 70, "scanned sizes are the typed copy's", str(scan.disk["k"]["4k"].present_bytes))
    plan = eng.make_plan(scan.entries, ("4K",), root)
    check(plan.files == {"k": {"textures/k_4k.jpg": 70}}, "the plan sees the typed copy's file and size", str(plan.files))
    eng.run_delete(scan.entries, ("4K",), root, plan.files)
    check(not (typed / "textures/k_4k.jpg").exists() and (flat / "textures/k_4k.jpg").exists(), "the delete took the typed copy's file and left the root copy")


def main():
    fixtures._check_work_dir()
    WORK.mkdir(parents=True, exist_ok=True)
    fixtures.load_addon()
    mods()
    fixtures.run(
        test_delete_refuses_when_the_library_changed,
        test_confirm_dialog_shows_the_library_and_clears_pending_on_failure,
        test_delete_toggles_match_the_design,
        test_delete_panel_summary_has_a_file_count_and_delete_needs_a_choice,
        test_scan_lists_every_type_whatever_the_cache_holds,
        test_file_listed_under_two_resolutions_is_kept_unless_both_go,
        test_slug_in_both_layouts_is_scanned_in_the_folder_the_plan_acts_on,
    )


if __name__ == "__main__":
    main()
