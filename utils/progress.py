import math


def init(context, num_items, word="Progress"):
    props = context.window_manager.pha_props
    props.progress_word = word
    props.progress_total = num_items
    props.progress_percent = 0
    props.progress_cancel = False


def update(context, prog, text=None):
    props = context.window_manager.pha_props
    props.progress_percent = math.floor(prog / max(1, props.progress_total) * 100)
    context.workspace.status_text_set_internal(text)  # Forces statusbar redraw
    for a in context.screen.areas:
        if a.type == "PROPERTIES":
            a.tag_redraw()


def reset_all():
    """Clear the progress state of every window manager and every window's status text: for unregister() (a running modal is
    freed by Blender without its cancel(), and a progress_total left behind greys out Fetch and Bulk Download for good) and for
    register() (the old values survive in the window manager when the add-on is enabled again). Main thread."""
    import bpy

    try:
        window_managers = list(bpy.data.window_managers)
    except AttributeError:  # register() while Blender starts: bpy.data is restricted, and there is no stale state to clear
        return
    for wm in window_managers:
        props = getattr(wm, "pha_props", None)
        if props is not None:
            props.progress_percent = 0
            props.progress_total = 0
            props.progress_cancel = False
            props.progress_word = ""
        for window in wm.windows:
            try:
                window.workspace.status_text_set_internal(None)
            except Exception:
                pass


def end(context):
    props = context.window_manager.pha_props
    props.progress_percent = 0
    props.progress_total = 0
    context.workspace.status_text_set_internal(None)  # Forces statusbar redraw, remove text
    for a in context.screen.areas:
        if a.type == "PROPERTIES":
            a.tag_redraw()
