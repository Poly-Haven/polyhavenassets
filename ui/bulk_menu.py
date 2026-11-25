import bpy


def draw_row(layout):
    """The "Bulk Download..." row of the Fetch dropdown, for PHA_MT_pull_by_type.draw to call. Silent until the
    operator is registered."""
    if hasattr(bpy.types, "PHA_OT_bulk_download_prepare"):
        layout.operator("pha.bulk_download_prepare", icon="IMPORT")
