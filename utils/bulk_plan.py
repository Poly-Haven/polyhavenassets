"""The planning core of Bulk Download and Bulk Delete. Pure Python (no bpy, no network).

It turns an asset's file list (the API's /files response, or the sizes cache's copy of it), what is on disk and the
chosen resolutions into the exact files and bytes to fetch or to delete. Paths come from utils/asset_paths.py, so both
library layouts work.

Vocabulary
  res key      "1k", "2k", ... "24k" as in the /files response (lowercase)
  res_files    {res key: [FileSpec]}, the normalized per-asset file list (normalize_files). The "1k" entry is the
               asset's base: for textures and models the 1K .blend plus the files it includes, for HDRIs the 1K .hdr
  choice       what the user toggled: "2K" "4K" "8K" "16K" "HIGHEST" "ABOVE_16K" (or an int number of K, or a res key)
"""

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from .asset_paths import asset_dir, find_asset_dir

SPARE_BYTES = 1024**3  # Kept free on top of what a download needs
PART_SUFFIX = ".part"
BASE_RES = "1k"

HIGHEST = "HIGHEST"
ABOVE_16K = "ABOVE_16K"

TYPE_FILTERS = {"HDRIS": 0, "TEXTURES": 1, "MODELS": 2}
TYPE_LABELS = {0: "HDRI", 1: "Texture", 2: "Model"}


@dataclass(frozen=True)
class FileSpec:
    rel: str  # path inside the asset folder, forward slashes ("textures/rock_diff_4k.jpg", "rock.blend")
    size: int
    url: str = ""  # empty when the spec came from the sizes cache
    md5: str = ""
    res: str = ""


# --- Resolutions ----------------------------------------------------------------------------------------------

_RES_RE = re.compile(r"^(\d+)k$")


def res_k(key):
    """"4k" -> 4. None when it is not a resolution key."""
    m = _RES_RE.match(str(key).lower())
    return int(m.group(1)) if m else None


def sort_res(keys):
    return sorted({str(k).lower() for k in keys if res_k(k) is not None}, key=res_k)


def _choice(choice):
    """A choice as HIGHEST, ABOVE_16K or a number of K."""
    if isinstance(choice, int):
        return choice
    text = str(choice).strip().upper()
    if text in (HIGHEST, ABOVE_16K):
        return text
    if text == "ABOVE 16K":
        return ABOVE_16K
    k = res_k(text)
    if k is None:
        raise ValueError(f"Unknown resolution choice {choice!r}")
    return k


def res_keys(files, type):
    """The resolution keys this asset can be fetched at, ascending ("1k", "2k", ..., "24k"). HDRIs only count a
    resolution that has an .hdr; textures and models one that has a .blend with its include list."""
    if not files:
        return []
    if type == 0:
        table = files.get("hdri") or {}
        return sort_res(k for k, v in table.items() if isinstance(v, dict) and (v.get("hdr") or {}).get("url"))
    table = files.get("blend") or {}
    return sort_res(
        k for k, v in table.items() if isinstance(v, dict) and isinstance((v.get("blend") or {}).get("include"), dict)
    )


@dataclass
class Resolved:
    keys: list  # the res keys to act on, ascending, never "1k" (1K is the base, not a bulk target)
    capped: bool  # some chosen resolution was above what the asset has and was replaced by a lower one
    max_key: str  # the asset's highest key ("" if it has none)


def resolve_resolutions(available, chosen, cap=True):
    """Map the chosen resolutions to this asset's actual keys.

    cap=True (download): each chosen R maps to R if the asset has it, else to the asset's highest key below R
    (capped); HIGHEST maps to the asset's largest key (never counts as capped); ABOVE_16K maps to every key above 16k.
    Duplicates merge. 1K is never returned, so an asset with only 1K resolves to nothing.
    cap=False (delete): only keys the asset really has, no substitution.
    """
    avail = sort_res(available)
    ks = {k: res_k(k) for k in avail}
    out = set()
    capped = False
    for c in {_choice(c) for c in chosen}:
        if c == HIGHEST:
            if cap and avail:
                out.add(avail[-1])
        elif c == ABOVE_16K:
            out.update(k for k in avail if ks[k] > 16)
        else:
            exact = f"{c}k"
            if exact in ks:
                out.add(exact)
            elif cap:
                below = [k for k in avail if ks[k] < c]
                if below:
                    out.add(below[-1])
                capped = True
    out.discard(BASE_RES)
    return Resolved(sort_res(out), capped, avail[-1] if avail else "")


# --- File lists -----------------------------------------------------------------------------------------------


def files_for_res(files, type, res):
    """The files a bulk download fetches (and a bulk delete removes) for one resolution.
    HDRI: the .hdr only, saved under the URL's file name (no EXR). Texture or model: every file the .blend of that
    resolution includes, at its key; not the .blend itself."""
    res = res.lower()
    if type == 0:
        info = ((files.get("hdri") or {}).get(res) or {}).get("hdr")
        if not info or not info.get("url"):
            return []
        return [FileSpec(Path(info["url"]).name, int(info.get("size", 0)), info["url"], info.get("md5", ""), res)]
    blend = ((files.get("blend") or {}).get(res) or {}).get("blend") or {}
    return [
        FileSpec(rel, int(f.get("size", 0)), f.get("url", ""), f.get("md5", ""), res)
        for rel, f in (blend.get("include") or {}).items()
    ]


def base_files(files, type, slug):
    """What Fetch puts on disk for an asset, apart from info.json and the thumbnail: the 1K files, plus for textures
    and models the 1K .blend (<slug>.blend, which Fetch downloads; an HDRI's .blend is built locally)."""
    specs = files_for_res(files, type, BASE_RES)
    if type != 0:
        blend = ((files.get("blend") or {}).get(BASE_RES) or {}).get("blend") or {}
        if blend.get("url"):
            specs.insert(
                0, FileSpec(f"{slug}.blend", int(blend.get("size", 0)), blend["url"], blend.get("md5", ""), BASE_RES)
            )
    return specs


def normalize_files(files, type, slug):
    """{res key: [FileSpec]} for every resolution of the asset, ready to be cached and planned from. The "1k" entry
    is base_files(). Returns {} when the asset has no usable file list."""
    out = {}
    for key in res_keys(files, type):
        out[key] = base_files(files, type, slug) if key == BASE_RES else files_for_res(files, type, key)
    return out


def res_files_to_cache(res_files):
    """The compact JSON form the sizes cache stores: {res: [[rel, bytes]]}."""
    return {res: [[s.rel, s.size] for s in specs] for res, specs in res_files.items()}


def res_files_from_cache(data):
    """The inverse of res_files_to_cache (urls and md5s are not in the cache, so they come back empty)."""
    return {res: [FileSpec(rel, int(size), res=res) for rel, size in rows] for res, rows in data.items()}


def as_res_files(files, type, slug=""):
    """Accept either a raw /files response or a normalized res_files dict."""
    if not files:
        return {}
    if all(isinstance(v, list) for v in files.values()):
        return files
    return normalize_files(files, type, slug)


# --- Disk -----------------------------------------------------------------------------------------------------


@dataclass
class ResScan:
    present: list = field(default_factory=list)  # FileSpecs on disk with exactly the listed size
    missing: list = field(default_factory=list)  # (FileSpec, bytes still to fetch)
    parts: list = field(default_factory=list)  # (FileSpec, size of its .part file) for every .part found
    wrong_size: list = field(default_factory=list)  # (FileSpec, size on disk): final files with another size
    present_bytes: int = 0
    missing_bytes: int = 0  # what a download would really fetch: full size, less a resumable .part's bytes
    complete: bool = False  # has files, and every one is present


def _listing(folder, specs):
    """{rel: size} of the files the specs name and their .part files, with one scandir per distinct folder."""
    folder = Path(folder)
    wanted = {}
    for s in specs:
        parent, _, name = s.rel.rpartition("/")
        wanted.setdefault(parent, set()).update((name, name + PART_SUFFIX))
    found = {}
    for parent, names in wanted.items():
        path = folder / parent if parent else folder
        try:
            with os.scandir(path) as it:
                for entry in it:
                    if entry.name in names and entry.is_file():
                        found[f"{parent}/{entry.name}" if parent else entry.name] = entry.stat().st_size
        except OSError:
            continue  # folder not there (yet)
    return found


def scan_asset(folder, files, type=None, res=None, slug=""):
    """What is on disk for an asset: {res key: ResScan}.

    files is the normalized res_files (or a raw /files response, which needs type). res limits the scan to those
    keys (default all, including "1k"). A file is present when it exists with exactly the listed size; no md5. A
    smaller .part is resumable, so only the rest counts as missing; a .part as big as or bigger than the file
    (stale) is not trusted and the whole file counts. folder may not exist.
    """
    res_files = as_res_files(files, type, slug)
    keys = [k for k in res_files if res is None or k in res]
    found = _listing(folder, [s for k in keys for s in res_files[k]])
    out = {}
    for key in keys:
        scan = ResScan()
        for s in res_files[key]:
            size = found.get(s.rel)
            part = found.get(s.rel + PART_SUFFIX)
            if part is not None:
                scan.parts.append((s, part))
            if size == s.size:
                scan.present.append(s)
                scan.present_bytes += s.size
                continue
            if size is not None:
                scan.wrong_size.append((s, size))
            remaining = s.size - part if part is not None and 0 <= part < s.size else s.size
            scan.missing.append((s, remaining))
            scan.missing_bytes += remaining
        scan.complete = bool(res_files[key]) and not scan.missing
        out[key] = scan
    return out


def asset_state(folder, files_hash=None):
    """Is this asset built, as update_asset() sees it: "ok", "missing" (no folder or info.json), "locked" (a v2
    early-access placeholder), "unreadable" (info.json will not parse) or "changed" (files_hash differs from the
    list's). Anything but "ok" means Fetch's build has to run first."""
    if folder is None:
        return "missing"
    info_fp = Path(folder) / "info.json"
    if not info_fp.exists():
        return "missing"
    try:
        with open(info_fp, "r") as f:
            info = json.load(f)
    except (OSError, ValueError):
        return "unreadable"
    if not isinstance(info, dict):
        return "unreadable"
    if info.get("locked"):
        return "locked"
    if files_hash is not None and info.get("files_hash") != files_hash:
        return "changed"
    return "ok"


# --- Plans ----------------------------------------------------------------------------------------------------


@dataclass
class Entry:
    """One asset as the planners see it."""

    slug: str
    type: int  # 0 HDRI, 1 texture, 2 model
    res_files: dict = None  # normalized file list; None or empty when the asset's sizes are unknown
    files_hash: str = None  # from the asset list, to detect changed assets


@dataclass
class PlannedFile:
    spec: FileSpec
    path: Path  # where it goes (or is)
    bytes: int  # to fetch (download plan) or to free (delete plan)
    part_bytes: int = 0  # download: resumable bytes already in the .part


@dataclass
class AssetPlan:
    slug: str
    type: int
    folder: Path = None
    state: str = "ok"  # asset_state(); download plans only
    needs_build: bool = False
    keys: list = field(default_factory=list)  # resolved res keys acted on
    capped: bool = False
    max_key: str = ""
    unknown: bool = False  # no file list: size unknown, left out of the totals
    files: list = field(default_factory=list)  # [PlannedFile]
    bytes: int = 0
    by_res: dict = field(default_factory=dict)  # res key -> bytes


@dataclass
class Plan:
    assets: list = field(default_factory=list)  # every asset given, in order
    bytes: int = 0
    file_count: int = 0
    asset_count: int = 0  # assets with something to do
    unknown_count: int = 0
    build_count: int = 0
    by_res: dict = field(default_factory=dict)  # res key -> bytes

    def with_work(self):
        return [a for a in self.assets if a.files]


def _finish(plan, ap):
    ap.bytes = sum(f.bytes for f in ap.files)
    plan.assets.append(ap)
    if ap.unknown:
        plan.unknown_count += 1
        return
    plan.bytes += ap.bytes
    plan.file_count += len(ap.files)
    if ap.files:
        plan.asset_count += 1
    if ap.needs_build:
        plan.build_count += 1
    for res, b in ap.by_res.items():
        plan.by_res[res] = plan.by_res.get(res, 0) + b


def plan_download(entries, chosen, lib_dir, layout=None):
    """The download plan for entries at the chosen resolutions.

    Per asset: built assets get only the files of their resolved keys that are not already there. Unfetched,
    locked, unreadable and changed assets also get their base (1K) files, as Fetch's build would; files already on
    disk with the right size are not counted. Only what would really be fetched is counted (a resumable .part counts
    for what remains). Assets without a file list are marked unknown and left out of the totals. The caller decides
    which assets are in (the selection, including rows hidden by filters).
    """
    lib_dir = Path(lib_dir)
    plan = Plan()
    for e in entries:
        existing = find_asset_dir(lib_dir, e.slug, e.type)
        folder = existing or asset_dir(lib_dir, e.slug, e.type, layout)
        state = asset_state(existing, e.files_hash)
        ap = AssetPlan(e.slug, e.type, folder, state, needs_build=state != "ok")
        if not e.res_files:
            ap.unknown = True
            _finish(plan, ap)
            continue
        resolved = resolve_resolutions(e.res_files.keys(), chosen)
        ap.keys, ap.capped, ap.max_key = resolved.keys, resolved.capped, resolved.max_key
        wanted = ([BASE_RES] if ap.needs_build and BASE_RES in e.res_files else []) + resolved.keys
        seen = set()
        for res, scan in scan_asset(folder, e.res_files, res=wanted).items():
            parts = {s.rel: size for s, size in scan.parts}
            for spec, remaining in scan.missing:
                if spec.rel in seen:
                    continue
                seen.add(spec.rel)
                part = parts.get(spec.rel, 0) if remaining < spec.size else 0
                ap.files.append(PlannedFile(spec, folder / spec.rel, remaining, part))
                ap.by_res[res] = ap.by_res.get(res, 0) + remaining
        _finish(plan, ap)
    return plan


def protected_rels(e):
    """Paths that no delete may touch: the asset's 1K files and .blend, info.json and the thumbnail. Compared
    case-insensitively, since libraries also live on case-insensitive file systems."""
    rels = {"info.json", "thumbnail.webp", f"{e.slug}.blend"}
    rels.update(s.rel for s in (e.res_files or {}).get(BASE_RES, []))
    return {r.lower() for r in rels}


def plan_delete(entries, chosen, lib_dir):
    """The delete plan: for each asset already in the library, the files of the chosen resolutions that exist on disk
    (whatever their size) plus their .part leftovers. bytes are what is really on disk, so they are what is freed.

    Never 1K (not a valid delete target), the .blend, info.json or the thumbnail; a path shared with any of those is
    never listed, even if a resolution's file list claims it. Assets not in the library, and assets without a file
    list, have nothing to delete. Choices are never capped: an asset without the resolution is left alone.
    """
    lib_dir = Path(lib_dir)
    plan = Plan()
    for e in entries:
        folder = find_asset_dir(lib_dir, e.slug, e.type)
        ap = AssetPlan(e.slug, e.type, folder)
        if folder is None or not e.res_files:
            _finish(plan, ap)
            continue
        resolved = resolve_resolutions(e.res_files.keys(), chosen, cap=False)
        ap.keys, ap.max_key = resolved.keys, resolved.max_key
        protected = protected_rels(e)
        specs = [s for k in resolved.keys for s in e.res_files[k] if s.rel.lower() not in protected]
        listing = _listing(folder, specs)
        seen = set()
        for s in specs:
            if s.rel in seen:
                continue
            seen.add(s.rel)
            for rel in (s.rel, s.rel + PART_SUFFIX):
                size = listing.get(rel)
                if size is None:
                    continue
                ap.files.append(PlannedFile(s, folder / rel, size))
                ap.by_res[s.res] = ap.by_res.get(s.res, 0) + size
        _finish(plan, ap)
    return plan


# --- Disk space -----------------------------------------------------------------------------------------------


def space_needed(bytes_to_download):
    """The one disk-space rule: a download needs its bytes plus 1 GiB spare free. The summary, the warning and
    execute() all use this and refuse when shutil.disk_usage(lib).free is below it."""
    return int(bytes_to_download) + SPARE_BYTES


def enough_space(free_bytes, bytes_to_download):
    return free_bytes >= space_needed(bytes_to_download)


def format_bytes(n):
    """"37.6 GB", "92.4 MB", "1.21 TB", "0 B": units of 1024, so the 1 GiB spare reads "1 GB". Used for every
    figure the dialogs show, so the summary and the warning cannot disagree."""
    n = max(0, int(n))
    if n < 1024:
        return f"{n} B"
    value = float(n)
    unit = "KB"
    for unit in ("KB", "MB", "GB", "TB"):
        value /= 1024
        if value < 1024:
            break
    if unit == "TB":
        return f"{value:.2f} TB"
    text = f"{value:.1f}"
    return (text[:-2] if text.endswith(".0") else text) + f" {unit}"


# --- Filters and sorting --------------------------------------------------------------------------------------


def matches_filters(slug, asset, filters, catalog_ids=None, asset_catalog=None, complete=False):
    """Does this asset (a dict from the asset list) pass the dialog's filters?

    filters: {"type": "ALL"|"HDRIS"|"TEXTURES"|"MODELS", "catalog": "ALL" or a catalog id, "search": str,
    "hide_complete": bool}. catalog_ids is the set from catalog_match.catalog_descendants(filters["catalog"]) and
    asset_catalog the asset's own catalog id (catalog_for), both worked out once by the caller. Search is
    case-insensitive over the name, slug and tags, and every word has to match. complete says nothing is left to
    do for this asset; it only matters with hide_complete.
    """
    wanted_type = TYPE_FILTERS.get(filters.get("type", "ALL"))
    if wanted_type is not None and asset.get("type") != wanted_type:
        return False
    catalog = filters.get("catalog", "ALL")
    if catalog not in (None, "", "ALL") and (catalog_ids is None or asset_catalog not in catalog_ids):
        return False
    words = (filters.get("search") or "").lower().split()
    if words:
        haystack = " ".join([slug, asset.get("name") or "", *(asset.get("tags") or [])]).lower()
        if not all(w in haystack for w in words):
            return False
    if filters.get("hide_complete") and complete:
        return False
    return True


SORT_FIELDS = ("NAME", "TYPE", "MAX", "ON_DISK", "DATE", "SIZE")


def sort_key(slug, asset, by="NAME", extras=None):
    """A sortable key for one asset; ties break on the name, then the slug. extras holds what the list computed:
    "on_disk" (iterable of complete res keys; sorts by how many, then the largest) and "bytes" (to download, or to
    free; None counts as unknown and sorts lowest)."""
    extras = extras or {}
    name = (asset.get("name") or slug).casefold()
    if by == "TYPE":
        primary = asset.get("type", 0)
    elif by == "MAX":
        primary = max(asset.get("max_resolution") or [0])
    elif by == "ON_DISK":
        keys = sort_res(extras.get("on_disk") or [])
        primary = (len(keys), res_k(keys[-1]) if keys else 0)
    elif by == "DATE":
        primary = asset.get("date_published", 0)
    elif by == "SIZE":
        b = extras.get("bytes")
        primary = -1 if b is None else b
    else:
        primary = name
    return (primary, name, slug)
