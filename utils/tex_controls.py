"""Texture and model controls: getters and setters that read and write the material's node tree directly.

Nothing is stored outside the tree (panels_and_controls_spec 4.2, 4.5), so a property getter/setter or an
operator needs only a Material, or for a model the list of its materials (`Target.materials` from utils/targets.py):

    tex_controls.get_value(material, "brightness")            value, or None if the control is unavailable
    tex_controls.set_value(material, "brightness", 1.5)       True if changed; False if unavailable or refused
    tex_controls.reason(material, "brightness")         "" if available, else the one-line reason
    tex_controls.get_model(materials, "brightness")     same, for a model: one set of values for all its materials
    tex_controls.set_model(materials, "brightness", 1.5)
    tex_controls.reason_model(materials, "brightness")
    tex_controls.model_support(materials, "brightness") (materials that have the control, total)
    tex_controls.reset(material) / reset_model(materials)   put everything back, remove injected nodes

Box mapping (projection UV / BOX / WORLD_BOX, size in metres, blend) is box_mapping.py; "projection", "size" and
"box_blend" are controls like the rest. Size and blend can be set only while the projection is a box one.

Getters never write. Setters add nodes only when the value differs from the control's default and the node is not
there yet, and do nothing for a control that analyse() reports unavailable. Pure bpy plus tex_tree.
"""

import bpy

from . import box_mapping
from . import tex_tree as tree
from .tex_tree import (
    BOTH,
    BOX,
    BOX_BLEND,
    BRIGHTNESS,
    CONTROLS,
    DISPLACEMENT,
    DISPLACEMENT_SCALE,
    KEY_DEFAULT_METHOD,
    KEY_DEFAULT_SCALE,
    KEY_DEFAULT_STRENGTH,
    KEY_LINK_TO,
    KEY_UV_ROTATION,
    KEY_UV_SCALE,
    NORMAL,
    NORMAL_STRENGTH,
    PROJECTION,
    ROLE_COLOR,
    ROLE_ROUGHNESS,
    ROLE_TINT,
    ROTATION,
    ROUGHNESS,
    SATURATION,
    SIZE,
    SURFACE_MODE,
    TILING,
    TINT,
    WORLD_BOX,
    analyse,
)

# Control defaults when the tree does not say (nothing injected yet). Tiling, rotation, surface mode, displacement
# scale and normal strength always come from the tree.
DEFAULTS = {BRIGHTNESS: 1.0, SATURATION: 1.0, TINT: (1.0, 1.0, 1.0), ROUGHNESS: 1.0}
# Value range the controls accept (the setters clamp to it)
LIMITS = {
    TILING: (0.001, 1000.0),
    BRIGHTNESS: (0.0, 10.0),
    SATURATION: (0.0, 2.0),
    ROUGHNESS: (0.0, 4.0),
    NORMAL_STRENGTH: (0.0, 10.0),
    DISPLACEMENT_SCALE: (0.0, 100.0),
    SIZE: (0.001, 1000.0),
    BOX_BLEND: (0.0, 1.0),
}
EPSILON = 1e-6


def _clamp(control, value):
    low, high = LIMITS[control]
    return min(max(float(value), low), high)


def _same(a, b):
    return abs(a - b) <= EPSILON


# --- Getters --------------------------------------------------------------------------------------------------


def get_projection(info):
    return info.projection


def get_size(info):
    """Box size (width in metres): the Mapping's in box mode, the asset's real width in UV mode."""
    return box_mapping.get_size(info)


def get_box_blend(info):
    return box_mapping.get_blend(info)


def get_tiling(info):
    return info.mapping.inputs["Scale"].default_value[1]


def get_rotation(info):
    """Texture rotation about the surface normal (Mapping Rotation Z), radians."""
    return info.mapping.inputs["Rotation"].default_value[2]


def get_surface_mode(info):
    return info.surface_mode()


def get_displacement_scale(info):
    return info.displacement.inputs["Scale"].default_value


def get_normal_strength(info):
    return info.normal_maps[0].inputs["Strength"].default_value


def get_brightness(info):
    node = info.injected.get(ROLE_COLOR)
    return node.inputs["Value"].default_value if node is not None else DEFAULTS[BRIGHTNESS]


def get_saturation(info):
    node = info.injected.get(ROLE_COLOR)
    return node.inputs["Saturation"].default_value if node is not None else DEFAULTS[SATURATION]


def get_tint(info):
    node = info.injected.get(ROLE_TINT)
    return tuple(tree.socket_by_id(node.inputs, "B_Color").default_value)[:3] if node is not None else DEFAULTS[TINT]


def get_roughness(info):
    node = info.injected.get(ROLE_ROUGHNESS)
    return node.inputs[1].default_value if node is not None else DEFAULTS[ROUGHNESS]


GETTERS = {
    PROJECTION: get_projection,
    SIZE: get_size,
    BOX_BLEND: get_box_blend,
    TILING: get_tiling,
    ROTATION: get_rotation,
    SURFACE_MODE: get_surface_mode,
    DISPLACEMENT_SCALE: get_displacement_scale,
    NORMAL_STRENGTH: get_normal_strength,
    BRIGHTNESS: get_brightness,
    SATURATION: get_saturation,
    TINT: get_tint,
    ROUGHNESS: get_roughness,
}


# --- Setters (each takes a fresh analysis, returns True if it changed the tree) -------------------------------


def set_projection(info, value):
    """UV, BOX or WORLD_BOX (see box_mapping). False if it is already that or the value is not one of those."""
    return box_mapping.set_projection(info, value)


def set_size(info, value):
    """Box size in metres; refused (False) in UV mode, where there are no metres."""
    return box_mapping.set_size(info, _clamp(SIZE, value))


def set_box_blend(info, value):
    """Blend between the three box projections, 0 (hard seams) to 1; refused (False) in UV mode."""
    return box_mapping.set_blend(info, _clamp(BOX_BLEND, value))


def set_tiling(info, value):
    value = _clamp(TILING, value)
    scale = info.mapping.inputs["Scale"]
    x, y, _ = scale.default_value
    if _same(y, value):
        return False
    tree.remember(info.mapping, KEY_UV_SCALE, tuple(scale.default_value))
    ratio = x / y if abs(y) > EPSILON else 1.0
    scale.default_value = (value * ratio, value, value)
    return True


def set_rotation(info, value):
    rotation = info.mapping.inputs["Rotation"]
    if _same(rotation.default_value[2], value):
        return False
    tree.remember(info.mapping, KEY_UV_ROTATION, tuple(rotation.default_value))
    x, y, _ = rotation.default_value
    rotation.default_value = (x, y, float(value))
    return True


def _displaced_by_modifier(info):
    """True if a Displace modifier on an object using this material is driven by the material's height image (what
    Set Up Displacement adds, with the material set to BUMP): the geometry is displaced already."""
    image = getattr(info.disp_image, "image", None)
    if image is None:
        return False
    for obj in bpy.data.objects:
        if obj.type != "MESH" or not any(slot.material == info.material for slot in obj.material_slots):
            continue
        if any(m.type == "DISPLACE" and m.texture is not None and m.texture.image == image for m in obj.modifiers):
            return True
    return False


def set_surface_mode(info, mode):
    """Choose NORMAL, BOTH or DISPLACEMENT. Nothing happens when the material is in that mode already. Moving to a mode
    with displacement sets the material's displacement method to DISPLACEMENT, unless it is DISPLACEMENT already or a
    modifier displaces the mesh from the height image (it stays as Set Up Displacement left it, BUMP, so the surface is not
    displaced twice). NORMAL never touches the method."""
    if mode not in info.surface_modes() or info.surface_mode() == mode:
        return False
    want_normal, want_disp = mode in (NORMAL, BOTH), mode in (DISPLACEMENT, BOTH)
    material, disp = info.material, info.displacement
    method_change = want_disp and disp is not None and material.displacement_method != "DISPLACEMENT" and not _displaced_by_modifier(info)
    if disp is not None:  # remember how it was imported, so Reset can restore it
        tree.remember(disp, KEY_DEFAULT_METHOD, material.displacement_method)
        tree.remember(disp, KEY_DEFAULT_SCALE, disp.inputs["Scale"].default_value)
    for node, linked, want, socket in (
        (info.normal_map, info.normal_linked, want_normal, info.bsdf.inputs["Normal"]),
        (disp, info.displacement_linked, want_disp, info.output.inputs["Displacement"]),
    ):
        if node is None or linked == want:
            continue
        if want:
            tree.relink_detail(info, node)
        else:
            tree.unlink_detail(info, node, socket)
    if method_change:
        material.displacement_method = "DISPLACEMENT"
    return True


def set_displacement_scale(info, value):
    value = _clamp(DISPLACEMENT_SCALE, value)
    socket = info.displacement.inputs["Scale"]
    if _same(socket.default_value, value):
        return False
    tree.remember(info.displacement, KEY_DEFAULT_SCALE, socket.default_value)
    socket.default_value = value
    box_mapping.sync_bump(info)
    return True


def set_normal_strength(info, value):
    value = _clamp(NORMAL_STRENGTH, value)
    changed = False
    for node in info.normal_maps:
        socket = node.inputs["Strength"]
        if not _same(socket.default_value, value):
            tree.remember(node, KEY_DEFAULT_STRENGTH, socket.default_value)
            socket.default_value = value
            changed = True
    box_mapping.sync_bump(info)
    return changed


def _node_for(info, role):
    """The injected node for this role, adding it if needed. None if it exists but was edited by hand."""
    node = info.injected.get(role)
    if node is not None:
        return node if info.wired.get(role) else None
    node = tree.INJECTORS[role](info)
    info.injected[role] = node
    info.wired[role] = True
    return node


def _color_node_for(info, brightness, saturation):
    """The colour node, added only if one of its values is not the default."""
    if ROLE_COLOR not in info.injected and _same(brightness, 1.0) and _same(saturation, 1.0):
        return None
    return _node_for(info, ROLE_COLOR)


def set_brightness(info, value):
    value = _clamp(BRIGHTNESS, value)
    node = _color_node_for(info, value, get_saturation(info))
    if node is None or _same(node.inputs["Value"].default_value, value):
        return False
    node.inputs["Value"].default_value = value
    return True


def set_saturation(info, value):
    value = _clamp(SATURATION, value)
    node = _color_node_for(info, get_brightness(info), value)
    if node is None or _same(node.inputs["Saturation"].default_value, value):
        return False
    node.inputs["Saturation"].default_value = value
    return True


def set_tint(info, value):
    rgb = tuple(max(0.0, float(c)) for c in list(value)[:3])
    if ROLE_TINT not in info.injected and all(_same(c, 1.0) for c in rgb):
        return False
    node = _node_for(info, ROLE_TINT)
    if node is None:
        return False
    socket = tree.socket_by_id(node.inputs, "B_Color")
    if all(_same(a, b) for a, b in zip(socket.default_value, rgb)):
        return False
    socket.default_value = rgb + (1.0,)
    return True


def set_roughness(info, value):
    value = _clamp(ROUGHNESS, value)
    if ROLE_ROUGHNESS not in info.injected and _same(value, 1.0):
        return False
    node = _node_for(info, ROLE_ROUGHNESS)
    if node is None or _same(node.inputs[1].default_value, value):
        return False
    node.inputs[1].default_value = value
    return True


SETTERS = {
    PROJECTION: set_projection,
    SIZE: set_size,
    BOX_BLEND: set_box_blend,
    TILING: set_tiling,
    ROTATION: set_rotation,
    SURFACE_MODE: set_surface_mode,
    DISPLACEMENT_SCALE: set_displacement_scale,
    NORMAL_STRENGTH: set_normal_strength,
    BRIGHTNESS: set_brightness,
    SATURATION: set_saturation,
    TINT: set_tint,
    ROUGHNESS: set_roughness,
}


# --- One material ---------------------------------------------------------------------------------------------


def reason(material, control, info=None) -> str:
    """Empty string if `control` can be used on this material, else why not (for the property's tooltip)."""
    return (info or analyse(material)).reason(control)


def available(material, control, info=None) -> bool:
    return not reason(material, control, info)


def get_value(material, control, info=None):
    """Current value read from the node tree; None if the control is unavailable. Never writes."""
    info = info or analyse(material)
    if not info.available(control):
        return None
    return GETTERS[control](info)


def set_value(material, control, value, info=None) -> bool:
    """Set the control, injecting the nodes it needs on the first change. False if nothing changed (unavailable,
    edited by hand, or already that value)."""
    info = info or analyse(material)
    if not info.available(control):
        return False
    return SETTERS[control](info, value)


def get_all(material) -> dict:
    """Every control's value (None where unavailable) from one analysis."""
    info = analyse(material)
    return {c: GETTERS[c](info) if info.available(c) else None for c in CONTROLS}


def is_modified(material) -> bool:
    """True if there is anything for reset() to undo."""
    return tree.is_modified(getattr(material, "node_tree", None))


def reset(material) -> bool:
    """Put the tree back as imported: injected nodes removed with the original links restored, remembered values
    (tiling, rotation, displacement scale and method, normal strength) and unlinked maps put back. True if
    anything changed."""
    node_tree = getattr(material, "node_tree", None)
    if node_tree is None or getattr(material, "library", None) is not None:
        return False
    changed = False
    box = analyse(material)
    if box.projection in (BOX, WORLD_BOX):  # first: it puts back the normal map, mapping link and projections
        changed = box_mapping.restore_uv(box)
    changed |= tree.remove_injected(node_tree) > 0
    info = analyse(material)  # after removal, so colour/roughness reasons do not get in the way
    graph = info.graph
    if graph is None:
        return changed
    for node in list(node_tree.nodes):
        if KEY_LINK_TO in node:
            changed |= tree.relink_detail(info, node)
    restore = {
        "MAPPING": (("Scale", KEY_UV_SCALE), ("Rotation", KEY_UV_ROTATION)),
        "DISPLACEMENT": (("Scale", KEY_DEFAULT_SCALE),),
        "NORMAL_MAP": (("Strength", KEY_DEFAULT_STRENGTH),),
    }
    for node in node_tree.nodes:
        for socket_name, key in restore.get(node.type, ()):
            if key in node:
                stored = node[key]
                node.inputs[socket_name].default_value = tuple(stored) if hasattr(stored, "__len__") else stored
                del node[key]
                changed = True
        if node.type == "DISPLACEMENT" and KEY_DEFAULT_METHOD in node:
            material.displacement_method = node[KEY_DEFAULT_METHOD]
            del node[KEY_DEFAULT_METHOD]
            changed = True
    return changed


# --- Models: one set of values for all of a model's materials -------------------------------------------------


def _materials(target_or_materials):
    """A Target from utils/targets.py (its .materials) or any iterable of materials."""
    return list(getattr(target_or_materials, "materials", target_or_materials))


def model_support(materials, control):
    """(number of materials that have the control, total)."""
    materials = _materials(materials)
    return sum(1 for m in materials if analyse(m).available(control)), len(materials)


def reason_model(materials, control) -> str:
    """Empty if at least one material supports the control, else the first material's reason."""
    materials = _materials(materials)
    reasons = [analyse(m).reason(control) for m in materials]
    if not reasons:
        return tree.REASON_NO_NODES
    return "" if "" in reasons else reasons[0]


def get_model(materials, control):
    """The value from the first material that has the control (None if none does)."""
    for material in _materials(materials):
        info = analyse(material)
        if info.available(control):
            return GETTERS[control](info)
    return None


def set_model(materials, control, value) -> bool:
    """Apply to every material that supports the control; the rest are skipped. True if any changed."""
    changed = False
    for material in _materials(materials):
        changed |= set_value(material, control, value)
    return changed


def is_modified_model(materials) -> bool:
    return any(is_modified(m) for m in _materials(materials))


def reset_model(materials) -> bool:
    changed = False
    for material in _materials(materials):
        changed |= reset(material)
    return changed

