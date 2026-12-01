"""RNA proxy properties (pha_*) on bpy.types.World, Material and Collection.

These properties store nothing on the datablock: each has a getter and setter that read and write the node tree
through the controls engines (utils/hdri_controls.py, utils/tex_controls.py), so the node tree stays the only state.
Getters never write. Setters change the tree and nothing else; they are not animatable (options=set()), because
there is no stored value to keyframe: anyone animating keys the node's own socket in the node editor.

    World       pha_hdri_rotation / strength / warmth / tint / gamma / saturation / mirror
    Material    pha_tiling, pha_rotation, pha_surface_mode, pha_displacement_scale, pha_normal_strength,
                pha_brightness, pha_saturation, pha_tint, pha_roughness     (a texture)
    Material    pha_model_brightness / saturation / tint / roughness        (a model made real)
    Collection  pha_model_brightness / saturation / tint / roughness        (an instanced or appended model)

The model properties act on every material of the model's asset, and read the first one that has the control.
Registered from __init__.register().
"""

import bpy
from bpy.app.handlers import persistent
from types import SimpleNamespace
from .utils import control_sections as sections
from .utils import hdri_controls as hdri
from .utils import targets
from .utils import tex_controls as controls
from .utils import tex_tree as tree

_REGISTERED = []  # (type, attribute name) of everything registered, so unregister removes exactly that


def _add(owner, name, prop):
    setattr(owner, name, prop)
    _REGISTERED.append((owner, name))


def _is_asset(id_block):
    """True for a datablock of a Poly Haven asset that is local to this file. The setters act on this alone: the properties
    exist on every World, Material and Collection, and writing one on a plain material must not add nodes to it."""
    return bool(targets.asset_id_of(bpy.context, id_block))


# --- HDRI (World) ---------------------------------------------------------------------------------------------

HDRI_PROPS = {
    "pha_hdri_rotation": (hdri.ROTATION, "Rotation", "Rotates the HDRI around the vertical axis, in degrees"),
    "pha_hdri_strength": (hdri.STRENGTH, "Strength (EVs)", "Brightness of the HDRI in exposure values (stops)"),
    "pha_hdri_warmth": (hdri.WARMTH, "Warmth", "Shifts the white balance of the HDRI towards warm or cool"),
    "pha_hdri_tint": (hdri.TINT, "Tint", "Shifts the white balance of the HDRI towards magenta or green"),
    "pha_hdri_gamma": (hdri.GAMMA, "Gamma", hdri.DESCRIPTIONS[hdri.GAMMA]),
    "pha_hdri_saturation": (hdri.SATURATION, "Saturation", hdri.DESCRIPTIONS[hdri.SATURATION]),
    "pha_hdri_mirror": (hdri.MIRROR, "Mirror", hdri.DESCRIPTIONS[hdri.MIRROR]),
}


def _hdri_property(control, label, description):
    def get(self):
        return hdri.get_value(self, control)

    def set_(self, value):
        if _is_asset(self):
            hdri.set_value(self, control, value)

    if control == hdri.MIRROR:
        return bpy.props.BoolProperty(name=label, description=description, get=get, set=set_, options=set())
    low, high = hdri.RANGES[control]
    soft_low, soft_high = hdri.SOFT_RANGES.get(control, (low, high))
    return bpy.props.FloatProperty(
        name=label,
        description=description,
        min=low,
        max=high,
        soft_min=soft_low,
        soft_max=soft_high,
        default=hdri.DEFAULTS[control],
        precision=2 if control != hdri.ROTATION else 1,
        get=get,
        set=set_,
        options=set(),
    )


# --- Texture (Material) ---------------------------------------------------------------------------------------

SURFACE_ITEMS = [
    (tree.NORMAL, "Normal", "Surface detail from the normal map only"),
    (tree.BOTH, "Both", "True displacement and the normal map"),
    (tree.DISPLACEMENT, "Displacement", "True displacement only, without the normal map"),
]
_SURFACE_IDS = [item[0] for item in SURFACE_ITEMS]


def _float_property(control, label, description, soft=None, default=1.0, subtype="NONE", unit="NONE", **extra):
    """Material property for a control that has a single float value; `read`/`write` are given by `access`."""
    low, high = controls.LIMITS[control]
    soft_low, soft_high = soft or (low, high)
    return dict(
        name=label,
        description=description,
        min=low,
        max=high,
        soft_min=soft_low,
        soft_max=soft_high,
        default=default,
        subtype=subtype,
        unit=unit,
        options=set(),
        **extra,
    )


def _material_float(control, kwargs, default=1.0):
    def get(self):
        value = controls.get_value(self, control)
        return default if value is None else float(value)

    def set_(self, value):
        if _is_asset(self):
            controls.set_value(self, control, value)

    return bpy.props.FloatProperty(get=get, set=set_, **kwargs)


def _tiling_property():
    return _material_float(
        tree.TILING,
        _float_property(
            tree.TILING,
            "Tiling",
            "How many times the texture repeats across the UV map. Use Fix Texture Scale to match the real world size",
            soft=(0.1, 20.0),
            precision=3,
        ),
    )


def _rotation_property():
    def get(self):
        value = controls.get_value(self, tree.ROTATION)
        return 0.0 if value is None else float(value)

    def set_(self, value):
        if _is_asset(self):
            controls.set_value(self, tree.ROTATION, value)

    return bpy.props.FloatProperty(
        name="Rotation",
        description="Rotates the texture on the surface",
        soft_min=-3.141593,
        soft_max=3.141593,
        min=-62.83185,
        max=62.83185,
        subtype="ANGLE",
        get=get,
        set=set_,
        options=set(),
    )


def _displacement_property():
    return _material_float(
        tree.DISPLACEMENT_SCALE,
        _float_property(
            tree.DISPLACEMENT_SCALE,
            "Displacement",
            "How far the surface is displaced by the height map, in metres",
            soft=(0.0, 0.5),
            default=0.0,
            subtype="DISTANCE",
            unit="LENGTH",
            precision=3,
        ),
        default=0.0,
    )


def _surface_property():
    def get(self):
        mode = controls.get_value(self, tree.SURFACE_MODE)
        return _SURFACE_IDS.index(mode if mode in _SURFACE_IDS else tree.BOTH)

    def set_(self, value):
        if _is_asset(self):
            controls.set_value(self, tree.SURFACE_MODE, _SURFACE_IDS[value])

    return bpy.props.EnumProperty(
        name="Detail",
        description="Which surface detail the material uses",
        items=SURFACE_ITEMS,
        get=get,
        set=set_,
        options=set(),
    )


PROJECTION_ITEMS = [
    (tree.UV, "UV", "Use the UV map"),
    (tree.BOX, "Box", "Box mapping in object space: sticks to the object, real-world size"),
    (tree.WORLD_BOX, "World Box", "Box mapping anchored in the world, so it continues across objects that share a rotation"),
]
_PROJECTION_IDS = [item[0] for item in PROJECTION_ITEMS]


def _projection_property():
    def get(self):
        value = controls.get_value(self, tree.PROJECTION)
        return _PROJECTION_IDS.index(value if value in _PROJECTION_IDS else tree.UV)

    def set_(self, value):
        if _is_asset(self):
            controls.set_value(self, tree.PROJECTION, _PROJECTION_IDS[value])

    return bpy.props.EnumProperty(
        name="Projection",
        description="How the texture is projected onto the surface",
        items=PROJECTION_ITEMS,
        get=get,
        set=set_,
        options=set(),
    )


def _size_property():
    def get(self):
        value = controls.get_value(self, tree.SIZE)
        return 1.0 if value is None else float(value)

    def set_(self, value):
        if _is_asset(self):
            controls.set_value(self, tree.SIZE, value)

    low, high = controls.LIMITS[tree.SIZE]
    return bpy.props.FloatProperty(
        name="Size",
        description="Width of one texture tile in metres. Starts at the real size of the material",
        min=low,
        max=high,
        soft_min=0.05,
        soft_max=20.0,
        default=1.0,
        subtype="DISTANCE",
        unit="LENGTH",
        precision=2,
        get=get,
        set=set_,
        options=set(),
    )


def _normal_property():
    return _material_float(
        tree.NORMAL_STRENGTH,
        _float_property(
            tree.NORMAL_STRENGTH,
            "Normal Strength",
            "Strength of the normal map",
            soft=(0.0, 3.0),
            precision=2,
        ),
    )


ADJUST_TEXT = {
    tree.BRIGHTNESS: ("Brightness", "Multiplies the brightness of the base colour", (0.0, 2.0)),
    tree.SATURATION: ("Saturation", "Saturation of the base colour. 1 leaves it as it is", None),
    tree.ROUGHNESS: ("Roughness", "Multiplies the roughness. Below 1 is glossier, above 1 is duller", (0.0, 2.0)),
}
TINT_TEXT = ("Tint", "Colour that the base colour is multiplied by. White leaves it as it is")


def _adjust_property(control, access):
    """A Brightness / Saturation / Roughness slider. `access` is "texture" or "model"."""
    label, description, soft = ADJUST_TEXT[control]
    kwargs = _float_property(control, label, description, soft=soft, precision=2, subtype="FACTOR")
    if access == "texture":
        return _material_float(control, kwargs)

    def get(self):
        value = controls.get_model(_model_materials(self), control)
        return 1.0 if value is None else float(value)

    def set_(self, value):
        if _is_asset(self):
            controls.set_model(_model_materials(self), control, value)
            sections.forget("model")

    return bpy.props.FloatProperty(get=get, set=set_, **kwargs)


def _to_linear(rgb):
    """The picker's (display, sRGB) values of the Tint swatch as the linear values the Mix node's socket holds."""
    return tuple(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in (max(0.0, float(c)) for c in tuple(rgb)[:3]))


def _to_display(rgb):
    return tuple(c * 12.92 if c <= 0.0031308 else 1.055 * c ** (1 / 2.4) - 0.055 for c in (max(0.0, float(c)) for c in tuple(rgb)[:3]))


def _tint_property(access):
    """The tint swatch is COLOR_GAMMA (its numbers are what you see) while the node's own socket is linear, so values go
    through the sRGB transfer function both ways and the swatch here shows the same colour as the one in the node editor.
    The conversion is exact for white and black and does not drift when a value is read and written back; Blender's own
    colour management agrees with it to better than 1e-3 in the default config."""
    default = controls.DEFAULTS[tree.TINT]

    def get(self):
        if access == "texture":
            value = controls.get_value(self, tree.TINT)
        else:
            value = controls.get_model(_model_materials(self), tree.TINT)
        return default if value is None else _to_display(value)

    def set_(self, value):
        if not _is_asset(self):
            return
        value = _to_linear(value)
        if access == "texture":
            controls.set_value(self, tree.TINT, value)
        else:
            controls.set_model(_model_materials(self), tree.TINT, value)
            sections.forget("model")

    return bpy.props.FloatVectorProperty(
        name=TINT_TEXT[0],
        description=TINT_TEXT[1],
        size=3,
        subtype="COLOR_GAMMA",
        min=0.0,
        max=1.0,
        default=default,
        get=get,
        set=set_,
        options=set(),
    )


def _model_materials(id_block):
    """The materials a model property acts on: every local material of the asset the datablock came from."""
    return sections.model_summary(SimpleNamespace(blend=targets.asset_blend_of(id_block))).materials()


# --- Registration ---------------------------------------------------------------------------------------------


def register_hdri_props():
    for name, (control, label, description) in HDRI_PROPS.items():
        _add(bpy.types.World, name, _hdri_property(control, label, description))


def register_texture_props():
    material = bpy.types.Material
    _add(material, "pha_tiling", _tiling_property())
    _add(material, "pha_rotation", _rotation_property())
    _add(material, "pha_surface_mode", _surface_property())
    _add(material, "pha_displacement_scale", _displacement_property())
    _add(material, "pha_normal_strength", _normal_property())
    _add(material, "pha_projection", _projection_property())
    _add(material, "pha_size", _size_property())
    _add(
        material,
        "pha_box_blend",
        _material_float(
            tree.BOX_BLEND,
            _float_property(
                tree.BOX_BLEND,
                "Blend",
                "Softens the seams between the three box projections. 0 is hard seams",
                default=0.2,
                subtype="FACTOR",
                precision=2,
            ),
            default=0.2,
        ),
    )
    _add(material, "pha_brightness", _adjust_property(tree.BRIGHTNESS, "texture"))
    _add(material, "pha_saturation", _adjust_property(tree.SATURATION, "texture"))
    _add(material, "pha_tint", _tint_property("texture"))
    _add(material, "pha_roughness", _adjust_property(tree.ROUGHNESS, "texture"))
    for owner in (bpy.types.Collection, material):
        _add(owner, "pha_model_brightness", _adjust_property(tree.BRIGHTNESS, "model"))
        _add(owner, "pha_model_saturation", _adjust_property(tree.SATURATION, "model"))
        _add(owner, "pha_model_tint", _tint_property("model"))
        _add(owner, "pha_model_roughness", _adjust_property(tree.ROUGHNESS, "model"))


def unregister_texture_props():
    _remove(lambda owner: owner is not bpy.types.World)


def unregister_hdri_props():
    _remove(lambda owner: owner is bpy.types.World)


def _remove(wanted):
    for entry in [e for e in _REGISTERED if wanted(e[0])]:
        owner, name = entry
        if hasattr(owner, name):
            delattr(owner, name)
        _REGISTERED.remove(entry)


@persistent
def _forget_everything(*_args):
    sections.clear_caches()
    targets.clear_caches()


_HANDLERS = ("undo_post", "redo_post", "load_post")


def register():
    register_hdri_props()
    register_texture_props()
    for name in _HANDLERS:
        handlers = getattr(bpy.app.handlers, name)
        if _forget_everything not in handlers:
            handlers.append(_forget_everything)


def unregister():
    for name in _HANDLERS:
        handlers = getattr(bpy.app.handlers, name)
        if _forget_everything in handlers:
            handlers.remove(_forget_everything)
    unregister_texture_props()
    unregister_hdri_props()
