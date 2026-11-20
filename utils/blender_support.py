import bpy

# This add-on is frozen at Blender 5.3. Newer versions are served by the Poly Haven extension.
LAST_SUPPORTED = (5, 3)
DOCS_URL = "https://docs.polyhaven.com/en/guides/blender-addon"


def is_unsupported_blender():
    return tuple(bpy.app.version[:2]) > LAST_SUPPORTED


def draw_unsupported_warning(layout):
    """A warning that can't be dismissed, shown only on Blender versions after LAST_SUPPORTED."""
    if not is_unsupported_blender():
        return
    box = layout.box()
    col = box.column(align=True)
    col.label(text="This version of the Poly Haven add-on doesn't support Blender 5.4 and newer.", icon="ERROR")
    col.label(text="Please install the new Poly Haven extension instead.")
    col.separator()
    col.operator("wm.url_open", text="How to install the extension", icon="URL").url = DOCS_URL
