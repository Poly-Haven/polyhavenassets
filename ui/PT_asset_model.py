import bpy
import logging
from ..utils import targets
from ..ui import asset_panel

log = logging.getLogger(__name__)


class PHA_PT_asset_model_base:
    bl_label = " "
    bl_space_type = "PROPERTIES"
    bl_region_type = "WINDOW"
    bl_context = "data"
    bl_parent_id = "OBJECT_PT_context_object"
    bl_options = {"HEADER_LAYOUT_EXPAND", "DEFAULT_CLOSED"}

    @classmethod
    def model_target(self, context):
        obj = context.object
        if obj is None:
            return None
        return targets.resolve_collection(context, obj.instance_collection, obj, "material")

    @classmethod
    def poll(self, context):
        return bool(self.model_target(context))

    def draw_header(self, context):
        target = self.model_target(context)
        if target:
            asset_panel.draw_asset_header(self.layout, context, target)

    def draw(self, context):
        target = self.model_target(context)
        if target:
            asset_panel.draw_asset_panel(self.layout, context, target, asset_panel.PROPERTIES)


class PHA_PT_asset_model(bpy.types.Panel, PHA_PT_asset_model_base):
    bl_label = " "


def material_model_target(context):
    target = targets.resolve_material(context, context.material)
    return target if target and target.kind == targets.MODEL else None


class PHA_PT_asset_model_eevee(bpy.types.Panel, PHA_PT_asset_model_base):
    bl_context = "material"
    bl_parent_id = "EEVEE_MATERIAL_PT_context_material"

    @classmethod
    def model_target(self, context):
        return material_model_target(context)


class PHA_PT_asset_model_cycles(bpy.types.Panel, PHA_PT_asset_model_base):
    bl_context = "material"
    bl_parent_id = "CYCLES_PT_context_material"

    @classmethod
    def model_target(self, context):
        return material_model_target(context)
