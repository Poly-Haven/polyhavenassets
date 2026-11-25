import bpy
from ..icons import get_icons
from ..utils import targets
from ..ui import asset_panel

TYPE_NAMES = {targets.HDRI: "HDRI", targets.TEXTURE: "Texture", targets.MODEL: "Model"}


def draw_title(layout, context, target):
    """Boxed title row: the asset and, once it is in this file, its resolution menu (else its type, greyed out)."""
    box = layout.box()
    targets.set_target_context(box, target)  # before the rows exist: a sub-layout inherits pointers only when it is created
    row = box.row()
    row.label(text=target.asset_id, icon_value=get_icons()["polyhaven"].icon_id)
    sub = row.row()
    sub.alignment = "RIGHT"
    if target.id is None:
        sub.enabled = False
        sub.label(text=TYPE_NAMES[target.kind])
    else:
        sub.menu(asset_panel.resolution_menu(target), text=asset_panel.resolution_of(target).upper())


class PHA_PT_browser_asset(bpy.types.Panel):
    """The active asset of the asset browser: its info always, and its controls once it is in this file."""

    bl_label = "Poly Haven Asset"
    bl_space_type = "FILE_BROWSER"
    bl_region_type = "TOOLS"
    bl_options = {"HIDE_HEADER"}
    bl_order = 0  # PHA_PT_sidebar is 10; the catalog tree is a header-less C panel and stays above both

    @classmethod
    def poll(self, context):
        area = context.area
        return area is not None and area.ui_type == "ASSETS" and targets.resolve_asset_in_file(context) is not None

    def draw(self, context):
        target = targets.resolve_asset_in_file(context)
        if target is None:
            return
        draw_title(self.layout, context, target)
        if target.id is None:
            asset_panel.draw_info_section(self.layout, context, target, asset_panel.ASSET_BROWSER)
        else:
            asset_panel.draw_asset_panel(self.layout, context, target, asset_panel.ASSET_BROWSER)
