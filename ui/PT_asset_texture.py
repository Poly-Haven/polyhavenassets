import bpy
import logging
from ..utils import targets
from ..ui import asset_panel

log = logging.getLogger(__name__)


def texture_target(context):
    target = targets.resolve_material(context, context.material)
    return target if target and target.kind == targets.TEXTURE else None


class PHA_PT_asset_texture:
    bl_label = " "
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "material"
    bl_options = {"HEADER_LAYOUT_EXPAND", "DEFAULT_CLOSED"}

    @classmethod
    def poll(self, context):
        return bool(texture_target(context))

    def draw_header(self, context):
        target = texture_target(context)
        if target:
            asset_panel.draw_asset_header(self.layout, context, target)

    def draw(self, context):
        target = texture_target(context)
        if target:
            asset_panel.draw_asset_panel(self.layout, context, target, asset_panel.PROPERTIES)


class PHA_PT_asset_texture_eevee(bpy.types.Panel, PHA_PT_asset_texture):
    bl_parent_id = "EEVEE_MATERIAL_PT_context_material"


class PHA_PT_asset_texture_cycles(bpy.types.Panel, PHA_PT_asset_texture):
    bl_parent_id = "CYCLES_PT_context_material"
