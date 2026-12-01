"""The funding milestone ring of the asset browser sidebar, drawn into a pixel buffer with numpy (Blender bundles numpy,
not PIL). Pure numpy, no bpy: it can run in a worker thread, and in the tests without a window.

The buffer is in the layout ImagePreview.image_pixels_float uses: rows bottom-up, RGBA in display (sRGB) values, alpha
premultiplied. template_icon blends previews as premultiplied (the add-on's own PNG icons read back premultiplied too):
a straight-alpha buffer draws every partly transparent pixel too light, a light fringe on each anti-aliased edge.
"""

import logging

import numpy as np

log = logging.getLogger(__name__)

SIZE = 192  # drawn at 64 px times the UI scale, so it is only ever scaled down up to UI scale 3
ACCENT = (190 / 255, 111 / 255, 1.0)  # the site accent, #BE6FFF
# A neutral grey at half alpha rather than a colour from the theme: over Blender's dark panel it is a dim track a little
# lighter than the panel, over the light theme's one a little darker, so the ring needs no redraw when the theme changes
TRACK = (0.38, 0.38, 0.38, 0.5)
THICKNESS = 0.125  # band width as a share of the size: 8 px of a 64 px ring
ICON_MARGIN = 4  # px of clear space an icon keeps between itself and the band, at the least


def _coverage(distance, half_width):
    """Anti-aliasing by distance: 1 inside the band, 0 outside, a 1 px ramp across its edge."""
    return np.clip(half_width - distance + 0.5, 0.0, 1.0)


def ring_pixels(fraction, icon=None, size=SIZE, accent=ACCENT, track=TRACK, thickness=THICKNESS):
    """A size x size x 4 float32 buffer: a dim full-circle track, an arc in the accent colour from 12 o'clock clockwise
    for `fraction` (clamped to 0..1) with round ends, and `icon` (h x w x 4, premultiplied, bottom-up) composited in the
    centre. An icon wider or taller than the ring's hole less ICON_MARGIN is left out, with a warning."""
    fraction = min(1.0, max(0.0, float(fraction)))
    rows, cols = np.mgrid[0:size, 0:size].astype(np.float32)
    centre = size / 2
    dx = cols + 0.5 - centre
    dy = rows + 0.5 - centre  # rows are bottom-up, so this points up
    radius = np.hypot(dx, dy)
    half = size * thickness / 2
    mid = centre - 1 - half  # 1 px margin so the outer edge's ramp is not cut off
    track_cov = _coverage(np.abs(radius - mid), half)

    if fraction >= 1.0:
        arc_cov = track_cov
    elif fraction <= 0.0:
        arc_cov = np.zeros_like(track_cov)
    else:
        angle = np.mod(np.arctan2(dx, dy), 2 * np.pi)  # 0 at 12 o'clock, growing clockwise
        end = fraction * 2 * np.pi
        # Inside the swept angle the distance is to the band's centre line; outside it, to the nearer end, which gives
        # round ends
        ends = [(0.0, mid), (mid * np.sin(end), mid * np.cos(end))]
        to_end = np.minimum(*[np.hypot(dx - ex, dy - ey) for ex, ey in ends])
        distance = np.where(angle <= end, np.abs(radius - mid), to_end)
        arc_cov = _coverage(distance, half)

    # One band: alpha is the track's coverage, and the arc replaces the track's colour inside it (an arc composited over
    # the track would double the alpha on the anti-aliased edges and thicken them)
    arc_cov = np.minimum(arc_cov, track_cov)
    track_alpha = track_cov * track[3]
    alpha = arc_cov + (track_cov - arc_cov) * track[3]
    out = np.empty((size, size, 4), np.float32)
    for c in range(3):
        out[..., c] = arc_cov * accent[c] + (track_alpha - arc_cov * track[3]) * track[c]
    out[..., 3] = alpha

    if icon is not None:
        h, w = icon.shape[:2]
        room = 2 * (mid - half) - ICON_MARGIN  # the hole's diameter, less the margin
        if max(h, w) > room:
            log.warning(f"The ring's centre icon is {w} x {h} px, more than the {room:.0f} px that fit: left out")
        else:
            y, x = (size - h) // 2, (size - w) // 2
            region = out[y : y + h, x : x + w]
            region[:] = icon + region * (1 - icon[..., 3:4])  # premultiplied "over"
    return out
