import bpy
import logging
from ..utils import targets
from ..utils.get_asset_info import get_asset_info
from ..utils.get_asset_lib import get_asset_lib
from ..utils.abspath import abspath
from ..utils.asset_paths import find_asset_dir
from ..utils.filesize import filesize

log = logging.getLogger(__name__)

_bl_label = "Resolution"
_bl_description = "Choose between the available texture resolutions for this asset and download its files if needed"


def _draw(self, context, target):
    if target is None:
        return
    asset_id = target.asset_id
    info = get_asset_info(context, asset_id)
    if not info or "files" not in info:
        # e.g. a locked early-access placeholder made by the v2 extension in a shared library
        self.layout.label(text="No files for this asset yet")
        return
    is_hdri = target.kind == targets.HDRI
    if is_hdri:
        files = info["files"]["hdri"]
    else:
        files = info["files"]["blend"]
    sorted_resolutions = sorted(files.keys(), key=lambda x: int(x[:-1]))

    asset_lib_path = abspath(get_asset_lib(context).path)
    folder = find_asset_dir(asset_lib_path, asset_id, info["type"]) or asset_lib_path / asset_id

    for res in sorted_resolutions:
        local = True
        if is_hdri:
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
        _draw(self, context, targets.context_target(context, targets.HDRI))


class PHA_MT_resolution_switch_texture(bpy.types.Menu):
    bl_label = _bl_label
    bl_description = _bl_description

    def draw(self, context):
        _draw(self, context, targets.context_target(context, targets.TEXTURE))


class PHA_MT_resolution_switch_model(bpy.types.Menu):
    bl_label = _bl_label
    bl_description = _bl_description

    def draw(self, context):
        _draw(self, context, targets.context_target(context, targets.MODEL))
