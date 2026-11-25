"""utils/targets.py: identity, the Item tab resolution table (rows 1-4, no world fallback), linked data (WP1)."""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bpy  # noqa: E402
import fixtures  # noqa: E402
from fixtures import check  # noqa: E402


def targets():
    return fixtures.addon_module("utils.targets")


def setup():
    fixtures.setup_library()
    fixtures.load_addon()
    fixtures.new_scene()
    bpy.context.view_layer.objects.active = None
    return targets()


def other_object(name="plain"):
    """An object that has nothing to do with Poly Haven."""
    obj = bpy.data.objects.new(name, bpy.data.meshes.new(name))
    bpy.context.scene.collection.objects.link(obj)
    return obj


def test_identity_and_world():
    t = setup()
    world = fixtures.append_hdri()
    target = t.resolve_world(bpy.context, world)
    check(target is not None and target.kind == t.HDRI, "appended world resolves to HDRI")
    check(target.asset_id == fixtures.HDRI and target.id == world, "HDRI target has the slug and the world")
    check(target.editable and not target.reason, "HDRI target is editable")
    other = bpy.data.worlds.new("not ours")
    check(t.resolve_world(bpy.context, other) is None, "a world made by hand is not an asset")
    check(t.resolve_world(bpy.context, None) is None, "no world gives no target")
    check(t.asset_id_of(bpy.context, bpy.data.materials.new("m")) == "", "an ID with no weak reference is not ours")


def test_library_filter():
    """IDs appended from other blends (here Blender's own brush assets) are not ours."""
    t = setup()
    fixtures.append_texture()
    ours = [m for m in bpy.data.materials if t.asset_id_of(bpy.context, m)]
    check([m.name for m in ours] == [fixtures.TEXTURE], "only the library's material is ours", str(bpy.data.materials.keys()))
    check(t.resolve_material(bpy.context, ours[0]).kind == t.TEXTURE, "texture material resolves to TEXTURE")


def test_item_rows_texture():
    t = setup()
    material, obj = fixtures.append_texture()
    fixtures.select(obj)
    target = t.resolve_item_target(bpy.context)
    check(target is not None, "row 3: active material slot is ours")
    check(target.kind == t.TEXTURE and target.id == material and target.materials == [material], "row 3: TEXTURE target")
    check(target.source == "selection" and target.instance is None, "row 3: source and instance")


def test_item_row_1_instance():
    t = setup()
    col, empty = fixtures.append_model(fixtures.MODEL, instance=True)
    fixtures.select(empty)
    target = t.resolve_item_target(bpy.context)
    check(target is not None and target.kind == t.MODEL, "row 1: collection instance resolves to MODEL")
    check(target.id == col and target.instance == empty, "row 1: collection and the empty")
    check(len(target.materials) >= 1 and all(t.asset_id_of(bpy.context, m) for m in target.materials), "row 1: materials")


def test_item_row_2_collection_member():
    t = setup()
    col, obj = fixtures.append_model(fixtures.MODEL_LOD, collection="flower_gazania_LOD0", instance=False)
    fixtures.select(obj)
    check(obj.instance_collection is None, "fixture object is not an instance")
    target = t.resolve_item_target(bpy.context)
    check(target is not None and target.kind == t.MODEL, "row 2: object in our collection resolves to MODEL")
    check(target.id == col and target.instance is None, "row 2: collection, no instance")


def test_item_rows_made_real_multi_material():
    t = setup()
    col, empty = fixtures.append_model(fixtures.MODEL_MULTI, instance=True)
    created = fixtures.make_real(empty)
    meshes = [o for o in created if o.type == "MESH"]
    check(len(meshes) > 0, "model made real")
    obj = next(o for o in meshes if o.active_material)
    fixtures.select(obj)
    target = t.resolve_item_target(bpy.context)
    check(target is not None and target.kind == t.MODEL, "row 3: made-real model object resolves to MODEL")
    check(target.instance is None, "row 3: made real has no instance (no LOD, no Edit Asset)")
    ours = [m for m in bpy.data.materials if t.asset_id_of(bpy.context, m)]
    check(len(ours) >= 2, "multi-material fixture really has several materials", str(len(ours)))
    check(set(target.materials) == set(ours), "MODEL target lists every material from the asset's blend")

    # Row 4: our material is in a slot that is not the active one
    plain = bpy.data.materials.new("plain")
    other = other_object("two_slots")
    other.data.materials.append(plain)
    other.data.materials.append(ours[0])
    other.active_material_index = 0
    fixtures.select(other)
    target = t.resolve_item_target(bpy.context)
    check(target is not None and target.id == ours[0], "row 4: our material in another slot")


def test_no_world_fallback_and_empty_cases():
    t = setup()
    fixtures.append_hdri(assign_to_scene=True)
    check(bpy.context.scene.world is not None, "scene world is ours")
    check(t.resolve_item_target(bpy.context) is None, "no active object: nothing, even though the world is ours")
    obj = other_object()
    fixtures.select(obj)
    check(t.resolve_item_target(bpy.context) is None, "plain object: nothing, no HDRI fallback")
    obj.data.materials.append(bpy.data.materials.new("plain"))
    check(t.resolve_item_target(bpy.context) is None, "plain material: nothing")
    check(t.resolve_item_target(bpy.context, obj=None) is None, "poll-style call is safe")


def test_linked():
    t = setup()
    blend = fixtures.asset_dir(fixtures.MODEL) / f"{fixtures.MODEL}.blend"
    name = fixtures.MODEL
    bpy.ops.wm.append(
        filepath=str(blend / "Collection" / name),
        directory=str(blend / "Collection") + os.sep,
        filename=name,
        link=True,
        instance_collections=True,
    )
    col = bpy.data.collections[name]
    check(col.library is not None, "fixture collection is linked")
    empty = next(o for o in bpy.data.objects if o.instance_collection == col)
    fixtures.select(empty)
    target = t.resolve_item_target(bpy.context)
    check(target is not None and target.kind == t.MODEL, "linked model resolves for the Item tab")
    check(target is not None and not target.editable and "Linked" in target.reason, "linked model is not editable")
    check(t.resolve_collection(bpy.context, col, empty) is None, "linked model is hidden from the Properties panels")

    blend = fixtures.asset_dir(fixtures.TEXTURE) / f"{fixtures.TEXTURE}.blend"
    bpy.ops.wm.append(
        filepath=str(blend / "Material" / fixtures.TEXTURE),
        directory=str(blend / "Material") + os.sep,
        filename=fixtures.TEXTURE,
        link=True,
    )
    material = bpy.data.materials[fixtures.TEXTURE]
    check(material.library is not None, "fixture material is linked")
    plain = other_object("linked_mat")
    plain.data.materials.append(material)
    fixtures.select(plain)
    target = t.resolve_item_target(bpy.context)
    check(target is not None and target.kind == t.TEXTURE and not target.editable, "linked texture: shown, disabled")
    check(t.resolve_material(bpy.context, material) is None, "linked texture is hidden from the Properties panels")


def test_context_target_fallbacks():
    t = setup()
    world = fixtures.append_hdri()
    material, plane = fixtures.append_texture()
    col, empty = fixtures.append_model(fixtures.MODEL, instance=True)
    with bpy.context.temp_override(world=world):
        check(t.context_target(bpy.context, t.HDRI).id == world, "no pointer: HDRI falls back to context.world")
    with bpy.context.temp_override(material=material):
        check(t.context_target(bpy.context, t.TEXTURE).id == material, "no pointer: texture falls back to context.material")
        check(t.context_material(bpy.context) == material, "context_material falls back to context.material")
    with bpy.context.temp_override(object=empty):
        check(t.context_target(bpy.context, t.MODEL).id == col, "no pointer: model falls back to the instanced collection")
        check(t.context_instance(bpy.context) == empty, "context_instance falls back to context.object")
    with bpy.context.temp_override(pha_target_id=material, pha_target_object=None, material=None):
        check(t.context_target(bpy.context, t.TEXTURE).id == material, "pointer wins when context.material is absent")
        check(t.context_material(bpy.context) == material, "context_material reads the pointer")
    with bpy.context.temp_override(pha_target_id=col, pha_target_object=empty):
        target = t.context_target(bpy.context, t.MODEL)
        check(target.id == col and target.instance == empty, "pointers carry the collection and the empty")
    with bpy.context.temp_override(object=None, material=None, world=None):
        check(t.context_target(bpy.context, t.MODEL) is None, "nothing in context: no target, no exception")


if __name__ == "__main__":
    fixtures.run(
        test_identity_and_world,
        test_library_filter,
        test_item_rows_texture,
        test_item_row_1_instance,
        test_item_row_2_collection_member,
        test_item_rows_made_real_multi_material,
        test_no_world_fallback_and_empty_cases,
        test_context_target_fallbacks,
        test_linked,
    )
