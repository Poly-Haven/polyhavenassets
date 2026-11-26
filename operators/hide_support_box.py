import bpy
from ..utils import support_box


class PHA_OT_hide_support_box(bpy.types.Operator):
    bl_idname = "pha.hide_support_box"
    bl_label = "Hide"
    bl_description = "Don't show this message again"
    bl_options = {"INTERNAL"}

    def execute(self, context):
        support_box.hide()
        return {"FINISHED"}
