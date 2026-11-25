import bpy
from ..utils import targets
from ..ui import asset_panel


class PHA_PT_asset_hdri(bpy.types.Panel):
    bl_label = " "
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "world"
    bl_parent_id = "WORLD_PT_context_world"
    bl_options = {"HEADER_LAYOUT_EXPAND", "DEFAULT_CLOSED"}

    @classmethod
    def poll(self, context):
        return bool(targets.resolve_world(context, context.world))

    def draw_header(self, context):
        target = targets.resolve_world(context, context.world)
        if target:
            asset_panel.draw_asset_header(self.layout, context, target)

    def draw(self, context):
        target = targets.resolve_world(context, context.world)
        if target:
            asset_panel.draw_asset_panel(self.layout, context, target, asset_panel.PROPERTIES)
