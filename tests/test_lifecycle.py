"""The add-on enables, disables and enables again cleanly, including props.register / props.unregister (WP0)."""

import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import addon_utils  # noqa: E402
import bpy  # noqa: E402
import fixtures  # noqa: E402
from fixtures import check  # noqa: E402


def test_enable_disable_enable():
    fixtures.setup_library(fixtures.HDRI)
    fixtures.load_addon()
    check(hasattr(bpy.types, "PHA_PT_asset_hdri"), "panels registered on enable")
    check(hasattr(bpy.types.WindowManager, "pha_props"), "pha_props registered on enable")
    module = fixtures.addon_module("props")
    check(callable(module.register) and callable(module.unregister), "props.register / unregister exist")

    addon_utils.disable(fixtures.PACKAGE, default_set=True)
    check(not hasattr(bpy.types, "PHA_PT_asset_hdri"), "panels gone after disable")
    check(not hasattr(bpy.types.WindowManager, "pha_props"), "pha_props gone after disable")

    addon_utils.enable(fixtures.PACKAGE, default_set=True)
    check(hasattr(bpy.types, "PHA_PT_asset_hdri"), "panels registered again after re-enable")


def pha_names():
    return sorted(n for n in dir(bpy.types) if n.startswith("PHA_"))


def test_bulk_pieces_register_and_reenable():
    """Bulk Download and Bulk Delete register with the add-on, leave nothing behind on disable and register again.

    Reload Scripts is not tried here: in a background Blender it does not reload anything. gui_milestones and
    gui_bulk_lifecycle cover it in a real window."""
    fixtures.setup_library(fixtures.HDRI)
    fixtures.load_addon()
    names = pha_names()
    for name in (
        "PHA_OT_bulk_download", "PHA_OT_bulk_download_job", "PHA_OT_bulk_download_prepare", "PHA_OT_bulk_download_reset",
        "PHA_OT_bulk_delete", "PHA_OT_bulk_delete_scan", "PHA_OT_bulk_delete_confirm", "PHA_OT_bulk_delete_run", "PHA_UL_bulk_assets",
    ):
        check(name in names, f"{name} registered on enable")
    props = bpy.context.window_manager.pha_props.bl_rna.properties
    check("bulk_download" in props and "bulk_delete" in props, "bulk_download and bulk_delete live on pha_props")
    addon_utils.disable(fixtures.PACKAGE, default_set=True)
    check(not pha_names(), "no PHA_ class left after disable", str(pha_names()))
    check(not hasattr(bpy.types.WindowManager, "pha_props"), "pha_props gone after disable")
    for round_ in (1, 2):
        addon_utils.enable(fixtures.PACKAGE, default_set=True)
        check(pha_names() == names, f"same classes after enable {round_}")
        props = bpy.context.window_manager.pha_props.bl_rna.properties
        check("bulk_download" in props and "bulk_delete" in props, f"bulk properties after enable {round_}")
    addon_utils.disable(fixtures.PACKAGE, default_set=True)
    check(not pha_names(), "no PHA_ class left after the final disable")
    check([t.name for t in threading.enumerate()] == ["MainThread"], "no thread left behind", str(threading.enumerate()))


if __name__ == "__main__":
    fixtures.run(test_enable_disable_enable, test_bulk_pieces_register_and_reenable)
