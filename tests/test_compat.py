"""Blender API features the add-on's new panels depend on, checked on whichever build runs this (WP0).

GUI-only parts (context.asset in a real asset browser, menu context inheritance, UI-driven undo) are in
tests/gui_compat.py, which needs a window: python tests/run.py --gui
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bpy  # noqa: E402
import fixtures  # noqa: E402
from fixtures import check  # noqa: E402


def test_context_asset():
    # The asset browser's active asset is context.asset (an AssetRepresentation). Only available with a file
    # browser open, so here we can only prove the member exists; gui_compat.py reads it in a real asset browser.
    check("asset" in bpy.types.Context.bl_rna.properties, "Context has an `asset` member")
    check(hasattr(bpy.types, "AssetRepresentation"), "AssetRepresentation type exists")
    props = bpy.types.AssetRepresentation.bl_rna.properties
    check("full_library_path" in props, "AssetRepresentation.full_library_path exists")
    check("name" in props, "AssetRepresentation.name exists")


def test_layout_panel():
    functions = bpy.types.UILayout.bl_rna.functions
    check("panel" in functions, "UILayout.panel exists")
    check("panel_prop" in functions, "UILayout.panel_prop exists")
    check("context_pointer_set" in functions, "UILayout.context_pointer_set exists")


def test_bool_group_socket():
    group = bpy.data.node_groups.new("pha_bool_test", "ShaderNodeTree")
    sock = group.interface.new_socket("Mirror", in_out="INPUT", socket_type="NodeSocketBool")
    sock.default_value = True
    group.interface.new_socket("Out", in_out="OUTPUT", socket_type="NodeSocketFloat")
    mat = bpy.data.materials.new("pha_bool_test")
    if bpy.app.version < (5, 0, 0):
        mat.use_nodes = True  # always on from 5.0
    node = mat.node_tree.nodes.new("ShaderNodeGroup")
    node.node_tree = group
    check(node.inputs["Mirror"].type == "BOOLEAN", "Boolean socket on a shader node group")
    node.inputs["Mirror"].default_value = False
    check(node.inputs["Mirror"].default_value is False, "Boolean group input holds a value")


def test_setter_node_changes_are_in_undo():
    """A get/set RNA property on World stores nothing, and its setter adds nodes and group sockets.
    Memfile undo has to take those back. (Background mode can run undo; whether a UI property edit pushes
    the step itself is checked in gui_compat.py.)"""
    world = bpy.data.worlds.new("pha_undo_test")
    if bpy.app.version < (5, 0, 0):
        world.use_nodes = True  # always on from 5.0
    group = bpy.data.node_groups.new("pha_undo_group", "ShaderNodeTree")
    gnode = world.node_tree.nodes.new("ShaderNodeGroup")
    gnode.node_tree = group

    def get(self):
        return "Gamma" in [s.name for s in group.interface.items_tree]

    def set_(self, value):
        if value and not get(self):
            group.interface.new_socket("Gamma", in_out="INPUT", socket_type="NodeSocketFloat")
            group.nodes.new("ShaderNodeGamma")

    bpy.types.World.pha_undo_test = bpy.props.BoolProperty(get=get, set=set_)
    try:
        bpy.ops.ed.undo_push(message="before")
        world.pha_undo_test = True
        check(world.pha_undo_test, "setter added the socket")
        check(len(group.nodes) == 1, "setter added a node")
        check("pha_undo_test" not in world.keys(), "get/set property stores nothing on the World")
        bpy.ops.ed.undo_push(message="after")
        try:
            bpy.ops.ed.undo()
        except RuntimeError as e:
            fixtures.skip("undo of setter-made node changes", f"undo not available in this session: {e}")
            return
        group = bpy.data.node_groups["pha_undo_group"]
        check(len(group.nodes) == 0, "undo removed the setter's node", f"{len(group.nodes)} nodes left")
        check(
            "Gamma" not in [s.name for s in group.interface.items_tree],
            "undo removed the setter's group socket",
        )
        bpy.ops.ed.redo()
        group = bpy.data.node_groups["pha_undo_group"]
        check(len(group.nodes) == 1, "redo restored the setter's node")
    finally:
        del bpy.types.World.pha_undo_test


if __name__ == "__main__":
    fixtures.run(test_context_asset, test_layout_panel, test_bool_group_socket, test_setter_node_changes_are_in_undo)
