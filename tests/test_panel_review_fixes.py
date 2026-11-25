"""Fixes from the review of the panels and the texture / HDRI controls, before v1.2.4: one test per finding.

Each test was written to fail on the code it reviewed and pass on the fix (the commit message of each fix says so).
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bpy  # noqa: E402
import fixtures  # noqa: E402
from fixtures import FakeLayout, check  # noqa: E402

state = {}


def setup():
    fixtures.setup_library()
    fixtures.load_addon()
    fixtures.new_scene()
    state["targets"] = fixtures.addon_module("utils.targets")
    state["panel"] = fixtures.addon_module("ui.asset_panel")
    state["browser"] = fixtures.addon_module("ui.PT_browser_asset")
    state["sections"] = fixtures.addon_module("utils.control_sections")
    state["tex"] = fixtures.addon_module("utils.tex_controls")
    state["tree"] = fixtures.addon_module("utils.tex_tree")
    state["hdri"] = fixtures.addon_module("utils.hdri_controls")


# 1. The context pointer must be on a layout before its sub-layouts exist ---------------------------------------

NEEDS_TARGET_MENUS = ("PHA_MT_resolution_switch_hdri", "PHA_MT_resolution_switch_texture", "PHA_MT_resolution_switch_model", "PHA_MT_lod_switch")
NEEDS_TARGET_OPERATORS = ("pha.reset_adjustments", "pha.tex_scale_fix", "pha.tex_displacement_setup", "pha.resolution_switch", "pha.lod_switch")


def targets_to_draw():
    t = state["targets"]
    world = fixtures.append_hdri()
    mat, _plane = fixtures.append_texture()
    col, empty = fixtures.append_model(fixtures.MODEL_MULTI)
    col2, obj2 = fixtures.append_model(fixtures.MODEL_LOD, collection="flower_gazania_LOD0")
    ctx = bpy.context
    return {
        "hdri": t.resolve_world(ctx, world),
        "texture": t.resolve_material(ctx, mat),
        "model": t.resolve_collection(ctx, col, instance=empty),
        "model_lod": t.resolve_collection(ctx, col2, instance=obj2),
    }


def unreached(layout, target):
    """The menus and operators drawn that should reach the panel's target but do not see the pointer."""
    bad = []
    for kind, idname, pointers in layout.uses:
        wants = (kind == "menu" and idname in NEEDS_TARGET_MENUS) or (kind == "operator" and idname in NEEDS_TARGET_OPERATORS)
        if wants and pointers.get("pha_target_id") is not target.id:
            bad.append((kind, idname))
    return bad


def test_fake_layout_inherits_at_creation():
    """The fake layout must model Blender: a pointer set on a layout after a sub-layout exists does not reach it."""
    layout = FakeLayout()
    early = layout.row()
    layout.context_pointer_set("p", 1)
    late = layout.row()
    early.menu("m")
    late.menu("m")
    seen = [p for _k, _i, p in layout.uses]
    check(seen == [{}, {"p": 1}], "FakeLayout: only sub-layouts created after context_pointer_set inherit it", str(seen))


def test_pointer_reaches_menus_in_every_location():
    setup()
    panel, browser = state["panel"], state["browser"]
    for name, target in targets_to_draw().items():
        check(target is not None, f"{name}: target resolved")
        layout = FakeLayout()
        browser.draw_title(layout, bpy.context, target)
        check(any(k == "menu" for k, _i, _p in layout.uses), f"{name}: browser title draws a resolution menu")
        check(not unreached(layout, target), f"{name}: browser title menu gets the target", str(unreached(layout, target)))
        for location in (panel.PROPERTIES, panel.VIEW3D, panel.ASSET_BROWSER):
            layout = FakeLayout()
            panel.draw_asset_header(layout, bpy.context, target)
            panel.draw_asset_panel(layout, bpy.context, target, location)
            check(not unreached(layout, target), f"{name}: header and body in {location} reach the target", str(unreached(layout, target)))
            check(any(k == "operator" and i == "pha.reset_adjustments" for k, i, _p in layout.uses) or name.startswith("model"),
                  f"{name}: {location} draws reset buttons")


if __name__ == "__main__":
    fixtures.run(test_fake_layout_inherits_at_creation, test_pointer_reaches_menus_in_every_location)
