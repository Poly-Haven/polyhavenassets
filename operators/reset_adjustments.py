import bpy
import logging
from ..utils import control_sections as sections
from ..utils import targets

log = logging.getLogger(__name__)


def section_target(context):
    """The asset a reset button belongs to: what its panel passed with layout.context_pointer_set, else the
    material, the instanced model or the world of the Properties editor."""
    id = getattr(context, targets.POINTER_ID, None)
    if id is not None:
        return targets.resolve_id(context, id, getattr(context, targets.POINTER_OBJECT, None))
    obj = getattr(context, "object", None)
    return (
        targets.resolve_material(context, getattr(context, "material", None))
        or (obj is not None and targets.resolve_collection(context, obj.instance_collection, obj, "material"))
        or targets.resolve_world(context, getattr(context, "world", None))
        or None
    )


class PHA_OT_reset_adjustments(bpy.types.Operator):
    bl_idname = "pha.reset_adjustments"
    bl_label = "Reset"
    bl_description = "Put the controls of this section back to how the asset was imported"
    bl_options = {"REGISTER", "UNDO"}

    section: bpy.props.EnumProperty(
        items=[
            (sections.ADJUST, "Adjust", "Colour, roughness and the other adjustments"),
            (sections.MAPPING, "Mapping", "Tiling and rotation"),
            (sections.SURFACE, "Surface", "Surface detail, normal strength and displacement"),
        ],
        name="Section",
        default=sections.ADJUST,
        options={"SKIP_SAVE"},
    )

    @classmethod
    def poll(self, context):
        return section_target(context) is not None

    def execute(self, context):
        target = section_target(context)
        if target is None:
            return {"CANCELLED"}
        if not target.editable:
            self.report({"WARNING"}, target.reason)
            return {"CANCELLED"}
        sections.reset(target, self.section)
        for area in context.screen.areas if context.screen else ():
            area.tag_redraw()
        return {"FINISHED"}
