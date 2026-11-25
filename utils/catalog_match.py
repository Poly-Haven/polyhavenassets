"""Asset catalogs from blender_assets.cats.txt. Pure Python (no bpy) so it can be tested fast and run in the
make_blend.py subprocess.

The file lists catalogs least specific first ("UUID:path/of/catalog:simple name"). The top level catalog of each
type is HDRIs, Textures or Models.
"""

from pathlib import Path

TYPE_NAMES = {0: "HDRIs", 1: "Textures", 2: "Models"}

CATALOG_FILE = Path(__file__).parents[1] / "blender_assets.cats.txt"

_cache = {}


def parse_catalogs(text: str):
    """[(uuid, path)] in file order. Comments, blank lines and the VERSION line are skipped."""
    catalogs = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or line.startswith("VERSION"):
            continue
        parts = line.split(":")
        if len(parts) < 2:
            continue
        catalogs.append((parts[0], parts[1]))
    return catalogs


def load_catalogs(catalog_file=None):
    """parse_catalogs() of the add-on's own catalog file (or another), cached until the file changes."""
    path = Path(catalog_file) if catalog_file else CATALOG_FILE
    mtime = path.stat().st_mtime_ns
    cached = _cache.get(path)
    if cached and cached[0] == mtime:
        return cached[1]
    catalogs = parse_catalogs(path.read_text())
    _cache[path] = (mtime, catalogs)
    return catalogs


def catalog_for(asset_type, categories, catalogs=None):
    """The catalog id an asset goes in. Same result as make_blend.get_catalog_id: the most specific catalog of the
    asset's type whose whole path (below the type) is among the asset's categories, else the type's top level one.

    asset_type is 0/1/2 or "0"/"1"/"2"; categories is the asset's list of categories as the API gives them.
    """
    if catalogs is None:
        catalogs = load_catalogs()
    type_name = TYPE_NAMES[int(asset_type)]
    last_cat = None
    for uuid, path in reversed(catalogs):  # most specific to least specific
        crumbs = path.split("/")
        if crumbs[0] != type_name:
            continue
        last_cat = uuid  # In case the asset is in none of the categories, fall back to the top level type catalog
        if len(crumbs) == 1:
            continue
        if all(crumb.lower() in categories for crumb in crumbs[1:]):
            return uuid
    return last_cat


def catalog_path(uuid, catalogs=None):
    """The full path of a catalog ("Textures/Rock/Cliff"), or None."""
    for cat_uuid, path in catalogs if catalogs is not None else load_catalogs():
        if cat_uuid == uuid:
            return path
    return None


def catalog_descendants(uuid, catalogs=None):
    """The set of catalog ids at or below this one (a parent catalog includes its children). Empty if unknown."""
    if catalogs is None:
        catalogs = load_catalogs()
    path = catalog_path(uuid, catalogs)
    if path is None:
        return set()
    prefix = path + "/"
    return {cat_uuid for cat_uuid, p in catalogs if p == path or p.startswith(prefix)}


def catalogs_for_type(asset_type, catalogs=None):
    """[(uuid, path)] of the catalogs of one type (0/1/2), in file order, including the type's top level one."""
    if catalogs is None:
        catalogs = load_catalogs()
    type_name = TYPE_NAMES[int(asset_type)]
    return [(u, p) for u, p in catalogs if p.split("/")[0] == type_name]
