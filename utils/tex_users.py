import bpy
from .targets import context_material


def tex_users(context, material=None):
    """Mesh objects using the material (the panel's target, else context.material)."""
    if material is None:
        material = context_material(context)
    for obj in bpy.data.objects:
        if obj.type == "MESH":
            for mslot in obj.material_slots:
                if mslot.material == material:
                    yield obj
                    break
