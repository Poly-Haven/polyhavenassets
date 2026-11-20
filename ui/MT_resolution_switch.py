import bpy
import logging
from ..utils.is_ph_asset import is_ph_asset
from ..utils.get_asset_info import get_asset_info
from ..utils.get_asset_lib import get_asset_lib
from ..utils.abspath import abspath
from ..utils.asset_paths import find_asset_dir
from ..utils.filesize import filesize

log = logging.getLogger(__name__)

_bl_label = "Resolution"
_bl_description = "Choose between the available texture resolutions for this asset and download its files if needed"


def _draw(self, context, asset):
    asset_id = is_ph_asset(context, asset)
    info = get_asset_info(context, asset_id)
    if not info or "files" not in info:
        # e.g. a locked early-access placeholder made by the v2 extension in a shared library
        self.layout.label(text="No files for this asset yet")
        return
    if isinstance(asset, bpy.types.World):
        files = info["files"]["hdri"]
    else:
        files = info["files"]["blend"]
    sorted_resolutions = sorted(files.keys(), key=lambda x: int(x[:-1]))

    asset_lib_path = abspath(get_asset_lib(context).path)
    folder = find_asset_dir(asset_lib_path, asset_id, info["type"]) or asset_lib_path / asset_id

    for res in sorted_resolutions:
        local = True
        if isinstance(asset, bpy.types.World):
            size = files[res]["hdr"]["size"]
            if not (folder / f"{asset_id}_{res}.hdr").exists():
                local = False
        else:
            size = files[res]["blend"]["size"]
            for sub_path, file_info in files[res]["blend"]["include"].items():
                size += file_info["size"]
                if local:
                    if not (folder / sub_path).exists():
                        local = False

        op = self.layout.operator(
            "pha.resolution_switch", text=f"{res.upper()}  ({filesize(size)})", icon="CHECKMARK" if local else "IMPORT"
        )
        op.res = res
        op.asset_id = asset_id


class PHA_MT_resolution_switch_hdri(bpy.types.Menu):
    bl_label = _bl_label
    bl_description = _bl_description

    def draw(self, context):
        _draw(self, context, context.world)


class PHA_MT_resolution_switch_texture(bpy.types.Menu):
    bl_label = _bl_label
    bl_description = _bl_description

    def draw(self, context):
        _draw(self, context, context.material)


class PHA_MT_resolution_switch_model(bpy.types.Menu):
    bl_label = _bl_label
    bl_description = _bl_description

    def draw(self, context):
        _draw(self, context, context.object.instance_collection)
