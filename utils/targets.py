"""Resolve which Poly Haven asset a panel, menu or operator is acting on.

Everything that draws or changes an asset goes through here, so the Properties editor, the 3D view and the asset
browser can share one code path. The location only decides how a Target is found; menus and operators then receive
it through layout.context_pointer_set("pha_target_id", id), because context.world / context.material only exist in
the Properties editor. When no pointer is set they fall back to the context members they used before.
"""

import bpy
import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Optional
from .abspath import abspath
from .get_asset_info import get_asset_info
from .get_asset_lib import get_asset_lib

log = logging.getLogger(__name__)

HDRI = "HDRI"
TEXTURE = "TEXTURE"
MODEL = "MODEL"
KIND_OF_TYPE = {0: HDRI, 1: TEXTURE, 2: MODEL}  # info.json "type"

REASON_LINKED = "Linked: use Append to adjust"
REASON_OVERRIDE = "Library override: make it local to adjust"
REASON_NO_DATA = "Not in this file"

# layout.context_pointer_set names, read back with context_target() / context_material() / context_instance()
POINTER_ID = "pha_target_id"
POINTER_OBJECT = "pha_target_object"


@dataclass
class Target:
    kind: str  # HDRI | TEXTURE | MODEL
    asset_id: str  # slug
    id: Optional[bpy.types.ID]  # World | Material | Collection (instanced / appended model) | None
    blend: Optional[Path] = None  # the asset's blend in the library (MODEL: how its materials are found)
    instance: Optional[bpy.types.Object] = None  # MODEL via collection instance: the empty (for LOD + Edit Asset)
    editable: bool = True  # False if linked / library override / no local data
    reason: str = ""  # why not editable, shown in the panel
    source: str = "material"  # "selection" | "material" | "world" | "asset_browser"

    @property
    def materials(self) -> list:
        """TEXTURE: [mat]. MODEL: every local material from this asset's blend. Looked up on access only, because
        it scans every material in the file; polls and draws must never touch it."""
        if self.kind == TEXTURE:
            return [self.id]
        if self.kind == MODEL and self.blend is not None:
            return materials_of_asset(self.blend)
        return []


# --- Identity -------------------------------------------------------------------------------------------------

_PATH_CACHE = {}


def _resolve(raw):
    """abspath() hits the disk, and polls run on every redraw, so resolved paths are memoised per blend file."""
    key = (raw, bpy.data.filepath)
    path = _PATH_CACHE.get(key)
    if path is None:
        if len(_PATH_CACHE) > 4096:
            _PATH_CACHE.clear()
        path = _PATH_CACHE[key] = abspath(raw)
    return path


def is_linked(id):
    return getattr(id, "library", None) is not None or getattr(id, "override_library", None) is not None


def asset_blend_of(id) -> Optional[Path]:
    """Absolute path of the blend this datablock came from: the weak reference of an appended ID, or the library
    of a linked one (or the reference of a library override). None if it came from nowhere we can tell."""
    if id is None:
        return None
    ref = getattr(id, "library_weak_reference", None)
    raw = ref.filepath if ref else ""
    if not raw:
        lib = getattr(id, "library", None)
        if lib is None:
            override = getattr(id, "override_library", None)
            lib = getattr(getattr(override, "reference", None), "library", None)
        raw = lib.filepath if lib else ""
    return _resolve(raw) if raw else None


def not_editable_reason(id) -> str:
    """Empty string if the datablock can be changed in this file."""
    if id is None:
        return REASON_NO_DATA
    if getattr(id, "library", None) is not None:
        return REASON_LINKED
    if getattr(id, "override_library", None) is not None:
        return REASON_OVERRIDE
    return ""


def _library_path(context):
    lib = get_asset_lib(context)
    return _resolve(lib.path) if lib else None


def asset_id_of(context, id, allow_linked=False) -> str:
    """Slug if this datablock belongs to the Poly Haven asset library, else "". Same test as is_ph_asset, except
    that linked data (no weak reference) is recognised too when allow_linked is set."""
    if id is None:
        return ""
    if not allow_linked and is_linked(id):
        return ""
    blend = asset_blend_of(id)
    if blend is None:
        return ""
    lib_path = _library_path(context)
    if lib_path is None or lib_path not in blend.parents:
        return ""
    return blend.stem


def materials_of_asset(blend_path: Path) -> list:
    """Every local material in this file that came from this asset's blend (not linked ones, nor overrides). That is how a model's asset is defined in
    a file, whether it is instanced, appended or made real (and how its images are already shared)."""
    return [mat for mat in bpy.data.materials if not is_linked(mat) and asset_blend_of(mat) == blend_path]


_TYPE_CACHE = {}


def asset_type(context, slug):
    """info.json "type" of a library asset (0 HDRI, 1 texture, 2 model), or None if its info.json is missing."""
    type_ = _TYPE_CACHE.get(slug)
    if type_ is None:
        info = get_asset_info(context, slug)
        if info and "type" in info:
            if len(_TYPE_CACHE) > 4096:
                _TYPE_CACHE.clear()
            type_ = _TYPE_CACHE[slug] = info["type"]
    return type_


# --- Resolvers ------------------------------------------------------------------------------------------------


def _editable(id):
    reason = not_editable_reason(id)
    return not reason, reason


def resolve_world(context, world, source="world", allow_linked=False) -> Optional[Target]:
    asset_id = asset_id_of(context, world, allow_linked)
    if not asset_id:
        return None
    editable, reason = _editable(world)
    return Target(HDRI, asset_id, world, None, None, editable, reason, source)


def resolve_material(context, material, source="material", allow_linked=False) -> Optional[Target]:
    """TEXTURE for a texture's material, MODEL for a material of a model that has been made real."""
    asset_id = asset_id_of(context, material, allow_linked)
    if not asset_id:
        return None
    kind = KIND_OF_TYPE.get(asset_type(context, asset_id))
    if kind not in (TEXTURE, MODEL):
        return None
    editable, reason = _editable(material)
    return Target(kind, asset_id, material, asset_blend_of(material), None, editable, reason, source)


def resolve_collection(context, collection, instance=None, source="selection", allow_linked=False):
    """MODEL for a collection of ours; `instance` is the empty instancing it, if any."""
    asset_id = asset_id_of(context, collection, allow_linked)
    if not asset_id:
        return None
    editable, reason = _editable(collection)
    return Target(MODEL, asset_id, collection, asset_blend_of(collection), instance, editable, reason, source)


def resolve_id(context, id, instance=None, source="material", allow_linked=True):
    """Target for a World, Material or Collection, whichever it is."""
    if isinstance(id, bpy.types.World):
        return resolve_world(context, id, source, allow_linked)
    if isinstance(id, bpy.types.Material):
        return resolve_material(context, id, source, allow_linked)
    if isinstance(id, bpy.types.Collection):
        return resolve_collection(context, id, instance, source, allow_linked)
    return None


def resolve_item_target(context, obj=None, allow_linked=True) -> Optional[Target]:
    """Target for the 3D view Item tab, from the active object (not the selection). First hit wins:
    1. a collection instance of one of our models,
    2. an object inside a collection of ours (model appended without instancing),
    3. the active material slot holds one of our materials,
    4. any other slot holds one (the first),
    otherwise None. Never falls back to the scene's world: HDRI controls live in World properties only.
    Linked data resolves too (editable=False, with a reason)."""
    if obj is None:
        obj = getattr(context, "active_object", None)
    if obj is None:
        return None

    if obj.instance_collection is not None:
        target = resolve_collection(context, obj.instance_collection, obj, "selection", allow_linked)
        if target:
            return target

    # obj.users_collection scans every object in the scene collection; looking in our collections instead costs
    # one lookup per collection that came from a blend, whatever the number of objects
    for collection in bpy.data.collections:
        if collection.library_weak_reference is None and collection.library is None:
            continue
        if collection.objects.get(obj.name) != obj:
            continue
        target = resolve_collection(context, collection, None, "selection", allow_linked)
        if target:
            return target

    target = resolve_material(context, obj.active_material, "selection", allow_linked)
    if target:
        return target
    for slot in obj.material_slots:
        if slot.material is not None:
            target = resolve_material(context, slot.material, "selection", allow_linked)
            if target:
                return target
    return None


# The asset browser shows library files, not scene data, so its resolver has to look for a datablock of the active
# asset in the current file. That is a scan of one datablock collection, cached per asset for a moment (by name, as
# undo replaces datablocks) so that redraws do not cost more in a big file.
_FOUND_CACHE = {}
_FOUND_TTL = 1.0


def clear_caches(*_args):
    _FOUND_CACHE.clear()


def _pools(kind):
    """Where a datablock of this kind of asset can be: a model is a collection, or its materials once made real."""
    return {HDRI: (bpy.data.worlds,), TEXTURE: (bpy.data.materials,), MODEL: (bpy.data.collections, bpy.data.materials)}[kind]


def _find_in_file(context, kind, blend):
    """A datablock in this file that came from `blend`: the scene's world for an HDRI when it is ours, else the
    first of the right type. Linked data counts too."""
    if kind == HDRI:
        world = context.scene.world if context.scene else None
        if world is not None and asset_blend_of(world) == blend:
            return world
    stamp = (len(bpy.data.worlds), len(bpy.data.materials), len(bpy.data.collections))
    key = (kind, blend)
    cached = _FOUND_CACHE.get(key)
    now = time.monotonic()
    if cached is not None and cached[1] == stamp and now - cached[0] < _FOUND_TTL:
        found = cached[2]
    else:
        found = None
        for index, pool in enumerate(_pools(kind)):
            for candidate in pool:
                if (candidate.library_weak_reference or candidate.library) and asset_blend_of(candidate) == blend:
                    found = (index, candidate.name, candidate.library.filepath if candidate.library else None)
                    break
            if found:
                break
        if len(_FOUND_CACHE) > 256:
            _FOUND_CACHE.clear()
        _FOUND_CACHE[key] = (now, stamp, found)
    if found is None:
        return None
    index, name, library = found
    return _pools(kind)[index].get((name, library))


def resolve_asset_in_file(context, asset=None) -> Optional[Target]:
    """Target for the asset browser's active asset (context.asset), if it is one of ours. `id` is the datablock of
    that asset in the current file, or None when the file does not have it (then `editable` is False and `reason` is
    REASON_NO_DATA). None when there is no active asset or it is not in the Poly Haven library."""
    asset = asset or getattr(context, "asset", None)
    path = getattr(asset, "full_library_path", "") if asset is not None else ""
    if not path:
        return None
    blend = _resolve(path)
    lib_path = _library_path(context)
    if lib_path is None or lib_path not in blend.parents:
        return None
    slug = blend.stem
    kind = KIND_OF_TYPE.get(asset_type(context, slug))
    if kind is None:
        return None
    id = _find_in_file(context, kind, blend)
    if id is None:
        return Target(kind, slug, None, blend, None, False, REASON_NO_DATA, "asset_browser")
    target = resolve_id(context, id, None, "asset_browser", True)
    if target is None:  # a datablock from the blend that is not recognised as ours (library moved, etc.)
        return Target(kind, slug, None, blend, None, False, REASON_NO_DATA, "asset_browser")
    return target


# --- Menus and operators --------------------------------------------------------------------------------------


def context_target(context, kind) -> Optional[Target]:
    """The target a menu or operator should act on: what the panel passed with layout.context_pointer_set, else
    what the context members give (world / material / the active object's instanced collection)."""
    id = getattr(context, POINTER_ID, None)
    if id is not None:
        return resolve_id(context, id, getattr(context, POINTER_OBJECT, None))
    if kind == HDRI:
        return resolve_world(context, getattr(context, "world", None))
    obj = getattr(context, "object", None)
    if kind == MODEL and obj is not None and obj.instance_collection is not None:
        return resolve_collection(context, obj.instance_collection, obj, "material")
    return resolve_material(context, getattr(context, "material", None))


def context_material(context):
    """The material that texture operators act on: the panel's target if it is a material, else context.material."""
    id = getattr(context, POINTER_ID, None)
    if isinstance(id, bpy.types.Material):
        return id
    return getattr(context, "material", None)


def context_instance(context):
    """The object instancing the model (for LOD switching and Edit Asset): the panel's, else context.object."""
    obj = getattr(context, POINTER_OBJECT, None)
    return obj if obj is not None else getattr(context, "object", None)


def set_target_context(layout, target):
    """Make the target reachable from menus and operators drawn from this layout."""
    if target.id is not None:
        layout.context_pointer_set(POINTER_ID, target.id)
    if target.instance is not None:
        layout.context_pointer_set(POINTER_OBJECT, target.instance)
