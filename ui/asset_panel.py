"""The one place an asset's controls are drawn.

Every location (Properties editor, 3D view Item tab, asset browser) calls draw_asset_header() and
draw_asset_panel() with a Target from utils/targets.py. `location` is "PROPERTIES", "VIEW3D" or "ASSET_BROWSER".
"""

import bpy
import types
from ..icons import get_icons
from ..ui import statusbar
from ..ui import asset_info_box
from ..utils import targets
from ..utils.targets import HDRI, TEXTURE, MODEL

PROPERTIES = "PROPERTIES"
VIEW3D = "VIEW3D"
ASSET_BROWSER = "ASSET_BROWSER"


def lod_suffix(target):
    """"LOD0", "LOD1", ... for a model collection that has levels of detail, else None."""
    if target.kind != MODEL or target.instance is None or target.id is None:
        return None
    ref = target.id.library_weak_reference
    if ref is None:
        return None
    lod_str = ref.id_name[-5:]  # _LOD0, _LOD1, etc
    if lod_str[:-1] == "_LOD" and lod_str[-1].isdigit():
        return lod_str[1:]
    return None


def resolution_of(target):
    """Resolution the asset is currently set to, as stored on the datablock ("1k" if never switched)."""
    if isinstance(target.id, bpy.types.Collection):
        fallback = target.instance.get("res", "1k") if target.instance is not None else "1k"
        return target.id.get("res", fallback)
    return target.id.get("res", "1k")


def resolution_menu(target):
    """Which resolution menu belongs to this target."""
    if target.kind == HDRI:
        return "PHA_MT_resolution_switch_hdri"
    if isinstance(target.id, bpy.types.Collection):
        return "PHA_MT_resolution_switch_model"
    return "PHA_MT_resolution_switch_texture"  # a texture, or a model made real


def draw_asset_header(layout, context, target):
    """PH icon, "Asset: <slug>", and on the right the LOD and resolution menus, or the download progress."""
    targets.set_target_context(layout, target)
    icons = get_icons()
    row = layout.row()
    row.label(text=f"Asset: {target.asset_id}", icon_value=icons["polyhaven"].icon_id)
    sub = row.row(align=True)
    sub.alignment = "RIGHT"
    if context.window_manager.pha_props.progress_total != 0:
        statusbar.ui(types.SimpleNamespace(layout=layout), context, statusbar=False)
    else:
        lod = lod_suffix(target)
        if lod:
            sub.menu("PHA_MT_lod_switch", text=lod)
        sub.menu(resolution_menu(target), text=resolution_of(target).upper())
        row.separator()  # Space at end


def draw_asset_panel(layout, context, target, location=PROPERTIES):
    """Body of the panel: the controls for this kind of asset, then the info box."""
    targets.set_target_context(layout, target)
    col = layout.column()
    if not target.editable and target.reason:
        col.label(text=target.reason, icon="LIBRARY_DATA_DIRECT")
    if target.kind == HDRI:
        draw_hdri_section(col, context, target, location)
    elif target.kind == TEXTURE:
        draw_texture_sections(col, context, target, location)
    else:
        draw_model_sections(col, context, target, location)
    draw_info_section(col, context, target, location)


def draw_hdri_section(layout, context, target, location):
    """HDRI controls (Rotation, Strength, Warmth, Tint...). Filled in by the HDRI controls package; nothing yet."""


def draw_texture_sections(layout, context, target, location):
    """Texture controls. Until the texture controls package fills this in, the two existing buttons."""
    row = layout.row()
    row.operator("pha.tex_scale_fix", icon="CON_SIZELIMIT")
    row.operator("pha.tex_displacement_setup", icon="MOD_DISPLACE")


def draw_model_sections(layout, context, target, location):
    """Model controls. Until the texture controls package fills this in, the existing Edit Asset button, which
    the Properties panels have always drawn (greyed out when the object is not an instance)."""
    if location == PROPERTIES or target.instance is not None:
        layout.operator("object.duplicates_make_real", text="Edit Asset", icon="GREASEPENCIL")


def draw_info_section(layout, context, target, location):
    asset_info_box.draw(None, context, layout, target.asset_id)
