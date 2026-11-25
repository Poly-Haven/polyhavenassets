"""Tiny equirectangular renders of the world, shared by test_hdri_controls.py and the add-on-disabled subprocess
(hdri_render_helper.py). Runs inside Blender. Nothing here depends on the add-on."""

import math
import sys
from pathlib import Path

import bpy

PERSPECTIVE_FOV = 150  # Degrees, the EEVEE camera
W, H = 65, 17  # Odd width: one pixel column looks exactly at the centre of the panorama


def make_env_image(path, width=64, height=32):
    """Write a float image whose red is u and green is v (a coordinate-encoded HDR) and return the saved path."""
    img = bpy.data.images.new("ph_test_env", width, height, alpha=False, float_buffer=True)
    img.colorspace_settings.name = "Non-Color"  # Write the values as they are
    pixels = []
    for y in range(height):
        for x in range(width):
            pixels += [(x + 0.5) / width, (y + 0.5) / height, 0.25, 1.0]
    img.pixels.foreach_set(pixels)
    img.filepath_raw = str(path)
    img.file_format = "OPEN_EXR"
    img.save()
    bpy.data.images.remove(img)
    return str(path)


def engines():
    """(label, engine id) for Cycles and the EEVEE of this build."""
    items = [i.identifier for i in bpy.types.RenderSettings.bl_rna.properties["engine"].enum_items]
    eevee = "BLENDER_EEVEE_NEXT" if "BLENDER_EEVEE_NEXT" in items else "BLENDER_EEVEE"
    return [("cycles", "CYCLES"), ("eevee", eevee)]


def render(engine, out_path, scene=None):
    """Render the scene's world through a camera at the origin that looks at the centre of the panorama
    (towards +X, where the world's Environment Texture has u = 0.5) with an equirectangular lens (Cycles) or a very wide
    perspective one (EEVEE). Returns [(r, g, b)] row-major."""
    scene = scene or bpy.context.scene
    if scene.camera is None:
        cam_data = bpy.data.cameras.new("ph_test_cam")
        cam = bpy.data.objects.new("ph_test_cam", cam_data)
        scene.collection.objects.link(cam)
        scene.camera = cam
    cam = scene.camera
    cam.location = (0, 0, 0)
    cam.rotation_euler = (math.radians(90), 0, math.radians(-90))  # looks along +X, up is +Z
    if engine == "CYCLES":
        cam.data.type = "PANO"
        cam.data.panorama_type = "EQUIRECTANGULAR"
        for attr, value in (("latitude_min", -math.pi / 2), ("latitude_max", math.pi / 2), ("longitude_min", -math.pi), ("longitude_max", math.pi)):
            if hasattr(cam.data, attr):
                setattr(cam.data, attr, value)
    else:
        # EEVEE ignores panoramic lenses (it renders them as perspective), so look through a very wide perspective one
        cam.data.type = "PERSP"
        cam.data.sensor_fit = "HORIZONTAL"
        cam.data.angle = math.radians(PERSPECTIVE_FOV)
    scene.render.engine = engine
    scene.render.resolution_x, scene.render.resolution_y, scene.render.resolution_percentage = W, H, 100
    scene.render.film_transparent = False
    scene.render.filter_size = 0.01
    if engine == "CYCLES":
        scene.cycles.device = "CPU"
        scene.cycles.samples = 1
        scene.cycles.use_denoising = False
        scene.cycles.filter_width = 0.01
    else:
        for attr in ("taa_render_samples",):
            if hasattr(scene.eevee, attr):
                setattr(scene.eevee, attr, 1)
    scene.render.image_settings.file_format = "OPEN_EXR"
    scene.render.image_settings.color_depth = "32"
    scene.render.filepath = str(out_path)
    bpy.ops.render.render(write_still=True)
    img = bpy.data.images.load(str(out_path) if str(out_path).endswith(".exr") else str(out_path) + ".exr")
    try:
        data = list(img.pixels)
    finally:
        bpy.data.images.remove(img)
    return [tuple(data[i : i + 3]) for i in range(0, len(data), 4)]


def column(pixels, x):
    return [pixels[y * W + x] for y in range(H)]


def max_diff(a, b):
    return max(abs(p - q) for pa, pb in zip(a, b) for p, q in zip(pa, pb))


def image_centre_x(pixels):
    """Sub-pixel column, on the equator row, where the HDR's centre (red = u = 0.5) appears; None if not in view."""
    row = [pixels[(H // 2) * W + x][0] - 0.5 for x in range(W)]
    for x in range(W - 1):
        if row[x] == 0.0:
            return float(x)
        if row[x] * row[x + 1] < 0 and abs(row[x] - row[x + 1]) < 0.5:  # a crossing, not the wrap at the seam
            return x + row[x] / (row[x] - row[x + 1])
    return None
