import bpy
import os

preview_collections = {}


def previews_register():
    import bpy.utils.previews

    icons_dir = os.path.join(os.path.dirname(__file__), "icons")
    custom_icons = bpy.utils.previews.new()
    for f in os.listdir(icons_dir):
        if f.endswith(".png"):
            custom_icons.load(
                os.path.splitext(os.path.basename(f))[0],
                os.path.join(icons_dir, f),
                "IMAGE",
            )
    preview_collections["icons"] = custom_icons
    preview_collections["ring"] = bpy.utils.previews.new()  # the milestone ring, see set_ring()


def previews_unregister():
    for pcoll in preview_collections.values():
        bpy.utils.previews.remove(pcoll)
    preview_collections.clear()


def get_icons():
    return preview_collections["icons"]


def icon_pixels(name):
    """MAIN THREAD. A bundled icon's pixels as an h x w x 4 float32 numpy array in the preview's own layout (rows
    bottom-up, premultiplied alpha), or None. Reading image_size loads the file if Blender has not drawn it yet."""
    import numpy as np

    try:
        preview = get_icons()[name]
        w, h = preview.image_size
        pixels = np.empty(w * h * 4, np.float32)
        preview.image_pixels_float.foreach_get(pixels)
        return pixels.reshape(h, w, 4) if w and h else None
    except Exception:
        return None


_ring_serial = 0


def set_ring(pixels):
    """MAIN THREAD. Show `pixels` (h x w x 4 float32, see utils/milestone_ring.py) as the milestone ring and return its
    icon_id. Each image gets a new preview and the old one is freed, rather than new pixels written into the old one, so
    a new picture never depends on Blender noticing that the pixels of an icon it already drew have changed."""
    global _ring_serial
    _ring_serial += 1
    pcoll = preview_collections["ring"]
    old = list(pcoll)
    preview = pcoll.new(f"ring_{_ring_serial}")
    preview.image_size = (pixels.shape[1], pixels.shape[0])
    preview.image_pixels_float.foreach_set(pixels.ravel())
    for key in old:
        del pcoll[key]
    return preview.icon_id


def clear_ring():
    """MAIN THREAD. Free the milestone ring's preview."""
    pcoll = preview_collections.get("ring")
    if pcoll is not None:
        pcoll.clear()
