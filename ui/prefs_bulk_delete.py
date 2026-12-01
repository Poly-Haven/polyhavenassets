"""The Bulk Delete Files panel of the add-on preferences, and the registration of everything Bulk Delete needs.

    from .ui import prefs_bulk_delete          (in __init__.py, with the other ui imports)
    prefs_bulk_delete.register()               (in __init__.register(), after PHAProperties is registered)
    prefs_bulk_delete.unregister()             (in __init__.unregister())
    prefs_bulk_delete.draw_bulk_delete(layout, context)    (in PHAPreferences.draw, after the first row)

register() also registers the asset list (ui/UL_bulk_assets.register(), which needs PHAProperties) when nobody has yet.
"""

import time

import bpy

from ..operators import bulk_delete as ops
from ..utils import bulk_state
from . import UL_bulk_assets, bulk_common

HELP = "Free disk space by deleting downloaded resolutions you no longer need. 1K files are always kept."
RES_TOGGLES = (("del_2k", "2K"), ("del_4k", "4K"), ("del_8k", "8K"), ("del_16k", "16K"), ("del_above_16k", "Above 16K"))


def age_text(stamp):
    seconds = max(0, time.time() - stamp)
    if seconds < 60:
        return "Scanned just now"
    if seconds < 3600:
        return f"Scanned {int(seconds // 60)} min ago"
    if seconds < 86400:
        return f"Scanned {int(seconds // 3600)} h ago"
    return f"Scanned {int(seconds // 86400)} days ago"


def draw_bulk_delete(layout, context):
    """The collapsible panel, drawn in the add-on preferences. Reads only; the list is filled by the scan button."""
    box = layout.box()
    state = context.window_manager.pha_props.bulk_delete
    row = box.row()
    row.alignment = "LEFT"
    row.prop(
        state,
        "section_open",
        text="Bulk Delete Files",
        icon="DOWNARROW_HLT" if state.section_open else "RIGHTARROW",
        emboss=False,
    )
    if not state.section_open:
        return
    lib_dir, error = ops.library_dir(context)
    if lib_dir is None:
        box.label(text=error, icon="ERROR")
        return
    scanned = state.scanned_at != 0
    box.label(text=HELP)

    split = box.split(factor=0.14)
    split.label(text="Library")
    right = split.row()
    right.label(text=str(lib_dir))
    right.operator("pha.bulk_delete_scan", text="Rescan" if scanned else "Scan Library", icon="FILE_REFRESH")
    right.label(text=age_text(state.scanned_at) if scanned else "Not scanned yet")

    changed = scanned and ops.library_changed(state, lib_dir)
    if changed:
        box.label(text=ops.LIBRARY_CHANGED, icon="ERROR")  # only the Scan button stays usable
    body_col = box.column()
    body_col.enabled = (
        scanned and not changed
    )  # before a scan (or after the library changed) the rest is drawn disabled

    split = body_col.split(factor=0.14)
    split.label(text="Delete")
    row = split.row(align=True)
    for name, label in RES_TOGGLES:
        row.prop(state, name, text=label, toggle=True)

    split = body_col.split(factor=0.14)
    split.label(text="Type")
    right = split.split(factor=0.55)
    right.row().prop(state, "type_filter", expand=True)
    right.prop(state, "catalog_filter", text="")

    if scanned and not changed and not state.delete_resolutions:
        body_col.label(text="Choose the resolutions to delete")
    split = body_col.split(factor=0.14)
    split.label(text="Search")
    right = split.split(factor=0.5)
    right.prop(state, "search", text="", icon="VIEWZOOM")
    right.prop(state, "hide_complete", text="Hide assets with nothing to delete")

    list_col = body_col.column()
    bulk_common.draw_header(list_col, state)
    list_col.template_list("PHA_UL_bulk_assets", "bulk_delete", state, "items", state, "active_index", rows=12)

    s = bulk_state.summary(state)
    if scanned and s.total and not s.matching:
        body_col.label(text="No assets match these filters")
    elif scanned and not s.total:
        body_col.label(text="No downloaded assets found in this library")
    split = body_col.split(factor=0.5)
    split.label(text=s.counts_text())
    right = split.row()
    right.alignment = "RIGHT"
    right.label(
        text=f"{s.files:,} file{'' if s.files == 1 else 's'} · frees {s.bytes and ops.format_bytes(s.bytes) or '0 B'}"
        + (f" (+{s.unknown:,} unknown)" if s.unknown else "")
    )
    if scanned and ops.scan_info["unknown"]:
        body_col.label(
            text=f"{ops.scan_info['unknown']:,} assets cannot be deleted from: their file sizes are unknown. Fetch them to refresh."
        )
    if ops.last_report:
        body_col.label(text=ops.last_report)

    row = box.row()
    row.alert = True
    row.enabled = scanned and not changed and bool(state.delete_resolutions) and s.bytes > 0
    row.operator("pha.bulk_delete", icon="TRASH")


_registered_list = False


def register():
    """Registers the asset list and its state (when not already), then the Bulk Delete operators."""
    global _registered_list
    if not hasattr(bpy.types, "PHA_UL_bulk_assets"):
        UL_bulk_assets.register()
        _registered_list = True
    for cls in ops.classes:
        bpy.utils.register_class(cls)


def unregister():
    global _registered_list
    for cls in reversed(ops.classes):
        try:
            bpy.utils.unregister_class(cls)
        except RuntimeError:
            pass
    if _registered_list:  # only what this module registered itself
        UL_bulk_assets.unregister()
        _registered_list = False
