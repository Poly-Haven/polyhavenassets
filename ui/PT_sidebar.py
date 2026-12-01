import bpy
import textwrap
import logging
from .. import ephemeral
from .. import icons
from ..constants import patreon_url
from ..utils.dpi_factor import dpi_factor
from ..utils.blender_support import draw_unsupported_warning
from ..utils.early_access import early_access
from ..utils import support_box
from .. import addon_updater_ops

log = logging.getLogger(__name__)


def paragraph(text, width, layout, align="CENTER"):
    wrapp = textwrap.TextWrapper(width=round(width / 6.5))
    layout.separator()
    textcol = layout.column(align=True)
    textcol.scale_y = 0.7
    for line in text.split("\n"):
        if not line:
            textcol.separator()
            continue
        for wrapped in wrapp.wrap(text=line):
            row = textcol.row(align=True)
            row.alignment = align
            row.label(text=wrapped)


def _is_valid_builtin_icon(name):
    try:
        enum_items = bpy.types.UILayout.bl_rna.functions["operator"].parameters["icon"].enum_items
        return name in enum_items
    except (KeyError, AttributeError):
        return False


def _operator_exists(idname):
    try:
        category, name = idname.split(".", 1)
        return hasattr(getattr(bpy.ops, category), name)
    except (ValueError, AttributeError):
        return False


def _news_button_icon_kwargs(icon, icons_coll):
    """Resolve a news button icon: bundled icon file first, then a built-in icon
    name, else nothing (failing silently with a warning)."""
    if not icon:
        return {}
    if icon in icons_coll:
        return {"icon_value": icons_coll[icon].icon_id}
    if _is_valid_builtin_icon(icon):
        return {"icon": icon}
    log.warning(f"News button icon '{icon}' is neither a bundled icon nor a built-in Blender icon")
    return {}


def draw_news(layout, context, news_item):
    i = icons.get_icons()
    box = layout.box()
    col = box.column(align=True)

    header = col.row(align=True)
    header.label(text=news_item.get("title", ""), icon_value=i["polyhaven"].icon_id)
    header.operator("pha.dismiss_news", text="", icon="PANEL_CLOSE", emboss=False).key = news_item.get("key", "")

    content = news_item.get("content", "")
    if content:
        width = context.region.width / dpi_factor()
        align = "LEFT" if news_item.get("align") == "left" else "CENTER"
        paragraph(content, width, col, align=align)

    button = news_item.get("button")
    if button and button.get("text") and button.get("target"):
        col.separator()
        text = button["text"]
        target = button["target"]
        kwargs = _news_button_icon_kwargs(button.get("icon"), i)
        if target.startswith("http"):
            col.operator("wm.url_open", text=text, **kwargs).url = target
        elif _operator_exists(target):
            col.operator(target, text=text, **kwargs)
        else:
            log.warning(f"News button target '{target}' is not a URL or a known operator, so the button is skipped")


# template_icon draws a preview 4 px in from each side of its scale x 20 px square: 64 px at UI scale 1
RING_SCALE = 3.6


VAULTS_URL = "https://polyhaven.com/vaults"


def _layout_has(name):
    """Whether this Blender's UILayout has a method (link: 5.2+, label_multiline: 5.3+, label_markdown: only some 5.3
    builds, so the version says nothing). hasattr on the class says no to all, they are only in its RNA."""
    return name in bpy.types.UILayout.bl_rna.functions


def draw_milestone_ring(layout, context, ring):
    """The funding milestone ring (an image made when the fetch finished, see utils/milestone_ring.py) with four
    lines beside it (a title, the next goal, how far off it is, what it unlocks). Reads only what the fetch left in
    ephemeral."""
    # A split whose first column is the ring's square, not a row: in a row a long goal name takes width from the
    # image's slot and shrinks it. The panel's layout is the region less 9 px each side, and align=True leaves no gap
    # between the columns, so the labels get the rest of the width.
    # The UI scale itself: dpi_factor() also multiplies in the line width, which doubles it again at scale 2
    layout.separator(type="LINE")
    dpi = bpy.context.preferences.system.ui_scale or 1.0  # 0 in background mode
    slot = RING_SCALE * 20 * dpi
    split = layout.split(factor=min(0.5, slot / max(1, context.region.width - 18 * dpi)), align=True)
    split.template_icon(icon_value=ring["icon_id"], scale=RING_SCALE)
    goal, headline, unlock = ring["lines"]
    link = ring.get("link")
    col = split.column(align=True)
    col.label(text="Poly Haven Roadmap")
    if not link:
        col.label(text=f"Next: {goal}")
    elif _layout_has("label_markdown"):
        col.label_markdown(text=f"Next: [{goal}]({link})")
    else:
        col.operator("wm.url_open", text=f"Next: {goal}").url = link
    if _layout_has("label_markdown"):
        col.label_markdown(text=f"### **{headline}**")
        row = col.row()
        row.active = False
        head, _, word = unlock.rpartition(" ")
        row.label_markdown(text=f"{head} [{word}]({VAULTS_URL})")
    else:
        col.label(text=headline)
        row = col.row()
        row.active = False
        row.label(text=unlock)


class PHA_PT_sidebar(bpy.types.Panel):

    bl_label = "Poly Haven"
    bl_space_type = "FILE_BROWSER"
    bl_region_type = "TOOLS"
    bl_options = {"HIDE_HEADER"}
    bl_order = 10  # after PHA_PT_browser_asset (0), which comes after Blender's own catalog tree

    @classmethod
    def poll(self, context):
        lib_ref = getattr(context.space_data.params, "asset_library_ref", None)  # Blender < 4.0
        lib_ref = getattr(context.space_data.params, "asset_library_reference", lib_ref)  # Blender > 4.0
        return context.area.ui_type == "ASSETS" and lib_ref.lower() == "poly haven"

    def draw(self, context):
        addon_updater_ops.check_for_update_background()
        layout = self.layout

        draw_unsupported_warning(layout)

        if ephemeral.recently_downloaded:
            box = layout.box()
            col = box.column(align=True)
            row = col.row()
            row.label(text="Recently downloaded:", icon="IMPORT")
            if context.space_data.params.filter_search:
                row.operator("pha.go_to_asset", text="Clear Search", icon="PANEL_CLOSE").asset = ""
            list_size = 10
            recently_downloaded = list(reversed(ephemeral.recently_downloaded))
            for asset in (
                recently_downloaded
                if context.window_manager.pha_props.show_more_recent
                else recently_downloaded[:list_size]
            ):
                row = col.row(align=True)
                row.alignment = "RIGHT"
                row.operator("pha.go_to_asset", text=f"{asset} →", emboss=False).asset = asset
            if len(recently_downloaded) > list_size:
                col.prop(
                    context.window_manager.pha_props,
                    "show_more_recent",
                    text="",
                    icon="TRIA_UP" if context.window_manager.pha_props.show_more_recent else "TRIA_DOWN",
                )
            layout.separator()

        if not early_access and not support_box.is_hidden():  # We don't need to nag existing supporters :)
            i = icons.get_icons()
            col = layout.column()
            sidebar_width = 10000
            for region in context.area.regions:
                if region.type == "TOOLS":
                    sidebar_width = region.width / dpi_factor()
            n = ephemeral.ea_assets
            for text in (
                "Everything in this library is free and CC0, funded by people like you on Patreon.",
                (
                    f"Donate $3 to get early access to {n:,} more assets before anyone else."
                    if n
                    else "Donate $3 to get early access to more assets before anyone else."
                ),
            ):
                if _layout_has("label_multiline"):
                    col.separator()
                    col.label_multiline(text=text, alignment="CENTER")
                else:
                    paragraph(text, sidebar_width, col)
            col.separator()
            row = col.row()
            row.scale_y = 1.5
            row.operator("wm.url_open", text="Support us on Patreon", icon_value=i["heart"].icon_id).url = patreon_url(
                "sidebar"
            )
            col.operator("pha.hide_support_box", text="Already a patron? Hide this", emboss=False)
            col.separator()

        addon_updater_ops.update_notice_box_ui(self, context)

        if ephemeral.news_item:
            draw_news(layout, context, ephemeral.news_item)

        if ephemeral.milestone_ring:
            draw_milestone_ring(layout, context, ephemeral.milestone_ring)
