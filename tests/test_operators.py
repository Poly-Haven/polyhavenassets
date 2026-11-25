"""Operators and menus take their target from the panel's context pointer, and fall back to context members (WP1).

Resolution switching needs no network: fixtures.add_resolution() makes a 2k copy of each asset's 1k files.
"""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bpy  # noqa: E402
import fixtures  # noqa: E402
from fixtures import check  # noqa: E402


def setup(*slugs):
    fixtures.setup_library()
    fixtures.load_addon()
    fixtures.new_scene()
    for slug in slugs:
        fixtures.add_resolution(slug, "2k")
    return fixtures.addon_module("utils.targets")


def tree_images(material):
    return sorted({n.image.filepath for n in material.node_tree.nodes if getattr(n, "image", None)})


def all_res(materials, res):
    """The materials have images (some have none, e.g. glass), and all of them are at this resolution."""
    return any(tree_images(m) for m in materials) and all(
        path.lower().endswith((f"_{res}.png", f"_{res}.jpg", f"_{res}.exr")) for m in materials for path in tree_images(m)
    )


def test_resolution_hdri():
    setup(fixtures.HDRI)
    world = fixtures.append_hdri()

    def images():
        return [n.image.filepath for n in world.node_tree.nodes if getattr(n, "image", None)] + [
            n.image.filepath
            for g in world.node_tree.nodes
            if g.type == "GROUP"
            for n in g.node_tree.nodes
            if getattr(n, "image", None)
        ]

    check(any(p.endswith("_1k.hdr") for p in images()), "HDRI starts at 1k", str(images()))
    # From the panel's pointer, with no context.world at all (as in the 3D view)
    with bpy.context.temp_override(pha_target_id=world, world=None):
        bpy.ops.pha.resolution_switch(res="2k", asset_id=fixtures.HDRI)
    check(any(p.endswith("_2k.hdr") for p in images()), "HDRI switched to 2k from the pointer", str(images()))
    check(world["res"] == "2k", "world['res'] stored")
    # Fallback to context.world
    with bpy.context.temp_override(world=world):
        bpy.ops.pha.resolution_switch(res="1k", asset_id=fixtures.HDRI)
    check(any(p.endswith("_1k.hdr") for p in images()) and world["res"] == "1k", "HDRI switched back via context.world")


def test_resolution_texture():
    setup(fixtures.TEXTURE)
    material, plane = fixtures.append_texture()
    check(all_res([material], "1k"), "texture starts at 1k", str(tree_images(material)))
    with bpy.context.temp_override(pha_target_id=material, material=None):
        bpy.ops.pha.resolution_switch(res="2k", asset_id=fixtures.TEXTURE)
    check(all_res([material], "2k"), "texture switched to 2k from the pointer", str(tree_images(material)))
    check(material["res"] == "2k", "material['res'] stored")
    with bpy.context.temp_override(material=material):
        bpy.ops.pha.resolution_switch(res="1k", asset_id=fixtures.TEXTURE)
    check(all_res([material], "1k"), "texture switched back via context.material")


def test_resolution_model_instance():
    t = setup(fixtures.MODEL_MULTI)
    col, empty = fixtures.append_model(fixtures.MODEL_MULTI, instance=True)
    target = t.resolve_collection(bpy.context, col, empty)
    mats = target.materials
    check(len(mats) >= 2, "multi-material model instanced", str(len(mats)))
    with bpy.context.temp_override(pha_target_id=col, pha_target_object=empty, object=None, material=None):
        bpy.ops.pha.resolution_switch(res="2k", asset_id=fixtures.MODEL_MULTI)
    check(all_res(mats, "2k"), "every material of the instanced model switched to 2k")
    check(col["res"] == "2k" and all(m["res"] == "2k" for m in mats), "res stored on the collection and its materials")
    with bpy.context.temp_override(object=empty):
        bpy.ops.pha.resolution_switch(res="1k", asset_id=fixtures.MODEL_MULTI)
    check(all_res(mats, "1k"), "switched back via context.object")


def test_resolution_model_made_real():
    t = setup(fixtures.MODEL_MULTI)
    col, empty = fixtures.append_model(fixtures.MODEL_MULTI, instance=True)
    real = fixtures.make_real(empty)
    bpy.data.objects.remove(empty)
    objs = [o for o in real if o.type == "MESH" and o.active_material]
    mats = t.materials_of_asset(t.asset_blend_of(objs[0].active_material))
    check(len(mats) >= 2, "multi-material model made real", str(len(mats)))
    check(all_res(mats, "1k"), "made-real model starts at 1k")
    # Only ONE material is the panel's target (as in the Properties editor), yet all of them must switch
    one = objs[0].active_material
    with bpy.context.temp_override(pha_target_id=one, object=None, material=None):
        bpy.ops.pha.resolution_switch(res="2k", asset_id=fixtures.MODEL_MULTI)
    check(all_res(mats, "2k"), "every material of the made-real model switched to 2k", str([tree_images(m) for m in mats]))
    check(all(m["res"] == "2k" for m in mats), "res stored on every material")
    # Old route: context.material only
    with bpy.context.temp_override(material=one, object=objs[0]):
        bpy.ops.pha.resolution_switch(res="1k", asset_id=fixtures.MODEL_MULTI)
    check(all_res(mats, "1k"), "switched back through context.material")


def test_resolution_refuses_linked():
    setup(fixtures.TEXTURE)
    blend = fixtures.asset_dir(fixtures.TEXTURE) / f"{fixtures.TEXTURE}.blend"
    bpy.ops.wm.append(
        filepath=str(blend / "Material" / fixtures.TEXTURE),
        directory=str(blend / "Material") + os.sep,
        filename=fixtures.TEXTURE,
        link=True,
    )
    material = bpy.data.materials[fixtures.TEXTURE]
    try:
        with bpy.context.temp_override(pha_target_id=material):
            bpy.ops.pha.resolution_switch(res="2k", asset_id=fixtures.TEXTURE)
        check(False, "resolution switch refuses linked data")
    except RuntimeError as e:
        check("Linked" in str(e), "resolution switch refuses linked data with the reason", str(e))


def test_resolution_ignores_linked_copy_of_the_asset():
    """The same asset appended and also linked in one file: only the local materials are switched (the linked ones
    are read-only and used to stop the switch with a ValueError)."""
    t = setup(fixtures.MODEL_MULTI)
    blend = fixtures.asset_dir(fixtures.MODEL_MULTI) / f"{fixtures.MODEL_MULTI}.blend"
    bpy.ops.wm.append(
        filepath=str(blend / "Collection" / fixtures.MODEL_MULTI),
        directory=str(blend / "Collection") + os.sep,
        filename=fixtures.MODEL_MULTI,
        link=True,
        instance_collections=True,
    )
    linked = [m for m in bpy.data.materials if m.library is not None]
    check(len(linked) >= 2, "a linked copy of the asset is in the file", str(len(linked)))
    col, empty = fixtures.append_model(fixtures.MODEL_MULTI, instance=True)
    check(col.library is None, "the appended collection is local")
    target = t.resolve_collection(bpy.context, col, empty)
    mats = target.materials
    check(len(mats) >= 2 and all(m.library is None for m in mats), "target.materials holds local materials only", str([m.name for m in mats]))
    before = [tree_images(m) for m in linked]
    with bpy.context.temp_override(pha_target_id=col, pha_target_object=empty, object=None, material=None):
        bpy.ops.pha.resolution_switch(res="2k", asset_id=fixtures.MODEL_MULTI)
    check(all_res(mats, "2k"), "the local materials switched to 2k")
    check([tree_images(m) for m in linked] == before, "the linked materials were left alone")


def test_collection_resolution_updated_when_made_real():
    t = setup(fixtures.MODEL_MULTI)
    col, empty = fixtures.append_model(fixtures.MODEL_MULTI, instance=True)
    real = fixtures.make_real(empty)
    one = next(o.active_material for o in real if o.type == "MESH" and o.active_material)
    with bpy.context.temp_override(pha_target_id=one, object=None, material=None):
        bpy.ops.pha.resolution_switch(res="2k", asset_id=fixtures.MODEL_MULTI)
    check(col.get("res") == "2k", "the asset's collection shows the new resolution too", str(col.get("res")))


def test_displacement_dialog_remembers_its_target():
    """invoke stores the material, because the dialog's execute does not see the panel's context pointer
    (checked in a real window by gui_compat.py). With no pointer and no context.material, execute still works."""
    setup()
    material, plane = fixtures.append_texture()
    fixtures.select(plane)
    op_mod = fixtures.addon_module("operators.tex_displacement_setup")
    op = type("Op", (), {})()
    with bpy.context.temp_override(pha_target_id=material, material=None):
        try:
            op_mod.PHA_OT_tex_displacement_setup.invoke(op, bpy.context, None)
        except Exception:
            pass  # invoke_props_dialog needs a window; the material is stored before it
    check(getattr(op, "material_name", "") == material.name, "invoke stored the target material", str(getattr(op, "material_name", None)))
    with bpy.context.temp_override(pha_target_id=None, material=None):
        bpy.ops.pha.tex_displacement_setup("EXEC_DEFAULT", eevee_displacement_method="Material")
    check(True, "execute with no pointer and no material does not raise")


def test_lod_switch():
    setup()
    col, empty = fixtures.append_model(fixtures.MODEL_LOD, collection="flower_gazania_LOD0")
    with bpy.context.temp_override(pha_target_object=empty, object=None):
        bpy.ops.pha.lod_switch(lod="LOD1")
    check(empty.instance_collection.name == "flower_gazania_LOD1", "LOD switched through the pointer", empty.instance_collection.name)
    with bpy.context.temp_override(object=empty):
        bpy.ops.pha.lod_switch(lod="LOD0")
    check(empty.instance_collection.name == "flower_gazania_LOD0", "LOD switched through context.object")
    # The menu lists the levels
    t = fixtures.addon_module("ui.MT_lod_switch")
    layout = fixtures.FakeLayout()
    menu = type("M", (), {"layout": layout})()
    with bpy.context.temp_override(pha_target_object=empty, object=None):
        t.PHA_MT_lod_switch.draw(menu, bpy.context)
    lods = [dict(k for k in kw.items())["text"] for n, a, kw in layout.log if n == "operator"]
    check(lods == ["LOD0", "LOD1", "LOD2", "LOD3"], "LOD menu lists the levels from the pointer's object", str(lods))


def test_resolution_menus():
    t = setup(fixtures.HDRI, fixtures.TEXTURE, fixtures.MODEL_MULTI)
    menus = fixtures.addon_module("ui.MT_resolution_switch")
    world = fixtures.append_hdri()
    material, plane = fixtures.append_texture()
    col, empty = fixtures.append_model(fixtures.MODEL_MULTI)
    real = fixtures.make_real(empty)
    one = next(o.active_material for o in real if o.type == "MESH" and o.active_material)

    def drawn(menu_cls, **members):
        layout = fixtures.FakeLayout()
        with bpy.context.temp_override(**members):
            menu_cls.draw(type("M", (), {"layout": layout})(), bpy.context)
        return [(kw["text"].split()[0], kw["icon"]) for n, a, kw in layout.log if n == "operator"]

    got = drawn(menus.PHA_MT_resolution_switch_hdri, pha_target_id=world, world=None)
    check([r for r, _ in got] == ["1K", "2K", "4K", "8K", "16K"] and got[:2] == [("1K", "CHECKMARK"), ("2K", "CHECKMARK")],
          "HDRI menu from the pointer: lists resolutions, local ones ticked", str(got))
    got = drawn(menus.PHA_MT_resolution_switch_texture, pha_target_id=material, material=None)
    check(got[:2] == [("1K", "CHECKMARK"), ("2K", "CHECKMARK")], "texture menu from the pointer", str(got))
    got = drawn(menus.PHA_MT_resolution_switch_texture, pha_target_id=one, material=None)
    check(got[0] == ("1K", "CHECKMARK"), "texture menu for a made-real model from the pointer", str(got))
    got = drawn(menus.PHA_MT_resolution_switch_texture, material=material)
    check(got[:2] == [("1K", "CHECKMARK"), ("2K", "CHECKMARK")], "texture menu falls back to context.material", str(got))
    got = drawn(menus.PHA_MT_resolution_switch_hdri, world=world)
    check(len(got) == 5, "HDRI menu falls back to context.world", str(got))
    check(drawn(menus.PHA_MT_resolution_switch_model, object=None) == [], "model menu with nothing in context draws nothing")


def test_tex_scale_fix():
    setup()
    material, plane = fixtures.append_texture()
    fixtures.select(plane)
    mapping = next(n for n in material.node_tree.nodes if n.type == "MAPPING")
    mapping.inputs["Scale"].default_value = (7, 7, 7)
    # Pointer only: no context.material, as in the 3D view
    with bpy.context.temp_override(pha_target_id=material, material=None):
        check(bpy.ops.pha.tex_scale_fix.poll(), "scale fix polls true from the pointer")
        bpy.ops.pha.tex_scale_fix()
    scale = tuple(mapping.inputs["Scale"].default_value)
    check(scale[0] != 7 and scale[1] != 7, "scale fix rewrote the Mapping scale from the pointer", str(scale))
    mapping.inputs["Scale"].default_value = (7, 7, 7)
    with bpy.context.temp_override(material=material):
        bpy.ops.pha.tex_scale_fix()
    check(tuple(mapping.inputs["Scale"].default_value)[0] != 7, "scale fix still works from context.material")
    with bpy.context.temp_override(material=None):
        check(not bpy.ops.pha.tex_scale_fix.poll(), "scale fix polls false with no material")


def test_tex_displacement_setup():
    t = setup()
    material, plane = fixtures.append_texture()
    fixtures.select(plane)
    # Modifier route (static): needs the material, the objects using it, and the mapping + displacement nodes
    with bpy.context.temp_override(pha_target_id=material, material=None):
        bpy.ops.pha.tex_displacement_setup("EXEC_DEFAULT", eevee_displacement_method="Modifier", displacement_subdivisions=2)
    kinds = [m.type for m in plane.modifiers]
    check("SUBSURF" in kinds and "DISPLACE" in kinds, "displacement setup added modifiers from the pointer", str(kinds))
    # Render route
    plane.modifiers.clear()
    with bpy.context.temp_override(material=material):
        bpy.ops.pha.tex_displacement_setup("EXEC_DEFAULT", eevee_displacement_method="Material")
    check("SUBSURF" in [m.type for m in plane.modifiers], "displacement setup render route via context.material")


if __name__ == "__main__":
    fixtures.run(
        test_resolution_hdri,
        test_resolution_texture,
        test_resolution_model_instance,
        test_resolution_model_made_real,
        test_resolution_menus,
        test_lod_switch,
        test_tex_scale_fix,
        test_tex_displacement_setup,
        test_collection_resolution_updated_when_made_real,
        test_displacement_dialog_remembers_its_target,
        test_resolution_refuses_linked,
        test_resolution_ignores_linked_copy_of_the_asset,
    )
