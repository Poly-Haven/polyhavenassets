import bpy

from ..utils import bulk_remember


class PHA_OT_bulk_download_reset(bpy.types.Operator):
    bl_idname = "pha.bulk_download_reset"
    bl_label = "Start Over"
    bl_description = "Reset the resolutions, filters, sort and selection to their defaults. No files are deleted"
    bl_options = {"INTERNAL"}

    def execute(self, context):
        bulk_remember.reset(context.window_manager.pha_props.bulk_download)
        return {"FINISHED"}
