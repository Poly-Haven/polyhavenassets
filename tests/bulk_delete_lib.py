"""Throwaway libraries for the Bulk Delete tests. Built from the real info.json files and asset list of the synthetic
full-size library (env PHA_TEST_SIZES, default E:\\pha_tests\\sizes_bench\\lib, read only) under E:\\pha_tests\\wp7\\.
File sizes are real sizes divided by SCALE, and the info.json sizes are rewritten to match, so every file is
"present with exactly the listed size" and the numbers shown are plausible. Nothing here touches a real library.
"""

import json
import os
import shutil
from pathlib import Path

BENCH = Path(os.environ.get("PHA_TEST_SIZES", r"E:\pha_tests\sizes_bench\lib"))
WORK = Path(os.environ.get("PHA_TEST_WORK", r"E:\pha_tests")) / "wp7"
SCALE = 400


def bench_list():
    return json.loads((BENCH / "asset_list_cache.json").read_text())


def pick(per_type=4):
    """A stable mixed handful of slugs: per_type HDRIs, textures and models that have 4K and 8K."""
    lst = bench_list()
    out = []
    for t in (0, 1, 2):
        out += [s for s, a in lst.items() if a["type"] == t and max(a.get("max_resolution") or [0]) >= 8192][:per_type]
    return out


def scale_files(files):
    """The /files dict with every size divided by SCALE (min 1)."""
    files = json.loads(json.dumps(files))
    for table in (files.get("hdri") or {}).values():
        if isinstance(table, dict) and isinstance(table.get("hdr"), dict):
            table["hdr"]["size"] = max(1, table["hdr"].get("size", 0) // SCALE)
    for table in (files.get("blend") or {}).values():
        blend = table.get("blend") if isinstance(table, dict) else None
        if isinstance(blend, dict):
            blend["size"] = max(1, blend.get("size", 0) // SCALE)
            for f in (blend.get("include") or {}).values():
                f["size"] = max(1, f.get("size", 0) // SCALE)
    return files


def write(path, size, fill=b"x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        f.write(fill * size)


def build(lib, slugs, bp, layout="flat"):
    """Make a library at lib (removed first) with these assets fully downloaded: info.json, thumbnail, the 1K .blend
    (textures and models) and every file of every resolution. bp is the add-on's utils.bulk_plan module. layout is
    "flat" (<lib>/<slug>) or "typed" (<lib>/HDRIs|Textures|Models/<slug>). Returns {slug: asset folder}."""
    lib = Path(lib)
    assert lib.drive.upper() not in ("C:", "T:"), lib
    if lib.exists():
        shutil.rmtree(lib)
    lib.mkdir(parents=True)
    lst = bench_list()
    folders = {}
    subset = {}
    for slug in slugs:
        a = lst[slug]
        subset[slug] = a
        info = json.loads((BENCH / slug / "info.json").read_text())
        info["files"] = scale_files(info["files"])
        parent = lib / {0: "HDRIs", 1: "Textures", 2: "Models"}[a["type"]] if layout == "typed" else lib
        folder = folders[slug] = parent / slug
        folder.mkdir(parents=True)
        (folder / "info.json").write_text(json.dumps(info))
        write(folder / "thumbnail.webp", 50, b"t")
        for res, specs in bp.normalize_files(info["files"], a["type"], slug).items():
            for s in specs:
                write(folder / s.rel, s.size, res.encode()[:1] or b"x")
    (lib / "asset_list_cache.json").write_text(json.dumps(subset))
    return folders


def listing(root):
    """{relative path: size} of every file under root."""
    root = Path(root)
    return {p.relative_to(root).as_posix(): p.stat().st_size for p in root.rglob("*") if p.is_file()}
