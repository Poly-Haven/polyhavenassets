"""The add-on enables, disables and enables again cleanly, including props.register / props.unregister (WP0)."""

import sys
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


if __name__ == "__main__":
    fixtures.run(test_enable_disable_enable)
