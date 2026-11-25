import bpy
import logging
from concurrent.futures import ThreadPoolExecutor
from time import sleep
from ..utils.get_asset_info import get_asset_info
from ..utils.get_asset_lib import get_asset_lib
from ..utils import targets
from ..utils.abspath import abspath
from ..utils import progress
from ..utils.update_image import update_image

log = logging.getLogger(__name__)


def get_images_in_tree(tree):
    for node in tree.nodes:
        if hasattr(node, "image"):
            if node.image is None:
                continue
            if not node.image.filepath:
                continue
            yield node.image
        if hasattr(node, "node_tree"):
            yield from get_images_in_tree(node.node_tree)


class PHA_OT_resolution_switch(bpy.types.Operator):
    bl_idname = "pha.resolution_switch"
    bl_label = "Swap texture resolution"
    bl_description = "Choose between the available texture resolutions for this asset and download its files if needed"
    bl_options = {"REGISTER", "UNDO"}

    res: bpy.props.StringProperty()
    asset_id: bpy.props.StringProperty()

    prog = 0
    prog_text = None
    num_downloaded = 0
    _timer = None
    th = None

    @classmethod
    def poll(self, context):
        return context.window_manager.pha_props.progress_total == 0

    def modal(self, context, event):
        if event.type == "TIMER":
            progress.update(context, self.prog, self.prog_text)

            if not self.th.is_alive():
                log.debug("FINISHED ALL THREADS")
                progress.end(context)
                self.th.join()
                return {"FINISHED"}

        return {"PASS_THROUGH"}

    def execute(self, context):
        import threading

        def long_task(self, images, lib_path):
            executor = ThreadPoolExecutor(max_workers=20)
            progress.init(context, len(images), word="Downloading")
            threads = []

            for img in images:
                t = executor.submit(update_image, img, self.asset_id, self.res, lib_path, info)
                threads.append(t)

            finished_threads = []
            while True:
                for tt in threads:
                    if tt._state == "FINISHED":
                        if tt not in finished_threads:
                            finished_threads.append(tt)
                            self.prog += 1
                            if tt.result() is not None:
                                self.num_downloaded += 1
                                self.prog_text = f"Downloaded {tt.result()}"
                if all(t._state == "FINISHED" for t in threads):
                    break
                sleep(0.5)

        asset_lib = get_asset_lib(context)
        if asset_lib is None:
            self.report(
                {"ERROR"},
                'First open Preferences > File Paths and create an asset library named "Poly Haven"',
            )
            return {"CANCELLED"}
        if not abspath(asset_lib.path).exists():
            self.report(
                {"ERROR"},
                "Asset library path not found! Please check the folder still exists",
            )
            return {"CANCELLED"}

        info = get_asset_info(context, self.asset_id)

        target = targets.context_target(context, targets.KIND_OF_TYPE[info["type"]])
        if target is None:
            self.report({"ERROR"}, f"Cannot find {self.asset_id} in this file")
            return {"CANCELLED"}
        if not target.editable:
            self.report({"ERROR"}, target.reason)
            return {"CANCELLED"}

        datablock = target.id
        trees = []
        if info["type"] in (0, 1):
            trees.append(datablock.node_tree)
        elif info["type"] == 2:
            # Every material of the model, whether it is instanced, appended or made real
            materials = list(target.materials)
            if isinstance(datablock, bpy.types.Collection):
                for obj in datablock.all_objects:
                    for slot in obj.material_slots:
                        if slot.material is not None and slot.material not in materials:
                            materials.append(slot.material)
            for mat in materials:
                if not hasattr(mat, "node_tree") or mat.node_tree is None:
                    continue
                trees.append(mat.node_tree)
                mat["res"] = self.res
            # Collections of this asset (instanced or not) show the resolution in their headers too
            for col in bpy.data.collections:
                if not targets.is_linked(col) and targets.asset_blend_of(col) == target.blend:
                    col["res"] = self.res
        datablock["res"] = self.res

        images = []
        lib_path = abspath(asset_lib.path)
        for tree in trees:
            images += get_images_in_tree(tree)
        images = list(set(images))

        images_exist = []
        for img in images:
            images_exist.append(update_image(img, self.asset_id, self.res, lib_path, info, dry_run=True))

        if all(images_exist):
            for img in images:
                update_image(img, self.asset_id, self.res, lib_path, info, dry_run=False)
            return {"FINISHED"}
        else:
            self.th = threading.Thread(target=long_task, args=(self, images, lib_path))
            self.th.start()

            wm = context.window_manager
            self._timer = wm.event_timer_add(0.1, window=context.window)
            wm.modal_handler_add(self)
            return {"RUNNING_MODAL"}
