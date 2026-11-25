import bpy
import logging
from .. import ephemeral
from ..utils import download_stream, http_pool, live_jobs, progress
from ..utils.abspath import abspath
from ..utils.bulk_prepare import PrepareState, fetch_asset_list, run_prepare
from ..utils.early_access import early_access
from ..utils.get_asset_lib import get_asset_lib

log = logging.getLogger(__name__)


def on_prepared(context, result):
    """HOOK for the Bulk Download dialog package: called on the main thread, from the modal's timer, once prepare has
    finished (not cancelled, no error). result is a utils.bulk_prepare.PrepareResult. Hands it to the dialog, which fills
    the list, applies the remembered job and opens."""
    ephemeral.bulk_prepared = result
    from .bulk_download import open_dialog

    open_dialog(context, result)


class _Job:
    """What the worker thread and the modal share, apart from the PrepareState."""

    def __init__(self):
        self.state = PrepareState()
        self.error = None
        self.result = None


class PHA_OT_bulk_download_prepare(bpy.types.Operator):
    bl_idname = "pha.bulk_download_prepare"
    bl_label = "Bulk Download..."
    bl_description = (
        "Choose assets and resolutions to download in the background, "
        "so switching resolution later is instant and works offline"
    )
    bl_options = {"INTERNAL"}

    # The worker thread must never touch bpy, and that includes this operator (a struct that is gone once the
    # operator ends): it only sees `job`, a plain object, and `state` (threading.Event inside).
    _timer = None
    th = None
    job = None

    @classmethod
    def poll(cls, context):
        if bpy.app.version_string < "3.2.0":
            return False
        return live_jobs.idle(cls, context)

    def _finish(self, context):
        wm = context.window_manager
        if self._timer is not None:
            live_jobs.remove_timer(wm, self._timer)
            self._timer = None
        progress.end(context)

    def modal(self, context, event):
        if event.type != "TIMER":
            return {"PASS_THROUGH"}
        props = context.window_manager.pha_props
        state = self.job.state

        if download_stream.user_cancel_requested() or state.cancelled:  # the statusbar X (or cancel_all)
            # Ends now: the worker notices on its next poll, writes nothing and opens nothing. Its own event; nobody clears it.
            state.request_cancel()
            self._finish(context)
            self.report({"INFO"}, "Bulk download preparation cancelled")
            return {"CANCELLED"}

        if state.total:
            props.progress_total = state.total  # Known once the cache has been checked
        progress.update(context, state.done, state.text)

        if self.th.is_alive():
            return {"PASS_THROUGH"}

        self.th.join()
        self._finish(context)
        if self.job.error:
            self.report({"ERROR"}, self.job.error)
            return {"CANCELLED"}
        if self.job.result is None:
            return {"CANCELLED"}
        if self.job.result.unknown:
            self.report({"WARNING"}, f"Sizes unknown for {len(self.job.result.unknown)} assets (they can be retried later)")
        on_prepared(context, self.job.result)
        return {"FINISHED"}

    def cancel(self, context):
        """Blender calls this when the modal is ended from outside: the add-on is unregistered, a file is loaded or
        Blender quits. The worker stops at its next poll and writes nothing."""
        if self.job is not None:
            self.job.state.request_cancel()
        try:
            self._finish(context)
        except Exception:  # the add-on's properties may be gone already
            log.exception("Bulk Download prepare: could not clean up after the operator was cancelled from outside")

    def execute(self, context):
        if live_jobs.busy():
            self.report({"WARNING"}, live_jobs.STILL_STOPPING)
            return {"CANCELLED"}
        asset_lib = get_asset_lib(context)
        if asset_lib is None:
            self.report({"ERROR"}, 'First open Preferences > File Paths and create an asset library named "Poly Haven"')
            return {"CANCELLED"}
        lib_dir = abspath(asset_lib.path)
        if not lib_dir.exists():
            self.report({"ERROR"}, "Asset library path not found! Please check the folder still exists")
            return {"CANCELLED"}

        # Everything that needs bpy is read here, on the main thread, and handed to the worker
        job = self.job = _Job()
        http_pool.refresh_verify()  # the SSL preference, read here once; threads reuse it and never touch bpy
        session = http_pool.get_session()
        state = job.state

        def work():
            try:
                error, assets = fetch_asset_list(session, lib_dir, early_access)
                if error:
                    job.error = error
                    return
                if state.cancelled:
                    return
                job.result = run_prepare(lib_dir, assets, state, session=session)
                if job.result is not None:
                    job.result.assets = assets
            except Exception as e:
                log.exception("Bulk download prepare failed")
                job.error = f"[{type(e).__name__}] Preparing bulk download failed: {e}"

        progress.init(context, 1, word="Preparing bulk download")  # Holds poll() shut; the real total comes later
        self.th = live_jobs.spawn("pha_bulk_prepare", state.event, work).thread
        wm = context.window_manager
        self._timer = live_jobs.add_timer(wm, context.window)
        wm.modal_handler_add(self)
        return {"RUNNING_MODAL"}
