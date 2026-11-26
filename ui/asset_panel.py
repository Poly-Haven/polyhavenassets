"""The one place an asset's controls are drawn.

Every location (Properties editor, 3D view Item tab, asset browser) calls draw_asset_header() and
draw_asset_panel() with a Target from utils/targets.py. `location` is "PROPERTIES", "VIEW3D" or "ASSET_BROWSER".

Each group of controls is a layout panel with a small reset button in its header. The control rows are plain props
of the pha_* proxy properties (props.py). A control the engines report unavailable is drawn greyed out, and a
section with nothing available is replaced by one greyed line with the reason.
"""

import bpy
import types
from ..icons import get_icons
from ..ui import statusbar
from ..ui import asset_info_box
from ..utils import control_sections as sections
from ..utils import hdri_controls
from ..utils import targets
from ..utils import tex_controls
from ..utils import tex_tree
from ..utils.targets import HDRI, TEXTURE, MODEL

PROPERTIES = "PROPERTIES"
VIEW3D = "VIEW3D"
ASSET_BROWSER = "ASSET_BROWSER"


def lod_suffix(target):
    """ "LOD0", "LOD1", ... for a model collection that has levels of detail, else None."""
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
    """PH icon, slug, and on the right the LOD and resolution menus, or the download progress."""
    targets.set_target_context(layout, target)
    icons = get_icons()
    row = layout.row()
    row.label(text=target.asset_id, icon_value=icons["polyhaven"].icon_id)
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
    """Body of the panel: for a model Edit Asset, then the info box, then the controls for this kind of asset."""
    targets.set_target_context(layout, target)
    col = layout.column()
    if target.kind == MODEL:
        draw_edit_asset(col, target, location)
    draw_info_section(col, context, target, location)
    if not target.editable and target.reason:
        col.label(text=target.reason, icon="LIBRARY_DATA_DIRECT")
    if target.kind == HDRI:
        draw_hdri_section(col, context, target, location)
    elif target.kind == TEXTURE:
        draw_texture_sections(col, context, target, location)
    else:
        draw_model_sections(col, context, target, location)


# --- Building blocks ------------------------------------------------------------------------------------------


def _layout_style(layout, location):
    """Label column on the left in the wide editors; labels inside the widgets in the narrow asset browser."""
    layout.use_property_split = location != ASSET_BROWSER
    layout.use_property_decorate = False


def _info_line(layout, text):
    layout.separator()
    row = layout.row()
    row.enabled = False
    row.label(text=text, icon="INFO")


def _draw_reset(header, target, section):
    """Small icon-only reset button at the right of a sub-panel header; greyed out while the section is at its
    defaults (or cannot be changed)."""
    targets.set_target_context(header, target)
    sub = header.row()
    sub.alignment = "RIGHT"
    sub.enabled = target.editable and not sections.is_default(target, section)
    sub.operator("pha.reset_adjustments", text="", icon="LOOP_BACK", emboss=False).section = section


def _section(layout, target, idname, title, section, location, default_closed=False):
    """A sub-panel with a reset button. Returns its body layout, or None while it is collapsed."""
    header, body = layout.panel(idname, default_closed=default_closed)
    header.label(text=title)
    if section is not None:
        _draw_reset(header, target, section)
    if body is None:
        return None
    _layout_style(body, location)
    return body


def _rows(body, editable, reason, rows):
    """Draw `rows`, a list of (control, draw function). Rows whose control is unavailable are greyed out; if none is
    available the rows are replaced by the first one's reason. `reason(control)` is "" for a usable control."""
    if editable and all(reason(c) for c, _ in rows):
        _info_line(body, reason(rows[0][0]))
        return
    for control, draw in rows:
        sub = body.column()
        sub.enabled = editable and not reason(control)
        draw(sub)


# --- HDRI -----------------------------------------------------------------------------------------------------


def draw_hdri_section(layout, context, target, location):
    """Adjust: [Rotation] [Strength, Gamma] [Warmth, Tint, Saturation], with Mirror under Rotation. The four
    controls that always existed are drawn from the group node's own sockets (so they can be keyframed); Gamma,
    Saturation and Mirror go through the pha_hdri_* proxies, which add them to an older group on first change."""
    world = target.id
    node = hdri_controls.find_group_node(world)
    if node is None and hdri_controls.has_legacy_group(world):
        return  # a world from before Feb 2023: nothing to adjust, and nothing wrong with it
    header, body = layout.panel("pha_hdri_adjust", default_closed=False)
    header.label(text="Adjust")
    if node is not None:
        _draw_reset(header, target, sections.ADJUST)
    if body is None:
        return
    _layout_style(body, location)
    ok, reason = hdri_controls.check_editable(world)
    if node is None:
        _info_line(body, reason)
        return

    def socket(col, name):
        sock = node.inputs.get(name)  # the group may have lost an input (renamed or removed by hand): skip its row
        if sock is not None:
            col.prop(sock, "default_value", text=name)

    col = body.column()
    col.enabled = ok
    group = col.column(align=True)
    socket(group, hdri_controls.ROTATION)
    col.prop(world, "pha_hdri_mirror", text="Mirror")
    col.separator()
    group = col.column(align=True)
    socket(group, hdri_controls.STRENGTH)
    group.prop(world, "pha_hdri_gamma", text="Gamma")
    col.separator()
    group = col.column(align=True)
    socket(group, hdri_controls.WARMTH)
    socket(group, hdri_controls.TINT)
    group.prop(world, "pha_hdri_saturation", text="Saturation")


# --- Texture --------------------------------------------------------------------------------------------------


def draw_texture_sections(layout, context, target, location):
    """Mapping, Surface and Adjust, each with its own reset."""
    info = tex_tree.analyse(target.id)
    draw_mapping_section(layout, context, target, info, location)
    draw_surface_section(layout, context, target, info, location)
    draw_adjust_section(layout, target, info, location)


def draw_projection_rows(layout, context, target, info, location):
    """The Projection row: a full-width expanded enum (UV | Box | World Box), without label column or icons."""
    col = layout.column()
    col.enabled = target.editable and info.available(tex_tree.PROJECTION)
    row = col.row()
    row.use_property_split = False
    row.prop(target.id, "pha_projection", expand=True)


def draw_mapping_section(layout, context, target, info, location):
    body = _section(layout, target, "pha_tex_mapping", "Mapping", sections.MAPPING, location)
    if body is None:
        return
    material = target.id
    box = info.projection in (tex_tree.BOX, tex_tree.WORLD_BOX)
    if info.available(tex_tree.PROJECTION) or not target.editable:
        draw_projection_rows(body, context, target, info, location)

    fix_in_row = info.available(tex_tree.TILING)

    def tiling(col):
        row = col.row(align=True)
        row.prop(material, "pha_tiling")
        if fix_in_row:
            row.operator("pha.tex_scale_fix", text="", icon="CON_SIZELIMIT")

    if box:
        rows = [
            (tex_tree.SIZE, lambda col: col.prop(material, "pha_size")),
            (tex_tree.BOX_BLEND, lambda col: col.prop(material, "pha_box_blend", slider=True)),
        ]
    else:
        rows = [(tex_tree.TILING, tiling), (tex_tree.ROTATION, lambda col: col.prop(material, "pha_rotation"))]
    _rows(body, target.editable, info.reason, rows)
    if not box and not fix_in_row:
        # Fix Texture Scale never needed the Tiling control (v1.2.3 had it whatever the Mapping looked like): without
        # the Tiling row to sit in, it is drawn on its own
        col = body.column()
        col.enabled = target.editable
        col.operator("pha.tex_scale_fix", icon="CON_SIZELIMIT")


def draw_surface_section(layout, context, target, info, location):
    body = _section(layout, target, "pha_tex_surface", "Surface", sections.SURFACE, location)
    if body is None:
        return
    material = target.id
    mode = info.surface_mode()
    modes = info.surface_modes()

    def detail(col):
        row = col.row()
        row.use_property_split = False
        row.enabled = len(modes) > 1 or not target.editable  # one map only: nothing to choose
        row.prop(material, "pha_surface_mode", expand=True)

    rows = [(tex_tree.SURFACE_MODE, detail)]
    if mode != tex_tree.DISPLACEMENT and info.normal_maps:
        rows.append((tex_tree.NORMAL_STRENGTH, lambda col: col.prop(material, "pha_normal_strength")))
    if mode != tex_tree.NORMAL and info.displacement is not None:
        rows.append((tex_tree.DISPLACEMENT_SCALE, lambda col: col.prop(material, "pha_displacement_scale")))
    _rows(body, target.editable, info.reason, rows)
    if mode in (tex_tree.BOTH, tex_tree.DISPLACEMENT) and info.displacement is not None:
        if not sections.has_subdivision(context, material):
            col = body.column()
            col.enabled = target.editable
            col.label(text="Needs a subdivided mesh", icon="INFO")
            col.operator("pha.tex_displacement_setup", text="Set Up Displacement…", icon="MOD_DISPLACE")


def draw_adjust_section(layout, target, info, location, summary=None):
    """Brightness, Saturation, Tint, Roughness: of a texture's material (`info`, its analysis), or, when `summary`
    (utils/control_sections.ModelSummary) is given, of all of a model's materials."""
    body = _section(layout, target, "pha_adjust", "Adjust", sections.ADJUST, location)
    if body is None:
        return
    owner = target.id
    prefix = "pha_" if summary is None else "pha_model_"

    def slider(control, name):
        return control, lambda col: col.prop(owner, prefix + name, slider=True)

    def tint(col):
        # no label column here: the label sits in the row with the swatch, not on a line of its own
        if location == ASSET_BROWSER:
            row = col.row()
            row.label(text="Tint")
            row.prop(owner, prefix + "tint", text="")
        else:
            col.prop(owner, prefix + "tint")

    rows = [
        slider(tex_tree.BRIGHTNESS, "brightness"),
        slider(tex_tree.SATURATION, "saturation"),
        (tex_tree.TINT, tint),
        slider(tex_tree.ROUGHNESS, "roughness"),
    ]
    if summary is None:
        reason = info.reason
    else:

        def reason(control):
            if summary.support[control]:
                return ""
            return tex_controls.reason_model(summary.materials(), control)

    _rows(body, target.editable, reason, rows)


# --- Model ----------------------------------------------------------------------------------------------------


def draw_edit_asset(layout, target, location):
    """Edit Asset, at the top of a model's panel (as the Properties panels have always drawn it: greyed out when the
    object is not an instance)."""
    if location == PROPERTIES or target.instance is not None:
        layout.operator("object.duplicates_make_real", text="Edit Asset", icon="GREASEPENCIL")


def draw_model_sections(layout, context, target, location):
    """The Adjust controls for all of the model's materials. Models have no Mapping or Surface."""
    summary = sections.model_summary(target)
    draw_adjust_section(layout, target, None, location, summary)
    if summary.total > 1:
        supported = max(summary.support.values())
        if supported == summary.total:
            _info_line(layout, f"Applies to all {summary.total} materials")
        else:
            _info_line(layout, f"Applies to {supported} of {summary.total} materials")


def draw_info_section(layout, context, target, location):
    if location == ASSET_BROWSER:
        asset_info_box.draw(None, context, layout, target.asset_id)
    else:
        header, body = layout.panel("pha_info", default_closed=True)
        header.label(text="Info")
        if body is not None:
            asset_info_box.draw(None, context, body, target.asset_id)
