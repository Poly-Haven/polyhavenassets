from pathlib import Path

# New libraries keep each asset type in its own folder (<library>/HDRIs/<slug>). Libraries that already
# hold assets loose in the root (<library>/<slug>, every library made before v2) keep that layout, so an
# existing library is never reorganised and the legacy add-on can keep sharing it.
TYPE_FOLDERS = {0: "HDRIs", 1: "Textures", 2: "Models"}

FLAT = "flat"
TYPED = "typed"


def library_layout(lib_dir: Path) -> str:
    """FLAT if any asset already sits in the library root, otherwise TYPED (which includes an empty library)."""
    if not lib_dir.exists():
        return TYPED
    type_folders = set(TYPE_FOLDERS.values())
    for child in lib_dir.iterdir():
        if child.name in type_folders or not child.is_dir():
            continue
        if (child / "info.json").exists():
            return FLAT
    return TYPED


def find_asset_dir(lib_dir: Path, slug: str, asset_type: int = None):
    """Where this asset already is, in either layout, or None if it isn't in the library yet."""
    candidates = []
    if asset_type in TYPE_FOLDERS:
        candidates.append(lib_dir / TYPE_FOLDERS[asset_type] / slug)
    candidates.append(lib_dir / slug)
    if asset_type not in TYPE_FOLDERS:
        candidates += [lib_dir / folder / slug for folder in TYPE_FOLDERS.values()]
    for path in candidates:
        if (path / "info.json").exists():
            return path
    return None


def asset_dir(lib_dir: Path, slug: str, asset_type: int, layout: str = None) -> Path:
    """The folder this asset lives in: wherever it already is, else where the library's layout puts a new one."""
    existing = find_asset_dir(lib_dir, slug, asset_type)
    if existing:
        return existing
    if layout is None:
        layout = library_layout(lib_dir)
    if layout == FLAT:
        return lib_dir / slug
    return lib_dir / TYPE_FOLDERS[asset_type] / slug
