import bpy
from ..utils import targets
from ..ui import asset_panel


class PHA_PT_view3d_asset(bpy.types.Panel):
    """The controls of the Poly Haven asset the active object belongs to, in the 3D view's Item tab."""

    bl_label = " "
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Item"
    bl_options = {"HEADER_LAYOUT_EXPAND"}

    @classmethod
    def poll(self, context):
        return bool(targets.resolve_item_target(context))

    def draw_header(self, context):
        target = targets.resolve_item_target(context)
        if target:
            asset_panel.draw_asset_header(self.layout, context, target)

    def draw(self, context):
        target = targets.resolve_item_target(context)
        if target:
            asset_panel.draw_asset_panel(self.layout, context, target, asset_panel.VIEW3D)
