r"""Data for the Bulk Download list tests: a small synthetic library with exactly known sizes, and the full-size library
of real asset-list and sizes-cache files (env PHA_TEST_SIZES, default E:\pha_tests\sizes_bench\lib). Pure Python."""

import gzip
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

SIZES_LIB = Path(os.environ.get("PHA_TEST_SIZES", r"E:\pha_tests\sizes_bench\lib"))


class Disk:
    """Stands in for bulk_prepare.DiskRes."""

    def __init__(self, present_bytes=0, missing_bytes=0, complete=False):
        self.present_bytes, self.missing_bytes, self.complete = present_bytes, missing_bytes, complete


def res_total(res_files, res):
    return sum(s.size for s in res_files[res])


def disk_for(res_files, present):
    """{res: Disk} for a built asset whose resolutions in `present` are complete and the others entirely missing."""
    return {
        r: Disk(res_total(res_files, r), 0, True) if r in present else Disk(0, res_total(res_files, r), False)
        for r in res_files
    }


def tex_files(slug, max_k):
    """Two maps per resolution: 10*k and 20*k bytes; the 1k .blend is 1000 bytes."""
    keys = [k for k in (1, 2, 4, 8, 16, 24) if k <= max_k]
    return {
        "blend": {
            f"{k}k": {
                "blend": {
                    "size": 1000,
                    "md5": "b",
                    "url": f"https://x.test/{slug}_{k}k.blend",
                    "include": {
                        f"textures/{slug}_{n}_{k}k.jpg": {"size": s, "md5": n, "url": f"https://x.test/{slug}_{n}_{k}k.jpg"}
                        for n, s in (("diff", 10 * k), ("rough", 20 * k))
                    },
                }
            }
            for k in keys
        }
    }


def hdri_files(slug, max_k):
    keys = [k for k in (1, 2, 4, 8, 16, 24) if k <= max_k]
    return {"hdri": {f"{k}k": {"hdr": {"size": 100 * k, "md5": "h", "url": f"https://x.test/{slug}_{k}k.hdr"}} for k in keys}}


# slug: (type, max_k, categories, name, date_published, tags, built resolutions or None for not fetched)
SYNTH = {
    "sky_a": (0, 16, ["outdoor", "nature", "midday"], "Aarfontein Dawn", 1700000000, ["sunny"], ["1k"]),
    "sky_b": (0, 4, ["indoor", "studio"], "Studio Zeta", 1600000000, ["bright", "clean"], None),
    "sky_c": (0, 24, ["outdoor", "nature", "midday"], "Abandoned Zoo", 1500000000, ["ruin"], ["1k", "4k"]),
    "rock_a": (1, 8, ["terrain", "rock"], "Rock Alpha", 1650000000, ["stone", "rough"], ["1k"]),
    "rock_b": (1, 16, ["rock"], "rock beta", 1550000000, ["stone"], ["1k", "4k"]),
    "wood_c": (1, 2, ["wood"], "Wood Gamma", 1720000000, ["planks"], ["1k"]),
    "chair_a": (2, 4, ["furniture", "seating"], "Chair Alpha", 1680000000, ["wood", "seat"], ["1k"]),
    "chair_b": (2, 8, ["furniture", "seating"], "Chair Beta", 1690000000, ["metal"], None),
    "lamp_m": (2, None, ["lighting"], "Lamp Mu", 1710000000, ["light"], None),  # sizes unknown
}


def synth(bp):
    """(assets, entries, disk) of the synthetic library, in the dict's order. bp is the add-on's bulk_plan module."""
    assets, entries, disk = {}, [], {}
    for slug, (type_, max_k, cats, name, date, tags, built) in SYNTH.items():
        assets[slug] = {
            "name": name,
            "type": type_,
            "categories": cats,
            "tags": tags,
            "date_published": date,
            "max_resolution": [(max_k or 4) * 1024] * 2,
            "files_hash": "h_" + slug,
        }
        if max_k is None:
            entries.append(bp.Entry(slug, type_, None, "h_" + slug))
            continue
        files = hdri_files(slug, max_k) if type_ == 0 else tex_files(slug, max_k)
        rf = bp.normalize_files(files, type_, slug)
        entries.append(bp.Entry(slug, type_, rf, "h_" + slug))
        if built is not None:
            disk[slug] = disk_for(rf, built)
    return assets, entries, disk


def real(bp):
    """(assets, entries, disk) of the full library from the saved asset list and sizes cache, or None when absent. The
    disk is synthesized from the slug's hash: about a quarter not fetched, most with 1K only, a few with more."""
    import zlib

    lst, cache = SIZES_LIB / "asset_list_cache.json", SIZES_LIB / ".pha_sizes_cache.json.gz"
    if not lst.exists() or not cache.exists():
        return None
    assets = json.loads(lst.read_text())
    with gzip.open(cache, "rb") as f:
        raw = json.loads(f.read().decode("utf-8"))
    cached = raw.get("assets", raw) if isinstance(raw, dict) else {}
    entries, disk = [], {}
    for slug, a in assets.items():
        c = cached.get(slug)
        rf = bp.res_files_from_cache(c["r"]) if c and c.get("h") == a.get("files_hash") else None
        entries.append(bp.Entry(slug, a["type"], rf or None, a.get("files_hash")))
        h = zlib.crc32(slug.encode()) % 100
        if not rf or h < 25:
            continue
        built = ["1k"] if h < 70 else ["1k", "2k"] if h < 80 else ["1k", "4k"] if h < 90 else [k for k in rf if res_k(k) <= 8]
        disk[slug] = disk_for(rf, built)
    return assets, entries, disk


def res_k(key):
    return int(key[:-1])
