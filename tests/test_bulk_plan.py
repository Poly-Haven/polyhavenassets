"""utils/bulk_plan.py and utils/catalog_match.py: the pure planning core of Bulk Download / Bulk Delete (WP1).

No add-on, no network and no real library: the modules are loaded through a stub package, so this also runs under a
plain `python tests/test_bulk_plan.py`. Real /files data comes from the synthetic full-size library of real info.json
files (env PHA_TEST_SIZES, default E:\\pha_tests\\sizes_bench\\lib); tests that need it SKIP when it is absent. Disk
tests write small files under E:\\pha_tests\\wp1 only.
"""

import ast
import importlib.util
import json
import os
import shutil
import sys
import time
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import fixtures  # noqa: E402  (needs bpy)
    from fixtures import check, skip, run  # noqa: E402
except ImportError:  # plain Python
    _r = {"p": 0, "f": 0}

    def check(cond, name, detail=""):
        _r["p" if cond else "f"] += 1
        print(("PASS " if cond else "FAIL ") + name + ("" if cond or not detail else f": {detail}"))
        return bool(cond)

    def skip(name, why):
        print(f"SKIP {name}: {why}")

    def run(*fns):
        import traceback

        for fn in fns:
            try:
                fn()
            except Exception:
                check(False, f"{fn.__name__} raised", traceback.format_exc())
        print(f"SUMMARY {_r['p']} passed, {_r['f']} failed")
        sys.exit(1 if _r["f"] else 0)


REPO = Path(__file__).resolve().parents[1]
SIZES_LIB = Path(os.environ.get("PHA_TEST_SIZES", r"E:\pha_tests\sizes_bench\lib"))
WORK = Path(os.environ.get("PHA_TEST_WORK", r"E:\pha_tests")) / "wp1"
GIB = 1024**3


def load():
    """bulk_plan and catalog_match from the repo's utils folder, as modules of a stub package (no bpy needed)."""
    pkg = types.ModuleType("pha_utils_stub")
    pkg.__path__ = [str(REPO / "utils")]
    sys.modules["pha_utils_stub"] = pkg
    out = []
    for name in ("asset_paths", "catalog_match", "bulk_plan"):
        spec = importlib.util.spec_from_file_location(f"pha_utils_stub.{name}", REPO / "utils" / f"{name}.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        spec.loader.exec_module(mod)
        setattr(pkg, name, mod)
        out.append(mod)
    return out


asset_paths, catalog_match, bp = load()


def workdir(name):
    d = WORK / name
    if d.exists():
        shutil.rmtree(d)
    d.mkdir(parents=True)
    return d


def bench_info(slug):
    return json.loads((SIZES_LIB / slug / "info.json").read_text())


def have_bench():
    return (SIZES_LIB / "asset_list_cache.json").exists()


def synth_files(type, sizes, slug="thing"):
    """A small /files response. sizes: {res: {name: bytes}}; for HDRIs {res: bytes}. Also carries the files a bulk
    job must never fetch (exr, gltf, nor_dx, tonemapped)."""
    if type == 0:
        return {
            "hdri": {
                r: {
                    "hdr": {"size": b, "md5": "h" + r, "url": f"https://dl.example.test/hdr/{r}/{slug}_{r}.hdr"},
                    "exr": {"size": b, "md5": "e" + r, "url": f"https://dl.example.test/exr/{r}/{slug}_{r}.exr"},
                }
                for r, b in sizes.items()
            },
            "tonemapped": {"size": 1, "md5": "t", "url": "https://dl.example.test/t.jpg"},
        }
    return {
        "blend": {
            r: {
                "blend": {
                    "size": 1000,
                    "md5": "b" + r,
                    "url": f"https://dl.example.test/blend/{r}/{slug}_{r}.blend",
                    "include": {
                        f"textures/{slug}_{n}_{r}.jpg": {"size": s, "md5": n + r, "url": f"https://dl.example.test/{r}/{n}.jpg"}
                        for n, s in names.items()
                    },
                }
            }
            for r, names in sizes.items()
        },
        "gltf": {"1k": {"gltf": {"size": 5, "md5": "g", "url": "https://dl.example.test/g.gltf"}}},
        "fbx": {"1k": {"fbx": {"size": 5, "md5": "f", "url": "https://dl.example.test/g.fbx"}}},
        "thing_nor_dx": {"1k": {"jpg": {"size": 5, "md5": "n", "url": "https://dl.example.test/n.jpg"}}},
    }


def tex_files(slug="rock", max_k=8):
    """A texture with 1k..max_k, two maps per resolution, sizes 10*k and 20*k bytes."""
    keys = [k for k in (1, 2, 4, 8, 16, 24) if k <= max_k]
    return synth_files(1, {f"{k}k": {"diff": 10 * k, "rough": 20 * k} for k in keys}, slug)


def hdri_files(slug="sky", max_k=16):
    keys = [k for k in (1, 2, 4, 8, 16, 24) if k <= max_k]
    return synth_files(0, {f"{k}k": 100 * k for k in keys}, slug)


def entry(slug, type, files, files_hash=None):
    return bp.Entry(slug, type, bp.normalize_files(files, type, slug), files_hash)


def write(path, size):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)


def build_asset(folder, slug, type, files, files_hash="h1", locked=False):
    """Lay out an already-built asset: info.json, thumbnail, .blend and the 1K files."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    info = {"type": type, "files_hash": files_hash}
    if locked:
        info["locked"] = True
    (folder / "info.json").write_text(json.dumps(info))
    write(folder / "thumbnail.webp", 7)
    write(folder / f"{slug}.blend", 1000)
    for s in bp.base_files(files, type, slug):
        write(folder / s.rel, s.size)


def rels(ap):
    return sorted(f.spec.rel for f in ap.files)


# --- Resolutions ----------------------------------------------------------------------------------------------


def test_res_keys_and_resolution_mapping():
    check(bp.res_keys(tex_files(max_k=24), 1) == ["1k", "2k", "4k", "8k", "16k", "24k"], "res_keys sorts numerically")
    check(bp.res_keys(hdri_files(), 0) == ["1k", "2k", "4k", "8k", "16k"], "HDRI res_keys")
    check(bp.res_keys({}, 1) == [] and bp.res_keys(None, 0) == [], "res_keys of nothing")
    f = hdri_files()
    del f["hdri"]["4k"]["hdr"]  # an HDRI resolution with only an EXR is not downloadable as .hdr
    check("4k" not in bp.res_keys(f, 0), "an HDRI resolution without an .hdr is not offered")

    rr = bp.resolve_resolutions
    a8 = ["1k", "2k", "4k", "8k"]
    a4 = ["1k", "2k", "4k"]
    a24 = ["1k", "2k", "4k", "8k", "16k", "24k"]
    r = rr(a24, ["2K", "4K"])
    check(r.keys == ["2k", "4k"] and not r.capped, "exact choices", str(r))
    r = rr(a4, ["8K"])
    check(r.keys == ["4k"] and r.capped and r.max_key == "4k", "8K on a 4k-max asset gives 4k, capped", str(r))
    r = rr(a8, ["16K", "8K"])
    check(r.keys == ["8k"] and r.capped, "16K+8K on an 8k asset merge to a single 8k", str(r))
    r = rr(a8, ["2K", "4K", "8K", "16K"])
    check(r.keys == ["2k", "4k", "8k"], "all four toggles on an 8k asset", str(r))
    r = rr(a24, [bp.HIGHEST])
    check(r.keys == ["24k"] and not r.capped, "Highest is the largest key and is not 'capped'", str(r))
    r = rr(a24, ["HIGHEST", "16K"])
    check(r.keys == ["16k", "24k"], "Highest plus 16K", str(r))
    r = rr(a24, ["16K", "HIGHEST", "8K", "4K", "2K"])
    check(r.keys == ["2k", "4k", "8k", "16k", "24k"], "every toggle on a 24k asset", str(r))
    r = rr(["1k"], ["4K", "HIGHEST"])
    check(r.keys == [] and r.max_key == "1k", "an asset with only 1K resolves to nothing (1K is the base)", str(r))
    r = rr(["1k", "2k", "4k", "8k", "9k", "10k", "12k"], ["16K"])
    check(r.keys == ["12k"] and r.capped, "16K on an asset with odd keys takes the highest below it", str(r))
    r = rr(["1k", "2k", "4k", "8k", "20k"], ["16K"])
    check(r.keys == ["8k"] and r.substituted and not r.capped, "16K does not jump up to 20k, and is not '(max)' as 20k exists", str(r))
    r = rr(["1k", "2k", "4k", "8k", "12k"], ["16K"])
    check(r.keys == ["12k"] and r.capped and r.substituted, "16K on a 12k-max asset is capped: the maximum was taken", str(r))
    r = rr(a8, ["4K"])
    check(not r.capped and not r.substituted, "an exact choice is neither capped nor substituted")
    r = rr(a8, ["HIGHEST"], cap=False)
    check(r.keys == ["8k"] and not r.capped, "Highest in delete mode is the asset's largest key", str(r))
    r = rr(["1k"], ["HIGHEST"], cap=False)
    check(r.keys == [], "Highest in delete mode never reaches 1K")
    r = rr(["1k", "2k", "4k", "8k", "16k", "20k", "24k"], [bp.ABOVE_16K])
    check(r.keys == ["20k", "24k"], "ABOVE_16K is every key above 16k", str(r))
    r = rr(a8, [bp.ABOVE_16K])
    check(r.keys == [], "ABOVE_16K on an 8k asset is nothing", str(r))
    r = rr(a4, ["8K", "16K"], cap=False)
    check(r.keys == [] and not r.capped, "delete mapping never substitutes a lower resolution", str(r))
    r = rr(a8, ["1K", "2K"])
    check(r.keys == ["2k"], "1K is never returned", str(r))
    r = rr(a8, [4, "8k"])
    check(r.keys == ["4k", "8k"], "ints and res keys are accepted as choices", str(r))
    r = rr(a8, [])
    check(r.keys == [], "no choice, no resolutions")


# --- File lists -----------------------------------------------------------------------------------------------


def test_file_lists():
    f = tex_files("rock", 4)
    specs = bp.files_for_res(f, 1, "2k")
    check(sorted(s.rel for s in specs) == ["textures/rock_diff_2k.jpg", "textures/rock_rough_2k.jpg"], "texture res = the include list")
    check(all(s.res == "2k" and s.md5 and s.url for s in specs), "specs carry res, md5 and url")
    check(not any(s.rel.endswith(".blend") for s in specs), "the .blend of a resolution is not part of it")
    check(sum(s.size for s in specs) == 60, "texture sizes")
    base = bp.base_files(f, 1, "rock")
    check(sorted(s.rel for s in base) == ["rock.blend", "textures/rock_diff_1k.jpg", "textures/rock_rough_1k.jpg"], "texture base = 1K .blend + 1K includes", str([s.rel for s in base]))
    check(bp.base_files(f, 1, "rock")[0].size == 1000, "the base .blend's size is the 1k .blend size")

    h = hdri_files("sky", 4)
    specs = bp.files_for_res(h, 0, "2k")
    check([s.rel for s in specs] == ["sky_2k.hdr"] and specs[0].size == 200, "HDRI res = the .hdr, named by its URL")
    base = bp.base_files(h, 0, "sky")
    check([s.rel for s in base] == ["sky_1k.hdr"], "HDRI base = the 1K .hdr only (its .blend is built locally)")
    check(bp.files_for_res(h, 0, "16k") == [], "an HDRI resolution it lacks is empty")

    n = bp.normalize_files(f, 1, "rock")
    check(list(n) == ["1k", "2k", "4k"] and n["1k"] == base_for(f, 1, "rock"), "normalize_files: 1k entry is the base")
    check(bp.res_files_from_cache(json.loads(json.dumps(bp.res_files_to_cache(n)))) == {
        r: [bp.FileSpec(s.rel, s.size, res=r) for s in specs] for r, specs in n.items()}, "cache form round-trips (without url/md5)")
    check(bp.as_res_files(n, 1) is n and bp.as_res_files(f, 1, "rock") == n, "as_res_files takes either form")
    for bad in ("gltf", "fbx", "nor_dx", "exr", "tonemapped"):
        every = [s.url for k in n for s in n[k]] + [s.url for s in bp.normalize_files(h, 0, "sky").get("2k", [])]
        check(not any(bad in u for u in every), f"never fetches {bad}")


def base_for(f, type, slug):
    return bp.base_files(f, type, slug)


def test_real_files_fixtures():
    if not have_bench():
        return skip("real /files fixtures", f"{SIZES_LIB} not found")
    # An HDRI: .hdr only
    info = bench_info("abandoned_parking")
    h = bp.normalize_files(info["files"], 0, "abandoned_parking")
    check(list(h)[0] == "1k" and h["16k"][0].rel == "abandoned_parking_16k.hdr" and len(h["16k"]) == 1, "real HDRI: one .hdr per resolution", str(h["16k"]))
    check(h["16k"][0].size == info["files"]["hdri"]["16k"]["hdr"]["size"] == 377543141, "real HDRI 16K size is the .hdr, not the EXR")
    # A texture with 16k
    info = bench_info("anti_skid_tiles")
    t = bp.normalize_files(info["files"], 1, "anti_skid_tiles")
    check(bp.res_keys(info["files"], 1)[-1] == "16k", "real texture reaches 16k")
    check(all(s.rel.startswith("textures/") and s.rel.endswith("_16k" + os.path.splitext(s.rel)[1]) for s in t["16k"]), "real texture 16k files are the include list", str([s.rel for s in t["16k"]]))
    check(t["1k"][0].rel == "anti_skid_tiles.blend", "real texture base starts with its 1K .blend")
    # A model capped at 4k
    info = bench_info("ArmChair_01")
    entry_ = bp.Entry("ArmChair_01", 2, bp.normalize_files(info["files"], 2, "ArmChair_01"), info["files_hash"])
    r = bp.resolve_resolutions(entry_.res_files.keys(), ["8K"])
    check(r.keys == ["4k"] and r.capped, "real 4k-max model: 8K caps to 4k", str(r))
    # 24k assets (an HDRI and a texture)
    for slug, type in (("aarfontein_dawn", 0), ("preconcrete_wall_001_long", 1)):
        info = bench_info(slug)
        e = bp.Entry(slug, type, bp.normalize_files(info["files"], type, slug))
        r = bp.resolve_resolutions(e.res_files.keys(), [bp.HIGHEST])
        check(r.keys == ["24k"], f"real {slug}: Highest is 24k", str(r))
        r = bp.resolve_resolutions(e.res_files.keys(), ["16K"])
        check(r.keys == ["16k"] and not r.capped, f"real {slug}: 16K is 16k")
    # Odd keys
    info = bench_info("curly_teddy_checkered")
    r = bp.resolve_resolutions(bp.res_keys(info["files"], 1), ["16K"])
    check(r.keys == ["14k"] and r.capped, "real texture with a 14k maximum: 16K gives 14k, capped", str(r))


# --- Scanning the disk ----------------------------------------------------------------------------------------


def test_scan_asset():
    d = workdir("scan")
    f = tex_files("rock", 8)
    n = bp.normalize_files(f, 1, "rock")
    folder = d / "rock"
    build_asset(folder, "rock", 1, f)
    write(folder / "textures/rock_diff_2k.jpg", 20)  # present, exact size
    write(folder / "textures/rock_rough_2k.jpg", 39)  # wrong size (40)
    write(folder / "textures/rock_diff_4k.jpg.part", 15)  # resumable part of 40
    write(folder / "textures/rock_rough_4k.jpg.part", 80)  # stale part (80 >= 80)
    write(folder / "textures/rock_rough_4k.jpg.part", 80)
    s = bp.scan_asset(folder, n)
    check(list(s) == ["1k", "2k", "4k", "8k"], "scan covers every resolution by default", str(list(s)))
    check(s["1k"].complete and s["1k"].missing_bytes == 0 and s["1k"].present_bytes == 1000 + 10 + 20, "1k complete incl. the .blend")
    check(not s["2k"].complete and [x.rel for x in s["2k"].present] == ["textures/rock_diff_2k.jpg"], "2k: one present")
    check([(x.rel, sz) for x, sz in s["2k"].wrong_size] == [("textures/rock_rough_2k.jpg", 39)], "2k: wrong size noted")
    check(s["2k"].missing_bytes == 40, "wrong-size file counts in full", str(s["2k"].missing_bytes))
    check(s["4k"].missing_bytes == (40 - 15) + 80, "a resumable .part counts only for what remains; a stale one not at all", str(s["4k"].missing_bytes))
    check(len(s["4k"].parts) == 2, "both .part files are reported")
    check(s["8k"].missing_bytes == 80 + 160 and not s["8k"].complete, "nothing on disk: everything missing")
    only = bp.scan_asset(folder, n, res=["2k"])
    check(list(only) == ["2k"], "scan limited to the given resolutions")
    raw = bp.scan_asset(folder, f, 1, res=["2k"], slug="rock")
    check(raw["2k"].missing_bytes == 40, "scan_asset also accepts a raw /files response")
    nothing = bp.scan_asset(d / "nope", n, res=["2k"])
    check(nothing["2k"].missing_bytes == 60 and not nothing["2k"].complete, "a missing folder is all missing")
    # exact-size match, not size >= : a longer file is wrong too
    write(folder / "textures/rock_diff_2k.jpg", 21)
    check(bp.scan_asset(folder, n, res=["2k"])["2k"].present == [], "a larger file is not 'present' either")

    h = hdri_files("sky", 4)
    hn = bp.normalize_files(h, 0, "sky")
    hf = d / "sky"
    build_asset(hf, "sky", 0, h)
    write(hf / "sky_2k.hdr", 200)
    hs = bp.scan_asset(hf, hn)
    check(hs["2k"].complete and hs["1k"].complete and not hs["4k"].complete, "HDRI scan finds the .hdr in the asset folder")


def test_asset_state():
    d = workdir("state")
    f = tex_files()
    check(bp.asset_state(None) == "missing" and bp.asset_state(d / "nope") == "missing", "no folder, no info.json: missing")
    build_asset(d / "a", "a", 1, f, files_hash="H")
    check(bp.asset_state(d / "a", "H") == "ok" and bp.asset_state(d / "a") == "ok", "built asset is ok")
    check(bp.asset_state(d / "a", "OTHER") == "changed", "files_hash differs: changed")
    build_asset(d / "b", "b", 1, f, locked=True)
    check(bp.asset_state(d / "b", "h1") == "locked", "v2 locked placeholder")
    (d / "c").mkdir()
    (d / "c" / "info.json").write_text("{not json")
    check(bp.asset_state(d / "c") == "unreadable", "broken info.json")


# --- Download plan --------------------------------------------------------------------------------------------


def test_plan_download_layouts_and_states():
    for layout, sub in (("flat", ""), ("typed", "Textures")):
        d = workdir(f"dl_{layout}")
        lib = d / "lib"
        lib.mkdir()
        f = tex_files("rock", 8)
        e = entry("rock", 1, f, "H")
        folder = lib / sub / "rock" if sub else lib / "rock"
        build_asset(folder, "rock", 1, f, files_hash="H")
        p = bp.plan_download([e], ["4K", "8K"], lib)
        ap = p.assets[0]
        check(ap.folder == folder and not ap.needs_build, f"{layout}: finds the built asset where it is", str(ap.folder))
        check(rels(ap) == sorted(f"textures/rock_{n}_{k}k.jpg" for n in ("diff", "rough") for k in (4, 8)), f"{layout}: 4K+8K files", str(rels(ap)))
        check(p.bytes == 40 + 80 + 80 + 160 and p.file_count == 4 and p.asset_count == 1, f"{layout}: exact byte total", str(p.bytes))
        check(p.by_res == {"4k": 120, "8k": 240}, f"{layout}: bytes per resolution", str(p.by_res))
        # Some files already there
        write(folder / "textures/rock_diff_4k.jpg", 40)
        p = bp.plan_download([e], ["4K"], lib)
        check(rels(p.assets[0]) == ["textures/rock_rough_4k.jpg"] and p.bytes == 80, f"{layout}: a present file is not fetched again")
        write(folder / "textures/rock_rough_4k.jpg", 80)
        p = bp.plan_download([e], ["4K"], lib)
        check(p.bytes == 0 and p.asset_count == 0 and not p.assets[0].files, f"{layout}: nothing left to fetch")
        check(p.with_work() == [], f"{layout}: with_work empty")
        # A .part resumes
        write(folder / "textures/rock_diff_8k.jpg.part", 30)
        p = bp.plan_download([e], ["8K"], lib)
        pf = {x.spec.rel: x for x in p.assets[0].files}
        check(pf["textures/rock_diff_8k.jpg"].bytes == 50 and pf["textures/rock_diff_8k.jpg"].part_bytes == 30, f"{layout}: resumable .part bytes excluded", str({k: (v.bytes, v.part_bytes) for k, v in pf.items()}))
        check(p.bytes == 50 + 160, f"{layout}: total with a .part", str(p.bytes))


def test_plan_download_unfetched_and_new_assets():
    d = workdir("dl_new")
    lib = d / "lib"
    lib.mkdir()
    f = tex_files("rock", 8)
    h = hdri_files("sky", 8)
    es = [entry("rock", 1, f, "H"), entry("sky", 0, h, "H")]
    p = bp.plan_download(es, ["4K"], lib)
    a, b = p.assets
    check(a.needs_build and a.state == "missing" and b.needs_build, "unfetched assets need the build first")
    check(a.bytes == 1000 + 30 + 120 and rels(a) == sorted(["rock.blend", "textures/rock_diff_1k.jpg", "textures/rock_rough_1k.jpg", "textures/rock_diff_4k.jpg", "textures/rock_rough_4k.jpg"]), "texture: base (.blend + 1K) plus 4K", f"{a.bytes} {rels(a)}")
    check(b.bytes == 100 + 400 and rels(b) == ["sky_1k.hdr", "sky_4k.hdr"], "HDRI: 1K .hdr plus 4K .hdr", f"{b.bytes} {rels(b)}")
    check(p.build_count == 2 and p.asset_count == 2, "build and asset counts")
    check(p.by_res == {"1k": 1030 + 100, "4k": 120 + 400}, "base bytes are counted under 1k", str(p.by_res))
    # The new asset goes where the library's layout puts it (typed here: an empty library)
    check(a.folder == lib / "Textures" / "rock" and b.folder == lib / "HDRIs" / "sky", "new assets use the library layout (typed)", f"{a.folder} {b.folder}")
    p = bp.plan_download(es, ["4K"], lib, layout="flat")
    check(p.assets[0].folder == lib / "rock", "explicit flat layout")
    # Partly built: the 1K files exist but not info.json -> still needs build, but present base files not counted
    folder = lib / "Textures" / "rock"
    write(folder / "rock.blend", 1000)
    write(folder / "textures/rock_diff_1k.jpg", 10)
    p = bp.plan_download(es[:1], ["4K"], lib)
    check(p.assets[0].needs_build and p.bytes == 20 + 120, "present base files are not counted again", str(p.bytes))
    # locked placeholder and changed hash
    build_asset(lib / "Textures" / "rock", "rock", 1, f, files_hash="OLD")
    p = bp.plan_download(es[:1], ["4K"], lib)
    check(p.assets[0].state == "changed" and p.assets[0].needs_build and p.bytes == 120, "changed assets are rebuilt; only differing files counted", f"{p.assets[0].state} {p.bytes}")
    build_asset(lib / "Textures" / "rock", "rock", 1, f, files_hash="H", locked=True)
    p = bp.plan_download(es[:1], ["4K"], lib)
    check(p.assets[0].state == "locked" and p.assets[0].needs_build, "a locked placeholder counts as not fetched")
    shutil.rmtree(lib / "Textures" / "rock")
    # Capped, merged and unknown
    f4 = tex_files("small", 4)
    build_asset(lib / "small", "small", 1, f4, files_hash="H")
    e4 = entry("small", 1, f4, "H")
    p = bp.plan_download([e4], ["8K", "16K", "4K"], lib)
    ap = p.assets[0]
    check(ap.keys == ["4k"] and ap.capped and ap.max_key == "4k" and p.bytes == 120, "capped resolutions merge into the asset's max", f"{ap.keys} {p.bytes}")
    p = bp.plan_download([e4, bp.Entry("mystery", 1, None, "H"), bp.Entry("mystery2", 2, {}, "H")], ["4K"], lib)
    check(p.unknown_count == 2 and p.assets[1].unknown and p.bytes == 120 and p.asset_count == 1, "assets without a file list are unknown and not in the totals", f"{p.unknown_count} {p.bytes}")
    # An empty choice plans nothing for built assets
    p = bp.plan_download([e4], [], lib)
    check(p.bytes == 0 and p.file_count == 0, "no resolution chosen: nothing to do")
    # Duplicate rel paths across resolutions are not planned twice
    odd = tex_files("odd", 2)
    odd["blend"]["2k"]["blend"]["include"]["textures/odd_diff_1k.jpg"] = {"size": 5, "md5": "m", "url": "u"}
    build_asset(lib / "odd", "odd", 1, odd, files_hash="H")
    (lib / "odd" / "textures" / "odd_diff_1k.jpg").unlink()
    p = bp.plan_download([entry("odd", 1, odd, "H")], ["2K"], lib)
    check(len(rels(p.assets[0])) == len(set(rels(p.assets[0]))), "a path is never planned twice")


# --- Delete plan ----------------------------------------------------------------------------------------------


def test_plan_delete():
    for layout in ("flat", "typed"):
        d = workdir(f"del_{layout}")
        lib = d / "lib"
        folder = lib / "Textures" / "rock" if layout == "typed" else lib / "rock"
        f = tex_files("rock", 8)
        build_asset(folder, "rock", 1, f, files_hash="H")
        for k in (2, 4, 8):
            for n, s in (("diff", 10 * k), ("rough", 20 * k)):
                write(folder / f"textures/rock_{n}_{k}k.jpg", s)
        write(folder / "textures/rock_diff_8k.jpg.part", 7)
        write(folder / "textures/rock_rough_2k.jpg", 33)  # wrong size: still a 2K file, still deleted, freed = real size
        before = sorted(str(p.relative_to(folder)) for p in folder.rglob("*") if p.is_file())
        e = entry("rock", 1, f, "H")
        p = bp.plan_delete([e], ["2K"], lib)
        ap = p.assets[0]
        check(rels(ap) == ["textures/rock_diff_2k.jpg", "textures/rock_rough_2k.jpg"], f"{layout}: deletes exactly the 2K files", str(rels(ap)))
        check(p.bytes == 20 + 33 and p.file_count == 2 and p.asset_count == 1, f"{layout}: freed bytes are what is on disk", str(p.bytes))
        p = bp.plan_delete([e], ["8K", "4K"], lib)
        got = sorted(str(Path(x.path).relative_to(folder)).replace("\\", "/") for x in p.assets[0].files)
        check(got == sorted(["textures/rock_diff_8k.jpg", "textures/rock_rough_8k.jpg", "textures/rock_diff_8k.jpg.part", "textures/rock_diff_4k.jpg", "textures/rock_rough_4k.jpg"]), f"{layout}: 4K+8K plus the .part leftover", str(got))
        check(p.bytes == 80 + 160 + 7 + 40 + 80, f"{layout}: bytes incl. the .part", str(p.bytes))
        check(p.by_res == {"8k": 247, "4k": 120}, f"{layout}: per resolution", str(p.by_res))
        # Everything a plan could possibly select leaves 1K, .blend, info.json, thumbnail alone
        p = bp.plan_delete([e], ["2K", "4K", "8K", "16K", bp.ABOVE_16K, "1K", bp.HIGHEST], lib)
        listed = {str(Path(x.path).relative_to(folder)).replace("\\", "/") for x in p.assets[0].files}
        keep = {"info.json", "thumbnail.webp", "rock.blend", "textures/rock_diff_1k.jpg", "textures/rock_rough_1k.jpg"}
        check(not (listed & keep), f"{layout}: never lists 1K, .blend, info.json or the thumbnail", str(listed & keep))
        # The plan itself deletes nothing
        after = sorted(str(p.relative_to(folder)) for p in folder.rglob("*") if p.is_file())
        check(before == after, f"{layout}: planning removes nothing")
        # Not in the library / unknown sizes / resolution the asset lacks
        p = bp.plan_delete([bp.Entry("ghost", 1, entry("ghost", 1, f).res_files), bp.Entry("rock", 1, None), entry("rock", 1, tex_files("rock", 4))], ["16K"], lib)
        check(p.bytes == 0 and p.asset_count == 0, f"{layout}: absent assets, unknown sizes and missing resolutions free nothing")


def test_plan_delete_protects_base_files_even_if_listed_twice():
    d = workdir("del_protect")
    lib = d / "lib"
    f = tex_files("rock", 4)
    # A bad file list: the 2k include list names a 1K file, the .blend, info.json and the thumbnail
    inc = f["blend"]["2k"]["blend"]["include"]
    for rel in ("textures/rock_diff_1k.jpg", "rock.blend", "info.json", "THUMBNAIL.webp", "Rock.Blend"):
        inc[rel] = {"size": 1, "md5": "m", "url": "u"}
    folder = lib / "rock"
    build_asset(folder, "rock", 1, f, files_hash="H")
    write(folder / "textures/rock_diff_2k.jpg", 20)
    p = bp.plan_delete([entry("rock", 1, f, "H")], ["2K"], lib)
    names = {Path(x.path).name.lower() for x in p.assets[0].files}
    check(names == {"rock_diff_2k.jpg"}, "a file list that names base files cannot make them deletable", str(names))
    # An HDRI whose 2k .hdr name matches its 1k
    h = hdri_files("sky", 2)
    h["hdri"]["2k"]["hdr"]["url"] = h["hdri"]["1k"]["hdr"]["url"]
    hf = lib / "sky"
    build_asset(hf, "sky", 0, h, files_hash="H")
    p = bp.plan_delete([entry("sky", 0, h, "H")], ["2K"], lib)
    check(p.bytes == 0, "an HDRI resolution that points at the 1K file frees nothing")


def _mk_junction(link, target):
    """A directory junction (no admin rights needed on Windows) or a symlink elsewhere; False if neither works."""
    import subprocess

    try:
        if os.name == "nt":
            r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True)
            return r.returncode == 0 and Path(link).exists()
        os.symlink(target, link, target_is_directory=True)
        return True
    except OSError:
        return False


def test_unsafe_names():
    """File names from a shared or corrupt info.json / sizes cache cannot reach outside the asset folder."""
    d = workdir("unsafe")
    lib = d / "lib"
    victim = lib / "other" / "textures" / "other_diff_4k.jpg"
    write(victim, 5)
    outside = d / "victim.txt"
    write(outside, 5)
    abs_name = str(outside).replace("\\", "/")
    f = tex_files("rock", 4)
    folder = lib / "rock"
    build_asset(folder, "rock", 1, f, files_hash="H")
    write(folder / "textures/rock_diff_4k.jpg", 40)
    write(folder / "notes.txt", 3)  # the user's own file
    write(folder / "textures/my_reference.png", 3)
    bad_names = [
        "../other/textures/other_diff_4k.jpg",
        "textures/../../other/textures/other_diff_4k.jpg",
        abs_name,
        "/etc/passwd",
        "textures\\rock_diff_1k.jpg",
        "textures//rock_diff_1k.jpg",
        "textures/./rock_diff_1k.jpg",
        "./rock.blend",
        "rock.blend.",
        "rock.blend ",
        "info.json:stream",
        "C:rock.blend",
        "notes.txt/",
        ".",
        "..",
    ]
    for bad in bad_names + [""]:
        check(bp.safe_rel(bad) is None, f"safe_rel rejects {bad!r}")
    for good in ("rock.blend", "textures/rock_diff_4k.jpg", "sky_16k.hdr", "a/b/c.png"):
        check(bp.safe_rel(good) == good, f"safe_rel accepts {good!r}")
    check(bp.safe_rel(None) is None and bp.safe_rel(5) is None, "safe_rel rejects non-strings")

    for res in ("2k", "4k"):
        inc = f["blend"][res]["blend"]["include"]
        for bad in bad_names:
            inc[bad] = {"size": 5, "md5": "m", "url": "u"}
    f["blend"]["1k"]["blend"]["include"]["textures//rock_diff_1k.jpg"] = {"size": 10, "md5": "m", "url": "u"}
    n = bp.normalize_files(f, 1, "rock")
    check(isinstance(n, dict) and n.unsafe == len(bad_names) * 2 + 1, "normalize_files drops and counts unsafe names", str(n.unsafe))
    check(all(bp.safe_rel(s.rel) for k in n for s in n[k]), "no unsafe name survives normalize_files")
    check(sorted(s.rel for s in n["4k"]) == sorted(f"textures/rock_{x}_4k.jpg" for x in ("diff", "rough")), "the good files of the asset remain")
    check(len(n["1k"]) == 3, "1K base keeps its good files")
    c = bp.res_files_from_cache({"2k": [["../x.jpg", 1], ["ok_2k.jpg", 2], ["C:/y", 3], ["bad"]], "4k": []})
    check([s.rel for s in c["2k"]] == ["ok_2k.jpg"] and c.unsafe == 3, "the cache reader drops unsafe and malformed rows", str((c, c.unsafe)))

    # The planners, also given the hostile names as hand-made specs (bypassing normalize_files)
    e = bp.Entry("rock", 1, n, "H")
    hostile = bp.Entry(
        "rock",
        1,
        {
            "1k": list(n["1k"]),
            "2k": [bp.FileSpec(b, 5, res="2k") for b in bad_names] + [bp.FileSpec("textures/rock_diff_2k.jpg", 20, res="2k")],
            "4k": [s for s in n["4k"]],
        },
        "H",
    )
    write(folder / "textures/rock_diff_2k.jpg", 20)
    for ent in (e, hostile):
        p = bp.plan_delete([ent], ["2K", "4K"], lib)
        got = sorted(str(Path(x.path).relative_to(folder)).replace("\\", "/") for x in p.assets[0].files)
        want = ["textures/rock_diff_2k.jpg", "textures/rock_diff_4k.jpg"]
        check(got == want, "delete lists only the asset's own resolution files", str(got))
        check(victim.exists() and outside.exists(), "nothing outside the folder is ever listed")
        check(not any(Path(x.path).name in ("notes.txt", "my_reference.png") for x in p.assets[0].files), "the user's own files are never listed")
    p = bp.plan_delete([hostile], ["2K"], lib)
    check(p.unsafe_count == len(bad_names), "plan_delete counts what it refused", str(p.unsafe_count))
    p = bp.plan_download([hostile], ["2K"], lib)
    check(all(Path(x.path).resolve().is_relative_to(folder.resolve()) for a in p.assets for x in a.files), "plan_download only writes inside the folder")
    check(p.unsafe_count == len(bad_names), "plan_download counts what it refused", str(p.unsafe_count))
    p = bp.plan_download([e], ["2K"], lib)
    check(p.unsafe_count == n.unsafe, "the unsafe count of the file list flows into the plan", str(p.unsafe_count))

    # Protected files under a different spelling (case) are still protected
    f3 = tex_files("rock", 4)
    inc = f3["blend"]["2k"]["blend"]["include"]
    inc["TEXTURES/ROCK_DIFF_1K.JPG"] = {"size": 10, "md5": "m", "url": "u"}
    inc["Rock.BLEND"] = {"size": 1000, "md5": "m", "url": "u"}
    inc["INFO.JSON"] = {"size": 1, "md5": "m", "url": "u"}
    p = bp.plan_delete([entry("rock", 1, f3, "H")], ["2K"], lib)
    names = {Path(x.path).name.lower() for x in p.assets[0].files}
    check(names <= {"rock_diff_2k.jpg", "rock_rough_2k.jpg"}, "protection ignores case", str(names))
    check((folder / "info.json").exists() and (folder / "rock.blend").exists(), "planning touched nothing")

    # A junction (or symlink) leading out of the asset folder
    d2 = workdir("unsafe_link")
    lib2 = d2 / "lib"
    f2 = tex_files("rock", 4)
    folder2 = lib2 / "rock"
    build_asset(folder2, "rock", 1, f2, files_hash="H")
    away = d2 / "away"
    write(away / "rock_diff_2k.jpg", 21)  # (a wrong size, so a download would want to replace it)
    write(away / "rock_rough_2k.jpg", 41)
    shutil.rmtree(folder2 / "textures")
    if not _mk_junction(folder2 / "textures", away):
        return skip("junction pointing out of the asset folder", "could not create a junction or symlink here")
    e3 = entry("rock", 1, f2, "H")
    p = bp.plan_delete([e3], ["2K"], lib2)
    check(p.bytes == 0 and p.file_count == 0 and p.unsafe_count > 0, "delete refuses files reached through a junction out of the folder", f"{p.bytes} {p.unsafe_count}")
    p = bp.plan_download([e3], ["2K"], lib2)
    check(p.file_count == 0 and p.unsafe_count > 0, "download refuses to write through a junction out of the folder", f"{p.file_count} {p.unsafe_count}")
    check((away / "rock_diff_2k.jpg").exists(), "the files behind the junction are untouched")
    os.rmdir(folder2 / "textures")  # removes the junction only


def test_file_link_out_of_folder():
    d = workdir("unsafe_filelink")
    lib = d / "lib"
    f = tex_files("rock", 4)
    folder = lib / "rock"
    build_asset(folder, "rock", 1, f, files_hash="H")
    target = d / "precious.jpg"
    write(target, 20)
    try:
        os.symlink(target, folder / "textures" / "rock_diff_2k.jpg")
    except (OSError, NotImplementedError):
        return skip("file symlink out of the asset folder", "symlinks need privileges here")
    p = bp.plan_delete([entry("rock", 1, f, "H")], ["2K"], lib)
    check(not p.assets[0].files and p.unsafe_count == 1, "a file symlink pointing out of the folder is not listed")
    p = bp.plan_download([entry("rock", 1, f, "H")], ["2K"], lib)
    got = [Path(x.path).name for x in p.assets[0].files]
    check("rock_diff_2k.jpg" not in got, "and is not written through either", str(got))


# --- Disk space -----------------------------------------------------------------------------------------------


def test_space_and_format():
    check(bp.space_needed(0) == GIB and bp.space_needed(5 * GIB) == 6 * GIB, "space_needed = bytes + 1 GiB")
    check(bp.enough_space(6 * GIB, 5 * GIB) and not bp.enough_space(6 * GIB - 1, 5 * GIB), "enough_space boundary is exact")
    check(bp.format_bytes(0) == "0 B" and bp.format_bytes(1023) == "1023 B", "format small")
    check(bp.format_bytes(1024**2 * 92.4) == "92.4 MB" and bp.format_bytes(GIB) == "1 GB", "format MB and the 1 GB spare")
    check(bp.format_bytes(int(37.6 * GIB)) == "37.6 GB" and bp.format_bytes(int(1.21 * 1024**4)) == "1.21 TB", "format GB and TB")
    check(bp.format_bytes(-5) == "0 B", "negative clamps")
    # The warning and the summary use the same number by construction: needed - spare == shown to download
    total = int(37.6 * GIB)
    check(bp.format_bytes(bp.space_needed(total) - bp.SPARE_BYTES) == bp.format_bytes(total), "summary figure is recoverable from the rule")


# --- Filters and sorting --------------------------------------------------------------------------------------


def test_filters_and_sort():
    a = {"type": 1, "name": "Rock Wall 08", "tags": ["stone", "Brick"], "date_published": 5, "max_resolution": [8192, 8192]}
    m = bp.matches_filters
    check(m("rock_wall_08", a, {}), "no filters match everything")
    check(m("rock_wall_08", a, {"type": "TEXTURES"}) and not m("rock_wall_08", a, {"type": "MODELS"}), "type filter")
    check(m("rock_wall_08", a, {"type": "ALL"}), "type ALL")
    check(m("rock_wall_08", a, {"search": "ROCK"}) and m("x", a, {"search": "brick"}) and m("rock_wall_08", a, {"search": "wall_08"}), "search over name, tags and slug, any case")
    check(m("x", a, {"search": "rock brick"}) and not m("x", a, {"search": "rock marble"}), "every search word must match")
    check(not m("x", a, {"search": "zzz"}), "search miss")
    check(not m("x", a, {"hide_complete": True}, complete=True) and m("x", a, {"hide_complete": True}, complete=False), "hide_complete")
    check(m("x", a, {"hide_complete": False}, complete=True), "complete rows show when not hidden")
    ids = {"c1", "c2"}
    check(m("x", a, {"catalog": "c1"}, catalog_ids=ids, asset_catalog="c2") and not m("x", a, {"catalog": "c1"}, catalog_ids=ids, asset_catalog="c9"), "catalog filter with descendants")
    check(m("x", a, {"catalog": "ALL"}), "catalog ALL")
    check(not m("x", a, {"catalog": "c1"}), "catalog filter with no ids matches nothing")

    rows = {
        "b": {"type": 2, "name": "beta", "date_published": 3, "max_resolution": [4096, 2048]},
        "a": {"type": 1, "name": "Alpha", "date_published": 9, "max_resolution": [16384, 8192]},
        "c": {"type": 0, "name": "gamma", "date_published": 1, "max_resolution": [8192, 4096]},
    }
    extras = {"a": {"on_disk": ["1k", "2k"], "bytes": 5}, "b": {"on_disk": ["1k"], "bytes": None}, "c": {"on_disk": ["1k", "2k", "4k"], "bytes": 100}}

    def order(by, reverse=False):
        return sorted(rows, key=lambda s: bp.sort_key(s, rows[s], by, extras.get(s)), reverse=reverse)

    check(order("NAME") == ["a", "b", "c"], "sort by name is case-insensitive")
    check(order("TYPE") == ["c", "a", "b"], "sort by type")
    check(order("MAX") == ["b", "c", "a"], "sort by max resolution")
    check(order("DATE") == ["c", "b", "a"], "sort by date")
    check(order("ON_DISK") == ["b", "a", "c"], "sort by what is on disk")
    check(order("SIZE") == ["b", "a", "c"], "sort by size, unknown lowest")
    check(order("NAME", True) == ["c", "b", "a"], "reverse")
    tie = {"x": {"name": "Same", "type": 1}, "y": {"name": "same", "type": 1}}
    check(sorted(tie, key=lambda s: bp.sort_key(s, tie[s], "TYPE")) == ["x", "y"], "ties break on name then slug")


# --- Catalogs -------------------------------------------------------------------------------------------------


def old_get_catalog_id():
    """make_blend.get_catalog_id as it is today, lifted out of the script (which runs bpy code at import)."""
    src = (REPO / "utils" / "make_blend.py").read_text()
    tree = ast.parse(src)
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "get_catalog_id")
    ns = {"Path": Path, "TYPES": {"0": "HDRIs", "1": "Textures", "2": "Models"}, "__file__": str(REPO / "utils" / "make_blend.py")}
    exec(compile(ast.Module([node], []), "make_blend", "exec"), ns)
    return ns["get_catalog_id"]


def test_catalog_match():
    cm = catalog_match
    cats = cm.load_catalogs()
    check(len(cats) == 61, "61 catalogs parsed", str(len(cats)))
    check(cm.load_catalogs() is cats, "catalog parse is cached")
    p = cm.parse_catalogs("# c\n\nVERSION 1\n\nu1:HDRIs:HDRIs\nu2:HDRIs/Indoor:HDRIs-Indoor\nbadline\n")
    check(p == [("u1", "HDRIs"), ("u2", "HDRIs/Indoor")], "parse skips comments, blanks, VERSION and junk", str(p))
    top = {t: cm.catalog_for(t, []) for t in (0, 1, 2)}
    check(all(top.values()) and len(set(top.values())) == 3, "no categories: the type's top level catalog", str(top))
    check(cm.catalog_path(top[1]) == "Textures", "catalog_path of the top level")
    check(cm.catalog_for("1", []) == top[1], "string types work too")
    d = cm.catalog_descendants(top[1])
    check(top[1] in d and len(d) == len(cm.catalogs_for_type(1)) and all(cm.catalog_path(u).startswith("Textures") for u in d), "a type's top catalog includes all its catalogs")
    indoor = next(u for u, path in cats if path == "HDRIs/Indoor")
    di = cm.catalog_descendants(indoor)
    check(indoor in di and all(cm.catalog_path(u).startswith("HDRIs/Indoor") for u in di) and len(di) > 1 and top[0] not in di, "a parent includes its children, not its parent or siblings")
    check(cm.catalog_descendants("no-such-id") == set(), "unknown catalog has no descendants")
    check("HDRIs/Indoor" in [p for _, p in cm.catalogs_for_type(0)] and all(p.startswith("HDRIs") for _, p in cm.catalogs_for_type(0)), "catalogs_for_type")
    # "Indoor" must not swallow a sibling that merely starts with the same letters
    fake = [("a", "T"), ("b", "T/Rock"), ("c", "T/Rocky")]
    check(cm.catalog_descendants("b", fake) == {"b"}, "prefix match respects path boundaries")

    if not have_bench():
        return skip("catalog ids vs make_blend over the saved list", f"{SIZES_LIB} not found")
    assets = json.loads((SIZES_LIB / "asset_list_cache.json").read_text())
    old = old_get_catalog_id()
    bad = []
    t0 = time.perf_counter()
    new_ids = {slug: cm.catalog_for(a["type"], a["categories"], cats) for slug, a in assets.items()}
    t_new = time.perf_counter() - t0
    for slug, a in assets.items():
        want = old(str(a["type"]), a["categories"])
        if new_ids[slug] != want:
            bad.append((slug, want, new_ids[slug]))
    check(len(assets) == 2393 and not bad, f"catalog_for matches make_blend.get_catalog_id for all {len(assets)} assets", str(bad[:3]))
    check(len(set(new_ids.values())) > 30, "the list spreads over many catalogs", str(len(set(new_ids.values()))))
    check(t_new < 2.0, f"catalog_for over the full list is quick ({t_new * 1000:.0f} ms)")


# --- Whole library --------------------------------------------------------------------------------------------


def test_whole_library_totals():
    """The planner over all 2,393 real file lists reproduces the spec's table of bytes per resolution (2.4)."""
    if not have_bench():
        return skip("whole-library totals", f"{SIZES_LIB} not found")
    assets = json.loads((SIZES_LIB / "asset_list_cache.json").read_text())
    t0 = time.perf_counter()
    entries = []
    for slug, a in assets.items():
        info = json.loads((SIZES_LIB / slug / "info.json").read_text())
        entries.append(bp.Entry(slug, a["type"], bp.normalize_files(info["files"], a["type"], slug), a["files_hash"]))
    t_load = time.perf_counter() - t0
    empty = WORK / "empty_lib"
    empty.mkdir(parents=True, exist_ok=True)

    def per_type(choice):
        out = {}
        for e in entries:
            out.setdefault(e.type, []).append(e)
        res = {}
        for t, es in out.items():
            # A library that has every asset built: base files present, so only the chosen resolutions count
            plan = bp.plan_download(es, choice, empty)
            base = sum(a.by_res.get("1k", 0) for a in plan.assets)
            res[t] = (plan.bytes - base) / GIB
        return res

    expect = {  # GiB, from section 2.4 (HDRIs, textures, models incl. capped)
        ("2K",): (5.9, 16.9, 9.3),
        ("4K",): (23.6, 63.3, 32.8),
        ("8K",): (92.4, 215.7, 75.4 + 10.2),
        ("16K",): (344.5 + 0.8, 147.9 + 173.3, 2.4 + 84.7),
        (bp.HIGHEST,): (497.7, 322.1, 87.1),
    }
    for choice, want in expect.items():
        got = per_type(list(choice))
        ok = all(abs(got[t] - w) < 0.15 for t, w in zip((0, 1, 2), want))
        check(ok, f"whole library at {choice[0]}: {tuple(round(got[t], 1) for t in (0, 1, 2))} vs spec {want}", str(got))
    check(all(getattr(e.res_files, "unsafe", 0) == 0 for e in entries), "no real file name of the 2,393 assets is rejected as unsafe")
    t0 = time.perf_counter()
    bp.plan_download(entries, ["2K", "4K"], empty)
    t_plan = time.perf_counter() - t0
    check(t_plan < 5, f"planning the whole library against an empty folder ({t_plan:.2f} s; load {t_load:.2f} s)")
    # all the plans' file paths are distinct per asset and never a gltf/fbx/exr
    p = bp.plan_download(entries, [bp.HIGHEST, "4K"], empty)
    # (A model's .blend may itself include .exr textures; those are fetched. HDRIs never get an EXR.)
    bad = [f.spec.rel for a in p.assets for f in a.files if f.spec.rel.lower().endswith((".gltf", ".fbx", ".usd", ".bin")) or (a.type == 0 and not f.spec.rel.endswith(".hdr"))]
    check(not bad, "no gltf/fbx/usd, and only .hdr files for HDRIs, in any real plan", str(bad[:3]))


run(
    test_res_keys_and_resolution_mapping,
    test_file_lists,
    test_real_files_fixtures,
    test_scan_asset,
    test_asset_state,
    test_plan_download_layouts_and_states,
    test_plan_download_unfetched_and_new_assets,
    test_plan_delete,
    test_plan_delete_protects_base_files_even_if_listed_twice,
    test_unsafe_names,
    test_file_link_out_of_folder,
    test_space_and_format,
    test_filters_and_sort,
    test_catalog_match,
    test_whole_library_totals,
)
