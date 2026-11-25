"""Poll and draw cost must not grow with the number of materials or objects in the file (WP1 review).

Each case is timed in a small file and in one with 5,000 extra materials and 5,000 extra objects; the big file may
cost at most 3x the small one plus 1 ms. (Before the materials list was made lazy, the model panels cost about 16x.)
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bpy  # noqa: E402
import fixtures  # noqa: E402
from fixtures import check, draw_panel  # noqa: E402

N = 5000
REPEAT = 20


def timed(fn):
    best = None
    for _ in range(3):
        start = time.perf_counter()
        for _ in range(REPEAT):
            fn()
        took = (time.perf_counter() - start) / REPEAT * 1000
        best = took if best is None else min(best, took)
    return best


def cases():
    """name -> callable, for the scene as it currently is."""
    targets = fixtures.addon_module("utils.targets")
    world = bpy.data.worlds[fixtures.HDRI]
    plane = bpy.data.objects[f"{fixtures.TEXTURE}_plane"]
    material = plane.active_material
    empty = next(o for o in bpy.data.objects if o.instance_collection)
    plain = bpy.data.objects["plain_0"]  # looked up here: a lookup by name inside the timed call would scale itself
    real_mat = next(m for m in bpy.data.materials if m.library_weak_reference and "Camera_01" in m.library_weak_reference.filepath)
    from types import SimpleNamespace

    ctx = SimpleNamespace(
        area=SimpleNamespace(ui_type="ASSETS"),
        scene=bpy.context.scene,
        preferences=bpy.context.preferences,
        window_manager=bpy.context.window_manager,
        asset=SimpleNamespace(full_library_path=str(fixtures.asset_dir(fixtures.TEXTURE) / f"{fixtures.TEXTURE}.blend")),
    )
    ctx_missing = SimpleNamespace(**{**vars(ctx), "asset": SimpleNamespace(full_library_path=str(fixtures.asset_dir(fixtures.MODEL_LOD) / f"{fixtures.MODEL_LOD}.blend"))})
    browser = bpy.types.PHA_PT_browser_asset

    def browser_draw(c):
        layout = fixtures.FakeLayout()
        browser.draw(SimpleNamespace(layout=layout), c)

    return {
        "item panel (texture)": lambda: draw_panel("PHA_PT_view3d_asset", active_object=plane),
        "item panel (instance)": lambda: draw_panel("PHA_PT_view3d_asset", active_object=empty),
        "item panel (plain object, poll)": lambda: draw_panel("PHA_PT_view3d_asset", active_object=plain),
        "browser panel (in file)": lambda: (browser.poll(ctx), browser_draw(ctx)),
        "browser panel (not in file)": lambda: (browser.poll(ctx_missing), browser_draw(ctx_missing)),
        "hdri panel": lambda: draw_panel("PHA_PT_asset_hdri", world=world),
        "texture panels": lambda: [
            draw_panel(c, material=material, object=plane) for c in ("PHA_PT_asset_texture_eevee", "PHA_PT_asset_texture_cycles")
        ],
        "model panel": lambda: draw_panel("PHA_PT_asset_model", object=empty),
        "model material panels": lambda: [
            draw_panel(c, material=real_mat) for c in ("PHA_PT_asset_model_eevee", "PHA_PT_asset_model_cycles")
        ],
        "item resolver (instance)": lambda: targets.resolve_item_target(bpy.context, empty),
        "item resolver (texture)": lambda: targets.resolve_item_target(bpy.context, plane),
        "item resolver (plain object)": lambda: targets.resolve_item_target(bpy.context, plain),
    }


def test_cost_does_not_scale_with_the_file():
    fixtures.setup_library()
    fixtures.load_addon()
    fixtures.new_scene()
    fixtures.append_hdri()
    fixtures.append_texture()
    col, empty = fixtures.append_model(fixtures.MODEL)
    col2, empty2 = fixtures.append_model(fixtures.MODEL_MULTI)
    fixtures.make_real(empty2)
    bpy.data.objects.remove(empty2)
    plain_mesh = bpy.data.meshes.new("plain")
    plain = bpy.data.objects.new("plain_0", plain_mesh)
    bpy.context.scene.collection.objects.link(plain)
    small = {name: timed(fn) for name, fn in cases().items()}

    for i in range(N):
        bpy.data.materials.new(f"filler_{i}")
        bpy.context.scene.collection.objects.link(bpy.data.objects.new(f"filler_{i}", plain_mesh))
    big = {name: timed(fn) for name, fn in cases().items()}

    for name in small:
        print(f"TIMING {name}: {small[name]:.3f} ms small, {big[name]:.3f} ms with {N} materials + {N} objects")
        check(big[name] <= small[name] * 3 + 1.0, f"{name} does not scale with the file", f"{small[name]:.3f} -> {big[name]:.3f} ms")


if __name__ == "__main__":
    fixtures.run(test_cost_does_not_scale_with_the_file)
