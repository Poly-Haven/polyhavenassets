"""Drawing shared by the Bulk Download dialog and the Bulk Delete panel: the filter rows, and the list block (column
headers, the list, the counts line). Everything here only reads precomputed values (utils/bulk_state.py)."""

from ..utils import bulk_state

# Column widths as shares of the row; the list rows and the header use the same chain so they line up.
# checkbox, Name, Type, Max, On disk, Published, To download
COLUMNS = (0.04, 0.28, 0.10, 0.10, 0.17, 0.13, 0.18)
HEADERS = (("NAME", "Name"), ("TYPE", "Type"), ("MAX", "Max"), ("ON_DISK", "On disk"), ("DATE", "Published"), ("SIZE", "To download"))
LIST_ID = {"DOWNLOAD": "bulk_download", "DELETE": "bulk_delete"}
ROWS = 16


def columns(layout, align=False):
    """One sub-layout per column, splitting the row by COLUMNS (align=True makes the cells touch, for the header)."""
    cells = []
    rest = layout
    left = 1.0
    for share in COLUMNS[:-1]:
        split = rest.split(factor=share / left, align=align)
        cells.append(split.row(align=align))
        rest = split
        left -= share
    cells.append(rest.row(align=align))
    return cells


def draw_filters(layout, state, show_new=True):
    """Rows A, B and C of the dialog: resolutions, type + catalog, search + hide complete (+ include new)."""
    split = layout.split(factor=0.14)
    split.label(text="Resolution")
    row = split.row(align=True)
    for name in ("res_2k", "res_4k", "res_8k", "res_16k", "res_highest"):
        row.prop(state, name, toggle=True)
    split = layout.split(factor=0.14)
    split.label(text="Type")
    right = split.split(factor=0.49)
    right.row().prop(state, "type_filter", expand=True)
    catalog = right.split(factor=0.3)
    catalog.label(text="Catalog:")
    catalog.prop(state, "catalog_filter", text="")
    split = layout.split(factor=0.14)
    split.label(text="Search")
    right = split.split(factor=0.6)
    right.prop(state, "search", text="", icon="VIEWZOOM")
    right.prop(state, "hide_complete")
    if show_new:
        layout.prop(state, "include_new")


def draw_header(layout, state):
    """Select-all checkbox, the six sort buttons (one `sort_by` enum, so exactly one is active) and the direction toggle."""
    row = layout.row()
    cells = columns(row.row(align=True), align=True)
    cells[0].prop(state, "select_all", text="")
    delete = state.mode == "DELETE"
    for cell, (key, label) in zip(cells[1:], HEADERS):
        if key == "SIZE" and delete:
            label = "To free"
        cell.prop_enum(state, "sort_by", key, text=label)
    row.prop(state, "sort_reverse", text="", icon="SORT_DESC" if state.sort_reverse else "SORT_ASC", emboss=False)


def draw_list_block(layout, context, state, rows=ROWS, extra_right=""):
    """The whole list block: header, list and counts line. extra_right is appended to the sizes text on the right of
    the counts line (the dialog adds "· 1.21 TB free on D:")."""
    draw_header(layout, state)
    layout.template_list(
        "PHA_UL_bulk_assets", LIST_ID.get(state.mode, "bulk_download"), state, "items", state, "active_index", rows=rows
    )
    s = bulk_state.summary(state)
    if s.total and not s.matching:
        layout.label(text="No assets match these filters")
    elif not s.total:
        layout.label(text="No assets loaded")
    split = layout.split(factor=0.5)
    split.label(text=s.counts_text())
    right = split.row()
    right.alignment = "RIGHT"
    text = s.size_text(state.mode)
    if extra_right:
        text = f"{text} · {extra_right}" if text else extra_right
    right.label(text=text)
