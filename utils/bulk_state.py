"""State of the Bulk Download / Bulk Delete asset list: the property groups and everything the list computes from them.

What lives where
  RNA (what Blender stores and the user toggles)   PHABulkItem: name, slug, selected.
                                                   PHABulkState: the resolutions, filters, sort and the item collection.
  Python (module level, one BulkData per state)     everything the rows show or the filters and sorts use: sizes per
                                                   resolution, what is on disk, search text, catalog, date. The UIList
                                                   gets the item's index in draw_item, so it looks its row up there.

Nothing heavy runs per redraw. The per-row labels and byte counts are worked out in fill() and again only when the
resolutions change (recompute_display()); filter results and sort orders are cached under a key made of what they depend
on, so a redraw caused by a hover is a dictionary lookup. The summary reads the selection with one foreach_get.

The state sits on the WindowManager (wm.pha_props.bulk_download / bulk_delete, attached by ui/UL_bulk_assets.register()),
never on an operator (operator properties are copied and remembered) and never in preferences (those are saved).
"""

import contextlib
import gc
import time

import bpy

from . import catalog_match
from .bulk_plan import TYPE_FILTERS, TYPE_LABELS, format_bytes, matches_filters, resolve_resolutions, sort_key, sort_res

FLT_ITEM = 1 << 30  # UIList.bitflag_filter_item: the flag that says "show this row"
MODES = ("DOWNLOAD", "DELETE")
DEFAULT_RESOLUTIONS = {"4K"}
CACHE_LIMIT = 48  # filter results kept per mode (one per distinct filter state; a typed search adds one per letter)

RES_HELP = "Choose this resolution. An asset that does not have it takes its highest below it"
DELETE_HELP = "Delete this resolution's files from the selected assets that have it. 1K files are always kept"
DELETE_ITEMS = [
    ("2K", "2K", DELETE_HELP, 1),
    ("4K", "4K", DELETE_HELP, 2),
    ("8K", "8K", DELETE_HELP, 4),
    ("16K", "16K", DELETE_HELP, 8),
    ("ABOVE_16K", "Above 16K", "Delete every resolution above 16K (20K, 24K and up) from the selected assets that have one", 16),
]
RESOLUTION_ITEMS = [
    ("2K", "2K", RES_HELP, 1),
    ("4K", "4K", RES_HELP, 2),
    ("8K", "8K", RES_HELP, 4),
    ("16K", "16K", RES_HELP, 8),
    ("HIGHEST", "Highest", "Download the highest resolution each selected asset has", 16),
]
TYPE_ITEMS = [
    ("ALL", "All", "Every type"),
    ("HDRIS", "HDRIs", "Only HDRIs"),
    ("TEXTURES", "Textures", "Only textures"),
    ("MODELS", "Models", "Only models"),
]
SORT_ITEMS = [
    ("NAME", "Name", "Sort by name"),
    ("TYPE", "Type", "Sort by type"),
    ("MAX", "Max", "Sort by the highest resolution"),
    ("ON_DISK", "On disk", "Sort by what is already downloaded"),
    ("DATE", "Published", "Sort by publish date"),
    ("SIZE", "To download", "Sort by the size still to download"),
]


@contextlib.contextmanager
def _no_gc():
    """Building thousands of small objects at once can trigger a full garbage collection of Blender's whole Python heap
    (20 to 30 ms, seen on a sort click). These builds create no cycles, so the collector waits until they are done."""
    was = gc.isenabled()
    gc.disable()
    try:
        yield
    finally:
        if was:
            gc.enable()


# --- Python-side data -----------------------------------------------------------------------------------------


class BulkData:
    """Everything the list needs per row, as parallel lists indexed like the items collection."""

    def __init__(self, mode, entries, assets, disk, catalogs):
        self.mode = mode
        self.entries = list(entries)
        n = self.n = len(self.entries)
        self.slugs = [e.slug for e in self.entries]
        self.assets = [assets.get(e.slug) or {} for e in self.entries]
        self.types = [e.type if e.type is not None else a.get("type", 0) for e, a in zip(self.entries, self.assets)]
        disk = disk or {}
        self.disk = [disk.get(s) or {} for s in self.slugs]  # {res key: object with missing_bytes, present_bytes, complete}
        self.built = [bool(d) for d in self.disk]
        self.avail = [tuple(sort_res(e.res_files)) if e.res_files else () for e in self.entries]
        self.on_disk = [tuple(sort_res(r for r, x in d.items() if x.complete)) for d in self.disk]
        self.on_disk_label = [_on_disk_label(b, o) for b, o in zip(self.built, self.on_disk)]
        self.type_label = [TYPE_LABELS.get(t, "") for t in self.types]
        self.date_label = [_date_label(a.get("date_published")) for a in self.assets]
        memo = {}
        self.catalog = []
        for a, t in zip(self.assets, self.types):
            cats = tuple(a.get("categories") or ())
            if (t, cats) not in memo:
                try:
                    memo[(t, cats)] = catalog_match.catalog_for(t, [c.lower() for c in cats], catalogs)
                except (KeyError, ValueError):
                    memo[(t, cats)] = None
            self.catalog.append(memo[(t, cats)])
        self._totals = {}  # (row, res key) -> bytes of the whole resolution, worked out when first needed
        self.catalogs = catalogs
        # Derived from the chosen resolutions (recompute)
        self.res_version = 0
        self.bytes = [0] * n  # -1 unknown
        self.files = [0] * n  # delete: how many files the chosen resolutions would remove
        self.complete = [False] * n
        self.max_label = [""] * n
        self.bytes_label = [""] * n
        self.chosen = ()
        # Caches
        self.filter_cache = {}
        self.rank_cache = {}
        self.desc_cache = {}
        self.descendants = {}

    def total(self, i, res):
        """Bytes of every file of one resolution (all of them, whatever is on disk)."""
        key = (i, res)
        t = self._totals.get(key)
        if t is None:
            t = self._totals[key] = sum(s.size for s in (self.entries[i].res_files or {}).get(res, ()))
        return t

    def recompute(self, chosen):
        with _no_gc():
            self._recompute(chosen)

    def _recompute(self, chosen):
        """The per-row labels and byte counts for these resolutions (a set of "2K".."16K"/"HIGHEST")."""
        chosen = tuple(sorted(chosen))
        self.chosen = chosen
        self.res_version += 1
        self.rank_cache.pop(("SIZE", self.res_version - 1), None)
        self.desc_cache.pop(("SIZE", self.res_version - 1), None)
        delete = self.mode == "DELETE"
        memo = {}
        for i in range(self.n):
            avail = self.avail[i]
            if not avail:  # sizes unknown
                self.bytes[i] = -1
                self.files[i] = 0
                self.complete[i] = False
                self.bytes_label[i] = "?"
                self.max_label[i] = _px_label(self.assets[i])
                continue
            resolved = memo.get(avail)
            if resolved is None:
                resolved = memo[avail] = resolve_resolutions(avail, chosen, cap=not delete)
            disk = self.disk[i]
            if delete:
                total = sum(disk[r].present_bytes for r in resolved.keys if r in disk)
                self.files[i] = sum(getattr(disk[r], "files", 0) for r in resolved.keys if r in disk)
            elif self.built[i]:
                total = sum(disk[r].missing_bytes if r in disk else self.total(i, r) for r in resolved.keys)
                if self.entries[i].needs_build and "1k" in disk:
                    total += disk["1k"].missing_bytes  # a changed or locked asset is rebuilt first: the job fetches its 1K files too
            else:
                # Not fetched: Fetch's build comes first and brings the 1K files
                total = self.total(i, "1k") + sum(self.total(i, r) for r in resolved.keys)
            self.bytes[i] = total
            # Delete with nothing chosen: no row is "complete" (it would hide them all); every row just frees nothing
            self.complete[i] = total == 0 and (bool(chosen) if delete else self.built[i])
            self.bytes_label[i] = format_bytes(total) if total else ""
            label = resolved.max_key.upper()
            self.max_label[i] = f"{label} (max)" if resolved.capped and not delete else label

    # -- Filter and sort ----------------------------------------------------------------------------------------

    def filter_result(self, state):
        """(flags, matching indices) for the current filters, cached. flags[i] is FLT_ITEM when row i passes."""
        with _no_gc():
            return self._filter_result(state)

    def _filter_result(self, state):
        key = (state.type_filter, state.catalog_filter, state.search, state.hide_complete, self.res_version)
        hit = self.filter_cache.get(key)
        if hit is not None:
            return hit
        filters = {
            "type": state.type_filter,
            "catalog": state.catalog_filter,
            "search": state.search,
            "hide_complete": state.hide_complete,
        }
        wanted = state.catalog_filter
        ids = None
        if wanted not in ("ALL", "", None):
            ids = self.descendants.get(wanted)
            if ids is None:
                ids = self.descendants[wanted] = catalog_match.catalog_descendants(wanted, self.catalogs)
        flags = [0] * self.n
        matching = []
        slugs, assets, catalog, complete = self.slugs, self.assets, self.catalog, self.complete
        for i in range(self.n):
            if matches_filters(slugs[i], assets[i], filters, ids, catalog[i], complete[i]):
                flags[i] = FLT_ITEM
                matching.append(i)
        if len(self.filter_cache) >= CACHE_LIMIT:
            self.filter_cache.clear()
        hit = self.filter_cache[key] = (flags, matching)
        return hit

    def order(self, by, reverse):
        """flt_neworder for the UIList: order[i] is the position of row i. Computed over every row, once per sort
        field (and per resolution choice for SIZE), so the filters never need it again; descending is derived."""
        with _no_gc():
            return self._order(by, reverse)

    def _order(self, by, reverse):
        key = (by, self.res_version if by == "SIZE" else 0)
        asc = self.rank_cache.get(key)
        if asc is None:
            keys = []
            if by == "ON_DISK":
                # The engine sorts the resolution keys on every call (a regex each); most assets share one of a few
                # combinations, so ask it once per combination and build the key tuple from that
                memo = {}
                for i in range(self.n):
                    have = self.on_disk[i]
                    if have not in memo:
                        memo[have] = sort_key("", {}, by, {"on_disk": have})[0]
                    slug = self.slugs[i]
                    keys.append((memo[have], (self.assets[i].get("name") or slug).casefold(), slug))
            else:
                extras = {}
                for i in range(self.n):
                    extras["bytes"] = None if self.bytes[i] < 0 else self.bytes[i]
                    keys.append(sort_key(self.slugs[i], self.assets[i], by, extras))
            asc = [0] * self.n
            for pos, i in enumerate(sorted(range(self.n), key=keys.__getitem__)):
                asc[i] = pos
            self.rank_cache[key] = asc
        if not reverse:
            return asc
        desc = self.desc_cache.get(key)
        if desc is None:
            top = self.n - 1
            desc = self.desc_cache[key] = [top - r for r in asc]
        return desc


def _px_label(asset):
    """"4K" for an asset without a file list, from the asset list's max_resolution in pixels."""
    px = max(asset.get("max_resolution") or [0])
    return f"{round(px / 1024)}K" if px else ""


def _date_label(stamp):
    try:
        return time.strftime("%Y-%m-%d", time.gmtime(int(stamp)))
    except (TypeError, ValueError, OverflowError, OSError):
        return ""


def _on_disk_label(built, complete_keys):
    if not built:
        return "Not fetched"
    return ", ".join(k.upper() for k in complete_keys) if complete_keys else "Incomplete"


_data = {}  # the state's address -> BulkData (download and delete each have their own state)


def get_data(state):
    """The BulkData behind a state, or None when it has not been filled (or no longer matches its items)."""
    d = _data.get(state.as_pointer())
    return d if d is not None and d.n == len(state.items) else None


# --- Property groups ------------------------------------------------------------------------------------------


_RES_BOOLS = (("2K", "res_2k"), ("4K", "res_4k"), ("8K", "res_8k"), ("16K", "res_16k"), ("HIGHEST", "res_highest"))
_batch = []  # non-empty while resolutions is being set: the toggles' callbacks wait for the one recompute at the end


_DEL_BOOLS = (("2K", "del_2k"), ("4K", "del_4k"), ("8K", "del_8k"), ("16K", "del_16k"), ("ABOVE_16K", "del_above_16k"))


def _on_del_toggle(self, context):
    """Bulk Delete's toggles: nothing chosen is allowed (and the start), and then nothing can be deleted."""
    if not _batch:
        recompute_display(self)


def _get_delete_resolutions(self):
    return sum(bit for (_k, _n, _d, bit), (_key, name) in zip(DELETE_ITEMS, _DEL_BOOLS) if getattr(self, name))


def _set_delete_resolutions(self, value):
    _batch.append(1)
    try:
        for (_k, _n, _d, bit), (_key, name) in zip(DELETE_ITEMS, _DEL_BOOLS):
            setattr(self, name, bool(value & bit))
    finally:
        _batch.pop()
    recompute_display(self)


def chosen_of(state, mode=None):
    """The chosen resolutions of a state as a set: the delete toggles for a delete list, the download ones otherwise."""
    return set(state.delete_resolutions) if (mode or state.mode) == "DELETE" else set(state.resolutions)


def _on_res_toggle(self, context):
    if _batch:
        return
    if not any(getattr(self, name) for _key, name in _RES_BOOLS):
        self.res_4k = True  # at least one has to stay chosen; this re-runs the callback
        return
    recompute_display(self)


def _get_resolutions(self):
    return sum(bit for (_k, _n, _d, bit), (_key, name) in zip(RESOLUTION_ITEMS, _RES_BOOLS) if getattr(self, name))


def _set_resolutions(self, value):
    value = value or sum(bit for _k, _n, _d, bit in RESOLUTION_ITEMS if _k in DEFAULT_RESOLUTIONS)
    _batch.append(1)
    try:
        for (_k, _n, _d, bit), (_key, name) in zip(RESOLUTION_ITEMS, _RES_BOOLS):
            setattr(self, name, bool(value & bit))
    finally:
        _batch.pop()
    recompute_display(self)


def _on_catalog(self, context):
    self.catalog_id = self.catalog_filter


def _on_type(self, context):
    """The dropdown now lists another set of catalogs. A dynamic enum stores the position of its choice, not the
    choice, so the same number would silently name a different catalog: set it again from the remembered id, or back
    to All catalogs when that one is of another type."""
    ids = {c[0] for c in _catalog_items(self, context)}
    self.catalog_filter = self.catalog_id if self.catalog_id in ids else "ALL"


def _on_active(self, context):
    """The list has no 'current row': clicking a row must not leave it highlighted."""
    if self.active_index != -1:
        self.active_index = -1


_catalog_cache = {}  # type filter -> the items list (Blender needs the strings to stay alive)


def _catalog_items(self, context):
    """The catalog dropdown: All catalogs, then the full path of every catalog of the chosen type."""
    key = self.type_filter
    items = _catalog_cache.get(key)
    if items is None:
        items = [("ALL", "All catalogs", "Every catalog")]
        for t in ([TYPE_FILTERS[key]] if key in TYPE_FILTERS else sorted(TYPE_LABELS)):
            items += [(uuid, path, "") for uuid, path in catalog_match.catalogs_for_type(t)]
        _catalog_cache[key] = items
    return items


def _get_select_all(self):
    d = get_data(self)
    if d is None:
        return False
    matching = d.filter_result(self)[1]
    if not matching:
        return False
    sel = _read_selected(self, d)
    return all(sel[i] for i in matching)


def _set_select_all(self, value):
    d = get_data(self)
    if d is None:
        return
    sel = _read_selected(self, d)
    for i in d.filter_result(self)[1]:
        sel[i] = bool(value)
    self.items.foreach_set("selected", sel)


def _read_selected(state, d):
    sel = [False] * d.n
    state.items.foreach_get("selected", sel)
    return sel


class PHABulkItem(bpy.types.PropertyGroup):
    # name is the built-in one of every property group: the asset's display name
    slug: bpy.props.StringProperty(options={"HIDDEN"})  # noqa: F821
    selected: bpy.props.BoolProperty(name="Select", description="Include this asset", default=False)  # noqa: F821


class PHABulkState(bpy.types.PropertyGroup):
    mode: bpy.props.EnumProperty(  # noqa: F821
        items=[("DOWNLOAD", "Download", ""), ("DELETE", "Delete", "")], default="DOWNLOAD", options={"HIDDEN"}
    )
    items: bpy.props.CollectionProperty(type=PHABulkItem)  # noqa: F821
    active_index: bpy.props.IntProperty(default=-1, update=_on_active, options={"HIDDEN"})  # noqa: F821
    # The chosen resolutions are five independent toggles (an expanded ENUM_FLAG only toggles with shift-click and
    # selects one with a plain click); `resolutions` is the same thing as a set, for code
    res_2k: bpy.props.BoolProperty(name="2K", description=RES_HELP, default=False, update=_on_res_toggle)  # noqa: F821
    res_4k: bpy.props.BoolProperty(name="4K", description=RES_HELP, default=True, update=_on_res_toggle)  # noqa: F821
    res_8k: bpy.props.BoolProperty(name="8K", description=RES_HELP, default=False, update=_on_res_toggle)  # noqa: F821
    res_16k: bpy.props.BoolProperty(name="16K", description=RES_HELP, default=False, update=_on_res_toggle)  # noqa: F821
    res_highest: bpy.props.BoolProperty(  # noqa: F821
        name="Highest", description="The highest resolution each asset has", default=False, update=_on_res_toggle
    )
    # Bulk Delete's own toggles: none chosen at the start, and none is allowed (Delete Selected is then disabled)
    del_2k: bpy.props.BoolProperty(name="2K", description=DELETE_HELP, default=False, update=_on_del_toggle)  # noqa: F821
    del_4k: bpy.props.BoolProperty(name="4K", description=DELETE_HELP, default=False, update=_on_del_toggle)  # noqa: F821
    del_8k: bpy.props.BoolProperty(name="8K", description=DELETE_HELP, default=False, update=_on_del_toggle)  # noqa: F821
    del_16k: bpy.props.BoolProperty(name="16K", description=DELETE_HELP, default=False, update=_on_del_toggle)  # noqa: F821
    del_above_16k: bpy.props.BoolProperty(  # noqa: F821
        name="Above 16K", description=DELETE_ITEMS[4][2], default=False, update=_on_del_toggle
    )
    delete_resolutions: bpy.props.EnumProperty(  # noqa: F821
        name="Delete resolutions",
        description="The resolutions Bulk Delete removes, as a set. None is allowed",
        items=DELETE_ITEMS,
        options={"ENUM_FLAG", "HIDDEN"},
        get=_get_delete_resolutions,
        set=_set_delete_resolutions,
    )
    # The library folder the list was scanned in (Bulk Delete): what a delete acts on, never the preference as it is now.
    # Bulk Download keeps the library it was opened for, so a reopened dialog knows its state is still for that library.
    library: bpy.props.StringProperty(default="", options={"HIDDEN"})  # noqa: F821
    resolutions: bpy.props.EnumProperty(  # noqa: F821
        name="Resolution",
        description="The chosen resolutions as a set. At least one stays chosen",
        items=RESOLUTION_ITEMS,
        options={"ENUM_FLAG", "HIDDEN"},
        get=_get_resolutions,
        set=_set_resolutions,
    )
    type_filter: bpy.props.EnumProperty(name="Type", items=TYPE_ITEMS, default="ALL", update=_on_type)  # noqa: F821
    catalog_filter: bpy.props.EnumProperty(  # noqa: F821
        name="Catalog", description="Only assets in this catalog and the ones below it", items=_catalog_items,
        update=_on_catalog,
    )
    catalog_id: bpy.props.StringProperty(default="ALL", options={"HIDDEN"})  # noqa: F821
    search: bpy.props.StringProperty(  # noqa: F821
        name="Search", description="Name, slug or tags", options={"TEXTEDIT_UPDATE"}
    )
    hide_complete: bpy.props.BoolProperty(  # noqa: F821
        name="Hide assets already complete", description="Hide assets with nothing left to do", default=False
    )
    include_new: bpy.props.BoolProperty(  # noqa: F821
        name="Include new assets that match these filters",
        description="Next time, select assets that appeared since this run and match these filters",
        default=True,
    )
    sort_by: bpy.props.EnumProperty(name="Sort by", items=SORT_ITEMS, default="NAME")  # noqa: F821
    sort_reverse: bpy.props.BoolProperty(name="Reverse", description="Sort descending", default=False)  # noqa: F821
    select_all: bpy.props.BoolProperty(  # noqa: F821
        name="Select all",
        description="Select every asset matching the filters. Rows hidden by the filters are not touched",
        get=_get_select_all,
        set=_set_select_all,
    )
    section_open: bpy.props.BoolProperty(  # noqa: F821  (Bulk Delete section in the preferences; session only)
        name="Bulk Delete Files", description="Show or hide the Bulk Delete Files section", default=False
    )
    scanned_at: bpy.props.IntProperty(default=0, options={"HIDDEN"})  # noqa: F821  (epoch seconds: a float property is 32-bit and rounds them to 2 minutes)


classes = (PHABulkItem, PHABulkState)


# --- API for the dialog packages ------------------------------------------------------------------------------


def fill(state, assets, entries, disk=None, mode="DOWNLOAD", selected=(), catalogs=None):
    """Replace the list's contents.

    assets   {slug: asset dict from the asset list} (name, type, categories, tags, date_published, max_resolution)
    entries  bulk_plan.Entry per row, in the order the rows are created (res_files None = sizes unknown)
    disk     {slug: {res key: object with missing_bytes, present_bytes, complete}}, as PrepareResult.disk; a slug
             with nothing (or absent) is not fetched
    mode     "DOWNLOAD" (rows show what is still to fetch) or "DELETE" (what the chosen resolutions would free)
    selected slugs to start selected; unknown slugs are ignored
    The chosen resolutions, filters and sort already on the state are kept; call apply_settings() first to change them.
    """
    with _no_gc():
        return _fill(state, assets, entries, disk, mode, selected, catalogs)


def _fill(state, assets, entries, disk, mode, selected, catalogs):
    state.mode = mode
    entries = list(entries)
    d = BulkData(mode, entries, assets, disk, catalogs if catalogs is not None else catalog_match.load_catalogs())
    _data[state.as_pointer()] = d
    want = set(selected)
    items = state.items
    items.clear()
    for _ in entries:
        items.add()
    for it, e, a in zip(items, entries, d.assets):  # strings cannot go through foreach_set
        it.name = a.get("name") or e.slug
        it.slug = e.slug
    if want:
        items.foreach_set("selected", [s in want for s in d.slugs])
    state.active_index = -1
    d.recompute(chosen_of(state, mode))
    state.scanned_at = int(time.time())
    return d


def recompute_display(state):
    """Re-derive the row labels and byte counts after the resolutions changed."""
    d = get_data(state)
    if d is not None:
        d.recompute(chosen_of(state, d.mode))


def clear(state):
    state.items.clear()
    _data.pop(state.as_pointer(), None)


def selected_slugs(state):
    """Every selected slug, including rows the filters hide (decision 9), in row order."""
    d = get_data(state)
    if d is None:
        return []
    sel = _read_selected(state, d)
    return [d.slugs[i] for i in range(d.n) if sel[i]]


def selected_entries(state):
    """The bulk_plan.Entry of every selected row (hidden ones included), in row order, for plan_download."""
    d = get_data(state)
    if d is None:
        return []
    sel = _read_selected(state, d)
    return [d.entries[i] for i in range(d.n) if sel[i]]


def set_selected(state, slugs):
    """Select exactly these slugs (unknown ones are ignored)."""
    d = get_data(state)
    if d is not None:
        want = set(slugs)
        state.items.foreach_set("selected", [s in want for s in d.slugs])


def matching_slugs(state):
    d = get_data(state)
    return [] if d is None else [d.slugs[i] for i in d.filter_result(state)[1]]


class Summary:
    """The numbers of the counts line."""

    def __init__(self, total, matching, selected, hidden, bytes_, unknown, files=0):
        self.total, self.matching, self.selected, self.hidden, self.bytes, self.unknown = (
            total, matching, selected, hidden, bytes_, unknown,
        )
        self.files = files  # Bulk Delete: files the chosen resolutions would remove from the selected rows

    def counts_text(self):
        text = f"{self.total:,} assets · {self.matching:,} match · {self.selected:,} selected"
        return text + (f", {self.hidden:,} hidden by filters" if self.hidden else "")

    def size_text(self, mode="DOWNLOAD"):
        if not self.total:
            return ""
        text = f"{format_bytes(self.bytes)} to {'free' if mode == 'DELETE' else 'download'}"
        return text + (f" (+{self.unknown:,} unknown)" if self.unknown else "")


def summary(state):
    """Counts and bytes for the line under the list. The bytes cover every selected row, hidden ones included."""
    d = get_data(state)
    if d is None:
        return Summary(0, 0, 0, 0, 0, 0)
    flags, matching = d.filter_result(state)
    sel = _read_selected(state, d)
    chosen = [i for i, s in enumerate(sel) if s]
    shown = sum(1 for i in chosen if flags[i])
    known = [d.bytes[i] for i in chosen if d.bytes[i] >= 0]
    return Summary(
        d.n, len(matching), len(chosen), len(chosen) - shown, sum(known), len(chosen) - len(known),
        sum(d.files[i] for i in chosen),
    )


def apply_settings(state, resolutions=None, type_filter=None, catalog_filter=None, search=None, hide_complete=None,
                   include_new=None, sort_by=None, sort_reverse=None):
    """Set the user-facing settings in one go (for a remembered job). None leaves a setting as it is. The type goes
    first so a catalog of another type falls back to All."""
    if type_filter is not None:
        state.type_filter = type_filter
    if catalog_filter is not None:
        try:
            state.catalog_filter = catalog_filter
        except TypeError:
            state.catalog_filter = "ALL"
    for name, value in (("search", search), ("hide_complete", hide_complete), ("include_new", include_new),
                        ("sort_by", sort_by), ("sort_reverse", sort_reverse)):
        if value is not None:
            setattr(state, name, value)
    if resolutions is not None:
        if state.mode == "DELETE":
            state.delete_resolutions = set(resolutions)
        else:
            state.resolutions = set(resolutions) or DEFAULT_RESOLUTIONS
