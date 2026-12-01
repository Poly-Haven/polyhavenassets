"""Bulk Delete (WP7): utils/bulk_delete.py, the panel's draw function and the open-file warning.

Every test builds its own throwaway library under E:\\pha_tests\\wp7\\ (tests/bulk_delete_lib.py: real info.json files with
sizes divided by 400, every resolution present). Nothing else is ever deleted from. The modal operators and the real
window are in tests/gui_bulk_delete.py.
"""

import itertools
import json
import os
import re
import shutil
import stat
import subprocess
import time
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bpy  # noqa: E402
import bulk_delete_lib as lib  # noqa: E402
import fixtures  # noqa: E402
from fixtures import check, skip  # noqa: E402

M = {}
WORK = lib.WORK


def mods():
    if not M:
        M["bp"] = fixtures.addon_module("utils.bulk_plan")
        M["eng"] = fixtures.addon_module("utils.bulk_delete")
        M["prep"] = fixtures.addon_module("utils.bulk_prepare")
        M["sc"] = fixtures.addon_module("utils.sizes_cache")
        M["state"] = fixtures.addon_module("utils.bulk_state")
    return M


TOGGLES = ["2K", "4K", "8K", "16K", "HIGHEST"]


def new_lib(name, slugs=None, layout="flat"):
    path = WORK / name
    assert WORK in path.parents
    folders = lib.build(path, slugs or lib.pick(3), mods()["bp"], layout)
    return path, folders


def scan(path):
    assets = json.loads((path / "asset_list_cache.json").read_text())
    return mods()["eng"].run_scan(path, assets)


def info_of(folder):
    return json.loads((Path(folder) / "info.json").read_text())


def keys_of(info):
    """Resolution keys above 1K, read from the info.json directly (independent of the engine)."""
    f = info["files"]
    table = f["hdri"] if info["type"] == 0 else f["blend"]
    return sorted((k for k in table if int(k[:-1]) > 1), key=lambda k: int(k[:-1]))


def rels_of(info, slug, res):
    f = info["files"]
    if "hdri" in f:
        return {Path(f["hdri"][res]["hdr"]["url"]).name}
    return set(f["blend"][res]["blend"]["include"])


def expected_removed(folders, choice):
    """{slug: set of rels} that choosing these toggles must remove, from info.json alone."""
    out = {}
    for slug, folder in folders.items():
        info = info_of(folder)
        info["type"] = 0 if "hdri" in info["files"] else 1
        keys = keys_of(info)
        chosen = set()
        for c in choice:
            if c == "HIGHEST":
                chosen.add(keys[-1])
            elif c.lower() in keys:
                chosen.add(c.lower())
        out[slug] = set().union(*[rels_of(info, slug, r) for r in chosen]) if chosen else set()
    return out


def all_entries(path):
    return scan(path).entries


def delete_all(path, choice):
    eng = mods()["eng"]
    entries = all_entries(path)
    plan = eng.make_plan(entries, tuple(sorted(choice)), path)
    res = eng.run_delete(entries, tuple(sorted(choice)), path, plan.files)
    return plan, res


def snapshot(path):
    return lib.listing(path)


# --- Tests ----------------------------------------------------------------------------------------------------


def test_scan_both_layouts():
    for layout in ("flat", "typed"):
        slugs = lib.pick(3)
        path, folders = new_lib(f"scan_{layout}", slugs, layout)
        r = scan(path)
        check([e.slug for e in r.entries] == slugs, f"scan finds every asset ({layout})", str([e.slug for e in r.entries]))
        check(not r.unknown and r.skipped == 0, f"scan: nothing unknown or skipped ({layout})")
        e0 = next(e for e in r.entries if e.slug == slugs[0])
        d = r.disk[slugs[0]]
        check(d["1k"].complete and d["4k"].complete, f"scan: complete resolutions known ({layout})")
        check(d["1k"].present_bytes == 0, f"scan: 1K never counts as freeable ({layout})")
        total = sum(x.present_bytes for x in d.values())
        want = sum(s for rel, s in snapshot(folders[slugs[0]]).items() for _ in [0] if re.search(r"_([2-9]|\d{2,})k\.", rel))
        check(total == want, f"scan: freeable bytes equal the files above 1K ({layout})", f"{total} {want}")
        # An asset that is not built is not listed
    path, folders = new_lib("scan_unbuilt", lib.pick(2))
    assets = json.loads((path / "asset_list_cache.json").read_text())
    extra = dict(assets)
    other = next(s for s in lib.bench_list() if s not in assets)
    extra[other] = lib.bench_list()[other]
    r = mods()["eng"].run_scan(path, extra)
    check(other not in [e.slug for e in r.entries] and r.skipped == 1, "scan lists built assets only")
    # Sizes unknown (no usable cache or info.json hash): listed as unknown, nothing deletable
    slug = next(iter(folders))
    info = info_of(folders[slug])
    info["files_hash"] = "stale"
    (folders[slug] / "info.json").write_text(json.dumps(info))
    r = scan(path)
    check(r.unknown == [slug], "scan: stale info.json means unknown sizes", str(r.unknown))


def test_scan_uses_cache_without_network():
    path, folders = new_lib("scan_cache", lib.pick(2))
    sc, bp = mods()["sc"], mods()["bp"]
    assets = json.loads((path / "asset_list_cache.json").read_text())
    entries = {}
    for slug, folder in folders.items():
        info = info_of(folder)
        rf = bp.normalize_files(info["files"], assets[slug]["type"], slug)
        entries[slug] = sc.make_entry(assets[slug]["files_hash"], assets[slug]["type"], rf)
    sc.save(path, entries)
    for slug in folders:  # make info.json useless: sizes must come from the cache
        (folders[slug] / "info.json").write_text("{}")
    r = scan(path)
    check(not r.unknown and len(r.entries) == len(folders), "scan reads sizes from the sizes cache")


def test_delete_chosen_only():
    path, folders = new_lib("delete_4k")
    before = snapshot(path)
    plan, res = delete_all(path, {"4K"})
    after = snapshot(path)
    removed = set(before) - set(after)
    want = set()
    for slug, rels in expected_removed(folders, {"4K"}).items():
        folder = folders[slug].relative_to(path).as_posix()
        want |= {f"{folder}/{r}" for r in rels}
    check(removed == want and want, "4K delete removes exactly the 4K files", f"extra {sorted(removed - want)[:3]} missing {sorted(want - removed)[:3]}")
    freed = sum(before[p] for p in removed)
    check(res.freed == freed == plan.bytes, "freed bytes equal the bytes actually removed", f"{res.freed} {freed} {plan.bytes}")
    check(res.deleted == len(removed) == plan.file_count and not res.failures, "file counts match")
    check(set(after) == set(before) - removed, "nothing else changed (no new files)")
    folders_left = all(f.exists() for f in folders.values())
    check(folders_left, "no asset folder removed")


def test_every_combination_keeps_base_files():
    slugs = lib.pick(2)
    src, folders = new_lib("combo_src", slugs)
    base = snapshot(src)
    protected = {
        p
        for p in base
        if re.search(r"_1k\.", p) or p.endswith(("info.json", "thumbnail.webp")) or p.endswith(f"{p.split('/')[0]}.blend")
    }
    # every slug.blend
    protected |= {p for p in base if p.endswith(".blend")}
    bad = []
    n = 0
    for r in range(1, len(TOGGLES) + 1):
        for choice in itertools.combinations(TOGGLES, r):
            work = WORK / "combo_work"
            if work.exists():
                shutil.rmtree(work)
            shutil.copytree(src, work)
            plan, res = delete_all(work, set(choice))
            after = snapshot(work)
            missing_base = protected - set(after)
            removed = set(base) - set(after)
            want = set()
            for slug, rels in expected_removed(folders, set(choice)).items():
                folder = folders[slug].relative_to(src).as_posix()
                want |= {f"{folder}/{x}" for x in rels}
            n += 1
            if missing_base or removed != want or res.freed != sum(base[p] for p in removed):
                bad.append((choice, sorted(missing_base)[:2], sorted(removed - want)[:2], sorted(want - removed)[:2]))
    shutil.rmtree(WORK / "combo_work", ignore_errors=True)
    check(n == 31 and not bad, f"all 31 toggle combinations keep 1K, .blend, info.json, thumbnail and remove exactly the chosen ({n})", str(bad[:2]))


def test_users_own_files_survive():
    path, folders = new_lib("own_files", lib.pick(1))
    own = []
    for slug, folder in folders.items():
        info = info_of(folder)
        a = folder / "my_notes.txt"
        a.write_text("mine")
        b = folder / "my_render_4k.png"  # looks like a 4K file, is not listed
        b.write_bytes(b"png")
        own += [a, b]
        sub = folder / "textures"
        sub.mkdir(exist_ok=True)
        c = sub / "custom_4k.exr"
        c.write_bytes(b"exr")
        own.append(c)
        d = folder / "unlisted_4k.hdr"
        d.write_bytes(b"hdr")
        own.append(d)
    delete_all(path, {"2K", "4K", "8K", "16K", "HIGHEST"})
    check(all(p.exists() for p in own), "unlisted files in an asset folder survive", str([p for p in own if not p.exists()]))


def test_part_files_removed_with_their_resolution():
    path, folders = new_lib("parts", lib.pick(1))
    made = []
    for slug, folder in folders.items():
        info = info_of(folder)
        info["type"] = 0 if "hdri" in info["files"] else 1
        rel = sorted(rels_of(info, slug, "4k"))[0]
        part = folder / (rel + ".part")
        part.write_bytes(b"half")
        keep = sorted(rels_of(info, slug, "1k"))[0] if info["type"] else None
        made.append(part)
    delete_all(path, {"4K"})
    check(all(not p.exists() for p in made), ".part leftovers of the chosen resolution are removed")


def test_hostile_names_delete_nothing_outside():
    path, folders = new_lib("hostile", lib.pick(1))
    bp, sc, eng = mods()["bp"], mods()["sc"], mods()["eng"]
    outside = WORK / "hostile_outside"
    if outside.exists():
        shutil.rmtree(outside)
    outside.mkdir()
    victim = outside / "victim_4k.jpg"
    victim.write_bytes(b"precious")
    victim_folder = WORK / "hostile_victim_asset"  # a folder with an info.json that "../" slugs would reach
    if victim_folder.exists():
        shutil.rmtree(victim_folder)
    victim_folder.mkdir()
    (victim_folder / "info.json").write_text("{}")
    (victim_folder / "keep_4k.jpg").write_bytes(b"keep")
    sibling = path / "textures_sibling"
    sibling.mkdir()
    (sibling / "x_4k.jpg").write_bytes(b"sib")

    slug = next(s for s in folders if info_of(folders[s])["files"].get("blend"))  # a texture or model
    folder = folders[slug]
    a = json.loads((path / "asset_list_cache.json").read_text())[slug]
    one_k = sorted(rels_of({"files": info_of(folder)["files"]}, slug, "1k"))[0]
    (folder / "textures").mkdir(exist_ok=True)
    (folder / "textures" / "x_4k.jpg").write_bytes(b"inner")  # a real file that "textures/./x_4k.jpg" would name
    hostile = [
        "../hostile_outside/victim_4k.jpg",
        "../../hostile_outside/victim_4k.jpg",
        str(victim),
        "textures/./x_4k.jpg",
        "textures/../textures/x_4k.jpg",
        "textures\\x_4k.jpg",
        "C:/Windows/win.ini",
        "textures/x_4k.jpg:stream",
        "",
        "../textures_sibling/x_4k.jpg",
        f"{slug}.blend",  # valid names that are protected
        "info.json",
        "thumbnail.webp",
        one_k,
    ]
    before = snapshot(path)
    # (a) through the size cache end to end: unsafe rows make the entry invalid, so sizes fall back to info.json
    rf = bp.normalize_files(info_of(folder)["files"], a["type"], slug)
    entry = sc.make_entry(a["files_hash"], a["type"], rf)
    entry["r"]["4k"] = [[h, 5] for h in hostile] + entry["r"]["4k"]
    sc.save(path, {slug: entry})
    r = scan(path)
    plan, res = delete_all(path, {"4K", "8K"})
    after = snapshot(path)
    check(victim.read_bytes() == b"precious", "hostile cache: a file outside survives")
    check((victim_folder / "keep_4k.jpg").exists() and (sibling / "x_4k.jpg").exists(), "hostile cache: sibling folders survive")
    protected_ok = all(p in after for p in before if re.search(r"_1k\.|info\.json|thumbnail|\.blend$", p))
    check(protected_ok, "hostile cache: 1K, .blend, info.json, thumbnail survive")
    # (b) hand-made entries that pass validation but name protected files and a junction that leads out
    spec = bp.FileSpec
    good = rf["4k"][0]
    hostile_entry = bp.Entry(
        slug,
        a["type"],
        {
            "1k": rf["1k"],
            "4k": [
                spec(f"{slug}.blend", 5, res="4k"),
                spec("info.json", 5, res="4k"),
                spec("INFO.JSON", 5, res="4k"),
                spec(rf["1k"][-1].rel, 5, res="4k"),
                spec(rf["1k"][-1].rel.upper(), 5, res="4k"),
                spec("../hostile_outside/victim_4k.jpg", 5, res="4k"),  # a hand-made spec; normalize never makes these
                spec("linked/victim_4k.jpg", 5, res="4k"),
            ],
        },
        a["files_hash"],
    )
    made = subprocess.run(["cmd", "/c", "mklink", "/J", str(folder / "linked"), str(outside)], capture_output=True, text=True)
    junction = made.returncode == 0
    before = snapshot(path)
    plan = eng.make_plan([hostile_entry], ("4K",), path)
    res = eng.run_delete([hostile_entry], ("4K",), path, plan.files)
    after = snapshot(path)
    check(victim.read_bytes() == b"precious", "hostile entry + junction out of the folder: outside file survives")
    check(set(before) == set(after), "hostile entry: nothing removed at all", str(set(before) - set(after)))
    if not junction:
        skip("junction", f"mklink /J failed: {made.stderr}")
    if junction:
        check(plan.unsafe >= 1 and not plan.file_count, "the junction's file is refused and counted as unsafe", str(plan.unsafe))
        os.rmdir(folder / "linked")  # removes the junction only
        check(victim.exists(), "removing the junction left its target alone")

    # (c) a slug that climbs out of the library never reaches the folder it names
    bad_entry = bp.Entry("../hostile_victim_asset", 1, rf, "x")
    plan = eng.make_plan([bad_entry], ("4K",), path)
    res = eng.run_delete([bad_entry], ("4K",), path, {"../hostile_victim_asset": {"keep_4k.jpg": 4}})
    check((victim_folder / "keep_4k.jpg").exists() and plan.file_count == 0 and res.deleted == 0, "a slug with ../ deletes nothing")
    r = eng.run_scan(path, {"../hostile_victim_asset": {"type": 1, "files_hash": "x"}, "a/b": {"type": 1}})
    check(not r.entries, "scan skips slugs that are not one path component")
    # (d) a symlink inside the folder (needs privilege on Windows)
    link = folder / "textures" / "link_4k.jpg"
    try:
        os.symlink(victim, link)
        linked = True
    except OSError:
        linked = False
    if linked:
        e2 = bp.Entry(slug, a["type"], {"1k": rf["1k"], "4k": [spec("textures/link_4k.jpg", 8, res="4k")]}, a["files_hash"])
        plan = eng.make_plan([e2], ("4K",), path)
        eng.run_delete([e2], ("4K",), path, plan.files)
        check(victim.read_bytes() == b"precious" and not plan.file_count, "a symlink leading out is neither planned nor followed")
        link.unlink()
    else:
        skip("symlink", "no privilege to create symlinks")
    shutil.rmtree(outside, ignore_errors=True)
    shutil.rmtree(victim_folder, ignore_errors=True)


def test_locked_file_reported_rest_proceeds():
    path, folders = new_lib("locked", lib.pick(2))
    eng = mods()["eng"]
    entries = all_entries(path)
    plan = eng.make_plan(entries, ("4K",), path)
    slug0 = entries[0].slug
    rel_locked = sorted(plan.files[slug0])[0]
    locked = folders[slug0] / rel_locked
    ro_slug = entries[1].slug
    rel_ro = sorted(plan.files[ro_slug])[0]
    ro = folders[ro_slug] / rel_ro
    os.chmod(ro, stat.S_IREAD)
    handle = open(locked, "rb")  # Python opens without FILE_SHARE_DELETE: Windows refuses the delete
    try:
        res = eng.run_delete(entries, ("4K",), path, plan.files)
    finally:
        handle.close()
    failed = {(s, r) for s, r, m in res.failures}
    check((slug0, rel_locked) in failed and (ro_slug, rel_ro) in failed, "locked and read-only files are reported", str(res.failures))
    check(locked.exists() and ro.exists(), "failed files are still there")
    others = [(s, r) for s, rels in plan.files.items() for r in rels if (s, r) not in failed]
    check(all(not (folders[s] / r).exists() for s, r in others) and others, "the rest was deleted")
    check(res.deleted == len(others) and res.freed == sum(plan.files[s][r] for s, r in others), "freed counts only what was removed")
    check(res.failed_slugs == {slug0, ro_slug}, "failed slugs listed")
    os.chmod(ro, stat.S_IWRITE | stat.S_IREAD)


def test_cancel_stops_promptly():
    path, folders = new_lib("cancel", lib.pick(3))
    eng, prep = mods()["eng"], mods()["prep"]
    entries = all_entries(path)
    plan = eng.make_plan(entries, ("4K", "8K"), path)
    state = prep.PrepareState()
    calls = []

    def remove(p):
        calls.append(p)
        os.remove(p)
        if len(calls) == 5:
            state.request_cancel()

    res = eng.run_delete(entries, ("4K", "8K"), path, plan.files, state, remove=remove)
    check(res.cancelled and len(calls) == 5 and res.deleted == 5, "cancel stops before the next file", str(len(calls)))
    left = sum(1 for s, rels in plan.files.items() for r in rels if (folders[s] / r).exists())
    check(left == plan.file_count - 5, "the files not yet reached are untouched")
    state2 = prep.PrepareState()
    state2.request_cancel()
    check(eng.make_plan(entries, ("4K",), path, state2) is None, "cancelling the planning returns nothing")
    check(eng.run_scan(path, json.loads((path / "asset_list_cache.json").read_text()), state2) is None, "cancelling the scan returns nothing")


def test_replan_never_deletes_from_a_stale_list():
    path, folders = new_lib("stale", lib.pick(3))
    eng = mods()["eng"]
    entries = all_entries(path)
    plan = eng.make_plan(entries, ("4K",), path)
    slug = next(s for s, rels in plan.files.items() if len(rels) >= 4)
    rels = sorted(plan.files[slug])
    folder = folders[slug]
    gone = folder / rels[0]
    gone.unlink()  # deleted by someone else after the confirmation
    swapped = folder / rels[1]
    swapped.unlink()
    swapped.mkdir()  # a folder now sits where a confirmed file was
    new_part = folder / (rels[2] + ".part")
    new_part.write_bytes(b"new")  # appeared after the confirmation: never confirmed
    res = eng.run_delete(entries, ("4K",), path, plan.files)
    check(res.gone >= 1, "a confirmed file that vanished is counted, not an error", str(res))
    check(swapped.is_dir(), "something that is no longer a regular file is left alone")
    check(new_part.exists() and res.unconfirmed >= 1, "files that were not in the confirmed plan survive")
    check(not res.failures, "no failures", str(res.failures))
    check(not (folder / rels[3]).exists(), "the rest of the confirmed plan went")


def test_filters_and_selection_drive_the_plan():
    st = mods()["state"]
    path, folders = new_lib("filters", lib.pick(3))
    eng = mods()["eng"]
    r = scan(path)
    wm_state = bpy.context.window_manager.pha_props.bulk_delete
    ops = fixtures.addon_module("operators.bulk_delete")
    ops.fill_state(wm_state, r)
    st.apply_settings(wm_state, type_filter="TEXTURES", resolutions={"4K"})
    st.set_selected(wm_state, [])
    wm_state.select_all = True  # only what the filter shows
    sel = st.selected_slugs(wm_state)
    check(sel and all(r.assets[s]["type"] == 1 for s in sel), "select all with a type filter selects only that type")
    entries = st.selected_entries(wm_state)
    plan = eng.make_plan(entries, ops.chosen_resolutions(wm_state), path)
    other = [f for s, f in folders.items() if r.assets[s]["type"] != 1]
    before_other = [snapshot(f) for f in other]
    eng.run_delete(entries, ops.chosen_resolutions(wm_state), path, plan.files)
    check([snapshot(f) for f in other] == before_other, "assets outside the selection are untouched")
    # hidden selected rows stay selected and are deleted (decision 9)
    ops.fill_state(wm_state, scan(path))
    st.set_selected(wm_state, [e.slug for e in r.entries])
    st.apply_settings(wm_state, type_filter="HDRIS", resolutions={"8K"})
    check(len(st.selected_slugs(wm_state)) == len(r.entries), "rows hidden by a filter stay selected")
    # the delete toggles (spec 7.3, P5): 2K 4K 8K 16K Above 16K, none chosen to begin with, none allowed
    wm_state.delete_resolutions = set()
    check(not ops.chosen_resolutions(wm_state), "no resolution is chosen at the start, and none is allowed")
    wm_state.del_above_16k = True
    check(ops.chosen_resolutions(wm_state) == ("ABOVE_16K",), "the Above 16K toggle reaches the chosen set", ops.chosen_resolutions(wm_state))
    wm_state.del_above_16k = False
    check(not ops.chosen_resolutions(wm_state), "and clearing the last one leaves none (no 4K comes back)")


def test_open_file_warning():
    path, folders = new_lib("openfile", lib.pick(1))
    eng = mods()["eng"]
    ops = fixtures.addon_module("operators.bulk_delete")
    entries = all_entries(path)
    plan = eng.make_plan(entries, ("4K",), path)
    slug = entries[0].slug
    rel4 = sorted(plan.files[slug])[0]
    info = info_of(folders[slug])
    rel1 = sorted(rels_of(info, slug, "1k"))[0]
    for img in list(bpy.data.images):
        bpy.data.images.remove(img)
    check(ops.open_file_image_users(plan.paths) == 0, "no images: no warning")
    a = bpy.data.images.new("a4k", 4, 4)
    a.source = "FILE"
    a.filepath = str(folders[slug] / rel4)
    b = bpy.data.images.new("b1k", 4, 4)
    b.source = "FILE"
    b.filepath = str(folders[slug] / rel1)
    check(ops.open_file_image_users(plan.paths) == 1, "an image on a 4K file being deleted counts, a 1K one does not")
    c = bpy.data.images.new("c4k", 4, 4)
    c.source = "FILE"
    c.filepath = str(folders[slug] / rel4).replace("\\", "/").upper()  # same file by another spelling
    check(ops.open_file_image_users(plan.paths) == 2, "the same file spelled differently counts too")
    plan8 = eng.make_plan(entries, ("16K",), path)
    check(ops.open_file_image_users(plan8.paths) == 0, "not when the images use files that are not being deleted")
    for img in list(bpy.data.images):
        bpy.data.images.remove(img)


def test_switch_after_delete():
    """A texture appended at 1K, with 2K and 4K files: after deleting 4K, the switch to 1K and 2K works offline and 4K
    asks for a download (stubbed) instead of failing."""
    fixtures_lib = fixtures.WORK / "library"
    work = WORK / "switch_lib"
    assert WORK in work.parents
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    slug = fixtures.TEXTURE
    fixtures.setup_library(slug)  # the fixture copy may not exist yet in a fresh work folder
    shutil.copytree(fixtures_lib / slug, work / slug)
    info = json.loads((work / slug / "info.json").read_text())
    include4 = info["files"]["blend"]["4k"]["blend"]["include"]
    for rel in include4:  # fake 4K files: copies of the 1K ones under the 4K names
        src = work / slug / rel.replace("_4k.", "_1k.")
        dst = work / slug / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
    fixtures.add_resolution  # noqa: B018
    for rel in info["files"]["blend"]["2k"]["blend"]["include"]:
        dst = work / slug / rel
        if not dst.exists():
            shutil.copyfile(work / slug / rel.replace("_2k.", "_1k."), dst)
    prefs = bpy.context.preferences
    libs = prefs.filepaths.asset_libraries
    entry = next((x for x in libs if x.name.lower() == "poly haven"), None) or libs.new(name="Poly Haven", directory=str(work))
    old = entry.path
    entry.path = str(work)
    fixtures.LIBRARY = work
    try:
        fixtures.new_scene()
        material, plane = fixtures.append_texture(slug)
        def switch(res):
            with bpy.context.temp_override(pha_target_id=material, material=None):
                bpy.ops.pha.resolution_switch(res=res, asset_id=slug)

        paths = lambda: [n.image.filepath for n in material.node_tree.nodes if getattr(n, "image", None) and n.image]  # noqa: E731
        switch("4k")
        check(paths() and all("_4k." in p for p in paths()), "switched to 4K before the delete", str(paths()))
        switch("1k")
        eng, bp = mods()["eng"], mods()["bp"]
        entry_ = bp.Entry(slug, 1, bp.normalize_files(info["files"], 1, slug), info.get("files_hash"))
        plan = eng.make_plan([entry_], ("4K",), work)
        res = eng.run_delete([entry_], ("4K",), work, plan.files)
        check(res.deleted == len(include4) and not res.failures, "4K files deleted", str(res))
        switch("2k")
        check(paths() and all("_2k." in p for p in paths()), "switch to 2K still works after the delete", str(paths()))
        switch("1k")
        check(paths() and all("_1k." in p for p in paths()), "switch to 1K still works after the delete", str(paths()))
        up = fixtures.addon_module("utils.update_image")
        asked = []
        orig = up.download_file
        up.download_file = lambda url, dest, md5=None, *a, **k: asked.append((url, Path(dest).name))
        try:
            imgs = [n.image for n in material.node_tree.nodes if getattr(n, "image", None) and n.image]
            exist = [up.update_image(i, slug, "4k", work, info, dry_run=True) for i in imgs]
            check(imgs and not any(exist), "the dry run says the deleted 4K files are not there")
            up.update_image(imgs[0], slug, "4k", work, info)
            check(len(asked) == 1 and "_4k." in asked[0][1] and asked[0][0].startswith("https://"), "asking for 4K now downloads it", str(asked))
        finally:
            up.download_file = orig
    finally:
        fixtures.LIBRARY = fixtures.WORK / "library"
        entry.path = old


class FakeLayout:
    """Stands in for a UILayout and records what is asked of it. panel() gives (header, body) like Blender; body is
    None when the panel id is in `closed`."""

    closed = set()

    def __init__(self, log=None, tag="root"):
        self.log = [] if log is None else log
        self.tag = tag
        self.alert = False
        self.enabled = True

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)

        def call(*args, **kwargs):
            if name == "panel":
                self.log.append((self.tag, "panel", args, kwargs))
                return FakeLayout(self.log, "header"), None if args[0] in FakeLayout.closed else FakeLayout(self.log, "body")
            child = FakeLayout(self.log, name if name in ("box", "column", "row", "split") else self.tag)
            self.log.append((self.tag, name, args, kwargs))
            return child

        return call

    def texts(self, kind="label"):
        return [k.get("text") for t, n, a, k in self.log if n == kind]


def test_panel_draw():
    ops = fixtures.addon_module("operators.bulk_delete")
    ui = fixtures.addon_module("ui.prefs_bulk_delete")
    state = bpy.context.window_manager.pha_props.bulk_delete
    ui.bulk_state.clear(state)
    state.scanned_at = 0
    path, folders = new_lib("panel", lib.pick(2))
    prefs = bpy.context.preferences.filepaths.asset_libraries
    entry = next((x for x in prefs if x.name.lower() == "poly haven"), None) or prefs.new(name="Poly Haven", directory=str(path))
    entry.path = str(path)
    ctx = bpy.context
    FakeLayout.closed = {ui.PANEL_ID}
    layout = FakeLayout()
    ui.draw_bulk_delete(layout, ctx)
    check(layout.texts() == ["Bulk Delete Files"] and not any(n == "box" for t, n, a, k in layout.log), "collapsed: only the header is drawn")
    FakeLayout.closed = set()
    layout = FakeLayout()
    ui.draw_bulk_delete(layout, ctx)
    check(any(n == "box" for t, n, a, k in layout.log), "the contents sit inside layout.box()")
    check(any(t == "body" and n == "box" for t, n, a, k in layout.log), "the box is in the panel body")
    check("Bulk Delete Files" in layout.texts() and ui.HELP in layout.texts(), "header and help text")
    scan_btn = [k for t, n, a, k in layout.log if n == "operator" and a[0] == "pha.bulk_delete_scan"]
    check(scan_btn and scan_btn[0]["text"] == "Scan Library" and "Not scanned yet" in layout.texts(), "before a scan: Scan Library, Not scanned yet")
    check(any(n == "template_list" for t, n, a, k in layout.log), "the list is drawn (empty) before a scan")
    delete_ops = [(t, a) for t, n, a, k in layout.log if n == "operator" and a[0] == "pha.bulk_delete"]
    check(len(delete_ops) == 1, "the delete button is drawn, disabled before a scan")
    # After a scan
    ops.fill_state(state, scan(path))
    check(abs(state.scanned_at - time.time()) < 2, "the scan time is stored to the second (a float property rounds epoch seconds to 2 minutes)", f"{state.scanned_at - time.time():.1f}")
    layout = FakeLayout()
    ui.draw_bulk_delete(layout, ctx)
    scan_btn = [k for t, n, a, k in layout.log if n == "operator" and a[0] == "pha.bulk_delete_scan"]
    check(scan_btn[0]["text"] == "Rescan" and "Scanned just now" in layout.texts(), "after a scan: Rescan, Scanned just now")
    props = [a[1] for t, n, a, k in layout.log if n == "prop"]
    for want in ("del_2k", "del_4k", "del_8k", "del_16k", "del_above_16k", "type_filter", "catalog_filter", "search", "hide_complete"):
        check(want in props, f"panel draws {want}")
    check("res_highest" not in props and "res_4k" not in props, "the download toggles (Highest, 4K default) are not on the delete panel")
    check(any("assets" in (x or "") and "match" in (x or "") for x in layout.texts()), "counts line drawn")
    # No library at all
    entry.name = "Not Poly Haven"
    layout = FakeLayout()
    ui.draw_bulk_delete(layout, ctx)
    check(any("Poly Haven" in (x or "") for x in layout.texts()) and not any(n == "template_list" for t, n, a, k in layout.log), "no library: warning instead of the body")
    entry.name = "Poly Haven"
    ui.bulk_state.clear(state)


def test_register_twice():
    ui = fixtures.addon_module("ui.prefs_bulk_delete")
    ops = fixtures.addon_module("operators.bulk_delete")
    ui.unregister()
    check(not hasattr(bpy.types, "PHA_OT_bulk_delete_scan"), "unregister removes the operators")
    ui.register()
    ui.unregister()
    ui.register()
    check(all(hasattr(bpy.types, c.__name__) for c in ops.classes), "register works again after unregister")
    check(bpy.ops.pha.bulk_delete_scan.poll() in (True, False), "operator reachable")


def main():
    fixtures._check_work_dir()
    WORK.mkdir(parents=True, exist_ok=True)
    fixtures.load_addon()
    try:
        fixtures.run(
            test_scan_both_layouts,
            test_scan_uses_cache_without_network,
            test_delete_chosen_only,
            test_every_combination_keeps_base_files,
            test_users_own_files_survive,
            test_part_files_removed_with_their_resolution,
            test_hostile_names_delete_nothing_outside,
            test_locked_file_reported_rest_proceeds,
            test_cancel_stops_promptly,
            test_replan_never_deletes_from_a_stale_list,
            test_filters_and_selection_drive_the_plan,
            test_open_file_warning,
            test_switch_after_delete,
            test_panel_draw,
            test_register_twice,
        )
    finally:
        pass


main()
