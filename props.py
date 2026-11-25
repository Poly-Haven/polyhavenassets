"""RNA proxy properties (pha_*) on bpy.types.World and bpy.types.Material.

These properties store nothing on the datablock: each has a getter and setter that read and write the node tree,
so the node tree stays the only state. Registered from __init__.register(); the register functions below are
filled in by the packages that own each group of properties.
"""


def register_hdri_props():
    pass


def register_texture_props():
    pass


def unregister_texture_props():
    pass


def unregister_hdri_props():
    pass


def register():
    register_hdri_props()
    register_texture_props()


def unregister():
    unregister_texture_props()
    unregister_hdri_props()
