import json
from .asset_paths import find_asset_dir
from .get_asset_lib import get_asset_lib
from ..utils.abspath import abspath


def get_asset_info(context, slug):
    asset_lib = get_asset_lib(context)
    if asset_lib is None:
        return
    folder = find_asset_dir(abspath(asset_lib.path), slug)
    if folder is None:
        return
    info_fp = folder / "info.json"

    with info_fp.open("r") as f:
        info = json.load(f)
    return info
