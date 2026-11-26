if "bpy" not in locals():
    from . import pull_from_polyhaven
    from . import tex_scale_fix
    from . import tex_displacement_setup
    from . import reset_adjustments
    from . import resolution_switch
    from . import cancel_download
    from . import go_to_asset
    from . import lod_switch
    from . import dismiss_news
    from . import hide_support_box
else:
    import importlib

    importlib.reload(pull_from_polyhaven)
    importlib.reload(tex_scale_fix)
    importlib.reload(tex_displacement_setup)
    importlib.reload(reset_adjustments)
    importlib.reload(resolution_switch)
    importlib.reload(cancel_download)
    importlib.reload(go_to_asset)
    importlib.reload(lod_switch)
    importlib.reload(dismiss_news)
    importlib.reload(hide_support_box)

import bpy  # noqa: F401

classes = [
    pull_from_polyhaven.PHA_OT_pull_from_polyhaven,
    tex_scale_fix.PHA_OT_tex_scale_fix,
    tex_displacement_setup.PHA_OT_tex_displacement_setup,
    reset_adjustments.PHA_OT_reset_adjustments,
    resolution_switch.PHA_OT_resolution_switch,
    cancel_download.PHA_OT_cancel_download,
    go_to_asset.PHA_OT_go_to_asset,
    lod_switch.PHA_OT_lod_switch,
    dismiss_news.PHA_OT_dismiss_news,
    hide_support_box.PHA_OT_hide_support_box,
]
