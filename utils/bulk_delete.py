"""The engine of Bulk Delete as plain code for background threads. No bpy, no network.

  run_scan      what is in the library: sizes from the sizes cache, else the asset's own info.json (never the network),
                and per resolution the bytes a delete would free. With no asset list given it lists the library itself:
                every folder that holds an info.json (a built asset), in either layout, described by that info.json
  make_plan     the files a delete of the chosen resolutions of the chosen assets would remove, from what is on disk now
  run_delete    the delete itself: re-plans each asset from disk, removes only files that are in the plan the user
                confirmed AND in the fresh plan, re-verifying every path right before removing it

Only resolution files above 1K (and their .part leftovers) are ever listed (utils/bulk_plan.plan_delete). Nothing else
is removed: no whole assets, no 1K files, no .blend, no info.json or thumbnail, and no empty folders are cleaned up.
Per-file failures (locked or read-only files) are collected and never stop the run.
"""

import json
import logging
import os
import stat
from dataclasses import dataclass, field
from pathlib import Path

from . import sizes_cache
from .asset_paths import TYPE_FOLDERS, find_asset_dir
from .bulk_plan import BASE_RES, Entry, inside, normalize_files, plan_delete, protected_rels, res_k, safe_rel, scan_asset
from .bulk_prepare import DiskRes, PrepareState, _from_info, _pool

log = logging.getLogger(__name__)

DISK_WORKERS = 8


def valid_slug(slug):
    """A slug that is one plain path component. Slugs come from the asset list, which can be tampered with."""
    return isinstance(slug, str) and safe_rel(slug) is not None and "/" not in slug


def asset_folder_ok(lib_dir, folder):
    return folder is not None and inside(lib_dir, folder)


# --- Scan -----------------------------------------------------------------------------------------------------


@dataclass
class ScanResult:
    entries: list = field(default_factory=list)  # Entry for every built asset (res_files None = sizes unknown)
    disk: dict = field(default_factory=dict)  # slug -> {res key: DiskRes (present_bytes = bytes a delete frees)}
    assets: dict = field(default_factory=dict)  # slug -> asset dict, built assets only
    unknown: list = field(default_factory=list)  # slugs without usable sizes
    skipped: int = 0  # not built, locked, or an unsafe slug / folder


def list_built(lib_dir):
    """{slug: (folder, type from the folder it sits in or None)} of every folder in the library that holds an info.json,
    in both layouts (assets loose in the root, assets in HDRIs/ Textures/ Models/). A slug in both layouts resolves to the
    folder find_asset_dir returns for it, the one planning and deleting act on, so the scan and the delete agree."""
    lib_dir = Path(lib_dir)
    found = {}
    type_of = {name: t for t, name in TYPE_FOLDERS.items()}

    def look(parent, type_):
        try:
            with os.scandir(parent) as it:
                for entry in it:
                    if entry.is_dir() and (parent != lib_dir or entry.name not in type_of):
                        folder = Path(entry.path)
                        if (folder / "info.json").is_file():
                            found.setdefault(entry.name, []).append((folder, type_))
        except OSError:
            pass

    look(lib_dir, None)
    for name, t in type_of.items():
        look(lib_dir / name, t)
    return {slug: _same_as_find_asset_dir(lib_dir, slug, copies) for slug, copies in found.items()}


def _same_as_find_asset_dir(lib_dir, slug, copies):
    """The copy of a slug the plan acts on: the scan takes a copy's type from its info.json (or its folder), and the plan
    then asks find_asset_dir for that type. The first copy that find_asset_dir would return for its own type wins."""
    if len(copies) == 1:
        return copies[0]
    for folder, folder_type in sorted(copies, key=lambda c: c[1] is None):
        info = _info_of(folder)
        type_ = info.get("type") if info else None
        if not isinstance(type_, int) or isinstance(type_, bool):
            type_ = 0 if info and "hdri" in (info.get("files") or {}) else folder_type
        if find_asset_dir(lib_dir, slug, type_) == folder:
            return folder, folder_type
    return sorted(copies, key=lambda c: c[1] is None)[0]


def _info_of(folder):
    """The asset's info.json as a dict, or None (unreadable, or not an object)."""
    try:
        with open(Path(folder) / "info.json", "r", encoding="utf-8") as f:
            info = json.load(f)
    except (OSError, ValueError):
        return None
    return info if isinstance(info, dict) else None


def run_scan(lib_dir, assets=None, state=None):
    """Scan the built assets in the library at lib_dir. Returns a ScanResult, or None when cancelled. Read-only: it
    writes nothing.

    assets is {slug: asset dict} to look at (tests, and the asset list when there is one). With assets=None the library
    lists itself: every folder with an info.json (list_built), the asset's data being that info.json. That is what the
    Scan button does: the cached asset list holds whatever Fetch last asked for (one type, say), not what is on disk."""
    lib_dir = Path(lib_dir)
    state = state or PrepareState()
    from_disk = assets is None
    dirs = list_built(lib_dir) if from_disk else {}
    slugs = list(dirs) if from_disk else list(assets)
    cache = sizes_cache.load(lib_dir)

    def check(slug):
        if state.cancelled:
            return None
        info = None
        if from_disk:
            folder, folder_type = dirs[slug]
            info = _info_of(folder)
            if info is None or info.get("locked") or not valid_slug(slug):
                return "skip"
            type_ = info.get("type")
            if not isinstance(type_, int) or isinstance(type_, bool):
                type_ = 0 if "hdri" in (info.get("files") or {}) else folder_type
            if type_ not in TYPE_FOLDERS:
                return "skip"
            a = {k: v for k, v in info.items() if k != "files"}
            a["type"] = type_
        else:
            a = assets[slug]
            if not valid_slug(slug) or not isinstance(a, dict):
                return "skip"
            type_ = a.get("type")
            folder = find_asset_dir(lib_dir, slug, type_)
        if not asset_folder_ok(lib_dir, folder):
            return "skip"
        res_files = None
        if slug in cache:
            res_files = sizes_cache.entry_res_files(cache[slug], a.get("files_hash"), type_)
        if not res_files:
            if from_disk:
                try:
                    res_files = normalize_files(info["files"], type_, slug) or None
                except (KeyError, TypeError, AttributeError):
                    res_files = None
            else:
                res_files = _from_info(folder, a.get("files_hash"), type_, slug)
        e = Entry(slug, type_, res_files or None, a.get("files_hash"))
        if not res_files:
            return e, {}, a
        scans = scan_asset(folder, res_files)
        keys = [res_k(k) for k in res_files if k != BASE_RES and res_k(k) is not None]
        ap = plan_delete([e], keys, lib_dir).assets[0]
        freed, count = ap.by_res, {}
        for pf in ap.files:
            count[pf.spec.res] = count.get(pf.spec.res, 0) + 1
        return e, {r: DiskRes(freed.get(r, 0), s.missing_bytes, s.complete, count.get(r, 0)) for r, s in scans.items()}, a

    found = {}
    if not _pool(state, slugs, check, DISK_WORKERS, lambda slug, out: found.__setitem__(slug, out), "Scanning library"):
        return None
    result = ScanResult()
    for slug in slugs:  # list order, whatever order the workers finished in
        out = found.get(slug)
        if not out or out == "skip":
            result.skipped += 1
            continue
        entry, disk, a = out
        result.entries.append(entry)
        result.assets[slug] = a
        result.disk[slug] = disk
        if entry.res_files is None:
            result.unknown.append(slug)
    return result


# --- Plan -----------------------------------------------------------------------------------------------------


@dataclass
class DeletePlan:
    files: dict = field(default_factory=dict)  # slug -> {rel: bytes}: what the user is shown and confirms
    bytes: int = 0
    file_count: int = 0
    asset_count: int = 0
    by_res: dict = field(default_factory=dict)
    paths: set = field(default_factory=set)  # normcased real paths, to match against the open file's images
    unsafe: int = 0


def plan_one(entry, chosen, lib_dir):
    """plan_delete for one asset with the slug and folder checked: an AssetPlan, or None when they are not safe."""
    if not valid_slug(entry.slug):
        return None
    ap = plan_delete([entry], chosen, lib_dir).assets[0]
    if ap.folder is not None and not asset_folder_ok(lib_dir, ap.folder):
        return None
    return ap


def _rel(ap, pf):
    """Path of a planned file relative to its asset folder, forward slashes (a .part keeps its suffix)."""
    return pf.path.relative_to(ap.folder).as_posix()


def make_plan(entries, chosen, lib_dir, state=None):
    """The DeletePlan for these entries and chosen resolutions, from the disk as it is now. None if cancelled."""
    lib_dir = Path(lib_dir)
    state = state or PrepareState()
    plan = DeletePlan()
    state.total = len(entries)
    for i, e in enumerate(entries):
        if state.cancelled:
            return None
        ap = plan_one(e, chosen, lib_dir)
        state.done = i + 1
        state.text = f"Checking files to delete {i + 1}/{len(entries)}"
        if ap is None:
            plan.unsafe += 1
            continue
        plan.unsafe += ap.unsafe
        if not ap.files:
            continue
        plan.files[e.slug] = {_rel(ap, pf): pf.bytes for pf in ap.files}
        plan.asset_count += 1
        for pf in ap.files:
            plan.paths.add(os.path.normcase(os.path.realpath(pf.path)))
            plan.by_res[pf.spec.res] = plan.by_res.get(pf.spec.res, 0) + pf.bytes
        plan.bytes += ap.bytes
        plan.file_count += len(ap.files)
    return plan


# --- Delete ---------------------------------------------------------------------------------------------------


@dataclass
class DeleteResult:
    deleted: int = 0
    freed: int = 0  # bytes of the files actually removed, measured just before each removal
    failures: list = field(default_factory=list)  # (slug, rel, message)
    gone: int = 0  # confirmed but already missing at execution time
    unconfirmed: int = 0  # in the fresh plan but not in the confirmed one: never touched
    refused: int = 0  # failed the last-moment checks (not a regular file, outside the folder, protected)
    assets: int = 0
    failed_slugs: set = field(default_factory=set)
    cancelled: bool = False


def run_delete(entries, chosen, lib_dir, confirmed, state=None, remove=os.remove):
    """Delete the confirmed files (DeletePlan.files). Each asset is re-planned from disk first, and a file is removed
    only when it is in both plans. Cancel is checked before every file. `remove` is injectable for tests."""
    lib_dir = Path(lib_dir)
    state = state or PrepareState()
    res = DeleteResult()
    state.total = len(entries)
    for i, e in enumerate(entries):
        if state.cancelled:
            break
        state.done = i
        state.text = f"Deleting files {i + 1}/{len(entries)}"
        want = confirmed.get(e.slug)
        if not want:
            continue
        ap = plan_one(e, chosen, lib_dir)
        if ap is None or ap.folder is None:
            res.gone += len(want)
            continue
        fresh = {_rel(ap, pf) for pf in ap.files}
        res.unconfirmed += sum(1 for rel in fresh if rel not in want)
        protected = protected_rels(e, ap.keys)
        touched = False
        for rel in want:
            if state.cancelled:
                break
            if rel not in fresh:
                res.gone += 1
                continue
            path = ap.folder / rel
            if not _verify(ap.folder, rel, path, protected):
                res.refused += 1
                continue
            try:
                size = os.lstat(path).st_size
                remove(path)
            except FileNotFoundError:
                res.gone += 1
            except OSError as ex:
                res.failures.append((e.slug, rel, f"{type(ex).__name__}: {ex.strerror or ex}"))
                res.failed_slugs.add(e.slug)
            else:
                res.deleted += 1
                res.freed += size
                touched = True
        res.assets += touched
    res.cancelled = state.cancelled
    state.done = len(entries)
    return res


def _verify(folder, rel, path, protected):
    """The last look before removing: a safe name, not protected, a regular file (not a link) that lies inside the
    asset folder once its folders are resolved."""
    base = rel[: -len(".part")] if rel.endswith(".part") else rel
    if not safe_rel(rel) or rel.lower() in protected or base.lower() in protected:
        return False
    try:
        mode = os.lstat(path).st_mode
    except OSError:
        return True  # gone: the caller counts it
    return stat.S_ISREG(mode) and inside(folder, path)
