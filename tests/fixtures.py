"""Helpers for the add-on's tests. Everything here runs inside Blender.

Tests never touch a real Poly Haven library. A few assets are copied from a source library (env PHA_TEST_LIBRARY,
default C:\\tmp\\phassets) into a work folder (env PHA_TEST_WORK, default E:\\pha_tests) and the "Poly Haven" asset
library of the test session points at the copies. The work folder must not be on T: (shared) or C: (system).
"""

import importlib
import os
import shutil
import sys
import time
import traceback
from pathlib import Path

import bpy

REPO = Path(__file__).resolve().parents[1]
PACKAGE = REPO.name  # polyhavenassets_legacy

SOURCE_LIBRARY = Path(os.environ.get("PHA_TEST_LIBRARY", r"C:\tmp\phassets"))
WORK = Path(os.environ.get("PHA_TEST_WORK", r"E:\pha_tests"))
LIBRARY = WORK / "library"

# One of each kind, plus a multi-material model and a model with levels of detail
HDRI = "abandoned_parking"
TEXTURE = "rocky_terrain_02"
MODEL = "Barrel_01"
MODEL_MULTI = "Camera_01"  # 4 materials
MODEL_LOD = "flower_gazania"  # LOD0..LOD3
ALL_FIXTURES = [HDRI, TEXTURE, MODEL, MODEL_MULTI, MODEL_LOD]

_TYPE_FOLDERS = ("HDRIs", "Textures", "Models")


def _check_work_dir():
    drive = WORK.drive.upper()
    if drive in ("T:", "C:"):
        raise RuntimeError(f"Refusing to use {WORK} for test files (T: is shared, C: is the system drive)")


# --- Results --------------------------------------------------------------------------------------------------

_results = {"passed": 0, "failed": 0}


def check(condition, name, detail=""):
    """Record one check. Prints "PASS name" / "FAIL name: detail", which tests/run.py collects."""
    if condition:
        _results["passed"] += 1
        print(f"PASS {name}")
    else:
        _results["failed"] += 1
        print(f"FAIL {name}: {detail}" if detail else f"FAIL {name}")
    return bool(condition)


def skip(name, why):
    print(f"SKIP {name}: {why}")


def finish():
    """Print the summary line and exit Blender with a non-zero code if anything failed."""
    print(f"SUMMARY {_results['passed']} passed, {_results['failed']} failed")
    sys.stdout.flush()
    sys.exit(1 if _results["failed"] else 0)


def run(*test_functions):
    """Run each test function, turning an exception into a failure instead of aborting the rest."""
    for fn in test_functions:
        started = time.monotonic()
        try:
            fn()
        except Exception:
            check(False, f"{fn.__name__} raised", traceback.format_exc())
        print(f"TIME {time.monotonic() - started:6.1f} s {fn.__name__}")  # where a file's time goes, for the logs
    finish()


# --- Library --------------------------------------------------------------------------------------------------


def _source_dir(slug):
    for candidate in [SOURCE_LIBRARY / slug] + [SOURCE_LIBRARY / folder / slug for folder in _TYPE_FOLDERS]:
        if (candidate / "info.json").exists():
            return candidate
    raise FileNotFoundError(f"{slug} not found in the source library {SOURCE_LIBRARY} (set PHA_TEST_LIBRARY)")


def asset_dir(slug):
    return LIBRARY / slug


def setup_library(*slugs):
    """Copy the fixture assets to the work folder (once) and point the "Poly Haven" asset library at it."""
    _check_work_dir()
    LIBRARY.mkdir(parents=True, exist_ok=True)
    for slug in slugs or ALL_FIXTURES:
        if not asset_dir(slug).exists():
            shutil.copytree(_source_dir(slug), asset_dir(slug))

    prefs = bpy.context.preferences
    prefs.use_preferences_save = False  # Never write the test session's preferences anywhere
    libs = prefs.filepaths.asset_libraries
    lib = next((lib for lib in libs if lib.name.lower() == "poly haven"), None)
    if lib is None:
        lib = libs.new(name="Poly Haven", directory=str(LIBRARY))
    lib.path = str(LIBRARY)
    return LIBRARY


def add_resolution(slug, res):
    """Make `res` (e.g. "2k") exist locally by copying the 1k files under the new names, so switching resolution
    needs no download. The files are 1k pixels in disguise; only their names matter to the tests."""
    import json

    folder = asset_dir(slug)
    info = json.loads((folder / "info.json").read_text())
    files = info["files"]
    if "hdri" in files:
        src, dst = folder / f"{slug}_1k.hdr", folder / f"{slug}_{res}.hdr"
        if not dst.exists():
            shutil.copyfile(src, dst)
        return
    for sub_path in files["blend"][res]["blend"]["include"]:
        dst = folder / sub_path
        src = folder / sub_path.replace(f"_{res}.", "_1k.")
        if not dst.exists() and src.exists():
            shutil.copyfile(src, dst)


def load_addon():
    """Enable the add-on from the repo folder, the way Blender does."""
    sys.path.insert(0, str(REPO.parent))
    import addon_utils

    addon_utils.enable(PACKAGE, default_set=True)
    module = importlib.import_module(PACKAGE)
    # The info box fetches sponsor names from the API in a thread; tests stay offline
    info_box = importlib.import_module(f"{PACKAGE}.ui.asset_info_box")
    import json

    for slug in ALL_FIXTURES:
        if not (asset_dir(slug) / "info.json").exists():  # a test that copied only some fixtures, or none, to a fresh work folder
            continue
        info = json.loads((asset_dir(slug) / "info.json").read_text())
        for uid in info.get("sponsors", []):
            if isinstance(uid, str):
                info_box.SPONSOR_INFO[uid] = {"name": "Sponsor"}
    return module


def addon_module(name):
    """A submodule of the add-on, imported by its real name so it is the one the registered add-on uses."""
    return importlib.import_module(f"{PACKAGE}.{name}")


def new_scene():
    """Empty the session (keeps preferences and the registered add-on)."""
    for collection in (bpy.data.objects, bpy.data.collections, bpy.data.materials, bpy.data.worlds, bpy.data.images):
        for item in list(collection):
            collection.remove(item)


# --- Appending ------------------------------------------------------------------------------------------------


def _append(slug, datablock_type, name, **kwargs):
    blend = asset_dir(slug) / f"{slug}.blend"
    bpy.ops.wm.append(
        filepath=str(blend / datablock_type / name),
        directory=str(blend / datablock_type) + os.sep,
        filename=name,
        link=False,
        **kwargs,
    )


def append_hdri(slug=HDRI, assign_to_scene=True):
    """Append the asset's world and (optionally) make it the scene's world."""
    with bpy.data.libraries.load(str(asset_dir(slug) / f"{slug}.blend")) as (data_from, _):
        name = slug if slug in data_from.worlds else data_from.worlds[0]
    _append(slug, "World", name)
    world = bpy.data.worlds[name]
    if assign_to_scene:
        bpy.context.scene.world = world
    return world


def append_texture(slug=TEXTURE):
    """Append the asset's material and put it on a plane. Returns (material, object)."""
    _append(slug, "Material", slug)
    material = bpy.data.materials[slug]
    bpy.ops.mesh.primitive_plane_add()
    obj = bpy.context.active_object
    obj.name = f"{slug}_plane"
    obj.data.materials.append(material)
    return material, obj


def append_model(slug=MODEL, collection=None, instance=True):
    """Append the asset's collection. Instanced (default) returns the empty; otherwise the collection is linked
    into the scene and the first object in it is returned. Returns (collection, object)."""
    collection = collection or slug
    _append(slug, "Collection", collection, instance_collections=instance)
    col = bpy.data.collections[collection]
    if instance:
        obj = next(o for o in bpy.data.objects if o.instance_collection == col)
    else:
        if col.name not in bpy.context.scene.collection.children:
            bpy.context.scene.collection.children.link(col)
        obj = col.all_objects[0]
    return col, obj


def make_real(obj):
    """Object > Apply > Make Instances Real, on one object. Returns the objects it created."""
    for other in bpy.data.objects:
        other.select_set(False)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    before = set(bpy.data.objects)
    bpy.ops.object.duplicates_make_real()
    return [o for o in bpy.data.objects if o not in before]


def select(obj):
    for other in bpy.context.view_layer.objects:
        other.select_set(False)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj


# --- Drawing without a window ---------------------------------------------------------------------------------


class FakeLayout:
    """Stands in for a UILayout and records what a draw function asks of it, so panels can be drawn headless.
    Every call is appended to `log` as (method, args, kwargs) and returns another FakeLayout on the same log.

    Context pointers behave as in Blender: a sub-layout inherits the pointers its parent has *when the sub-layout is
    created*; one set on the parent afterwards does not reach it. `uses` records, for every menu and operator drawn,
    the pointers that were visible to it: (method, first argument, dict of pointers)."""

    closed = set()  # ids of layout panels whose body is None (collapsed), as Blender gives it

    def __init__(self, log=None, headers=None, pointers=None, uses=None):
        self.log = [] if log is None else log
        self.headers = [] if headers is None else headers  # (idname, FakeLayout) of every layout panel header
        self.pointers = {} if pointers is None else dict(pointers)  # copied: inherited at creation, not shared
        self.uses = [] if uses is None else uses

    def _child(self):
        return FakeLayout(self.log, self.headers, self.pointers, self.uses)

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)

        def call(*args, **kwargs):
            self.log.append((name, args, kwargs))
            if name == "context_pointer_set":
                self.pointers[args[0]] = args[1]
            elif name in ("menu", "operator", "operator_menu_enum", "popover"):
                self.uses.append((name, args[0] if args else None, dict(self.pointers)))
            return self._child()

        def panel(idname, **kwargs):
            """layout.panel() gives (header, body); the header's calls are kept apart from the body's."""
            self.log.append((name, (idname,), kwargs))
            header = FakeLayout([], self.headers, self.pointers, self.uses)
            self.headers.append((idname, header))
            return header, None if idname in FakeLayout.closed else self._child()

        return panel if name == "panel" else call

    def summary(self):
        """The log reduced to what the user would see and click: labels, buttons, menus, props, in order."""
        out = []
        for name, args, kwargs in self.log:
            if name in ("operator", "menu", "prop", "label", "separator", "box", "column", "row", "split"):
                kwargs = {k: v for k, v in kwargs.items() if k != "icon_value"}
                out.append((name,) + tuple(args) + tuple(sorted(kwargs.items())))
        return out


class PanelProxy:
    """`self` for calling a registered Panel's draw functions directly with a FakeLayout."""

    def __init__(self, cls, layout):
        import inspect

        self._cls, self.layout = cls, layout
        self._inspect = inspect

    def __getattr__(self, name):
        import functools

        attr = self._inspect.getattr_static(self._cls, name)
        if isinstance(attr, classmethod):
            return getattr(self._cls, name)
        if callable(attr):
            return functools.partial(attr, self)
        return attr


def draw_panel(class_name, **context_members):
    """Run a registered panel's poll, draw_header and draw with the given context members overridden
    (world=..., material=..., object=...). Returns (header FakeLayout, body FakeLayout), or None if poll fails."""
    cls = getattr(bpy.types, class_name)
    with bpy.context.temp_override(**context_members):
        context = bpy.context
        if not cls.poll(context):
            return None
        header, body = FakeLayout(), FakeLayout()
        cls.draw_header(PanelProxy(cls, header), context)
        cls.draw(PanelProxy(cls, body), context)
        return header, body
