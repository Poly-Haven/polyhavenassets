"""The Bulk Download asset list (WP3): property groups, filters, sorting, selection, counts and drawing.

Headless, with a small synthetic library whose sizes are known exactly (tests/bulk_list_data.py) and, when present, the
full-size real library for scale. The module registers itself (ui/UL_bulk_assets.register()); nothing here depends on
the dialog.
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bpy  # noqa: E402
import bulk_list_data as data  # noqa: E402
import fixtures  # noqa: E402
from fixtures import FakeLayout, check, skip  # noqa: E402

MODS = {}


def setup():
    fixtures.setup_library(fixtures.HDRI)
    fixtures.load_addon()
    MODS["bs"] = fixtures.addon_module("utils.bulk_state")
    MODS["bp"] = fixtures.addon_module("utils.bulk_plan")
    MODS["cm"] = fixtures.addon_module("utils.catalog_match")
    MODS["ul"] = fixtures.addon_module("ui.UL_bulk_assets")
    MODS["bc"] = fixtures.addon_module("ui.bulk_common")
    MODS["ul"].register()


def state(mode="DOWNLOAD"):
    return getattr(bpy.context.window_manager.pha_props, "bulk_download" if mode == "DOWNLOAD" else "bulk_delete")


def fresh(mode="DOWNLOAD", **settings):
    """The synthetic library in a state with default settings (plus the given ones)."""
    bs = MODS["bs"]
    st = state(mode)
    bs.clear(st)
    bs.apply_settings(st, resolutions={"4K"}, type_filter="ALL", catalog_filter="ALL", search="", hide_complete=False,
                      sort_by="NAME", sort_reverse=False)
    assets, entries, disk = data.synth(MODS["bp"])
    bs.fill(st, assets, entries, disk, mode=mode)
    bs.apply_settings(st, **settings)
    return st


def listing(st):
    """What the UIList would show, in order: filter_items' flags and neworder applied the way Blender does."""
    flags, order = MODS["ul"].PHA_UL_bulk_assets.filter_items(None, bpy.context, st, "items")
    assert len(flags) == len(st.items)
    shown = [i for i, f in enumerate(flags) if f & MODS["bs"].FLT_ITEM]
    if order:
        assert len(order) == len(st.items)
        shown.sort(key=lambda i: order[i])
    return [st.items[i].slug for i in shown]


def row_text(st, slug):
    """The labels draw_item puts in a row's columns, via a FakeLayout: (texts, icons)."""
    index = next(i for i, it in enumerate(st.items) if it.slug == slug)
    layout = FakeLayout()
    MODS["ul"].PHA_UL_bulk_assets.draw_item(None, bpy.context, layout, st, st.items[index], 0, None, "", index, 0)
    labels = [k for n, a, k in layout.log if n == "label"]
    return [k.get("text") for k in labels], [k.get("icon") for k in labels]


def pick(st, *slugs):
    MODS["bs"].set_selected(st, slugs)


def labels_of(layout):
    return [k.get("text") for n, a, k in layout.log if n == "label"]


# --- Tests ----------------------------------------------------------------------------------------------------


def test_registration():
    ul = MODS["ul"]
    for _ in range(2):
        ul.unregister()
        check(not hasattr(bpy.types, "PHA_UL_bulk_assets"), "list unregistered")
        check(not hasattr(bpy.context.window_manager.pha_props, "bulk_download"), "pointer removed")
        ul.register()
        ul.register()  # twice is harmless
        check(hasattr(bpy.types, "PHA_UL_bulk_assets") and bpy.context.window_manager.pha_props.bulk_download.bl_rna.identifier == "PHABulkState", "registered")
    props = bpy.context.window_manager.pha_props
    check(props.bulk_download.mode == "DOWNLOAD" and hasattr(props, "bulk_delete"), "state reachable on pha_props")


def test_fill_and_rows():
    bs = MODS["bs"]
    st = fresh()
    check(len(st.items) == 9, "nine rows", len(st.items))
    check([it.slug for it in st.items][:2] == ["sky_a", "sky_b"], "rows in entry order")
    check(st.items[0].name == "Aarfontein Dawn", "display name")
    check(st.active_index == -1, "no active row")
    st.active_index = 3
    check(st.active_index == -1, "clicking a row leaves no active row")
    s = bs.summary(st)
    check((s.total, s.matching, s.selected, s.hidden, s.bytes, s.unknown) == (9, 9, 0, 0, 0, 0), "empty selection summary")
    # At 4K. sky_a: built with 1K only -> the 4K hdr is 400 bytes; sky_b: not fetched -> 1K (100) + 4K (400)
    t, icons = row_text(st, "sky_a")
    check(t == ["Aarfontein Dawn", "HDRI", "16K", "1K", "2023-11-14", "400 B"], "sky_a row", t)
    t, _ = row_text(st, "sky_b")
    check(t[2:4] == ["4K", "Not fetched"] and t[-1] == "500 B", "sky_b row", t)
    t, icons = row_text(st, "sky_c")
    check(t[3] == "1K, 4K" and t[-1] == "" and "CHECKMARK" in icons, "complete asset shows a check mark", (t, icons))
    t, _ = row_text(st, "lamp_m")
    check(t[2] == "4K" and t[-1] == "?" and t[3] == "Not fetched", "unknown size shows ?", t)
    t, _ = row_text(st, "rock_a")
    check(t[1] == "Texture" and t[-1] == "120 B", "rock_a bytes (40 + 80)", t)
    t, _ = row_text(st, "chair_a")
    check(t[1] == "Model", "model label", t)


def test_cap_labels_and_totals():
    bs = MODS["bs"]
    st = fresh()

    def maxl(slug):
        return row_text(st, slug)[0][2]

    check(maxl("chair_a") == "4K" and maxl("sky_a") == "16K", "4K chosen: nobody is capped", (maxl("chair_a"), maxl("sky_a")))
    bs.apply_settings(st, resolutions={"8K"})
    check(maxl("chair_a") == "4K (max)", "8K chosen on a 4K asset: 4K (max)", maxl("chair_a"))
    check(maxl("sky_b") == "4K (max)" and maxl("chair_b") == "8K" and maxl("wood_c") == "2K (max)", "capped labels",
          [maxl(s) for s in ("sky_b", "chair_b", "wood_c")])
    check(maxl("sky_a") == "16K", "not capped where the asset has more")
    bs.apply_settings(st, resolutions={"16K"})
    check(maxl("rock_a") == "8K (max)" and maxl("rock_b") == "16K", "16K chosen", (maxl("rock_a"), maxl("rock_b")))
    bs.apply_settings(st, resolutions={"HIGHEST"})
    check(maxl("rock_a") == "8K" and maxl("sky_c") == "24K", "Highest is never 'max'", (maxl("rock_a"), maxl("sky_c")))
    bs.apply_settings(st, resolutions={"8K", "16K"})
    check(maxl("rock_a") == "8K (max)", "8K and 16K on an 8K asset: capped")
    # Totals for rock_a (built with 1K): a resolution of k is 30*k bytes
    pick(st, "rock_a")
    for chosen, want in [({"2K"}, 60), ({"2K", "4K"}, 60 + 120), ({"8K"}, 240), ({"16K"}, 240), ({"8K", "16K"}, 240),
                         ({"HIGHEST"}, 240), ({"2K", "HIGHEST"}, 60 + 240), ({"4K", "8K"}, 120 + 240)]:
        bs.apply_settings(st, resolutions=chosen)
        got = bs.summary(st).bytes
        check(got == want, f"rock_a total at {sorted(chosen)}", f"{got} != {want}")
    bs.apply_settings(st, resolutions={"4K"})
    check(bs.summary(st).bytes == 120, "back to 4K")
    pick(st, "chair_b")
    check(bs.summary(st).bytes == 1030 + 120, "unfetched asset includes the 1K base", bs.summary(st).bytes)
    pick(st, "sky_c", "rock_b")  # already have 1K and 4K
    check(bs.summary(st).bytes == 0, "already complete: nothing to fetch")
    bs.apply_settings(st, resolutions={"2K"})
    check(bs.summary(st).bytes == 200 + 60, "sky_c 2K + rock_b 2K", bs.summary(st).bytes)
    st.resolutions = set()
    check(st.resolutions == {"4K"}, "at least one resolution stays chosen", st.resolutions)
    check(row_text(st, "rock_b")[0][-1] == "", "rows recomputed when the set is emptied")
    st.res_2k = True
    check(st.resolutions == {"2K", "4K"}, "toggles are independent", st.resolutions)
    st.res_4k = False
    st.res_2k = False
    check(st.resolutions == {"4K"}, "switching the last one off keeps 4K", st.resolutions)
    st.resolutions = {"8K", "HIGHEST"}
    check((st.res_8k, st.res_highest, st.res_4k) == (True, True, False), "the set drives the toggles")


def test_filters():
    bs = MODS["bs"]

    def cat(path):
        return next(u for u, p in MODS["cm"].load_catalogs() if p == path)

    st = fresh()
    check(len(listing(st)) == 9, "no filter shows all")
    bs.apply_settings(st, type_filter="HDRIS")
    check(sorted(listing(st)) == ["sky_a", "sky_b", "sky_c"], "HDRIs")
    bs.apply_settings(st, type_filter="TEXTURES")
    check(sorted(listing(st)) == ["rock_a", "rock_b", "wood_c"], "Textures")
    bs.apply_settings(st, type_filter="MODELS")
    check(sorted(listing(st)) == ["chair_a", "chair_b", "lamp_m"], "Models")
    bs.apply_settings(st, type_filter="ALL")
    # Catalogs: a parent includes its children
    bs.apply_settings(st, catalog_filter=cat("Textures/Terrain"))
    check(listing(st) == ["rock_a"], "Terrain includes Terrain/Rock", listing(st))
    bs.apply_settings(st, catalog_filter=cat("Textures/Terrain/Rock"))
    check(listing(st) == ["rock_a"], "leaf catalog")
    bs.apply_settings(st, catalog_filter=cat("Textures"))
    check(sorted(listing(st)) == ["rock_a", "rock_b", "wood_c"], "the type's top catalog holds every texture")
    bs.apply_settings(st, catalog_filter=cat("Models/Furniture"))
    check(sorted(listing(st)) == ["chair_a", "chair_b"], "Furniture includes Seating")
    bs.apply_settings(st, catalog_filter=cat("HDRIs/Outdoor"))
    check(sorted(listing(st)) == ["sky_a", "sky_c"], "HDRIs/Outdoor includes Nature/Midday", listing(st))
    st.type_filter = "HDRIS"
    check(st.catalog_filter == cat("HDRIs/Outdoor"), "catalog of the chosen type kept")
    st.type_filter = "MODELS"
    check(st.catalog_filter == "ALL", "catalog of another type resets to All", st.catalog_filter)
    bs.apply_settings(st, type_filter="ALL", catalog_filter="ALL")
    # Search: name, slug and tags, case-insensitive, every word
    bs.apply_settings(st, search="DAWN")
    check(listing(st) == ["sky_a"], "search by name, any case", listing(st))
    bs.apply_settings(st, search="chair_b")
    check(listing(st) == ["chair_b"], "search by slug")
    bs.apply_settings(st, search="stone")
    check(sorted(listing(st)) == ["rock_a", "rock_b"], "search by tag")
    bs.apply_settings(st, search="stone rough")
    check(listing(st) == ["rock_a"], "every word has to match")
    bs.apply_settings(st, search="nothing here")
    check(listing(st) == [], "no match")
    bs.apply_settings(st, search="")
    # Hide complete: at 4K sky_c and rock_b have nothing left
    bs.apply_settings(st, hide_complete=True)
    check(sorted(listing(st)) == sorted(set(data.SYNTH) - {"sky_c", "rock_b"}), "hide complete", listing(st))
    bs.apply_settings(st, resolutions={"2K"})
    check("sky_c" in listing(st) and "rock_b" in listing(st), "complete depends on the chosen resolutions")
    bs.apply_settings(st, hide_complete=False, resolutions={"4K"})
    # Combined
    bs.apply_settings(st, type_filter="TEXTURES", search="stone", hide_complete=True)
    check(listing(st) == ["rock_a"], "type + search + hide complete", listing(st))
    bs.apply_settings(st, type_filter="ALL", search="", hide_complete=False, catalog_filter=cat("Textures/Rock"))
    check(listing(st) == ["rock_b"], "Textures/Rock alone is rock_b", listing(st))
    bs.apply_settings(st, search="alpha")
    check(listing(st) == [], "catalog + search with no overlap")
    bs.apply_settings(st, catalog_filter="ALL", search="")
    # Same answer as the engine's own filter
    bp = MODS["bp"]
    st = fresh(type_filter="TEXTURES", search="rock")
    d = MODS["bs"].get_data(st)
    want = [s for i, s in enumerate(d.slugs) if bp.matches_filters(s, d.assets[i], {"type": "TEXTURES", "search": "rock"})]
    check(sorted(listing(st)) == sorted(want), "same answer as bulk_plan.matches_filters")


def test_sorting():
    bs = MODS["bs"]
    st = fresh()
    by_name = ["sky_a", "sky_c", "chair_a", "chair_b", "lamp_m", "rock_a", "rock_b", "sky_b", "wood_c"]
    bs.apply_settings(st, sort_by="NAME")
    check(listing(st) == by_name, "name ascending", listing(st))
    bs.apply_settings(st, sort_reverse=True)
    check(listing(st) == by_name[::-1], "name descending")
    st.sort_by, st.sort_reverse = "TYPE", False
    got = listing(st)
    check([data.SYNTH[s][0] for s in got] == [0, 0, 0, 1, 1, 1, 2, 2, 2], "type ascending", got)
    check(got[:3] == ["sky_a", "sky_c", "sky_b"], "type ties break on name", got)
    st.sort_reverse = True
    check([data.SYNTH[s][0] for s in listing(st)] == [2, 2, 2, 1, 1, 1, 0, 0, 0], "type descending")
    maxk = lambda s: data.SYNTH[s][1] or 4  # noqa: E731  (the unknown asset's px say 4K)
    st.sort_by, st.sort_reverse = "MAX", False
    check([maxk(s) for s in listing(st)] == sorted(maxk(s) for s in data.SYNTH), "max ascending")
    st.sort_reverse = True
    check([maxk(s) for s in listing(st)] == sorted((maxk(s) for s in data.SYNTH), reverse=True), "max descending")
    st.sort_by, st.sort_reverse = "DATE", False
    check([data.SYNTH[s][4] for s in listing(st)] == sorted(v[4] for v in data.SYNTH.values()), "date ascending")
    st.sort_reverse = True
    check([data.SYNTH[s][4] for s in listing(st)] == sorted((v[4] for v in data.SYNTH.values()), reverse=True), "date descending")
    count = lambda s: 0 if data.SYNTH[s][6] is None else len(data.SYNTH[s][6])  # noqa: E731
    st.sort_by, st.sort_reverse = "ON_DISK", False
    got = listing(st)
    check([count(s) for s in got] == sorted(count(s) for s in data.SYNTH), "on disk ascending (how many are complete)", got)
    check(got[-2:] == ["sky_c", "rock_b"], "two complete resolutions sort last, ties by name", got)
    st.sort_reverse = True
    check([count(s) for s in listing(st)] == sorted((count(s) for s in data.SYNTH), reverse=True), "on disk descending")
    # Size follows the chosen resolution and sorts unknown lowest
    st.sort_by, st.sort_reverse = "SIZE", False
    got = listing(st)
    check(got[0] == "lamp_m" and got[1:3] == ["sky_c", "rock_b"] and got[-1] == "chair_b", "size ascending at 4K", got)
    bs.apply_settings(st, resolutions={"HIGHEST"})
    got2 = listing(st)
    check(got2 != got and got2[0] == "lamp_m", "size order is recomputed when the resolutions change", (got, got2))
    st.sort_reverse = True
    check(listing(st) == got2[::-1], "size descending is the reverse")
    # Sorting only reorders what the filters show
    bs.apply_settings(st, sort_by="NAME", sort_reverse=False, type_filter="MODELS")
    check(listing(st) == ["chair_a", "chair_b", "lamp_m"], "sort within a filtered list")


def test_selection_and_counts():
    bs = MODS["bs"]
    st = fresh()
    check(st.select_all is False, "select all starts off")
    bs.apply_settings(st, type_filter="TEXTURES")
    st.select_all = True
    check(sorted(bs.selected_slugs(st)) == ["rock_a", "rock_b", "wood_c"], "select all selects only the matching rows", bs.selected_slugs(st))
    check(st.select_all is True, "select all reads on when every matching row is selected")
    st.items[[it.slug for it in st.items].index("rock_b")].selected = False
    check(st.select_all is False, "one matching row off turns it off")
    st.select_all = True
    st.select_all = False
    check(bs.selected_slugs(st) == [], "off clears the matching rows")
    # Hidden rows stay selected and are counted
    pick(st, "chair_a", "sky_b")
    s = bs.summary(st)
    check((s.selected, s.hidden, s.matching) == (2, 2, 3), "hidden selected rows are counted", (s.selected, s.hidden, s.matching))
    st.select_all = True
    s = bs.summary(st)
    check((s.selected, s.hidden) == (5, 2), "select all adds the matching rows; hidden ones stay", (s.selected, s.hidden))
    check(s.counts_text() == "9 assets · 3 match · 5 selected, 2 hidden by filters", "counts line", s.counts_text())
    st.select_all = False
    s = bs.summary(st)
    check((s.selected, s.hidden) == (2, 2), "select all off leaves the hidden selection alone")
    check(sorted(bs.selected_slugs(st)) == ["chair_a", "sky_b"], "hidden selection survives")
    check(sorted(e.slug for e in bs.selected_entries(st)) == ["chair_a", "sky_b"], "selected_entries")
    # chair_a 4K = 40 + 80; sky_b is not fetched: 1K 100 + 4K 400
    check(s.bytes == 120 + 500, "bytes of hidden rows are counted", s.bytes)
    check(s.size_text() == "620 B to download", "size text", s.size_text())
    bs.apply_settings(st, type_filter="ALL")
    pick(st, "lamp_m", "chair_a")
    s = bs.summary(st)
    check(s.unknown == 1 and s.size_text() == "120 B to download (+1 unknown)", "unknown sizes are said, not counted", s.size_text())
    check(s.counts_text() == "9 assets · 9 match · 2 selected", "no hidden part when nothing is hidden", s.counts_text())
    # Select all follows a search
    pick(st)
    bs.apply_settings(st, search="wood")
    st.select_all = True
    check(sorted(bs.selected_slugs(st)) == ["chair_a", "wood_c"], "select all follows the search", bs.selected_slugs(st))
    # Nothing matches: select all is off and does nothing
    bs.apply_settings(st, search="zzzz")
    check(st.select_all is False, "no match: off")
    st.select_all = True
    check(sorted(bs.selected_slugs(st)) == ["chair_a", "wood_c"], "no match: setting it changes nothing")
    check(bs.summary(st).counts_text().startswith("9 assets · 0 match"), "no match counts")
    # Preselected through fill()
    assets, entries, disk = data.synth(MODS["bp"])
    bs.apply_settings(st, search="")
    bs.fill(st, assets, entries, disk, selected=["rock_a", "gone"])
    check(bs.selected_slugs(st) == ["rock_a"], "fill(selected=...) ignores unknown slugs")


def test_drawing():
    bs, bc = MODS["bs"], MODS["bc"]
    st = fresh()
    pick(st, "sky_a", "chair_a")
    layout = FakeLayout()
    bc.draw_list_block(layout, bpy.context, st, extra_right="1.21 TB free on D:")
    log = layout.log
    check(any(n == "template_list" and a[0] == "PHA_UL_bulk_assets" and a[1] == "bulk_download" for n, a, k in log), "template_list of the right list")
    props = [a[1] for n, a, k in log if n == "prop"]
    check("select_all" in props and "sort_reverse" in props, "header has select all and direction", props)
    enums = [a[2] for n, a, k in log if n == "prop_enum"]
    check(enums == ["NAME", "TYPE", "MAX", "ON_DISK", "DATE", "SIZE"], "six sort buttons", enums)
    labels = labels_of(layout)
    check("9 assets · 9 match · 2 selected" in labels, "counts label", labels)
    check("520 B to download · 1.21 TB free on D:" in labels, "sizes label with the free space", labels)
    bs.apply_settings(st, search="zzz")
    layout = FakeLayout()
    bc.draw_list_block(layout, bpy.context, st)
    check("No assets match these filters" in labels_of(layout), "no-match message")
    layout = FakeLayout()
    bc.draw_filters(layout, st)
    check({"res_2k", "res_4k", "res_8k", "res_16k", "res_highest", "type_filter", "catalog_filter", "search", "hide_complete", "include_new"} <= {a[1] for n, a, k in layout.log if n == "prop"}, "filter rows")
    # Catalog dropdown: All catalogs, then the chosen type's, with full paths
    st.type_filter = "ALL"
    items = bs._catalog_items(st, None)
    check(items[0][0] == "ALL" and len(items) == len(MODS["cm"].load_catalogs()) + 1, "catalog dropdown: All plus every catalog", len(items))
    st.type_filter = "MODELS"
    items = bs._catalog_items(st, None)
    check(all(i[1].startswith("Models") for i in items[1:]) and len(items) > 5, "only the chosen type's catalogs", items[:3])
    check(any(i[1] == "Models/Furniture/Seating" for i in items), "full paths")


def test_select_all_button():
    """The Select all button under the list is the header checkbox's own property: drawn with the counts, on their left,
    and what it does is whatever the checkbox does."""
    bs, bc = MODS["bs"], MODS["bc"]
    st = fresh()
    bs.apply_settings(st, type_filter="TEXTURES")
    layout = FakeLayout()
    bc.draw_list_block(layout, bpy.context, st)
    check([a[1] for n, a, k in layout.log if n == "prop" and a[1] == "select_all"] == ["select_all"], "no button unless asked for: only the header checkbox")
    layout = FakeLayout()
    bc.draw_list_block(layout, bpy.context, st, select_button=True)
    buttons = [(a, k) for n, a, k in layout.log if n == "prop" and a[1] == "select_all" and k.get("text")]
    check(len(buttons) == 1 and buttons[0][1] == {"text": "Select all", "toggle": True}, "one Select all toggle button", str(buttons))
    check(sum(1 for n, a, k in layout.log if n == "prop" and a[1] == "select_all") == 2, "and the header checkbox is still there")
    check(buttons[0][0][0] == st, "the button is on the same state as the checkbox")
    names = [(n, k.get("text") if n == "label" else a[1] if n == "prop" else None) for n, a, k in layout.log]
    at = names.index(("prop", "select_all"), names.index(("prop", "select_all")) + 1)
    counts = names.index(("label", bs.summary(st).counts_text()))
    check(at < counts and names[at - 1][0] == "row" and layout.log[at - 1][2] == {} and counts - at == 1, "the button comes right before the counts, in the same row", str(names[at - 2 : counts + 1]))
    # Pressing it is setting that property (what Blender does for a toggle): same rows as the header checkbox
    setattr(buttons[0][0][0], buttons[0][0][1], True)
    check(sorted(bs.selected_slugs(st)) == ["rock_a", "rock_b", "wood_c"], "pressing it selects the matching rows, as the checkbox does", str(bs.selected_slugs(st)))
    layout = FakeLayout()
    bc.draw_list_block(layout, bpy.context, st, select_button=True)
    check(any(n == "prop" and a[1] == "select_all" and k.get("text") == "Deselect all" for n, a, k in layout.log), "once every listed row is ticked it reads Deselect all")
    setattr(st, "select_all", False)
    check(bs.selected_slugs(st) == [], "pressing it again clears them")
    # Bulk Delete keeps the plain counts line
    d = fresh("DELETE")
    layout = FakeLayout()
    bc.draw_list_block(layout, bpy.context, d)
    check(sum(1 for n, a, k in layout.log if n == "prop" and a[1] == "select_all") == 1, "delete mode: no button")


def test_empty_list():
    bs, bc = MODS["bs"], MODS["bc"]
    st = state()
    bs.clear(st)
    bs.fill(st, {}, [], {})
    check(len(st.items) == 0, "no items")
    check(listing(st) == [], "empty list filters to nothing")
    s = bs.summary(st)
    check((s.total, s.matching, s.selected, s.hidden, s.bytes) == (0, 0, 0, 0, 0), "empty summary")
    check(s.size_text() == "" and s.counts_text() == "0 assets · 0 match · 0 selected", "empty texts", s.counts_text())
    check(st.select_all is False, "select all off")
    st.select_all = True
    check(st.select_all is False and bs.selected_slugs(st) == [], "select all on nothing is harmless")
    layout = FakeLayout()
    bc.draw_list_block(layout, bpy.context, st)
    check("No assets loaded" in labels_of(layout), "empty message")
    st.resolutions = {"8K"}
    st.sort_by = "SIZE"
    check(listing(st) == [], "sorting nothing")
    st.sort_by = "NAME"
    bs.clear(st)
    check(listing(st) == [] and bs.summary(st).total == 0, "a cleared state is safe")


def test_delete_mode():
    bs = MODS["bs"]
    st = fresh("DELETE")
    st.delete_resolutions = {"4K"}
    check(st.mode == "DELETE", "mode set")
    check(bs.get_data(state("DOWNLOAD")) is None or bs.get_data(state("DOWNLOAD")) is not bs.get_data(st), "separate data per state")
    pick(st, "sky_c", "rock_b", "rock_a", "chair_b")
    # Delete frees what is on disk at the chosen resolutions: sky_c 4K = 400, rock_b 4K = 120; rock_a and chair_b have none
    s = bs.summary(st)
    check(s.bytes == 520, "delete bytes are what is on disk at the chosen resolutions", s.bytes)
    check(s.size_text("DELETE") == "520 B to free", s.size_text("DELETE"))
    # The delete list has no Max column (checkbox, Name, Type, On disk, Frees); the label is still never "(max)"
    check(not any("(max)" in (t or "") for t in row_text(st, "rock_a")[0]) and not any("(max)" in x for x in MODS["bs"].get_data(st).max_label), "delete never shows (max)")
    layout = FakeLayout()
    MODS["bc"].draw_header(layout, st)
    check(any(k.get("text") == "Frees" for n, a, k in layout.log if n == "prop_enum"), "header says Frees")
    layout = FakeLayout()
    MODS["bc"].draw_list_block(layout, bpy.context, st)
    check(any(n == "template_list" and a[1] == "bulk_delete" for n, a, k in layout.log), "the delete list has its own list id")


def test_real_library():
    bs = MODS["bs"]
    real = data.real(MODS["bp"])
    if real is None:
        skip("real library", f"{data.SIZES_LIB} not found")
        return
    assets, entries, disk = real
    st = state()
    bs.clear(st)
    bs.apply_settings(st, resolutions={"4K"}, type_filter="ALL", catalog_filter="ALL", search="", hide_complete=False, sort_by="NAME", sort_reverse=False)
    t0 = time.perf_counter()
    bs.fill(st, assets, entries, disk)
    print(f"INFO fill {(time.perf_counter() - t0) * 1000:.1f} ms")
    check(len(st.items) == 2393, "real library fills", len(st.items))
    check(len(listing(st)) == 2393, "all rows shown")
    counts = {t: sum(1 for e in entries if e.type == t) for t in (0, 1, 2)}
    for f, t in (("HDRIS", 0), ("TEXTURES", 1), ("MODELS", 2)):
        st.type_filter = f
        check(len(listing(st)) == counts[t], f"{f} count", len(listing(st)))
    st.type_filter = "ALL"
    st.select_all = True
    bp = MODS["bp"]
    expect = 0
    for e in entries:
        if not e.res_files:
            continue
        keys = bp.resolve_resolutions(e.res_files.keys(), {"4K"}).keys
        d = disk.get(e.slug)
        if d:
            expect += sum(d[k].missing_bytes for k in keys)
        else:
            expect += sum(s.size for s in e.res_files["1k"]) + sum(s.size for k in keys for s in e.res_files[k])
    s = bs.summary(st)
    check(s.bytes == expect and s.unknown == sum(1 for e in entries if not e.res_files), "4K total over the real library", (s.bytes, expect))
    for by in [i[0] for i in bs.SORT_ITEMS]:
        for rev in (False, True):
            st.sort_by, st.sort_reverse = by, rev
            order = listing(st)
            check(len(order) == 2393 and len(set(order)) == 2393, f"sort {by} reverse={rev} is a permutation")
    st.sort_by, st.sort_reverse = "NAME", False
    names = [assets[s]["name"].casefold() for s in listing(st)]
    check(names == sorted(names), "name order over the real library")


if __name__ == "__main__":
    setup()
    fixtures.run(
        test_registration,
        test_fill_and_rows,
        test_cap_labels_and_totals,
        test_filters,
        test_sorting,
        test_selection_and_counts,
        test_drawing,
        test_select_all_button,
        test_empty_list,
        test_delete_mode,
        test_real_library,
    )
