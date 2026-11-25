"""Per-section reset for the asset controls, and the cheap lookups the panels need on every redraw.

The controls engines (hdri_controls, tex_controls) reset everything at once. The panels reset one sub-panel at a
time ("Mapping", "Surface", "Adjust"), so this module builds that on the engines' public functions and on the
remembered-value keys of tex_tree:

    is_default(target, section)     True when the section reads its defaults (greys out its reset button)
    reset(target, section)          put just that section back; True if anything changed

`target` is a Target from utils/targets.py and `section` is ADJUST, MAPPING or SURFACE. HDRI and model targets have
only ADJUST. Nothing here is stored anywhere: the node tree stays the only state.

Panels redraw constantly, so everything that has to look at more than one datablock is cached for a moment. The
caches hold names, never datablock pointers (undo replaces datablocks), and are cleared on undo, redo and load.
"""

import time
import bpy
from . import hdri_controls as hdri
from . import tex_controls as controls
from . import tex_tree as tree
from .tex_tree import (
    BOTH,
    BRIGHTNESS,
    DISPLACEMENT_SCALE,
    KEY_DEFAULT_METHOD,
    KEY_DEFAULT_SCALE,
    KEY_DEFAULT_STRENGTH,
    KEY_UV_ROTATION,
    KEY_UV_SCALE,
    NORMAL_STRENGTH,
    ROTATION,
    ROUGHNESS,
    SATURATION,
    SURFACE_MODE,
    TILING,
    TINT,
)

ADJUST = "ADJUST"
MAPPING = "MAPPING"
SURFACE = "SURFACE"

# Controls of each section
MAPPING_CONTROLS = (tree.PROJECTION, tree.SIZE, tree.BOX_BLEND, TILING, ROTATION)
SURFACE_CONTROLS = (SURFACE_MODE, NORMAL_STRENGTH, DISPLACEMENT_SCALE)
ADJUST_CONTROLS = (BRIGHTNESS, SATURATION, TINT, ROUGHNESS)
MODEL_CONTROLS = ADJUST_CONTROLS  # a model has the Adjust section only
EPSILON = 1e-6

TTL = 1.0  # seconds a cached lookup may be reused


def _differs(a, b):
    a = tuple(a) if hasattr(a, "__len__") else (a,)
    b = tuple(b) if hasattr(b, "__len__") else (b,)
    return any(abs(x - y) > EPSILON for x, y in zip(a, b))


# --- Caches ---------------------------------------------------------------------------------------------------

_CACHES = {}


def clear_caches(*_args):
    """Forget every cached lookup. Registered as an undo/redo/load handler, and called after a write."""
    _CACHES.clear()


def forget(kind):
    """Forget one kind of cached lookup ("model", "subdiv")."""
    _CACHES.pop(kind, None)


def _cached(kind, key, stamp, compute, ttl=TTL):
    """compute() result for (kind, key), reused while `stamp` is the same and it is younger than `ttl`."""
    entries = _CACHES.setdefault(kind, {})
    entry = entries.get(key)
    now = time.monotonic()
    if entry is not None and entry[1] == stamp and now - entry[0] < ttl:
        return entry[2]
    if len(entries) > 256:
        entries.clear()
    value = compute()
    entries[key] = (now, stamp, value)
    return value


# --- A model's materials --------------------------------------------------------------------------------------


class ModelSummary:
    """What the model panel needs to know about all of a model's materials, found once per moment."""

    def __init__(self, names):
        self.names = names
        materials = self.materials()
        self.total = len(materials)
        self.support = {c: 0 for c in MODEL_CONTROLS}
        self.adjust_default = True
        for material in materials:
            info = tree.analyse(material)
            for c in MODEL_CONTROLS:
                self.support[c] += 1 if info.available(c) else 0
            self.adjust_default &= _adjust_default(material, info)

    def materials(self):
        found = (bpy.data.materials.get(name) for name in self.names)
        return [m for m in found if m is not None and m.library is None]


def model_summary(target) -> ModelSummary:
    """Summary of the model's materials: every local material from the asset's blend. Cached; the one full scan of
    the file's materials happens at most once per moment, whatever the redraw rate."""
    blend = target.blend

    def compute():
        from . import targets

        names = [m.name for m in targets.materials_of_asset(blend)] if blend is not None else []
        return ModelSummary(names)

    return _cached("model", blend, len(bpy.data.materials), compute)


def model_materials(target) -> list:
    return model_summary(target).materials()


# --- Does a displacement mode have geometry to work with ------------------------------------------------------


def has_subdivision(context, material) -> bool:
    """True if any mesh object using the material has a Subdivision Surface modifier."""
    from .tex_users import tex_users

    def compute():
        return any(m.type == "SUBSURF" for obj in tex_users(context, material) for m in obj.modifiers)

    return _cached("subdiv", material.name, len(bpy.data.objects), compute, ttl=0.5)


# --- Adjust (colour and roughness) ----------------------------------------------------------------------------


def _adjust_default(material, info=None) -> bool:
    info = info or tree.analyse(material)
    for control in ADJUST_CONTROLS:
        if info.available(control) and _differs(controls.get_value(material, control, info), controls.DEFAULTS[control]):
            return False
    return True


def _reset_adjust(material, info) -> bool:
    if any(info.reason(c) == tree.REASON_HAND_EDITED for c in ADJUST_CONTROLS):
        # Someone rewired our nodes: leave them, and only put the values we can reach back
        changed = False
        for control in ADJUST_CONTROLS:
            changed |= controls.set_value(material, control, controls.DEFAULTS[control], info)
        return changed
    return tree.remove_injected(material.node_tree) > 0


# --- Mapping --------------------------------------------------------------------------------------------------

_MAPPING_KEYS = ((TILING, KEY_UV_SCALE, "Scale"), (ROTATION, KEY_UV_ROTATION, "Rotation"))


def _mapping_default(material, info) -> bool:
    if info.projection in (tree.BOX, tree.WORLD_BOX):
        return False
    for control, key, socket in _MAPPING_KEYS:
        if info.available(control) and key in info.mapping and _differs(info.mapping.inputs[socket].default_value, info.mapping[key]):
            return False
    return True


def reset_mapping_projection(material, info) -> bool:
    """Back to UV through the engine's own switch, which restores the tree as it was before box mapping."""
    if info.projection in (tree.BOX, tree.WORLD_BOX):
        return controls.set_value(material, tree.PROJECTION, tree.UV, info)
    return False


def _reset_mapping(material, info) -> bool:
    changed = reset_mapping_projection(material, info)
    if changed:
        info = tree.analyse(material)
    for control, key, socket in _MAPPING_KEYS:
        if info.available(control) and key in info.mapping:
            info.mapping.inputs[socket].default_value = tuple(info.mapping[key])
            del info.mapping[key]
            changed = True
    return changed


# --- Surface --------------------------------------------------------------------------------------------------


def default_surface_mode(info):
    """The mode the material was imported in: every map the material has, linked."""
    modes = info.surface_modes()
    return BOTH if len(modes) == 3 else (modes[0] if modes else None)


def _remembered(node, key):
    return node[key] if node is not None and key in node else None


def _surface_default(material, info) -> bool:
    if info.available(SURFACE_MODE):
        if info.surface_mode() != default_surface_mode(info):
            return False
        method = _remembered(info.displacement, KEY_DEFAULT_METHOD)
        if method is not None and material.displacement_method != method and not controls._displaced_by_modifier(info):
            return False
    if info.available(DISPLACEMENT_SCALE):
        stored = _remembered(info.displacement, KEY_DEFAULT_SCALE)
        if stored is not None and _differs(info.displacement.inputs["Scale"].default_value, stored):
            return False
    if info.available(NORMAL_STRENGTH):
        for node in info.normal_maps:
            stored = _remembered(node, KEY_DEFAULT_STRENGTH)
            if stored is not None and _differs(node.inputs["Strength"].default_value, stored):
                return False
    return True


def _reset_surface(material, info) -> bool:
    changed = False
    if info.available(SURFACE_MODE):
        mode = default_surface_mode(info)
        if info.surface_mode() != mode:
            changed |= controls.set_value(material, SURFACE_MODE, mode, info)
            info = tree.analyse(material)
    if info.available(DISPLACEMENT_SCALE) and KEY_DEFAULT_SCALE in info.displacement:
        changed |= controls.set_value(material, DISPLACEMENT_SCALE, info.displacement[KEY_DEFAULT_SCALE], info)
        del info.displacement[KEY_DEFAULT_SCALE]
    if info.displacement is not None and KEY_DEFAULT_METHOD in info.displacement:
        if material.displacement_method != info.displacement[KEY_DEFAULT_METHOD] and not controls._displaced_by_modifier(info):
            material.displacement_method = info.displacement[KEY_DEFAULT_METHOD]
            changed = True
        del info.displacement[KEY_DEFAULT_METHOD]
    if info.available(NORMAL_STRENGTH):
        for node in info.normal_maps:
            if KEY_DEFAULT_STRENGTH in node:
                changed |= controls.set_value(material, NORMAL_STRENGTH, node[KEY_DEFAULT_STRENGTH], info)
        for node in info.normal_maps:
            node.pop(KEY_DEFAULT_STRENGTH, None)
    return changed


# --- The public pair ------------------------------------------------------------------------------------------

_TEXTURE = {MAPPING: (_mapping_default, _reset_mapping), SURFACE: (_surface_default, _reset_surface), ADJUST: (_adjust_default, _reset_adjust)}


def _editable(material) -> bool:
    return material is not None and material.library is None and material.override_library is None


def is_default(target, section) -> bool:
    """True when nothing in this section differs from its defaults. A section a target does not have, or one that
    cannot be changed (linked), counts as default, so its button is greyed out."""
    if target.id is None:
        return True
    if target.kind == "HDRI":
        return section != ADJUST or not hdri.check_editable(target.id)[0] or hdri.is_default(target.id)
    if target.kind == "TEXTURE":
        if section not in _TEXTURE or not _editable(target.id):
            return True
        return _TEXTURE[section][0](target.id, tree.analyse(target.id))
    if section != ADJUST:
        return True
    return model_summary(target).adjust_default


def reset(target, section) -> bool:
    """Put one section back to its defaults, leaving the others alone. True if anything changed."""
    if target.id is None:
        return False
    changed = False
    if target.kind == "HDRI":
        changed = section == ADJUST and not hdri.is_default(target.id) and hdri.reset(target.id)
    elif target.kind == "TEXTURE":
        if section in _TEXTURE and _editable(target.id):
            changed = _TEXTURE[section][1](target.id, tree.analyse(target.id))
    elif section == ADJUST:
        for material in model_materials(target):
            if _editable(material):
                changed |= _reset_adjust(material, tree.analyse(material))
    forget("model")
    return bool(changed)
